#!/usr/bin/env python3
"""Unified Assistant API - calendar, email, and People Graph endpoints.
Runs on localhost:8089.

Endpoints:
  GET /calendar?days=7             – events for next N days from ALL calendars
  GET /calendar/today              – today's events
  GET /people/search?q=...         – semantic search across People Graph
  GET /people/context?name=..      – everything known about a person
  GET /api/v1/people/{slug}/enrichment – per-slug person card payload (org, role, identifiers, meetings, per-source last-contact)
  GET /api/v1/person/{slug}/timeline?limit=50&days=N – unified cross-channel relationship timeline (meetings + conversations + last-contact markers, newest-first)
  GET /people/stale?months=3       – contacts not spoken to recently
  GET /people/recent?days=7        – recently met people
  GET /people/birthdays?days=7     – upcoming birthdays
  GET /email?q=...                 – Gmail query
  GET /api/v1/email/recent         – recent emails (subject + snippet only)
  GET /api/v1/suggestions          – composite today-view payload
  GET /api/v1/timeline?days=7      – merged calendar + meetings
  GET /api/v1/meeting/upcoming?within_minutes=120 – pre-meeting briefs (next N minutes)
  GET /api/v1/reply-debt?limit=N   : outstanding reply debts for the daily-brief headline (CM048 detector)
  GET /api/v1/coach/recent         – coaching observations (CM048)
  GET /api/v1/conversation/status/{id} – conversation processing status (CM048)
  GET /api/v1/conversation/{id}/speakers – Hub-inferred speaker-identity suggestions (CM048, text-only)
  GET /api/v1/hub/health           – Hub status for iOS Companion pill (HR015 Hub portability)
  GET /api/v1/hydration/status     – First-run wiki hydration progress for the homepage panel (CM044 #624)
  GET /api/v1/recording/active     – Current capture state for the iOS Recording Live Activity (CM042 → CM031)
  GET /api/v1/memory               – list facts Ostler has learnt about the user (CM031 iOS Memory tab v1.0)
  POST /api/v1/conversation/process – submit conversation for processing (CM048)
  POST /api/v1/ingest/ios          – batch upload from iOS companion
  POST /api/safari/ingest          – live capture from Safari/Chrome extension (HR015 #180); optional readable text is summarised locally
  POST /api/safari/save            – "Save to Knowledge": the page becomes a Knowledge item (Lane 6)
  GET  /api/v1/browsing/search?q=&days=&limit= – browsing entries with summary, tags, entities (Lane 6)
  GET  /api/v1/health/day?date=    – day's physiology joined to its context (#680)
  POST /api/v1/speakers/identify   – name transcript speakers from calendar attendees, contacts and stored corrections (CM042 RemoteCapture)
  POST /api/v1/speakers/correct    – store a speaker-name correction so later transcripts get the real name
  POST /api/v1/conversation/upload-part – chunked upload for transcripts over 1 MiB; reassembled server-side, then processed
  POST /api/v1/people/{slug}/forget – GDPR Art. 17 right-of-erasure (one-click forget)
  POST /api/v1/memory/correct/{id} – correct ({"newValue":...}) or forget ({"forget":true}) a fact
  GET /health                      – health check (pass ?detailed=1 for deps)
"""

import subprocess
import json
import re
import os
import hashlib
import hmac
import sqlite3
import sys
import unicodedata

# Canonical fail-closed L3 privacy helper (single source of truth). Lives
# at the repo root so both this server and meeting_syncer/brief.py import
# the SAME doctrine -- see pwg_privacy.py. Add the repo root to sys.path at
# import time so `import pwg_privacy` resolves whether the server is run as
# a script (script dir on sys.path) or imported by the test harness.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
import pwg_privacy
import pwg_privacy_readers as _pr

# SECURITY: encrypted database wrapper from ostler_security.
#
# Before 2026-04-28 this was wrapped in `try: ... except ImportError:
# pass` which silently fell through to plaintext SQLite when the
# package was not on PYTHONPATH. The package not being importable
# is a deploy bug, not a graceful-degrade scenario, so we now
# hard-fail at import time. Missing env-var key is a separate
# (config) condition that does fall through to plaintext with a
# loud warning, since users may legitimately want to run dev
# instances unencrypted.
try:
    from ostler_security.database import get_db_connection as _secure_connect
    from ostler_security.posture import record_posture
    # Same hard-fail bracket as the two above, deliberately. A vendored
    # ostler_security too old to carry db_key is exactly the stale-vendor
    # condition that shipped the consent bug (see consent-registry.yml),
    # and the consequence here is a service that silently opens every
    # database in plaintext. That is a deploy bug, not a degrade path.
    from ostler_security.db_key import resolve_db_key
except ImportError as exc:
    raise RuntimeError(
        "ostler_security is required but not installed in this Python "
        "environment. Refusing to start ical-server with potentially "
        "unencrypted databases. Install with: "
        "pip install /path/to/HR015/ostler_security/"
    ) from exc

def _row_factory_for(conn):
    """The Row class of the module that made ``conn``.

    sqlite3.Row only accepts a sqlite3.Cursor, so on a SQLCipher
    connection it raises "Row() argument 1 must be sqlite3.Cursor, not
    sqlcipher3.dbapi2.Cursor" on the first fetch. That was every coach
    read on an encrypted Hub (v1.0.107 walk #12, HTTP 500). sqlcipher3's
    dbapi2 ships its own Row with the same interface.
    """
    return getattr(sys.modules.get(type(conn).__module__), "Row", sqlite3.Row)


# Read the database encryption key. Clean cut from LIFELINE_DB_KEY
# 2026-05-01 (no beta testers were dispatched, so no deprecation
# window is required).
#
# 🔴 UNTIL THIS LINE CHANGED, THE KEY WAS NEVER DELIVERED TO THIS PROCESS.
# It read OSTLER_DB_KEY out of the environment and nothing anywhere set
# it. Measured across the whole tree with a positive control on the same
# search shape: OSTLER_DB_KEY had 17 mentions, 3 readers and 0 setters,
# while OSTLER_AI_CONVERSATIONS_DIR and OSTLER_AI_CONV_GIST_PRIVACY were
# found being set in a rendered plist by the identical query. So the
# setter query worked and there was nothing to find. This service has
# therefore taken the plaintext branch below on every install ever
# shipped, while the installer printed "Databases encrypted".
#
# resolve_db_key() keeps the environment variable first (unchanged, so
# every existing harness and `ostler-migrate-dbs` run behaves exactly as
# before) and adds the file the installer now writes into the 0700
# security directory. The key is NOT carried in this agent's plist: see
# the long note at the top of ostler_security/db_key.py for why a plist
# is the wrong home for it.
_DB_KEY = resolve_db_key()
_ENCRYPTION_KEY = _DB_KEY.key
_KEY_SOURCE = _DB_KEY.source
_PLAINTEXT_WARNED = False

# Record the security posture for Doctor / external introspection.
# Done at import time so the marker is up-to-date the moment the
# service is launched, even if the first DB open is much later.
if _ENCRYPTION_KEY:
    record_posture(
        "ical-server",
        "enabled",
        key_source=_KEY_SOURCE,
        backend="sqlcipher",
    )
else:
    record_posture(
        "ical-server",
        "disabled",
        # The reason is now the resolver's, not a hardcoded "no_key".
        # "no key was configured" and "a key was configured and I refused
        # to read it because another local account could read it too" are
        # different facts, and Doctor must not print them identically.
        reason=_DB_KEY.reason,
        backend="plaintext",
    )


class DbKeyMissingError(RuntimeError):
    """A database that must be encrypted was asked for with no key."""


def _refuse_plaintext(db_path: str) -> None:
    """v1.0.129: corrections.db and assert_spool.db NEVER open plaintext.

    They used to fall through to plain sqlite3 with a one-shot warning when
    no key resolved, so a missing key silently produced a readable file.
    Now the open is refused with an ERROR on every attempt (unless
    OSTLER_ALLOW_PLAINTEXT_DB=1 is set explicitly, which also logs ERROR); callers that
    already catch connect failures (corrections: HTTP 503 degraded) report
    it, and the posture marker above already tells Doctor the key is absent.
    """
    detail = f" {_DB_KEY.detail}" if _DB_KEY.detail else ""
    if os.environ.get("OSTLER_ALLOW_PLAINTEXT_DB") == "1":
        # Explicit, loud, per-open opt-in for test harnesses with no
        # sqlcipher3. The installer and every plist leave it unset.
        print(
            f"ERROR: OSTLER_ALLOW_PLAINTEXT_DB=1: opening {db_path} as "
            "PLAINTEXT SQLite by explicit request (no database key).",
            file=sys.stderr, flush=True,
        )
        return
    msg = (
        f"refusing to open {db_path} without a database key "
        f"(no database key: {_DB_KEY.reason}).{detail} "
        "Recover the key with `ostler-unlock --install-key-file`."
    )
    print(f"ERROR: {msg}", file=sys.stderr, flush=True)
    raise DbKeyMissingError(msg)


def _warn_plaintext_once(db_path: str) -> None:
    """Print a one-shot stderr warning when the coach DB falls through
    to plaintext SQLite. Loud is the right level here: silent plaintext
    is the bug we are fixing.

    Reachable only when ostler_security imported but no key was
    resolved; a missing module hard-fails at import."""
    global _PLAINTEXT_WARNED
    if _PLAINTEXT_WARNED:
        return
    _PLAINTEXT_WARNED = True
    detail = f" {_DB_KEY.detail}" if _DB_KEY.detail else ""
    print(
        f"WARNING: opening {db_path} as plaintext SQLite "
        f"(no database key: {_DB_KEY.reason}).{detail} "
        "Recover the key with `ostler-unlock --install-key-file`, or set "
        "OSTLER_DB_KEY, to enable at-rest encryption.",
        file=sys.stderr,
        flush=True,
    )
import functools
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from datetime import datetime, timedelta, timezone

# Port is env-overridable so the customer-install path can bind
# this service to a different port (8090) and let Doctor's
# reverse-proxy on :8089 forward iOS-bound /api/v1/* traffic to
# it. The default is preserved for the legacy operator-instance
# usage where ical-server owns :8089 directly. See CM051 install
# phase 3.13a + Doctor's DOCTOR_PROXY_PATHS env-var wiring.
def _resolve_port() -> int:
    raw = os.environ.get("OSTLER_API_PORT", "8089")
    try:
        port = int(raw)
    except (TypeError, ValueError):
        print(
            f"WARNING: OSTLER_API_PORT={raw!r} is not an integer; "
            "falling back to 8089.",
            file=sys.stderr,
            flush=True,
        )
        return 8089
    if not (1 <= port <= 65535):
        print(
            f"WARNING: OSTLER_API_PORT={port} is out of range; "
            "falling back to 8089.",
            file=sys.stderr,
            flush=True,
        )
        return 8089
    return port


PORT = _resolve_port()
ICAL_SCRIPT = os.environ.get(
    "ICAL_SCRIPT", os.path.expanduser("~/.zeroclaw/ical-query.sh")
)
WIKI_BASE_URL = os.environ.get("WIKI_BASE_URL", "http://localhost:8044")

# People Graph backend (storage server)
QDRANT_URL = os.environ.get("QDRANT_URL", "http://localhost:6333")
OXIGRAPH_URL = os.environ.get("OXIGRAPH_URL", "http://localhost:7878")
EMBED_OLLAMA_URL = os.environ.get("EMBED_OLLAMA_URL", "http://localhost:11434")


# ── Localhost service-token auth (#200 / v1.0.10 lockdown) ───────────────
#
# The Assistant API binds loopback and, historically, self-enforced NO auth:
# do_GET/do_POST/do_OPTIONS dispatched straight to the endpoints. The only
# gate was the external Doctor proxy (:8089 front / :8090 service on some
# topologies) -- a co-resident local process, or a DNS-rebind attack against
# a browser, could reach the raw service and read L1/L2 PII
# (/api/v1/timeline), WRITE facts (POST /api/v1/memory/assert) or destroy
# records (POST /api/v1/people/{slug}/forget).
#
# The #200 localhost service token (openssl rand -hex 32, chmod 600) that is
# already wired into the CM044/CM048/CM041 *readers* now also gates this
# service. The token is read from the environment; CM051's launchd plist
# injection is responsible for exporting it into this process's environment
# (see the PR body for the exact env-var name the CM051 side must match).
#
#   * Primary env var:  OSTLER_SERVICE_TOKEN
#   * Fallback env var: PWG_SERVICE_TOKEN   (accepted so either name the
#                       CM051 plist chooses works without a code change)
#
# Enforcement model (secure-by-default):
#   * A token IS configured  -> every non-public request must present it via
#                               `Authorization: Bearer <token>` or the
#                               `X-Ostler-Service: <token>` header. Constant-
#                               time compare. Absent/mismatch -> 401.
#   * No token configured     -> non-public requests are DENIED (401),
#                               unconditionally. A misconfigured install
#                               fails CLOSED, never open. There is no
#                               environment escape hatch: an env-var opt-out
#                               would be a footgun -- any co-resident process
#                               able to rewrite this service's LaunchAgent
#                               plist could set it and defeat the auth. Tests
#                               configure a real token instead (see
#                               assistant_api/tests/conftest.py).
#
# Public (never require the token): the liveness/counts-only surfaces the
# Doctor proxy and the first-run wiki hydration panel poll -- `/health` and
# `/api/v1/hydration/status` (+ its CORS preflight). These carry no PII and
# perform no writes. The Doctor proxy may still present the token; the extra
# header is simply ignored on public routes, so gating never locks it out.
_SERVICE_TOKEN_ENV_VARS = ("OSTLER_SERVICE_TOKEN", "PWG_SERVICE_TOKEN")

# Host header values accepted by the loopback service. Anything else is a
# 403 -- BaseHTTPRequestHandler does no Host validation of its own, so this
# is the defence against DNS-rebind (a browser tricked into resolving an
# attacker-controlled hostname to 127.0.0.1 sends that hostname in Host).
# Stored lowercased -- the comparison in _host_allowed() folds case so
# `Host: LocalHost` is accepted. `::ffff:127.0.0.1` is the IPv4-mapped IPv6
# form of loopback (bracketed or bare) that some clients emit.
_ALLOWED_HOST_NAMES = {
    "127.0.0.1", "localhost", "[::1]", "::1",
    "[::ffff:127.0.0.1]", "::ffff:127.0.0.1",
}

# Public routes (GET) that never require the service token.
_PUBLIC_GET_PATHS = {"/health", "/api/v1/hydration/status"}


def _expected_service_token():
    """Return the configured service token (stripped) or "" if none set.

    Read from the environment on every call so the launchd plist injection
    (CM051) and the test harness can both drive it without an import-time
    freeze."""
    for name in _SERVICE_TOKEN_ENV_VARS:
        val = (os.environ.get(name) or "").strip()
        if val:
            return val
    return ""


def _pipeline_import_roots():
    """Directories that must be on sys.path to import the import-pipeline
    packages (``contact_syncer``, ``meeting_syncer``, ``identity_resolver``).

    Two deploy layouts exist and BOTH must resolve, or the every-boot privacy
    backfill (and the reader-side privacy-coverage counter) go silently inert:

      * Dev / repo layout: this file is ``<repo>/assistant_api/ical-server.py``
        and the pipeline packages are siblings at the repo root, i.e.
        ``Path(__file__).parent.parent``.

      * Shipping layout (CM051 install.sh): this file is copied to
        ``${OSTLER_DIR}/services/ical-server/ical-server.py`` (install.sh:
        ``ICAL_SERVER_DIR="${OSTLER_DIR}/services/ical-server"``) while the
        pipeline packages ship at ``${OSTLER_DIR}/import-pipeline/`` (install.sh:
        ``PIPELINE_DIR="${OSTLER_DIR}/import-pipeline"`` + ``cp -R contact_syncer
        "$PIPELINE_DIR/"``). From this file that is
        ``Path(__file__).parent.parent.parent / "import-pipeline"``.

    The ical-server launchd plist does not export ``OSTLER_DIR`` /
    ``PIPELINE_DIR`` / ``IMPORT_PIPELINE`` (only OSTLER_API_*, ICAL_SCRIPT,
    INGEST_DIR, SYNC_STATE_DIR), so there is no install-provided env var to
    reuse; the roots are derived from ``__file__``. An optional
    ``OSTLER_IMPORT_PIPELINE_DIR`` override is honoured first for non-standard
    installs. Returns roots that exist, most-specific first, deduped.
    """
    here = Path(__file__).resolve().parent
    candidates = []
    env_dir = os.environ.get("OSTLER_IMPORT_PIPELINE_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    # Shipping layout: services/ical-server/ -> ${OSTLER_DIR} -> import-pipeline/
    candidates.append(here.parent.parent / "import-pipeline")
    # Dev / repo layout: assistant_api/ -> repo root (pipeline pkgs are siblings)
    candidates.append(here.parent)
    roots = []
    seen = set()
    for c in candidates:
        try:
            rc = c.resolve()
        except OSError:
            continue
        s = str(rc)
        if s in seen or not rc.is_dir():
            continue
        seen.add(s)
        roots.append(s)
    return roots


def _ensure_pipeline_on_path():
    """Insert every existing import-pipeline root onto sys.path (idempotent)."""
    for root in _pipeline_import_roots():
        if root not in sys.path:
            sys.path.insert(0, root)


# Non-decomposable Latin letters that NFKD leaves intact (they are atomic
# code points, not base+combining-mark). Mapped to an ASCII transliteration
# so an accented international name yields a clean, stable, collision-resistant
# slug rather than a hyphen-riddled or empty one. British-English / European
# names dominate, but the table is script-agnostic where a sensible Latin
# transliteration exists.
_SLUG_TRANSLIT = {
    "ø": "o", "Ø": "o",   # ø Ø
    "ß": "ss",                  # ß
    "æ": "ae", "Æ": "ae",  # æ Æ
    "œ": "oe", "Œ": "oe",  # œ Œ
    "ð": "d", "Ð": "d",    # ð Ð
    "þ": "th", "Þ": "th",  # þ Þ
    "ł": "l", "Ł": "l",    # ł Ł
    "đ": "d", "Đ": "d",    # đ Đ
    "ı": "i",                   # ı (dotless i)
    "ŋ": "n",                   # ŋ
}


def _wiki_slug(name):
    """Compute a wiki page slug from a display name.

    Mirrors the wiki compiler's intent (filesystem-/URL-safe ASCII slug) but
    is Unicode-correct for international names, which the prior naive
    ``[^a-z0-9]`` filter was not:

      * accented Latin letters are folded to their ASCII base via NFKD
        decomposition + combining-mark removal ("Jorg" not "j-rg"); the
        non-decomposable letters (ø ß æ ł ...) are transliterated first.
        So "Muller" and "Müller" both slug to "muller" (correct -- the slug
        is the URL key, accent-insensitive matching is desirable).
      * a name that folds to nothing under the ASCII filter (e.g. a CJK or
        Cyrillic name such as "山田太郎" or "Владимир") would previously have
        collapsed to the literal "unknown", so EVERY such person collided on
        a single "unknown" slug. We now derive a short, stable hex suffix
        from the original name ("person-ad8d3fea7a") so distinct non-Latin
        names get distinct slugs.

    The stored ``pwg:displayName`` keeps the original accents verbatim -- this
    function only governs the URL/page key.
    """
    if not name:
        return "unknown"
    pre = "".join(_SLUG_TRANSLIT.get(c, c) for c in name)
    folded = unicodedata.normalize("NFKD", pre)
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    s = folded.strip().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    s = re.sub(r"-+", "-", s).strip("-")
    if s:
        return s[:80]
    # Non-Latin name: derive a stable per-name suffix so different names do
    # not all collide on "unknown".
    digest = hashlib.sha1(name.strip().encode("utf-8")).hexdigest()[:10]
    return f"person-{digest}"


# The People list rules live in people_rules.py (stdlib only), the SINGLE
# source of truth shared with cm048's reminders_push. install.sh lays it into
# <ostler>/services/shared/; a repo checkout has it beside this file.
_PEOPLE_RULES_SHARED = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "shared"
)
if os.path.isdir(_PEOPLE_RULES_SHARED) and _PEOPLE_RULES_SHARED not in sys.path:
    sys.path.insert(0, _PEOPLE_RULES_SHARED)
# A repo checkout (and every test that loads this file by path) has it beside
# this file; the installed layout removed that copy, so this is a no-op there.
_HERE_DIR = os.path.dirname(os.path.abspath(__file__))
if _HERE_DIR not in sys.path:
    sys.path.append(_HERE_DIR)
from people_rules import (  # noqa: E402
    is_countable_person,
    _NAMELESS_BARE_ID_CHARS,
    _ROLE_ADDRESS_LOCAL_RE,
    _is_role_address_name,
    _is_nameless_name,
    _best_display_name,
    _is_provisional_phone_name,
    _looks_like_bare_email_or_phone,
    _SERVICE_NAME_SUFFIX_WORDS,
    _SERVICE_NAME_PHRASE_RE,
    _MARKETPLACE_BRAND_RE,
    _SERVICE_MAILBOX_LOCAL_RE,
    _is_service_mailbox_name,
    _AUTOMATED_LOCAL_STEMS,
    _AUTOMATED_LOCAL_TOKENS,
    _AUTOMATED_DOMAIN_LABELS,
    _COMMON_SECOND_LEVEL,
    _EMAIL_ADDRESS_RE,
    _is_plausible_email,
    _is_plausible_phone,
    _address_is_automated,
    _JUNK_HANDLE_RE,
    _SIMPLE_NICKNAME_RE,
    _CALENDAR_ID_RE,
    _ORG_NAME_RE,
    _ORG_FINAL_WORD_RE,
    _ORG_INSTITUTION_OF_RE,
    _ORG_THE_GROUP_RE,
    _ORG_SHORT_FORM_RE,
    _SUBJECT_LINE_RE,
    _junk_name_reason,
    _TRAILING_ACRONYM_RE,
    _FINAL_ORG_PHRASE_RE,
    _org_phrase_reason,
    _is_non_human_person,
    _BUSINESS_LAST_WORDS,
    _BUSINESS_RETAIL_LAST_WORDS,
    _BUSINESS_ROLE_TEAM_RE,
    _ORG_STRONG_RE,
    _ORG_WEAK_RE,
    _ORG_NEWS_RE,
    _is_organisation_name,
    _is_business_shaped_name,
    _is_automated_or_service_name,
)


def _is_not_a_person_to_suggest(display_name, user_name=""):
    """True when this row must not be SUGGESTED as a person to act on.

    Complements ``_is_nameless_name`` rather than widening it. That predicate is
    the canonical "is this displayable" test and its own docstring says it is
    "byte-identical to compiler/nameless.py (CM044 wiki) and PersonNameFilter
    (CM031 iOS); locked to prevent cross-surface drift" -- so extending it in
    one surface is exactly the drift it exists to stop. This asks a different
    and stricter question, and only the SUGGESTION surfaces ask it.

    🔴 WHY IT EXISTS. Measured on a v1.0.100 box the moment the front page's
    signal band started rendering:

        "You and #PayPal have gone quiet. No contact for 17 months.
         A short message keeps the thread alive."
        "<an address the operator owns>'s birthday is in two days"
        "<the operator's own name>'s birthday is in two days"

    PayPal is a notification sender. The second is an address, not a person.
    The third is the customer being reminded of his own birthday. All three
    pass _is_nameless_name, which catches WhatsApp JIDs and bare numeric
    handles and correctly says nothing about any of these.

    Non-suggestable when:
      1. it starts with "#" -- an SMS shortcode / business sender, and there is
         no relationship to maintain,
      2. it is an address rather than a name (contains "@" and no space), so a
         card written in the product's voice has no name to use,
      3. it IS the operator, compared case-insensitively against USER_NAME.

    Nothing is deleted and nothing is hidden from the People list, search or
    the graph. These rows are withheld from SUGGESTIONS only.
    """
    s = (display_name or "").strip()
    if not s:
        return True
    if s.startswith("#"):
        return True
    if "@" in s and " " not in s:
        return True
    un = (user_name or "").strip()
    if un and s.casefold() == un.casefold():
        return True
    return False


# Senders that are services, not people. A "gone quiet" card about Skype
# (a notification and VoIP service, since discontinued) was shown on the
# v1.0.105 console walk; PayPal before it. Two independent signals, either
# one enough: the display name is a known service brand, or EVERY address the
# contact has is a role/automation mailbox. A denylist alone only knows the
# brands it has seen, which is why the address signal exists.
_SERVICE_SENDER_NAMES = frozenset({
    "skype", "paypal", "linkedin", "facebook", "meta", "instagram", "twitter",
    "x", "google", "gmail", "apple", "icloud", "amazon", "microsoft",
    "outlook", "teams", "zoom", "slack", "dropbox", "github", "uber",
    "airbnb", "netflix", "spotify", "whatsapp", "telegram", "ebay",
    "booking.com", "deliveroo", "revolut", "wise", "stripe", "docusign",
    "calendly", "eventbrite", "mailchimp", "substack", "medium", "notion",
})
_SERVICE_MAILBOX_LOCALPARTS = frozenset({
    "noreply", "no-reply", "no_reply", "donotreply", "do-not-reply",
    "notification", "notifications", "notify", "alerts", "alert", "mailer",
    "mailer-daemon", "postmaster", "news", "newsletter", "info", "support",
    "help", "hello", "team", "service", "services", "billing", "accounts",
    "account", "security", "updates", "marketing", "bounce", "automated",
})






def _is_service_sender(display_name, emails=None):
    """True when a contact is a service/notification sender, not a person.

    Withheld from reconnect SUGGESTIONS only; never hidden or deleted.
    """
    name = (display_name or "").strip().casefold()
    if name in _SERVICE_SENDER_NAMES:
        return True
    addrs = [e for e in (emails or []) if isinstance(e, str) and "@" in e]
    if addrs and all(
        e.split("@", 1)[0].strip().casefold() in _SERVICE_MAILBOX_LOCALPARTS
        for e in addrs
    ):
        return True
    return False














def _digits_tail(value, n=9):
    d = "".join(c for c in (value or "") if c.isdigit())
    return d[-n:] if len(d) >= 7 else ""


def _is_assistant_identity(emails, phones):
    """True when any of these addresses / numbers IS the assistant's own,
    as configured in ASSISTANT_EMAIL / ASSISTANT_PHONE. Empty config matches
    nothing (and never matches an empty value)."""
    ae = (os.environ.get("ASSISTANT_EMAIL") or "").strip().lower()
    ap = _digits_tail(os.environ.get("ASSISTANT_PHONE") or "")
    if ae and any((e or "").strip().lower() == ae for e in emails):
        return True
    return bool(ap) and any(_digits_tail(x) == ap for x in phones)
















def _person_name_before_org_phrase(name, given, family):
    """\"<given> <family> <org phrase>\" is a person's name with a company
    appended. Return \"<given> <family>\" when the card-less record has a
    single-token given and family name, the display name starts with them, and
    what follows is an organisation phrase of its own (two or more words)."""
    g, f, nm = (given or "").strip(), (family or "").strip(), (name or "").strip()
    if not g or not f or len(g.split()) != 1 or len(f.split()) != 1:
        return None
    prefix = g + " " + f
    if not nm.lower().startswith(prefix.lower() + " "):
        return None
    rest = nm[len(prefix):].strip()
    if len(rest.split()) < 2 or not _org_phrase_reason(nm):
        return None
    return prefix














def _load_people_list_self_uris():
    """Return the set of Person URIs that are the OWNER, for excluding the
    owner from their own People list (walk #6, bug 3).

    Same CONCEPT as ``person_facts.sources.load_self_uris`` (that module's
    docstring: "THERE IS NO GRAPH MARKER FOR SELF... identification is
    CONFIGURED"), reimplemented locally with this file's own
    ``_sparql_select`` rather than imported: ``person_facts`` is a sibling
    package in the CM041 source repo but is NOT part of CM051's vendored
    ``vendor/cm041`` tree (measured -- vendor/cm041 carries assistant_api,
    contact_syncer, identity_resolver, meeting_syncer, ostler_hygiene; no
    person_facts). An import of it would work in CM041's own test suite and
    silently no-op (caught by the except below) on every shipped install,
    which is exactly the "ships dark" shape this fix exists to avoid
    elsewhere in the tree. Configured from whatever this install actually
    set:

      * the owner anchor node ``pwg:user_<USER_ID>`` minted by
        ``contact_syncer.owner_node`` (``pwg:isOwner true``) whenever
        USER_ID is set -- which install.sh's onboarding prompt always sets
        (``gui_read ... MSG_PROMPT_USER_ID_TITLE``).
      * any Person whose displayName EXACTLY matches USER_DISPLAY_NAME /
        PWG_USER_NAME / USER_NAME (checked in that order -- see HISTORY
        for why there are three).
      * any Person with a ``pwg:hasIdentifier`` email identifier matching
        USER_EMAIL (falling back to CARDDAV_USERNAME) -- the confirmed
        me-card email captured at onboarding, now delivered to this
        process's plist (see install.sh). Catches an email-derived owner
        node whose displayName is the email itself, which a name-match
        alone cannot reach.

    HISTORY / MEASURED FIXES (walk #6, Archie's round 2+3 reviews --
    recorded so the next person does not re-walk the same wrong turns):

      * Originally checked USER_DISPLAY_NAME/PWG_USER_NAME only, which
        matched NOTHING contact_syncer's own ``.env`` actually sets
        (USER_NAME, USER_FIRST_NAME) -- added as a third fallback.
      * ical-server.py's OWN LaunchAgent plist (what install.sh actually
        writes) was measured injecting ONLY USER_ID into this process's
        environment, re-measured after realising the first grep never
        checked for USER_NAME specifically -- USER_NAME IS present
        (``plutil -p`` / PlistBuddy on macmini16-walk confirms it, with a
        real value), fixed earlier (comment two keys up). USER_EMAIL was
        genuinely absent and is now added alongside it, same plist, same
        pattern.
      * CARDDAV_USERNAME (the var the email arm originally checked) is
        MEASURED unset anywhere in this installer or in contact_syncer's
        own config -- a reader with no writer in this tree. Do not reach
        for it as a signal elsewhere without re-verifying it was ever
        wired up.
      * A candidate THIRD fix -- wiring a bash-level WIKI_OPERATOR_NAME /
        WIKI_OPERATOR_EMAILS for CM044's own self-exclusion -- was
        investigated and INTENTIONALLY NOT MADE: CM044 PR #92 already
        delivers these correctly via install.sh's compose ``.env`` file
        (``$OSTLER_ENV_FILE``, not a bash variable the heredoc
        substitutes directly), confirmed populated with real values on
        macmini16-walk's own ``~/.ostler/.env``. CM044 was never actually
        broken the same way; an earlier report that it shared this gap
        was wrong and is corrected here.
      * The owner anchor node itself (bullet one, ``pwg:isOwner true``) is
        STILL unconfirmed as ever minted on a real install --
        ``contact_syncer.owner_node`` has no install.sh call site found yet.
        This arm degrades harmlessly (excludes a URI with no matching
        Qdrant point) when that is true; the name and email arms above do
        not depend on it.

    Best-effort regardless: any failure here (a degraded Oxigraph, an
    unset env var) must not blank the People list, so this returns an
    empty set rather than raising.
    """
    uris = set()
    try:
        user_id = (os.environ.get("USER_ID") or "").strip()
        if user_id:
            uris.add(f"{PWG_NS}user_{user_id}")

        operator_name = (
            os.environ.get("USER_DISPLAY_NAME")
            or os.environ.get("PWG_USER_NAME")
            # Measured on macmini16-walk: contact_syncer's OWN .env sets
            # USER_NAME (and USER_FIRST_NAME), never USER_DISPLAY_NAME --
            # the name this function originally checked for was simply
            # wrong. Kept as a third fallback, not a replacement: a CORRECT
            # var name alone does not make this arm live (see KNOWN GAP
            # above -- ical-server.py's own LaunchAgent plist injects
            # ONLY USER_ID, so none of these three reach this process
            # today regardless of which is spelled right).
            or os.environ.get("USER_NAME")
            or ""
        )
        name_norm = " ".join(operator_name.strip().lower().split())
        if name_norm:
            rows = _sparql_select(
                'PREFIX pwg: <{ns}>\n'
                'SELECT ?p ?n WHERE {{ ?p a pwg:Person ; pwg:displayName ?n }}'
                .format(ns=PWG_NS)
            )
            for r in rows:
                display = " ".join((r.get("n") or "").strip().lower().split())
                if display == name_norm:
                    uris.add(r["p"])

        # Walk #6 round 3 (Archie / coordinator review): CARDDAV_USERNAME
        # is MEASURED unset anywhere in this installer or in contact_syncer's
        # own config -- a reader with no writer in this tree. USER_EMAIL is
        # the confirmed me-card email captured during onboarding (now also
        # delivered to this process's plist -- see install.sh), the SAME
        # source CM044's WIKI_OPERATOR_EMAILS already uses successfully
        # (confirmed populated on macmini16-walk's own ~/.ostler/.env).
        # CARDDAV_USERNAME kept as a second-choice fallback in case it is
        # ever wired up for its originally-intended purpose.
        operator_email = (
            os.environ.get("USER_EMAIL")
            or os.environ.get("CARDDAV_USERNAME")
            or ""
        ).strip().lower()
        if operator_email:
            rows = _sparql_select(
                'PREFIX pwg: <{ns}>\n'
                'SELECT ?p ?value WHERE {{\n'
                '  ?p a pwg:Person ; pwg:hasIdentifier ?id .\n'
                '  ?id pwg:identifierType "email" ; pwg:identifierValue ?value .\n'
                '}}'.format(ns=PWG_NS)
            )
            for r in rows:
                if (r.get("value") or "").strip().lower() == operator_email:
                    uris.add(r["p"])

        # Walk #6 round 3: a second identifier arm for an owner node
        # displayed by a bare phone number rather than a name or email.
        # USER_PHONE is the SAME me-card identity captured alongside
        # USER_NAME/USER_EMAIL, now also delivered to this process's plist.
        operator_phone_digits = "".join(
            c for c in (os.environ.get("USER_PHONE") or "") if c.isdigit()
        )
        if len(operator_phone_digits) >= 7:
            rows = _sparql_select(
                'PREFIX pwg: <{ns}>\n'
                'SELECT ?p ?value WHERE {{\n'
                '  ?p a pwg:Person ; pwg:hasIdentifier ?id .\n'
                '  ?id pwg:identifierType "phone" ; pwg:identifierValue ?value .\n'
                '}}'.format(ns=PWG_NS)
            )
            for r in rows:
                value_digits = "".join(c for c in (r.get("value") or "") if c.isdigit())
                # Compare on a shared 7+ digit SUFFIX, not full equality, to
                # tolerate a country-code prefix mismatch (a stored number
                # carrying a leading dialing code against one that omits
                # it). KNOWN LIMIT: this is not a full E.164
                # normaliser -- identity_resolver.normalise.normalise_phone
                # exists for that and is a bigger dependency than this
                # best-effort self-exclusion arm needs. The 7-digit floor
                # (matching _is_nameless_name's own >=6-digit bare-ID
                # threshold, rounded up for a two-way suffix compare) keeps
                # a short, coincidentally-shared tail from false-matching.
                if len(value_digits) >= 7 and (
                    value_digits == operator_phone_digits
                    or value_digits.endswith(operator_phone_digits)
                    or operator_phone_digits.endswith(value_digits)
                ):
                    uris.add(r["p"])
    except Exception:
        return set()
    return uris


def _load_carded_uris(uris):
    """Walk #6 candidate #10 (Archie): given an iterable of Person URIs,
    return the subset that carry a real Contacts card (an
    ``icloud_contact_uid`` identifier) -- the SAME ground-truth signal
    ``people_list`` reads from the Qdrant payload's ``icloud_uid`` field,
    here resolved from Oxigraph instead because ``people_birthdays`` and
    ``people_recent`` read SPARQL directly and never touch the Qdrant
    payload at all.

    Batched (one VALUES query for every candidate URI), same shape as the
    rest of this file's identifier joins -- never one query per person.
    Best-effort: any failure returns an empty set (nothing is treated as
    carded) rather than raising, so a degraded Oxigraph narrows coverage
    of the automated/service-mailbox checks rather than blanking the
    whole suggestions list.
    """
    uris = sorted({u for u in uris if u})
    if not uris:
        return set()
    try:
        values = " ".join(f"<{u}>" for u in uris)
        rows = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?person WHERE {{\n'
            '  VALUES ?person {{ {values} }}\n'
            '  ?person pwg:hasIdentifier ?id .\n'
            '  ?id pwg:identifierType "icloud_contact_uid" .\n'
            '}}'.format(ns=PWG_NS, values=values)
        )
    except Exception:
        return set()
    return {r["person"] for r in rows if r.get("person")}


def _qdrant_payloads_by_uri(uris):
    """Best-effort {person_uri: Qdrant payload} for the given URIs, so the
    SPARQL-fed paths (recent, birthdays) can apply the same SHARED RULE B
    name ladder and card test as the Qdrant-fed paths. Any failure returns {}
    (names then stay as stored, never hidden by the failure)."""
    uris = sorted({u for u in uris if u})
    if not uris:
        return {}
    out = {}
    try:
        for i in range(0, len(uris), 200):
            body = {
                "filter": {"must": [{"key": "person_uri",
                                     "match": {"any": uris[i:i + 200]}}]},
                "limit": 1000, "with_payload": True, "with_vector": False,
            }
            req = urllib.request.Request(
                QDRANT_URL.rstrip("/") + "/collections/people/points/scroll",
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
            )
            with _store_urlopen(req, timeout=10) as resp:
                pts = (json.loads(resp.read()).get("result", {}) or {}).get("points", [])
            for pt in pts:
                pl = pt.get("payload", {}) or {}
                if pl.get("person_uri"):
                    out[pl["person_uri"]] = pl
    except Exception:
        return {}
    return out


def _apply_name_ladder_to_rows(rows):
    """SHARED RULE B for SPARQL rows ({'p','name',...}): rewrite an
    identifier-shaped name to the better name on the person's Qdrant payload.
    Only rows whose name is a bare phone/email are looked up. Returns the
    payload map (also used for the card test)."""
    need = [r.get("p") for r in rows
            if r.get("p") and _looks_like_bare_email_or_phone(r.get("name", ""))]
    hints = _qdrant_payloads_by_uri(need)
    for r in rows:
        pl = hints.get(r.get("p") or "")
        if pl:
            r["name"] = _best_display_name(
                r.get("name", ""), pl.get("given_name"), pl.get("family_name"),
                pl.get("emails") or [],
            )
    return hints


def _event_has_human_attendee(event):
    """True when a calendar event has at least one named/emailed attendee.

    Personal-admin entries (public holidays, parcel deliveries, reminders,
    haircuts, car-hire confirmations) are typically all-day events with NO
    attendee list. Real meetings either carry attendees or are timed. We treat
    "has an attendee with a name or email" as the human-meeting signal; the
    operator-self filtering is left to the meeting_syncer (which keys on
    OWNER_EMAILS), because at the read-API layer we do not always know the
    operator's own address and would rather keep a borderline event than drop a
    real one.
    """
    attendees = event.get("attendees")
    if not isinstance(attendees, list):
        return False
    for a in attendees:
        if isinstance(a, dict) and (a.get("name") or a.get("email")):
            return True
        if isinstance(a, str) and a.strip():
            return True
    return False


def _is_personal_admin_event(event):
    """True when a calendar event is personal-admin, not a meeting.

    Conservative rule (v152 wiki junk-data fix): an event is personal-admin
    when it is ALL-DAY *and* has no human attendee. This catches public
    holidays ("Father's Day", "New Year's Day"), deliveries
    ("Grocery delivery", "Parcel delivery"), reminders ("Haircut") and
    all-day confirmations -- all of which the calendar source emits as
    attendee-less all-day entries.

    Deliberately narrow to avoid dropping real events:
      * a TIMED event is NEVER filtered, regardless of attendees (a solo
        "Dentist 3pm" stays -- it is a real diary entry the user blocked);
      * an all-day event WITH a human attendee is NEVER filtered (an all-day
        offsite / workshop with colleagues stays).

    Trade-off it accepts: a genuinely solo all-day block the user created
    (e.g. an all-day "Focus: write report" with no attendees) is also hidden
    from the meetings/timeline surface. That is acceptable -- such blocks are
    not meetings either, and the user still sees them in their own calendar
    app. We tag-and-drop at the read layer only; nothing is deleted upstream.
    """
    if not event.get("all_day"):
        return False
    return not _event_has_human_attendee(event)


EMBED_MODEL = os.environ.get("EMBED_MODEL", "nomic-embed-text")
PWG_NS = "https://schema.ostler.ai/ontology#"

# ── Security & config (added 2026-04-14) ─────────────────────────────
MAX_POST_BYTES = int(os.environ.get("MAX_POST_BYTES", "1048576"))  # 1 MB
# Default to UTC for region-agnostic deploys; users in specific timezones should set TIMEZONE in their plist EnvironmentVariables (IANA name e.g. America/New_York, Europe/London, Asia/Hong_Kong)
TIMEZONE = os.environ.get("TIMEZONE", "UTC")
INGEST_DIR = os.environ.get(
    "INGEST_DIR", os.path.expanduser("~/.zeroclaw/ingest")
)

# ── Preferences read-path (CM059 producer / daemon pwg_preferences tool) ──
# CM059 compiles the interest profile and writes a stable JSON artefact;
# this server serves it read-only at /api/v1/preferences. Path precedence
# mirrors the CM059 emitter exactly: OSTLER_INTEREST_PROFILE (full path) >
# OSTLER_PREFERENCES_DIR/interest_profile.json > the default.
INTEREST_PROFILE_PATH = (
    os.environ.get("OSTLER_INTEREST_PROFILE")
    or os.path.join(
        os.environ.get(
            "OSTLER_PREFERENCES_DIR",
            os.path.expanduser("~/.ostler/preferences"),
        ),
        "interest_profile.json",
    )
)

# ── CM048 conversation processing integration ────────────────────────
PWG_HOME = Path(os.environ.get("PWG_HOME", os.path.expanduser("~/.pwg")))
# The coach DB lives where its WRITER puts it: CM048 ostler_paths.coach_db_path()
# = ~/.ostler/coach/observations.db (ingest.py `_write_coach`). It used to be
# derived from PWG_HOME (default ~/.pwg), so on a Hub where PWG_HOME is unset
# the reader opened an empty ~/.pwg file while the writer filled an encrypted
# file elsewhere, and /api/v1/coach/recent returned nothing, silently.
# OSTLER_COACH_DB is the only override; PWG_HOME no longer moves it.
COACH_DB = Path(
    os.environ.get("OSTLER_COACH_DB")
    or os.path.expanduser("~/.ostler/coach/observations.db")
)
# H2b fix (vendor graft of CM041 PR #197): CM048's actual
# processor (andygmassey/CM048-PWG-Conversation-Processing, installed on
# this Hub at ${OSTLER_DIR}/services/cm048, invoked here via pwg-convo)
# writes conversation state under the two-zone engine room,
# ~/.ostler/processing, NOT under PWG_HOME (~/.pwg). Confirmed by
# src/ostler_paths.py:42-44 (`processing_dir()` default), src/settings.py:
# 93-94 (`Settings.processing_state_dir` default) and shipped production
# config settings.yaml.production:143 (`processing_state_dir: ~/.ostler/
# processing`); the real per-conversation state.json write is
# src/processor.py:88. CM048's own two-zone migration
# (ostler_paths.py:124-128 `_ENGINE_ROOM_MAPPING`) moves `.pwg/processing`
# to `.ostler/processing` and rmdirs the legacy root on first launch, so
# PWG_HOME-derived PROCESSING_DIR was reading a directory CM048 no longer
# writes to at all post-migration -- the status endpoint could never see
# "completed". Resolved independently of PWG_HOME: COACH_DB and
# CONVERSATIONS_DIR share the same stale-default shape and are a known,
# separate follow-up (not fixed here -- see PR description).
PROCESSING_DIR = Path(
    os.environ.get("OSTLER_PROCESSING_DIR")
    or os.environ.get("OSTLER_STATE_DIR")
    or os.environ.get("PWG_PROCESSING_DIR")
    or os.path.expanduser("~/.ostler/processing")
)
CONVERSATIONS_DIR = PWG_HOME / "conversations"
OSTLER_VENV_PYTHON = os.environ.get("OSTLER_PYTHON", "")
OSTLER_PROJECT_DIR = os.environ.get("OSTLER_PROJECT_DIR", "")

# ── Wiki hydration status (CM044 #624) ───────────────────────────────
# The wiki compiler writes a small JSON progress file as it builds; this
# endpoint reads it cross-process and combines it with live data-source
# counts to drive the first-run hydration panel on the wiki homepage.
# Host-anchored path, shared with the compiler via the same env var: the
# compiler runs in a container and bind-mounts this host location, so the
# file it writes is the file this endpoint reads. Mirrors CM044's
# compiler/hydration.py::status_path. Default kept in lockstep with it.
WIKI_HYDRATION_STATUS_FILE = (
    os.environ.get("WIKI_HYDRATION_STATUS_FILE")
    or os.path.expanduser("~/.ostler/state/wiki_hydration.json")
)

# Browser origins allowed to read the hydration endpoint. The wiki is
# served on :8044; the Tauri Hub webview uses the tauri:// origin (and
# https://tauri.localhost on Windows). This is an allowlist reflected
# back when matched, NOT '*': the route sits behind the Doctor auth
# proxy, but the CORS scope stays tight as defence in depth. The payload
# carries no PII (counts / phase / state / eta only), so the exposure if
# an unexpected origin ever slipped through is a progress bar, nothing
# personal.
WIKI_HYDRATION_ALLOWED_ORIGINS = {
    "http://localhost:8044",
    "http://127.0.0.1:8044",
    "tauri://localhost",
    "https://tauri.localhost",
}

# CM048 ships as its own venv'd service installed by CM051 install.sh
# phase 3.10b. The installer symlinks
# ${OSTLER_DIR}/services/cm048/.venv/bin/pwg-convo → /usr/local/bin/pwg-convo,
# so any caller (this assistant_api, Doctor, ZeroClaw) invokes the
# conversation pipeline as a CLI subprocess rather than importing it
# as a library. The override exists for dev / private-beta installs
# where CM048 may be installed elsewhere on PATH.
def _default_pwg_convo_bin(home=None, exists=None):
    """The pwg-convo CLI this server runs when PWG_CONVO_BIN is unset.

    Owner-side link first: the GUI installer cannot write /usr/local/bin on a
    stock Mac (no chown any more), so it links pwg-convo into
    ${OSTLER_DIR}/bin instead (install.sh _ostler_link_cli). Then the
    /usr/local/bin link that a CLI install makes. Nothing in the launchd plist
    sets PWG_CONVO_BIN, so this default is what runs in production.
    """
    exists = exists or os.path.exists
    base = os.environ.get("OSTLER_DIR") or os.path.join(home or os.path.expanduser("~"), ".ostler")
    owner_side = os.path.join(base, "bin", "pwg-convo")
    if exists(owner_side):
        return owner_side
    return "/usr/local/bin/pwg-convo"


PWG_CONVO_BIN = os.environ.get("PWG_CONVO_BIN") or _default_pwg_convo_bin()

# ── Memory tab (CM031 iOS Companion v1.0 LB) ─────────────────────────
# The Memory tab is the customer's window into what Ostler has inferred
# about them. GET returns the user's own PersonFact rows from Oxigraph
# (capped at MEMORY_LIMIT, sorted by confidence x recency). POST writes
# an append-only correction row to MEMORY_CORRECTIONS_DB; the next GET
# overlays the correction so the displayed fact reflects the user's
# edit (or is dropped if the action was "forget").
#
# USER_ID is the same env var the contact_syncer + meeting_syncer +
# CM048 sinks all key on. On a customer Hub the installer sets this
# from the assistant-naming step. On Andy's instance it's "andy" by
# convention. We never silently default; the endpoint surfaces an
# empty list + `degraded:true` if USER_ID is unset, the same shape the
# other endpoints use for upstream-unavailable fallback.
# Normalised through the SAME idempotent helper the compartment / owner_node
# paths use, so a human-typed value (``Jane Doe``, ``jane@home`` from CM051
# install.sh) yields the SAME owner IRI here as the writers mint -- otherwise
# this reader's USER_URI would never match the owner node on the graph and
# every owner-scoped read would silently return empty. Empty stays empty so
# the existing degraded-when-USER_ID-unset path is preserved (normalise folds
# "" -> the "primary" label, which is wrong for a graph IRI here).
from identity_resolver.compartment import (
    normalise_user_id as _normalise_user_id,
    cm048_user_graph_uris as _cm048_user_graph_uris,
    graph_scoped_select as _graph_scoped_select,
)
# NOT imported: upstream's `read_across_graphs`. CM051's vendored
# identity_resolver tree (a SEPARATE pin from this one) does not carry it --
# importing a symbol the deployed sibling tree lacks would crash this
# service at startup. The four readers below that upstream wraps in it
# instead rely on `_graph_scoped` (below), CM051's own central scoper,
# which was ALREADY proven to cover them (see its docstring).

# The operator's own display name, used ONLY to keep them out of their own
# suggestions (see _is_not_a_person_to_suggest). Absent is the safe state: an
# empty string makes that clause a no-op rather than matching everyone, so a
# box whose env predates this field behaves exactly as before.
#
# 🔴 I WROTE THE TWO CALL SITES BEFORE DEFINING THIS AND CAUGHT IT ONLY BY
# GREPPING FOR THE DEFINITION. An undefined global here raises NameError inside
# the birthdays and stale-contacts builders, which are wrapped, so it would have
# surfaced as an EMPTY SUGGESTIONS PAYLOAD -- the same silent-empty shape as the
# privacy-level defect this file was just fixed for, introduced by the fix.
USER_NAME = os.environ.get("USER_NAME", "").strip()

_raw_user_id = os.environ.get("USER_ID", "").strip()
USER_ID = _normalise_user_id(_raw_user_id) if _raw_user_id else ""
USER_URI = (
    f"https://schema.ostler.ai/ontology#user_{USER_ID}" if USER_ID else ""
)

# Scope matches `_USER_GRAPH_URIS` -- the same graphs the readers below reach
# via `_graph_scoped`/`_sparql_select`. CM041 writes the default graph; CM048
# writes this user's conversation-derived data into the named graph(s) this
# resolves. Used by `_forget_person_update` so a GDPR erasure reaches both.
_USER_GRAPH_URIS = _cm048_user_graph_uris(_raw_user_id)

# THE READERS BELOW ASKED THE DEFAULT GRAPH; CM048 WRITES TO A NAMED ONE.
#
# ONE DEFINITION, in identity_resolver/compartment.py, which is the module
# that owns the compartment-is-the-graph-boundary rule and the
# --union-default-graph invariant this defect falls out of. Six readers
# across two services need it; none of them holds its own copy. The measured
# evidence, the reason it is a UNION over a VARIABLE graph rather than a
# constructed IRI, the compartment exclusion, and the filter-placement trap
# are all documented on read_across_graphs itself.
#
# NO LOCAL ALIAS. An earlier draft bound it to a short private name here, and
# the repo-wide sweep that looks for unscoped CM048 readers then reported all
# four of these sites as UNSCOPED -- it searches for the shared function's
# real name, and an alias hides a call site from exactly the check that is
# supposed to find it.
#
# CM051 DEPARTURE FROM THE ABOVE, STATED HERE SO IT IS NOT MISSED: this tree
# does NOT import or call `read_across_graphs`. CM051's vendored
# identity_resolver tree is pinned separately and does not yet carry that
# symbol; importing it here would crash this service at startup on a real
# install. The four readers upstream wraps in it instead rely on
# `_graph_scoped` below, CM051's own central scoper, proven by execution
# (see its docstring) to cover the same six readers upstream names. Same
# outcome, different mechanism, and the only one this tree can actually run.


MEMORY_LIMIT = int(os.environ.get("MEMORY_LIMIT", "50"))
MEMORY_CORRECTIONS_DB = Path(os.environ.get(
    "MEMORY_CORRECTIONS_DB",
    str(PWG_HOME / "memory" / "corrections.db"),
))

# ── Hub health endpoint (HR015 Hub portability) ──────────────────────
# Source of truth for the iOS Companion's Hub status pill.
# See HR015/HUB_PORTABILITY_PLAN.md for the contract.
HUB_VERSION = os.environ.get("HUB_VERSION", "0.5.9")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
ZEROCLAW_PROCESS_NAME = os.environ.get("ZEROCLAW_PROCESS_NAME", "zeroclaw")
PWG_EXPECTED_CONTAINERS = int(
    os.environ.get("PWG_EXPECTED_CONTAINERS", "9")
)
# On-disk marker files updated by the sync paths. Absence is treated as
# "never synced" rather than an error. Using sentinel files keeps this
# endpoint free of runtime coupling to the sync code.
SYNC_STATE_DIR = Path(os.environ.get(
    "SYNC_STATE_DIR", os.path.expanduser("~/.zeroclaw/sync-state")
))
CALDAV_LAST_REFRESH_FILE = SYNC_STATE_DIR / "caldav.last_refresh"
LAST_SYNC_FILE = SYNC_STATE_DIR / "last_sync"
# Aggressive per-check timeout. The endpoint itself must stay under 500ms
# end-to-end even when a dependency hangs; we cap every network / shell
# call at this value and run them in parallel so one slow check cannot
# drag the whole response down.
HUB_CHECK_TIMEOUT_SECONDS = float(
    os.environ.get("HUB_CHECK_TIMEOUT_SECONDS", "2.0")
)
# Queue-depth source. ZeroClaw does not yet expose a queryable endpoint
# for pending actions, so v1 reads from an on-disk marker file written
# by the catch-up replay path. Missing file means queue empty.
# TODO(hub-portability): replace with a ZeroClaw HTTP endpoint once it
# exposes one. Tracked alongside Step 3 in HUB_PORTABILITY_PLAN.md.
QUEUE_DEPTH_FILE = SYNC_STATE_DIR / "queue_depth"

# ── Recording state endpoint (CM042 → CM031 Live Activity) ───────────
# Source of truth for the iOS Companion's Recording Live Activity. The
# CM042 producer writes ~/.ostler/recording_state.json atomically
# (.tmp + rename, mode 0600) whenever a meeting capture transitions
# state. Readers (this endpoint) treat a missing file as "no active
# recording" and a stale file (older than RECORDING_STALE_SECONDS) as
# the producer having crashed mid-stream, again returning null so the
# Live Activity collapses rather than going stuck.
RECORDING_STATE_FILE = Path(os.environ.get(
    "RECORDING_STATE_FILE",
    os.path.expanduser("~/.ostler/recording_state.json"),
))
RECORDING_STALE_SECONDS = float(
    os.environ.get("RECORDING_STALE_SECONDS", "30")
)
# Allowed values for the `state` field. Anything else is treated as
# malformed and the endpoint returns null + logs a warning. Kept in
# sync with the CM042 producer enum and the CM031 consumer model.
RECORDING_VALID_STATES = frozenset({
    "recording", "processing", "transcript_saved", "error",
})
RECORDING_VALID_CONSENT = frozenset({"one_party", "all_party"})

# ── Recording-consent jurisdiction: the head and the hands (HR015 #942) ──
#
# MEASURED ON CM051 origin/main e0fb21bf, 2026-09-16, from a NON-iCloud
# checkout, because #942 records the previous scan as CANNOT-RUN after it
# timed out on an iCloud path:
#
#   jurisdiction    6 sites in this file, 2 in API.md, 0 elsewhere in CM051
#   consent_basis   5 sites in this file, 2 in API.md, 0 elsewhere in CM051
#   producers       0.  Every site validated the value and echoed it back.
#   branches        0.  Nothing anywhere behaved differently because of it.
#
#   CONTROL, same file and same predicate: RECORDING_ returns 19 sites and
#   RECORDING_VALID_STATES is read by a real branch four lines below, so the
#   search can find both a constant and a branch. The zeros above are real.
#
# A consent field that round-trips is not a consent mechanism. It looks like
# compliance from every angle except the one that matters.
#
# WHERE THE VALUE COMES FROM, AND WHY NOT FROM LOCATION. #942 decided this:
# derive the jurisdiction from the DEVICE REGION, never from GPS. Adding
# always-on location to a privacy product in order to police recording
# consent would be a self-inflicted wound. The Hub already resolved a region
# at install time and persisted it to ~/.ostler/posture/region.json
# (ostler_security.region.save_region), from the operator's own contacts,
# phone number or locale. No permission was asked for and none is needed.
# That file is the real input this endpoint now reads.
#
# WHAT IS DELIBERATELY NOT DONE HERE. CM042 is the single decider for whether
# a capture starts; #942's own cut-manifest row says so, and says not to build
# a second jurisdiction mechanism. This endpoint does not start or stop a
# capture. It does two things CM042 cannot do from inside a Swift app that
# never read region.json: supply the jurisdiction when the producer left it
# null, and refuse to repeat a one-party consent claim in a country whose law
# does not recognise one.
#
# THE TABLE IS SHORT AND COUNTRY-LEVEL ON PURPOSE. #942 asks for short and
# maintainable rather than exhaustive. Two honest limits, stated rather than
# papered over:
#
#   - It is COUNTRY level. region.json carries an ISO-3166 country, so this
#     cannot tell California from Texas. US therefore is NOT in the table:
#     marking the whole US all-party would withhold a truthful basis from the
#     majority of US operators, and marking it one-party would assert
#     something false in California, Illinois, Florida, Pennsylvania and
#     Washington. Sub-national resolution belongs to CM042, which has the
#     device locale with a region subtag.
#   - It is not legal advice and this file must not be read as any. It is a
#     conservative list of countries whose all-party rule is the reason the
#     spoken-capture consent wording names them; the wording itself lives in
#     legal/consent_strings.py and is reviewed there, not here.
RECORDING_ALL_PARTY_ISO = frozenset({
    "AT",  # Austria
    "BE",  # Belgium
    "CH",  # Switzerland
    "DE",  # Germany, StGB 201
    "DK",  # Denmark
    "ES",  # Spain
    "FI",  # Finland
    "FR",  # France, penal code article 226-1
    "GR",  # Greece
    "IT",  # Italy
    "NL",  # Netherlands
    "PL",  # Poland
    "PT",  # Portugal
    "SE",  # Sweden
})

# The persisted device region. Read as JSON rather than by importing
# ostler_security, because this file runs as a SCRIPT under the Hub venv and
# an import that is merely usually available is not a dependency this
# endpoint may acquire. A missing, unreadable or malformed file yields None,
# which is "we do not know" and never "one party is fine".
# THE READER HONOURS THE SAME ROOT THE WRITER DOES. ostler_security.region
# resolves its directory from OSTLER_HOME before falling back to ~/.ostler
# (region.py:_region_dir). This file's other paths expanduser ~/.ostler
# directly, which is fine for files this file's own peers write, but region
# .json is written by a DIFFERENT component: a reader that ignored
# OSTLER_HOME would silently find nothing on any Hub that sets it, and
# "nothing" here reads as "we do not know the jurisdiction". Writer and
# reader resolve the same root or the pair is a contract only by accident.
RECORDING_REGION_FILE = Path(os.environ.get(
    "OSTLER_REGION_FILE",
    os.path.join(
        os.environ.get("OSTLER_HOME", os.path.expanduser("~/.ostler")),
        "posture", "region.json",
    ),
))


def _recording_device_jurisdiction():
    """ISO-3166 country the Hub itself resolved at install, or None.

    THIS IS THE PRODUCER #942 SAYS HAS NEVER EXISTED. It reads a real input
    -- the region the installer derived from the operator's own Mac -- and
    never guesses. Three outcomes collapse to None on purpose: no file, an
    unreadable file, and a file with no usable iso_country. Not knowing is
    not the same as knowing it is fine, and only the caller may act on it.
    """
    try:
        raw = RECORDING_REGION_FILE.read_text()
    except (OSError, ValueError):
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    iso = data.get("iso_country")
    if not isinstance(iso, str):
        return None
    iso = iso.strip().upper()
    # Two letters, exactly. A longer or shorter value is a malformed file,
    # not a country, and must not be matched against the table.
    if len(iso) != 2 or not iso.isalpha():
        return None
    return iso


def _recording_requires_all_parties(iso):
    """True only when we KNOW the country requires every party to agree."""
    return iso is not None and iso in RECORDING_ALL_PARTY_ISO

try:
    from zoneinfo import ZoneInfo
    _LOCAL_TZ = ZoneInfo(TIMEZONE)
except Exception:
    _LOCAL_TZ = None


def _safe_iso_day(params, key):
    """Parse an optional ?key=YYYY-MM-DD. Returns (value_or_None, error_or_None).

    Strict, because the value is interpolated into a SPARQL FILTER.
    """
    raw = (params.get(key) or [""])[0].strip()
    if not raw:
        return None, None
    import re as _re
    if not _re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return None, {"error": "{} must be YYYY-MM-DD".format(key)}
    return raw, None


def _safe_int(params, key, default):
    """Parse a query param as int, returning (value, error_dict_or_None).

    error_dict is a ready-to-serialise JSON error when parsing fails.
    """
    raw = params.get(key, [str(default)])[0]
    try:
        return int(raw), None
    except (ValueError, TypeError):
        return default, {"error": f"Invalid integer value for '{key}': {raw!r}"}


def _safe_float(params, key, default):
    """Parse a query param as float, returning (value, error_dict_or_None).

    Mirrors _safe_int's contract (ready-to-serialise JSON error on failure).
    """
    raw = params.get(key, [str(default)])[0]
    try:
        return float(raw), None
    except (ValueError, TypeError):
        return default, {"error": f"Invalid float value for '{key}': {raw!r}"}


# ── Optional pagination for the two big list endpoints ───────────────────
# /api/v1/preferences (tens of thousands of rows) and /api/v1/people. ADDITIVE:
# a request with none of `cursor` / `fields` (and, for people, `limit`) gets
# exactly the response it always got. `limit`, `cursor` and `fields` are the
# only knobs. `cursor=start` asks for the first page. The cursor is opaque (base64url JSON of an offset into the
# endpoint's own stable order, plus a version token of the set it was issued
# for); if the set has changed since, the server answers 409 rather than
# serve a page with gaps or duplicates, and the client restarts.
_PAGE_MAX = 5000


def _page_version(items, key_fn):
    import hashlib
    h = hashlib.sha1()
    for it in items:
        h.update(key_fn(it).encode("utf-8", "replace"))
        h.update(b"\n")
    return h.hexdigest()[:16]


def _page_wanted(params, *, limit_counts=True):
    """True when the request asks for any pagination feature."""
    if params.get("cursor") or params.get("fields"):
        return True
    return bool(limit_counts and params.get("limit"))


def _paginate(items, params, version):
    """Return (page_items, meta, error_response_or_None).

    limit: 1.._PAGE_MAX (default 200 once pagination is requested);
    cursor: opaque token from a previous page; fields: comma list of keys to
    keep on each item (unknown keys are ignored).
    """
    import base64
    if not params.get("limit") and not params.get("cursor"):
        # `fields` alone projects the whole set; it does not paginate.
        params = dict(params, limit=[str(max(len(items), 1))])
        unbounded = True
    else:
        unbounded = False
    limit, err = _safe_int(params, "limit", 200)
    if err or limit < 1 or (limit > _PAGE_MAX and not unbounded):
        return None, None, ({"error": "limit must be an integer 1..%d" % _PAGE_MAX}, 400)
    offset = 0
    raw = (params.get("cursor") or [""])[0]
    if raw == "start":
        raw = ""  # explicit first page (a bare `limit` on preferences is legacy)
    if raw:
        try:
            tok = json.loads(base64.urlsafe_b64decode(raw.encode() + b"=" * (-len(raw) % 4)))
            offset, ver = int(tok["o"]), tok["v"]
            if offset < 0:
                raise ValueError
        except Exception:
            return None, None, ({"error": "invalid cursor"}, 400)
        if ver != version:
            return None, None, ({"error": "cursor is stale: the list changed; restart without a cursor"}, 409)
    page = items[offset:offset + limit]
    nxt = offset + len(page)
    next_cursor = None
    if nxt < len(items):
        next_cursor = base64.urlsafe_b64encode(
            json.dumps({"o": nxt, "v": version}).encode()).decode().rstrip("=")
    fields = [f.strip() for f in ((params.get("fields") or [""])[0]).split(",") if f.strip()]
    if fields:
        page = [{k: it[k] for k in fields if isinstance(it, dict) and k in it}
                for it in page]
    return page, {"next_cursor": next_cursor, "page_size": len(page)}, None


def _to_iso8601(raw):
    """Convert one of the date-ish strings we emit into ISO-8601.

    Inputs we have to handle:
      - "20260428T093000"  – iCal-style local time
      - "20260428"         – iCal-style all-day date
      - "2026-04-28"       – meeting date (already ISO short form)
      - ""                 – nothing parseable
    Anything we can't parse is returned unchanged so the iOS side can
    display the raw value rather than silently nil-ing.
    """
    if not raw:
        return ""
    return _timeline_timestamp(str(raw))


def _timeline_timestamp(s, tz=None):
    """A Timeline row's date as full ISO 8601 WITH an offset, or "".

    The CM031 app read only full ISO 8601 with an offset and dated every
    other shape "now", so a month of history landed under Today (Andy's
    device walk, 2026-10-10). Emitting the offset fixes it for app builds
    already in hand, not only new ones.

    Local date-times (iCal "20260428T093000", ISO "2026-04-28T09:30:00") are
    the Hub's local time: the offset is attached. A bare date ("20260428",
    "2026-04-28") becomes local NOON with the offset, so it stays on its own
    day in any nearby time zone (entries also carry all_day). A value that
    already carries "Z" or an offset is normalised. Anything unreadable is
    "": the row is dropped, never shown as today.
    """
    s = (s or "").strip()
    if not s:
        return ""

    def local(dt):
        # The offset IN FORCE ON THAT DATE, not today's: a fixed "current"
        # offset gave a January 09:30 in Europe/London +01:00 (Archie,
        # CM051 #2774). astimezone() on a naive value applies the local
        # zone's rules for that instant; an explicit zone (tests) likewise.
        return dt.replace(tzinfo=tz) if tz is not None else dt.astimezone()

    for fmt in ("%Y%m%dT%H%M%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M",
                "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            return local(datetime.strptime(s, fmt)).isoformat(timespec="seconds")
        except ValueError:
            pass
    for fmt in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return local(datetime.strptime(s, fmt).replace(hour=12)).isoformat(timespec="seconds")
        except ValueError:
            pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = local(dt)
        return dt.isoformat(timespec="seconds")
    except ValueError:
        return ""


def _graph_all_day(value):
    """pwg:meetingAllDay as True / False, or None when the graph has no flag
    (a meeting ingested before the flag existed)."""
    v = str(value or "").strip().lower()
    if v in ("true", "1"):
        return True
    if v in ("false", "0"):
        return False
    return None


def _timeline_row_time(raw, all_day=None):
    """``(timestamp, all_day)`` for one Timeline row, from the calendar's own
    start value and all-day flag (I22).

    The graph stores a meeting's full start (``2026-10-20 09:30:00+00:00``)
    and, since the calendar ingest writes it, whether the calendar marked it
    all-day. The Timeline used to cut the start to its date, so every past
    meeting reached the app date-only and read "All day". A timed row keeps
    its time; an all-day row is its date (the app says "All day"). With no
    flag (an older graph row, a source that does not say), a value with no
    time of its own is all-day and anything else is timed.
    """
    s = str(raw or "").strip()
    if all_day is None:
        all_day = bool(re.fullmatch(r"\d{8}|\d{4}-\d{2}-\d{2}", s))
    if all_day:
        return _to_iso8601(s[:10] if "-" in s[:10] else s[:8]), True
    if re.match(r"\d{4}-\d{2}-\d{2} \d", s):
        s = s.replace(" ", "T", 1)
    return _to_iso8601(s), False


# Google Calendar via gws CLI
GWS_BIN = "/usr/local/bin/gws"
GWS_ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "HOME": os.path.expanduser("~"),
    "GOOGLE_WORKSPACE_CLI_KEYRING_BACKEND": "file",
}


# ── Google connector gate (privacy blocker, v1.0.123 walk) ─────────────────
#
# EVERY spawn of GWS_BIN goes through google_connector_allowed() first.
# Before this gate the calendar, timeline, Gmail, recent-mail fallback and
# /health paths ran gws unconditionally: on a box with NO Google account and
# NO consent the meeting-brief sender's 600 s poll made gws open TLS to
# Google about every 4 minutes (76 times in 5 h on the walk). No data was
# read, but the box's IP and timing went to Google unasked.
#
# gws runs ONLY when BOTH hold:
#   (a) a Google account is configured: gws's own credential file exists,
#       checked on disk WITHOUT running gws (credentials.enc or
#       credentials.json in ~/.config/gws, or the macOS fallback
#       ~/Library/Application Support/gws; the HOME is GWS_ENV's, which is
#       the HOME gws itself is started with);
#   (b) the owner opted in: the consent registry ~/.ostler/posture/consent.json
#       (ostler_security/consent.py's file, $OSTLER_HOME honoured) holds a
#       record for the connector's tickbox whose decision is EXACTLY
#       "accepted".
# Anything else is "not connected": a missing file, an unreadable or
# malformed registry, no record, "declined", or any other value. Fail closed.
#
# The v1 sources picker has NO Google connector, so nothing in the product
# writes either tickbox: on a customer Hub this gate is always closed. An
# operator who wants gws back writes the decision by hand.
GOOGLE_CALENDAR_CONSENT_ID = "google_calendar_connector"
GOOGLE_GMAIL_CONSENT_ID = "google_gmail_connector"
_GWS_CREDENTIAL_FILES = ("credentials.enc", "credentials.json")


class GoogleNotConnected(Exception):
    """gws was not run: no Google account, or no explicit opt-in."""


def _gws_credentials_present():
    home = Path(GWS_ENV.get("HOME") or os.path.expanduser("~"))
    for d in (home / ".config" / "gws",
              home / "Library" / "Application Support" / "gws"):
        for name in _GWS_CREDENTIAL_FILES:
            try:
                if (d / name).is_file() and (d / name).stat().st_size > 0:
                    return True
            except OSError:
                continue
    return False


def _connector_consent_accepted(tickbox_id):
    base = Path(os.environ.get("OSTLER_HOME") or os.path.expanduser("~/.ostler"))
    try:
        data = json.loads((base / "posture" / "consent.json").read_text())
        decision = data["records"][tickbox_id]["decision"]
    except Exception:
        return False
    return decision == "accepted"


def google_connector_allowed(tickbox_id):
    """True only when a Google account is configured AND the owner accepted."""
    return _gws_credentials_present() and _connector_consent_accepted(tickbox_id)


def _parse_attendee(line):
    """Parse an ATTENDEE or ORGANIZER iCal line into a dict.

    Examples:
      ATTENDEE;CN=Jane Doe;CUTYPE=INDIVIDUAL;EMAIL=jane@example.com;PARTSTAT=ACCEPTED:mailto:jane@example.com
      ORGANIZER;CN=John Smith;EMAIL=john@example.com:/principal/path
    """
    result = {}
    # Extract CN=Name
    cn_match = re.search(r'CN=([^;:]+)', line)
    if cn_match:
        result["name"] = cn_match.group(1).strip()
    # Extract EMAIL= parameter (most reliable source)
    email_match = re.search(r'EMAIL=([^;:]+)', line)
    if email_match:
        result["email"] = email_match.group(1).strip().lower()
    elif 'mailto:' in line.lower():
        # Fallback: extract from mailto: value
        mailto_match = re.search(r'mailto:([^\s]+)', line, re.IGNORECASE)
        if mailto_match:
            result["email"] = mailto_match.group(1).strip().lower()
    # Extract PARTSTAT
    status_match = re.search(r'PARTSTAT=([^;:]+)', line)
    if status_match:
        result["status"] = status_match.group(1).strip()
    # Default role
    if line.startswith("ORGANIZER"):
        result["role"] = "organizer"
    else:
        result["role"] = "attendee"
    # Only return if we got at least a name or email
    return result if result.get("email") or result.get("name") else None


def query_google_calendar(days):
    """Query Google Calendar via gws CLI.

    Raises GoogleNotConnected, WITHOUT spawning gws, unless
    google_connector_allowed(GOOGLE_CALENDAR_CONSENT_ID).
    """
    if not google_connector_allowed(GOOGLE_CALENDAR_CONSENT_ID):
        raise GoogleNotConnected("Google Calendar")
    events = []
    now = datetime.utcnow()
    end = now + timedelta(days=days)

    try:
        params = json.dumps({
            "calendarId": "primary",
            "maxResults": 50,
            "timeMin": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "timeMax": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "singleEvents": True,
            "orderBy": "startTime",
        })
        result = subprocess.run(
            [GWS_BIN, "calendar", "events", "list", "--params", params],
            capture_output=True, text=True, timeout=30, env=GWS_ENV
        )
        if result.returncode != 0:
            return events

        data = json.loads(result.stdout)
        for item in data.get("items", []):
            if item.get("eventType") in ("birthday", "focusTime", "outOfOffice"):
                continue
            event = {
                "summary": item.get("summary", ""),
                "location": item.get("location", ""),
                "source": "Google Calendar",
            }
            # UID
            if item.get("iCalUID"):
                event["uid"] = item["iCalUID"]
            start = item.get("start", {})
            end_t = item.get("end", {})
            if "dateTime" in start:
                dt = datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00"))
                event["start"] = dt.strftime("%Y%m%dT%H%M%S")
                event["start_formatted"] = dt.strftime("%a %b %d, %H:%M")
            elif "date" in start:
                dt = datetime.strptime(start["date"], "%Y-%m-%d")
                event["start"] = dt.strftime("%Y%m%d")
                event["start_formatted"] = dt.strftime("%a %b %d") + " (all day)"
                event["all_day"] = True
            if "dateTime" in end_t:
                dt = datetime.fromisoformat(end_t["dateTime"].replace("Z", "+00:00"))
                event["end"] = dt.strftime("%Y%m%dT%H%M%S")
                event["end_formatted"] = dt.strftime("%H:%M")
            # Google Calendar attendees
            if item.get("attendees"):
                attendees = []
                for att in item["attendees"]:
                    a = {}
                    if att.get("displayName"):
                        a["name"] = att["displayName"]
                    if att.get("email"):
                        a["email"] = att["email"].lower()
                    if att.get("organizer"):
                        a["role"] = "organizer"
                    else:
                        a["role"] = "attendee"
                    if att.get("responseStatus"):
                        a["status"] = att["responseStatus"].upper()
                    if a.get("email") or a.get("name"):
                        attendees.append(a)
                if attendees:
                    event["attendees"] = attendees
            if event.get("summary"):
                events.append(event)
    except (subprocess.SubprocessError, json.JSONDecodeError, ValueError, KeyError) as e:
        # Log + continue: a Google Calendar fetch failure (gws CLI error,
        # malformed JSON, unexpected payload shape) must NOT break iCloud
        # results. Surface the error on stderr so deploys notice it
        # instead of silently dropping Google events.
        print(
            f"[ical-server] Google Calendar fetch failed: {type(e).__name__}: {e}",
            file=sys.stderr,
            flush=True,
        )
    except Exception as e:
        # Defensive fallback: any other unexpected error in the Google
        # path also gets logged and swallowed so iCloud results survive.
        print(
            f"[ical-server] Google Calendar fetch failed (unexpected): {type(e).__name__}: {e}",
            file=sys.stderr,
            flush=True,
        )

    return events


def parse_ical_output(raw):
    """Parse the ical-query.sh output into structured events.

    The grep output comes as: DTEND, DTSTART, LOCATION, SUMMARY per event,
    now also ATTENDEE, ORGANIZER, and UID lines.
    SUMMARY marks the END of each event block (it's the last field grep finds).
    So we accumulate fields and flush on SUMMARY.
    """
    events = []
    current = {"source": "iCloud"}

    for line in raw.strip().split("\n"):
        line = line.strip()
        if not line:
            continue

        if line.startswith("DTSTART") and "202" in line:
            match = re.search(r"(\d{8}T\d{6})", line)
            if match:
                current["start"] = match.group(1)
                tz_match = re.search(r"TZID=([^:]+)", line)
                if tz_match:
                    current["timezone"] = tz_match.group(1)
        elif line.startswith("DTSTART;VALUE=DATE:"):
            date_str = line.split(":")[-1].strip()
            if "202" in date_str:
                current["start"] = date_str
                current["all_day"] = True
        elif line.startswith("DTEND") and "202" in line:
            match = re.search(r"(\d{8}T\d{6})", line)
            if match:
                current["end"] = match.group(1)
        elif line.startswith("DTEND;VALUE=DATE:"):
            date_str = line.split(":")[-1].strip()
            if "202" in date_str:
                current["end"] = date_str
        elif line.startswith("LOCATION:"):
            current["location"] = line[9:].replace("\\,", ",").replace("\\n", ", ").strip()
        elif line.startswith("UID:"):
            current["uid"] = line[4:].strip()
        elif line.startswith("ATTENDEE"):
            attendee = _parse_attendee(line)
            if attendee:
                current.setdefault("attendees", []).append(attendee)
        elif line.startswith("ORGANIZER"):
            organizer = _parse_attendee(line)
            if organizer:
                current.setdefault("attendees", []).append(organizer)
        elif line.startswith("SUMMARY:"):
            current["summary"] = line[8:]
            # SUMMARY is the last field — flush this event
            if current.get("summary"):
                events.append(current)
            current = {"source": "iCloud"}

    # Flush any remaining event
    if current.get("summary"):
        events.append(current)

    # Filter: only events from today onwards
    now = datetime.now()
    filtered = []
    for e in events:
        start = e.get("start", "")
        if not start:
            continue
        try:
            if len(start) == 15:
                dt = datetime.strptime(start, "%Y%m%dT%H%M%S")
            elif len(start) == 8:
                dt = datetime.strptime(start, "%Y%m%d")
            else:
                continue
            if dt >= now - timedelta(days=1):
                filtered.append(e)
        except ValueError:
            continue
    events = filtered

    # Format dates
    for e in events:
        if "start" in e and len(e["start"]) == 15:
            try:
                dt = datetime.strptime(e["start"], "%Y%m%dT%H%M%S")
                e["start_formatted"] = dt.strftime("%a %b %d, %H:%M")
            except ValueError:
                pass
        elif "start" in e and len(e["start"]) == 8:
            try:
                dt = datetime.strptime(e["start"], "%Y%m%d")
                e["start_formatted"] = dt.strftime("%a %b %d") + " (all day)"
            except ValueError:
                pass
        if "end" in e and len(e["end"]) == 15:
            try:
                dt = datetime.strptime(e["end"], "%Y%m%dT%H%M%S")
                e["end_formatted"] = dt.strftime("%H:%M")
            except ValueError:
                pass

    return events


def query_gmail(query="is:unread", max_results=10):
    """Query Gmail via gws CLI. Never spawns gws unless the gate allows it."""
    if not google_connector_allowed(GOOGLE_GMAIL_CONSENT_ID):
        return {"error": "Gmail not connected", "not_connected": ["Gmail"],
                "count": 0}
    try:
        params = json.dumps({"userId": "me", "q": query, "maxResults": max_results})
        result = subprocess.run(
            [GWS_BIN, "gmail", "users", "messages", "list", "--params", params],
            capture_output=True, text=True, timeout=30, env=GWS_ENV
        )
        if result.returncode != 0:
            return {"error": result.stderr[:200], "count": 0}

        data = json.loads(result.stdout)
        messages = data.get("messages", [])
        count = data.get("resultSizeEstimate", len(messages))

        # Fetch subject lines for the first few messages
        summaries = []
        for msg in messages[:5]:
            try:
                detail_params = json.dumps({"userId": "me", "id": msg["id"], "format": "metadata", "metadataHeaders": ["Subject", "From", "Date"]})
                detail = subprocess.run(
                    [GWS_BIN, "gmail", "users", "messages", "get", "--params", detail_params],
                    capture_output=True, text=True, timeout=15, env=GWS_ENV
                )
                if detail.returncode == 0:
                    detail_data = json.loads(detail.stdout)
                    headers = {h["name"]: h["value"] for h in detail_data.get("payload", {}).get("headers", [])}
                    summaries.append({
                        "subject": headers.get("Subject", "(no subject)"),
                        "from": headers.get("From", ""),
                        "date": headers.get("Date", ""),
                    })
            except Exception:
                continue

        return {"count": count, "messages": summaries, "query": query}
    except Exception as e:
        return {"error": str(e), "count": 0}


# ===========================================================================
# People Graph endpoints (CM041 Phase 3)
# ===========================================================================

# Identifies THIS API-server RUN, never the person. The prefix is pinned by
# CM051 scripts/usage_journal_producers.tsv (row cm041_identity_resolution,
# match_kind session_prefix, match_value "cm041-"); a different prefix here
# reports that producer ABSENT and takes the gate red.
_USAGE_RUN_ID = "cm041-api-" + datetime.now(timezone.utc).strftime(
    "%Y-%m-%dT%H:%M:%SZ"
)


def _record_embed_usage(payload, model):
    """Record one ``enriching`` usage row from an ``/api/embed`` response.

    Separate from :func:`_embed_text` so the accounting can be tested without
    a network call -- ``_embed_text`` is the one arm no unit test reaches.

    MEASURED, NEVER ESTIMATED: ``tokens_from_ollama`` returns ``(None, None)``
    when Ollama reported no counts, and ``record_usage`` then writes nothing.
    A guessed row is worse than a missing one on a panel the customer reads
    beside a price comparison.

    Never raises: usage accounting must not break the search endpoint it
    measures.
    """
    try:
        from _vendor.ostler_usage_journal.usage_journal import (
            record_usage,
            tokens_from_ollama,
        )

        prompt, completion = tokens_from_ollama(
            payload if isinstance(payload, dict) else {}
        )
        record_usage(
            model=model,
            input_tokens=prompt,
            output_tokens=completion,
            purpose="enriching",
            session_id=_USAGE_RUN_ID,
        )
    except Exception as exc:  # pragma: no cover - defensive
        # This file has no logger -- it diagnoses through stderr (0 logging.
        # / logger. call sites at time of writing). Matching that rather than
        # introducing a second facility for one line.
        print(f"[usage] journal write skipped: {exc}",
              file=sys.stderr, flush=True)


def _embed_text(text, timeout=30):
    """Embed text via Ollama and return the vector.

    ``timeout`` bounds the wait. Ollama answers an embed only when a slot is
    free, so while the chat model is generating this read can sit silent for
    as long as the generation takes; the caller decides how long it can wait.
    """
    data = json.dumps({"model": EMBED_MODEL, "input": [text]}).encode()
    req = urllib.request.Request(
        EMBED_OLLAMA_URL.rstrip("/") + "/api/embed",
        data=data,
        headers={"Content-Type": "application/json"},
    )
    resp = _store_urlopen(req, timeout=timeout)
    payload = json.loads(resp.read())
    _record_embed_usage(payload, EMBED_MODEL)
    return payload["embeddings"][0]


# ----------------------------------------------------------------------
# Graph scope (v1018-D012b). ONE implementation, shared -- see
# identity_resolver/compartment.py for the full rationale.
#
# CM041 writes into the DEFAULT graph; CM048 writes this user's
# conversation-derived data into the NAMED graph ``urn:ostler:user/<id>``.
# Oxigraph runs WITHOUT ``--union-default-graph`` and compartment.py
# REQUIRES it stay off, so an unqualified query reaches the default graph
# only and every CM048-backed surface reads as empty. The scope has to
# travel inside the query, and it names this user's graphs explicitly
# rather than using a bare ``GRAPH ?g`` (which would put every other
# user's compartment on this read path).
#
# The helper lives in compartment.py, NOT here, because this trap has
# already been found and locally patched twice in the estate
# (cm048_pipeline topic_writer.py and last_contact_updater.py each
# documented it in their own docstring and fixed only their own surface).
# A sixth private copy is how it stayed systemic.
#
# THE ONLY MECHANISM IN THIS TREE, not one of two. Upstream's per-reader
# ``read_across_graphs`` (CM041 #175, six readers) is NOT imported here --
# CM051's vendored identity_resolver tree does not yet carry that symbol
# (separate pin), so importing it would crash this service at startup. The
# four readers upstream wraps in it instead have that wrapper call REMOVED
# here (see each call site) and rely on this central scoper alone, proven
# by execution to cover the same readers (see the note above
# ``_sparql_select``'s own docstring). It also covers the GDPR erasure path
# below and every OTHER ``_sparql_select`` call in this file, which
# upstream's narrower fix never touched regardless.
def _graph_scoped(sparql):
    """Scope a SELECT to the default graph plus this user's CM048 graphs."""
    return _graph_scoped_select(sparql, _USER_GRAPH_URIS)


# CM051-LOCAL (133 regraft of CM041 #278 @2dbac8c). CM041's
# _conversation_levels_for wraps its body in read_across_graphs, which this
# tree does not import (see the note above). Every _sparql_select here is
# already graph-scoped by _graph_scoped, so at that call site the wrapper is
# the identity. Keeps the grafted function byte-identical to CM041.
def _read_across_graphs(body):
    return body


def _audit_person_removal(uri, component, reason):
    """Record a Person removal in the append-only deletion audit (walk #15).

    Loaded by path from this file's own directory (person_audit.py ships
    beside ical-server.py; the directory is copied whole). Never raises: an
    audit failure must not stop a forget, but it is logged, not silent.
    """
    try:
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location(
            "person_audit",
            os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "person_audit.py"))
        _mod = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        return _mod.record_person_removal(uri, component, reason)
    except Exception as exc:  # noqa: BLE001
        print("person removal audit NOT written: %s" % type(exc).__name__,
              file=sys.stderr)
        return False


def _forget_person_update(person_uri, graph_uris):
    """SPARQL UPDATE erasing one person from the default AND named graphs.

    The bare ``DELETE ... WHERE`` pair reaches the DEFAULT graph only. With
    ``--union-default-graph`` off (it is, and compartment.py requires it
    stays off) that pair CANNOT see a named graph, so CM048's facts,
    relationship signals, outstanding todos and conversation links for
    this person survived an erasure the endpoint reported as successful.
    Every graph in scope therefore gets its own explicitly-scoped pair.

    Kept as a named function so the erasure can be tested directly rather
    than inferred from the handler around it.
    """
    esc_uri = person_uri.replace("\\", "\\\\").replace(">", "%3E")

    # THE FACT NODE, COLLECTED WHILE ITS LINK TO THE PERSON STILL EXISTS.
    #
    # The two bare clauses below delete every triple where the person is the
    # SUBJECT and every triple where they are the OBJECT. The second removes a
    # fact's LINK to the person and leaves the fact NODE: factText, factSource,
    # belongsToUser, privacyLevel and createdAt all survive, and the reader
    # lists facts by belongsToUser, so the sentence the customer asked to have
    # erased is orphaned rather than erased and is still returned. Measured on
    # the shipped box 2026-09-18: 47 of 48 orphaned facts created within 100ms
    # of a forget, against a control with the forget times shifted by one hour
    # matching 0 of 48. GDPR Article 17, which is this function's own citation.
    #
    # ORDER IS LOAD-BEARING: these must run BEFORE the link delete. Moved after
    # it they match nothing and the repair silently does nothing while looking
    # correct. tests/test_a_forget_erases_the_fact_not_just_the_link.py drives
    # that case rather than asserting it.
    #
    # SCOPED BY TYPE, AND THAT IS THE WHOLE DESIGN. The obvious form -- delete
    # every triple of any subject that links to the person -- ERASES BYSTANDERS.
    # Measured before this was written: a node carrying `spouseOf <person>`
    # loses its entire record including its own name, and a meeting both people
    # attended loses its notes and its other attendees. CM041 is a people
    # graph, so a shared node is the normal case and not a corner:
    # RelationshipSignal 380, fromConversation 1353. Keying on the fact TYPE
    # plus the fact-to-person predicate bounds the delete to nodes that exist
    # only to say something about this person. A meeting is not a PersonFact
    # and neither is a spouse.
    #
    # BOTH VOCABULARIES, because there are two and the smaller one looks like
    # the only one. CM048 writes its own (see the dual-vocabulary reader's note
    # below): `a <urn:ostler:Fact> ; <urn:ostler:about>`, NOT pwg. On the box
    # the pwg arm is 48 facts and the CM048 arm is 1,274, so covering only pwg
    # would erase four per cent of what was asked for.
    #
    # FULL IRIs, NOT `pwg:`. This function returns a bare update with no PREFIX
    # block -- every caller in this file declares its own -- so a prefixed name
    # here is a parse error at the store. The namespace is written out rather
    # than taken from PWG_NS because the erasure is lifted and executed on its
    # own by its test, which asserts the function's free names are its own
    # locals; a module global would break that lift.
    #
    # NOT COVERED, DELIBERATELY: <urn:ostler:about> is also how a
    # RelationshipSignal links to a person, which is why the type clause is
    # load-bearing rather than tidy. Whether a signal about a forgotten person
    # must also be erased is a live question, and a signal naming two people is
    # the shared-node problem again. It is not settled by guessing here.
    fact_shapes = (
        ("<https://schema.ostler.ai/ontology#PersonFact>",
         "<https://schema.ostler.ai/ontology#aboutPerson>"),
        ("<urn:ostler:Fact>", "<urn:ostler:about>"),
    )
    clauses = []
    for graph in graph_uris:
        for fact_type, about in fact_shapes:
            clauses.append(
                "DELETE {{ GRAPH <" + graph + "> {{ ?f ?fp ?fo }} }} "
                "WHERE {{ GRAPH <" + graph + "> {{ ?f a " + fact_type + " ; "
                + about + " <{uri}> ; ?fp ?fo }} }};")
    for fact_type, about in fact_shapes:
        clauses.append(
            "DELETE {{ ?f ?fp ?fo }} WHERE {{ ?f a " + fact_type + " ; "
            + about + " <{uri}> ; ?fp ?fo }};")

    clauses += [
        "DELETE {{ <{uri}> ?p ?o }} WHERE {{ <{uri}> ?p ?o }};",
        "DELETE {{ ?s ?p <{uri}> }} WHERE {{ ?s ?p <{uri}> }};",
    ]
    for graph in graph_uris:
        clauses.append(
            "DELETE {{ GRAPH <" + graph + "> {{ <{uri}> ?p ?o }} }} "
            "WHERE {{ GRAPH <" + graph + "> {{ <{uri}> ?p ?o }} }};"
        )
        clauses.append(
            "DELETE {{ GRAPH <" + graph + "> {{ ?s ?p <{uri}> }} }} "
            "WHERE {{ GRAPH <" + graph + "> {{ ?s ?p <{uri}> }} }};"
        )
    return "\n".join(clauses).format(uri=esc_uri)


def _sparql_select(sparql):
    """Run a SPARQL SELECT on Oxigraph, return list of binding dicts.

    The query is graph-scoped first (see ``_graph_scoped``) so CM048's
    named-graph triples are on the read path alongside CM041's
    default-graph ones.
    """
    req = urllib.request.Request(
        OXIGRAPH_URL.rstrip("/") + "/query",
        data=_graph_scoped(sparql).encode("utf-8"),
        headers={
            "Content-Type": "application/sparql-query",
            "Accept": "application/sparql-results+json",
        },
    )
    resp = _store_urlopen(req, timeout=30)
    data = json.loads(resp.read())
    return [{k: v["value"] for k, v in b.items()}
            for b in data.get("results", {}).get("bindings", [])]


def _sparql_update(sparql):
    """Run a SPARQL UPDATE (DELETE WHERE / INSERT) on Oxigraph.

    Returns when Oxigraph responds with 200 or 204 No Content. Lets
    urllib.error.HTTPError propagate on 4xx/5xx so callers can decide
    how to degrade.
    """
    req = urllib.request.Request(
        OXIGRAPH_URL.rstrip("/") + "/update",
        data=sparql.encode("utf-8"),
        headers={"Content-Type": "application/sparql-update"},
        method="POST",
    )
    _store_urlopen(req, timeout=30)


# Control characters that must never reach a SPARQL literal. We reject the
# input outright rather than silently stripping, so a caller sending a
# control byte gets a clear validation error instead of mangled data.
_SPARQL_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _sparql_escape_literal(value):
    """Escape a Python string so it is safe inside a double-quoted SPARQL
    literal (``"..."``).

    This is the single load-bearing defence against SPARQL injection on
    the user-asserted-fact write path: every user-supplied string flows
    through here before it is interpolated into a SPARQL UPDATE. A naive
    f-string would let a value such as ``foo" . <x> <y> <z> . #`` break out
    of the literal and inject arbitrary triples.

    Per the SPARQL 1.1 grammar (STRING_LITERAL with ECHAR), inside a
    double-quoted literal we must escape backslash and double-quote, and
    represent the line-structural characters (newline, carriage return,
    tab) with their backslash escapes -- a raw newline is not permitted in
    a single-line STRING_LITERAL. Backslash is escaped FIRST so we do not
    double-process the escapes we introduce afterwards.

    Returns the escaped string (without the surrounding quotes). The caller
    is expected to have already length-checked and control-char-rejected
    the value via ``_validate_asserted_string``; this function is a pure
    escaper and does not validate.
    """
    if value is None:
        return ""
    s = str(value)
    s = s.replace("\\", "\\\\")   # backslash first
    s = s.replace('"', '\\"')     # then double-quote
    s = s.replace("\r", "\\r")
    s = s.replace("\n", "\\n")
    s = s.replace("\t", "\\t")
    return s


def _validate_asserted_string(value, *, field, required=True, max_len=200):
    """Validate + normalise a user-supplied string for the assert path.

    Returns ``(cleaned, None)`` on success or ``(None, error_dict)`` on
    failure, where ``error_dict`` is a ready-to-return ``{"error": ...}``
    body. Rules:

      - Must be a string (or None when ``required`` is False).
      - Stripped of surrounding whitespace.
      - Non-empty when ``required``.
      - No control characters (defence in depth alongside the SPARQL
        escaper -- a control byte is rejected, never silently stripped).
      - No longer than ``max_len`` characters (after stripping).
    """
    if value is None:
        if required:
            return None, {"error": f"'{field}' is required."}
        return "", None
    if not isinstance(value, str):
        return None, {"error": f"'{field}' must be a string."}
    cleaned = value.strip()
    if required and not cleaned:
        return None, {"error": f"'{field}' must not be empty."}
    if len(cleaned) > max_len:
        return None, {
            "error": f"'{field}' too long (max {max_len} characters)."
        }
    if _SPARQL_CONTROL_CHARS.search(cleaned):
        return None, {
            "error": f"'{field}' contains disallowed control characters."
        }
    return cleaned, None


# Wiki-recompile queue lives under ~/.ostler/queue/. The customer install
# (CM051) creates this directory. The daily wiki-recompile LaunchAgent
# picks up `wiki_recompile_pending` and triggers a rebuild.
_RECOMPILE_QUEUE_DIR = Path(
    os.environ.get("OSTLER_QUEUE_DIR", os.path.expanduser("~/.ostler/queue"))
)

# Slug = lowercase ASCII letters, digits, hyphens. Max 80 chars (matches
# the ceiling in _wiki_slug). Rejects path-traversal seeds, SPARQL
# injection seeds, Qdrant filter abuse, and the empty string.
_SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,79}$")


# Privacy handling is delegated wholesale to the canonical pwg_privacy
# helper (fail-closed L3 doctrine, single source of truth). These names are
# kept as thin, back-compat wrappers so every existing call site and the
# test suite route through the ONE helper rather than a second copy.


def _qdrant_fact_is_explicit_l3(fact, destination=None):
    """Deprecated shim -> pwg_privacy.is_l3 (fail-closed).

    Historically this returned True only on an *explicit* L3 tag and the
    caller KEPT everything else (fail-OPEN on a missing/garbage tag -- the
    leak Archie caught). It now delegates to the fail-closed doctrine: a
    fact is "L3 for hiding purposes" whenever it carries no parseable,
    non-L3 clearance of its own. Kept only for call-site/back-compat.
    """
    return _pr.outbound_hidden(fact, destination=destination)


def _filter_qdrant_facts(facts, owner_level=None, destination=None):
    """Fail-closed L3 filter for a Qdrant person payload's ``facts`` field.

    Read-side guard for people_search(). The /people/search reader copies
    the Qdrant `people` payload's `facts` field verbatim into the response
    and no downstream consumer re-checks privacy on the bare list. Today no
    writer populates that field (audited across the six Qdrant
    people-writers, 2026-07-13), but the reader explicitly SELECTs it in
    `with_payload.include` and the people-writers SPARQL over `pwg:Person`
    WITHOUT selecting `pwg:privacyLevel` -- so the moment any writer
    flattens Oxigraph facts into this payload, an untagged (or L3-tagged)
    fact would serialise in cleartext here.

    FAIL-CLOSED (operator doctrine, Archie F8): only a fact carrying its
    own explicit, parseable L0/L1/L2 clearance survives. A missing / empty
    / unparseable tag -- including a bare-string fact whose tag was lost in
    flattening -- is dropped. ``owner_level`` is not passed on this path by
    default: a denormalised Qdrant blob is not a trustworthy place to
    inherit a coarse person-level clearance from, so each fact must clear
    itself. Non-list shapes are dropped whole (un-auditable).
    """
    return _pr.outbound_filter(facts, owner_level, destination)


# 133 outbound rule (Archie, 2026-11-16): anything served to the assistant for
# channel replies or briefs, or sent off the box, passes ONLY L1, L2 and
# untagged. L0 (owner-private on the PWG scale), L3 and any value that does
# not parse are withheld. Untagged passes, as these readers always did.


def _outbound_level_ok(record, destination=None):
    """True when a person or debt record may be served to ``destination``
    (the shared table; untagged = L3, owner_local only)."""
    return pwg_privacy.outbound_ok(
        record, destination=destination or pwg_privacy.DEFAULT_DESTINATION)


def _fact_outbound_ok(fact, destination=None):
    """True when one fact may leave the box (outbound table, Hub route).

    A fact with no tag is refused: it is L3 under the canonical rule.
    """
    if not isinstance(fact, dict):
        return False
    return pwg_privacy.outbound_ok(
        fact, destination=destination or pwg_privacy.DEFAULT_DESTINATION)


def people_search(query, limit=10, timeout=30, destination=None):
    """Semantic search across the Qdrant people collection.

    ``timeout`` is ONE budget for the embed and the Qdrant search together,
    not a per-call allowance, so a caller with a deadline can rely on it.
    Raises TimeoutError when the budget runs out.
    """
    import time as _time
    _deadline = _time.monotonic() + timeout
    vector = _embed_text(query, timeout=timeout)
    _left = _deadline - _time.monotonic()
    if _left <= 0:
        raise TimeoutError("people_search budget of %ss spent on the embed" % timeout)
    body = json.dumps({
        "vector": vector,
        "limit": limit,
        "with_payload": {"include": [
            "display_name", "organization", "job_title", "relationship",
            "how_we_met", "phones", "emails", "facts", "last_contact",
            "contact_type", "person_uri", "privacy_level",
        ]},
        "filter": {"must": [
            # `any`, NOT `value`. Until 2026-08-14 the Qdrant payload was written
            # with a hardcoded contact_type of "person" for every record, so this
            # filter matched everything and excluded nothing -- it read as a filter
            # while doing no work. The payload now carries the REAL classification,
            # which makes this clause bite for the first time.
            # It must therefore admit `unclassified` explicitly. 497 of 6,481
            # records on the v1.0.26 box had no contactType at all; matching only
            # "person" would silently delete every contact the classifier could not
            # place from the People tab -- the same half-landed change, pointed the
            # other way.
            {"key": "contact_type",
             "match": {"any": ["person", "unclassified"]}}
        ]},
    }).encode()
    req = urllib.request.Request(
        QDRANT_URL.rstrip("/") + "/collections/people/points/search",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    resp = _store_urlopen(req, timeout=_left)
    data = json.loads(resp.read())

    # Qdrant payload keys are stored in American English ("organization",
    # "job_title") for historical reasons. The JSON API surface is British
    # English ("organisation", "role") and always includes a "slug" so the
    # iOS companion can use it as its Identifiable id. See #ARCH-01 in
    # HR015/ARCHITECTURE_DRIFT.md.
    _SEARCH_PAYLOAD_TO_API = (
        ("organization", "organisation"),
        ("job_title",    "role"),
        ("relationship", "relationship"),
        ("last_contact", "last_contact"),
    )

    results = []
    for pt in data.get("result", []):
        p = pt.get("payload", {})
        # SHARED RULE B: human name > email > phone, same as people_list.
        dn = _best_display_name(
            p.get("display_name", ""), p.get("given_name"), p.get("family_name"),
            p.get("emails") or [],
        )
        # Hide WhatsApp JIDs, short codes and (uncarded) alphanumeric sender
        # IDs from the People list / search results (a phone-only person is
        # SHOWN, provisional). SHARED RULE A: a carded name always shows.
        # Render-time filter only; the Qdrant point is never deleted. Ref #664.
        if _is_nameless_name(dn, has_card=bool((p.get("icloud_uid") or "").strip()),
                             handles=list(p.get("phones") or []) + list(p.get("emails") or [])):
            continue
        # F7 (walk #16): the same human-evidence test people_list applies, so a
        # sender id or bulk mailbox is not found by search either.
        if _is_non_human_person(p, dn):
            continue
        # Person-level gate for the declared destination (the shared table).
        # An untagged person is canonical L3 (the 133 untagged rule is retired,
        # Archie 2026-11-17): owner_local only, labelled; withheld elsewhere.
        if not _outbound_level_ok(p, destination):
            continue
        entry = {
            "name": dn,
            "slug": _wiki_slug(dn),
            "score": round(pt.get("score", 0), 3),
            "wiki_url": f"{WIKI_BASE_URL}/People/{_wiki_slug(dn)}/",
            **_pr.label_for(p, None, destination),
        }
        if _is_provisional_phone_name(dn):
            entry["provisional_name"] = True
        # Emit the stable person_uri so consumers (pwg_people dedup #6, the
        # citation slug->uri chain #4) can key on identity, not display name.
        if p.get("person_uri"):
            entry["person_uri"] = p["person_uri"]
        for src_key, api_key in _SEARCH_PAYLOAD_TO_API:
            if p.get(src_key):
                entry[api_key] = p[src_key]
        # Fail-closed L3 filter: the Qdrant `facts` payload is copied
        # verbatim into the response with no downstream privacy re-check.
        # Drop explicit-L3 facts, keep untagged. See _filter_qdrant_facts.
        facts = _filter_qdrant_facts(p.get("facts"), destination=destination)
        # Outbound: each fact is checked against the outbound table here
        # (canonical L0 served, unmigrated L0 withheld by legacy_l0_guard).
        facts = [f for f in facts if _fact_outbound_ok(f, destination)]
        if facts:
            entry["facts"] = facts
        results.append(entry)
    return {"query": query, "results": results, "count": len(results)}


# ── Coach observations (CM048 tier 3) ────────────────────────────────

class CoachDbError(RuntimeError):
    """The coach DB exists but is unreadable (no key, wrong key, no table).
    Surfaced as a 500, never as an empty observation list."""


def _coach_db_is_plaintext(path) -> bool:
    """True when the file starts with the plaintext SQLite header."""
    try:
        with open(path, "rb") as fh:
            return fh.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def coach_recent(user_id=None, hours=168, limit=10):
    """Return recent coaching observations from the SQLite DB.

    Defaults to last 7 days (168 hours). Each observation contains
    what_went_well, what_to_work_on, tip, and conversation context.

    Productisation guard (rebrand sweep PR-2 / audit P1-6): a
    silently-defaulted ``user_id`` was Andy's instance name; on a
    customer Hub the same default would scope queries to a
    non-existent user and return empty results without warning.
    Callers must now pass an explicit ``user_id`` (the Flask route
    layer pulls it from the request, and CLI / test fixtures pass
    explicit values).
    """
    if not user_id:
        raise ValueError("user_id is required")
    # An absent file at the WRITER'S path is a fresh box: CM048 creates the
    # db on the first observation, and the context-refresh generator polls
    # this endpoint every tick and counts non-200 as a failure. Say so
    # explicitly (db_state) rather than looking like "nothing observed".
    # A file that exists but cannot be read stays a loud error below.
    if not COACH_DB.exists():
        return {
            "observations": [],
            "db_state": "absent",
            "note": f"coach database not yet created at {COACH_DB}",
        }
    # A 0-byte file is a database nothing has initialised yet (an early
    # caller connected to the path before the installer or the writer laid
    # the schema down). There is nothing in it to read, and opening it with
    # a key would only make sqlcipher3 report "no such table". Same declared
    # empty as an absent file, never a 500.
    try:
        _coach_db_size = COACH_DB.stat().st_size
    except OSError:
        _coach_db_size = None
    if _coach_db_size == 0:
        return {
            "observations": [],
            "count": 0,
            "db_state": "empty",
            "note": f"coach database at {COACH_DB} is empty (not yet initialised)",
        }

    cutoff = (datetime.utcnow() - timedelta(hours=hours)).isoformat()

    # A missing key against an encrypted file must be LOUD too.
    if not _ENCRYPTION_KEY and not _coach_db_is_plaintext(COACH_DB):
        msg = (
            f"coach database {COACH_DB} is encrypted but no database key "
            "reached ical-server (OSTLER_DB_KEY / resolved key is empty)"
        )
        print(f"ERROR: {msg}", file=sys.stderr, flush=True)
        raise CoachDbError(msg)

    conn = None
    try:
        if _ENCRYPTION_KEY:
            conn = _secure_connect(str(COACH_DB), _ENCRYPTION_KEY)
        else:
            _warn_plaintext_once(str(COACH_DB))
            conn = sqlite3.connect(str(COACH_DB))
        conn.row_factory = _row_factory_for(conn)
        rows = conn.execute(
            "SELECT * FROM observations "
            "WHERE user_id = ? AND observed_at > ? "
            "ORDER BY observed_at DESC LIMIT ?",
            (user_id, cutoff, limit),
        ).fetchall()
    except Exception as exc:
        # A keyed database that opened and simply has no observations table
        # yet is a fresh install where nothing has been coached (a one-speaker
        # capture is a memo and is never coached). Declared empty, 200. Every
        # other failure (wrong key "file is not a database", corruption, no
        # sqlcipher) stays a loud CoachDbError and a 500.
        if "no such table: observations" in str(exc):
            return {
                "observations": [],
                "count": 0,
                "db_state": "no_table",
                "note": f"coach database at {COACH_DB} has no observations yet",
            }
        msg = f"coach database {COACH_DB} could not be read: {exc}"
        print(f"ERROR: {msg}", file=sys.stderr, flush=True)
        raise CoachDbError(msg) from exc
    finally:
        if conn is not None:
            conn.close()

    observations = []
    for row in rows:
        obs = dict(row)
        # Parse JSON fields
        for json_field in ("what_went_well_json", "what_to_work_on_json",
                           "tip_json", "tags_json", "flags_json"):
            raw = obs.pop(json_field, None)
            clean_key = json_field.replace("_json", "")
            if raw:
                try:
                    obs[clean_key] = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    obs[clean_key] = raw
            else:
                obs[clean_key] = None
        observations.append(obs)

    return {"observations": observations, "count": len(observations)}


# ── Conversation processing (CM048 tier 1) ───────────────────────────

# Placed here, BEFORE _conversation_process_background, rather than
# between it and api_conversation_process: several tests (e.g.
# tests/test_vendored_conversation_process_failure_reason.py,
# tests/test_conversation_process_metadata_conversation_id.sh) extract
# _conversation_process_background's body by slicing from its own def
# line to the NEXT top-level 'def '/'class ' line, on the assumption
# that nothing else sits in that gap. A module-level statement placed
# there gets silently captured into the extracted snippet; the failure
# mode is a NameError in a wholly unrelated test once SOMETHING in that
# gap uses a name the extractor's minimal exec namespace never binds.
_MEETING_ID_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_MEETING_ID_SLUG_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _is_safe_meeting_id(meeting_id):
    """True when meeting_id is a UUID or a plain slug with no path
    characters (no '/', '.', or whitespace). Guards metadata.meeting_id
    -- the per-session id the iOS/Watch capture app attaches -- before
    it is used as a processing-directory name.
    """
    if not isinstance(meeting_id, str) or not meeting_id:
        return False
    return bool(
        _MEETING_ID_UUID_RE.match(meeting_id)
        or _MEETING_ID_SLUG_RE.match(meeting_id)
    )


def _resolve_fallback_conversation_id(base_id, transcript):
    """Collision guard for the legacy date+speaker-label id scheme.

    That scheme is not unique across same-day, same-speaker-label
    captures (e.g. two Watch recordings both labelled s1 on the same
    date) -- CM051 v1.0.107 candidate #10: the second overwrote the
    first's raw transcript, CM048 then skipped it as already complete,
    and the Hub still returned 202 so the app deleted its copy. Silent
    data loss.

    If base_id already holds a DIFFERENT raw transcript, this is a
    distinct conversation and must not overwrite it: return a suffixed
    id instead. A resend of the identical transcript is the same
    conversation re-posted and reuses base_id (idempotent, no
    duplicate).
    """
    base_dir = _safe_conversation_dir(base_id)
    if base_dir is None:
        return base_id
    existing = base_dir / "00_raw_transcript.md"
    if not existing.exists():
        return base_id
    try:
        existing_text = existing.read_text(encoding="utf-8")
    except OSError:
        existing_text = None
    if existing_text == transcript:
        return base_id
    return f"{base_id}_{uuid.uuid4().hex[:6]}"


def _invoke_pwg_convo(args, timeout=900):
    """Invoke the pwg-convo CLI (CM048) as a subprocess.

    Centralises the subprocess pattern so every caller within this
    process uses the same binary discovery + timeout + capture rules.
    Returns subprocess.CompletedProcess. Raises FileNotFoundError if
    pwg-convo is not on PATH (caller decides how to surface that).
    """
    return subprocess.run(
        [PWG_CONVO_BIN, *args],
        capture_output=True, text=True, timeout=timeout,
    )


def _conversation_process_background(conversation_id, transcript, metadata):
    """Run CM048 processing in a background thread.

    Saves the raw transcript + metadata to the state directory, then
    invokes the CM048 processor. Updates state.json on completion or
    failure.

    Invokes the pwg-convo CLI installed by CM051 install.sh phase 3.10b
    at /usr/local/bin/pwg-convo (overridable via PWG_CONVO_BIN env
    var). The CLI runs src.processor.process() with the full pipeline
    (classify, enrich, signals, coach, facts, sinks).
    """
    state_dir = _safe_conversation_dir(conversation_id)
    if state_dir is None:
        return
    state_dir.mkdir(parents=True, exist_ok=True)

    # Save raw transcript
    (state_dir / "00_raw_transcript.md").write_text(transcript, encoding="utf-8")

    # Save metadata. CM048's CLI (src/cli.py cmd_process) rejects any
    # metadata.json that lacks a truthy ``conversation_id`` with exit
    # code 2 ("metadata.json must include a conversation_id"). The
    # caller (api_conversation_process) already derives the canonical
    # conversation_id but historically only passed it as the state-dir
    # name, never into the metadata dict, so every POSTed transcript
    # (e.g. the iOS Watch path) failed at the processor hop and was
    # silently dropped after the raw-file write. Inject it here so the
    # persisted metadata always satisfies the processor contract.
    # Default channel to "spoken" so an iOS/CM042 transcript routes
    # through CM048's spoken channel adapter when the caller omits it.
    metadata_out = dict(metadata)
    metadata_out["conversation_id"] = conversation_id
    metadata_out.setdefault("channel", "spoken")
    (state_dir / "00_metadata.json").write_text(
        json.dumps(metadata_out, indent=2, default=str), encoding="utf-8"
    )

    # Initial state
    state = {
        "conversation_id": conversation_id,
        "created_at": datetime.utcnow().isoformat() + "Z",
        "last_updated_at": datetime.utcnow().isoformat() + "Z",
        "current_step": "00_raw",
        "completed_steps": ["00_raw"],
        "failed_step": None,
        "failure_reason": None,
        "retry_count": 0,
        "prompt_versions": {},
        "sink_idempotency_keys": {},
    }
    (state_dir / "state.json").write_text(
        json.dumps(state, indent=2), encoding="utf-8"
    )

    # Invoke pwg-convo (CM048) as a CLI subprocess.
    transcript_path = str(state_dir / "00_raw_transcript.md")
    metadata_path = str(state_dir / "00_metadata.json")

    # CM051 walk #5, second finding: 4 of 18 cold-install conversations
    # failed_step="processor" with identical metadata shape and no
    # deterministic cause. Re-running the SAME saved input (alone, and
    # concurrently in the same 4-at-once shape as the original dispatch) on
    # the walk box succeeded every time -- the input is provably
    # processable, so this is not "legitimately unprocessable" input and
    # must not be marked skipped. All 4 were created in the SAME second (a
    # cold-install backfill burst) and crashed during the FIRST or SECOND
    # Ollama call, which is exactly the window in which a cold install is
    # also still pulling/loading the Ollama model for the first time and
    # running its own setup steps -- contention this process cannot see or
    # wait out. There is no tick that re-dispatches a failed conversation
    # (CM052's cli.py ~446-481: a successful POST watermarks the
    # conversation regardless of whether this background processor later
    # fails it), so without a retry HERE a transient cold-start failure is
    # permanent. A bounded, same-process retry is the smallest fix that
    # does not touch CM052: one retry, after a short backoff, ONLY on the
    # subprocess actually failing or timing out -- never on FileNotFoundError
    # or another setup exception, which is deterministic and retrying it
    # would just double the wait.
    max_attempts = 2
    retry_delay_seconds = 15
    attempt = 0
    while attempt < max_attempts:
        attempt += 1
        is_last_attempt = attempt >= max_attempts
        try:
            result = _invoke_pwg_convo(
                ["process", transcript_path, metadata_path],
                timeout=900,  # 15 min max
            )
            if result.returncode == 0:
                state["current_step"] = "completed"
                state["retry_count"] = attempt - 1
                state["last_updated_at"] = datetime.utcnow().isoformat() + "Z"
                break
            if not is_last_attempt:
                import time
                time.sleep(retry_delay_seconds)
                continue
            state["failed_step"] = "processor"
            # CM051 walk #5: this read result.stderr[:500] -- the FIRST 500
            # characters. A crashing subprocess writes its INFO-level
            # progress logging first and any traceback/exception message
            # LAST, so the head of a long stderr stream is the least
            # interesting part and the actual reason is exactly what gets
            # cut off. Measured on a cold v1.0.107 install: every
            # "processor"-failed conversation's failure_reason ended
            # mid-log-line (".../src.processor: Enriching 2026-10-03_0e")
            # because stderr ran well past 500 characters of ordinary
            # logging before the real error ever printed -- the recorded
            # "reason" was in every case not a reason at all. Take the TAIL
            # instead, where a traceback actually lives.
            state["failure_reason"] = result.stderr[-500:] or "Non-zero exit"
            state["retry_count"] = attempt - 1
            state["last_updated_at"] = datetime.utcnow().isoformat() + "Z"
        except FileNotFoundError:
            # pwg-convo not on PATH. CM048 not installed (or install.sh
            # 3.10b was skipped via --allow-plaintext). Deterministic --
            # not retried. Log + surface as a failed step rather than
            # crashing the whole assistant_api process; the rest of the
            # API remains usable.
            state["failed_step"] = "processor"
            state["failure_reason"] = (
                "Conversation processing service (pwg-convo) is not "
                "installed. Re-run the Ostler installer or set "
                "PWG_CONVO_BIN to its path."
            )
            state["retry_count"] = attempt - 1
            state["last_updated_at"] = datetime.utcnow().isoformat() + "Z"
            break
        except subprocess.TimeoutExpired:
            if not is_last_attempt:
                continue  # the 900s wait was itself the backoff
            state["failed_step"] = "processor"
            state["failure_reason"] = "Processing timed out (15 min limit)"
            state["retry_count"] = attempt - 1
            state["last_updated_at"] = datetime.utcnow().isoformat() + "Z"
        except Exception as exc:
            # Not retried: a setup/config exception is deterministic, so a
            # retry would only reproduce it after an extra wait.
            state["failed_step"] = "processor"
            state["failure_reason"] = str(exc)[:500]
            state["retry_count"] = attempt - 1
            state["last_updated_at"] = datetime.utcnow().isoformat() + "Z"
            break

    if state.get("failed_step"):
        _preserve_cm048_progress(state_dir, state)
    (state_dir / "state.json").write_text(
        json.dumps(state, indent=2), encoding="utf-8"
    )


# ── Failed-conversation auto retry (v1.0.107 #11, Andy: "nothing lost") ──────
#
# Measured on the walk box: 2 of 129 conversations failed at the processor
# step. The one in-process retry above was spent (retry_count=1), the raw
# transcript and metadata survived on disk, and the only thing that resumes
# them is the manual ``pwg-convo retry-all`` -- which nothing schedules and a
# customer cannot run. They sat failed forever and the hydration panel showed
# needs_attention with no way out.
#
# This is the scheduled retry. A daemon thread in THIS process (it already
# owns dispatch, PROCESSING_DIR and the CM048 invocation) sweeps every
# CONVERSATION_RETRY_SWEEP_SECONDS for conversations whose state.json carries a
# failed_step and re-runs the same ``src.cli process`` call the original
# dispatch used, on a backoff of 15 min, 1 h, 6 h, then daily, capped at
# CONVERSATION_RETRY_MAX_ATTEMPTS.
#
# Bookkeeping lives in a SIDECAR (auto_retry.json) beside state.json, never in
# state.json: CM048's PipelineState.from_dict is ``cls(**data)`` and rejects an
# unknown key, so a new field there would crash every resume.
#
# Nothing here deletes anything. The raw transcript, the metadata and every
# CM048 artefact are only ever READ on a retry; the only file removed is the
# sidecar, and only after the conversation has actually completed.

CONVERSATION_RETRY_SIDECAR = "auto_retry.json"
CONVERSATION_RETRY_BACKOFF_SECONDS = (15 * 60, 60 * 60, 6 * 3600, 24 * 3600)
CONVERSATION_RETRY_MAX_ATTEMPTS = 8
CONVERSATION_RETRY_SWEEP_SECONDS = 300
CONVERSATION_RETRY_MAX_PER_SWEEP = 3
CONVERSATION_RETRY_TIMEOUT_SECONDS = 900
# Walk #27: 29 conversations timed out in one busy hour. A retry started
# while new conversations are still being processed, or while the machine is
# loaded, joins the same queue for the model and times out again, spending an
# attempt. So a sweep only runs when the machine is quiet.
CONVERSATION_RETRY_MAX_LOAD_PER_CORE = 0.75
CONVERSATION_RETRY_GAVE_UP_MESSAGE = (
    "couldn't process, will retry on the next update"
)
_CONVERSATION_RETRY_LOCK = threading.Lock()
# Conversation ids whose first dispatch is still running in this process. The
# CM048 subprocess writes a failed_step to state.json after EACH failed
# attempt, so mid-dispatch (between its own two attempts) a conversation looks
# failed while it is not finished; the sweeper must not start a second run.
_CONVERSATIONS_IN_FLIGHT = set()
_CONVERSATIONS_IN_FLIGHT_LOCK = threading.Lock()


def _conversation_process_tracked(conversation_id, transcript, metadata):
    with _CONVERSATIONS_IN_FLIGHT_LOCK:
        _CONVERSATIONS_IN_FLIGHT.add(conversation_id)
    try:
        _conversation_process_background(conversation_id, transcript, metadata)
    finally:
        with _CONVERSATIONS_IN_FLIGHT_LOCK:
            _CONVERSATIONS_IN_FLIGHT.discard(conversation_id)


def _conversation_retry_backoff(attempts_made):
    """Seconds to wait before the next automatic attempt, given how many the
    scheduler has already made. Past the table it stays at the last (daily)."""
    table = CONVERSATION_RETRY_BACKOFF_SECONDS
    return table[min(max(int(attempts_made), 0), len(table) - 1)]


def _retry_parse_iso(stamp):
    try:
        text = str(stamp or "").replace("Z", "+00:00")
        out = datetime.fromisoformat(text)
        if out.tzinfo is None:
            out = out.replace(tzinfo=timezone.utc)
        return out
    except Exception:
        return None


def _retry_code_stamp():
    """Changes when the installed ical-server.py changes (an app update), so a
    conversation that gave up is re-armed once per update, not once per boot."""
    try:
        return str(int(os.path.getmtime(__file__)))
    except Exception:
        return "unknown"


def _read_retry_sidecar(state_dir):
    try:
        data = json.loads((Path(state_dir) / CONVERSATION_RETRY_SIDECAR)
                          .read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_retry_sidecar(state_dir, data):
    """Atomic: a crash mid-write must not leave a half file that reads as
    'no sidecar' and silently resets the attempt count."""
    state_dir = Path(state_dir)
    data = dict(data)
    data["code_stamp"] = _retry_code_stamp()
    tmp = state_dir / (CONVERSATION_RETRY_SIDECAR + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, state_dir / CONVERSATION_RETRY_SIDECAR)


def _read_state_json(state_dir):
    try:
        data = json.loads((Path(state_dir) / "state.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _conversation_retry_error_class(reason):
    """The exception CLASS only, from a CM048 failure_reason
    ('EXHAUSTED: ReadTimeout: ...'). Never the message, which can carry text."""
    m = re.search(r"(?m)^(?:EXHAUSTED|PERMANENT): ([A-Za-z_][\w.]*):", str(reason or ""))
    return m.group(1) if m else None


def _preserve_cm048_progress(state_dir, state):
    """Called just before the dispatcher overwrites state.json on failure.

    The overwrite used to wipe CM048's own record: its completed_steps (so a
    retry re-ran finished steps) and its real failed step / exception class
    (so the cause of every failure was unrecoverable -- the walk-box failures
    could be traced only to 'Step 01_classify failed (after 3 retries)').
    Keep the completed steps in state.json (a known key) and put the cause in
    the sidecar (an unknown key there would break PipelineState.from_dict)."""
    disk = _read_state_json(state_dir)
    if not disk:
        return
    steps = disk.get("completed_steps")
    if isinstance(steps, list) and steps:
        merged = list(state.get("completed_steps") or [])
        merged += [s for s in steps if s not in merged]
        state["completed_steps"] = merged
    side = _read_retry_sidecar(state_dir)
    if disk.get("failed_step"):
        side["cm048_failed_step"] = str(disk.get("failed_step"))
        side["cm048_error_class"] = _conversation_retry_error_class(
            disk.get("failure_reason"))
        side.setdefault("attempts", 0)
        side.setdefault("gave_up", False)
        try:
            _write_retry_sidecar(state_dir, side)
        except OSError:
            pass


def _conversation_retry_status(state_dir, st):
    """'retrying' (failed, within the cap), 'gave_up' (cap spent), or None."""
    if not (st or {}).get("failed_step"):
        return None
    side = _read_retry_sidecar(state_dir)
    if side.get("gave_up"):
        return "gave_up"
    return "retrying"


def _conversation_retry_due_at(state_dir, st):
    """When the next automatic attempt is due (aware datetime), or None."""
    side = _read_retry_sidecar(state_dir)
    nxt = _retry_parse_iso(side.get("next_retry_at"))
    if nxt is not None:
        return nxt
    base = _retry_parse_iso(side.get("last_attempt_at")) or \
        _retry_parse_iso((st or {}).get("last_updated_at"))
    if base is None:
        return datetime.now(timezone.utc)
    return base + timedelta(seconds=_conversation_retry_backoff(side.get("attempts", 0)))


def _run_cm048_retry(transcript_path, metadata_path):
    """Same invocation as the original dispatch. Returns the CompletedProcess."""
    return _invoke_pwg_convo(
        ["process", transcript_path, metadata_path],
        timeout=CONVERSATION_RETRY_TIMEOUT_SECONDS,
    )


def _retry_one_conversation(state_dir, runner=None, now=None):
    """Re-run one failed conversation from its saved raw inputs.

    Returns 'recovered', 'failed', 'gave_up' or 'skipped'. Never deletes
    anything but the sidecar of a conversation that has just completed."""
    runner = runner or _run_cm048_retry
    state_dir = Path(state_dir)
    now = now or datetime.now(timezone.utc)
    transcript = state_dir / "00_raw_transcript.md"
    metadata = state_dir / "00_metadata.json"
    side = _read_retry_sidecar(state_dir)
    attempts = int(side.get("attempts", 0) or 0)

    error_class = None
    ok = False
    if not transcript.is_file() or not metadata.is_file():
        error_class = "MissingRawInput"
    else:
        try:
            result = runner(str(transcript), str(metadata))
            ok = result.returncode == 0
            if not ok:
                disk = _read_state_json(state_dir) or {}
                error_class = (_conversation_retry_error_class(disk.get("failure_reason"))
                               or "NonZeroExit")
                if disk.get("failed_step"):
                    side["cm048_failed_step"] = str(disk["failed_step"])
        except subprocess.TimeoutExpired:
            error_class = "TimeoutExpired"
        except Exception as exc:
            error_class = type(exc).__name__

    if ok:
        disk = _read_state_json(state_dir)
        if disk is not None and disk.get("failed_step"):
            # CM048 exited 0 but left a failed marker: do not trust it either way.
            ok = False
            error_class = "FailedMarkerAfterSuccess"
    if ok:
        try:
            (state_dir / CONVERSATION_RETRY_SIDECAR).unlink()
        except FileNotFoundError:
            pass
        return "recovered"

    attempts += 1
    side.update({
        "attempts": attempts,
        "last_attempt_at": now.isoformat(),
        "last_error_class": error_class,
        "next_retry_at": (now + timedelta(
            seconds=_conversation_retry_backoff(attempts))).isoformat(),
        "gave_up": attempts >= CONVERSATION_RETRY_MAX_ATTEMPTS
                   or error_class == "MissingRawInput",
    })
    _write_retry_sidecar(state_dir, side)
    return "gave_up" if side["gave_up"] else "failed"


def _conversation_retry_busy_reason():
    """Why the machine is too busy for a retry now, or None when quiet.

    Two signals: a first dispatch still running in this process (the busy
    hour itself, visible even when the model runs on the GPU and the CPU looks
    idle), and the one-minute load average per core."""
    with _CONVERSATIONS_IN_FLIGHT_LOCK:
        if _CONVERSATIONS_IN_FLIGHT:
            return "processing"
    try:
        load1 = os.getloadavg()[0]
    except (AttributeError, OSError):
        return None
    if load1 / max(os.cpu_count() or 1, 1) > CONVERSATION_RETRY_MAX_LOAD_PER_CORE:
        return "load"
    return None


def _conversation_retry_sweep(now=None, runner=None, limit=None):
    """One pass: retry every failed conversation whose backoff has elapsed.

    Counts only (no ids, no text). Single-flight: a second concurrent sweep
    returns immediately rather than running Ollama twice."""
    now = now or datetime.now(timezone.utc)
    limit = CONVERSATION_RETRY_MAX_PER_SWEEP if limit is None else limit
    counts = {"checked": 0, "due": 0, "recovered": 0, "failed": 0,
              "gave_up": 0, "skipped": 0, "busy": 0}
    if not _CONVERSATION_RETRY_LOCK.acquire(blocking=False):
        counts["skipped"] = -1
        return counts
    try:
        if _conversation_retry_busy_reason():
            # Nothing is spent: no attempt, no sidecar. The next tick looks again.
            counts["busy"] = 1
            return counts
        if not PROCESSING_DIR.exists():
            return counts
        due = []
        for d in sorted(PROCESSING_DIR.iterdir()):
            st = _read_state_json(d) if d.is_dir() else None
            if not st or not st.get("failed_step"):
                continue
            counts["checked"] += 1
            with _CONVERSATIONS_IN_FLIGHT_LOCK:
                if d.name in _CONVERSATIONS_IN_FLIGHT:
                    continue
            if _read_retry_sidecar(d).get("gave_up"):
                continue
            when = _conversation_retry_due_at(d, st)
            if when is not None and now >= when:
                due.append(d)
        counts["due"] = len(due)
        for d in due[:max(limit, 0)]:
            outcome = _retry_one_conversation(d, runner=runner, now=now)
            counts[outcome] = counts.get(outcome, 0) + 1
        return counts
    finally:
        _CONVERSATION_RETRY_LOCK.release()


def _conversation_retry_rearm(force=False):
    """Give conversations that spent the cap a fresh set of attempts.

    Called at startup with force=False (re-arms only if the installed server
    changed since the sidecar was written, i.e. 'on the next update') and by
    the manual control with force=True. Returns how many were re-armed."""
    n = 0
    stamp = _retry_code_stamp()
    now = datetime.now(timezone.utc)
    if not PROCESSING_DIR.exists():
        return 0
    for d in sorted(PROCESSING_DIR.iterdir()):
        st = _read_state_json(d) if d.is_dir() else None
        if not st or not st.get("failed_step"):
            continue
        side = _read_retry_sidecar(d)
        if not side.get("gave_up"):
            if force:
                side["next_retry_at"] = now.isoformat()
                _write_retry_sidecar(d, side)
                n += 1
            continue
        if force or side.get("code_stamp") != stamp:
            side.update({"attempts": 0, "gave_up": False,
                         "next_retry_at": now.isoformat()})
            _write_retry_sidecar(d, side)
            n += 1
    return n


def _conversation_retry_loop():
    time_mod = __import__("time")
    time_mod.sleep(60)  # let the server and Ollama settle after boot
    while True:
        try:
            _conversation_retry_sweep()
        except Exception as exc:  # never let the sweeper die
            print(f"[conversation-retry] sweep error: {type(exc).__name__}",
                  file=sys.stderr, flush=True)
        time_mod.sleep(CONVERSATION_RETRY_SWEEP_SECONDS)


def _start_conversation_retry_thread():
    """Re-arm anything that gave up under an older build, then start the
    sweeper. Idempotent per process."""
    if getattr(_start_conversation_retry_thread, "_started", False):
        return None
    _start_conversation_retry_thread._started = True
    try:
        _conversation_retry_rearm(force=False)
    except Exception as exc:
        print(f"[conversation-retry] rearm skipped: {type(exc).__name__}",
              file=sys.stderr, flush=True)
    t = threading.Thread(target=_conversation_retry_loop,
                         name="conversation-retry", daemon=True)
    t.start()
    return t


def api_conversation_retry_failed(payload=None):
    """POST /api/v1/conversation/retry-failed -- the manual control.

    Re-arms every failed conversation (including ones that spent the cap) and
    kicks a sweep now. Counts only."""
    queued = _conversation_retry_rearm(force=True)
    threading.Thread(target=_conversation_retry_sweep, daemon=True).start()
    return {"queued": queued, "status": "accepted"}, 202


def _id_token(value):
    """One id component from a client-supplied value: word characters and
    '-' only (everything else, '/', '.', whitespace, NUL, becomes '_'),
    capped at 64. Keeps a date / type / name out of the path grammar."""
    return re.sub(r"[^\w-]", "_", str(value))[:64]


def _participant_slug_label(participant):
    """Slug part for one participant, whatever shape the producer sent.

    iPhone / Watch send strings (sorted speaker labels). CM052's wire sends
    dicts (``{"id", "display", "role", "handle"}``). This used to call
    ``str.replace`` on every entry, so a dict was a 500
    "'dict' object has no attribute 'replace'" and no CM052 conversation that
    carried participants ever reached CM048 (measured 2026-10-19 with
    tests/test_conversation_process_privacy_passthrough.py on b9e38dd).
    Anything else yields "" and is skipped.
    """
    if isinstance(participant, dict):
        participant = participant.get("display") or participant.get("id") or ""
    if not isinstance(participant, str):
        return ""
    return participant.strip().replace(" ", "_").lower()


def api_conversation_process(payload):
    """Handle POST /api/v1/conversation/process.

    Accepts {transcript, metadata}. Saves raw inputs, spawns background
    processing, returns job_id immediately.

    Rule 0.8: call and meeting transcription is one of the eleven named
    surfaces. Gate BEFORE the pwg-convo probe and before the thread is
    spawned, so an unpaid Hub does not start work it will not finish.
    The recording itself is never touched -- CM042 keeps its own file.
    """
    paused = _subscription_paused("conversation_transcription")
    if paused is not None:
        return paused

    transcript = payload.get("transcript", "")
    metadata = payload.get("metadata", {})

    if not transcript:
        return {"error": "Missing 'transcript' field"}, 400

    # Front-load the CM048-installed check so the caller gets an
    # immediate 503 instead of a queued job that fails later in the
    # background. We probe pwg-convo --help (argparse-provided, exits
    # 0); FileNotFoundError means the binary is not on PATH. Short
    # timeout so a hung pwg-convo never blocks this endpoint.
    try:
        _invoke_pwg_convo(["--help"], timeout=5)
    except FileNotFoundError:
        return {
            "error": "Conversation processing service (pwg-convo) is not "
                     "installed. Re-run the Ostler installer or set "
                     "PWG_CONVO_BIN to its path."
        }, 503
    except (subprocess.TimeoutExpired, subprocess.SubprocessError):
        return {
            "error": "Conversation processing service (pwg-convo) is "
                     "installed but not responding. Check ~/.ostler/logs."
        }, 503

    # Generate conversation_id. metadata.meeting_id is the per-session
    # UUID the iOS/Watch capture app sends with every recording; when
    # present and well-formed it IS the conversation_id, because unlike
    # the date+speaker-label scheme below it is unique per session and
    # never collides across same-day captures sharing a speaker label.
    # Fall back to the old scheme only when meeting_id is absent or
    # fails validation, and guard that fallback against the same
    # collision (see _resolve_fallback_conversation_id).
    meeting_id = metadata.get("meeting_id")
    date = _id_token(metadata.get("date", datetime.utcnow().strftime("%Y-%m-%d")))
    participants = metadata.get("participants", [])
    conv_type = _id_token(metadata.get("type", "conversation"))
    producer_id = metadata.get("conversation_id")
    if meeting_id and _is_safe_meeting_id(meeting_id):
        conversation_id = meeting_id
    elif producer_id and _is_safe_meeting_id(producer_id):
        # A producer with its own STABLE id (CM052's wire sends one on every
        # POST: ``sk-``/``cc-``/``og-``/``ch-`` + hash). It used to be thrown
        # away for the date+participant scheme below, whose collision guard
        # gives a CHANGED re-post (a Slack day that grew, an edited thread)
        # a fresh random suffix, so CM048 wrote a second bundle beside the
        # stale one instead of updating it. Same id rules as meeting_id.
        conversation_id = producer_id
    elif participants:
        labels = [_participant_slug_label(p) for p in participants]
        labels = [_id_token(label) for label in labels if label]
        slug = "_".join(labels[:2]) or uuid.uuid4().hex[:8]
        conversation_id = _resolve_fallback_conversation_id(
            f"{date}_{slug}_{conv_type}", transcript
        )
    else:
        conversation_id = f"{date}_{uuid.uuid4().hex[:8]}"

    if not _valid_conversation_id(conversation_id):
        return {"error": "Invalid conversation id"}, 400

    # Spawn background processing
    thread = threading.Thread(
        target=_conversation_process_tracked,
        args=(conversation_id, transcript, metadata),
        daemon=True,
    )
    thread.start()

    return {
        "job_id": conversation_id,
        "status": "accepted",
        "state_url": f"/api/v1/conversation/status/{conversation_id}",
    }, 202


def _queue_wiki_recompile(slug):
    """Drop a marker so the daily wiki-recompile LaunchAgent picks up the
    deletion on its next run.

    Returns True if the marker landed; False if the queue dir is
    missing or unwritable. We degrade rather than fail because the
    daily recompile still runs even without the marker – the marker
    is a hint, not a precondition.
    """
    try:
        _RECOMPILE_QUEUE_DIR.mkdir(parents=True, exist_ok=True)
        (_RECOMPILE_QUEUE_DIR / "wiki_recompile_pending").touch()
        return True
    except OSError:
        return False


_QDRANT_ABSENT_RE = re.compile(
    r"(collection|point)\b.{0,80}?(does not exist|doesn't exist|doesnt exist|not found)",
    re.IGNORECASE | re.DOTALL,
)


def _qdrant_says_absent(exc):
    """True only when a Qdrant 404 body says the collection or point is not
    there. A bare 404 (a wrong route, a proxy page) is NOT a measured empty."""
    if getattr(exc, "code", None) != 404:
        return False
    try:
        body = exc.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return False
    return bool(_QDRANT_ABSENT_RE.search(body))


def _qdrant_person_filter(cluster):
    return {"filter": {"must": [{"key": "person_uri", "match": {"any": cluster}}]}}


def _qdrant_post(path, body):
    req = urllib.request.Request(
        QDRANT_URL.rstrip("/") + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    return _store_urlopen(req, timeout=30)


def _forget_qdrant(cluster):
    """Delete this cluster's vectors, then READ BACK that none remain.

    Returns (purged, reason). A delete call that returned 2xx is not proof
    the vectors are gone, so the count query is the evidence. A 404 counts as
    empty only when its body says the collection or point does not exist.
    """
    try:
        _qdrant_post("/collections/people/points/delete?wait=true",
                     _qdrant_person_filter(cluster))
    except urllib.error.HTTPError as exc:
        if not _qdrant_says_absent(exc):
            return False, f"qdrant_delete_failed: {exc}"
        return True, None
    except Exception as exc:  # noqa: BLE001
        return False, f"qdrant_delete_failed: {exc}"
    try:
        body = dict(_qdrant_person_filter(cluster), exact=True)
        resp = _qdrant_post("/collections/people/points/count", body)
        left = json.loads(resp.read()).get("result", {}).get("count")
    except urllib.error.HTTPError as exc:
        if _qdrant_says_absent(exc):
            return True, None
        return False, f"qdrant_readback_failed: {exc}"
    except Exception as exc:  # noqa: BLE001
        return False, f"qdrant_readback_failed: {exc}"
    if left != 0:
        return False, f"qdrant_still_holds_vectors: {left}"
    return True, None


def _forget_graph_left(cluster):
    """URIs in the cluster that still hold a triple, as the readers see it."""
    left = []
    for node in cluster:
        esc = node.replace("\\", "\\\\").replace(">", "%3E")
        rows = _sparql_select(
            "SELECT ?x WHERE {{ {{ <{u}> ?p ?x }} UNION {{ ?x ?p <{u}> }} }} LIMIT 1"
            .format(u=esc))
        if rows:
            left.append(node)
    return left


def _forget_pending_path():
    return _RECOMPILE_QUEUE_DIR / "forget_pending.json"


def _forget_pending_load():
    try:
        return json.loads(_forget_pending_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return {}


def _forget_pending_save(data):
    try:
        _RECOMPILE_QUEUE_DIR.mkdir(parents=True, exist_ok=True)
        path = _forget_pending_path()
        if data:
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, path)
        elif path.exists():
            path.unlink()
        return True
    except OSError:
        return False


def _record_forget_audit(slug):
    """Append ``<utc> forget <slug>`` to forget_audit.log. True when written.

    ONLY api_people_forget calls this, and only after BOTH stores were
    purged. It used to live inside _queue_wiki_recompile, which memory/assert
    and a failed or not-found forget also call, so a slug that had never been
    erased could later be answered "already forgotten" with nothing purged
    (status-honesty sweep V17). The line is the evidence of a real erasure,
    so it is written only when there was one.
    """
    try:
        _RECOMPILE_QUEUE_DIR.mkdir(parents=True, exist_ok=True)
        audit = _RECOMPILE_QUEUE_DIR / "forget_audit.log"
        with audit.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.utcnow().isoformat()}Z forget {slug}\n")
        return True
    except OSError:
        return False


def _forget_audit_has(slug):
    """Has this slug been forgotten before?

    True  -- an audit line for this slug exists, so a previous forget ran
    False -- the log is readable and holds no line for this slug
    None  -- the log could not be read, so the question is UNANSWERED

    Three states and not two, deliberately. The caller uses this to decide
    whether "no matching person" means "already erased" or "never found",
    and an unreadable log must not be allowed to produce the reassuring
    answer. See the branch in api_people_forget.

    The writer is _record_forget_audit, a few lines above: it appends
    ``<utc> forget <slug>`` only after a forget purged both stores. Reader
    and writer are kept adjacent on purpose.
    """
    try:
        audit = _RECOMPILE_QUEUE_DIR / "forget_audit.log"
        if not audit.exists():
            # An absent log on a Mac that has never forgotten anyone is a
            # readable "no", not an error.
            return False
        needle = " forget " + slug
        with audit.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.rstrip("\n").endswith(needle):
                    return True
        return False
    except OSError:
        return None


def _identifiers_shared_with_other_than(values, owner_slug):
    """Of ``values``, return the subset held by at least one Person whose
    display-name slug is NOT ``owner_slug`` -- i.e. shared with a differently
    named (possibly living) person, so unsafe to key a suppression on. A
    holder with no display name counts as different (errs toward NOT keeping
    the identifier). One batched query."""
    values = sorted({v for v in values if v})
    if not values:
        return set()
    vlist = " ".join('"{}"'.format(_sparql_escape_literal(v)) for v in values)
    rows = _sparql_select(
        'PREFIX pwg: <{ns}>\n'
        'SELECT ?v ?name WHERE {{\n'
        '  VALUES ?v {{ {vlist} }}\n'
        '  ?person a pwg:Person ; pwg:hasIdentifier ?id .\n'
        '  ?id pwg:identifierValue ?v .\n'
        '  OPTIONAL {{ ?person pwg:displayName ?name }}\n'
        '}}'.format(ns=PWG_NS, vlist=vlist)
    )
    shared = {r.get("v", "") for r in rows
              if _wiki_slug(r.get("name", "")) != owner_slug}
    shared.discard("")
    return shared


def _is_fixed_line(value):
    """True if ``value`` parses as a FIXED-LINE phone number.

    A do-not-suggest record must NEVER store a fixed landline (Archie review
    #216, round 2): a home line is the family's, so excluding on it would
    silence a living relative. Mobiles are personal and kept. Best-effort: an
    unparseable number or a missing ``phonenumbers`` dependency returns False
    (the sharing re-check is the second line of defence), and the ambiguous
    FIXED_LINE_OR_MOBILE is treated as fixed, erring toward NOT suppressing.
    """
    try:
        import phonenumbers
        t = phonenumbers.number_type(phonenumbers.parse(value, None))
        return t in (phonenumbers.PhoneNumberType.FIXED_LINE,
                     phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE)
    except Exception:
        return False


def _personal_identifiers_for(person_uris, slug):
    """The PERSONAL identifiers of the person behind ``person_uris``, for a
    durable identity-keyed record (the do-not-suggest record and the minors
    registry both key on these). Raises on a store failure; callers decide
    how to degrade.

    The contact-card UID is unique to this person and always kept. A
    phone/email is kept only when NO differently-named person holds it; a
    fixed landline is never kept. This stops a record from ever excluding a
    living relative on a shared line / family email (Archie review #216,
    round 2).
    """
    if not person_uris:
        return []
    values = " ".join(f"<{u}>" for u in sorted(set(person_uris)))
    id_rows = _sparql_select(
        'PREFIX pwg: <{ns}>\n'
        'SELECT DISTINCT ?t ?v WHERE {{\n'
        '  VALUES ?person {{ {values} }}\n'
        '  ?person pwg:hasIdentifier ?id .\n'
        '  ?id pwg:identifierType ?t ; pwg:identifierValue ?v .\n'
        '}}'.format(ns=PWG_NS, values=values)
    )
    typed = [(r.get("t", ""), r["v"]) for r in id_rows if r.get("v")]
    cand_values = sorted({v for (_t, v) in typed})
    shared_values = _identifiers_shared_with_other_than(cand_values, slug)
    identifiers = []
    for t, v in typed:
        if t == "icloud_contact_uid":
            identifiers.append(v)            # the card: always personal
            continue
        if v in shared_values:
            continue                          # held by someone else: skip
        if t == "phone" and _is_fixed_line(v):
            continue                          # never a landline
        identifiers.append(v)
    return sorted(set(identifiers))


def api_people_suppress_suggestions(slug, payload):
    """Handle POST /api/v1/people/{slug}/suppress-suggestions.

    Owner-settable do-not-suggest status (the gentle counterpart to
    /forget): the contact is excluded from every proactive surface --
    reconnect (people_stale), follow-up (people_recent), birthdays
    (people_birthdays) and the composite /api/v1/suggestions the iOS cards
    and the daily brief read -- without ever being deleted. They stay
    viewable in People and search.

    WHY THIS EXISTS. Ostler surfaced a "Reconnect -- 73 months since last
    contact" card for the owner's deceased mother, and her birthday would
    have surfaced on the Birthdays strip. Suggesting someone reconnect with,
    or wish a happy birthday to, a person who has died is a dignity harm,
    and it is not unique to one owner. The owner sets this from the person's
    card ("mark as deceased" / "stop suggesting"); we do NOT infer death
    from message signals, because a false positive (implying a living person
    is dead) is just as harmful.

    DURABLE + IDENTITY-KEYED (Archie review #216). A per-node flag leaks: a
    merge retires the node it was on and a re-sync mints a fresh unflagged
    node. So this writes a standalone ``pwg:SuggestionSuppression`` record
    keyed on the person's display-name SLUG and their PERSONAL identifiers.
    The readers resolve it at read time (``_suppressed_identity_index``), so
    ANY node for the identity is excluded: new, re-derived, or the survivor
    of a merge that inherited the identifiers. Nothing on the merge path has
    to carry the flag.

    PERSONAL IDENTIFIERS ONLY (round 2). The record stores the contact-card
    UID (unique to this person) plus phones/emails held by NO differently
    named person, and NEVER a fixed landline. A family line or shared
    household email must not key a suppression, or marking the deceased would
    silence a LIVING relative (the owner's father on the home line). The
    reader re-checks sharing too, so an identifier that becomes shared later
    still hides nobody.

    Body: {"suppressed": true|false, "reason": "deceased"|"user_request"|...}
          (suppressed defaults to true). Idempotent; suppressed=false clears
          the record.
    """
    if not _SLUG_PATTERN.match(slug or ""):
        return {
            "error": "Invalid slug. Expected lowercase ASCII letters, "
                     "digits, hyphens (max 80 chars)."
        }, 400

    suppressed = payload.get("suppressed", True)
    if not isinstance(suppressed, bool):
        return {"error": "`suppressed` must be a boolean"}, 400
    reason = payload.get("reason")
    if reason is None:
        reason = "deceased" if suppressed else ""
    if not isinstance(reason, str) or len(reason) > 200:
        return {"error": "`reason` must be a string (max 200 chars)"}, 400

    # Deterministic record URI from the slug, so re-suppressing replaces
    # rather than duplicating and un-suppressing deletes exactly one record.
    record_uri = PWG_NS + "suppression_" + slug

    # Resolve the person's nodes and fold up their PERSONAL identifiers only.
    # Best-effort: a record keyed on the slug alone still suppresses (the
    # readers match on slug too), so an identifier lookup failure narrows
    # coverage rather than refusing the owner's request.
    person_uris = []
    identifiers = []
    try:
        candidates = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?person ?name WHERE {{\n'
            '  ?person a pwg:Person ; pwg:displayName ?name .\n'
            '}}'.format(ns=PWG_NS)
        )
        # IDENTITY, not name: the live termini of the slug's rows (a node the
        # resolver merged into a survivor is that survivor's, not a second person).
        _twin_termini = set(_raw_identity_roots(slug))
        person_uris = [c["person"] for c in candidates
                       if c.get("person") and _wiki_slug(c.get("name", "")) == slug]
    except Exception as exc:
        return {"suppressed": suppressed, "degraded": True,
                "reason": f"oxigraph_lookup_failed: {exc}"}, 503

    if len(_twin_termini) > 1:
        # Two different spellings fold to one slug: a record keyed on it would
        # hide the other person too. Refuse before the write, clear included.
        return _ambiguous_slug_response(slug, len(_twin_termini), suppressed=suppressed)
    if person_uris and suppressed:
        try:
            identifiers = _personal_identifiers_for(person_uris, slug)
        except Exception:
            identifiers = []  # slug-only record still suppresses

    try:
        # Always clear any prior record first (clean replace / un-suppress).
        _sparql_update(
            'PREFIX pwg: <{ns}>\n'
            'DELETE WHERE {{ <{r}> ?p ?o }}'.format(ns=PWG_NS, r=record_uri))
        if suppressed:
            at = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
            triples = [
                '<{r}> a pwg:SuggestionSuppression'.format(r=record_uri),
                '<{r}> pwg:suppressedSlug "{s}"'.format(
                    r=record_uri, s=_sparql_escape_literal(slug)),
                '<{r}> pwg:suppressReason "{s}"'.format(
                    r=record_uri, s=_sparql_escape_literal(reason)),
                '<{r}> pwg:suppressedAt "{s}"'.format(r=record_uri, s=at),
            ]
            for v in identifiers:
                triples.append('<{r}> pwg:suppressedIdentifier "{s}"'.format(
                    r=record_uri, s=_sparql_escape_literal(v)))
            _sparql_update(
                'PREFIX pwg: <{ns}>\nINSERT DATA {{ {body} . }}'.format(
                    ns=PWG_NS, body=" .\n".join(triples)))
    except Exception as exc:
        return {"suppressed": suppressed, "degraded": True,
                "reason": f"suppression_write_failed: {exc}"}, 503

    return {
        "suppressed": suppressed,
        "reason": reason,
        "slug": slug,
        "record_uri": record_uri,
        "record_written": bool(suppressed),
        "record_cleared": not suppressed,
        "person_uris": person_uris,
        "nodes_matched": len(person_uris),
        "identifiers_recorded": len(identifiers),
    }, 200


def api_people_forget(slug, person_uri=None):
    """Handle POST /api/v1/people/{slug}/forget.

    Customer's GDPR Art. 17 + UK GDPR right-of-erasure one-click
    commitment from `legal-privacy.html:213`. Deletes the person's
    records across the customer-Mac stores:

      - Oxigraph: every triple where this person is subject OR object
      - Qdrant: every vector in `people` with payload.person_uri match
      - Wiki: queue a recompile so the person's page disappears

    Idempotent: a second call with no matching person returns 200 with
    `forgotten=False` + `already_forgotten=True`. The iOS Companion
    (PR #90 ForgetPersonService) treats both as benign success.

    Response shape matches the iOS contract:
      `{forgotten, wiki_recompile_queued, stores_purged: [...]}`
    """
    # Validate slug (rejects path traversal, SPARQL injection, empty).
    if not _SLUG_PATTERN.match(slug or ""):
        return {
            "error": "Invalid slug. Expected lowercase ASCII letters, "
                     "digits, hyphens (max 80 chars)."
        }, 400

    # Look up the person URI by recomputing _wiki_slug(displayName) and
    # filtering to the exact match. We don't store slug in the graph
    # directly; it's derived from displayName by the wiki compiler.
    #
    # Merge-aware (walk #27): the slug resolves to the LIVE survivor, and the
    # erasure covers every node merged into it. Erasing only the node whose
    # name happened to match left the survivor (or the retired nodes, with
    # their names, emails and identifiers) behind.
    uri_given = person_uri is not None
    try:
        if person_uri is not None:
            if not isinstance(person_uri, str) or not person_uri or len(person_uri) > 512:
                return {"error": "person_uri must be a non-empty string (max 512 chars)"}, 400
            person_uri, forget_name = _resolve_person_by_uri(person_uri)
            if person_uri is None:
                # A URI that names nobody: refuse, no write of any kind.
                return {"forgotten": False, "already_forgotten": False,
                        "not_found": True, "reason": "no person has this person_uri",
                        "wiki_recompile_queued": False, "stores_purged": []}, 404
        else:
            person_uri, forget_name = _resolve_person_by_slug(slug)
        # Forget by slug erases the identity (terminus + merged nodes). A URI
        # names one node and erases only that one.
        cluster = [person_uri] if (uri_given and person_uri) else (
            _merged_cluster(person_uri) if person_uri else [])
    except SlugAmbiguous as exc:
        return _ambiguous_slug_response(slug, exc.count, forgotten=False,
                                        wiki_recompile_queued=False, stores_purged=[])
    except Exception as exc:
        return {
            "forgotten": False,
            "wiki_recompile_queued": False,
            "stores_purged": [],
            "degraded": True,
            "reason": f"oxigraph_lookup_failed: {exc}",
        }, 503

    # A retry after a 503: the graph half already went, so the person no longer
    # resolves, but the vectors may still be in Qdrant. The cluster was written
    # to forget_pending.json BEFORE the graph delete, and it is the only record
    # of which person_uri values to purge. Without it a retry took the
    # not-found branch below, sent no Qdrant delete and left the vectors for
    # good.
    pending = _forget_pending_load().get(slug)
    resumed = person_uri is None and isinstance(pending, dict) and bool(pending.get("cluster"))
    if resumed:
        person_uri = pending.get("person_uri") or pending["cluster"][0]
        cluster = list(pending["cluster"])
    elif person_uri is not None and isinstance(pending, dict):
        cluster = list(dict.fromkeys(cluster + list(pending.get("cluster") or [])))

    if person_uri is None:
        # ── "I COULD NOT FIND THEM" IS NOT "I ALREADY ERASED THEM" ──
        #
        # This branch used to return already_forgotten=True for EVERY
        # unresolved slug, and the docstring above says why it was written
        # that way: idempotency, so a second call is benign for the iOS
        # client. The reasoning is right and the implementation could not
        # tell the two cases apart, because BOTH produce "no matching
        # person":
        #
        #   a SECOND call, after we really did erase them   -> benign
        #   a FIRST call whose lookup could not resolve the
        #     person at all                                 -> NOT benign
        #
        # MEASURED ON THE WALK BOX 2026-09-18. A person present in the
        # graph with five triples, asked to be forgotten, got HTTP 200 and
        #
        #   {"forgotten": false, "already_forgotten": true,
        #    "stores_purged": []}
        #
        # and all five triples were still there afterwards. The customer is
        # told the erasure happened. It did not. That is the same shape as
        # CM051 #960 -- a deletion request the product ACCEPTS AND DOES NOT
        # HONOUR -- surviving in the reporting after the SPARQL half was
        # fixed.
        #
        # THE DISCRIMINATOR ALREADY EXISTED AND NOTHING READ IT.
        # _queue_wiki_recompile appends one audit line per slug to
        # forget_audit.log on every forget. So a slug that has been
        # forgotten before HAS a line, and one that has not does not. That
        # is precisely the fact this branch needed and never consulted.
        #
        # An unreadable audit log does NOT become a benign answer. It
        # becomes "unknown", because a reader that cannot see the evidence
        # must not rule in the reassuring direction.
        #
        # 🔴 THE STATUS CODE STAYS 200 AND THAT IS A DELIBERATE CHOICE, NOT
        # AN OVERSIGHT. 404 is the more honest transport answer and it is
        # also a CONTRACT CHANGE to a client that is already in customers'
        # hands: the iOS Companion's ForgetPersonService was written against
        # this endpoint returning 200 for both cases, and it cannot be
        # re-tested from here tonight. Changing the transport could turn a
        # wrong message into a broken screen.
        #
        # The BODY is what lied, so the body is what changes. A client that
        # reads `forgotten` or `already_forgotten` now sees neither is true
        # and can say so; one that only checks the HTTP code behaves exactly
        # as it did yesterday. When the iOS side can be exercised, 404 is
        # the right end state and this comment is the note to whoever does it.
        prior = _forget_audit_has(slug)
        queued = _queue_wiki_recompile(slug)
        if prior is True:
            return {
                "forgotten": False,
                "already_forgotten": True,
                "wiki_recompile_queued": queued,
                "stores_purged": [],
            }, 200
        return {
            "forgotten": False,
            "already_forgotten": False,
            "not_found": True,
            "audit_readable": prior is not None,
            "reason": (
                "no person matching this slug could be found, and there is no "
                "record of them having been forgotten before"
                if prior is False else
                "no person matching this slug could be found, and the forget "
                "audit log could not be read, so whether they were forgotten "
                "earlier is unknown"
            ),
            "wiki_recompile_queued": queued,
            "stores_purged": [],
        }, 200

    stores_purged = []
    degraded_reasons = []

    # TOMBSTONE FIRST, THEN ERASE. Forget deletes every triple, so a people
    # syncer whose source still lists this person would read "nobody holds
    # this identifier" on its next run and mint them again. The tombstone
    # (identity_resolver/forget_tombstone.py: salted digests only, no clear
    # identifier) is what every syncer's create path consults. It is written
    # BEFORE the delete so the identifiers can still be read from the graph,
    # and so a crash in between leaves the person tombstoned, never erased
    # and resurrectable. A failed write does not stop the erasure; it is
    # reported (tombstone_written false + degraded) so the caller can say so.
    tombstone_written = False
    if resumed:
        # The first call wrote the tombstone before it erased; do not
        # re-derive identifiers from a graph that is already empty.
        try:
            from identity_resolver import forget_tombstone
            tombstone_written = bool(forget_tombstone.is_forgotten(uri=person_uri))
        except Exception as exc:  # noqa: BLE001
            degraded_reasons.append(f"tombstone_failed: {exc}")
    else:
        try:
            from identity_resolver import forget_tombstone
            # Identifiers from the whole cluster: a retired node's phone or
            # email must be tombstoned too, or a syncer mints the person again.
            id_values = []
            for node in cluster:
                id_rows = _sparql_select(
                    'PREFIX pwg: <{ns}>\n'
                    'SELECT ?v WHERE {{ <{uri}> pwg:hasIdentifier ?id . '
                    '?id pwg:identifierValue ?v }}'.format(
                        ns=PWG_NS, uri=node.replace("\\", "\\\\").replace(">", "%3E"))
                )
                id_values.extend(r.get("v", "") for r in id_rows)
            tombstone_written = forget_tombstone.record(
                person_uri,
                id_values,
                display_name=forget_name,
            )
            if not tombstone_written:
                # An unreadable tombstone file is left in place (it keeps every
                # syncer fail-closed) and is never overwritten. Say so by name.
                why = forget_tombstone.problem()
                if why:
                    degraded_reasons.append(why)
        except Exception as exc:  # never block the erasure on the tombstone
            degraded_reasons.append(f"tombstone_failed: {exc}")
        if not tombstone_written and not any(
            r.startswith(("tombstone_failed", "tombstone_unreadable")) for r in degraded_reasons
        ):
            degraded_reasons.append("tombstone_failed: could not write the tombstone file")

    # Oxigraph: delete every triple where this URI is subject, then
    # every triple where it's object (incoming relationships, mentions).
    # All in one UPDATE so partial-failure is less likely.
    #
    # v1018-D012b: the bare `DELETE ... WHERE` forms below reach the
    # DEFAULT graph ONLY. CM048 writes this person's facts, relationship
    # signals and conversation links into the NAMED graph
    # `urn:ostler:user/<id>`, and with `--union-default-graph` off (it is,
    # and compartment.py requires it stays off) an unqualified DELETE
    # cannot see them. The erasure therefore silently under-deleted and
    # left the person's records behind. Each named graph in this user's
    # scope needs its own explicitly-scoped pair.
    #
    # Scope matches `_USER_GRAPH_URIS` -- the same graphs the readers
    # span -- so a forget removes everything any Ostler surface could
    # still show, without deleting out of another user's compartment.
    ox_failed = False
    if not resumed:
        # Record the cluster BEFORE the graph delete: once the graph is empty a
        # retry cannot re-derive it, and Qdrant is purged by these URIs.
        pend = _forget_pending_load()
        pend[slug] = {"person_uri": person_uri, "cluster": list(cluster)}
        if not _forget_pending_save(pend):
            degraded_reasons.append("forget_pending_not_written")
        for node in cluster:
            _audit_person_removal(node, "assistant_api.forget_person", "user_forget")
            try:
                _sparql_update(_forget_person_update(node, _USER_GRAPH_URIS))
            except Exception as exc:
                ox_failed = True
                degraded_reasons.append(f"oxigraph_update_failed: {exc}")
    # READ BACK. A successful UPDATE is not proof the person is gone, so ask
    # the graph, through the same scoped reader the customer's surfaces use.
    if not ox_failed:
        try:
            still = _forget_graph_left(cluster)
        except Exception as exc:
            still = None
            degraded_reasons.append(f"oxigraph_readback_failed: {exc}")
        if still:
            degraded_reasons.append(f"oxigraph_still_holds_triples: {len(still)} node(s)")
        elif still is not None:
            stores_purged.append("oxigraph")

    # Qdrant: delete every point in `people` whose payload.person_uri matches
    # (wait=true), then count what is left. On a retry this runs even though
    # the graph is already empty.
    qdrant_ok, qdrant_why = _forget_qdrant(cluster)
    if qdrant_ok:
        stores_purged.append("qdrant")
    else:
        degraded_reasons.append(qdrant_why)

    # DONE MEANS BOTH STORES. This used to answer forgotten:true / 200 when
    # EITHER store was purged, so a failed graph delete (or a failed vector
    # delete) was reported to the customer as an erasure while their records
    # were still on the Mac (status-honesty sweep V17). Now a partial purge is
    # a 503 naming what remains, and the call is safe to retry: each half is
    # idempotent and the cluster is re-resolved from the graph.
    remaining = [s for s in ("oxigraph", "qdrant") if s not in stores_purged]
    forgotten = not remaining

    # The wiki page is compiled from the graph, so a recompile is worth
    # queueing whenever the graph half went, complete or not.
    queued = _queue_wiki_recompile(slug) if "oxigraph" in stores_purged else False
    if forgotten:
        pend = _forget_pending_load()
        if slug in pend:
            pend.pop(slug)
            _forget_pending_save(pend)
        # The "already forgotten" answer on a later call reads this line, so
        # it is written only for a real, complete erasure.
        if not _record_forget_audit(slug):
            degraded_reasons.append("forget_audit_not_written")

    response = {
        "forgotten": forgotten,
        "wiki_recompile_queued": queued,
        "stores_purged": stores_purged,
        "tombstone_written": tombstone_written,
        "nodes_erased": len(cluster) if forgotten else 0,
    }
    if remaining:
        response["stores_remaining"] = remaining
        response["retry"] = True
    if degraded_reasons:
        response["degraded"] = True
        response["reason"] = "; ".join(degraded_reasons)

    # 200 only when both stores were purged; 503 otherwise, so the iOS
    # Companion shows its gatewayError banner (PR #90 contract) and the
    # customer can try again, instead of being told it is done.
    status_code = 200 if forgotten else 503
    return response, status_code


# ── Under-18 registry: owner-set "mark as minor" (the owner 2026-10-19, 118) ──
#
# project_minors_flag: a minor is stored and searchable, but never nudged, never
# sent to Reminders, never used for facts or suggestions. PWG #434 stamps
# ``extra.about_minor`` at ingest from an owner-set registry file; THIS is the
# setter that writes it. Schema (shared contract with PWG
# services/ingest/src/minors.py):
#
#     {"version": 1, "minors": [
#         {"slug": "sam-doe", "names": ["Sam Doe"],
#          "identifiers": ["+447700900123", "sam@example.test"]}]}
#
# PRIVACY. The file holds CHILDREN'S NAMES. It is written mode 0600 (owner
# only), lives under ~/.ostler (excluded from Time Machine and Spotlight by the
# installer's at-rest hardening), and must NEVER leave the box or reach a log.
# No logging or print call in this block may interpolate a name, slug,
# identifier or any file content: log the exception CLASS only. The static
# test tests/test_minors_setter.py::TestNothingIsLogged enforces this.
#
# FAIL LOUD. A registry that is present but unreadable is never read as "no
# minors" and is never overwritten: reads report 503 and the setter refuses.
class MinorsRegistryUnreadable(RuntimeError):
    """The registry (or dismissals) file exists but cannot be trusted."""


def _minors_path():
    env = os.environ.get("OSTLER_MINORS_FILE")
    return Path(env) if env else Path.home() / ".ostler" / "minors.json"


def _minors_dismissed_path():
    env = os.environ.get("OSTLER_MINORS_DISMISSED_FILE")
    return Path(env) if env else Path.home() / ".ostler" / "state" / "minors-dismissed.json"


_MINORS_UNREADABLE_BODY = {
    "registry": "unreadable", "minors": [],
    "error": "under-18 list unreadable",
}


def _atomic_write_private_json(path, obj):
    """Write ``obj`` as JSON to ``path``: tmp file created 0600 in the same
    directory, fsync'd, os.replace'd, mode forced to 0600 again. No partial
    file is ever visible at ``path``; the tmp file is removed on any failure."""
    path = Path(path)
    os.makedirs(str(path.parent), mode=0o700, exist_ok=True)
    tmp = path.with_name("{}.tmp-{}-{}".format(path.name, os.getpid(), uuid.uuid4().hex[:8]))
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(obj, indent=2, sort_keys=True))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(str(tmp), str(path))
        os.chmod(str(path), 0o600)
    except BaseException:
        try:
            os.unlink(str(tmp))
        except OSError:
            pass
        raise


class _private_file_lock:
    """flock on a sidecar ``<name>.lock`` (0600) so concurrent read-modify-write
    cycles on the registry serialise."""

    def __init__(self, path):
        self._lock_path = Path(path).with_name(Path(path).name + ".lock")
        self._fd = None

    def __enter__(self):
        import fcntl
        os.makedirs(str(self._lock_path.parent), mode=0o700, exist_ok=True)
        self._fd = os.open(str(self._lock_path), os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(self._fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        import fcntl
        try:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)
        return False


def _read_minors_entries(path=None):
    """Return the registry's entry list. Absent file = []. Present but
    invalid JSON / not an object / ``minors`` not a list / a non-object entry
    raises MinorsRegistryUnreadable (same rule as PWG MinorsRegistry.load,
    plus the entry-shape check, so ingest and the setter agree on 'broken')."""
    p = Path(path) if path else _minors_path()
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        entries = data["minors"]
        if not isinstance(data, dict) or not isinstance(entries, list):
            raise TypeError("shape")
        if not all(isinstance(e, dict) for e in entries):
            raise TypeError("entry shape")
    except Exception as exc:
        raise MinorsRegistryUnreadable(type(exc).__name__) from None
    return entries


def _read_dismissed_slugs(path=None):
    p = Path(path) if path else _minors_dismissed_path()
    if not p.exists():
        return set()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        slugs = data["dismissed"]
        if not isinstance(data, dict) or not isinstance(slugs, list):
            raise TypeError("shape")
        return {s for s in slugs if isinstance(s, str)}
    except Exception as exc:
        raise MinorsRegistryUnreadable(type(exc).__name__) from None


def api_minors_list():
    """GET /api/v1/minors -> (body, status). Slug + name only."""
    try:
        entries = _read_minors_entries()
    except MinorsRegistryUnreadable:
        return dict(_MINORS_UNREADABLE_BODY), 503
    minors = []
    for e in entries:
        names = [n for n in (e.get("names") or []) if isinstance(n, str) and n]
        minors.append({"slug": str(e.get("slug") or ""), "name": names[0] if names else ""})
    return {"registry": "ok", "minors": minors}, 200


def _suppression_reason(slug):
    """The reason on an existing do-not-suggest record for ``slug``: None when
    there is no record, "" when there is one without a reason."""
    record_uri = PWG_NS + "suppression_" + slug
    rows = _sparql_select(
        'PREFIX pwg: <{ns}>\n'
        'SELECT ?reason WHERE {{\n'
        '  <{r}> a pwg:SuggestionSuppression .\n'
        '  OPTIONAL {{ <{r}> pwg:suppressReason ?reason }}\n'
        '}}'.format(ns=PWG_NS, r=record_uri)
    )
    if not rows:
        return None
    return rows[0].get("reason", "") or ""


def api_people_set_minor(slug, payload):
    """POST /api/v1/people/{slug}/minor, body {"minor": bool} -> (body, status).

    Marks / unmarks a person as under 18 in the owner's registry file
    (atomic, 0600), and keeps them out of every existing proactive surface by
    also writing the do-not-suggest record with reason "minor" (never
    overwriting a deceased record; unmark clears only a "minor" one).
    Idempotent. Refuses (503) rather than overwrite an unreadable registry.
    """
    if not _SLUG_PATTERN.match(slug or ""):
        return {"error": "Invalid slug. Expected lowercase ASCII letters, "
                         "digits, hyphens (max 80 chars)."}, 400
    minor = payload.get("minor") if isinstance(payload, dict) else None
    if not isinstance(minor, bool):
        return {"error": "`minor` must be a boolean"}, 400

    try:
        candidates = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?person ?name WHERE {{\n'
            '  ?person a pwg:Person ; pwg:displayName ?name .\n'
            '}}'.format(ns=PWG_NS)
        )
    except Exception as exc:
        return {"minor": minor, "degraded": True,
                "reason": "store_lookup_failed: " + type(exc).__name__}, 503
    matched = [c for c in candidates
               if c.get("person") and _wiki_slug(c.get("name", "")) == slug]
    person_uris = sorted({c["person"] for c in matched})
    names = sorted({c["name"] for c in matched if c.get("name")})
    if minor and not person_uris:
        return {"error": "No such person"}, 404

    identifiers = []
    identifier_degraded = False
    if minor:
        try:
            identifiers = _personal_identifiers_for(person_uris, slug)
        except Exception:
            identifier_degraded = True  # name-only entry still matches

    path = _minors_path()
    with _private_file_lock(path):
        try:
            entries = _read_minors_entries(path)
        except MinorsRegistryUnreadable:
            return dict(_MINORS_UNREADABLE_BODY, minor=minor, refused=True), 503
        others = [e for e in entries if e.get("slug") != slug]
        existing = [e for e in entries if e.get("slug") == slug]
        if minor:
            new_entry = {"slug": slug, "names": names, "identifiers": identifiers}
            changed = existing != [new_entry]
            new_entries = others + [new_entry]
        else:
            changed = bool(existing)
            new_entries = others
        if changed:
            _atomic_write_private_json(path, {"version": 1, "minors": new_entries})

    # Keep the owner out of every existing proactive surface as well.
    try:
        reason = _suppression_reason(slug)
        if minor and reason is None:
            body, status = api_people_suppress_suggestions(
                slug, {"suppressed": True, "reason": "minor"})
            if status != 200:
                raise RuntimeError("suppression_write_failed")
        elif not minor and reason == "minor":
            body, status = api_people_suppress_suggestions(
                slug, {"suppressed": False})
            if status != 200:
                raise RuntimeError("suppression_clear_failed")
    except Exception as exc:
        return {"slug": slug, "minor": minor, "degraded": True,
                "registry_written": True,
                "reason": "suppression_failed: " + type(exc).__name__}, 503

    out = {"slug": slug, "minor": minor, "changed": changed,
           "identifiers_recorded": len(identifiers)}
    if identifier_degraded:
        out["identifier_lookup_degraded"] = True
    return out, 200


_MINOR_AGE_LIMIT = 18
_FULL_BIRTHDAY_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ].*)?$")


def _age_from_birthday(bday, today):
    """Whole years old on ``today`` from a FULL YYYY-MM-DD birthday, else
    None (no year, bad date, in the future)."""
    m = _FULL_BIRTHDAY_RE.match((bday or "").strip())
    if not m:
        return None
    try:
        born = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
    except ValueError:
        return None
    if born > today:
        return None
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def api_minors_suggestions(today=None):
    """GET /api/v1/minors/suggestions -> (body, status).

    The Hub ASKS, it never marks: contacts whose birthday year says they are
    under 18 today, not already marked, not dismissed, not already
    do-not-suggest. Read-only; NEVER writes the registry."""
    try:
        marked = {str(e.get("slug") or "") for e in _read_minors_entries()}
    except MinorsRegistryUnreadable:
        return dict(_MINORS_UNREADABLE_BODY), 503
    try:
        dismissed = _read_dismissed_slugs()
    except MinorsRegistryUnreadable:
        return {"suggestions": [], "degraded": True,
                "error": "dismissed list unreadable"}, 503
    today = today or datetime.now().date()
    try:
        rows = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?p ?name ?bday WHERE {{\n'
            '  ?p a pwg:Person ; pwg:displayName ?name ; pwg:birthday ?bday .\n'
            '}}'.format(ns=PWG_NS)
        )
        suppressed_slugs, suppressed_uris = _suppressed_identity_index()
        self_uris = _load_people_list_self_uris()
        carded_uris = _load_carded_uris(r.get("p") for r in rows)
    except Exception as exc:
        return {"suggestions": [], "degraded": True,
                "reason": "store_lookup_failed: " + type(exc).__name__}, 503
    seen = {}
    for r in rows:
        name = r.get("name", "")
        uri = r.get("p") or ""
        if not name or _is_nameless_name(name):
            continue
        slug = _wiki_slug(name)
        if (not slug or slug in marked or slug in dismissed
                or slug in suppressed_slugs or uri in suppressed_uris):
            continue
        if uri and uri in self_uris:
            continue
        if uri not in carded_uris and (
                _is_automated_or_service_name(name) or _is_service_mailbox_name(name)):
            continue
        age = _age_from_birthday(r.get("bday", ""), today)
        if age is None or age >= _MINOR_AGE_LIMIT:
            continue
        seen.setdefault(slug, {"slug": slug, "name": name, "age": age})
    out = sorted(seen.values(), key=lambda s: (s["name"].casefold(), s["slug"]))
    return {"suggestions": out}, 200


def api_minors_dismiss(slug):
    """POST /api/v1/people/{slug}/minor-suggestion/dismiss -> (body, status).
    Remembers (slug only, 0600) that the owner said 'not under 18'."""
    if not _SLUG_PATTERN.match(slug or ""):
        return {"error": "Invalid slug. Expected lowercase ASCII letters, "
                         "digits, hyphens (max 80 chars)."}, 400
    path = _minors_dismissed_path()
    with _private_file_lock(path):
        try:
            dismissed = _read_dismissed_slugs(path)
        except MinorsRegistryUnreadable:
            return {"error": "dismissed list unreadable", "refused": True}, 503
        if slug not in dismissed:
            dismissed.add(slug)
            _atomic_write_private_json(
                path, {"version": 1, "dismissed": sorted(dismissed)})
    return {"slug": slug, "dismissed": True}, 200


# ── Speaker naming + chunked conversation upload ─────────────────────
#
# Logic lives in speaker_identify.py and conversation_upload.py (beside this
# file, imported lazily like browsing_enrich). These are the thin adapters.

def _speaker_mod():
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import speaker_identify
    return speaker_identify


def _upload_mod():
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import conversation_upload
    return conversation_upload


def _speaker_directory_rows():
    """Every Person displayName on the graph, as [{"name": ...}]. Degrades to
    an empty list (attendee-only matching) when Oxigraph is unreachable."""
    # Merge-aware (walk #27): every name of a LIVE person, including names a
    # merge retired, each once. The merged duplicates no longer add copies.
    try:
        rows = _merge_aware_name_rows()
    except Exception:
        return []
    seen = set()
    out = []
    for r in _rank_name_rows(rows):
        n = r.get("name")
        if n and n not in seen:
            seen.add(n)
            out.append({"name": n})
    return out


def _speaker_operator_names():
    names = []
    for var in ("USER_DISPLAY_NAME", "PWG_USER_NAME", "USER_NAME"):
        val = (os.environ.get(var) or "").strip()
        if val and val not in names:
            names.append(val)
    return names


def api_speakers_identify(payload):
    """Handle POST /api/v1/speakers/identify (CM042 RemoteCapture).

    The adapter names the request and response fields explicitly so the
    generated hub contract (CM051 scripts/gen_hub_contract.py) can read them.
    """
    if not isinstance(payload, dict) or not payload.get("transcript"):
        return {"error": "Missing 'transcript' field"}, 400
    _speaker_mod()  # puts this directory on sys.path
    from speaker_identify import identify
    body, status = identify(
        {
            "transcript": payload.get("transcript"),
            "attendees": payload.get("attendees"),
            "timestamp": payload.get("timestamp"),
            "duration": payload.get("duration"),
            "source": payload.get("source"),
        },
        _speaker_directory_rows(), _speaker_operator_names(), _wiki_slug,
    )
    if status != 200:
        return body, status
    return {"speakers": body["speakers"]}, status


def api_speakers_correct(payload):
    """Handle POST /api/v1/speakers/correct."""
    if not isinstance(payload, dict):
        return {"error": "body must be a JSON object"}, 400
    _speaker_mod()
    from speaker_identify import record_corrections
    body, status = record_corrections(
        {
            "meeting_id": payload.get("meeting_id"),
            "attendees": payload.get("attendees"),
            "corrections": payload.get("corrections"),
            "identifications": payload.get("identifications"),
        },
        _wiki_slug,
    )
    if status != 200:
        return body, status
    return {"ok": body["ok"], "stored": body["stored"], "skipped": body["skipped"]}, status


def api_conversation_upload_part(payload):
    """Handle POST /api/v1/conversation/upload-part (transcripts over 1 MiB)."""
    if (not isinstance(payload, dict) or payload.get("meeting_id") is None
            or payload.get("part_index") is None or payload.get("part_total") is None
            or not payload.get("transcript")):
        return {
            "error": "Missing 'meeting_id', 'part_index', 'part_total' or 'transcript' field"
        }, 400
    _upload_mod()
    from conversation_upload import receive_part
    body, status = receive_part(
        {
            "meeting_id": payload.get("meeting_id"),
            "part_index": payload.get("part_index"),
            "part_total": payload.get("part_total"),
            "transcript": payload.get("transcript"),
            "metadata": payload.get("metadata"),
        },
        api_conversation_process,
    )
    if status == 200:
        return {
            "status": body["status"], "meeting_id": body["meeting_id"],
            "received": body["received"], "part_total": body["part_total"],
            "missing": body["missing"],
        }, status
    if status == 202:
        return {
            "job_id": body["job_id"], "status": body["status"],
            "state_url": body["state_url"], "parts": body["parts"],
        }, status
    return body, status


# ── User-asserted facts (learning-loop write path) ───────────────────
#
# POST /api/v1/memory/assert lets the assistant durably bank a fact the
# user states in chat ("Jane is my wife") into Oxigraph as a HIGH-
# CONFIDENCE, AUTHORITATIVE fact. This is the missing write half of the
# learning loop: the read half (person pages, memory tab, person_context)
# already surfaces pwg:PersonFact rows; this writes them with
# pwg:factSource "user_asserted" so they outrank mined facts everywhere.
#
# A strong people_search hit attaches the fact to the existing Person; no
# hit mints a minimal Person node (same URI shape as contact_syncer); two+
# plausible hits return needs_disambiguation and write NOTHING -- we never
# guess which "Alex" the user meant.

# Score at or above which a single people_search hit is treated as a
# confident identity match. people_search returns cosine similarity in
# [0, 1]; 0.80 is the same confidence floor the iOS People view uses.
_ASSERT_STRONG_MATCH_SCORE = float(
    os.environ.get("ASSERT_STRONG_MATCH_SCORE", "0.80")
)
# Two hits are "plausibly the same person" (so we disambiguate rather than
# pick the top one) when the runner-up is within this margin of the leader.
_ASSERT_DISAMBIGUATION_MARGIN = float(
    os.environ.get("ASSERT_DISAMBIGUATION_MARGIN", "0.05")
)
# Total seconds the identity search (Ollama embed + Qdrant) may take before
# memory/assert stops waiting. Without it the handler inherited a 30s socket
# timeout per upstream call and NO overall deadline, so while Ollama was busy
# generating, the caller gave up first and the answer died in wfile.write
# (BrokenPipeError). Walk #15: the walk's curl waited 15s and got nothing.
# 8s leaves the assistant's tool call and that 15s client room to receive an
# answer. On expiry the handler still attaches to an EXACT displayName match
# in Oxigraph (no embedding needed), and otherwise answers 503, retryable,
# rather than minting a person it could not check for duplicates.
_ASSERT_SEARCH_BUDGET_S = float(
    os.environ.get("OSTLER_ASSERT_SEARCH_BUDGET_S", "8")
)


# The level every user-asserted fact is written at (see the PersonFact block
# in _assert_resolve_and_write). The spool records it per row and the
# resolver writes the recorded value, so a spooled fact can never be
# written at a lower level than the request would have written it.
_ASSERT_PRIVACY_LEVEL = "L1"
_ASSERT_PRIVACY_LEVELS = ("L0", "L1", "L2", "L3")

# Spooled assertions: SQLCipher with the installed DB key, exactly like
# MEMORY_CORRECTIONS_DB (_memory_corrections_connect). A spooled row holds a
# personal fact, so it does not sit in plaintext JSON.
ASSERT_SPOOL_DB = Path(os.environ.get(
    "ASSERT_SPOOL_DB",
    str(PWG_HOME / "memory" / "assert_spool.db"),
))
ASSERT_SPOOL_SWEEP_SECONDS = float(
    os.environ.get("OSTLER_ASSERT_SPOOL_SWEEP_S", "20")
)
ASSERT_SPOOL_RESOLVE_BUDGET_S = float(
    os.environ.get("OSTLER_ASSERT_SPOOL_RESOLVE_BUDGET_S", "30")
)
# A row that raises a data-shaped error this many times is poison, not an
# outage: it is moved to state 'quarantined' (kept, encrypted, with a reason)
# so it stops being retried every sweep and cannot starve the rows behind it.
ASSERT_SPOOL_MAX_ATTEMPTS = int(
    os.environ.get("OSTLER_ASSERT_SPOOL_MAX_ATTEMPTS", "5")
)
# Errors that name a bad ROW (malformed timestamp, missing field, bad level).
# Anything else (graph or model down, timeout) is an outage and counts
# against nobody.
_ASSERT_POISON_ERRORS = (ValueError, TypeError, KeyError, AttributeError,
                         UnicodeError)
_ASSERT_SPOOL_LOCK = threading.Lock()


def _redacted_exc(exc):
    """Exception type plus the file:line frames; NEVER the message, which can
    carry a subject, a fact or a URL."""
    import traceback
    frames = traceback.extract_tb(exc.__traceback__)
    where = " <- ".join(
        "%s:%s" % (os.path.basename(f.filename), f.lineno)
        for f in reversed(frames[-4:]))
    return "%s @ %s" % (type(exc).__name__, where or "?")
_ASSERT_SPOOL_SCHEMA = """
CREATE TABLE IF NOT EXISTS assert_spool (
    spool_id      TEXT PRIMARY KEY,
    subject       TEXT,
    fact_text     TEXT,
    relationship  TEXT,
    asserted_via  TEXT,
    privacy_level TEXT NOT NULL,
    asserted_at   TEXT NOT NULL,
    fact_id       TEXT NOT NULL,
    person_id     TEXT NOT NULL,
    state         TEXT NOT NULL DEFAULT 'pending',
    attempts      INTEGER NOT NULL DEFAULT 0,
    last_reason   TEXT,
    person_uri    TEXT,
    person_slug   TEXT,
    created_person INTEGER,
    created_at    TEXT NOT NULL,
    resolved_at   TEXT
)
"""


def _assert_spool_connect():
    """Open the spool DB the way _memory_corrections_connect opens its own."""
    ASSERT_SPOOL_DB.parent.mkdir(parents=True, exist_ok=True)
    db_path = str(ASSERT_SPOOL_DB)
    if _ENCRYPTION_KEY:
        conn = _secure_connect(db_path, _ENCRYPTION_KEY)
    else:
        _refuse_plaintext(db_path)  # raises unless plaintext was explicitly allowed
        conn = sqlite3.connect(db_path)
    try:
        os.chmod(db_path, 0o600)
    except OSError:
        pass
    conn.execute(_ASSERT_SPOOL_SCHEMA)
    conn.commit()
    return conn


# Counts-only status for the Doctor, which cannot open the encrypted spool.
# Home-derived like subscription_state.json, the file the Doctor already reads.
ASSERT_SPOOL_STATUS = Path(os.environ.get(
    "ASSERT_SPOOL_STATUS",
    os.path.join(os.path.expanduser("~"), ".ostler", "state",
                 "assert_spool_status.json"),
))


def _write_assert_spool_status(conn):
    """Write {pending, needs_disambiguation, oldest_*} for the Doctor.

    Numbers and timestamps only: never a name, a fact or a spool id. Written
    after every spool and every sweep, so a parked fact can never be silent.
    """
    rows = conn.execute(
        "SELECT state, COUNT(*), MIN(created_at) FROM assert_spool "
        "WHERE state IN ('pending', 'needs_disambiguation', 'quarantined') "
        "GROUP BY state"
    ).fetchall()
    got = {r[0]: (r[1], r[2]) for r in rows}
    status = {
        "pending": got.get("pending", (0, None))[0],
        "oldest_pending_at": got.get("pending", (0, None))[1],
        "needs_disambiguation": got.get("needs_disambiguation", (0, None))[0],
        "oldest_parked_at": got.get("needs_disambiguation", (0, None))[1],
        "quarantined": got.get("quarantined", (0, None))[0],
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    ASSERT_SPOOL_STATUS.parent.mkdir(parents=True, exist_ok=True)
    tmp = ASSERT_SPOOL_STATUS.with_suffix(".json.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(status, fh)
    os.replace(str(tmp), str(ASSERT_SPOOL_STATUS))
    return status


def _spool_assertion(subject, fact_text, relationship, asserted_via,
                     privacy_level, asserted_at):
    """Durably record an assertion the resolver must attach later.

    The fact id and a person id are minted HERE, once, so every later
    resolver pass writes the same triples. Returns (spool_id, fact_id).
    """
    if privacy_level not in _ASSERT_PRIVACY_LEVELS:
        raise ValueError("unknown privacy level")
    spool_id = "spool_" + uuid.uuid4().hex
    fact_id = "fact_" + uuid.uuid4().hex[:12]
    person_id = uuid.uuid4().hex[:12]
    conn = _assert_spool_connect()
    try:
        conn.execute(
            "INSERT INTO assert_spool (spool_id, subject, fact_text, "
            "relationship, asserted_via, privacy_level, asserted_at, fact_id, "
            "person_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (spool_id, subject, fact_text, relationship, asserted_via,
             privacy_level, asserted_at.isoformat(), fact_id, person_id,
             datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
        try:
            _write_assert_spool_status(conn)
        except Exception:
            pass  # the row is durable; the next sweep rewrites the status
    finally:
        conn.close()
    return spool_id, fact_id


def _assert_fact_person(fact_id):
    """The person a written fact is about, or None if it is not written."""
    rows = _sparql_select(
        'PREFIX pwg: <{ns}>\n'
        'SELECT ?p WHERE {{ <{ns}{fid}> a pwg:PersonFact ; '
        'pwg:aboutPerson ?p . }} LIMIT 1'.format(ns=PWG_NS, fid=fact_id)
    )
    return rows[0].get("p") if rows else None


def _assert_spool_sweep(budget=None, limit=50):
    """One resolver pass over pending spooled assertions.

    EXACTLY ONCE: before writing, ask the graph whether this row's fact URI
    is already there (a pass that wrote it and died before marking the row
    done). If it is, only the row is closed. Otherwise the row goes through
    _assert_resolve_and_write with its spooled ids, timestamp and level.
    Single-flight. Counts only, never names or facts.
    """
    from datetime import timezone
    if budget is None:
        budget = ASSERT_SPOOL_RESOLVE_BUDGET_S
    counts = {"pending": 0, "written": 0, "already": 0, "still_pending": 0,
              "needs_disambiguation": 0, "failed": 0, "quarantined": 0}
    if not _ASSERT_SPOOL_LOCK.acquire(blocking=False):
        counts["skipped"] = 1
        return counts
    try:
        if not ASSERT_SPOOL_DB.exists():
            return counts
        conn = _assert_spool_connect()
        try:
            rows = conn.execute(
                "SELECT spool_id, subject, fact_text, relationship, "
                "asserted_via, privacy_level, asserted_at, fact_id, person_id "
                "FROM assert_spool WHERE state = 'pending' "
                "ORDER BY created_at LIMIT ?", (limit,)
            ).fetchall()
            counts["pending"] = len(rows)
            now_iso = lambda: datetime.now(timezone.utc).isoformat()

            def close(spool_id, person_uri, person_slug, created=None):
                conn.execute(
                    "UPDATE assert_spool SET state = 'done', person_uri = ?, "
                    "person_slug = ?, created_person = ?, resolved_at = ?, "
                    "subject = NULL, fact_text = NULL "
                    "WHERE spool_id = ? AND state = 'pending'",
                    (person_uri, person_slug, created, now_iso(), spool_id))
                conn.commit()

            for r in rows:
                spool_id = r[0]
                try:
                    (spool_id, subject, fact_text, relationship, asserted_via,
                     level, asserted_at, fact_id, person_id) = tuple(r)
                    try:
                        existing = _assert_fact_person(fact_id)
                    except Exception:
                        counts["failed"] += 1
                        continue
                    if existing:
                        close(spool_id, existing, _wiki_slug(subject or ""))
                        counts["already"] += 1
                        continue
                    if level not in _ASSERT_PRIVACY_LEVELS:
                        raise ValueError("unknown privacy level")
                    body, status = _assert_resolve_and_write(
                        subject, fact_text, relationship, asserted_via,
                        now=datetime.fromisoformat(asserted_at), budget=budget,
                        spool_on_timeout=False, fact_id=fact_id,
                        person_id=person_id, privacy_level=level,
                    )
                    if status == 200 and body.get("status") in ("stored", "created_person"):
                        close(spool_id, body.get("person_uri"),
                              body.get("person_slug"),
                              1 if body.get("status") == "created_person" else 0)
                        counts["written"] += 1
                    elif body.get("status") == "needs_disambiguation":
                        # Two plausible people. Not guessed: kept, with the
                        # candidates, for the assistant or the owner to settle.
                        conn.execute(
                            "UPDATE assert_spool SET state = "
                            "'needs_disambiguation', last_reason = ? "
                            "WHERE spool_id = ?",
                            (json.dumps(body.get("candidates") or []), spool_id))
                        conn.commit()
                        counts["needs_disambiguation"] += 1
                    else:
                        conn.execute(
                            "UPDATE assert_spool SET attempts = attempts + 1, "
                            "last_reason = ? WHERE spool_id = ?",
                            (str(body.get("reason") or body.get("status"))[:200],
                             spool_id))
                        conn.commit()
                        counts["still_pending" if status == 0 else "failed"] += 1
                except _ASSERT_POISON_ERRORS as exc:
                    # A bad ROW. One bad row must not abort the sweep (it
                    # used to: the rows behind it were never reached and it
                    # was retried every 20 s forever). Count it against the
                    # row, and quarantine it after N attempts.
                    reason = "exception: " + _redacted_exc(exc)
                    print("[memory/assert] spool row error: %s" % reason,
                          file=sys.stderr, flush=True)
                    prior = conn.execute(
                        "SELECT attempts FROM assert_spool WHERE spool_id = ?",
                        (spool_id,)).fetchone()
                    n = (prior[0] if prior else 0) + 1
                    new_state = ("quarantined"
                                 if n >= ASSERT_SPOOL_MAX_ATTEMPTS
                                 else "pending")
                    conn.execute(
                        "UPDATE assert_spool SET attempts = ?, last_reason = ?,"
                        " state = ? WHERE spool_id = ?",
                        (n, reason[:200], new_state, spool_id))
                    conn.commit()
                    counts["quarantined" if new_state == "quarantined"
                           else "failed"] += 1
                except Exception as exc:
                    # Outage-shaped: counts against nobody, next row.
                    print("[memory/assert] spool row not processed: %s"
                          % _redacted_exc(exc), file=sys.stderr, flush=True)
                    counts["failed"] += 1
            try:
                _write_assert_spool_status(conn)
            except Exception as exc:
                print("[memory/assert] spool status not written: %s"
                      % type(exc).__name__, file=sys.stderr, flush=True)
        finally:
            conn.close()
        return counts
    finally:
        _ASSERT_SPOOL_LOCK.release()


def _assert_spool_loop():
    time_mod = __import__("time")
    # Let the server settle first; a restart resumes from the DB.
    time_mod.sleep(float(os.environ.get("OSTLER_ASSERT_SPOOL_FIRST_SWEEP_S", "10")))
    while True:
        try:
            c = _assert_spool_sweep()
            if c.get("pending"):
                print("[memory/assert] spool sweep %s" % json.dumps(c),
                      file=sys.stderr, flush=True)
        except Exception as exc:  # never let the resolver die
            print("[memory/assert] spool sweep error: %s" % _redacted_exc(exc),
                  file=sys.stderr, flush=True)
        time_mod.sleep(ASSERT_SPOOL_SWEEP_SECONDS)


def _start_assert_spool_thread():
    """Start the spooled-assertion resolver. Idempotent per process."""
    if getattr(_start_assert_spool_thread, "_started", False):
        return None
    _start_assert_spool_thread._started = True
    t = threading.Thread(target=_assert_spool_loop,
                         name="assert-spool", daemon=True)
    t.start()
    return t


def api_memory_assert_pending(spool_id):
    """GET /api/v1/memory/assert/pending/<spool_id>: where a spooled fact is.

    No names or fact text: state, attempts, and once written the person.
    A pending row kicks one background sweep (single-flight)."""
    if not re.fullmatch(r"spool_[0-9a-f]{32}", spool_id or ""):
        return {"error": "unknown spool id"}, 404
    if not ASSERT_SPOOL_DB.exists():
        return {"error": "unknown spool id"}, 404
    conn = _assert_spool_connect()
    try:
        row = conn.execute(
            "SELECT state, attempts, fact_id, person_uri, person_slug, "
            "created_person FROM assert_spool WHERE spool_id = ?", (spool_id,)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return {"error": "unknown spool id"}, 404
    state, attempts, fact_id, person_uri, person_slug, created = tuple(row)
    if state == "pending":
        threading.Thread(target=_assert_spool_sweep, daemon=True).start()
    return {"spool_id": spool_id, "state": state, "attempts": attempts,
            "fact_id": fact_id, "person_uri": person_uri,
            "person_slug": person_slug,
            "created_person": None if created is None else bool(created)}, 200


def _is_timeout(exc):
    """True when *exc* is a timeout, raised directly or wrapped by urllib."""
    if isinstance(exc, TimeoutError):
        return True
    reason = getattr(exc, "reason", None)
    return isinstance(reason, TimeoutError)


def _mint_person_uri():
    """Mint a new Person URI in the same shape contact_syncer uses.

    contact_syncer mints ``https://schema.ostler.ai/ontology#person_<12-hex>`` from
    a uuid4. We keep that shape so a user-asserted Person node is
    indistinguishable from a contact-synced one downstream. Returns
    ``(person_uri, person_id)``.
    """
    person_id = uuid.uuid4().hex[:12]
    return f"{PWG_NS}person_{person_id}", person_id


def _resolve_person_uri_by_name(name):
    """Return the Person URI whose displayName equals *name*, or None.

    Mirrors the slug-recompute lookup in ``api_people_forget`` but matches
    on the raw displayName so we attach to the exact node people_search
    pointed at. On more-than-one displayName collision we return the first
    -- the disambiguation decision has already been taken upstream by the
    people_search scoring, so any residual tie here is between identical
    display names and either node is an acceptable attach point.
    """
    # Merge-aware (walk #27): a fact must land on the LIVE survivor, never
    # on a merged duplicate where it would vanish from the person's page.
    return _resolve_person_by_exact_name(name)


# Near-miss field aliases the assistant's ``remember_fact`` tool (and the
# #606 batch shape) have been observed POSTing instead of the canonical
# flat fields. We normalise rather than 400 so a small client/server schema
# drift does not silently drop every user-asserted fact (the live v1.0.1
# symptom: HTTP 400 "couldn't store that fact", nothing banked, no log).
# Canonical field -> ordered list of accepted aliases (first non-empty wins).
_ASSERT_FIELD_ALIASES = {
    "subject": ("subject", "person", "name", "who", "entity"),
    "fact_text": ("fact_text", "fact", "text", "object", "value", "statement"),
    "relationship": ("relationship", "rel", "relation"),
    "asserted_via": ("asserted_via", "via", "source", "channel"),
}


def _coalesce_assert_fields(raw):
    """Normalise a single assert-body dict to the canonical flat fields.

    Accepts the canonical ``{subject, fact_text, relationship?,
    asserted_via?}`` shape AND tolerant near-miss aliases (e.g. ``fact``/
    ``text``/``object`` for ``fact_text``; ``person``/``name`` for
    ``subject``). Unknown keys are ignored. Returns a NEW dict containing
    only the canonical keys that were present (non-empty). This never
    raises and never validates -- validation stays in
    ``_validate_asserted_string`` so the named-field 400s are unchanged.
    """
    out = {}
    if not isinstance(raw, dict):
        return out
    for canonical, aliases in _ASSERT_FIELD_ALIASES.items():
        for alias in aliases:
            if alias in raw and raw[alias] is not None:
                # First alias that is present + not None wins. We keep the
                # raw value (string-or-not) so the validator can reject a
                # non-string with its existing clear message.
                val = raw[alias]
                if isinstance(val, str) and not val.strip():
                    continue  # treat blank-string alias as absent, try next
                out[canonical] = val
                break
    return out


def _normalise_assert_payload(payload):
    """Coerce the many client shapes into ONE canonical flat assert dict.

    Handles:
      - the canonical flat shape (pass-through after aliasing),
      - the #606 batch shape ``{"operations": [ {...}, ... ]}`` -- we take
        the FIRST operation (the assert endpoint is single-fact; a batch
        wrapper around one assert is the observed client bug, not a real
        multi-write),
      - a bare ``[ {...} ]`` list (some clients drop the wrapper),
      - near-miss field names via ``_coalesce_assert_fields``.

    Returns ``(normalised_dict_or_None, error_or_None)``. ``error`` is a
    ready-to-return ``({"error": ...}, 400)`` body only for structurally
    un-handleable input (e.g. a batch with no operations); field-level
    validation (missing subject/fact_text) is left to the caller so the
    error names the field.
    """
    # Unwrap a batch / list wrapper down to a single operation dict.
    if isinstance(payload, dict) and "operations" in payload:
        ops = payload.get("operations")
        if not isinstance(ops, list) or not ops:
            return None, {"error": "'operations' must be a non-empty list."}
        first = ops[0]
        if not isinstance(first, dict):
            return None, {"error": "'operations[0]' must be a JSON object."}
        return _coalesce_assert_fields(first), None
    if isinstance(payload, list):
        if not payload or not isinstance(payload[0], dict):
            return None, {
                "error": "Request body list must contain a JSON object."
            }
        return _coalesce_assert_fields(payload[0]), None
    if isinstance(payload, dict):
        return _coalesce_assert_fields(payload), None
    return None, {"error": "Request body must be a JSON object."}


def _log_assert_request(raw_payload, normalised, *, missing=None):
    """L1-safe diagnostic log for a /api/v1/memory/assert request.

    Logs the SHAPE of the request -- the raw top-level keys, the canonical
    keys that survived normalisation, and (for a 400) which required field
    was missing -- but never the PII VALUES. ``fact_text`` is logged as a
    length, never its content; ``subject`` is logged only as present/absent.
    This makes a live 400 diagnosable from the server log (the v1.0.1 bug
    was un-diagnosable because the handler logged nothing).
    """
    try:
        if isinstance(raw_payload, dict):
            raw_keys = sorted(raw_payload.keys())
        elif isinstance(raw_payload, list):
            raw_keys = ["<list>"]
        else:
            raw_keys = [f"<{type(raw_payload).__name__}>"]
        norm = normalised or {}
        fact = norm.get("fact_text")
        fact_len = len(fact) if isinstance(fact, str) else (
            "non-str" if fact is not None else "absent"
        )
        detail = (
            f"raw_keys={raw_keys} "
            f"normalised={sorted(norm.keys())} "
            f"subject={'present' if norm.get('subject') else 'absent'} "
            f"fact_text_len={fact_len}"
        )
        if missing:
            detail += f" REJECTED missing={missing}"
        print(f"[memory/assert] {detail}", file=sys.stderr, flush=True)
    except Exception:
        # Logging must never break the request path.
        pass


def api_memory_assert(payload, now=None):
    """Handle POST /api/v1/memory/assert.

    Durably bank a user-asserted fact into Oxigraph. ``payload`` is the
    parsed JSON body; ``now`` is an injectable datetime (defaults to
    ``datetime.now(timezone.utc)``) so tests can pin the timestamp.

    The body is first normalised (``_normalise_assert_payload``) so the
    canonical flat shape, the #606 batch shape, and near-miss field names
    all resolve to ``{subject, fact_text, relationship?, asserted_via?}``
    before validation. A truly missing required field still returns 400
    naming that field.

    Returns ``(body, status)``. See the module-level comment above for the
    behaviour contract. Degrades gracefully (no 5xx) on Oxigraph failure,
    mirroring ``api_people_forget``'s degraded_reasons pattern.
    """
    from datetime import timezone

    raw_payload = payload
    normalised, norm_err = _normalise_assert_payload(payload)
    if norm_err is not None:
        _log_assert_request(raw_payload, None, missing="<malformed body>")
        return norm_err, 400
    payload = normalised
    _log_assert_request(raw_payload, payload)

    if not isinstance(payload, dict):
        return {"error": "Request body must be a JSON object."}, 400

    # 0. USER_ID guard. The asserted fact carries ``pwg:belongsToUser
    # <USER_URI>``. With USER_ID unset, USER_URI is "" and we would emit
    # ``pwg:belongsToUser <>`` -- an empty *relative* IRI that Oxigraph's
    # /update endpoint silently resolves against the request URL, writing
    # garbage provenance such as ``<http://localhost:7878/update>``. The
    # read path (api_memory_list) already guards on USER_URI and degrades;
    # the WRITE path must too, so a mis-onboarded Hub fails loudly instead
    # of corrupting the graph. Mirrors api_memory_list's degraded shape.
    if not USER_URI:
        return {
            "status": "error",
            "degraded": True,
            "reason": "user_id_not_configured",
        }, 503

    # 1. Validate + sanitise every string. subject + fact_text required.
    subject, err = _validate_asserted_string(
        payload.get("subject"), field="subject", required=True
    )
    if err:
        _log_assert_request(raw_payload, payload, missing="subject")
        return err, 400
    fact_text, err = _validate_asserted_string(
        payload.get("fact_text"), field="fact_text", required=True
    )
    if err:
        _log_assert_request(raw_payload, payload, missing="fact_text")
        return err, 400
    relationship, err = _validate_asserted_string(
        payload.get("relationship"), field="relationship", required=False
    )
    if err:
        _log_assert_request(raw_payload, payload, missing="relationship")
        return err, 400
    asserted_via, err = _validate_asserted_string(
        payload.get("asserted_via"), field="asserted_via",
        required=False, max_len=80
    )
    if err:
        _log_assert_request(raw_payload, payload, missing="asserted_via")
        return err, 400

    return _assert_resolve_and_write(
        subject, fact_text, relationship, asserted_via, now=now,
        budget=_ASSERT_SEARCH_BUDGET_S, spool_on_timeout=True,
    )


def _assert_resolve_and_write(subject, fact_text, relationship, asserted_via,
                              now=None, budget=None, spool_on_timeout=True,
                              fact_id=None, person_id=None,
                              privacy_level=_ASSERT_PRIVACY_LEVEL):
    """Steps 2-5 of api_memory_assert: resolve the person, then write.

    Shared by the request handler and the spool resolver so a spooled
    assertion lands through exactly the code a live one does. The resolver
    passes the spooled ``fact_id``, ``person_id``, ``now`` and
    ``privacy_level`` so a re-run writes the SAME triples (RDF set semantics
    make that a no-op) and the level recorded at request time is the level
    written, never a default.
    """
    from datetime import timezone
    if budget is None:
        budget = _ASSERT_SEARCH_BUDGET_S

    # 2. Identity-resolve `subject` via people_search, inside a budget.
    import time as _time
    _t0 = _time.monotonic()
    search_timed_out = False
    try:
        # The owner's own assertion is an owner_local read (CM041 #296
        # follow-up, 2026-11-18). Undeclared = unknown = L2 withheld, so a
        # known L2 person was missed and a duplicate node was minted.
        search = people_search(subject, limit=5, timeout=budget,
                               destination=pwg_privacy.OWNER_LOCAL)
    except Exception as exc:
        if not _is_timeout(exc):
            return {
                "status": "error",
                "degraded": True,
                "reason": f"identity_resolution_failed: {exc}",
            }, 503
        search_timed_out = True
        search = {"results": []}
    # L1-safe: a duration and a flag, never the subject.
    print(
        "[memory/assert] identity search %.2fs (budget %ss, timed_out=%s)"
        % (_time.monotonic() - _t0, budget, search_timed_out),
        file=sys.stderr, flush=True,
    )

    results = search.get("results", []) if isinstance(search, dict) else []
    strong = [r for r in results
              if r.get("score", 0) >= _ASSERT_STRONG_MATCH_SCORE]

    created_person = False
    person_uri = None
    person_slug = None

    if len(strong) >= 2:
        # Two or more plausible matches within the disambiguation margin ->
        # ask, write NOTHING. If the leader is clearly ahead of the
        # runner-up we still proceed with the leader.
        strong_sorted = sorted(
            strong, key=lambda r: r.get("score", 0), reverse=True
        )
        leader = strong_sorted[0].get("score", 0)
        runner_up = strong_sorted[1].get("score", 0)
        if (leader - runner_up) <= _ASSERT_DISAMBIGUATION_MARGIN:
            candidates = []
            for r in strong_sorted:
                candidates.append({
                    "name": r.get("name", ""),
                    "slug": r.get("slug", ""),
                    "uri": _resolve_person_uri_by_name(r.get("name", "")),
                })
            return {
                "status": "needs_disambiguation",
                "candidates": candidates,
            }, 200
        # Clear leader: fall through and attach to it.
        chosen = strong_sorted[0]
        person_slug = chosen.get("slug")
        person_uri = _resolve_person_uri_by_name(chosen.get("name", ""))
    elif len(strong) == 1:
        chosen = strong[0]
        person_slug = chosen.get("slug")
        person_uri = _resolve_person_uri_by_name(chosen.get("name", ""))

    # LAST CHANCE BEFORE MINTING: ask Oxigraph directly.
    #
    # Everything above resolves via people_search, which reads QDRANT. A node
    # this endpoint minted moments ago is in Oxigraph but NOT yet in Qdrant --
    # Qdrant only gains it on the next contact/wiki sync. So without this
    # check, asserting twice about the same person mints a SECOND node, then a
    # third, and the facts scatter across all of them.
    #
    # That is what the operator hit on 2026-08-06: recording a spouse
    # relationship "worked" but left a duplicate person behind, and the wiki
    # then offered the two halves back as a merge candidate. The person was
    # right there in the graph the whole time; we simply never asked the store
    # that had it.
    #
    # Matching on displayName is the same key _resolve_person_uri_by_name
    # already uses for the Qdrant-hit path, so an assert converges on the same
    # node whether or not Qdrant has caught up yet.
    if person_uri is None:
        person_uri = _resolve_person_uri_by_name(subject)
        if person_uri is not None:
            person_slug = _wiki_slug(subject)

    # The search ran out of time and no node carries this exact name. Minting
    # now would skip the duplicate check the search exists for. The request
    # path SPOOLS the assertion (encrypted at rest, like every other personal
    # store here) and answers 202; the resolver attaches it when the model is
    # free. The resolver path just reports that it is still pending.
    if person_uri is None and search_timed_out:
        if not spool_on_timeout:
            return {"status": "still_pending",
                    "reason": "identity_search_timeout"}, 0
        try:
            spool_id, spooled_fact_id = _spool_assertion(
                subject, fact_text, relationship, asserted_via,
                privacy_level, now or datetime.now(timezone.utc),
            )
        except Exception as exc:
            return {
                "status": "error",
                "degraded": True,
                "reason": (
                    "identity_resolution_timeout: the people search did not "
                    "answer within %ss and the assertion could not be "
                    "spooled (%s); nothing was saved, retry shortly"
                    % (budget, type(exc).__name__)
                ),
                "retry_after_seconds": 30,
            }, 503
        print("[memory/assert] spooled for the resolver (accepted_pending)",
              file=sys.stderr, flush=True)
        return {
            "status": "accepted_pending",
            "spool_id": spool_id,
            "fact_id": spooled_fact_id,
            "status_url": "/api/v1/memory/assert/pending/" + spool_id,
        }, 202

    # Genuinely unknown: mint. A strong search hit whose name no longer
    # resolves in Oxigraph (stale Qdrant point) lands here too -- better a
    # fresh node than a dropped fact.
    if person_uri is None:
        created_person = True
        if person_id:
            person_uri = f"{PWG_NS}person_{person_id}"
        else:
            person_uri, _person_id = _mint_person_uri()
        person_slug = _wiki_slug(subject)

    now = now or datetime.now(timezone.utc)
    now_iso = now.isoformat()

    # 3. Build the SPARQL UPDATE. Mint a uuid fact id (shape matches the
    # existing fact_<hex> ids the readers expect). All user strings are
    # escaped via _sparql_escape_literal -- the single injection defence.
    fact_id = fact_id or ("fact_" + uuid.uuid4().hex[:12])
    fact_uri = f"{PWG_NS}{fact_id}"

    esc_subject = _sparql_escape_literal(subject)
    esc_fact = _sparql_escape_literal(fact_text)
    esc_rel = _sparql_escape_literal(relationship) if relationship else ""
    esc_via = _sparql_escape_literal(asserted_via) if asserted_via else ""

    # When we minted a new Person, give it the minimal node shape
    # contact_syncer writes so the wiki + people list can render it.
    person_seed_triples = ""
    if created_person:
        person_seed_triples = (
            f'  <{person_uri}> a pwg:Person ;\n'
            f'    pwg:displayName "{esc_subject}" ;\n'
            f'    pwg:source "user_asserted" ;\n'
            f'    pwg:createdAt "{now_iso}" .\n'
        )

    # The reified PersonFact. We write BOTH pwg:factConfidence (the brief's
    # canonical confidence predicate, typed xsd:decimal) AND pwg:confidence
    # (the predicate the Memory-tab reader selects), so the fact is both
    # spec-correct and visible to the existing read path. pwg:authoritative
    # true + factSource "user_asserted" mark it as outranking mined facts.
    # User-asserted facts come from a private channel (the owner typing a
    # fact to the assistant), so per the canonical privacy model they are
    # L1 = private/assistant-usable, never L2/publishable. This is the
    # contact_syncer.privacy_model rule for source "user_asserted",
    # inlined here because ical-server.py is a hyphenated, non-importable
    # script and the value is unconditional. Keep in sync with
    # privacy_model.level_for(source="user_asserted") -> "L1".
    fact_triples = (
        f'  <{fact_uri}> a pwg:PersonFact ;\n'
        f'    pwg:aboutPerson <{person_uri}> ;\n'
        f'    pwg:factText "{esc_fact}" ;\n'
        f'    pwg:factSource "user_asserted" ;\n'
        f'    pwg:privacyLevel "{privacy_level}" ;\n'
        f'    pwg:factConfidence "1.0"^^xsd:decimal ;\n'
        f'    pwg:confidence "1.0"^^xsd:decimal ;\n'
        f'    pwg:authoritative true ;\n'
        f'    pwg:factDomain "relationship" ;\n'
        f'    pwg:createdAt "{now_iso}" ;\n'
        f'    pwg:validFrom "{now_iso}" ;\n'
        f'    pwg:belongsToUser <{USER_URI}> .\n'
    )
    if esc_via:
        fact_triples += (
            f'  <{fact_uri}> pwg:assertedVia "{esc_via}" .\n'
        )

    insert_block = (
        "PREFIX pwg: <{ns}>\n"
        "PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>\n"
        "INSERT DATA {{\n"
        "{person}{fact}"
        "}}"
    ).format(ns=PWG_NS, person=person_seed_triples, fact=fact_triples)

    # The relationship scalars live on the Person, so they are
    # DELETE-then-INSERT (replace any prior value) rather than additive.
    # Done as a separate UPDATE statement in the same request, sequenced
    # after the INSERT so a fresh Person node already exists.
    relationship_update = ""
    if relationship:
        # NO `PREFIX` HERE. A SPARQL Update request carries ONE prologue, at
        # the very start; `insert_block` already declares `pwg:` and the
        # declaration stays in scope for every operation after each `;`.
        # Repeating `PREFIX` after a `;` is a parse error -- Oxigraph answers
        # 400, this endpoint wraps it as
        #     503 {"reason": "oxigraph_update_failed: HTTP Error 400"}
        # and the assistant tells the customer "I encountered an error while
        # saving the fact."
        #
        # That is exactly what shipped: EVERY relationship fact failed to
        # save. Reported from a live box on 2026-08-06 -- the operator tried
        # twice in one chat to record a spouse relationship ("<name> is my
        # wife") and got "I am still unable to save this fact ... due to a
        # system error." both times. The plain fact path (no `relationship`)
        # has no second statement, so it never hit this and looked fine --
        # which is why the bug survived: the 200 path and the 503 path differ
        # by one optional field.
        #
        # Bisected against the live Oxigraph on the box, 2026-08-06:
        #   single INSERT DATA ................... 204
        #   single DELETE/WHERE .................. 204
        #   two statements, ONE prologue ......... 204
        #   two statements, REPEATED prologue .... 400   <-- shipped shape
        relationship_update = (
            ";\n"
            "DELETE {{ <{uri}> pwg:relationship ?r }}\n"
            "WHERE {{ <{uri}> pwg:relationship ?r }};\n"
            "DELETE {{ <{uri}> pwg:relationshipType ?rt }}\n"
            "WHERE {{ <{uri}> pwg:relationshipType ?rt }};\n"
            'INSERT DATA {{ <{uri}> pwg:relationship "{rel}" ;\n'
            '  pwg:relationshipType "{rel}" . }}'
        ).format(uri=person_uri, rel=esc_rel)

    sparql = insert_block + relationship_update

    # 4 + 5. Write, queue recompile, respond. Degrade on Oxigraph error.
    try:
        _sparql_update(sparql)
    except Exception as exc:
        return {
            "status": "error",
            "degraded": True,
            "reason": f"oxigraph_update_failed: {exc}",
        }, 503

    queued = _queue_wiki_recompile(person_slug or _wiki_slug(subject))

    return {
        "status": "created_person" if created_person else "stored",
        "person_uri": person_uri,
        "person_slug": person_slug,
        "fact_id": fact_id,
        "relationship": relationship or None,
        "wiki_recompile_queued": queued,
    }, 200


def api_conversation_status(conversation_id):
    """Handle GET /api/v1/conversation/status/{id}."""
    conv_dir = _safe_conversation_dir(conversation_id)
    if conv_dir is None:
        return {"error": "Invalid conversation_id"}, 400
    state_file = conv_dir / "state.json"
    if state_file.is_symlink() or not state_file.is_file():
        return {"error": "Conversation not found"}, 404
    try:
        state = json.loads(state_file.read_text())
    except Exception as exc:
        return {"error": f"Failed to read state: {exc}"}, 500
    return state, 200


# One path segment: starts with a word character, then word chars, '.' or
# '-'. No '/', no NUL, no leading '.', no whitespace; '..' is refused
# separately. Unicode word characters stay legal because the date+name
# fallback id can carry an accented display name.
_SAFE_CONVERSATION_ID_RE = re.compile(r"^\w[\w.-]{0,254}$")


def _valid_conversation_id(conversation_id):
    if not isinstance(conversation_id, str):
        return False
    if ".." in conversation_id:
        return False
    return bool(_SAFE_CONVERSATION_ID_RE.match(conversation_id))


def _safe_conversation_dir(conversation_id):
    """PROCESSING_DIR/<conversation_id>, or None if the id is unsafe.

    The id arrives in a URL path or a POST body and becomes a directory
    name. Refused: anything that is not a single plain path segment (see
    _SAFE_CONVERSATION_ID_RE), a candidate that resolves outside
    PROCESSING_DIR, and a candidate that is itself a symlink.
    """
    if not _valid_conversation_id(conversation_id):
        return None
    root = PROCESSING_DIR.resolve()
    raw = PROCESSING_DIR / conversation_id
    if raw.is_symlink():
        return None
    candidate = raw.resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    if candidate == root:
        return None
    return candidate


def api_conversation_speakers(conversation_id):
    """Handle GET /api/v1/conversation/{id}/speakers.

    Serves the speaker-identity feedback CM048 produced for this
    conversation (06_speaker_feedback.json) back to the capture device so
    it can bind each Hub-inferred name to its LOCAL voiceprint, keyed by
    the opaque voice_fingerprint_ref the device originally attached.

    PRIVACY (locked invariant, HR015 DESIGN section 4): this route only
    ever returns TEXT identity suggestions plus the opaque ref the device
    itself supplied. No voice embedding is stored on the Hub or returned;
    the Hub holds no voiceprint registry. The biometric never crosses the
    wire in either direction.

    Response shape mirrors docs/speaker_label_feedback.schema.json
    (CM048). Returns 202 (not 404) when the conversation exists but the
    speaker-feedback step has not produced its artefact yet, so the device
    knows to poll again rather than give up.
    """
    conv_dir = _safe_conversation_dir(conversation_id)
    if conv_dir is None:
        return {"error": "Invalid conversation_id"}, 400
    if not conv_dir.exists():
        return {"error": f"Conversation '{conversation_id}' not found"}, 404
    feedback_file = conv_dir / "06_speaker_feedback.json"
    if not feedback_file.exists():
        return {
            "conversation_id": conversation_id,
            "status": "pending",
            "labels": [],
            "unresolved_labels": [],
        }, 202
    try:
        feedback = json.loads(feedback_file.read_text())
    except Exception as exc:
        return {"error": f"Failed to read speaker feedback: {exc}"}, 500
    return feedback, 200


# ── Memory tab (CM031 iOS Companion v1.0 LB) ─────────────────────────
#
# The Memory tab is the user's transparency surface: "what has Ostler
# actually inferred about me?" GET returns the user's own PersonFact
# rows from Oxigraph, overlaid with any corrections the user has
# previously made via POST /api/v1/memory/correct/{id}. The correction
# table is append-only, so the original fact is never overwritten in
# storage -- only the response shape reflects the latest correction.
#
# Wire shape (GET):
#   {
#     "facts": [
#       {
#         "id": <stable fact id, used as path-param for correct/forget>,
#         "predicate": <factDomain e.g. "calendar" / "career" / "address">,
#         "object": <human-readable fact text>,
#         "source": <factSource enum, e.g. "google_calendar">,
#         "source_label": <UI-friendly label, e.g. "from your calendar">,
#         "confidence": <0.0-1.0 float>,
#         "corrected": <bool, true if the user has corrected this fact>
#       }, ...
#     ],
#     "count": <int>,
#     "degraded": <bool, only present if upstream unreachable>
#   }
#
# Wire shape (POST /api/v1/memory/correct/{id}):
#   request:  {"newValue": "<new text>"}   OR  {"forget": true}
#   response: {"ok": true, "id": "<id>", "action": "correct"|"forget"}

# Map factSource enum -> UI-friendly label.
# Kept in sync with the CM031 MemoryFactSource enum so iOS renders the
# same label even if the wire `source_label` is empty (defence in
# depth -- iOS still maps `source` independently).
_MEMORY_SOURCE_LABELS = {
    "google_calendar":     "from your calendar",
    "icloud_calendar":     "from your calendar",
    "imessage":            "from your iMessage",
    "whatsapp":            "from your WhatsApp",
    "email":               "from your email",
    "gmail":               "from your email",
    "linkedin":            "from your LinkedIn",
    "facebook":            "from Facebook",
    "safari":              "from your browser",
    "wiki":                "from your wiki",
    "manual":              "you told Ostler",
    "inferred":            "inferred",
}


def _memory_source_label(source: str) -> str:
    """Map a factSource enum value to a UI-friendly label.

    Unknown sources fall back to a generic "from <source>" rather than
    leaking the raw enum to the customer.
    """
    if not source:
        return "inferred"
    return _MEMORY_SOURCE_LABELS.get(
        source, f"from {source.replace('_', ' ')}"
    )


def _memory_corrections_connect():
    """Open the memory_corrections SQLite database.

    Uses the encrypted-DB wrapper from ostler_security. With no key it
    REFUSES (DbKeyMissingError, logged at ERROR); it never opens plaintext.
    """
    MEMORY_CORRECTIONS_DB.parent.mkdir(parents=True, exist_ok=True)
    db_path = str(MEMORY_CORRECTIONS_DB)
    if _ENCRYPTION_KEY:
        conn = _secure_connect(db_path, _ENCRYPTION_KEY)
    else:
        _refuse_plaintext(db_path)  # raises unless plaintext was explicitly allowed
        conn = sqlite3.connect(db_path)
    conn.row_factory = _row_factory_for(conn)
    return conn


def _ensure_memory_corrections_schema(conn) -> None:
    """Create the corrections table if it does not yet exist.

    Append-only: every correction is a new row. Reads collapse to the
    latest row per ``fact_id`` (corrected_at DESC). The
    ``previous_value`` column captures what the user replaced so we can
    surface "you corrected this" without re-reading Oxigraph.

    TODO(security, v1.0.1): chain rows with an HMAC over the previous
    row's digest so tamper-detection is possible. The brief calls this
    out but ostler_security does not yet expose an HMAC-chain helper;
    encryption-at-rest via SQLCipher is the v1.0 floor.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS memory_corrections (\n"
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,\n"
        "  fact_id TEXT NOT NULL,\n"
        "  action TEXT NOT NULL,\n"
        "  previous_value TEXT,\n"
        "  new_value TEXT,\n"
        "  created_at TEXT NOT NULL\n"
        ")"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_memory_corrections_fact_id "
        "ON memory_corrections(fact_id)"
    )
    conn.commit()


def _memory_load_corrections() -> dict:
    """Return the latest correction per fact_id as a dict.

    Returns ``{fact_id: {"action": "correct"|"forget", "new_value":
    str|None, "created_at": str}}`` so callers can look up corrections
    by O(1). Missing DB or any read error returns an empty dict
    (corrections degrade silently; the user still sees their facts).
    """
    if not MEMORY_CORRECTIONS_DB.exists():
        return {}
    try:
        conn = _memory_corrections_connect()
    except Exception:
        return {}
    try:
        _ensure_memory_corrections_schema(conn)
        # latest row per fact_id (group-by-max pattern). SQLite handles
        # the correlated subquery efficiently because of the index.
        rows = conn.execute(
            "SELECT fact_id, action, new_value, created_at "
            "FROM memory_corrections AS c1 "
            "WHERE id = (SELECT MAX(id) FROM memory_corrections AS c2 "
            "            WHERE c2.fact_id = c1.fact_id)"
        ).fetchall()
    except Exception:
        return {}
    finally:
        conn.close()
    return {
        row["fact_id"]: {
            "action": row["action"],
            "new_value": row["new_value"],
            "created_at": row["created_at"],
        }
        for row in rows
    }


def _memory_fact_id(uri: str) -> str:
    """Stable id derived from the fact URI.

    The full URI is too long + injection-shaped for a URL path param,
    so we strip the namespace prefix when present and use what remains
    (which is itself a UUID + "fact_" prefix from the writers). Both
    forms are accepted on the POST path -- we round-trip them through
    the corrections table verbatim.
    """
    prefix = "https://schema.ostler.ai/ontology#"
    if uri.startswith(prefix):
        return uri[len(prefix):]
    return uri


def _memory_query_facts(destination=None) -> list:
    """SPARQL: every PersonFact about the configured user.

    Returns a list of raw fact dicts (uri, text, source, domain,
    confidence, validFrom). Empty list on any failure -- callers wrap
    into a degraded response. We accept facts where source/domain are
    missing (older writers may not have set them) and fall back to
    sensible defaults so the row still renders.
    """
    if not USER_URI:
        return []
    # Confidence is optional on the writer side; coalesce in Python
    # rather than the SPARQL query so we don't drop rows that lack it.
    # TWO ways a fact belongs to this user, and we must match BOTH.
    #
    # THE BUG THIS FIXES (2026-08-08)
    # ------------------------------------------------------------------
    # This query used to match only `pwg:aboutPerson <USER_URI>` -- facts
    # about the user themselves. But the assert endpoint above writes a fact
    # about SOMEONE ELSE and marks ownership separately:
    #
    #     <fact> pwg:aboutPerson   <person_marlow>   # who it is about
    #            pwg:belongsToUser <user_andy>       # whose memory it is
    #
    # So "Jane Doe is your wife" was stored with aboutPerson = jane,
    # `pwg:belongsToUser` was written on line ~1833 and read NOWHERE -- a
    # write-only field, the same defect class as displayNameProvisional
    # (task #658).
    #
    # What that looked like to the customer, 2026-08-08:
    #   in the app:      "I have successfully remembered that Jane Doe
    #                     is your wife."
    #   then on iMessage: "I cannot tell you who your wife is. I do not have
    #                     access to that personal information."
    #
    # It was never a cross-channel problem and never a privacy guardrail. The
    # write succeeded, the fact is in the graph, and the reader was looking in
    # the wrong place -- so EVERY channel was equally blind. The app only
    # looked smarter because it was quoting back what it had just been told.
    #
    # ?about is returned so a caller can name the subject: answering "who is
    # my wife" needs jane's name, not just the sentence.
    # THE SECOND BUG, SAME SHAPE, FOUND 2026-09-16
    # ------------------------------------------------------------------
    # The query above was still asking a question no writer answers. On a
    # live box:
    #
    #     ?s a pwg:PersonFact          0    in EVERY graph
    #     ?s a <urn:ostler:Fact>     990    in the per-user named graph
    #     CONTROL ?s a pwg:Person   3810    so the probe discriminates
    #
    # CM048 -- the conversation-mining pipeline that produces essentially
    # all of a customer's remembered facts -- writes its OWN vocabulary in
    # its OWN named graph (cm048_pipeline/src/ingest.py ~L1008):
    #
    #     GRAPH <urn:ostler:user/<id>> {
    #       <fact> a <urn:ostler:Fact> ;
    #              <urn:ostler:text>   "..." ;   # NOT pwg:factText
    #              <urn:ostler:about>  <...>  ;  # NOT pwg:aboutPerson
    #              <urn:ostler:domain> "..." ;   # NOT pwg:factDomain
    #              <urn:ostler:userId> "..." ;   # NOT pwg:belongsToUser
    #     }
    #
    # So there were TWO mismatches stacked, and fixing either alone still
    # returns nothing: the TYPE and predicate names differ, AND the data
    # sits in a NAMED GRAPH while a SPARQL query with no GRAPH clause reads
    # only the default graph. That second half is easy to miss -- it is the
    # reason the first probe written for this returned 0 for the control too.
    #
    # WHY THE READER MOVES AND NOT THE WRITER. 990 facts are already on this
    # customer's disk in the CM048 vocabulary; rewriting the writer to emit
    # pwg: terms would orphan every one of them and leave the surface empty
    # until a full re-mine. And pwg:PersonFact is NOT dead vocabulary -- it
    # is still written by contact_syncer/facebook_events.py,
    # linkedin_career.py and google_calendar.py -- so the reader has to serve
    # BOTH. Hence a UNION rather than a replacement.
    #
    # The shape is lifted from ostler_hygiene/graph_io.py build_facts_query,
    # which is the canonical dual-vocabulary reader in this repo and has been
    # reading both arms correctly all along. This function simply never used it.
    #
    # USER SCOPING IS CASE-INSENSITIVE ON PURPOSE. USER_ID here has been
    # through identity_resolver.compartment.normalise_user_id, which
    # LOWER-CASES; CM048 writes settings.user_id verbatim, so a box whose
    # operator typed "Jane" has graph <urn:ostler:user/Jane> and userId
    # "Jane" while this module holds "jane". Comparing those raw is the very
    # defect class this commit is closing, so compare folded. USER_ID is
    # already slug-normalised ([a-z0-9_-] only), so it cannot break the IRI
    # or the literal it is interpolated into.
    #
    # L3 IS WITHHELD ON THE CM048 ARM, and that is a requirement of this
    # change rather than an extra. These rows were unreachable before, so
    # turning them on is the moment a privacy stamp starts to matter; CM048
    # forbids L3 on facts (see ostler_hygiene/model.py), and an L3 row
    # appearing here would be a new leak introduced by a fix. Withheld
    # explicitly rather than trusted not to exist.
    # The CM048 arm drops L3 in the query for every destination except
    # owner_local, which serves it labelled (the same rule as the owner arms).
    l3_filter = ('' if destination == pwg_privacy.OWNER_LOCAL else
                 '    FILTER (!BOUND(?privacy) || UCASE(STR(?privacy)) != "L3")\n')
    sparql = (
        'PREFIX pwg: <{ns}>\n'
        'SELECT DISTINCT ?fact ?text ?source ?domain ?conf ?validFrom ?about ?aboutName '
        '?fpriv ?ownerPriv '
        'WHERE {{\n'
        '  {{\n'
        '  ?fact a pwg:PersonFact ; pwg:factText ?text .\n'
        '  {{ ?fact pwg:aboutPerson <{user}> }}\n'
        '  UNION\n'
        '  {{ ?fact pwg:belongsToUser <{user}> }}\n'
        '  OPTIONAL {{ ?fact pwg:aboutPerson ?about .\n'
        '             OPTIONAL {{ ?about pwg:displayName ?aboutName }} }}\n'
        '  OPTIONAL {{ ?fact pwg:factSource ?source }}\n'
        '  OPTIONAL {{ ?fact pwg:factDomain ?domain }}\n'
        '  OPTIONAL {{ ?fact pwg:confidence ?conf }}\n'
        '  OPTIONAL {{ ?fact pwg:validFrom ?validFrom }}\n'
        '  {pf_fact}\n'
        '  {pf_owner}\n'
        '  FILTER NOT EXISTS {{ ?fact pwg:validTo ?end }}\n'
        '  }} UNION {{\n'
        '    GRAPH ?g {{\n'
        '      ?fact a <urn:ostler:Fact> ;\n'
        '            <urn:ostler:text> ?text ;\n'
        '            <urn:ostler:userId> ?uid .\n'
        '      OPTIONAL {{ ?fact <urn:ostler:about> ?about }}\n'
        '      OPTIONAL {{ ?fact <urn:ostler:domain> ?domain }}\n'
        '      OPTIONAL {{ ?fact <urn:ostler:observedAt> ?validFrom }}\n'
        '      OPTIONAL {{ ?fact <urn:ostler:privacyLevel> ?privacy }}\n'
        '      OPTIONAL {{ ?fact <urn:ostler:signalStrength> ?signal }}\n'
        '    }}\n'
        '    FILTER (LCASE(STR(?uid)) = "{user_id}")\n'
        '{l3_filter}'
        '    BIND(?privacy AS ?fpriv)\n'
        '    {pf_owner}\n'
        # CM048 grades a fact qualitatively; the consumer wants a float and
        # falls back to 0.5 on anything unparseable. Mapping here keeps the
        # ordering CM048 intended instead of flattening all 990 to the
        # default. Unrecognised grades stay unbound and take that default.
        '    BIND(IF(STR(?signal) = "strong", 0.9,\n'
        '         IF(STR(?signal) = "medium", 0.6,\n'
        '         IF(STR(?signal) = "weak", 0.3, ?unmapped))) AS ?conf)\n'
        '  }}\n'
        '}}'.format(ns=PWG_NS, user=USER_URI, user_id=USER_ID, l3_filter=l3_filter,
                    # The fact's own level and the owner node's (Archie
                    # 2026-11-17): api_memory_list gates every row through
                    # the shared table for the request's destination. The
                    # CM048 arm has no owner node, so its owner level is
                    # unbound and reads as L3 (fail closed).
                    pf_fact=_pr.optional_level("fact", "fpriv"),
                    pf_owner=_pr.optional_level_iri(USER_URI, "ownerPriv"))
    )
    return _sparql_select(sparql)


def _hygiene_reader():
    """Import the canonical memory-hygiene read-side consumer.

    ``ostler_hygiene`` lives at the repo root (``../ostler_hygiene``);
    mirror the meeting_syncer/identity_resolver import idiom used
    elsewhere in this file. Returns the module, or ``None`` on any
    failure (package absent on this deployment, import error) so the
    caller degrades to raw source facts -- absence of the overlay must
    never break a read.
    """
    try:
        import sys as _sys
        from pathlib import Path as _P
        _repo_root = _P(__file__).resolve().parent.parent
        if str(_repo_root) not in _sys.path:
            _sys.path.insert(0, str(_repo_root))
        from ostler_hygiene import reader as _reader
        return _reader
    except Exception:
        return None


def _hygiene_overlay():
    """Load the hygiene verdict overlay for the memory read path.

    Returns ``(reader_module_or_None, verdicts_dict)``. Reading the
    overlay is best-effort and side-effect-free: a missing package,
    an unreachable Oxigraph or a graph that has never been written all
    collapse to ``{}`` so the memory list behaves exactly as it did
    before the overlay existed (facts active, ranked by raw confidence).
    """
    reader = _hygiene_reader()
    if reader is None:
        return None, {}
    return reader, reader.load_verdicts(_sparql_select)


# ---------------------------------------------------------------------------
# Memory-Hygiene supersession overlay + deterministic current-employer read.
#
# BUG: the daily brief surfaced a stale/arbitrary employer as "current".
# Root cause (see CM061 design/SAMANTHA_STALE_FACT_FINDINGS.md): employer
# was read either as an *arbitrary* name-matched scalar ``pwg:organization``
# triple (Surface B, person_context/person_enrichment) or confidence-first
# from undated self-facts (Surface A, api_memory_list) -- neither respected
# recency, validity, supersession, or cross-signal corroboration, and the
# already-built Memory-Hygiene verdicts (urn:ostler:hygiene) had ZERO read
# consumers.
#
# The fix reads the CURRENT employer deterministically from the reified,
# dated ``career_position`` PersonFacts that hang off the *operator's own
# URI* (never an arbitrary name match -- so a namesake person's node can
# never leak in), overlays the hygiene supersession verdicts, and
# corroborates with the operator's email-domain identity. A closed career
# fact (one carrying ``pwg:endDate`` / "…to <year>") is treated as
# end-of-validity and can never be selected as current.
# ---------------------------------------------------------------------------

# Employer is a LONG-half-life fact, not evergreen (Q4 resolved by the
# operator: people change jobs). We keep the current employer sticky for
# ~3 years of corroboration but let a newer, corroborated employer
# supersede it. This constant documents that policy for the clarify
# trigger designed in EMPLOYER_IDENTITY_MERGE_PLAN.md.
EMPLOYER_HALF_LIFE_DAYS = 365 * 3

_HYGIENE_GRAPH = "urn:ostler:hygiene"
# Verdict statuses that must drop a fact from every read surface. Mirrors
# ostler_hygiene.model STATUS_SUPERSEDED / STATUS_ARCHIVED / STATUS_DELETED.
_HYGIENE_DROP_STATUSES = frozenset({"superseded", "archived", "deleted"})


def _hygiene_verdicts() -> dict:
    """LEFT-JOIN source: the Memory-Hygiene verdict overlay.

    Returns ``{fact_uri: {"status": str, "effective_weight": float|None,
    "superseded_by": str|None}}`` read from the isolated
    ``<urn:ostler:hygiene>`` named graph. Never raises: any failure (graph
    absent, Oxigraph down, hygiene never run) yields ``{}`` so the read
    paths degrade to raw source facts exactly as before this overlay
    existed -- absence of a verdict means "active + full weight" per the
    hygiene contract (ostler_hygiene/weight.py).
    """
    try:
        rows = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?fact ?status ?eff ?supBy WHERE {{\n'
            '  GRAPH <{g}> {{\n'
            '    ?v a pwg:HygieneVerdict ; pwg:verdictFact ?fact ; '
            'pwg:factStatus ?status .\n'
            '    OPTIONAL {{ ?v pwg:effectiveWeight ?eff }}\n'
            '    OPTIONAL {{ ?v pwg:supersededBy ?supBy }}\n'
            '  }}\n'
            '}}'.format(ns=PWG_NS, g=_HYGIENE_GRAPH)
        )
    except Exception:
        return {}
    out = {}
    for r in rows:
        uri = r.get("fact")
        if not uri:
            continue
        try:
            eff = float(r["eff"]) if r.get("eff") not in (None, "") else None
        except (TypeError, ValueError):
            eff = None
        out[uri] = {
            "status": (r.get("status") or "active").strip().lower(),
            "effective_weight": eff,
            "superseded_by": r.get("supBy") or None,
        }
    return out


def _hygiene_dropped(uri: str, verdicts: dict) -> bool:
    """True if the fact carries a superseded/archived/deleted verdict."""
    v = verdicts.get(uri)
    return bool(v) and v.get("status") in _HYGIENE_DROP_STATUSES


def _hygiene_weight(uri: str, verdicts: dict, fallback: float) -> float:
    """effectiveWeight from the overlay, else the raw confidence fallback.

    This is the rank key the hygiene design specifies consumers use in
    place of raw confidence (weight.py:166).
    """
    v = verdicts.get(uri)
    if v and v.get("effective_weight") is not None:
        return v["effective_weight"]
    return fallback


def _levels_for(subject_var, uris):
    """Privacy level per subject IRI, read with ONE query scoped to those subjects.

    Two-phase reads (2026-11-19): the caller first selects its rows WITHOUT a
    privacy level, then asks here for the levels of exactly those subjects.
    The scope goes INSIDE the level subquery (pwg_privacy.sparql_effective_level
    subjects=), so the store is not aggregated per call. Returns {iri: level}
    with absent subjects missing, which is the same as an unbound OPTIONAL.
    """
    iris = sorted({u for u in uris if u})
    out = {}
    for i in range(0, len(iris), 500):
        chunk = iris[i:i + 500]
        sparql = (
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?{s} ?lvl WHERE {{\n'
            '  VALUES ?{s} {{ {vals} }}\n'
            '  {opt}\n'
            '}}'.format(
                ns=PWG_NS, s=subject_var,
                vals=" ".join("<%s>" % u for u in chunk),
                opt=_pr.optional_level(subject_var, "lvl", subjects=chunk))
        )
        for row in _sparql_select(sparql):
            if row.get("lvl") is not None:
                out[row[subject_var]] = row["lvl"]
    return out


def _hygiene_drop_retired(fact_rows, overlay=None):
    """Drop the fact rows the Memory-Hygiene pass retired.

    Read-side consumer for the person-page fact lists (``person_context`` /
    ``person_enrichment``). ``build_facts_query`` (ostler_hygiene/graph_io)
    scores facts about EVERY person, not just the operator, so a person
    page must honour the same superseded/archived/deleted verdicts the
    memory tab (``api_memory_list``) already does -- otherwise a fact the
    pass retired keeps surfacing on the person card ("ships dark" on these
    two surfaces).

    Each row is keyed by its ``f`` binding (the fact URI selected by the
    caller's SPARQL). Routed through the ONE canonical overlay reader
    (``_hygiene_overlay`` -> ``ostler_hygiene.reader``); no second, drifting
    verdict parser. Fail-safe: an empty overlay (hygiene never run, Oxigraph
    down, absent graph) or a row with no ``f`` binding is kept unchanged --
    absence of a verdict means "active" per the hygiene contract. Never
    raises.
    """
    hygiene, verdicts = overlay if overlay is not None else _hygiene_overlay()
    if hygiene is None or not verdicts:
        return fact_rows
    return [
        r for r in fact_rows
        if not hygiene.is_dropped(r.get("f", ""), verdicts)
    ]


def _career_month(value: str) -> str:
    """Normalise a career date to a lexically-sortable ``YYYY-MM`` prefix.

    Accepts ``YYYY`` / ``YYYY-MM`` / ``YYYY-MM-DD`` / ISO datetimes.
    Returns ``""`` when absent so undated facts sort last.
    """
    if not value:
        return ""
    return str(value).strip()[:7]


def _norm_org(org: str) -> str:
    """Unicode-aware key for org comparison.

    NFKC + casefold, then keep letters, marks and digits from EVERY script
    (CJK, Cyrillic, Arabic, ...). Punctuation and whitespace are dropped.
    An empty result means "unknown": callers must treat it as never equal
    to anything (see ``_orgs_differ``), never as a match.
    """
    text = unicodedata.normalize("NFKC", org or "").casefold()
    return "".join(ch for ch in text if unicodedata.category(ch)[0] in "LMN")


def _orgs_differ(a: str, b: str) -> bool:
    """True when two employer strings name different organisations.

    An unknown (empty-key) side is never equal to anything except the
    identical raw string, so a non-Latin employer can never collapse onto
    another one just because both normalise to "".
    """
    ka, kb = _norm_org(a), _norm_org(b)
    if not ka or not kb:
        return (a or "").strip().casefold() != (b or "").strip().casefold()
    return ka != kb


def _operator_email_domains() -> set:
    """Email-domain identities on the operator's OWN node.

    An ``acme.com`` email identity corroborates an "ACME" career fact.
    Read strictly off ``USER_URI`` so a namesake's contact email can
    never contribute. Never raises.
    """
    if not USER_URI:
        return set()
    try:
        rows = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?value WHERE {{\n'
            '  <{user}> pwg:hasIdentifier ?id .\n'
            '  ?id pwg:identifierType ?type ; pwg:identifierValue ?value .\n'
            '  FILTER(LCASE(STR(?type)) = "email")\n'
            '}}'.format(ns=PWG_NS, user=USER_URI)
        )
    except Exception:
        return set()
    domains = set()
    for r in rows:
        val = (r.get("value") or "").strip().lower()
        if "@" in val:
            dom = val.rsplit("@", 1)[1]
            if dom:
                domains.add(dom)
    return domains


# Free/consumer email hosts never corroborate an *employer* -- someone
# emailing from gmail.com does not work at "Gmail".
_GENERIC_EMAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com",
    "live.com", "yahoo.com", "icloud.com", "me.com", "proton.me",
    "protonmail.com", "aol.com", "msn.com", "gmx.com",
})


def _domain_corroborates(org: str, domains: set):
    """Return the matching domain if an email domain backs this org.

    ``ACME`` ↔ ``acme.com`` corroborates; consumer hosts never do.
    """
    o = _norm_org(org)
    if not o:
        return None
    for dom in domains:
        if dom in _GENERIC_EMAIL_DOMAINS:
            continue
        label = _norm_org(dom.split(".")[0])
        if label and (label in o or o in label):
            return dom
    return None


def _query_operator_career_facts(outbound: bool = False, destination=None) -> list:
    """Reified, dated ``career_position`` facts about the operator.

    Read off ``USER_URI`` only. Returns raw binding dicts (fact, org,
    title, startDate, endDate, factText, conf). Never raises.

    F6 (Archie re-review — keying decision, RESOLVED):
    The resolver keys on ``pwg:factType "career_position"``, NOT
    ``pwg:factDomain = "relationship"``. This is CORRECT per CM061
    design/EMPLOYER_IDENTITY_MERGE_PLAN.md §0/§2/§3/§4: the operator's
    employer history is modelled as reified, dated ``career_position``
    PersonFacts hanging off the operator's own URI (Node-A owns "the
    reified ``career_position`` facts"), and an onboarding current-employer
    correction writes a ``career_position`` supersession (§3.3, §4). The
    generic ``factDomain = "relationship"`` stamp on the
    ``POST /api/v1/memory/assert`` write path is a SEPARATE, broader bucket
    (any user-asserted relationship fact) and is deliberately NOT the key
    here — narrowing to ``career_position`` is what keeps a namesake's
    generic relationship facts out of the employer resolution. Making a
    user-typed "I now work at X" reach this resolver is a WRITE-side change
    to that assert endpoint (emit a ``career_position`` fact), out of scope
    for this read-path PR; tracked as the first-pass MED finding, not a
    defect in the resolver's keying.

    ``outbound=True`` is the path that leaves the box (``/api/v1/employer``,
    read by the brief agent): each fact's own ``pwg:privacyLevel`` and the
    operator node's are read, most-restrictive wins, and a fact with no
    parseable level on either axis is dropped (same rule as the brief's
    ``_get_person_facts``). The default ``False`` keeps the on-box Hub
    screens (Memory tab, person_context) seeing every level.
    """
    if not USER_URI:
        return []
    try:
        rows = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?fact ?org ?title ?startDate ?endDate ?factText ?conf '
            'WHERE {{\n'
            '  ?fact pwg:aboutPerson <{user}> ; a pwg:PersonFact ; '
            'pwg:factType "career_position" .\n'
            '  OPTIONAL {{ ?fact pwg:organization ?org }}\n'
            '  OPTIONAL {{ ?fact pwg:jobTitle ?title }}\n'
            '  OPTIONAL {{ ?fact pwg:startDate ?startDate }}\n'
            '  OPTIONAL {{ ?fact pwg:endDate ?endDate }}\n'
            '  OPTIONAL {{ ?fact pwg:factText ?factText }}\n'
            '  OPTIONAL {{ ?fact pwg:confidence ?conf }}\n'
            '  FILTER NOT EXISTS {{ ?fact pwg:validTo ?vt }}\n'
            '}}'.format(ns=PWG_NS, user=USER_URI)
        )
        # Phase 2: levels of exactly these facts and of the operator node, each
        # scoped (see _levels_for). Same values the old OPTIONALs bound.
        _flv = _levels_for("fact", [_r["fact"] for _r in rows])
        _olv = _levels_for("person", [USER_URI]).get(USER_URI)
        for _r in rows:
            _r["fpriv"] = _flv.get(_r["fact"])
            _r["ownerPriv"] = _olv
    except Exception:
        return []
    if outbound:
        rows = [r for r in rows
                if not _pr.outbound_hidden({"privacy_level": _pr.level_input(r.get("fpriv"))},
                                           destination=destination,
                                         owner_level=_pr.level_input(r.get("ownerPriv")))]
    return rows


def _select_current_employer(outbound: bool = False, destination=None) -> dict:
    """Deterministically resolve the operator's CURRENT employer.

    Combines three signals (the operator's stated corroboration
    requirement): the dated LinkedIn ``career_position`` facts, the
    Memory-Hygiene supersession overlay, and the operator's own
    email-domain identity. Selection is fully deterministic:

      1. drop career facts the hygiene overlay marks
         superseded/archived/deleted;
      2. keep only OPEN-ENDED facts (no ``pwg:endDate`` -> "to present")
         as current-employer candidates -- a fact carrying an end date is
         a *former* role and can never be selected as current;
      3. rank the survivors by (email-domain corroboration, latest
         ``startDate``, effectiveWeight/confidence, org name) and take
         the top;
      4. if two *different* open-ended orgs tie on all of the above,
         surface a conflict instead of guessing.

    Because candidates are gathered strictly off ``USER_URI`` and the
    reified career facts, an arbitrary name-matched scalar
    ``pwg:organization`` -- including a namesake real person's employer
    wrongly sharing the operator's name-space -- can never be returned.

    Returns a dict; ``found: False`` when no evidence exists. Never
    raises.
    """
    result = {"found": False}
    if not USER_URI:
        return result

    verdicts = _hygiene_verdicts()
    domains = _operator_email_domains()
    raw = _query_operator_career_facts(outbound=outbound, destination=destination)
    # F3 (Archie re-review): the operator's OWN memory-tab corrections are
    # authoritative over the source triples. A career fact the operator has
    # explicitly forgotten via POST /api/v1/memory/correct/{id} MUST never be
    # selectable as the current employer. Before this fix the corrections
    # overlay was consulted only by ``api_memory_list``, so a user's manual
    # "forget" silently bypassed the resolver and the forgotten employer kept
    # surfacing on the brief. Load the overlay fresh here and drop any
    # forgotten career fact BEFORE ranking. Degrades safely: a missing
    # corrections DB yields ``{}`` so the behaviour is unchanged.
    corrections = _memory_load_corrections()

    # Was ANY operator email-domain identity linked to USER_URI to attempt
    # corroboration with? On the operator's REAL, fragmented graph the
    # employer-email identity lives on a separate, un-merged fragment node
    # (EMPLOYER_IDENTITY_MERGE_PLAN.md -- "Node-D"), NOT on USER_URI, so
    # ``domains`` is empty and multi-signal corroboration is IMPOSSIBLE --
    # not merely unmatched. We track that distinction so an uncorroborated
    # result on a fragmented graph can be flagged honestly instead of
    # silently no-opping to a bare, over-confident ``career_fact``.
    corroboration_available = bool(domains)

    candidates = []
    former = []
    for r in raw:
        uri = r.get("fact", "")
        if uri and _hygiene_dropped(uri, verdicts):
            continue
        # F3: a user-forgotten career fact drops out entirely -- not even a
        # ``former`` candidate. Corrections are keyed by the namespace-
        # stripped fact id (see ``_memory_fact_id`` / ``api_memory_correct``).
        # ``forget`` is the memory tab's "this is wrong, drop it" instruction;
        # it must supersede the source triple on the resolver too.
        if uri:
            _corr = corrections.get(_memory_fact_id(uri))
            if _corr and _corr.get("action") == "forget":
                continue
        org = (r.get("org") or "").strip()
        if not org:
            continue
        try:
            conf = float(r["conf"]) if r.get("conf") not in (None, "") else 0.5
        except (TypeError, ValueError):
            conf = 0.5
        end = (r.get("endDate") or "").strip()
        text = (r.get("factText") or "").strip()
        cand = {
            "employer": org,
            "job_title": (r.get("title") or "").strip(),
            "start_date": _career_month(r.get("startDate", "")),
            "end_date": _career_month(end),
            "fact_uri": uri,
            "weight": _hygiene_weight(uri, verdicts, conf),
            "corroborating_domain": _domain_corroborates(org, domains),
            "fact_text": text,
        }
        if end:
            former.append(cand)
        else:
            candidates.append(cand)

    if not candidates:
        # No open-ended career fact. If a single non-generic employer
        # email domain exists, surface it as a weak, email-only signal
        # rather than falling back to an arbitrary scalar org.
        emp_domains = [d for d in domains if d not in _GENERIC_EMAIL_DOMAINS]
        if len(emp_domains) == 1:
            dom = emp_domains[0]
            return {
                "found": True,
                "employer": dom.split(".")[0].upper(),
                "job_title": "",
                "start_date": "",
                "confidence": 0.4,
                "conflict": False,
                "corroboration": [f"email_domain ({dom})"],
                "signal": "email_only",
                # Weak email-only signal: no career fact to corroborate,
                # but the identity IS on USER_URI so this is not the
                # fragmented-graph no-op.
                "verified": False,
                "corroboration_available": True,
                "identity_fragmented": False,
                "source_fact": None,
                "former_employers": [c["employer"] for c in former],
            }
        return result

    # Deterministic rank: corroborated-first, then latest start, then
    # weight, then org name (final tie-break for total determinism).
    def _rank(c):
        return (
            1 if c["corroborating_domain"] else 0,
            c["start_date"],
            c["weight"],
            c["employer"],
        )

    candidates.sort(key=_rank, reverse=True)
    best = candidates[0]

    # Conflict: another open-ended candidate with a DIFFERENT org that
    # ranks identically (same corroboration + same start) -- genuinely
    # indistinguishable, so surface rather than guess.
    best_key = _rank(best)[:2]
    conflicting = [
        c["employer"] for c in candidates[1:]
        if _rank(c)[:2] == best_key and _orgs_differ(c["employer"], best["employer"])
    ]

    corroborated = bool(best["corroborating_domain"])

    # A career fact stands, but if the operator has NO email-domain
    # identity linked to USER_URI at all, multi-signal corroboration was
    # IMPOSSIBLE (not merely unmatched). That is the operator's real,
    # fragmented graph: the employer-email identity sits on an un-merged
    # fragment node, so ``domains`` came back empty and the corroboration
    # step silently no-ops. Make the no-op HONEST -- flag the result
    # unverified, cap its confidence below the confident band, add a
    # corroboration note, and leave a stderr marker. Full efficacy of this
    # resolver depends on the onboarding identity-merge (CM051 end-of-
    # install confirmation, EMPLOYER_IDENTITY_MERGE_PLAN.md) collapsing the
    # fragments onto USER_URI so ``domains`` is populated and this branch
    # stops firing.
    identity_fragmented = (not corroborated) and (not corroboration_available)

    corroboration = ["linkedin_career (to present)"]
    if corroborated:
        corroboration.append(f"email_domain ({best['corroborating_domain']})")
    if best["start_date"]:
        corroboration.append(f"recency (start {best['start_date']})")
    if identity_fragmented:
        corroboration.append(
            "uncorroborated: no operator email identity linked to USER_URI "
            "(corroboration impossible pending identity merge)"
        )

    # Confidence blends the signals: an open-ended career fact that a
    # non-generic email domain corroborates is high-confidence current,
    # even when the source fact carries no pwg:confidence of its own
    # (the confirmed shape) -- the two independent signals are what
    # earn the confidence. effectiveWeight/confidence only lifts the
    # base, never caps it.
    confidence = max(best["weight"], 0.5)    # open-ended career fact base
    confidence += 0.2                        # "to present" open-ended
    if corroborated:
        confidence += 0.25                   # email-domain corroboration
    if conflicting:
        confidence = min(confidence, 0.5)    # unresolved conflict caps it
    if identity_fragmented:
        # An uncorroborated guess on a fragmented graph must never read as
        # a confident answer. Cap it below the corroborated/normal band.
        confidence = min(confidence, 0.4)
    confidence = round(max(0.0, min(0.99, confidence)), 3)

    if identity_fragmented:
        signal = "career_fact_unverified"
    elif corroborated:
        signal = "corroborated"
    else:
        signal = "career_fact"

    if identity_fragmented:
        print(
            "[current-employer] uncorroborated result for operator employer "
            f"{best['employer']!r}: no email identity linked to USER_URI -- "
            "corroboration impossible on a fragmented graph. Result flagged "
            "unverified pending identity merge "
            "(EMPLOYER_IDENTITY_MERGE_PLAN.md).",
            file=sys.stderr,
            flush=True,
        )

    return {
        "found": True,
        "employer": best["employer"],
        "job_title": best["job_title"],
        "start_date": best["start_date"],
        "confidence": confidence,
        "conflict": bool(conflicting),
        "conflicting_employers": conflicting,
        "corroboration": corroboration,
        "signal": signal,
        # Honest corroboration status. ``verified`` is True only when an
        # operator email domain actually backs the org. ``identity_
        # fragmented`` marks the specific no-op case where corroboration
        # could not even be attempted because no operator email identity
        # is linked to USER_URI (pending identity merge).
        "verified": corroborated,
        "corroboration_available": corroboration_available,
        "identity_fragmented": identity_fragmented,
        "source_fact": best["fact_uri"] or None,
        "former_employers": [c["employer"] for c in former],
    }


def _current_employer_safe(outbound: bool = False, destination=None) -> dict:
    """``_select_current_employer`` wrapped so no read path can 5xx.

    ``outbound=True`` withholds L3 career facts (see
    ``_query_operator_career_facts``)."""
    try:
        return _select_current_employer(outbound=outbound, destination=destination)
    except Exception:
        return {"found": False}


def api_memory_list(destination=None):
    """Handle GET /api/v1/memory.

    Returns the user's own facts overlaid with any user-applied
    corrections. Sorted by (confidence desc, validFrom desc) and capped
    at ``MEMORY_LIMIT``. Never 5xx: on upstream failure returns 200
    with ``{"facts": [], "count": 0, "degraded": true, "reason": ...}``
    so the iOS Memory tab can decide between empty-state and
    degraded-banner UX.

    Privacy: each fact is served only when the shared table lets its level
    leave for ``destination`` (undeclared = ``unknown``); ``withheld_private``
    counts the facts withheld for it. The degraded shapes carry no count:
    nothing was checked.

    USER_ID guard: a Hub with no USER_ID configured cannot answer this
    endpoint meaningfully (we'd return a global fact dump). We return
    the degraded shape with reason="user_id_not_configured" so the iOS
    tab can prompt the user to finish onboarding.
    """
    if not USER_URI:
        return {
            "facts": [],
            "count": 0,
            "degraded": True,
            "reason": "user_id_not_configured",
        }
    try:
        raw_facts = _memory_query_facts(destination)
    except Exception as exc:
        return {
            "facts": [],
            "count": 0,
            "degraded": True,
            "reason": f"oxigraph_unreachable: {exc}",
        }

    corrections = _memory_load_corrections()
    # Memory-Hygiene overlay (LEFT JOIN urn:ostler:hygiene). Empty {} when
    # hygiene has never run -> behaviour is unchanged from pre-overlay.
    # A verdict lets the pass RETIRE a fact (superseded/archived/deleted)
    # and re-rank survivors by effectiveWeight instead of raw confidence.
    # Routed through the canonical ostler_hygiene reader (Phase 2); the
    # employer resolver's own inline overlay is orthogonal.
    hygiene, verdicts = _hygiene_overlay()
    # F12b (cut #17 iOS walk): the userId / belongsToUser scoping above says
    # whose MEMORY a fact is in, not who it is ABOUT. "About you" listed a
    # contact speaking at an event and a relative's job as the owner's. A
    # fact is the owner's when its subject is the owner (pwg user node or the
    # CM048 urn:ostler:user/<id>) or when it names no subject at all (legacy
    # writers); everything else goes to "about_others", carrying the
    # subject's name, so "who is my wife" still has its answer.
    owner_subjects = {USER_URI.lower(), f"urn:ostler:user/{USER_ID}".lower()}

    out = []
    others = []
    # Facts this destination may not see (Archie 2026-11-17). Every Hub
    # route is outbound: each row's own level and the owner node's go
    # through the shared table (may_leave) for the request's destination,
    # and a missing level is L3. L3 is served to owner_local only (this
    # Mac's loopback, labelled "private"); the iPhone is off-box even with
    # the owner bearer. The count lets the app say "N private items, see
    # the Hub" instead of looking empty.
    withheld_private = 0
    for row in raw_facts:
        uri = row.get("fact", "")
        about = (row.get("about") or "").strip()
        about_owner = (not about) or about.lower() in owner_subjects
        if hygiene is not None and hygiene.is_dropped(uri, verdicts):
            # Retired by the hygiene pass -- withheld from the surface
            # exactly like a user "forget" (the source triple stays put).
            continue
        fact_id = _memory_fact_id(uri)
        _rec = {"privacy_level": _pr.level_input(row.get("fpriv"))}
        _owner_lvl = _pr.level_input(row.get("ownerPriv"))
        text = row.get("text", "") or ""
        source = row.get("source", "") or ""
        domain = row.get("domain", "") or "fact"
        try:
            confidence = float(row.get("conf", 0.5))
        except (TypeError, ValueError):
            confidence = 0.5
        valid_from = row.get("validFrom", "") or ""
        # Rank key: the overlay's effectiveWeight where present, else raw
        # confidence (unchanged pre-hygiene ordering for un-scored facts).
        rank = (
            hygiene.rank_weight(uri, verdicts, confidence)
            if hygiene is not None else confidence
        )

        corrected = False
        correction = corrections.get(fact_id)
        if correction:
            if correction["action"] == "forget":
                # Hide forgotten facts. The row stays in Oxigraph (we
                # don't delete the original triple); the user's
                # explicit "forget" instruction simply withholds it
                # from this surface.
                continue
            if correction["action"] == "correct" and correction.get(
                "new_value"
            ):
                text = correction["new_value"]
                source = "user_correction"
                corrected = True

        # After forget/hygiene, so the count is only what privacy withheld.
        if _pr.outbound_hidden(_rec, _owner_lvl, destination):
            withheld_private += 1
            continue

        (out if about_owner else others).append({
            "id": fact_id,
            "predicate": domain,
            "object": text,
            "source": source,
            "source_label": (
                "you corrected this"
                if corrected else _memory_source_label(source)
            ),
            "confidence": round(confidence, 3),
            "corrected": corrected,
            "valid_from": valid_from,
            # Private sort key (hygiene effectiveWeight or confidence);
            # popped before the response so the wire shape is unchanged.
            "_rank": rank,
            **_pr.label_for(_rec, _owner_lvl, destination),
            **({} if about_owner else {
                "about_name": (row.get("aboutName") or "").strip(),
            }),
        })

    # An owner instruction lives in the corrections DB, not Oxigraph. It is
    # gated like every row (no missing-level exception) and its withheld
    # rows are counted into the same tally.
    _instr_withheld = [0]
    out.extend(_owner_instruction_facts(destination, _instr_withheld))
    withheld_private += _instr_withheld[0]
    # Sort by (rank desc, valid_from desc) where rank is the hygiene
    # overlay's effectiveWeight when present, else raw confidence
    # (unchanged pre-hygiene ordering). Stable for ties so the order
    # stays deterministic between calls -- the iOS list uses the order
    # to drive its diffable data source.
    out.sort(
        key=lambda f: (f["_rank"], f["valid_from"]),
        reverse=True,
    )
    out = out[:MEMORY_LIMIT]
    others.sort(key=lambda f: (f["_rank"], f["valid_from"]), reverse=True)
    others = others[:MEMORY_LIMIT]
    for f in out + others:
        f.pop("_rank", None)
    response = {"facts": out, "count": len(out), "about_others": others,
                "withheld_private": withheld_private}
    # Overlay the deterministically-resolved current employer so the
    # brief LLM never has to guess it from the flat fact list. Guarded:
    # a failure here must not degrade the Memory tab.
    # The employer leaves the box like every Hub route: it is resolved for
    # the request's declared destination through may_leave (via the
    # outbound career-fact filter), so an L2 or L3 employer never reaches a
    # caller that did not declare an own-channel destination. Undeclared
    # (``None``) is ``unknown``, the strictest row.
    employer = _current_employer_safe(outbound=True, destination=destination)
    if employer.get("found"):
        response["current_employer"] = employer
    return response


# ── Owner instructions (durable, Memory-tab visible) ────────────────
# A standing instruction the owner gives in chat ("ignore calendar Work for
# notifications", "don't nudge me about Jane") is stored here, in the same
# encrypted corrections database as the Memory tab, so the tab can show it
# and the forget action can undo it. Consumers (the daily brief) read the
# ACTIVE rows at run time; nothing is cached in the consumer.
#
# A person is stored by URI, never by name. A name that matches more than one
# person (or none) writes nothing: the caller is told the candidates and asks
# the owner which one. Contract: assistant_api/contracts/owner_instructions_v1.json.
OWNER_INSTRUCTION_KINDS = ("exclude_calendar", "mute_person")
OWNER_INSTRUCTION_VALUE_MAX = 200
_OWNER_INSTRUCTION_COLUMNS = {"person_uri": "TEXT", "person_name": "TEXT"}


def _owner_instructions_ensure(conn) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS owner_instructions (\n"
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,\n"
        "  kind TEXT NOT NULL,\n"
        "  value TEXT NOT NULL,\n"
        "  source_turn TEXT,\n"
        "  created_at TEXT NOT NULL,\n"
        "  cancelled_at TEXT,\n"
        "  person_uri TEXT,\n"
        "  person_name TEXT\n"
        ")"
    )
    # Older stores predate the person columns; add them in place.
    have = {r[1] for r in conn.execute("PRAGMA table_info(owner_instructions)").fetchall()}
    for col, typ in _OWNER_INSTRUCTION_COLUMNS.items():
        if col not in have:
            conn.execute(f"ALTER TABLE owner_instructions ADD COLUMN {col} {typ}")
    conn.commit()


_OI_SELECT = (
    "SELECT id, kind, value, source_turn, created_at, person_uri, person_name "
    "FROM owner_instructions "
)


def _owner_instruction_row(row) -> dict:
    out = {
        "id": int(row[0]),
        "kind": row[1],
        "value": row[2],
        "source_turn": row[3] or "",
        "created_at": row[4],
        "person_uri": row[5],
        "person_name": row[6],
    }
    if out["kind"] == "mute_person":
        out["value"] = row[6] or row[2]
    return out


def _persons_named(name: str) -> list:
    """Every Person whose displayName equals ``name`` (case-insensitive).

    Returns ``[{"uri": ..., "name": ...}]``. Raises when the graph cannot be
    read: the caller must then write nothing, never guess.
    """
    rows = _sparql_select(
        'PREFIX pwg: <{ns}>\n'
        'SELECT ?person ?name WHERE {{\n'
        '  ?person a pwg:Person ; pwg:displayName ?name .\n'
        '  FILTER(lcase(str(?name)) = lcase("{name}"))\n'
        '}}'.format(ns=PWG_NS, name=_sparql_escape_literal(name))
    )
    seen, out = set(), []
    for r in rows or []:
        uri = r.get("person")
        if uri and uri not in seen:
            seen.add(uri)
            out.append({"uri": uri, "name": r.get("name") or name})
    return out


def _clean_instruction_value(value):
    if not isinstance(value, str) or not value.strip():
        return None
    v = value.strip()
    return v if len(v) <= OWNER_INSTRUCTION_VALUE_MAX else None


CALENDAR_NAME_WINDOW_DAYS = 14


def _calendar_names_seen(days=CALENDAR_NAME_WINDOW_DAYS) -> list:
    """The distinct calendar names on the feeds' events in the window.

    These are the names the daily brief matches an exclusion against. A
    calendar with no event in the window is not seen, so the caller's reply
    lists the names it CAN see. Raises when the feeds cannot be read.
    """
    names = set()
    for event in calendar_payload(days).get("events", []):
        name = event.get("calendar")
        if isinstance(name, str) and name.strip():
            names.add(name.strip())
    return sorted(names, key=str.casefold)


def owner_instruction_add(payload: dict, now=None):
    """Handle POST /api/v1/owner-instructions. Idempotent per target.

    exclude_calendar: keyed on the calendar name.
    mute_person: keyed on the person URI. A ``person_uri`` in the body must be
    one of the candidates for ``value``; without it, exactly one match is
    needed. Zero matches -> 404 ``no_match``; several -> 409 ``ambiguous``.
    In both cases nothing is written and ``candidates`` lists the people.
    """
    if not isinstance(payload, dict):
        return {"error": "body must be an object"}, 400
    kind = payload.get("kind")
    source_turn = payload.get("source_turn")
    if kind not in OWNER_INSTRUCTION_KINDS:
        return {"error": "kind must be one of " + ", ".join(OWNER_INSTRUCTION_KINDS)}, 400
    value = _clean_instruction_value(payload.get("value"))
    if value is None:
        return {"error": "value must be a non-empty string of at most 200 characters"}, 400
    now = now or (datetime.utcnow().isoformat() + "Z")

    if kind == "exclude_calendar":
        # A rule must name a calendar the feeds carry, or it matches nothing
        # and the owner is told it was saved. Refused calls write nothing.
        try:
            names = _calendar_names_seen()
        except Exception as exc:
            return {"ok": False, "degraded": True,
                    "reason": f"calendars_unreadable: {exc}"}, 503
        if not names:
            return {"ok": False, "degraded": True,
                    "reason": "calendars_unreadable: no calendar names on the feeds"}, 503
        if value.casefold() not in {n.casefold() for n in names}:
            # Not seen in the window: the calendar may exist but has no event
            # here, so the reply says "not seen recently", not "no match".
            return {"ok": False, "error": "not_seen_recently",
                    "candidates": [{"name": n} for n in names]}, 404

    person_uri, person_name = None, None
    if kind == "mute_person":
        try:
            found = _persons_named(value)
        except Exception as exc:
            return {"ok": False, "degraded": True,
                    "reason": f"graph_unreachable: {exc}"}, 503
        wanted = payload.get("person_uri")
        if isinstance(wanted, str) and wanted.strip():
            hit = [c for c in found if c["uri"] == wanted.strip()]
            if not hit:
                return {"ok": False, "error": "person_uri is not a match for this name",
                        "candidates": found}, 409
        else:
            if not found:
                return {"ok": False, "error": "no_match", "candidates": []}, 404
            if len(found) > 1:
                return {"ok": False, "error": "ambiguous", "candidates": found}, 409
            hit = found
        person_uri, person_name = hit[0]["uri"], hit[0]["name"]
        value = person_name

    try:
        conn = _memory_corrections_connect()
    except Exception as exc:
        return {"ok": False, "degraded": True,
                "reason": f"corrections_db_unreachable: {exc}"}, 503
    try:
        _owner_instructions_ensure(conn)
        if kind == "mute_person":
            hit_row = conn.execute(
                _OI_SELECT + "WHERE kind = ? AND person_uri = ? AND cancelled_at IS NULL",
                (kind, person_uri)).fetchone()
        else:
            hit_row = conn.execute(
                _OI_SELECT + "WHERE kind = ? AND value = ? AND cancelled_at IS NULL",
                (kind, value)).fetchone()
        if hit_row:
            return {"ok": True, "created": False,
                    "instruction": _owner_instruction_row(hit_row)}, 200
        cur = conn.execute(
            "INSERT INTO owner_instructions "
            "(kind, value, source_turn, created_at, person_uri, person_name) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (kind, value, str(source_turn or ""), now, person_uri, person_name),
        )
        conn.commit()
        row = conn.execute(_OI_SELECT + "WHERE id = ?", (cur.lastrowid,)).fetchone()
        return {"ok": True, "created": True,
                "instruction": _owner_instruction_row(row)}, 200
    except Exception as exc:
        return {"ok": False, "degraded": True,
                "reason": f"corrections_db_write_failed: {exc}"}, 503
    finally:
        conn.close()


def owner_instructions_active() -> dict:
    """Handle GET /api/v1/owner-instructions: the ACTIVE instructions.

    Never silent: a read failure returns degraded=true with a reason, so a
    consumer can tell "no instructions" from "could not check".
    """
    if not MEMORY_CORRECTIONS_DB.exists():
        return {"instructions": [], "degraded": False}, 200
    try:
        conn = _memory_corrections_connect()
        _owner_instructions_ensure(conn)
        rows = conn.execute(
            _OI_SELECT + "WHERE cancelled_at IS NULL ORDER BY id").fetchall()
        conn.close()
    except Exception as exc:
        return {"instructions": [], "degraded": True,
                "reason": f"corrections_db_unreadable: {exc}"}, 503
    return {"instructions": [_owner_instruction_row(r) for r in rows],
            "degraded": False}, 200


def owner_instruction_cancel(payload: dict, now=None):
    """Handle POST /api/v1/owner-instructions/cancel (the chat undo).

    Body: {"id": "instr_<n>"}, or {"kind": ..., "value": ...}. A mute is
    cancelled by its name (the stored display name) or its ``person_uri``.
    Cancelling never deletes the row: cancelled_at is the audit trail.
    """
    if not isinstance(payload, dict):
        return {"error": "body must be an object"}, 400
    now = now or (datetime.utcnow().isoformat() + "Z")
    try:
        conn = _memory_corrections_connect()
    except Exception as exc:
        return {"ok": False, "degraded": True,
                "reason": f"corrections_db_unreachable: {exc}"}, 503
    try:
        _owner_instructions_ensure(conn)
        if payload.get("id") is not None:
            ident = str(payload["id"])
            if ident.startswith("instr_"):
                ident = ident[len("instr_"):]
            if not ident.isdigit():
                return {"error": "id must be instr_<n>"}, 400
            cur = conn.execute(
                "UPDATE owner_instructions SET cancelled_at = ? "
                "WHERE id = ? AND cancelled_at IS NULL", (now, int(ident)))
        else:
            kind = payload.get("kind")
            value = _clean_instruction_value(payload.get("value"))
            if kind not in OWNER_INSTRUCTION_KINDS or value is None:
                return {"error": "need kind and value, or id"}, 400
            if kind == "mute_person":
                cur = conn.execute(
                    "UPDATE owner_instructions SET cancelled_at = ? "
                    "WHERE kind = ? AND cancelled_at IS NULL "
                    # SQLite has lower(), not lcase(): lcase() is a 503 here.
                    "AND (lower(person_name) = lower(?) OR person_uri = ?)",
                    (now, kind, value, value))
            else:
                cur = conn.execute(
                    "UPDATE owner_instructions SET cancelled_at = ? "
                    "WHERE kind = ? AND value = ? AND cancelled_at IS NULL",
                    (now, kind, value))
        conn.commit()
        return {"ok": True, "cancelled": cur.rowcount}, 200
    except Exception as exc:
        return {"ok": False, "degraded": True,
                "reason": f"corrections_db_write_failed: {exc}"}, 503
    finally:
        conn.close()


_OWNER_INSTRUCTION_TEXT = {
    "exclude_calendar": 'Ostler leaves the calendar "{v}" out of your daily brief',
    "mute_person": "Ostler does not nudge you about {v}",
}


def _owner_instruction_facts(destination=None, withheld=None) -> list:
    """The active instructions shaped as Memory-tab facts (id instr_<n>),
    gated for ``destination`` like any other Memory row (Archie 2026-11-17).

    An instruction row's level is its ``privacy_level`` field; a row with
    none is L3 by the fail-closed default (no exception for instructions),
    so it reaches owner_local only, labelled "private". ``withheld`` (a
    one-item list) is incremented per row held back, when given.
    """
    listed, _status = owner_instructions_active()
    out = []
    for r in listed.get("instructions", []):
        # The row itself is the record: effective_level reads its level
        # field(s); none at all is ABSENT, i.e. L3.
        _rec = r
        if _pr.outbound_hidden(_rec, None, destination):
            if withheld is not None:
                withheld[0] += 1
            continue
        out.append({
            "id": f"instr_{r['id']}",
            "predicate": r["kind"],
            "object": _OWNER_INSTRUCTION_TEXT[r["kind"]].format(v=r["value"]),
            "source": "owner_instruction",
            "source_label": "you told Ostler",
            "confidence": 1.0,
            "corrected": False,
            "valid_from": r["created_at"],
            "_rank": 1.0,
            **_pr.label_for(_rec, None, destination),
        })

    return out


def api_memory_correct(fact_id: str, payload: dict):
    """Handle POST /api/v1/memory/correct/{fact_id}.

    Body shape: ``{"newValue": "<text>"}`` for an edit OR
    ``{"forget": true}`` for a "this is wrong, forget it" instruction.
    Returns ``{"ok": true, "id": <fact_id>, "action": "correct"|"forget"}``.

    Append-only: every call is a new row in the corrections table. The
    next GET /api/v1/memory overlays the latest correction per fact_id
    onto the underlying PersonFact, so the user sees the corrected
    value immediately without us mutating the Oxigraph triple.

    Validation: fact_id must be non-empty + slug-shaped (the writers
    produce uuid5-derived hex strings prefixed with ``fact_``). We
    accept the URI form too in case the iOS client forgets to strip the
    prefix; both round-trip cleanly because we key on the literal value.
    """
    if not fact_id or len(fact_id) > 200:
        return {"error": "Invalid fact_id"}, 400

    is_forget = bool(payload.get("forget"))
    new_value = payload.get("newValue")
    if not is_forget and (not isinstance(new_value, str) or not new_value.strip()):
        return {
            "error": "Body must include either 'newValue' (string) "
                     "or 'forget' (boolean true)."
        }, 400
    if new_value and len(new_value) > 4096:
        return {"error": "newValue too long (max 4096 chars)."}, 400

    action = "forget" if is_forget else "correct"
    stored_new_value = None if is_forget else new_value.strip()
    now = datetime.utcnow().isoformat() + "Z"

    try:
        conn = _memory_corrections_connect()
    except Exception as exc:
        return {
            "ok": False,
            "degraded": True,
            "reason": f"corrections_db_unreachable: {exc}",
        }, 503
    try:
        _ensure_memory_corrections_schema(conn)
        conn.execute(
            "INSERT INTO memory_corrections "
            "(fact_id, action, previous_value, new_value, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (fact_id, action, None, stored_new_value, now),
        )
        conn.commit()
    except Exception as exc:
        conn.close()
        return {
            "ok": False,
            "degraded": True,
            "reason": f"corrections_db_write_failed: {exc}",
        }, 503
    conn.close()

    return {"ok": True, "id": fact_id, "action": action}, 200


# ── ONE merge-aware person resolver ───────────────────────────────────
#
# A contact merge leaves the losing nodes behind with pwg:mergedInto
# <survivor>: typed pwg:RetiredPerson, untyped tombstones, and (walk #27,
# Mini16) 145 nodes an FDA rerun re-typed back to pwg:Person while they still
# carry mergedInto. Every reader that matched `?p a pwg:Person ;
# pwg:displayName` picked one of those up: the person view and timeline could
# open the dead duplicate, forget could erase it and leave the survivor,
# memory/assert could file a fact on it, and birthdays listed a survivor once
# per name. person_context (#2864) already walked the chain; this is that walk,
# factored out so every reader uses the same one.
#
# THE RULE: any node's displayName counts as a name of the LIVE TERMINUS of
# its mergedInto chain (zero or more hops), and only a live terminus is ever
# returned: a pwg:Person that is not pwg:RetiredPerson and is not itself
# merged into anything. The chain follows identity_resolver/retirement.py
# resolve_to_live_person, which walks merges of merges.
_LIVE_TERMINUS_SPARQL = (
    '  ?node pwg:mergedInto* ?person .\n'
    '  ?person a pwg:Person .\n'
    '  FILTER NOT EXISTS { ?person a pwg:RetiredPerson }\n'
    '  FILTER NOT EXISTS { ?person pwg:mergedInto ?further }\n'
)


def _merge_aware_name_rows(name=None):
    """Rows of {person, name, node} with ``person`` always a live terminus.

    ``name`` given: only rows whose displayName equals it exactly.
    Raises on a store failure; callers own their degraded answer.
    """
    name_filter = ""
    if name is not None:
        name_filter = '  FILTER(?name = "{}")\n'.format(_sparql_escape_literal(name))
    rows = _sparql_select(
        'PREFIX pwg: <' + PWG_NS + '>\n'
        'SELECT DISTINCT ?person ?name ?node WHERE {\n'
        '  ?node pwg:displayName ?name .\n'
        + name_filter
        + _LIVE_TERMINUS_SPARQL
        + '}'
    )
    return rows


def _rank_name_rows(rows):
    """Deterministic order: the terminus's own name first, then aliases.

    Ties broken on (person, name) so the same graph always answers the same.
    """
    return sorted(
        rows,
        key=lambda r: (r.get("node") != r.get("person"),
                       r.get("person", ""), r.get("name", "")),
    )


def _raw_identity_roots(slug):
    """Distinct IDENTITIES among the nodes whose name folds to ``slug``.

    The same rule as CM041 #252 (_identity_roots): a node is one identity with
    the terminus its pwg:mergedInto chain reaches; a node reaching more than one
    terminus keeps all of them; a node with none (a mergedInto cycle) is its own
    root. More than one root is ambiguous, whatever the live-terminus view says,
    so this tree answers a cycle exactly as upstream does.
    """
    rows = _sparql_select(
        'PREFIX pwg: <' + PWG_NS + '>\n'
        'SELECT ?person ?name WHERE { ?person a pwg:Person ; pwg:displayName ?name . }')
    matches = {}
    for r in rows:
        uri = r.get("person")
        if uri and _wiki_slug(r.get("name", "")) == slug:
            matches.setdefault(uri, r.get("name", ""))
    roots = set()
    for uri in matches:
        esc = uri.replace("\\", "\\\\").replace(">", "%3E")
        found = {x["r"] for x in _sparql_select(
            'PREFIX pwg: <' + PWG_NS + '>\n'
            'SELECT DISTINCT ?r WHERE { <' + esc + '> pwg:mergedInto* ?r .\n'
            '  FILTER NOT EXISTS { ?r pwg:mergedInto ?x } }') if x.get("r")}
        if found:
            roots.update(found)
        else:
            roots.add(uri)
    return sorted(roots)


class SlugAmbiguous(RuntimeError):
    """More than one live person folds to one slug. Callers answer 409 and
    write nothing (the wrong-person forget, 2026-11-14, Archie's ruling)."""

    def __init__(self, count):
        super().__init__("more than one person matches")
        self.count = count


def _ambiguous_slug_response(slug, match_count, **extra):
    body = {"error": "more than one person matches", "slug": slug,
            "match_count": match_count, "found": False}
    body.update(extra)
    return body, 409


def _resolve_person_by_uri(person_uri):
    """(node_uri, name) when ``person_uri`` names a node in the graph, else
    (None, ""). A URI names ONE node: a merged-in fragment resolves to itself
    (forget by it removes only it); a survivor resolves to itself too."""
    rows = _merge_aware_name_rows()
    hits = [r for r in rows if r.get("node") == person_uri]
    if not hits:
        hits = [r for r in rows if r.get("person") == person_uri]
    if not hits:
        return None, ""
    best = _rank_name_rows(hits)[0]
    return person_uri, best.get("name", "")


def _resolve_person_by_slug(slug):
    """(person_uri, name) for the live person a wiki slug names, else (None, "").

    The slug may come from the survivor's own displayName or from any name
    merged into it. An own-name match wins over an alias match. Raises
    SlugAmbiguous when the slug names more than one live person (accents
    fold, so two spellings of one name share a slug). Raises on a store failure.
    """
    roots = _raw_identity_roots(slug)
    if len(roots) > 1:
        raise SlugAmbiguous(len(roots))
    hits = [r for r in _merge_aware_name_rows() if _wiki_slug(r.get("name", "")) == slug]
    if not hits:
        return None, ""
    if len({r.get("person") for r in hits if r.get("person")}) > 1:
        raise SlugAmbiguous(len({r.get("person") for r in hits if r.get("person")}))
    best = _rank_name_rows(hits)[0]
    return best["person"], best.get("name", "")


def _resolve_person_by_exact_name(name):
    """Live person URI whose displayName, or a merged-in node's, equals ``name``."""
    rows = _merge_aware_name_rows(name)
    if not rows:
        return None
    return _rank_name_rows(rows)[0]["person"]


def _merged_cluster(person_uri):
    """``person_uri`` plus every node merged into it, along the whole chain.

    Forget uses this: erasing the survivor alone would leave the retired
    nodes' names, emails and identifiers behind. Raises on a store failure.
    """
    esc = person_uri.replace("\\", "\\\\").replace(">", "%3E")
    rows = _sparql_select(
        'PREFIX pwg: <' + PWG_NS + '>\n'
        'SELECT DISTINCT ?n WHERE { ?n pwg:mergedInto+ <' + esc + '> }'
    )
    out = [person_uri]
    for r in rows:
        n = r.get("n")
        if n and n not in out:
            out.append(n)
    return out


_PRIVACY_ORDER = pwg_privacy.VALID_PRIVACY_LEVELS   # read from the shared table


def _effective_privacy_level(record_level, owner_level):
    """Most-restrictive parseable level of a record and its owner, or None.

    Same doctrine as ``pwg_privacy.is_l3`` (which decides hide/show): only
    L0..L3 count, the stricter wins, and None means no parseable signal on
    either axis, which every caller treats as hidden. This returns the LEVEL
    so a reader can serve it alongside the record.
    """
    # One strictness order for the whole CM041 tree (effective_level). An
    # UNREADABLE or ABSENT class returns None, which callers hide.
    lvl = pwg_privacy.effective_level(_pr.level_input(record_level),
                                      _pr.level_input(owner_level))
    return lvl if lvl in _PRIVACY_ORDER else None


def person_context(name, destination=None):
    """Gather everything known about a person by name."""
    esc = name.replace("\\", "\\\\").replace('"', '\\"')
    # last_contact is the MAX of the four per-source predicates, computed
    # in Python after the query so each source remains independently
    # OPTIONAL (a missing source must not exclude the row).
    persons = _sparql_select((
        'PREFIX pwg: <{ns}>\n'
        'SELECT ?person ?name ?matched ?org ?title ?rel ?howMet ?notes ?bday ?priv\n'
        '       ?mergedInto\n'
        '       ?lcCalendar ?lcWhatsApp ?lcEmail ?lcIMessage WHERE {{\n'
        # Merge-aware, through the shared resolver fragment: a name on the
        # survivor OR on any node merged into it (zero or more hops) finds
        # the live terminus only. The first form of this (#2864) had a plain
        # `?person a pwg:Person` arm that also returned the 145 merged
        # duplicates an FDA rerun re-typed as Person (walk #27).
        '  ?node pwg:displayName ?matched .\n'
        '  FILTER(CONTAINS(LCASE(?matched), LCASE("{q}")))\n'
        + _LIVE_TERMINUS_SPARQL.replace("{", "{{").replace("}", "}}") +
        '  OPTIONAL {{ ?person pwg:displayName ?name }}\n'
        '  OPTIONAL {{ ?person pwg:organization ?org }}\n'
        '  OPTIONAL {{ ?person pwg:jobTitle ?title }}\n'
        '  OPTIONAL {{ ?person pwg:relationship ?rel }}\n'
        '  OPTIONAL {{ ?person pwg:howWeMet ?howMet }}\n'
        '  OPTIONAL {{ ?person pwg:mergedInto ?mergedInto }}\n'
        '  OPTIONAL {{ ?person pwg:lastContactCalendar ?lcCalendar }}\n'
        '  OPTIONAL {{ ?person pwg:lastContactWhatsApp ?lcWhatsApp }}\n'
        '  OPTIONAL {{ ?person pwg:lastContactEmail ?lcEmail }}\n'
        '  OPTIONAL {{ ?person pwg:lastContactIMessage ?lcIMessage }}\n'
        '  OPTIONAL {{ ?person pwg:notes ?notes }}\n'
        '  OPTIONAL {{ ?person pwg:birthday ?bday }}\n'
        '}} LIMIT 50').format(ns=PWG_NS, q=esc)
    )
    if not persons:
        return {"query": name, "found": False,
                "message": "No person found matching '{}'.".format(name)}
    # Phase 2 (two-phase read): the levels of exactly these persons.
    _plv = _levels_for("person", [_r["person"] for _r in persons])
    for _r in persons:
        _r["priv"] = _plv.get(_r["person"])
    _hyg = None   # hygiene overlay: loaded once per request, not per person

    # Merged-name search (v1.0.107, Mini16 #27). A contact merge retires the
    # human-named nodes (pwg:RetiredPerson + pwg:mergedInto <survivor>) and
    # the survivor can be left holding only a phone or email as its
    # displayName. The UNION above matches the asked name on the survivor OR
    # on any node merged into it, along the whole mergedInto chain (merges of
    # merges exist: identity_resolver/retirement.py resolve_to_live_person
    # walks up to 16 hops), and only ever returns the chain's live terminus.
    # One row per survivor: the union and the multi-valued OPTIONALs can
    # bind the same ?person more than once. When the survivor's own name is
    # only an identifier, the HUMAN name that matched becomes the entry name.
    by_uri = {}
    for row in persons:
        uri = row["person"]
        keep = by_uri.get(uri)
        if keep is None:
            by_uri[uri] = keep = dict(row)
        matched = row.get("matched", "")
        own = keep.get("name", "")
        if ((not own or _looks_like_bare_email_or_phone(own))
                and matched and not _looks_like_bare_email_or_phone(matched)):
            keep["display_name_on_record"] = keep.get("name", "")
            keep["name"] = matched
    # The cap of 5 is on PEOPLE, after the dedupe. The SPARQL LIMIT above is
    # on ROWS, and the UNION adds one row per merged-away name (plus one per
    # extra value of each OPTIONAL), so 5 rows could be one person's aliases
    # and crowd the asked-for person out.
    persons = list(by_uri.values())[:5]

    results = []
    # F2 (Archie re-review): captured once so a MULTI-match on the operator's
    # own name can surface the deterministically-resolved current employer at
    # the envelope top level -- the brief LLM is handed the answer, not N
    # candidate orgs to guess between.
    operator_employer = None
    for person in persons:
        uri = person["person"]
        pname = person.get("name", "")
        # The wiki page is keyed by the name ON RECORD, so a survivor shown
        # by its merged human name still links to the page that exists.
        page_name = person.get("display_name_on_record") or pname
        entry = {
            "name": pname,
            "slug": _wiki_slug(page_name),
            "person_uri": uri,
            "wiki_url": f"{WIKI_BASE_URL}/People/{_wiki_slug(page_name)}/",
        }
        # API surface is British English and matches the iOS Codable
        # expectations (see CM031 docs/API_CONTRACT.md). Per #ARCH-01:
        # search uses "role", context uses "title" – the iOS structs
        # currently decoding this endpoint (PersonDetail,
        # PersonContextResponse) both key on "title".
        for src, dst in [("org", "organisation"), ("title", "title"),
                         ("rel", "relationship"), ("howMet", "how_we_met"),
                         ("notes", "notes"), ("bday", "birthday")]:
            if person.get(src):
                entry[dst] = person[src]

        # OPERATOR OVERRIDE (Surface B fix). For a by-name lookup that
        # resolves to the operator's OWN node, the scalar
        # ``pwg:organization`` is an arbitrary/first-returned pick among
        # possibly-conflicting triples (a stale ex-employer, a namesake
        # real person wrongly in the name-space, an email-identity node).
        # Never trust it for the operator: resolve the CURRENT employer
        # deterministically from the reified, corroborated career facts
        # instead, so the daily brief cannot surface a stale or
        # namesake employer.
        if USER_URI and uri == USER_URI:
            # F2 (Archie re-review): unambiguously tag the operator's own row
            # so a multi-match on the operator's name is disambiguable and the
            # brief LLM never has to guess which candidate is "you".
            entry["is_operator"] = True
            # A route: the employer is gated for the declared destination.
            emp = _current_employer_safe(outbound=True, destination=destination)
            operator_employer = emp
            if emp.get("found"):
                entry["organisation"] = emp["employer"]
                if emp.get("job_title"):
                    entry["title"] = emp["job_title"]
                entry["employer_confidence"] = emp["confidence"]
                if emp.get("conflict"):
                    entry["employer_conflict"] = emp.get(
                        "conflicting_employers", []
                    )
                # Surface honest corroboration status so the brief LLM
                # never presents a fragmented-graph guess as a confident
                # answer.
                if not emp.get("verified"):
                    entry["employer_unverified"] = True
                if emp.get("identity_fragmented"):
                    entry["employer_identity_fragmented"] = True
        elif person.get("mergedInto"):
            # F2: a node carrying pwg:mergedInto is a DEPRECATED fragment that
            # a confirmed identity-merge redirected to a canonical node (see
            # CM061 EMPLOYER_IDENTITY_MERGE_PLAN.md §4 / schema pwg:mergedInto).
            # Mark it so the brief LLM discounts a stale fragment's scalar org.
            entry["deprecated_fragment"] = True
            entry["merged_into"] = person["mergedInto"]

        # MAX across the four per-source last-contact predicates, capped
        # at today so a future-dated event never wins (see
        # _max_past_last_contact). Missing sources contribute nothing.
        per_source = [
            person.get(k) for k in
            ("lcCalendar", "lcWhatsApp", "lcEmail", "lcIMessage")
            if person.get(k)
        ]
        last_contact = _max_past_last_contact(per_source)
        if last_contact:
            entry["last_contact"] = last_contact

        # Identifiers
        ids = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?type ?value WHERE {{\n'
            '  <{uri}> pwg:hasIdentifier ?id .\n'
            '  ?id pwg:identifierType ?type ; pwg:identifierValue ?value .\n'
            '}}'.format(ns=PWG_NS, uri=uri)
        )
        if ids:
            entry["identifiers"] = [{"type": i["type"], "value": i["value"]} for i in ids]

        # Facts -- fail-closed L3 filter (pwg_privacy, single helper).
        # Select each fact's own pwg:privacyLevel and inherit the owning
        # person's level (most-restrictive wins). An untagged fact on an
        # L2 person stays visible (People section is L2); an L3 fact, or
        # any fact whose owning person is L3, or a fact with no parseable
        # clearance on either axis, is dropped. ``?f`` (the fact URI) is
        # selected so the Memory-Hygiene overlay can be keyed per fact.
        facts = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?f ?text WHERE {{\n'
            '  ?f pwg:aboutPerson <{uri}> ; a pwg:PersonFact ; pwg:factText ?text .\n'
            '  FILTER NOT EXISTS {{ ?f pwg:validTo ?end }}\n'
            '}}'.format(ns=PWG_NS, uri=uri)
        )
        if facts:
            # Memory-Hygiene overlay (LEFT JOIN <urn:ostler:hygiene>): drop any
            # fact the pass retired (superseded/archived/deleted) BEFORE the
            # L3 filter, via the canonical ostler_hygiene reader. build_facts_
            # query() scores facts about EVERY person, not just the operator,
            # so a person page must honour the same verdicts the memory tab
            # does. Empty overlay (hygiene never run / Oxigraph down) => the
            # list is unchanged; the reader never raises.
            _flv = _levels_for("f", [_f["f"] for _f in facts])
            for _f in facts:
                _f["fpriv"] = _flv.get(_f["f"])
            if _hyg is None:
                _hyg = _hygiene_overlay()
            facts = _hygiene_drop_retired(facts, _hyg)
            visible = _pr.outbound_filter(
                [{"text": f["text"], "privacy_level": f.get("fpriv")}
                 for f in facts],
                owner_level=person.get("priv"),
                destination=destination,
            )
            if visible:
                entry["facts"] = [f["text"] for f in visible]
                # owner_local only: the served facts labelled private (L3,
                # untagged, legacy L0). No other destination receives them.
                _private = [f["text"] for f in visible if _pr.is_labelled(f)]
                if _private:
                    entry["private_facts"] = _private

        # Meetings -- fail-closed L3 filter, and every served meeting carries
        # its effective privacy_level (118 MUST, A14 review). A meeting summary
        # reaches the assistant's model, and from there can leave by iMessage,
        # WhatsApp or email, so the same doctrine as facts applies: the
        # meeting's own pwg:privacyLevel and the person's, most-restrictive
        # wins, and with no parseable level on either the meeting is
        # withheld. Consumers (oa pwg_people) render a meeting ONLY when it
        # carries an explicit non-L3 privacy_level, so the field is required,
        # not decoration. LIMIT 10 is applied to the VISIBLE meetings, after
        # the filter, so hidden rows cannot crowd visible ones out.
        meetings = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?m ?summary ?date ?location WHERE {{\n'
            '  ?m pwg:meetingAttendee <{uri}> ; a pwg:Meeting ; pwg:meetingSummary ?summary .\n'
            '  OPTIONAL {{ ?m pwg:meetingDate ?date }}\n'
            '  OPTIONAL {{ ?m pwg:meetingLocation ?location }}\n'
            '}} ORDER BY DESC(?date) LIMIT 50'.format(ns=PWG_NS, uri=uri)
        )
        _mlv = _levels_for("m", [_m["m"] for _m in meetings])
        for _m in meetings:
            _m["mpriv"] = _mlv.get(_m["m"])
        visible_meetings = []
        for m in meetings:
            level = _effective_privacy_level(m.get("mpriv"), person.get("priv"))
            # The meeting's OWN level goes to the gate beside the owner's, so a
            # legacy L0 meeting is withheld by legacy_l0_guard even when the
            # person's looser level would make the effective class L1/L2.
            _mrec = {"privacy_level": _pr.level_input(m.get("mpriv"))}
            if _pr.outbound_hidden(_mrec, owner_level=_pr.level_input(person.get("priv")),
                                   destination=destination):
                continue
            visible_meetings.append({
                "summary": m["summary"],
                "date": m.get("date", "")[:10] if m.get("date") else "",
                "location": m.get("location", ""),
                "privacy_level": level,
                **_pr.label_for(_mrec, _pr.level_input(person.get("priv")), destination),
            })
        if visible_meetings:
            entry["meetings"] = visible_meetings[:10]

        # Relationship signal (CM048 tier 2 — warmth/trust from conversations)
        person_slug = _wiki_slug(pname)
        # CM048 writes these signals into the per-user NAMED graph, so an
        # unqualified read returns nothing. Measured 0 rows as shipped,
        # 20 with the clause -- covered here by `_graph_scoped` via `_sparql_select`,
        # not `read_across_graphs` (not available in this tree's vendored
        # identity_resolver; see the note above `_graph_scoped`).
        signals = _sparql_select(
            'SELECT ?signal ?warmth ?trust ?observedAt WHERE {\n'
            + (
                '  ?signal <urn:ostler:about> ?person .\n'
                '  ?signal <urn:ostler:warmth> ?warmth .\n'
                '  ?signal <urn:ostler:trust> ?trust .\n'
                '  ?signal <urn:ostler:observedAt> ?observedAt .\n'
                '  FILTER(CONTAINS(STR(?person), "{slug}"))\n'.format(slug=person_slug)
            )
            + '\n} ORDER BY DESC(?observedAt) LIMIT 10'
        )
        # 🔴 THE LEVEL IS urn:ostler:privacyLevel, NOT pwg:privacyLevel.
        # The facts path ~45 lines up joins pwg:privacyLevel, and copying that
        # predicate here matches NOTHING: measured on the box, 471 of 471
        # RelationshipSignal nodes carry urn:ostler:privacyLevel and 0 carry
        # the pwg: one. filter_l3_facts fails CLOSED on an untagged record, so
        # the pwg: form would have hidden all 471 while the diff read as a
        # correct privacy fix. Two namespaces, one property, and the failure
        # mode is silent.
        #
        # Policy is L3-hides, matching the sibling facts path exactly: all 471
        # are L1 today so nothing is hidden by adding this, but an L3 signal,
        # or one a producer emits untagged, now fails closed instead of being
        # served. Before this, the signal path never asked at all.
        #
        # LIMIT is 10 rather than 1 because the filter runs AFTER the query:
        # with LIMIT 1 a single hidden row would report "no signal" while a
        # visible older one existed. Take the most recent VISIBLE signal.
        #
        # 10 IS A BOUND, NOT A PROOF. More than ten consecutive hidden signals
        # on one person would drop a visible older one and omit the field while
        # visible data exists. Unreachable today (471 of 471 at L1, no L3
        # anywhere) and not fixable by a bigger constant -- every constant has
        # this property. The only true fix is a query-side filter, and that is
        # deliberately NOT written; see below.
        #
        # 🔴 DO NOT PUSH THIS FILTER INTO THE SPARQL AS AN OPTIMISATION.
        # filter_l3_facts takes owner_level, so the rule is not a simple
        # "level != L3" -- it is most-restrictive-wins across the record and
        # its owner, with unparseable failing closed. Encoding that in a WHERE
        # clause puts the policy in two places, and A SECOND PRIVATE COPY OF A
        # SHARED POLICY IS THE EXACT DEFECT THIS PR WAS HELD FOR. Keep the
        # policy in pwg_privacy and pay the extra rows.
        #
        # When everything returned is hidden the field is OMITTED rather than
        # emitted empty: `if signals:` guards the assignment below. An absence
        # a consumer can see is not the same as a false claim of no warmth.
        _slv = _levels_for("signal", [_s["signal"] for _s in signals])
        for _s in signals:
            _s["spriv"] = _slv.get(_s["signal"])
        signals = _pr.outbound_filter(
            [dict(_s, privacy_level=_s.get("spriv")) for _s in signals],
            owner_level=person.get("priv"),
            destination=destination,
        )
        if signals:
            sig = signals[0]
            entry["relationship_signal"] = {
                "warmth": sig.get("warmth", ""),
                "trust": sig.get("trust", ""),
                "observed_at": sig.get("observedAt", ""),
            }

        results.append(entry)

    if len(results) == 1:
        # CM031 PWG Companion's PersonContextResponse decodes a flat shape
        # ({name, slug, organisation, title, last_contact, ...}). Marvin /
        # ZeroClaw and the existing test suite expect the nested shape
        # ({found, person: {...}}). Return both: nested for backwards
        # compatibility, flat fields at top-level for the iOS client.
        person = results[0]
        out = {"query": name, "found": True, "person": person}
        for k, v in person.items():
            # Don't shadow envelope keys.
            if k not in ("query", "found", "person", "matches", "count"):
                out[k] = v
        if operator_employer and operator_employer.get("found"):
            out["current_employer"] = operator_employer
        return out
    out = {"query": name, "found": True, "matches": results,
           "count": len(results)}
    # F2: when the operator's own name multi-matches, hand the brief LLM the
    # resolved current employer at the top level instead of N candidate orgs.
    if operator_employer and operator_employer.get("found"):
        out["current_employer"] = operator_employer
    return out


# Per-source last-contact predicates. The graph keeps one timestamp per
# channel; the API surfaces both the MAX (flat `last_contact`, which the
# iOS Codable already decodes) and the per-source breakdown (additive,
# only emitted when at least one source binds). Source labels are the
# British-English channel names the rest of the API uses.
_LAST_CONTACT_SOURCES = (
    ("lcCalendar", "calendar"),
    ("lcWhatsApp", "whatsapp"),
    ("lcEmail", "email"),
    ("lcIMessage", "imessage"),
)


def _max_past_last_contact(dates):
    """Return the most recent last-contact date that is not in the future.

    ``last_contact`` answers "when did I last interact with this person",
    so a future-dated event (an upcoming calendar meeting that leaked into
    a ``pwg:lastContact*`` predicate) must never win the max(). Upcoming
    meetings are a "next meeting" signal carried by the Meeting nodes, not
    a last-contact one.

    ``dates`` is an iterable of ISO ``YYYY-MM-DD`` (or longer ISO) strings.
    ISO date strings sort lexicographically the same as chronologically, so
    the today cap and the max() are both plain string comparisons. Returns
    the max of the past-or-today dates, or ``None`` when every candidate is
    future-dated (or the input is empty).
    """
    today = datetime.utcnow().strftime("%Y-%m-%d")
    past = [d for d in dates if d and str(d)[:10] <= today]
    return max(past) if past else None


def person_enrichment(slug, destination=None):
    """Handle GET /api/v1/people/{slug}/enrichment.

    Per-slug enrichment payload for the iOS / Hub person card. Where
    `/people/context?name=` is a fuzzy name search that can return
    several matches, this endpoint resolves a single canonical person by
    wiki slug (the same slug the People list, search results, and wiki
    URLs already use as the stable identifier) and returns the richer
    body the card wants beyond the list basics: organisation, role,
    relationship, how-we-met, notes, birthday, identifiers, recent
    meetings, the relationship signal, the MAX last-contact, and the
    per-source last-contact breakdown.

    Reader contract (verified against CM031 PWG Companion):
      - `PersonResult` (Views/People/PeopleView.swift) decodes
        {name, slug, organisation, role, last_contact}.
      - `PersonDetail` (Views/People/PersonDetailView.swift) decodes
        {name, phone, email, organisation, title, location, notes,
        last_contact}.
    Every flat field this endpoint emits maps to one of those keys or to
    the existing `/people/context` shape; `last_contact_by_source`,
    `identifiers`, `meetings`, `facts`, and `relationship_signal` are
    additive and only present when the graph has the data, so an older
    client that ignores them is unaffected.

    Returns (response_dict, status_code):
      - 400 if the slug is malformed (path-traversal / injection seeds).
      - 404 {found: False} if no person resolves to the slug.
      - 503 {degraded: True, ...} if Oxigraph is unreachable.
      - 200 {found: True, person: {...}} on success.

    Optional Qdrant enrichment (phone/email and a precomputed
    `last_contact_ts` recency) is best-effort: a Qdrant failure never
    fails the request, it just omits those fields. This mirrors the
    degraded:true fallback contract used across the people readers.
    """
    # Validate slug (rejects path traversal, SPARQL injection, empty).
    # Same guard as api_people_forget so the two slug-keyed routes agree.
    if not _SLUG_PATTERN.match(slug or ""):
        return {
            "found": False,
            "error": "Invalid slug. Expected lowercase ASCII letters, "
                     "digits, hyphens (max 80 chars).",
        }, 400

    # Resolve slug -> person URI by recomputing _wiki_slug(displayName).
    # Slug is not stored in the graph directly; it is derived from the
    # display name by the wiki compiler (see api_people_forget).
    # Merge-aware: a slug from a merged-away name opens the live survivor,
    # never the dead duplicate (see _resolve_person_by_slug).
    try:
        person_uri, pname = _resolve_person_by_slug(slug)
    except SlugAmbiguous as exc:
        return _ambiguous_slug_response(slug, exc.count)
    except Exception as exc:
        return {
            "found": False,
            "degraded": True,
            "reason": f"oxigraph_lookup_failed: {exc}",
            "error": str(exc),
        }, 503

    if person_uri is None:
        return {
            "slug": slug,
            "found": False,
            "message": "No person found for slug '{}'.".format(slug),
        }, 404

    entry = {
        "name": pname,
        "slug": slug,
        "person_uri": person_uri,
        "wiki_url": f"{WIKI_BASE_URL}/People/{slug}/",
    }

    # Core attributes + per-source last-contact predicates, in one query.
    # Each source predicate is OPTIONAL so a missing channel does not
    # drop the row. Mirrors the SELECT in person_context.
    try:
        rows = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?org ?title ?rel ?howMet ?notes ?bday ?priv ?mergedInto\n'
            '       ?lcCalendar ?lcWhatsApp ?lcEmail ?lcIMessage WHERE {{\n'
            '  OPTIONAL {{ <{uri}> pwg:organization ?org }}\n'
            '  OPTIONAL {{ <{uri}> pwg:jobTitle ?title }}\n'
            '  OPTIONAL {{ <{uri}> pwg:relationship ?rel }}\n'
            '  OPTIONAL {{ <{uri}> pwg:howWeMet ?howMet }}\n'
            '  OPTIONAL {{ <{uri}> pwg:mergedInto ?mergedInto }}\n'
            '  OPTIONAL {{ <{uri}> pwg:lastContactCalendar ?lcCalendar }}\n'
            '  OPTIONAL {{ <{uri}> pwg:lastContactWhatsApp ?lcWhatsApp }}\n'
            '  OPTIONAL {{ <{uri}> pwg:lastContactEmail ?lcEmail }}\n'
            '  OPTIONAL {{ <{uri}> pwg:lastContactIMessage ?lcIMessage }}\n'
            '  OPTIONAL {{ <{uri}> pwg:notes ?notes }}\n'
            '  OPTIONAL {{ <{uri}> pwg:birthday ?bday }}\n'
            '}} LIMIT 1'.format(ns=PWG_NS, uri=person_uri)
        )
        # Two-phase (2026-11-19): the person's level, read scoped to this person.
        _plv = _levels_for("person", [person_uri]).get(person_uri)
        # The core row is all OPTIONALs: one solution in SPARQL, which some
        # engines return as zero rows. The level must survive either way.
        if not rows:
            rows = [{}]
        rows[0]["priv"] = _plv
    except Exception as exc:
        return {
            "found": False,
            "degraded": True,
            "reason": f"oxigraph_query_failed: {exc}",
            "error": str(exc),
        }, 503

    row = rows[0] if rows else {}
    # British-English keys, matching person_context / the iOS Codables.
    for src, dst in [("org", "organisation"), ("title", "title"),
                     ("rel", "relationship"), ("howMet", "how_we_met"),
                     ("notes", "notes"), ("bday", "birthday")]:
        if row.get(src):
            entry[dst] = row[src]
    # `role` alias: PersonResult (search-result shape) keys on "role";
    # PersonDetail keys on "title". Emit both off the same job-title
    # predicate so either client decodes a value. Per #ARCH-01.
    if row.get("title"):
        entry["role"] = row["title"]

    # OPERATOR OVERRIDE (Surface B fix). Mirrors person_context: for the
    # operator's own node the arbitrary scalar org is untrustworthy, so
    # resolve the current employer from the corroborated career facts.
    if USER_URI and person_uri == USER_URI:
        # F2 (Archie re-review): tag the operator's own card (mirrors
        # person_context) so any consumer can disambiguate it.
        entry["is_operator"] = True
        # A route: the employer is gated for the declared destination.
        emp = _current_employer_safe(outbound=True, destination=destination)
        if emp.get("found"):
            entry["organisation"] = emp["employer"]
            if emp.get("job_title"):
                entry["title"] = emp["job_title"]
                entry["role"] = emp["job_title"]
            entry["employer_confidence"] = emp["confidence"]
            entry["current_employer"] = emp
            if emp.get("conflict"):
                entry["employer_conflict"] = emp.get(
                    "conflicting_employers", []
                )
            # Honest corroboration status (mirrors person_context).
            if not emp.get("verified"):
                entry["employer_unverified"] = True
            if emp.get("identity_fragmented"):
                entry["employer_identity_fragmented"] = True
    elif row.get("mergedInto"):
        # F2: deprecated fragment redirected by a confirmed identity-merge.
        entry["deprecated_fragment"] = True
        entry["merged_into"] = row["mergedInto"]

    # Per-source last-contact + MAX, capped at today so a future-dated
    # event never wins the flat last_contact (see _max_past_last_contact).
    # The per-source breakdown still surfaces every channel's raw value so
    # the card can show an upcoming-meeting date under its own channel.
    by_source = {}
    for src_key, label in _LAST_CONTACT_SOURCES:
        val = row.get(src_key)
        if val:
            by_source[label] = val
    if by_source:
        last_contact = _max_past_last_contact(by_source.values())
        if last_contact:
            entry["last_contact"] = last_contact
        entry["last_contact_by_source"] = by_source

    # Identifiers, facts, meetings, relationship signal: same sub-queries
    # as person_context, keyed on the resolved URI. Each is independently
    # OPTIONAL so a missing one never drops the payload.
    try:
        ids = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?type ?value WHERE {{\n'
            '  <{uri}> pwg:hasIdentifier ?id .\n'
            '  ?id pwg:identifierType ?type ; pwg:identifierValue ?value .\n'
            '}}'.format(ns=PWG_NS, uri=person_uri)
        )
        if ids:
            entry["identifiers"] = [
                {"type": i["type"], "value": i["value"]} for i in ids
            ]
            # Surface the first phone / email at top level for the
            # PersonDetail card (it decodes flat `phone` / `email`).
            for ident in ids:
                itype = (ident.get("type") or "").lower()
                if (itype == "phone" and "phone" not in entry
                        and _displayable_phone(ident.get("value"))):
                    entry["phone"] = ident["value"]
                elif itype == "email" and "email" not in entry:
                    entry["email"] = ident["value"]

        # Facts -- fail-closed L3 filter via the shared pwg_privacy helper,
        # inheriting the owning person's privacyLevel (most-restrictive
        # wins). Mirrors person_context exactly, including the Memory-Hygiene
        # overlay drop that precedes the L3 filter. ``?f`` (the fact URI) is
        # selected so the overlay can be keyed per fact.
        facts = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?f ?text WHERE {{\n'
            '  ?f pwg:aboutPerson <{uri}> ; a pwg:PersonFact ; pwg:factText ?text .\n'
            '  FILTER NOT EXISTS {{ ?f pwg:validTo ?end }}\n'
            '}}'.format(ns=PWG_NS, uri=person_uri)
        )
        _flv = _levels_for("f", [_f["f"] for _f in facts])
        for _f in facts:
            _f["fpriv"] = _flv.get(_f["f"])
        if facts:
            # Drop facts the hygiene pass retired before the L3 filter (same
            # verdicts the memory tab and person_context honour). Empty
            # overlay => unchanged; never raises.
            facts = _hygiene_drop_retired(facts)
            visible = _pr.outbound_filter(
                [{"text": f["text"], "privacy_level": f.get("fpriv")}
                 for f in facts],
                owner_level=row.get("priv"),
                destination=destination,
            )
            if visible:
                entry["facts"] = [f["text"] for f in visible]
                # owner_local only: the served facts labelled private (L3,
                # untagged, legacy L0). No other destination receives them.
                _private = [f["text"] for f in visible if _pr.is_labelled(f)]
                if _private:
                    entry["private_facts"] = _private

        # Meetings: same fail-closed L3 rule as person_context (118 MUST,
        # S23). Stricter of the meeting's and the person's level wins, no
        # parseable level on either axis withholds, every served meeting
        # carries privacy_level. LIMIT applies to VISIBLE rows.
        meetings = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?m ?summary ?date ?location WHERE {{\n'
            '  ?m pwg:meetingAttendee <{uri}> ; a pwg:Meeting ; pwg:meetingSummary ?summary .\n'
            '  OPTIONAL {{ ?m pwg:meetingDate ?date }}\n'
            '  OPTIONAL {{ ?m pwg:meetingLocation ?location }}\n'
            '}} ORDER BY DESC(?date) LIMIT 50'.format(ns=PWG_NS, uri=person_uri)
        )
        _mlv = _levels_for("m", [_m["m"] for _m in meetings])
        for _m in meetings:
            _m["mpriv"] = _mlv.get(_m["m"])
        visible_meetings = []
        for m in meetings:
            level = _effective_privacy_level(m.get("mpriv"), row.get("priv"))
            # The meeting's OWN level goes to the gate beside the owner's, so a
            # legacy L0 meeting is withheld by legacy_l0_guard even when the
            # person's looser level would make the effective class L1/L2.
            _mrec = {"privacy_level": _pr.level_input(m.get("mpriv"))}
            if _pr.outbound_hidden(_mrec, owner_level=_pr.level_input(row.get("priv")),
                                   destination=destination):
                continue
            visible_meetings.append({
                "summary": m["summary"],
                "date": m.get("date", "")[:10] if m.get("date") else "",
                "location": m.get("location", ""),
                "privacy_level": level,
                **_pr.label_for(_mrec, _pr.level_input(row.get("priv")), destination),
            })
        if visible_meetings:
            entry["meetings"] = visible_meetings[:10]

        # CM048 writes these signals into the per-user NAMED graph, so an
        # unqualified read returns nothing. Measured 0 rows as shipped,
        # 20 with the clause -- covered here by `_graph_scoped` via `_sparql_select`,
        # not `read_across_graphs` (not available in this tree's vendored
        # identity_resolver; see the note above `_graph_scoped`).
        signals = _sparql_select(
            'SELECT ?signal ?warmth ?trust ?observedAt WHERE {\n'
            + (
                '  ?signal <urn:ostler:about> ?person .\n'
                '  ?signal <urn:ostler:warmth> ?warmth .\n'
                '  ?signal <urn:ostler:trust> ?trust .\n'
                '  ?signal <urn:ostler:observedAt> ?observedAt .\n'
                '  FILTER(CONTAINS(STR(?person), "{slug}"))\n'.format(slug=slug)
            )
            + '\n} ORDER BY DESC(?observedAt) LIMIT 10'
        )
        _slv = _levels_for("signal", [_s["signal"] for _s in signals])
        for _s in signals:
            _s["spriv"] = _slv.get(_s["signal"])
        # 🔴 THE LEVEL IS urn:ostler:privacyLevel, NOT pwg:privacyLevel.
        # The facts path ~45 lines up joins pwg:privacyLevel, and copying that
        # predicate here matches NOTHING: measured on the box, 471 of 471
        # RelationshipSignal nodes carry urn:ostler:privacyLevel and 0 carry
        # the pwg: one. filter_l3_facts fails CLOSED on an untagged record, so
        # the pwg: form would have hidden all 471 while the diff read as a
        # correct privacy fix. Two namespaces, one property, and the failure
        # mode is silent.
        #
        # Policy is L3-hides, matching the sibling facts path exactly: all 471
        # are L1 today so nothing is hidden by adding this, but an L3 signal,
        # or one a producer emits untagged, now fails closed instead of being
        # served. Before this, the signal path never asked at all.
        #
        # LIMIT is 10 rather than 1 because the filter runs AFTER the query:
        # with LIMIT 1 a single hidden row would report "no signal" while a
        # visible older one existed. Take the most recent VISIBLE signal.
        #
        # 10 IS A BOUND, NOT A PROOF. More than ten consecutive hidden signals
        # on one person would drop a visible older one and omit the field while
        # visible data exists. Unreachable today (471 of 471 at L1, no L3
        # anywhere) and not fixable by a bigger constant -- every constant has
        # this property. The only true fix is a query-side filter, and that is
        # deliberately NOT written; see below.
        #
        # 🔴 DO NOT PUSH THIS FILTER INTO THE SPARQL AS AN OPTIMISATION.
        # filter_l3_facts takes owner_level, so the rule is not a simple
        # "level != L3" -- it is most-restrictive-wins across the record and
        # its owner, with unparseable failing closed. Encoding that in a WHERE
        # clause puts the policy in two places, and A SECOND PRIVATE COPY OF A
        # SHARED POLICY IS THE EXACT DEFECT THIS PR WAS HELD FOR. Keep the
        # policy in pwg_privacy and pay the extra rows.
        #
        # When everything returned is hidden the field is OMITTED rather than
        # emitted empty: `if signals:` guards the assignment below. An absence
        # a consumer can see is not the same as a false claim of no warmth.
        signals = _pr.outbound_filter(
            [dict(_s, privacy_level=_s.get("spriv")) for _s in signals],
            owner_level=row.get("priv"),
            destination=destination,
        )
        if signals:
            sig = signals[0]
            entry["relationship_signal"] = {
                "warmth": sig.get("warmth", ""),
                "trust": sig.get("trust", ""),
                "observed_at": sig.get("observedAt", ""),
            }
    except Exception as exc:
        # The core attributes already succeeded; treat a sub-query
        # failure as a partial degrade rather than failing the card.
        entry.setdefault("degraded", True)
        entry.setdefault("reason", f"enrichment_subquery_failed: {exc}")

    # Best-effort Qdrant top-up: phone / email if the graph lacked them,
    # and the precomputed last_contact display string. A Qdrant failure
    # is swallowed (the graph data is the source of truth here).
    try:
        body = json.dumps({
            "filter": {"must": [
                {"key": "person_uri", "match": {"value": person_uri}}
            ]},
            "limit": 1,
            "with_payload": True,
            "with_vector": False,
        }).encode()
        req = urllib.request.Request(
            QDRANT_URL.rstrip("/") + "/collections/people/points/scroll",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        with _store_urlopen(req, timeout=10) as resp:
            qresult = json.loads(resp.read())
        points = qresult.get("result", {}).get("points", [])
        if points:
            payload = points[0].get("payload", {})
            if payload.get("phones") and "phone" not in entry:
                phones = payload["phones"]
                phones = phones if isinstance(phones, list) else [phones]
                shown = [x for x in phones if _displayable_phone(x)]
                if shown:
                    entry["phone"] = shown[0]
            if payload.get("emails") and "email" not in entry:
                emails = payload["emails"]
                entry["email"] = emails[0] if isinstance(emails, list) else emails
            if payload.get("last_contact") and "last_contact" not in entry:
                entry["last_contact"] = payload["last_contact"]
    except Exception:
        # Qdrant unreachable / collection missing on a fresh box: the
        # graph-derived fields stand on their own. Do not degrade the
        # response over an optional top-up.
        pass

    out = {"slug": slug, "found": True, "person": entry}
    # Flatten the person fields to the envelope top-level too, matching
    # person_context's dual-shape contract so a client decoding either
    # the nested or flat form works.
    for k, v in entry.items():
        if k not in ("slug", "found", "person"):
            out[k] = v
    return out, 200


# Channel-label vocabulary for the unified person timeline. Each entry maps a
# per-source last-contact predicate to the {type, channel} the event carries.
# The graph stores ONE most-recent date per channel (pwg:lastContact*), not a
# per-message series, so email / WhatsApp / iMessage surface as a single
# "last contact" marker event rather than a per-message stream. Meetings and
# conversations DO carry per-event nodes and so produce one event each.
_TIMELINE_LAST_CONTACT = (
    # (predicate-localname, event_type, channel)
    ("lastContactEmail", "email", "email"),
    ("lastContactWhatsApp", "conversation", "whatsapp"),
    ("lastContactIMessage", "conversation", "imessage"),
    # Calendar last-contact is omitted here: the meeting events below already
    # carry the dated calendar interactions one row each, so a synthetic
    # "last calendar contact" marker would just duplicate the newest meeting.
)


def _timeline_human_date(iso_date):
    """Human-readable label for a timeline event date.

    Accepts an ISO date / datetime string and returns e.g. "14 Feb 2026".
    Falls back to the raw string when it is not parseable so the client
    still shows something rather than an empty cell.
    """
    if not iso_date:
        return ""
    s = str(iso_date)[:10]
    try:
        dt = datetime.strptime(s, "%Y-%m-%d")
        return dt.strftime("%-d %b %Y")
    except ValueError:
        return str(iso_date)


# A person URI is interpolated into SPARQL as <...>; allow only IRI characters
# that cannot close the angle bracket or break the query.
_PERSON_URI_PATTERN = re.compile(r"^[A-Za-z0-9._~:/#%+-]{1,300}$")


def person_timeline_by_uri(person_uri, limit=50, days=None, destination=None):
    """GET /api/v1/people/timeline?uri=... : the timeline for one exact person.

    Takes the person URI, not a slug, so it never runs slug resolution and
    cannot answer 409 for a slug that several people share. Same body and
    L3 rules as the slug route.

    Returns (response_dict, status_code): 400 malformed uri, 404 unknown
    person, 503 when the lookup store fails, else 200 like the slug route.
    """
    if not _PERSON_URI_PATTERN.match(person_uri or ""):
        return {"found": False, "error": "Invalid person uri."}, 400
    try:
        rows = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?name WHERE {{ <{uri}> a pwg:Person ; pwg:displayName ?name . }} LIMIT 1'
            .format(ns=PWG_NS, uri=person_uri)
        )
    except Exception as exc:
        return {
            "found": False,
            "degraded": True,
            "reason": f"oxigraph_lookup_failed: {exc}",
            "error": str(exc),
        }, 503
    if not rows:
        return {"found": False, "message": "No person found for that uri."}, 404
    pname = rows[0].get("name", "")
    return _person_timeline_body(person_uri, pname, _wiki_slug(pname), limit, days,
                                 destination=destination)


def person_timeline(slug, limit=50, days=None, destination=None):
    """Handle GET /api/v1/person/{slug}/timeline.

    A UNIFIED, cross-channel relationship timeline for one person: every
    captured interaction (meetings, conversations, and the per-channel
    last-contact markers the graph holds) merged into a single list sorted
    newest-first. This is the relationship-recall surface the iOS / Hub
    person card and the wiki person page read to answer "when did I last
    deal with this person, and through which channel?".

    Person resolution mirrors ``person_enrichment``: the path segment is a
    wiki slug (the stable identifier the People list, search, and wiki URLs
    share), resolved to a person URI by recomputing ``_wiki_slug`` over the
    graph's display names. The same ``_SLUG_PATTERN`` guard rejects
    path-traversal / injection seeds before any query runs.

    Sources actually queryable from the graph today:
      - meetings: ``pwg:Meeting`` nodes with ``pwg:meetingAttendee`` ->
        one dated event per meeting (summary + location).
      - conversations: CM048 writes ``<fact> urn:ostler:about <person> ;
        urn:ostler:fromConversation <conv>`` with an optional ``urn:ostler:date``
        on the conversation; we collapse to one dated event per distinct
        conversation and deep-link the wiki Conversations page.
      - email / WhatsApp / iMessage: the graph holds only a single
        most-recent ``pwg:lastContact*`` date per channel (not a per-message
        series), so each present channel contributes ONE "last contact"
        marker event. A true per-message email/call stream is a follow-up
        once those channels write per-event nodes.

    Per-source degradation: a failure in any one source sets ``degraded:
    true`` and adds a note to ``degraded_sources`` but never fails the
    request, so a person with meetings still gets their meetings when the
    conversation query is down. This mirrors how ``/meeting/upcoming``
    degrades around a People Graph failure.

    Returns (response_dict, status_code):
      - 400 if the slug is malformed.
      - 404 {found: False} for an unknown slug.
      - 503 {degraded: True} only when the load-bearing slug-resolution
        query itself fails (Oxigraph unreachable).
      - 200 {found: True, person, events, count} otherwise. ``events`` is
        an empty list for a known person with no captured interactions.
    """
    # Same slug guard as person_enrichment / api_people_forget.
    if not _SLUG_PATTERN.match(slug or ""):
        return {
            "found": False,
            "error": "Invalid slug. Expected lowercase ASCII letters, "
                     "digits, hyphens (max 80 chars).",
        }, 400

    # Resolve slug -> person URI by recomputing _wiki_slug(displayName).
    # This is the load-bearing query: if it fails we cannot identify the
    # person at all, so degrade the whole request (503) rather than return
    # a misleading empty timeline.
    # Merge-aware: a slug from a merged-away name opens the live survivor,
    # never the dead duplicate (see _resolve_person_by_slug).
    try:
        person_uri, pname = _resolve_person_by_slug(slug)
    except SlugAmbiguous as exc:
        return _ambiguous_slug_response(slug, exc.count)
    except Exception as exc:
        return {
            "found": False,
            "degraded": True,
            "reason": f"oxigraph_lookup_failed: {exc}",
            "error": str(exc),
        }, 503

    if person_uri is None:
        return {
            "slug": slug,
            "found": False,
            "message": "No person found for slug '{}'.".format(slug),
        }, 404

    return _person_timeline_body(person_uri, pname, slug, limit, days,
                                 destination=destination)


def _person_timeline_body(person_uri, pname, slug, limit=50, days=None, destination=None):
    """Build the timeline for a person already resolved to ``person_uri``.

    Shared by the slug route (which resolves first) and the by-URI route
    (which never resolves a slug, so an ambiguous slug cannot degrade it).
    """
    person = {
        "name": pname,
        "slug": slug,
        "person_uri": person_uri,
        "wiki_url": f"{WIKI_BASE_URL}/People/{slug}/",
    }

    events = []
    degraded_sources = []

    # --- Meetings (one dated event per meeting) -------------------------
    try:
        # Fail-closed L3 rule (118 MUST, S23), same as person_context: the
        # stricter of meeting and person level wins; no parseable level
        # withholds. The person's level is read here (this route did not
        # read it before); if that read fails the meetings source degrades
        # rather than serving unlabelled rows.
        # Two-phase (2026-11-19): the person's level and each meeting's level
        # are read in subject-scoped queries after the rows are known.
        owner_level = _levels_for("person", [person_uri]).get(person_uri)
        meetings = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?m ?summary ?date ?location WHERE {{\n'
            '  ?m pwg:meetingAttendee <{uri}> ; a pwg:Meeting ; '
            'pwg:meetingSummary ?summary .\n'
            '  OPTIONAL {{ ?m pwg:meetingDate ?date }}\n'
            '  OPTIONAL {{ ?m pwg:meetingLocation ?location }}\n'
            '}} ORDER BY DESC(?date)'.format(ns=PWG_NS, uri=person_uri)
        )
        _mlv = _levels_for("m", [_m["m"] for _m in meetings])
        for _m in meetings:
            _m["mpriv"] = _mlv.get(_m["m"])
        for m in meetings:
            level = _effective_privacy_level(m.get("mpriv"), owner_level)
            # The meeting's OWN level goes to the gate beside the owner's, so a
            # legacy L0 meeting is withheld by legacy_l0_guard even when the
            # person's looser level would make the effective class L1/L2.
            _mrec = {"privacy_level": _pr.level_input(m.get("mpriv"))}
            if _pr.outbound_hidden(_mrec, owner_level=_pr.level_input(owner_level),
                                   destination=destination):
                continue
            iso = (m.get("date") or "")[:10]
            if not iso:
                continue
            events.append({
                "type": "meeting",
                "channel": "calendar",
                "when_iso": iso,
                "when_human": _timeline_human_date(iso),
                "title": m.get("summary", "") or "Meeting",
                "summary": m.get("summary", ""),
                "location": m.get("location", ""),
                "privacy_level": level,
                **_pr.label_for(_mrec, _pr.level_input(owner_level), destination),
            })
    except Exception as exc:
        degraded_sources.append(f"meetings: {exc}")

    # --- Conversations (one dated event per distinct conversation) ------
    # CM048 writes <fact> urn:ostler:about <person> ; urn:ostler:fromConversation
    # <conv>. The same person can have many facts from one conversation, so
    # we collapse to one event per conversation URI, keeping its date.
    try:
        # Same named-graph problem as the warmth reader: CM048's facts are
        # not in the default graph. DISTINCT already collapses a row that
        # matches in both arms of the UNION.
        _cfacts = _sparql_select(
            'SELECT DISTINCT ?fact ?conv ?date WHERE {\n'
            + (
                '  ?fact <urn:ostler:about> <{uri}> ; '
                '<urn:ostler:fromConversation> ?conv .\n'
                '  OPTIONAL {{ ?conv <urn:ostler:date> ?date }}\n'.format(uri=person_uri)
            )
            + '\n}'
        )
        # Phase 2 (two-phase read, CM041 #309): a conversation row inherits each
        # fact's own level; the distinct (conv, date, level) rows are the set the
        # single query produced.
        _clv = _levels_for("fact", [_c["fact"] for _c in _cfacts])
        conv_rows, _seen_rows = [], set()
        for _c in _cfacts:
            _key = (_c.get("conv"), _c.get("date"), _clv.get(_c["fact"]))
            if _key not in _seen_rows:
                _seen_rows.add(_key)
                conv_rows.append({"conv": _key[0], "date": _key[1], "fpriv": _key[2]})
        # Same L3 filter the facts path uses, on the SAME predicate the data
        # actually carries: urn:ostler:privacyLevel, not pwg:. Measured on the
        # box: 1462 urn:ostler:Fact nodes, 1369 L0 / 88 L1 / 5 L2 / 0 L3, and
        # 0 of them carry pwg:privacyLevel. A conversation row is derived from
        # a fact node, so it inherits that fact's clearance -- disclosing that
        # a conversation happened, and when, is a disclosure about the fact
        # that links them. owner_level is None here because person_timeline
        # resolves no person-level clearance; each fact carries its own, and
        # an untagged one fails closed.
        conv_rows = _pr.outbound_filter(
            [dict(_r, privacy_level=_r.get("fpriv")) for _r in conv_rows],
            owner_level=None,
            destination=destination,
        )
        seen_convs = set()
        for r in conv_rows:
            conv_uri = r.get("conv", "")
            if not conv_uri or conv_uri in seen_convs:
                continue
            seen_convs.add(conv_uri)
            iso = (r.get("date") or "")[:10]
            if not iso:
                continue
            prefix = "urn:ostler:conversation/"
            conv_id = (conv_uri[len(prefix):]
                       if conv_uri.startswith(prefix) else conv_uri)
            events.append({
                "type": "conversation",
                "channel": "conversation",
                "when_iso": iso,
                "when_human": _timeline_human_date(iso),
                "title": "Conversation",
                "summary": "",
                "conversation_id": conv_id,
                "wiki_url": (f"{WIKI_BASE_URL}/Conversations/{conv_id}/"
                             if conv_id else ""),
                # Every served event EMITS the row's own level (Archie ruling,
                # L3 window). The gate above is per destination: a legacy L0,
                # an L3 or an untagged row reaches owner_local only, labelled.
                "privacy_level": _pr.level_of(
                    r.get("privacy_level")),
                **({"privacy_label": "private"} if _pr.is_labelled(r) else {}),
            })
    except Exception as exc:
        degraded_sources.append(f"conversations: {exc}")

    # --- Per-channel last-contact markers (email / WhatsApp / iMessage) -
    # The graph holds a single most-recent date per channel, so each present
    # channel contributes ONE marker event. Queried in one OPTIONAL SELECT.
    try:
        lc_rows = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?lcEmail ?lcWhatsApp ?lcIMessage WHERE {{\n'
            '  OPTIONAL {{ <{uri}> pwg:lastContactEmail ?lcEmail }}\n'
            '  OPTIONAL {{ <{uri}> pwg:lastContactWhatsApp ?lcWhatsApp }}\n'
            '  OPTIONAL {{ <{uri}> pwg:lastContactIMessage ?lcIMessage }}\n'
            '}} LIMIT 1'.format(ns=PWG_NS, uri=person_uri)
        )
        lc_row = lc_rows[0] if lc_rows else {}
        for localname, etype, channel in _TIMELINE_LAST_CONTACT:
            # Predicate localnames map to the SELECT vars lcEmail / lcWhatsApp
            # / lcIMessage. Build the var name the same way the SELECT does.
            var = "lc" + localname[len("lastContact"):]
            iso = (lc_row.get(var) or "")[:10]
            if not iso:
                continue
            events.append({
                "type": etype,
                "channel": channel,
                "when_iso": iso,
                "when_human": _timeline_human_date(iso),
                "title": f"Last {channel} contact",
                "summary": "",
                "marker": True,
            })
    except Exception as exc:
        degraded_sources.append(f"last_contact: {exc}")

    # Optional days window: keep only events on/after the cutoff. ISO date
    # strings sort and compare lexicographically, so a string compare is
    # correct here.
    if days:
        try:
            from datetime import timedelta, timezone
            cutoff = (datetime.now(timezone.utc)
                      - timedelta(days=max(1, int(days)))).strftime("%Y-%m-%d")
            events = [e for e in events if e["when_iso"] >= cutoff]
        except (ValueError, TypeError):
            pass

    # Newest first. Then cap at the limit (default 50).
    events.sort(key=lambda e: e.get("when_iso") or "", reverse=True)
    try:
        cap = max(1, int(limit))
    except (ValueError, TypeError):
        cap = 50
    events = events[:cap]

    out = {
        "slug": slug,
        "found": True,
        "person": person,
        "events": events,
        "count": len(events),
    }
    if degraded_sources:
        out["degraded"] = True
        out["degraded_sources"] = degraded_sources
    return out, 200
# ---------------------------------------------------------------------------
# Moat read endpoints (v1.0.1). Three read-only graph queries that give the
# daemon's recall tools (pwg_decisions / pwg_topics / pwg_commitments) a Hub
# surface to call. Each mirrors the person_enrichment / person_timeline
# conventions: _sparql_select helper, PWG_NS prefix, graceful empty/unknown,
# 503 {degraded: True} on Oxigraph failure, never a 5xx leak to the client.
#
# The writers for these node types live on unmerged branches (CM041
# feat/decision-nodes-v1.0.1, CM040 feat/conversation-topic-extraction,
# CM048 commitment enrichment), so the live graph may not yet hold any of
# these nodes. That is by design: each endpoint SPARQLs for the node TYPE
# and returns an empty list (200) when none are present. We do not import
# the writer modules; the contract is the graph predicate names only.
# ---------------------------------------------------------------------------

# Cap on rows any moat endpoint will return, regardless of a larger ?limit.
# Keeps a runaway query from returning the whole graph to the daemon.
_MOAT_MAX_LIMIT = 200
_MOAT_DEFAULT_LIMIT = 50


def _moat_limit(params):
    """Parse + clamp the shared ?limit param for the moat endpoints.

    Returns ``(limit, error_dict_or_None)``. A non-integer is a 400 (same
    contract as _safe_int elsewhere); a valid value is clamped to
    ``1 .. _MOAT_MAX_LIMIT`` so the caller never has to re-check bounds.
    """
    limit, err = _safe_int(params, "limit", _MOAT_DEFAULT_LIMIT)
    if err:
        return _MOAT_DEFAULT_LIMIT, err
    if limit < 1:
        limit = 1
    if limit > _MOAT_MAX_LIMIT:
        limit = _MOAT_MAX_LIMIT
    return limit, None


def _decision_facts_from_conversations(about=None, query=None):
    """Decision facts from the Qdrant ``conversations`` collection.

    THIS IS THE STORE THE WIKI DECISIONS PAGE READS (CM044
    ``compiler/pwg_data.py`` ``load_decision_facts`` scrolls ``conversations``
    and keeps ``type == "decision"``; ``compiler/pages/decision_pages.py``
    renders them). The assistant's ``pwg_decisions`` tool called this module's
    ``decisions_list``, which read only Oxigraph ``pwg:Decision`` nodes, so
    the owner could see a decision in the wiki that the assistant could not
    find (wow gate, item 2). One source of truth: both now read this store.

    Privacy: a conversation- or fact-level ``L3`` is withheld here (the wiki
    withholds it on a broadcast build; the assistant can be reached from other
    channels, so it does not take the operator-build exception).

    Returns ``(rows, error_or_None)``. A 404 (no conversations collection) is
    the empty-by-design path, ``([], None)``; any other failure returns
    ``([], reason)`` so the caller can say the read was degraded.
    """
    rows, points, next_offset = [], [], None
    try:
        while len(points) < 20000:
            body = {
                "filter": {"must": [{"key": "type", "match": {"value": "decision"}}]},
                "limit": 500,
                "with_payload": True,
                "with_vector": False,
            }
            if next_offset is not None:
                body["offset"] = next_offset
            req = urllib.request.Request(
                QDRANT_URL.rstrip("/") + "/collections/conversations/points/scroll",
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
            )
            with _store_urlopen(req, timeout=10) as resp:
                result = json.loads(resp.read()).get("result", {}) or {}
            batch = result.get("points", []) or []
            points.extend(batch)
            next_offset = result.get("next_page_offset")
            if not batch or not next_offset:
                break
    except Exception as exc:
        if getattr(exc, "code", None) == 404:
            return [], None
        return [], str(exc)

    q_lower = (query or "").strip().lower()
    for pt in points:
        p = pt.get("payload") or {}
        if (p.get("type") or "").strip().lower() != "decision":
            continue
        text = (p.get("text") or "").strip()
        if not text:
            continue
        if str(p.get("sensitivity_level") or "").strip().upper() == "L3" \
                or str(p.get("privacy_level") or "").strip().upper() == "L3":
            continue
        subject = str(p.get("subject") or "").strip()
        subject_slug = subject.partition(":")[2].strip() if ":" in subject else subject
        if about and subject_slug != about:
            continue
        if q_lower and q_lower not in text.lower():
            continue
        date_raw = ""
        for key in ("ingested_at", "created_at", "date", "observed_at"):
            if p.get(key):
                date_raw = str(p[key])
                break
        about_people = []
        if subject and subject.lower() != "user" and subject_slug:
            about_people = [subject_slug.replace("_", " ").replace("-", " ").title()]
        rows.append({
            "summary": text,
            "date": date_raw[:10],
            "about": about_people,
            "source": str(p.get("conversation_id") or ""),
            "status": "",
            "store": "conversations",
        })
    return rows, None


def _new_withheld():
    """Fresh per-response privacy tally. ``l3`` and ``unknown`` are withheld
    items. ``legacy_untagged`` is NOT withheld: those items are served and
    counted so the response shows how many have no readable level yet."""
    return {"l3": 0, "unknown": 0, "legacy_untagged": 0}


def _count_withheld(withheld, verdict, destination=None):
    """Tally one item by its verdict. Returns True when the item is served.

    owner_local (this Mac, loopback only) serves an L3 item, labelled private,
    exactly as the shared table says; every other destination withholds it."""
    if verdict == "l3":
        if destination == pwg_privacy.OWNER_LOCAL:
            return True
        withheld["l3"] += 1
        return False
    if verdict == "unknown":
        withheld["unknown"] += 1
        return False
    if verdict == "l0":
        # L0 is withheld and counted in the unknown bucket (the 134 contract,
        # pinned by test_l0_on_the_mention_withholds_it). The response keeps
        # its two-key withheld shape.
        withheld["unknown"] += 1
        return False
    if verdict == "legacy_untagged":
        withheld["legacy_untagged"] += 1
    return True


def _withheld_view(withheld):
    """The withheld block of a response: the withheld counts only."""
    return {"l3": withheld["l3"], "unknown": withheld["unknown"]}


def _topic_mention_verdict(own, conv_levels):
    """Visibility of one topic mention (CM041 #278, 134 red-team CM041-01).

    The mention's own level and EVERY level its conversation carries are read
    together and the STRICTEST wins: L3, L0 or an unreadable value in any of
    them withholds. A missing mention level never overrides a present
    conversation level. Nothing readable anywhere is legacy_untagged: served
    and counted (the 133 rule)."""
    classes = [pwg_privacy._classify(x) for x in [own, *conv_levels]]
    if pwg_privacy.MOST_PRIVATE in classes:
        return "l3"
    if "UNREADABLE" in classes:
        return "unknown"
    if pwg_privacy.LEAST_PRIVATE in classes:
        return "l0"
    if any(c in pwg_privacy.MIDDLE_LEVELS for c in classes):
        return "ok"
    return "legacy_untagged"


def _conversation_levels_for(convs):
    """{conversation uri: [raw level, ...]} for the given conversations, read
    from the conversation node AND from the facts drawn from it (CM048 stamps
    the conversation's level on those). A URI that cannot go into a VALUES
    clause safely maps to an unreadable marker, so it is withheld, not served.
    Raises on an Oxigraph failure; the caller answers degraded."""
    out = {}
    safe = []
    for c in sorted({c for c in convs if c}):
        if re.fullmatch(r"[^<>\s\"{}|^`\\]+", c):
            safe.append(c)
        else:
            out.setdefault(c, []).append("unreadable-conversation-uri")
    if not safe:
        return out
    values = " ".join("<" + c + ">" for c in safe)
    # CM048 writes its facts to a named graph: the facts' level is read through
    # the same default-plus-named UNION every other CM048 reader uses.
    body = (
        "  VALUES ?conv { " + values + " }\n"
        "  " + _pr.optional_level("conv", "lvl") + "\n"
        "  OPTIONAL { ?src <urn:ostler:fromConversation> ?conv . "
        + _pr.optional_level("src", "srclvl") + " }\n"
    )
    rows = _sparql_select(
        'PREFIX pwg: <{ns}>\n'.format(ns=PWG_NS)
        + 'SELECT ?conv ?lvl ?srclvl WHERE {\n'
        + _read_across_graphs(body)
        + '\n}'
    )
    for r in rows:
        if r.get("conv"):
            for key in ("lvl", "srclvl"):
                if r.get(key) is not None:
                    out.setdefault(r["conv"], []).append(r[key])
    return out


def decisions_list(about=None, query=None, limit=_MOAT_DEFAULT_LIMIT, destination=None):
    """Handle GET /api/v1/decisions?about=<slug>&q=<text>&limit=N.

    Read-only listing of ``pwg:Decision`` nodes (the typed "what did we
    decide about X?" promotion written by CM041
    ``meeting_syncer/decision_extractor.py``). Node shape (NS
    ``https://schema.ostler.ai/ontology#`` == PWG_NS):

      <pwg:decision_<id>> a pwg:Decision ;
          pwg:decisionSummary "..." ;
          pwg:decisionDate    "..."^^xsd:dateTime ;   # optional
          pwg:decisionStatus  "active" ;               # optional
          pwg:decisionSource  <meeting-uri> ;          # optional
          pwg:decisionAbout   <person-uri> ; ...       # 0..n

    Filters (both optional, AND-combined):
      - ``about``: a wiki slug; only decisions whose ``decisionAbout``
        resolves (via _wiki_slug on the linked person's displayName) to
        that slug. An unknown slug yields an empty list, not a 404 --
        these are discovery endpoints, not single-resource lookups.
      - ``query``: a case-insensitive substring of ``decisionSummary``.

    Newest first by ``decisionDate`` (ISO strings sort lexicographically;
    nodes without a date sort last). Returns
    ``({"decisions": [...], "count": N}, 200)`` or, on Oxigraph failure,
    ``({"decisions": [], "count": 0, "degraded": True, "reason": ...},
    503)`` -- mirroring the degraded contract used across the readers.

    Privacy (fail closed, measured in the audit of this endpoint): a
    decision has NO privacy predicate of its own, so its level is the
    strictest of its provenance -- the source ``pwg:Meeting`` and every
    attendee it is ``decisionAbout``. Any L3 hides it. Any source with no
    parseable level (or no source meeting at all) is unknown provenance and
    is also withheld. Withheld rows are COUNTED in ``withheld`` ({l3,
    unknown}), never silently dropped.
    """
    # Resolve the optional about-slug to a person URI up front so we can
    # FILTER the main query on it. A slug that resolves to nobody short
    # circuits to an empty list (a valid, non-error "no decisions" answer).
    about_uri = None
    if about:
        if not _SLUG_PATTERN.match(about):
            return {
                "decisions": [],
                "count": 0,
                "error": "Invalid 'about' slug. Expected lowercase ASCII "
                         "letters, digits, hyphens (max 80 chars).",
            }, 400
        # Merge-aware (walk #27): resolve to the live survivor, and match a
        # decision filed against ANY node merged into it.
        try:
            about_uri, _ = _resolve_person_by_slug(about)
        except Exception as exc:
            return {
                "decisions": [],
                "count": 0,
                "degraded": True,
                "reason": f"oxigraph_lookup_failed: {exc}",
            }, 503
        if about_uri is None:
            return {"decisions": [], "count": 0}, 200

    # One query for the decision attributes; decisionAbout is collected in
    # a second pass so a multi-attendee decision is not row-multiplied here.
    about_clause = (
        '  ?d pwg:decisionAbout ?aboutNode .\n'
        '  ?aboutNode pwg:mergedInto* <{uri}> .\n'.format(uri=about_uri)
        if about_uri else ''
    )
    try:
        rows = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?d ?summary ?date ?source ?status WHERE {{\n'
            '  ?d a pwg:Decision ; pwg:decisionSummary ?summary .\n'
            '{about_clause}'
            '  OPTIONAL {{ ?d pwg:decisionDate ?date }}\n'
            '  OPTIONAL {{ ?d pwg:decisionSource ?source }}\n'
            '  OPTIONAL {{ ?d pwg:decisionStatus ?status }}\n'
            '}}'.format(ns=PWG_NS, about_clause=about_clause)
        )
    except Exception as exc:
        # The graph being down no longer blanks the answer when the wiki's own
        # store (conversations) can still speak: that is the source of truth.
        conv_rows, _conv_err = _decision_facts_from_conversations(about, query)
        if conv_rows:
            conv_rows.sort(key=lambda d: d["date"], reverse=True)
            conv_rows = conv_rows[:limit]
            return {"decisions": conv_rows, "count": len(conv_rows),
                    "degraded": True,
                    "reason": f"oxigraph_query_failed: {exc}"}, 200
        return {
            "decisions": [],
            "count": 0,
            "degraded": True,
            "reason": f"oxigraph_query_failed: {exc}",
        }, 503

    # Optional summary substring filter (case-insensitive), applied in
    # Python so a malformed ?q can never reach the SPARQL grammar.
    q_lower = (query or "").strip().lower()

    decisions = []
    withheld = _new_withheld()
    for r in rows:
        summary = r.get("summary", "")
        if q_lower and q_lower not in summary.lower():
            continue
        decision_uri = r.get("d")
        # One provenance query per decision: its source meeting (0..1) and
        # every attendee it is about (0..n). A failed sub-query is unknown
        # provenance, never an empty-but-visible decision.
        try:
            arows = _sparql_select(
                'PREFIX pwg: <{ns}>\n'
                'SELECT ?m ?mpriv ?p ?name ?ppriv WHERE {{\n'
                # Levels live in the default graph (the decision writer) OR in
                # the named user graphs (the seed and CM048 writers). Oxigraph has
                # no union default graph, so each level pattern matches both.
                '  OPTIONAL {{ <{uri}> pwg:decisionSource ?m .\n'
                '    {pf_mpriv} }}\n'
                '  OPTIONAL {{ <{uri}> pwg:decisionAbout ?p .\n'
                '    OPTIONAL {{ ?p pwg:displayName ?name }}\n'
                '    {pf_ppriv} }}\n'
                '}}'.format(ns=PWG_NS, uri=decision_uri,
                            pf_mpriv=_pr.optional_level("m", "mpriv"),
                            pf_ppriv=_pr.optional_level("p", "ppriv"))
            )
            meeting_levels = [a.get("mpriv") for a in arows if a.get("m")] or [None]
            # Collected per attendee, not per name: an attendee whose level
            # is found must count even if its display name is not.
            person_levels = [a.get("ppriv") for a in arows if a.get("p")]
            about_people = [a["name"] for a in arows if a.get("name")]
            verdict = pwg_privacy.provenance_verdict(None, meeting_levels + person_levels)
        except Exception:
            about_people = []
            verdict = "unknown"
        if not _count_withheld(withheld, verdict, destination):
            continue
        decisions.append({
            "summary": summary,
            "date": (r.get("date") or "")[:10],
            "about": about_people,
            "source": r.get("source", ""),
            "status": r.get("status", ""),
        })

    # The wiki Decisions page's store, merged in. De-duplicated on summary so a
    # decision present in both stores is listed once. Conversation rows carry
    # their own L3 withholding (_decision_facts_from_conversations).
    conv_rows, conv_err = _decision_facts_from_conversations(about, query)
    seen = {d["summary"].strip().lower() for d in decisions}
    for row in conv_rows:
        if row["summary"].strip().lower() not in seen:
            seen.add(row["summary"].strip().lower())
            decisions.append(row)

    # Newest first; undated decisions sort last (empty string < any date).
    decisions.sort(key=lambda d: d["date"], reverse=True)
    decisions = decisions[:limit]
    out = {"decisions": decisions, "count": len(decisions),
           "withheld": _withheld_view(withheld),
           "legacy_untagged": withheld["legacy_untagged"]}
    if conv_err:
        out["conversations_unreadable"] = conv_err
    return out, 200


def topics_list(query=None, limit=_MOAT_DEFAULT_LIMIT, destination=None):
    """Handle GET /api/v1/topics?q=<text>&limit=N.

    Read-only listing of ``pwg:ConversationTopic`` nodes ranked by total
    mention weight. Node shape (CM040
    ``services/conversation_memory/storage.py``, NS PWG_NS):

      pwg:topic_<slug> a pwg:ConversationTopic ;
          pwg:topicSlug "<slug>" ; rdfs:label "<label>" .
      pwg:topiclink_<id> a pwg:TopicMention ;
          pwg:mentionsTopic pwg:topic_<slug> ;
          pwg:inConversation pwg:batch_<id> ;
          pwg:topicWeight "<n>"^^xsd:integer .

    Note CM040's topic local-names are hyphenated
    (``pwg:topic_apple-mail``) -- we never parse the IRI, we read the
    ``pwg:topicSlug`` literal, so the hyphen is irrelevant to this reader.

    ``query`` is an optional case-insensitive substring of the label or
    slug. Topics are ranked by summed ``topicWeight`` (then mention
    count), highest first. Returns
    ``({"topics": [{slug, label, weight, mentions}], "count": N}, 200)``
    or the 503 degraded shape on Oxigraph failure.
    """
    # Per-MENTION rows, not a SUM/COUNT in SPARQL: a topic's weight and count
    # are built only from the mentions the reader is allowed to see. A mention
    # is provenance-checked on its own level and its conversation's level.
    try:
        rows = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\n'
            'SELECT ?topic ?slug ?label ?m ?w ?mpriv ?conv ?cpriv WHERE {{\n'
            '  ?topic a pwg:ConversationTopic .\n'
            '  OPTIONAL {{ ?topic pwg:topicSlug ?slug }}\n'
            '  OPTIONAL {{ ?topic rdfs:label ?label }}\n'
            '  OPTIONAL {{\n'
            '    ?m a pwg:TopicMention ; pwg:mentionsTopic ?topic .\n'
            '    OPTIONAL {{ ?m pwg:topicWeight ?w }}\n'
            '    {pf_mpriv}\n'
            '    OPTIONAL {{ ?m pwg:inConversation ?conv .\n'
            '      {pf_cpriv} }}\n'
            '  }}\n'
            '}}'.format(ns=PWG_NS,
                        pf_mpriv=_pr.optional_level("m", "mpriv"),
                        pf_cpriv=_pr.optional_level("conv", "cpriv"))
        )
        conv_levels = _conversation_levels_for([r.get("conv") for r in rows])
    except Exception as exc:
        return {
            "topics": [],
            "count": 0,
            "degraded": True,
            "reason": f"oxigraph_query_failed: {exc}",
        }, 503

    q_lower = (query or "").strip().lower()
    withheld = _new_withheld()
    by_topic = {}
    for r in rows:
        slug = r.get("slug", "")
        label = r.get("label", "")
        if q_lower and q_lower not in label.lower() and q_lower not in slug.lower():
            continue
        agg = by_topic.setdefault(r["topic"], {
            "slug": slug, "label": label, "weight": 0, "mentions": 0,
            "_seen": set(),
        })
        if not r.get("m") or r["m"] in agg["_seen"]:
            continue
        agg["_seen"].add(r["m"])
        # The mention inherits its conversation's level: strictest wins.
        verdict = _topic_mention_verdict(
            r.get("mpriv"), [r.get("cpriv")] + conv_levels.get(r.get("conv"), []))
        if not _count_withheld(withheld, verdict, destination):
            continue
        agg["weight"] += _as_int(r.get("w"))
        agg["mentions"] += 1
        agg["label"] = agg["label"] or label
        agg["slug"] = agg["slug"] or slug

    topics = []
    for agg in by_topic.values():
        # A topic is listed only through its visible mentions. One whose
        # mentions were all withheld is not listed; its withheld mentions are
        # counted above. A topic with no mention rows at all is unknown
        # provenance and is counted too.
        if agg["mentions"] == 0:
            if not agg["_seen"]:
                # No mention rows at all: no provenance. Not listed, counted.
                _count_withheld(withheld, "legacy_untagged")
            continue
        topics.append({
            "slug": agg["slug"],
            "label": agg["label"],
            "weight": agg["weight"],
            "mentions": agg["mentions"],
        })

    topics.sort(key=lambda t: (t["weight"], t["mentions"]), reverse=True)
    topics = topics[:limit]
    return {"topics": topics, "count": len(topics), "withheld": _withheld_view(withheld),
            "legacy_untagged": withheld["legacy_untagged"]}, 200


def topic_mentions(slug, limit=_MOAT_DEFAULT_LIMIT):
    """Handle GET /api/v1/topics/<slug>/mentions.

    The conversations a single topic appears in, newest first. Resolves
    the topic by its ``pwg:topicSlug`` literal (not the IRI local-name,
    which CM040 hyphenates). Returns
    ``({"slug", "label", "mentions": [{conversation, weight, channel,
    sender, date}], "count": N}, 200)``. An unknown slug returns an empty
    mentions list (200), consistent with the discovery-endpoint posture.
    """
    if not _SLUG_PATTERN.match(slug or ""):
        return {
            "slug": slug,
            "mentions": [],
            "count": 0,
            "error": "Invalid slug. Expected lowercase ASCII letters, "
                     "digits, hyphens (max 80 chars).",
        }, 400

    try:
        rows = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\n'
            'SELECT ?label ?conversation ?weight ?channel ?sender ?date ?mpriv ?cpriv WHERE {{\n'
            '  ?topic a pwg:ConversationTopic ; pwg:topicSlug "{slug}" .\n'
            '  OPTIONAL {{ ?topic rdfs:label ?label }}\n'
            '  OPTIONAL {{\n'
            '    ?m a pwg:TopicMention ; pwg:mentionsTopic ?topic ;\n'
            '       pwg:inConversation ?conversation .\n'
            '    OPTIONAL {{ ?m pwg:topicWeight ?weight }}\n'
            '    OPTIONAL {{ ?m pwg:viaChannel ?channel }}\n'
            '    OPTIONAL {{ ?m pwg:senderName ?sender }}\n'
            '    OPTIONAL {{ ?m pwg:validFrom ?date }}\n'
            '    {pf_mpriv}\n'
            '    {pf_cpriv}\n'
            '  }}\n'
            '}}'.format(ns=PWG_NS, slug=slug,
                        pf_mpriv=_pr.optional_level("m", "mpriv"),
                        pf_cpriv=_pr.optional_level("conversation", "cpriv"))
        )
        conv_levels = _conversation_levels_for([r.get("conversation") for r in rows])
    except Exception as exc:
        return {
            "slug": slug,
            "mentions": [],
            "count": 0,
            "degraded": True,
            "reason": f"oxigraph_query_failed: {exc}",
        }, 503

    label = ""
    mentions = []
    withheld = _new_withheld()
    for r in rows:
        conv = r.get("conversation")
        if not conv:
            continue
        # A mention is shown only when its own level AND its conversation's
        # level are both known and neither is L3 (fail closed). The topic
        # label is taken only from a visible mention, so a label that exists
        # only through withheld mentions is not disclosed.
        verdict = _topic_mention_verdict(
            r.get("mpriv"), [r.get("cpriv")] + conv_levels.get(conv, []))
        if not _count_withheld(withheld, verdict):
            continue
        if r.get("label") and not label:
            label = r["label"]
        mentions.append({
            "conversation": conv,
            "weight": _as_int(r.get("weight")),
            "channel": r.get("channel", ""),
            "sender": r.get("sender", ""),
            "date": (r.get("date") or "")[:10],
        })

    mentions.sort(key=lambda m: m["date"], reverse=True)
    mentions = mentions[:limit]
    return {
        "slug": slug,
        "label": label,
        "mentions": mentions,
        "count": len(mentions),
        "withheld": _withheld_view(withheld),
        "legacy_untagged": withheld["legacy_untagged"],
    }, 200


# Level served for a todo that carries no urn:ostler:privacyLevel (every
# node CM048 wrote before it began tagging todos; measured 93 of 93 on the
# box). L2 = the default person tag (see the contact-card note above), so an
# untagged legacy row is served at the level the operator's own data has
# always been treated at, and is never silently promoted to L0/L1.
_COMMITMENT_DEFAULT_PRIVACY_LEVEL = "L2"


def _commitment_privacy_level(raw):
    """Per-row level: tagged+valid -> that level; untagged -> the default;
    tagged but unparseable -> L3 (fail closed)."""
    if raw is None or str(raw).strip() == "":
        return _COMMITMENT_DEFAULT_PRIVACY_LEVEL
    return pwg_privacy.parse_privacy_level(raw) or "L3"


def commitments_list(owner=None, due_before=None, status="open",
                     limit=_MOAT_DEFAULT_LIMIT, destination=None):
    """Handle GET /api/v1/commitments?owner=<user|other>&due_before=<iso>&status=open&limit=N.

    Read-only listing of ``pwg:OutstandingTodo`` nodes -- the
    open-commitments wing CM048 writes (and ``meeting_syncer/brief.py``
    already reads for the pre-meeting brief). This reuses that query
    shape. Note the OutstandingTodo predicates live under the ``urn:ostler:``
    namespace (not PWG_NS, which the typed Person/Decision/Topic nodes
    use) -- ``<urn:ostler:OutstandingTodo>``, ``<urn:ostler:todoText>``,
    ``<urn:ostler:owner>``, ``<urn:ostler:deadline>``, ``<urn:ostler:status>``,
    matching brief._get_outstanding_todos.

    Filters (all optional, AND-combined):
      - ``status``: defaults to ``"open"`` so closed-out todos do not
        clutter the recall surface. Pass ``status=all`` (or empty) to
        drop the filter.
      - ``owner``: ``user`` (commitments the operator owes) or ``other``
        (owed to the operator). The brief writes ``pwg:owner`` as a
        token; we match it case-insensitively in Python so a writer-side
        vocabulary tweak does not silently drop rows.
      - ``due_before``: ISO date/datetime; only commitments with a
        ``deadline`` strictly before it (undated commitments are dropped
        when this filter is set, kept otherwise).

    Privacy (fail closed): each todo is served only when its own
    ``urn:ostler:privacyLevel`` parses to L0/L1/L2. L3, missing and
    unparseable levels are withheld and counted in ``withheld`` ({l3,
    unknown}). Served rows carry ``privacy_level``.

    Newest first by deadline then created-at. Returns
    ``({"commitments": [{action, owner, due, status, source,
    privacy_level}], "count": N}, 200)`` or the 503 degraded shape on Oxigraph failure.
    """
    status_norm = (status or "").strip().lower()
    status_filter = ''
    if status_norm and status_norm != "all":
        status_filter = '  FILTER (LCASE(STR(?status)) = "{}")\n'.format(
            status_norm.replace('"', '')
        )

    try:
        # Privacy: the todo's own urn:ostler:privacyLevel, read in the query
        # below, is the only provenance a todo carries (no source-node link).
        # Rows are gated per row in the loop, fail closed.
        rows = _sparql_select(
            'SELECT DISTINCT ?todo ?action ?owner ?deadline ?status ?source ?createdAt ?plevel WHERE {\n'
            + (
                '  ?todo a <urn:ostler:OutstandingTodo> ;\n'
                '        <urn:ostler:todoText> ?action ;\n'
                '        <urn:ostler:owner> ?owner ;\n'
                '        <urn:ostler:status> ?status .\n'
                '  OPTIONAL { ?todo <urn:ostler:deadline> ?deadline }\n'
                '  OPTIONAL { ?todo <urn:ostler:sourceConversationDate> ?source }\n'
                '  OPTIONAL { ?todo <urn:ostler:todoCreatedAt> ?createdAt }\n'
                '  ' + _pr.optional_level("todo", "plevel") + '\n'
                + status_filter
            )
            + '\n}'
        )
    except Exception as exc:
        return {
            "commitments": [],
            "count": 0,
            "degraded": True,
            "reason": f"oxigraph_query_failed: {exc}",
        }, 503

    owner_norm = (owner or "").strip().lower()
    due_norm = (due_before or "").strip()

    commitments = []
    withheld = _new_withheld()
    for r in rows:
        if owner_norm and (r.get("owner", "") or "").strip().lower() != owner_norm:
            continue
        deadline = r.get("deadline", "")
        if due_norm:
            # Undated commitments cannot satisfy a "due before" window.
            if not deadline or deadline >= due_norm:
                continue
        # The request's destination decides (Archie 2026-11-17), through the
        # shared table: undeclared = unknown. An untagged row is canonical L3:
        # served to owner_local only, labelled "private", and counted as
        # legacy_untagged there; everywhere else it is withheld.
        plevel_raw = r.get("plevel")
        verdict = pwg_privacy.provenance_verdict(plevel_raw)
        _rec = {"privacy_level": _pr.level_input(plevel_raw)}
        if _pr.outbound_hidden(_rec, destination=destination):
            withheld["l3" if verdict == "l3" else "unknown"] += 1
            continue
        if verdict == "legacy_untagged":
            withheld["legacy_untagged"] += 1
        commitments.append({
            "action": r.get("action", ""),
            "owner": r.get("owner", ""),
            "due": deadline,
            "status": r.get("status", ""),
            "source": r.get("source", ""),
            # 134 (red-team CM041-09): an untagged row is served with NO level
            # label. The old default "L2" passed any consumer that reads the label
            # as outbound-safe, while the row is untagged (counted under
            # legacy_untagged). Only a parsed level is ever labelled.
            "privacy_level": _pr.level_of(r.get("plevel")) or "",
            **_pr.label_for(_rec, None, destination),
            "_created": r.get("createdAt", ""),
        })

    # Newest first: by deadline, then created-at. Strip the private sort
    # key from the wire shape afterwards.
    commitments.sort(key=lambda c: (c["due"], c["_created"]), reverse=True)
    commitments = commitments[:limit]
    for c in commitments:
        c.pop("_created", None)
    # Same contract as /api/v1/suggestions above, and the same measurement:
    # untagged means L3 means dropped, so this payload declares its level.
    return {"commitments": commitments, "count": len(commitments),
            "withheld": _withheld_view(withheld),
            "legacy_untagged": withheld["legacy_untagged"]}, 200


# ── Reply debt (CM048 reply-debt detector, JTBD#1) ───────────────────
#
# "Remember what I owe a reply on." Relationship *decay* (DORMANT badges)
# already tells the operator who they have not spoken to in a while. Reply
# *debt* is the missing twin: threads where the LAST message is inbound
# (from the other person) and has gone unanswered past a threshold -- the
# ball is in your court and you have dropped it. This lights up the
# proactive daily-brief headline ("You owe a reply to N people").
#
# The detector itself lives in CM048 (src/reply_debt.py + adapters +
# service). It is deliberately source-agnostic stdlib-only code (no LLM,
# no network): the iMessage adapter reads the reply-debt SNAPSHOT that the
# signed iMessage feed (`ostler-assistant run-source imessage`) writes under
# ~/.ostler/state/reply_debt/, and the core scores the normalised threads. We invoke it in-process by
# importing CM048's reply-debt service from OSTLER_PROJECT_DIR -- the same
# env var the existing CM048 conversation-processing integration uses to
# locate the CM048 checkout on the box. CM048's
# ``handle_reply_debt``/``compute_reply_debts`` were written for exactly
# this seam (see src/reply_debt_service.py docstring).
#
# THIS PROCESS NEVER OPENS chat.db (CM051 #30, studio29). launchd runs it
# as a bare python3.11, so TCC attributes any protected read to that
# interpreter: the customer was shown a Full Disk Access request for
# "python3.11", denied by default, and this endpoint then said "you're all
# caught up" because it had read nothing. Protected reads belong to the
# signed assistant, which already holds Full Disk Access.
#
# HONESTY: we distinguish "no data source reachable" (degraded:true plus a
# reason -- the CM048 checkout is not on the path, the snapshot is missing,
# stale or malformed, or the feed recorded that it could not read Messages)
# from "zero replies owed" (degraded:false, debts:[]). A degraded payload
# carries an EMPTY brief_line, never the all-clear copy.

# Where the CM048 checkout lives on the box. Mirrors OSTLER_PROJECT_DIR
# used by _conversation_process_background; that env var points at the
# CM048 repo root (parent of its ``src`` package).
REPLY_DEBT_PROJECT_DIR = os.environ.get(
    "REPLY_DEBT_PROJECT_DIR",
    os.environ.get("OSTLER_PROJECT_DIR", ""),
)

# Cached import handle: None = not yet attempted, False = attempted and
# unavailable, module = loaded. Avoids re-walking sys.path on every call.
_reply_debt_service = None


def _load_reply_debt_service():
    """Import CM048's reply-debt service from the on-box checkout.

    Returns the ``reply_debt_service`` module, or None when the CM048
    checkout is not locatable / importable (a fresh box where the
    OSTLER_PROJECT_DIR is unset, or a partial install). Never raises:
    callers degrade to an empty payload so the daily brief simply omits
    the section rather than going red.

    The lookup is cached so repeated polls (the brief cron) do not
    re-import. Import failure is cached as a sentinel so we do not retry
    a doomed import on every request.
    """
    global _reply_debt_service
    if _reply_debt_service is not None:
        return _reply_debt_service or None

    project_dir = (REPLY_DEBT_PROJECT_DIR or "").strip()
    if not project_dir or not os.path.isdir(project_dir):
        _reply_debt_service = False
        return None

    try:
        import sys as _sys
        if project_dir not in _sys.path:
            _sys.path.insert(0, project_dir)
        # CM048 exposes its modules as the ``src`` package; the service
        # uses relative imports (``from . import reply_debt``) so it must
        # be imported as ``src.reply_debt_service``, not by file path.
        import importlib
        module = importlib.import_module("src.reply_debt_service")
        _reply_debt_service = module
        return module
    except Exception as exc:
        print(
            f"[reply-debt] CM048 service unavailable: "
            f"{type(exc).__name__}: {exc}",
            file=sys.stderr,
            flush=True,
        )
        _reply_debt_service = False
        return None


# Human line for each degraded reason that must still reach the owner as a
# sentence (Archie, R01 ruling 2026-11-20). A code the customer never sees fails
# consumer-side proof, so the code maps to words HERE, on the brief surface.
REPLY_DEBT_DEGRADED_LINES = {
    "minor_debts_withheld":
        "Some reply reminders are hidden to protect a child's privacy.",
}


def api_reply_debt(threshold_hours=None, lookback_days=None,
                   include_group=False, limit=None, destination=None):
    """Compute the operator's outstanding reply debts.

    Read-only. Returns ``({"count": N, "brief_line": str,
    "debts": [...]}, 200)`` -- the same shape CM048's
    ``reply_debt_payload`` emits -- so the daily-brief generator can lead
    with "You owe a reply to N people" and name the top few.

    When the CM048 reply-debt detector is not reachable from this process
    (no on-box checkout, or chat.db cannot be read) the payload carries
    ``degraded: true`` with an empty ``debts`` list, so the consumer can
    tell "no data source" apart from "caught up". A genuinely empty result
    (detector ran, nothing owed) returns ``degraded: false`` with an empty
    ``debts`` list. Status is always 200: the brief must degrade quietly,
    never surface a 5xx that would raise the Hub-offline pill.
    """
    service = _load_reply_debt_service()
    if service is None:
        return {
            "count": 0,
            "brief_line": "",
            "debts": [],
            "degraded": True,
            "reason": "reply_debt_detector_unavailable",
        }, 200

    # Optional knobs; fall back to the detector's own defaults so the
    # surface stays a thin pass-through.
    kwargs = {"include_group": bool(include_group)}
    if threshold_hours is not None:
        kwargs["threshold_hours"] = threshold_hours
    if lookback_days is not None:
        kwargs["lookback_days"] = lookback_days

    try:
        debts = service.compute_reply_debts(**kwargs)
        # 133 outbound gate: the brief line and debts are sent to the
        # assistant for channel replies. Withhold L0, L3 and unparseable
        # threads before anything is counted or named.
        # In-place: DebtList carries .excluded/.names_degraded/.sources/.channels,
        # and rebinding to a plain list drops them (payload reads None).
        debts[:] = [d for d in debts if _outbound_level_ok(
            d.get("privacy_level") if isinstance(d, dict)
            else getattr(d, "privacy_level", None), destination)]
        if limit is not None and limit >= 0:
            debts = debts[:limit]
        payload = service.reply_debt_payload(debts)
    except Exception as exc:
        # Any failure inside the detector (an unreadable source, a bad
        # adapter) degrades to "couldn't check", never to caught-up and
        # never to a 5xx. A source the detector names keeps its own reason
        # code so a consumer (and the walk) can say WHICH thing was missing.
        print(
            f"[reply-debt] computation failed: "
            f"{type(exc).__name__}: {exc}",
            file=sys.stderr,
            flush=True,
        )
        reason = getattr(exc, "reason", None)
        payload = {
            "count": 0,
            "brief_line": "",
            "debts": [],
            "degraded": True,
            "reason": (str(reason) if reason
                       else f"reply_debt_failed: {str(exc)[:200]}"),
        }
        detail = getattr(exc, "detail", "")
        if reason and detail:
            payload["detail"] = str(detail)[:200]
        return payload, 200

    payload.setdefault("degraded", False)
    if payload.get("degraded"):
        # Belt and braces: a degraded payload must never carry the all-clear.
        # The one exception is a KNOWN withheld reason, which carries its own
        # human line (never "caught up", never blank).
        payload["brief_line"] = REPLY_DEBT_DEGRADED_LINES.get(
            str(payload.get("reason") or ""), "")
    # Same contract as the two payloads above. reply_debt is the "N people are
    # waiting on you" card, badged L2 on the public front-page design.
    if isinstance(payload, dict):
        payload.setdefault("privacy_level", "L2")
    return payload, 200


def _as_int(value):
    """Coerce a SPARQL aggregate binding (string, possibly typed) to an
    int, defaulting to 0. SUM/COUNT come back as plain decimal strings
    via _sparql_select; a missing or unparseable value is treated as 0
    so the ranking never raises."""
    if value in (None, ""):
        return 0
    try:
        return int(float(value))
    except (ValueError, TypeError):
        return 0


def _recency_label(last_contact_ts):
    """Coarse uppercase relative-time label for the Hub People row.

    Mirrors the terse iOS Reconnect strip style ("3D AGO", "2MO AGO").
    Returns "" when no timestamp is known, so the row simply omits it.
    """
    if not last_contact_ts:
        return ""
    import time
    delta = int(time.time()) - int(last_contact_ts)
    if delta < 0:
        return ""
    hours = delta // 3600
    if hours < 1:
        return "JUST NOW"
    if hours < 24:
        return f"{hours}H AGO"
    days = hours // 24
    if days < 30:
        return f"{days}D AGO"
    months = days // 30
    if months < 12:
        return f"{months}MO AGO"
    return f"{months // 12}Y AGO"


def _displayable_phone(value):
    """True when a stored "phone" value may be SHOWN to the customer as a
    phone number.

    CM051 #2543, walk #11: a WhatsApp linked-device id (LID) or another
    app's internal id can still sit in a person's ``phones`` payload or a
    ``phone`` identifier on a graph written before the writer fixes
    (CM041 #181/#186, CM051 #2577/#2591) and not reached by the one-time
    repair. Walk #11 measured 1 of 2,571 People rows showing a 17-digit id
    as a phone number. This is the READ-side guard: the value stays in the
    graph untouched, it is just never displayed as a phone.

    Rule, matching ``identity_resolver.normalise.is_possible_phone``'s
    14-digit danger zone: under 14 digits a value is shown as stored (a
    national-format number cannot be validated without a region, and
    hiding real numbers is the worse failure). Over 15 digits it is never
    a phone (E.164's own ceiling). At 14 or 15 digits it is shown only when
    libphonenumber says it is a valid number; if that check cannot run, it
    is hidden.
    """
    raw = (value or "").strip() if isinstance(value, str) else ""
    if not raw:
        return False
    digits = "".join(ch for ch in raw if ch.isdigit())
    if len(digits) < 14:
        return True
    if len(digits) > 15:
        return False
    try:
        from identity_resolver.normalise import is_valid_phone
    except Exception:
        return False
    candidate = raw if raw.startswith("+") else "+" + digits
    try:
        return bool(is_valid_phone(candidate))
    except Exception:
        return False


def _named_row_has_service_evidence(name, addresses=()):
    """True when a NAMED row with no person card carries POSITIVE service evidence:
    an address whose local part is a role or no-reply mailbox, or a service phrase
    from the existing list. Name shape alone is never evidence (Archie 2026-11-20:
    "JANE DOE" and "Alex Doe - Plumber" stay people)."""
    for a in [name or ""] + list(addresses or []):
        a = (a or "").strip().lower()
        if "@" in a and _SERVICE_MAILBOX_LOCAL_RE.match(a.split("@", 1)[0]):
            return True
    return bool(_SERVICE_NAME_PHRASE_RE.search(name or ""))


def people_row_hidden_as_service(name, *, has_card, contact_type, named=False, addresses=()):
    """True when the People list must hide this row as a service or organisation.

    CB137, Archie 2026-11-20 (final): a business card is always hidden. A person
    card the owner made always shows. A row with a given or family name and no
    person card is hidden only on positive service evidence (a role or no-reply
    mailbox, or a service phrase); name shape never excludes it. An unnamed row
    keeps the organisation and service-shape checks.
    """
    if contact_type == "business":
        return True
    if has_card and contact_type == "person":
        return False
    if named:
        return _named_row_has_service_evidence(name, addresses)
    if _is_organisation_name(name):
        return True
    return bool(_is_automated_or_service_name(name)
                or _is_service_mailbox_name(name))



def people_list(sort=None, ceiling=10000):
    """List every person in the Qdrant `people` collection for the Hub.

    The Hub dashboard People page reads this; its header count is the length
    of `people`, so we return the FULL set (paginated scroll, not a top-N) and
    let the page count it. Same `contact_type == "person"` filter as
    people_search / people_stale, so the Hub count matches the wiki People
    count and the iOS People tab once #600 hydrate has populated Qdrant.

    Each row carries slug + wiki_url (same _wiki_slug derivation and
    WIKI_BASE_URL the sibling readers emit) so the Hub People tab can link the
    row through to the person's wiki page, and the slug resolves the
    GET /api/v1/people/{slug}/enrichment person-detail card.

    Counts + light rows only (id, name, slug, wiki_url, role, recency); no
    facts or notes cross this boundary. A missing `people` collection (fresh
    box, contacts not yet granted) is the empty-by-design path: return an empty
    list calmly, NOT an error, so all three surfaces show a calm empty-state.
    """
    points = []
    next_offset = None
    page = 256
    try:
        while len(points) < ceiling:
            body = {
                "filter": {
                    "must": [
                        # `any`, NOT `value`. Until 2026-08-14 the Qdrant payload was written
                        # with a hardcoded contact_type of "person" for every record, so this
                        # filter matched everything and excluded nothing -- it read as a filter
                        # while doing no work. The payload now carries the REAL classification,
                        # which makes this clause bite for the first time.
                        # It must therefore admit `unclassified` explicitly. 497 of 6,481
                        # records on the v1.0.26 box had no contactType at all; matching only
                        # "person" would silently delete every contact the classifier could not
                        # place from the People tab -- the same half-landed change, pointed the
                        # other way.
                        {"key": "contact_type",
                         "match": {"any": ["person", "unclassified"]}},
                    ]
                },
                "limit": page,
                "with_payload": True,
                "with_vector": False,
            }
            if next_offset is not None:
                body["offset"] = next_offset
            data = json.dumps(body).encode()
            req = urllib.request.Request(
                QDRANT_URL.rstrip("/") + "/collections/people/points/scroll",
                data=data,
                headers={"Content-Type": "application/json"},
            )
            with _store_urlopen(req, timeout=10) as resp:
                result = json.loads(resp.read()).get("result", {}) or {}
            batch = result.get("points", []) or []
            points.extend(batch)
            next_offset = result.get("next_page_offset")
            if not batch or not next_offset:
                break
    except Exception as exc:
        # A 404 here means the `people` collection does not exist yet, which is
        # the empty-by-design path (no contacts granted). Report it calmly, not
        # as a fault. Anything else (Qdrant down, etc.) is a genuine degrade.
        if getattr(exc, "code", None) == 404:
            return {"people": [], "total": 0}
        return {"people": [], "total": 0, "degraded": True,
                "reason": str(exc), "error": str(exc)}

    # Batched identifier join (one query, grouped in Python -- never N+1).
    # The Qdrant payload already carries phones/emails for CardDAV-sourced
    # points, but LinkedIn URLs (and identifiers for non-CardDAV people, e.g.
    # email/LinkedIn-only contacts) live only in Oxigraph as pwg:hasIdentifier
    # nodes. Pull every identifier in a single SELECT and group by person URI;
    # a degraded Oxigraph just leaves the payload values untouched.
    ident_by_uri = {}
    try:
        ident_rows = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?person ?type ?value WHERE {{\n'
            '  ?person pwg:hasIdentifier ?id .\n'
            '  ?id pwg:identifierType ?type ; pwg:identifierValue ?value .\n'
            '}}'.format(ns=PWG_NS)
        )
        for r in ident_rows:
            uri = r.get("person")
            typ = (r.get("type") or "").strip()
            val = (r.get("value") or "").strip()
            if not uri or typ not in ("phone", "email", "linkedin_url", "instagram_username") or not val:
                continue
            bucket = ident_by_uri.setdefault(
                uri, {"phone": [], "email": [], "linkedin_url": [], "instagram_username": []}
            )
            if val not in bucket[typ]:
                bucket[typ].append(val)
    except Exception:
        # Identifiers are enrichment, not load-bearing: a degraded Oxigraph
        # must not blank the People list. Fall back to payload-only contact info.
        ident_by_uri = {}

    # Walk #6, bug 3: resolve the owner's own identities ONCE per call (not
    # per-row -- same shape as the identifier join above), so the Hub never
    # lists the operator among their own contacts.
    self_uris = _load_people_list_self_uris()

    # Round 4: every email address held by a record with a REAL human name
    # of its own (given_name or family_name populated), so a SEPARATE,
    # uncarded, bare-email-named record sharing one of those addresses can
    # be recognised as a duplicate below rather than shown as a second
    # person. Built from the SAME already-fetched points plus the SAME
    # Oxigraph identifier join as the rest of this function -- no second
    # Qdrant or Oxigraph round-trip.
    human_named_emails = set()
    for _pt in points:
        _pl = _pt.get("payload", {}) or {}
        if not ((_pl.get("given_name") or "").strip() or (_pl.get("family_name") or "").strip()):
            continue
        for _e in (_pl.get("emails") or []):
            _e_norm = (_e or "").strip().lower()
            if _e_norm:
                human_named_emails.add(_e_norm)
        _uri = _pl.get("person_uri") or ""
        for _e in ident_by_uri.get(_uri, {}).get("email", []):
            _e_norm = (_e or "").strip().lower()
            if _e_norm:
                human_named_emails.add(_e_norm)

    people = []
    for pt in points:
        p = pt.get("payload", {}) or {}
        # Contact fields: payload first (CardDAV), Oxigraph identifiers backfill.
        uri = p.get("person_uri") or ""
        if uri and uri in self_uris:
            continue
        name = p.get("display_name") or p.get("name") or ""
        given = (p.get("given_name") or "").strip()
        family = (p.get("family_name") or "").strip()

        # F7b: "<given> <family> <org phrase>" is a person with a company
        # appended: show the person's name, never hide the person.
        if not (p.get("icloud_uid") or "").strip():
            _resolved = _person_name_before_org_phrase(name, given, family)
            if _resolved:
                name = _resolved

        # F7: the assistant's own Contacts card is not a person to list. Matched
        # by the assistant's EMAIL or PHONE (ASSISTANT_EMAIL / ASSISTANT_PHONE
        # from the plist), never by name alone: a friend can share the name.
        if _is_assistant_identity(
                list(p.get("emails") or []) + list(ident_by_uri.get(uri, {}).get("email", [])),
                list(p.get("phones") or []) + list(ident_by_uri.get(uri, {}).get("phone", []))):
            continue

        # Walk #6, bug 2: the STORED name can be a bare email/phone
        # fallback even though this same record now carries a real
        # given_name/family_name (measured: a Contacts-linked record,
        # proven by its icloud_contact_uid, whose displayed name was still
        # its email). The write-time precedence rule (human name > email >
        # phone) never re-fires once a point already has a name, so fix it
        # here at render time: prefer the structured name whenever the
        # STORED one is itself just an identifier. MUST run before the
        # nameless/automated checks below -- a bare-phone fallback is
        # exactly what _is_nameless_name hides outright, so upgrading
        # first is the only way this row ever reaches the list at all.
        # SHARED RULE B (people_rules.py): human name > email > phone, so a
        # phone-only stored name also yields to an email on the same record.
        name = _best_display_name(
            name, given, family,
            list(p.get("emails") or []) + list(ident_by_uri.get(uri, {}).get("email", [])),
        )

        # CM051 #2568: this used to be `if not name: continue`, which only
        # catches an EMPTY name (case 1 of _is_nameless_name's three). A
        # WhatsApp-JID-shaped or bare-phone-shaped "name" (cases 2 and 3)
        # passed straight through, so the Hub's own count included rows the
        # wiki (compiler/nameless.py) and iOS (PersonNameFilter) both hide --
        # the Hub/wiki count gap. Reuse the LOCKED predicate rather than a
        # second filter: it is explicitly byte-identical across all three
        # surfaces for exactly this reason (Ref #664).
        # SHARED RULE A: a carded name always shows (JEAN-LUC, J.R.).
        if _is_nameless_name(name,
                has_card=bool((p.get("icloud_uid") or "").strip()),
                handles=list(p.get("phones") or []) + list(p.get("emails") or [])
                + list(ident_by_uri.get(uri, {}).get("phone", []))
                + list(ident_by_uri.get(uri, {}).get("email", []))):
            continue
        # v1.0.106 walk: a record whose ONLY name is a role or automation
        # mailbox ("support@...", "promotions@...") is not a person to list.
        # Hidden from the People LIST only; never deleted, and still found by
        # search and by the assistant.
        if _is_role_address_name(name):
            continue
        # Walk #6, bug 1 -- CORRECTED after Archie's review (walk #6 round
        # 2). The service/notification shape checks are vocabulary-and-shape
        # heuristics, not a structural law, and Archie measured two classes
        # of false positive the first version did not consider: (a) on the
        # live box, 2 of 6 " - " (spaced-hyphen) rows across 2,796 people
        # carry an icloud_uid (a REAL Contacts card) with given_name AND
        # family_name populated -- a real name followed by a role/title
        # ("Jane Doe - Plumber") reads identically, by shape, to a
        # notification subject ("Payment declined - update required"); (b)
        # on synthetic input, "JANE DOE" -- a real name a customer's own
        # address book can legitimately hold in all-caps -- matched the
        # multi-word-all-caps check. The premise that Contacts always
        # title-cases on entry was asserted, not measured, and Archie's
        # measurement shows it is false.
        #
        # A Contacts card is ground truth a shape heuristic can never
        # outrank: nothing OTHER than a real contact the customer (or their
        # phone's address book) created carries one. So the shape checks
        # below now apply ONLY to records with NO Contacts card
        # (icloud_uid empty) -- a carded record is ALWAYS treated as a
        # person, regardless of what its display_name looks like. An
        # automated sender can acquire given_name/family_name too (e.g. a
        # naive "ExampleCarrier Notification" split into given="ExampleCarrier",
        # family="Notification"), which is why the gate is the CARD
        # specifically, not "has a given/family name" generically -- only a
        # card is proof of a real address-book entry.
        has_contacts_card = bool((p.get("icloud_uid") or "").strip())
        # F7 follow-up (walk #16): a record that carries a GIVEN or FAMILY
        # name was parsed into a person's name by something that read it as
        # one. The name-SHAPE rules below were hiding real people on the walk
        # box: 18 multi-word names typed in capitals, 10 "Name - Role" names,
        # 4 other named records. Those rules now apply to records with no
        # given/family name only; a legal-form suffix on a named record is
        # still caught by _is_non_human_person (F7), which is evidence-based.
        # CB137 (Archie 2026-11-20): only a PERSON card exempts a row from the
        # service checks. A named row with no person card is checked too.
        if people_row_hidden_as_service(
                name, has_card=has_contacts_card,
                contact_type=p.get("contact_type"),
                named=bool(given or family),
                addresses=list(p.get("emails") or [])
                + list(ident_by_uri.get(uri, {}).get("email", []))):
            continue

        # Round 4 (Archie's second screen-read): a bare-email-shaped name
        # with no given/family of its own (the upgrade above could not
        # fire) that shares its address with ANOTHER row that DOES have a
        # human name is a duplicate Person record for the same real
        # contact, not a second real person. Measured on macmini16-walk:
        # 2 clean pairs this way (an uncarded, email-named record with no
        # given/family, alongside a separate uncarded human-named record
        # sharing one of its stored emails). A THIRD pair Archie reported
        # turned out to be a record that HAS given/family on itself --
        # the bug-2 upgrade above already re-labels it with its own human
        # name on every read, so it is not "a name that is a bare email
        # address" by the time this check runs; not a new defect, see the
        # walk report. human_named_emails is built once per call, same
        # shape as self_uris/ident_by_uri above.
        if (
            not has_contacts_card
            and not given and not family
            and _looks_like_bare_email_or_phone(name)
        ):
            row_emails = {
                (e or "").strip().lower() for e in (p.get("emails") or [])
            }
            row_emails.update(
                (v or "").strip().lower()
                for v in ident_by_uri.get(uri, {}).get("email", [])
            )
            if row_emails & human_named_emails:
                continue

        # F7 (walk #16): no human evidence at all (see _is_non_human_person).
        # Uncarded only; a card outranks it. Hidden from the LIST, never
        # deleted, still searchable by the assistant.
        if has_contacts_card and _is_non_human_person(p, name) == "organisation_card":
            continue
        if not has_contacts_card:
            _ev_phones = list(p.get("phones") or []) + list(ident_by_uri.get(uri, {}).get("phone", []))
            _ev_emails = list(p.get("emails") or []) + list(ident_by_uri.get(uri, {}).get("email", []))
            if _is_non_human_person(p, name, _ev_phones, _ev_emails):
                continue
            # Ruling (Archie, F7): a SOCIAL-ONLY, HANDLE-ONLY node (an Instagram
            # username with no given or family name, no card, no phone, no
            # email, no LinkedIn) leaves the DEFAULT list. It stays in the graph,
            # in search and in the wiki.
            # HANDLE-only means the NAME is a single token as well: on the walk
            # box 418 of 1,508 such nodes carry a readable multi-word name
            # (two words, both capitalised), which is a person known only through a social
            # account, and those stay.
            if (not given and not family and len(name.split()) == 1
                    and not _ev_phones and not _ev_emails
                    and not ident_by_uri.get(uri, {}).get("linkedin_url")
                    and ident_by_uri.get(uri, {}).get("instagram_username")):
                continue

        # Sort keys -- prefer the parsed given/family name, fall back to a
        # split of the display name so LinkedIn/email-only people still sort.
        if not given and not family:
            parts = name.strip().split()
            given = parts[0] if parts else ""
            family = parts[-1] if len(parts) > 1 else ""

        # slug + wiki_url let the Hub People row click through to the
        # person's wiki page (and resolve the enrichment card). Same slug
        # derivation and WIKI_BASE_URL as people_search / people_recent.
        slug = _wiki_slug(name)
        row = {
            "id": str(pt.get("id")),
            "name": name,
            "slug": slug,
            "wiki_url": f"{WIKI_BASE_URL}/People/{slug}/",
        }
        # Phone-only person (tier 0 name): shown with the number as the name,
        # marked provisional until a better name arrives. Ruling 2026-08-10.
        if _is_provisional_phone_name(name):
            row["provisional_name"] = True
        role = p.get("job_title") or p.get("organization") or ""
        if role:
            row["role"] = role
        lc_ts = p.get("last_contact_ts", 0) or 0
        recency = _recency_label(lc_ts)
        if recency:
            row["recency"] = recency
        row["_lc_ts"] = lc_ts
        row["_first"] = given.casefold()
        row["_last"] = (family or given).casefold()

        ids = ident_by_uri.get(uri, {})
        phones = [x for x in (p.get("phones") or []) if _displayable_phone(x)]
        emails = [x for x in (p.get("emails") or []) if x]
        for x in ids.get("phone", []):
            if x not in phones and _displayable_phone(x):
                phones.append(x)
        for x in ids.get("email", []):
            if x not in emails:
                emails.append(x)
        linkedin = ids.get("linkedin_url", [])
        if phones:
            row["phone"] = phones[0]
        if emails:
            row["email"] = emails[0]
        if linkedin:
            row["linkedin"] = linkedin[0]

        people.append(row)

    reverse = False
    key = None
    if sort == "recency":
        key = lambda r: r.get("_lc_ts", 0)
        reverse = True
    elif sort == "firstname":
        key = lambda r: (r.get("_first", ""), r.get("_last", ""))
    elif sort == "lastname":
        key = lambda r: (r.get("_last", ""), r.get("_first", ""))
    if key is not None:
        people.sort(key=key, reverse=reverse)

    # Per-row jump letter for the A|B|C rail (alphabetical sorts only). The
    # client renders the rail from these and scrolls to the first match.
    for row in people:
        if sort in ("firstname", "lastname"):
            src = row.get("_first" if sort == "firstname" else "_last", "")
            ch = src[:1].upper()
            row["jump"] = ch if "A" <= ch <= "Z" else "#"
        row.pop("_lc_ts", None)
        row.pop("_first", None)
        row.pop("_last", None)
    return {"people": people, "total": len(people)}


def _suppressed_identity_index():
    """The durable, identity-keyed do-not-suggest index. Returns
    ``(suppressed_slugs: set[str], suppressed_uris: set[str])``.

    WHY A RECORD, NOT A NODE FLAG. A flag on the Person node (the first cut
    of this fix, Archie review #216) leaks twice over:

      * a MERGE retires the discard node (``_merge_oxigraph`` moves its
        identifiers to the survivor and REPLACES its type -- step 7 -- so a
        flag on the discard is gone and never copied to the survivor), and
      * a re-sync / new message mints a FRESH node for the same person, which
        comes in UNFLAGGED.

    Either way a surface reading the un-flagged node nudges a suppressed
    person again -- which is exactly why the live box needed its
    re-derivation agents paused. The source of truth is instead a standalone
    ``pwg:SuggestionSuppression`` record keyed on the person's IDENTIFIERS
    (emails / phones / contact-uid) and display-name SLUG, checked here at
    READ time:

      * ``suppressed_uris`` -- every CURRENT Person URI carrying a suppressed
        identifier, joined in SPARQL. A merge survivor inherits the discard's
        identifiers (``_merge_oxigraph`` step 1) and a re-derived node carries
        the same email/phone, so BOTH are caught with no per-node flag and no
        change to the merge path.
      * ``suppressed_slugs`` -- the stored slugs, so a same-named node that
        happens to carry none of the recorded identifiers is caught too.

    Raises on query failure: every READ caller fails closed (suggest nobody)
    rather than risk resurfacing a suppressed person.
    """
    rows = _sparql_select(
        'PREFIX pwg: <{ns}>\n'
        'SELECT ?slug ?idv WHERE {{\n'
        '  ?s a pwg:SuggestionSuppression .\n'
        '  OPTIONAL {{ ?s pwg:suppressedSlug ?slug }}\n'
        '  OPTIONAL {{ ?s pwg:suppressedIdentifier ?idv }}\n'
        '}}'.format(ns=PWG_NS)
    )
    suppressed_slugs = {r["slug"] for r in rows if r.get("slug")}
    identifiers = {r["idv"] for r in rows if r.get("idv")}
    suppressed_uris = set()
    if identifiers:
        values = " ".join(
            '"{}"'.format(_sparql_escape_literal(v)) for v in sorted(identifiers))
        urows = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?person ?idv ?name WHERE {{\n'
            '  VALUES ?idv {{ {values} }}\n'
            '  ?person a pwg:Person ; pwg:hasIdentifier ?id .\n'
            '  ?id pwg:identifierValue ?idv .\n'
            '  OPTIONAL {{ ?person pwg:displayName ?name }}\n'
            '}}'.format(ns=PWG_NS, values=values)
        )
        # READ-TIME SHARING RE-CHECK (Archie review #216, round 2). An
        # identifier is only safe to exclude on if EVERY current holder is the
        # suppressed person (same display-name slug). The moment a DIFFERENTLY
        # named person also holds it -- a family landline, a shared household
        # email, or a number recycled to someone new -- that identifier must
        # hide NOBODY, or we would silence a LIVING relative (e.g. the owner's
        # father on the family line). The write path already stores
        # personal-only identifiers; this is the backstop for an identifier
        # that becomes shared AFTER the record was written.
        holders_by_idv = {}
        for r in urows:
            person = r.get("person")
            if not person:
                continue
            holders_by_idv.setdefault(r.get("idv", ""), []).append(
                (person, _wiki_slug(r.get("name", "")))
            )
        for _idv, holders in holders_by_idv.items():
            if any(slug not in suppressed_slugs for (_p, slug) in holders):
                # Shared with a differently-named person -> suppresses nobody.
                continue
            for person, _slug in holders:
                suppressed_uris.add(person)
    return suppressed_slugs, suppressed_uris


# Runaway guard for the stale-people scan (pages of 1000). Not a sample.
_STALE_SCAN_MAX_PAGES = 50


def people_stale(months=3, limit=5):
    """Find contacts not spoken to in N months, reconciled against the graph.

    Qdrant's `last_contact_ts` is written only by this process, and only
    from the sources that happen to call back into it; WhatsApp/iMessage
    contact can land in the graph (via cm048's lastContact* predicates)
    without ever reaching that field. Seen live (CM051 #2521): a person
    messaged on WhatsApp within the week still showed "gone quiet, 148
    days" because the Home card trusted `last_contact_ts` alone.
    `person_context` and `person_enrichment` already avoid this by taking
    the MAX of the four per-source predicates via `_max_past_last_contact`
    -- this reader now does the same, as batched SPARQL (VALUES over every
    candidate's URI, never one query per person) run against the
    over-fetched Qdrant candidate set, so dropping the ones the graph
    clears still leaves enough to fill `limit`.

    A candidate whose Qdrant payload carries no `person_uri` (an older or
    partially-synced record) is NOT exempted from the recheck -- that was
    the same bug by another door, since it skipped verification entirely
    and shipped the Qdrant-only date unchanged. It gets one more chance via
    a batched displayName lookup (`_resolve_person_uri_by_name`'s join,
    batched the same way); if that still cannot identify the person in the
    graph, the candidate is dropped as unverifiable rather than shown.

    FAIL CLOSED: if any batched graph query here errors, we cannot tell a
    genuinely stale contact from one the graph would clear, so this
    returns no candidates rather than risk another wrong "gone quiet" card.
    """
    import time
    cutoff_ts = int(time.time()) - (months * 30 * 86400)
    cutoff_date = datetime.utcfromtimestamp(cutoff_ts).strftime("%Y-%m-%d")
    try:
        body = {
            "filter": {
                "must": [
                    {"key": "last_contact_ts", "range": {"gt": 0, "lt": cutoff_ts}},
                    # `any`, NOT `value`. Until 2026-08-14 the Qdrant payload was written
                    # with a hardcoded contact_type of "person" for every record, so this
                    # filter matched everything and excluded nothing -- it read as a filter
                    # while doing no work. The payload now carries the REAL classification,
                    # which makes this clause bite for the first time.
                    # It must therefore admit `unclassified` explicitly. 497 of 6,481
                    # records on the v1.0.26 box had no contactType at all; matching only
                    # "person" would silently delete every contact the classifier could not
                    # place from the People tab -- the same half-landed change, pointed the
                    # other way.
                    {"key": "contact_type",
                     "match": {"any": ["person", "unclassified"]}},
                ]
            },
            "limit": 1000,
            "with_payload": True,
            "with_vector": False,
        }
        # EVERY stale point, then screen and sort (walk #27, shape S5). This
        # used to take the first max(limit*5, limit+20) matches in point-id order
        # and sort those, so the list was 25 arbitrary stale people, not the
        # most stale ones. The Qdrant filter above is the narrowing; paging
        # reads all of what it admits. _STALE_SCAN_MAX_PAGES is a runaway
        # guard (pages of 1000), not a sample.
        all_points, next_offset = [], None
        for _page in range(_STALE_SCAN_MAX_PAGES):
            if next_offset is not None:
                body["offset"] = next_offset
            req = urllib.request.Request(
                QDRANT_URL.rstrip("/") + "/collections/people/points/scroll",
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
            )
            with _store_urlopen(req, timeout=10) as resp:
                page_res = json.loads(resp.read()).get("result", {}) or {}
            all_points.extend(page_res.get("points", []) or [])
            next_offset = page_res.get("next_page_offset")
            if next_offset is None:
                break
        result = {"result": {"points": all_points}}
    except Exception as exc:
        return {"contacts": [], "degraded": True, "reason": str(exc), "error": str(exc)}

    # Walk #6 candidate #10 (Archie): resolved once, not per-candidate.
    self_uris = _load_people_list_self_uris()

    now = time.time()
    candidates = []
    for pt in result.get("result", {}).get("points", []):
        p = pt.get("payload", {})
        # SHARED RULE B: human name > email > phone, same as people_list.
        name = _best_display_name(
            p.get("display_name", ""), p.get("given_name"), p.get("family_name"),
            p.get("emails") or [],
        )
        lc_ts = p.get("last_contact_ts", 0)
        if not name or not lc_ts:
            continue
        # Hide raw-handle "people" (WhatsApp JIDs, bare numbers) from the
        # Stale / reconnect list. SHARED RULE A: a carded name always shows.
        # Render-time filter only. Ref #664.
        if _is_nameless_name(
                name, has_card=bool((p.get("icloud_uid") or "").strip()),
                handles=list(p.get("phones") or []) + list(p.get("emails") or [])):
            continue
        if _is_non_human_person(p, name):
            continue
        # 🔴 AND A SECOND, STRICTER SCREEN, BECAUSE RECONNECT ASKS A HARDER
        # QUESTION THAN "IS THIS DISPLAYABLE".
        #
        # Measured on a v1.0.100 box once the front page's signal band started
        # rendering at all: 3 of the 5 reconnect entries were raw email
        # addresses and 2 were SMS shortcodes. The card the customer read was
        #
        #     "You and #PayPal have gone quiet. No contact for 17 months.
        #      A short message keeps the thread alive."
        #
        # PayPal is a notification sender. There is no thread to keep alive,
        # and the card is written in the product's voice about a relationship
        # that does not exist.
        #
        # _is_nameless_name passes both: it catches WhatsApp JIDs and bare
        # numeric handles, and an address or a #shortcode is neither. IT IS
        # DELIBERATELY NOT EXTENDED HERE. Its own docstring says it is
        # "byte-identical to compiler/nameless.py (CM044 wiki) and
        # PersonNameFilter (CM031 iOS); locked to prevent cross-surface drift",
        # so widening it in one surface is exactly the drift it exists to stop.
        #
        # This is a RECONNECT-ONLY screen at the call site. Nothing is deleted,
        # nothing is hidden from the People list or the graph, and the person
        # remains searchable. They are excluded from a suggestion that cannot
        # be written properly without a human name.
        if _is_not_a_person_to_suggest(name, USER_NAME):
            continue
        if _is_service_sender(name, p.get("emails")):
            continue
        # Walk #6 candidate #10 (Archie): a SECOND, complementary layer,
        # not a replacement for the two checks above. _is_not_a_person_to_
        # suggest only catches the owner by an EXACT USER_NAME string
        # match; _load_people_list_self_uris also catches an owner node
        # identified by email or phone (people_list's own owner-exclusion
        # mechanism, walk #6 rounds 1-3). _is_service_sender only catches
        # a fixed brand denylist or an all-role-mailbox address list;
        # _is_automated_or_service_name/_is_service_mailbox_name catch
        # shape patterns (notification phrasing, marketplace brands,
        # ebill-style mailboxes) the denylist was never meant to enumerate.
        # Both existing checks apply UNCONDITIONALLY (no card gate) --
        # that is a PRE-EXISTING property of this vendor's own mechanism,
        # not something this change alters; the new checks below stay
        # uncarded-only, same gate people_list itself uses.
        uri_candidate = p.get("person_uri") or ""
        if uri_candidate and uri_candidate in self_uris:
            continue
        has_card = bool((p.get("icloud_uid") or "").strip())
        if not has_card and (
            _is_automated_or_service_name(name)
            or _is_service_mailbox_name(name)
        ):
            continue
        months_since = int((now - lc_ts) / (30 * 86400))
        candidates.append({
            "name": name,
            "slug": _wiki_slug(name),
            "wiki_url": f"{WIKI_BASE_URL}/People/{_wiki_slug(name)}/",
            "last_contact": p.get("last_contact", ""),
            "months_since_contact": months_since,
            # F-2 (2026-05-27): emit `organisation` (en-GB) to match the iOS
            # Reconnect strip's subtitle decoder. The RHS still reads the
            # Qdrant payload's American-spelled key (set upstream by CM041).
            "organisation": p.get("organization", ""),
            "_person_uri": p.get("person_uri") or "",
        })

    # A candidate with no person_uri in its Qdrant payload would otherwise
    # skip the recheck below entirely and ship its Qdrant-only date
    # unverified -- the same bug by another door. Give it one batched
    # displayName lookup (same join `_resolve_person_uri_by_name` does,
    # done once for the whole missing set, not one query per person) before
    # falling back to dropping it as unverifiable.
    unresolved = [c for c in candidates if not c["_person_uri"]]
    if unresolved:
        try:
            names = sorted({c["name"] for c in unresolved})
            name_rows = []
            # Batched: every stale point is read now, not 25, so one VALUES
            # list could hold thousands of names.
            for i in range(0, len(names), 500):
                name_values = " ".join(
                    f'"{_sparql_escape_literal(n)}"' for n in names[i:i + 500]
                )
                name_rows.extend(_sparql_select(
                    'PREFIX pwg: <{ns}>\n'
                    'SELECT ?name ?person WHERE {{\n'
                    '  VALUES ?name {{ {values} }}\n'
                    '  ?person a pwg:Person ; pwg:displayName ?name .\n'
                    '}}'.format(ns=PWG_NS, values=name_values)
                ))
        except Exception as exc:
            # FAIL CLOSED (CM051 #2521): can't identify these candidates in
            # the graph at all, so none of this batch can be trusted.
            return {"contacts": [], "degraded": True,
                    "reason": f"oxigraph_uri_resolve_failed: {exc}",
                    "error": str(exc)}
        # First match wins on a displayName collision, same as
        # _resolve_person_uri_by_name -- any residual tie is between
        # identical names and either attach point is acceptable here.
        resolved_by_name = {}
        for r in name_rows:
            nm, uri = r.get("name"), r.get("person")
            if nm and uri and nm not in resolved_by_name:
                resolved_by_name[nm] = uri
        for c in unresolved:
            c["_person_uri"] = resolved_by_name.get(c["name"], "")

    # One batched recheck against the graph's per-source MAX, not one query
    # per candidate. A URI the graph confirms contacted after the cutoff
    # (on ANY of calendar/WhatsApp/email/iMessage) is dropped below; a URI
    # the graph still calls stale gets its display date upgraded to the
    # graph's MAX, which is the more current of the two sources.
    uris = sorted({c["_person_uri"] for c in candidates if c["_person_uri"]})
    graph_max_by_uri = {}
    if uris:
        try:
            rows = []
            for i in range(0, len(uris), 500):  # batched, as above
                values = " ".join(f"<{u}>" for u in uris[i:i + 500])
                rows.extend(_sparql_select(
                    'PREFIX pwg: <{ns}>\n'
                    'SELECT ?person ?lcCalendar ?lcWhatsApp ?lcEmail ?lcIMessage WHERE {{\n'
                    '  VALUES ?person {{ {values} }}\n'
                    '  OPTIONAL {{ ?person pwg:lastContactCalendar ?lcCalendar }}\n'
                    '  OPTIONAL {{ ?person pwg:lastContactWhatsApp ?lcWhatsApp }}\n'
                    '  OPTIONAL {{ ?person pwg:lastContactEmail ?lcEmail }}\n'
                    '  OPTIONAL {{ ?person pwg:lastContactIMessage ?lcIMessage }}\n'
                    '}}'.format(ns=PWG_NS, values=values)
                ))
        except Exception as exc:
            # FAIL CLOSED (CM051 #2521). Qdrant's last_contact_ts has
            # already been shown wrong in the direction that announces
            # someone as gone quiet when they are not; without the graph
            # recheck none of these rows can be trusted, so we suggest
            # nobody rather than ship an unverified card.
            return {"contacts": [], "degraded": True,
                    "reason": f"oxigraph_recheck_failed: {exc}", "error": str(exc)}
        for r in rows:
            uri = r.get("person")
            if not uri:
                continue
            dates = [r.get(k) for k in
                     ("lcCalendar", "lcWhatsApp", "lcEmail", "lcIMessage")]
            graph_max_by_uri[uri] = _max_past_last_contact(dates)

    # Do-not-suggest (deceased / stop-suggesting): the durable, identity-keyed
    # suppression record, checked at READ time so ANY node for that identity
    # is excluded -- a card telling a grieving owner to reconnect with a dead
    # parent is the bug this closes. FAIL CLOSED like the recheck above: if we
    # cannot read the suppression index we suggest nobody rather than risk
    # resurfacing a suppressed person.
    try:
        suppressed_slugs, suppressed_uris = _suppressed_identity_index()
    except Exception as exc:
        return {"contacts": [], "degraded": True,
                "reason": f"suppression_index_failed: {exc}", "error": str(exc)}

    contacts = []
    for c in candidates:
        uri = c.pop("_person_uri")
        if not uri:
            # No person_uri in Qdrant and no displayName match in the
            # graph: this candidate cannot be verified at all. Drop it
            # rather than show its unverified Qdrant-only date.
            continue
        if uri in suppressed_uris or _wiki_slug(c["name"]) in suppressed_slugs:
            continue
        graph_max = graph_max_by_uri.get(uri)
        if graph_max:
            graph_max = graph_max[:10]
        if graph_max and graph_max >= cutoff_date:
            # The graph has a per-source contact at or after the cutoff
            # that Qdrant's last_contact_ts never picked up. Not stale.
            continue
        if graph_max:
            # The graph is the more current source even when the person
            # stays on the list: show its date, not Qdrant's.
            c["last_contact"] = graph_max
            graph_days = (datetime.utcnow() - datetime.strptime(graph_max, "%Y-%m-%d")).days
            c["months_since_contact"] = int(graph_days / 30)
        contacts.append(c)

    contacts.sort(key=lambda c: c["months_since_contact"], reverse=True)
    return {"contacts": contacts[:limit]}


def people_recent(days=7, limit=5):
    """Find people with recent meetings (for follow-up suggestions)."""
    from datetime import datetime, timedelta, timezone
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    try:
        # GROUP BY PERSON BEFORE ANY CAP. This used to take
        # `ORDER BY DESC(?date) LIMIT limit*3` over meeting x attendee ROWS and
        # only then drop the owner (an attendee of nearly every meeting),
        # service senders and repeat names, so one busy week left fewer than
        # `limit` people, or one. Now: one row per attendee with their latest
        # meeting in the window, newest first, no row cap; the Python screens
        # below run over people, and the cap applies to the people that pass.
        # A node merged into another is not a person of its own (walk #27).
        rows = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?p ?name ?summary ?date ?location WHERE {{\n'
            '  {{ SELECT ?p (MAX(?d) AS ?date) WHERE {{\n'
            '      ?m0 a pwg:Meeting ; pwg:meetingAttendee ?p ;\n'
            '          pwg:meetingDate ?d .\n'
            '      FILTER(?d >= "{cutoff}")\n'
            '      FILTER NOT EXISTS {{ ?p pwg:mergedInto ?merged }}\n'
            '      FILTER NOT EXISTS {{ ?p a pwg:RetiredPerson }}\n'
            '  }} GROUP BY ?p }}\n'
            '  ?p pwg:displayName ?name .\n'
            '  ?m a pwg:Meeting ; pwg:meetingAttendee ?p ; pwg:meetingDate ?date .\n'
            '  OPTIONAL {{ ?m pwg:meetingSummary ?summary }}\n'
            '  OPTIONAL {{ ?m pwg:meetingLocation ?location }}\n'
            '}} ORDER BY DESC(?date) ?p ?name'.format(ns=PWG_NS, cutoff=cutoff)
        )
    except Exception as exc:
        return {"contacts": [], "degraded": True, "reason": str(exc), "error": str(exc)}

    # Walk #6 candidate #10 (Archie): unlike people_stale/people_birthdays,
    # this producer had NEITHER of this vendor's own suggestion screens
    # (_is_not_a_person_to_suggest / _is_service_sender) NOR the People-
    # list filters -- a meeting attendee named like an organisation, a
    # service sender, or the owner's own calendar entry could all surface
    # here. Brought up to the same standard as the other two producers,
    # plus the new People-list-derived checks.
    self_uris = _load_people_list_self_uris()
    _apply_name_ladder_to_rows(rows)
    carded_uris = _load_carded_uris(r.get("p") for r in rows)
    # Do-not-suggest (deceased / stop-suggesting), identity-keyed + read-time;
    # fail closed so a suppressed person is never a follow-up nudge.
    try:
        suppressed_slugs, suppressed_uris = _suppressed_identity_index()
    except Exception as exc:
        return {"contacts": [], "degraded": True,
                "reason": f"suppression_index_failed: {exc}", "error": str(exc)}

    seen = set()
    seen_uris = set()
    contacts = []
    for r in rows:
        name = r.get("name", "")
        uri = r.get("p") or ""
        # One entry per PERSON: several names or several same-day meetings
        # give one person several rows; the first that passes the screens wins.
        if not name or name in seen or (uri and uri in seen_uris):
            continue
        if uri in suppressed_uris or _wiki_slug(name) in suppressed_slugs:
            continue
        if _is_nameless_name(name, has_card=uri in carded_uris):
            continue
        if _is_not_a_person_to_suggest(name, USER_NAME):
            continue
        if _is_service_sender(name):
            continue
        if uri and uri in self_uris:
            continue
        has_card = uri in carded_uris
        if not has_card and (
            _is_automated_or_service_name(name)
            or _is_service_mailbox_name(name)
        ):
            continue
        seen.add(name)
        if uri:
            seen_uris.add(uri)
        contacts.append({
            "name": name,
            "slug": _wiki_slug(name),
            "wiki_url": f"{WIKI_BASE_URL}/People/{_wiki_slug(name)}/",
            "last_meeting": r.get("summary", ""),
            "meeting_date": (r.get("date") or "")[:10],
            "location": r.get("location", ""),
        })
        if len(contacts) >= limit:
            break
    return {"contacts": contacts}


def people_birthdays(days=7):
    """Find contacts with upcoming birthdays."""
    from datetime import datetime, timedelta
    today = datetime.now()
    results = []
    try:
        # Merge-aware (walk #27): one row set per LIVE person. A merged-away
        # node's birthday and names count for its survivor; the duplicate
        # itself is never listed. Birthday preferred from the survivor.
        rows = _sparql_select(
            'PREFIX pwg: <' + PWG_NS + '>\n'
            'SELECT DISTINCT ?p ?name ?bday ?bnode WHERE {\n'
            '  ?bnode pwg:birthday ?bday .\n'
            '  ?bnode pwg:mergedInto* ?p .\n'
            '  ?p a pwg:Person ; pwg:displayName ?name .\n'
            '  FILTER NOT EXISTS { ?p a pwg:RetiredPerson }\n'
            '  FILTER NOT EXISTS { ?p pwg:mergedInto ?further }\n'
            '}'
        )
    except Exception as exc:
        return {"people": [], "degraded": True, "reason": str(exc), "error": str(exc)}

    # ONE row per person URI. This used to dedupe by NAME at the very end,
    # which listed a person with two displayNames twice (48 on Mini16) and
    # collapsed two different people who share a name into one. Pick per
    # URI: the survivor's own birthday over a merged node's, and a human
    # name over a bare handle, then a stable order.
    def _pick_rank(r):
        n = r.get("name", "")
        return (
            r.get("bnode") != r.get("p"),
            _is_nameless_name(n) or _looks_like_bare_email_or_phone(n),
            n,
            r.get("bday", ""),
        )

    per_uri = {}
    for r in sorted(rows, key=_pick_rank):
        per_uri.setdefault(r.get("p") or "", r)
    rows = [r for u, r in per_uri.items() if u]
    _apply_name_ladder_to_rows(rows)

    # Walk #6 candidate #10 (Archie): a SECOND, complementary layer on top
    # of _is_not_a_person_to_suggest / _is_service_sender below -- see the
    # long comment in people_stale for why both stay, rather than one
    # replacing the other.
    self_uris = _load_people_list_self_uris()
    carded_uris = _load_carded_uris(r.get("p") for r in rows)
    # Do-not-suggest (deceased / stop-suggesting), identity-keyed + read-time;
    # fail closed so a deceased contact's birthday is never a nudge.
    try:
        suppressed_slugs, suppressed_uris = _suppressed_identity_index()
    except Exception as exc:
        return {"people": [], "degraded": True,
                "reason": f"suppression_index_failed: {exc}", "error": str(exc)}

    for r in rows:
        name = r.get("name", "")
        bday = r.get("bday", "")
        uri = r.get("p") or ""
        if not name or not bday or len(bday) < 5:
            continue
        if uri in suppressed_uris or _wiki_slug(name) in suppressed_slugs:
            continue
        # Hide raw-handle "people" (bare phone numbers, WhatsApp JIDs) from the
        # Birthdays surface, same render-time filter the People search / stale /
        # recent endpoints use. Ref #664. The Qdrant point / graph node is never
        # deleted -- only withheld from this listing.
        if _is_nameless_name(name, has_card=uri in carded_uris):
            continue
        # Shared suggestion screen: no shortcodes, no bare addresses, and never
        # the operator's own birthday. See _is_not_a_person_to_suggest.
        if _is_not_a_person_to_suggest(name, USER_NAME):
            continue
        if _is_service_sender(name):
            continue
        if uri and uri in self_uris:
            continue
        has_card = uri in carded_uris
        if not has_card and (
            _is_automated_or_service_name(name)
            or _is_service_mailbox_name(name)
        ):
            continue
        try:
            # Parse MM-DD or YYYY-MM-DD
            parts = bday.split("-")
            if len(parts) >= 2:
                month = int(parts[-2])
                day = int(parts[-1])
            else:
                continue
            this_year = today.replace(month=month, day=day)
            if this_year < today:
                this_year = this_year.replace(year=today.year + 1)
            days_until = (this_year - today).days
            if 0 <= days_until <= days:
                results.append({
                    "name": name,
                    "person_uri": uri,
                    "slug": _wiki_slug(name),
                    "wiki_url": f"{WIKI_BASE_URL}/People/{_wiki_slug(name)}/",
                    "birthday": f"{month:02d}-{day:02d}",
                    "days_until": days_until,
                })
        except (ValueError, TypeError):
            continue

    # Already one entry per live person URI (see above), so no name dedupe:
    # two different people who share a name are two birthdays.
    results.sort(key=lambda r: (r["days_until"], r["name"]))
    return {"people": results}



FDA_IMPORT_DIR = os.environ.get(
    "OSTLER_FDA_IMPORT_DIR",
    os.path.expanduser("~/.ostler/imports/fda"),
)


# ical-query.sh exit code for "iCloud keys not set" (install.sh wrapper).
ICAL_NOT_CONNECTED_RC = 3


class LocalStoreError(Exception):
    """A local ingest file could not be read. Never mapped to an empty list."""


def _parse_store_dt(raw):
    """Parse a datetime string the FDA extractors wrote (json default=str).

    Naive values are the Hub's local time. Returns an aware datetime or None.
    """
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt


def _read_fda_json(name):
    """Read a JSON list written by the FDA extractor. Raises LocalStoreError
    when the file is absent or unreadable, so the caller can say so instead
    of reporting an empty day. Returns (rows, age_seconds)."""
    path = os.path.join(FDA_IMPORT_DIR, name)
    try:
        st = os.stat(path)
        with open(path, "r", encoding="utf-8") as fh:
            rows = json.load(fh)
    except FileNotFoundError:
        raise LocalStoreError(f"{name} not found in {FDA_IMPORT_DIR}")
    except (OSError, ValueError) as exc:
        raise LocalStoreError(f"{name} unreadable: {exc}")
    if not isinstance(rows, list):
        raise LocalStoreError(f"{name} is not a list")
    return rows, max(0, int(time.time() - st.st_mtime))


# The FDA extractor (com.ostler.fda-rerun) rewrites the local stores every
# OSTLER_FDA_RERUN_INTERVAL_S seconds (install.sh default 3600). A store older
# than three intervals is stale: three runs were missed, and a brief built on it
# would present a two-day-old calendar as today's (Mini16, 2026-10-19: 163617s
# old, reported as ``local_store_age_seconds`` and acted on by nobody). Past
# this age the endpoint says ``degraded`` and ``stale`` so every reader has to
# notice, instead of a bare number only an auditor would read.
def _writer_interval_s():
    try:
        return max(60, int(os.environ.get("OSTLER_FDA_RERUN_INTERVAL_S", "3600")))
    except ValueError:
        return 3600


def local_store_stale_after_s():
    return 3 * _writer_interval_s()


def _stale_detail(name, age):
    """None when fresh, else the one-line reason a reader can show."""
    if age is None or age < local_store_stale_after_s():
        return None
    hours = age // 3600
    return ("%s is %d hours old (the writer runs every %d minutes); its contents "
            "may be out of date" % (name, hours, _writer_interval_s() // 60))


def _same_calendar_event(a, b):
    """Two rows for one event: same start, end and calendar, and the titles
    are two spellings of it (they share a 4+ character token mixing letters
    and digits, such as a flight or booking code, or every significant word
    of the shorter title is in the longer). A bare number ("2026", a room
    number) is not a code: two different events in one slot may both carry
    it. Mini16, 2026-10-19: "<name>'s flight to <airport>
    XY 123" and "<name>. XY 123" reached the brief as two events "with a
    related event at the same time"."""
    if not a.get("start") or a.get("start") != b.get("start"):
        return False
    if (a.get("end") or "") != (b.get("end") or ""):
        return False
    if (a.get("calendar") or "").strip().lower() != (b.get("calendar") or "").strip().lower():
        return False
    wa = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", a.get("summary") or "")]
    wb = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", b.get("summary") or "")]
    if not wa or not wb:
        return False
    def _code(w):
        return len(w) >= 4 and any(c.isdigit() for c in w) and any(c.isalpha() for c in w)
    if any(_code(w) and w in wb for w in wa):
        return True
    short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    sig = [w for w in short if len(w) >= 3]
    return bool(sig) and all(w in long_ for w in sig)


def collapse_duplicate_events(events):
    """Drop the shorter-titled row of each duplicate pair (see
    ``_same_calendar_event``); rows with identical (summary, start) collapse
    as before. Order of the survivors is preserved."""
    kept = []
    for e in events:
        dup_at = None
        for i, k in enumerate(kept):
            if (k.get("summary", ""), k.get("start", "")) == (e.get("summary", ""), e.get("start", "")) \
                    or _same_calendar_event(k, e):
                dup_at = i
                break
        if dup_at is None:
            kept.append(e)
        elif len(e.get("summary") or "") > len(kept[dup_at].get("summary") or ""):
            kept[dup_at] = e
    return kept


def read_local_calendar_events(days=1, now=None):
    """Events from the ingested Apple Calendar store (calendar_events.json)
    overlapping [local midnight today, +days). Raises LocalStoreError."""
    rows, age = _read_fda_json("calendar_events.json")
    now = now or datetime.now().astimezone()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=days)
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        s_dt = _parse_store_dt(r.get("start_date"))
        if s_dt is None:
            continue
        e_dt = _parse_store_dt(r.get("end_date")) or s_dt
        if not (s_dt < end and (e_dt > start or s_dt >= start)):
            continue
        attendees = [a for a in (r.get("attendees") or []) if isinstance(a, str)]
        out.append({
            "summary": r.get("title") or "(no title)",
            "start": s_dt.isoformat(timespec="seconds"),
            "end": e_dt.isoformat(timespec="seconds"),
            "location": r.get("location") or "",
            "all_day": bool(r.get("is_all_day")),
            "attendees": [{"name": a} for a in attendees],
            "calendar": r.get("calendar_name") or "",
            "source": "Apple Calendar",
        })
    return out, age


def build_calendar_response(days, now=None):
    """(http_status, body) for /calendar and /calendar/today.

    Local store first; iCloud CalDAV and Google are optional extras that add
    events when configured. A failed local read is reported (degraded, or 503
    when nothing else answered), never returned as a 200 with no events.
    """
    all_events, sources, errors, not_connected = [], [], [], []
    local_failed = False
    try:
        local, age = read_local_calendar_events(days, now=now)
        all_events.extend(local)
        sources.append("Apple Calendar")
    except LocalStoreError as exc:
        errors.append(str(exc))
        local_failed = True
        age = None

    extra_ok = False
    try:
        result = subprocess.run(
            [ICAL_SCRIPT, str(days)], capture_output=True, text=True, timeout=30)
        if result.returncode == ICAL_NOT_CONNECTED_RC:
            not_connected.append("iCloud")  # unpaired: not empty, not an error
        elif result.returncode != 0:
            errors.append(f"iCloud calendar failed (rc {result.returncode})")
        else:
            extra = parse_ical_output(result.stdout)
            if extra:
                all_events.extend(extra)
                sources.append("iCloud")
                extra_ok = True
    except Exception:
        pass  # optional extra (script absent)
    try:
        extra = query_google_calendar(days)
        if extra:
            all_events.extend(extra)
            sources.append("Google Calendar")
            extra_ok = True
    except GoogleNotConnected:
        not_connected.append("Google")  # no account or no opt-in: gws not run
    except Exception:
        pass  # optional extra

    if local_failed and not extra_ok:
        return 503, {"error": "calendar unavailable", "detail": errors,
                     "degraded": True, "events": [], "count": 0,
                     "period_days": days, "sources": []}

    all_events.sort(key=lambda e: e.get("start", ""))
    all_events = [e for e in all_events if not _is_personal_admin_event(e)]
    deduped = collapse_duplicate_events(all_events)
    for e in deduped:
        if "summary" in e and "title" not in e:
            e["title"] = e["summary"]
        if "start" in e:
            e["start_iso"] = _to_iso8601(e["start"])
        if "end" in e:
            e["end_iso"] = _to_iso8601(e["end"])
        attendees = e.get("attendees")
        if isinstance(attendees, list) and attendees:
            names = []
            for a in attendees:
                if isinstance(a, dict):
                    nm = a.get("name") or a.get("email") or ""
                    if nm:
                        names.append(nm)
                elif isinstance(a, str):
                    names.append(a)
            if names:
                e["attendee_names"] = names
    body = {"events": deduped, "count": len(deduped), "period_days": days,
            "sources": sources}
    if age is not None:
        body["local_store_age_seconds"] = age
        stale = _stale_detail("calendar_events.json", age)
        if stale:
            body["stale"] = True
            errors.append(stale)
    if not_connected:
        body["not_connected"] = not_connected
    if errors:
        body["degraded"] = True
        body["errors"] = errors
    return 200, body


def fetch_recent_emails(hours=24, limit=20):
    """(http_status, body): mail received in the last ``hours``, from the
    ingested Apple Mail store (apple_mail.json). Subject/sender only, no body.

    ``count`` is RECEIVED in the window. ``unread_total`` is the measured
    unread figure from the same snapshot. Falls back to Gmail via gws only
    when the local store is absent. Any failure is a non-200 with an error,
    never ``count: 0``.
    """
    try:
        rows, age = _read_fda_json("apple_mail.json")
    except LocalStoreError as local_exc:
        legacy = _fetch_recent_emails_gws(hours, limit)
        if legacy.get("error"):
            return 503, {"error": "mail unavailable", "degraded": True,
                         "detail": [str(local_exc), legacy["error"]],
                         "emails": [], "hours": hours}
        legacy["source"] = "gmail"
        return 200, legacy
    cutoff = datetime.now().astimezone() - timedelta(hours=hours)
    window, unread_total = [], 0
    for r in rows:
        if not isinstance(r, dict):
            continue
        if r.get("is_read") is False:
            unread_total += 1
        dt = _parse_store_dt(r.get("date_received"))
        if dt is not None and dt >= cutoff:
            window.append((dt, r))
    window.sort(key=lambda t: t[0], reverse=True)
    emails = [{
        "subject": r.get("subject") or "(no subject)",
        "from": r.get("sender") or "",
        "date": dt.isoformat(timespec="seconds"),
        "snippet": "",
        "unread": r.get("is_read") is False,
    } for dt, r in window[:min(limit, 50)]]
    body = {"emails": emails, "count": len(window), "hours": hours,
            "unread_total": unread_total, "source": "apple_mail",
            "local_store_age_seconds": age}
    stale = _stale_detail("apple_mail.json", age)
    if stale:
        body["stale"] = True
        body["degraded"] = True
        body["errors"] = [stale]
    return 200, body


def _fetch_recent_emails_gws(hours=24, limit=20):
    """Fetch recent emails via gws CLI. Returns subjects/snippets only (no body).

    Never spawns gws unless google_connector_allowed(GOOGLE_GMAIL_CONSENT_ID).
    """
    if not google_connector_allowed(GOOGLE_GMAIL_CONSENT_ID):
        return {"emails": [], "count": 0, "hours": hours,
                "not_connected": ["Gmail"], "error": "Gmail not connected"}
    query = f"newer_than:{hours}h"
    try:
        params = json.dumps({
            "userId": "me",
            "q": query,
            "maxResults": min(limit, 50),
        })
        result = subprocess.run(
            [GWS_BIN, "gmail", "users", "messages", "list", "--params", params],
            capture_output=True, text=True, timeout=30, env=GWS_ENV,
        )
        if result.returncode != 0:
            return {"emails": [], "count": 0, "hours": hours,
                    "error": result.stderr[:200]}

        data = json.loads(result.stdout)
        messages = data.get("messages", [])

        emails = []
        for msg in messages[:limit]:
            try:
                detail_params = json.dumps({
                    "userId": "me",
                    "id": msg["id"],
                    "format": "metadata",
                    "metadataHeaders": ["Subject", "From", "Date"],
                })
                detail = subprocess.run(
                    [GWS_BIN, "gmail", "users", "messages", "get",
                     "--params", detail_params],
                    capture_output=True, text=True, timeout=15, env=GWS_ENV,
                )
                if detail.returncode != 0:
                    continue

                detail_data = json.loads(detail.stdout)
                headers = {
                    h["name"]: h["value"]
                    for h in detail_data.get("payload", {}).get("headers", [])
                }
                # Extract snippet (safe — no body content)
                snippet = detail_data.get("snippet", "")
                labels = detail_data.get("labelIds", [])

                emails.append({
                    "subject": headers.get("Subject", "(no subject)"),
                    "from": headers.get("From", ""),
                    "date": headers.get("Date", ""),
                    "snippet": snippet[:200],  # Truncate snippets
                    "labels": labels,
                })
            except Exception:
                continue

        return {
            "emails": emails,
            "count": len(emails),
            "hours": hours,
        }
    except Exception as e:
        return {"emails": [], "count": 0, "hours": hours, "error": str(e)}



def api_suggestions():
    """Composite: upcoming birthdays + stale contacts + recent meetings.

    Useful as a single 'what should I do today' endpoint for the iOS
    companion and for quick dashboard summaries. Each section is
    best-effort; partial failures return a partial payload with
    per-section errors.
    """
    out = {"birthdays": [], "stale_contacts": [], "recent_meetings": []}
    try:
        out["birthdays"] = people_birthdays(days=14).get("people", [])[:5]
    except Exception as exc:
        out["birthdays_error"] = str(exc)
    try:
        out["stale_contacts"] = people_stale(months=3, limit=5).get("contacts", [])
    except Exception as exc:
        out["stale_error"] = str(exc)
    try:
        out["recent_meetings"] = people_recent(days=14, limit=5).get("contacts", [])
    except Exception as exc:
        out["recent_error"] = str(exc)
    # CM031 PWG Companion's SuggestionsResponse keys on `reconnect` and
    # `follow_up`. Marvin / wiki tooling uses the legacy `stale_contacts`
    # and `recent_meetings` keys. Surface both so neither client has to
    # change. Aliases share the same list reference – cheap, no copy.
    out["reconnect"] = out["stale_contacts"]
    out["follow_up"] = out["recent_meetings"]
    # 🔴 THE FRONT PAGE'S "NEEDS YOU NOW" BAND WAS EMPTY BECAUSE THIS PAYLOAD
    # NEVER SAID WHAT IT WAS. CM059's signals.py resolves an item's privacy
    # level fail-closed: the item's own tag wins, else the enclosing payload's,
    # else L3 -- "an untagged item cannot prove it is safe". Renderable levels
    # are {L0, L1, L2}, so an untagged payload is dropped in full and silently.
    #
    # Measured on a v1.0.100 box, 2026-09-17, with the service token presented
    # so a 401 could not be mistaken for the cause:
    #     /api/v1/suggestions   200, 5 birthdays incl. one TODAY
    #     /api/v1/commitments   200, 3 open commitments
    #     _normalise_suggestions -> 0     _normalise_commitments -> 0
    #     _renderable(item) -> False on every one
    #     build_signal_cards -> 0 cards      front_page signal_cards: 0
    # The consumer accepts any of privacy / privacy_level / privacyLevel /
    # level, on the item OR the payload. This server sent none of them.
    #
    # L2 IS NOT A GUESS. ostler.ai's own front-page section badges every card
    # in this band L2: "People L2", "Dates L2", "Commitments L2", "Prep L2",
    # "Drafts L2". That is the designed level for exactly this content.
    #
    # Stamped on the PAYLOAD rather than each item, which is the inheritance
    # the consumer implements, so an item carrying its OWN stricter tag still
    # wins and is still withheld.
    out["privacy_level"] = "L2"
    return out


def _calendar_events_in_process(days):
    """Events for the next ``days`` days, read IN-PROCESS for the pre-meeting
    brief (CM041 #231: a handler must never HTTP-call this single-threaded
    server). CM051 serves /calendar from build_calendar_response (local store
    first), so this reads the same function. A failed read raises, so
    api_meeting_upcoming reports degraded instead of an empty 200."""
    status, body = build_calendar_response(days)
    if status != 200:
        raise RuntimeError("calendar unavailable: %s" % (body.get("detail") or status))
    return body.get("events", [])


def api_meeting_upcoming(within_minutes=120, destination=None):
    """Return enriched pre-meeting briefs for events starting within
    ``within_minutes`` from now.

    This is the read side of the pre-meeting brief wiring: CM048
    extracts outstanding TODOs and writes them to Oxigraph; the
    CM041 ``meeting_syncer/brief.py`` generator gathers calendar +
    People Graph + TODO context into a structured brief payload;
    this endpoint exposes that payload to two consumers:

    1. The CM051 LaunchAgent cron sender, which polls every ~10 min
       and pushes a WhatsApp message ~15-20 min before each meeting.
    2. The CM031 iOS Companion ``MeetingBriefService``, which polls
       on a 5-minute cadence and surfaces a local notification +
       in-app brief view.

    Time-window semantics:
    - ``within_minutes`` is the LOOK-AHEAD window from now.
    - Events whose ``start_iso`` is in the past are filtered out
      (the brief is read once the meeting starts).
    - Default 120 minutes matches the iOS poll cadence (5-minute
      poll + 15-minute notify trigger + headroom).

    Read-only. Falls through to a degraded payload (``meetings: []``
    + ``degraded: true``) on People Graph failure rather than 5xx --
    the iOS notification surface treats a degraded response as
    "no upcoming meetings" and the cron sender skips delivery.
    """
    from datetime import datetime, timezone, timedelta

    # Re-import the brief module fresh per call so test patches on
    # brief.pre_meeting_brief / brief._sparql_query take effect
    # without a server restart. Cheap (module already in sys.modules
    # after first call).
    try:
        import sys as _sys
        from pathlib import Path as _P
        # The brief module lives next to this server file in the
        # repo: ../meeting_syncer/brief.py. Add the repo root once.
        _repo_root = _P(__file__).resolve().parent.parent
        if str(_repo_root) not in _sys.path:
            _sys.path.insert(0, str(_repo_root))
        from meeting_syncer import brief as _brief
    except Exception as exc:
        return {
            "meetings": [],
            "within_minutes": within_minutes,
            "degraded": True,
            "reason": f"brief module unavailable: {exc}",
        }

    # Look-ahead window. brief.pre_meeting_brief takes a `days`
    # parameter; convert minutes to days (ceil to ensure we don't
    # miss an event right at the boundary).
    days_lookahead = max(1, int((within_minutes + 1439) // 1440))

    # In-process calendar read (CM041 #231): never HTTP-call our own port from
    # a handler. CM051: an explicitly configured CALENDAR_API_URL names a
    # different calendar source and is still read over HTTP by the brief; the
    # default resolves to this server's own /api/v1/calendar, which is
    # build_calendar_response, so it is read in-process.
    _provider = (None if os.environ.get("CALENDAR_API_URL", "").strip()
                 else _calendar_events_in_process)
    report = {}
    try:
        all_briefs = _brief.pre_meeting_brief(
            days=days_lookahead,
            events_provider=_provider,
            report=report,
        )
    except Exception as exc:
        return {
            "meetings": [],
            "within_minutes": within_minutes,
            "degraded": True,
            "reason": str(exc)[:200],
        }

    # Filter to events starting within the window.
    now = datetime.now(timezone.utc)
    window_end = now + timedelta(minutes=within_minutes)

    def _parse_start(b):
        """Return a tz-aware UTC datetime, or None if unparseable."""
        raw = b.get("start_iso") or b.get("start") or ""
        if not raw:
            return None
        # iCal-style local time, e.g. "20260530T103000"
        if len(raw) == 15 and "T" in raw and raw.replace("T", "").isdigit():
            try:
                dt = datetime.strptime(raw, "%Y%m%dT%H%M%S")
                # Assume local-tz; convert to UTC. Without tz info
                # we can't be exact -- treat as UTC for filtering.
                return dt.replace(tzinfo=timezone.utc)
            except ValueError:
                return None
        # ISO-8601 with offset
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            return None

    upcoming = []
    # Every event the calendar returned that is NOT in ``meetings`` is listed
    # here with a reason, so the sender can log why (uid and reason only).
    filtered = list(report.get("filtered", []))
    for b in all_briefs:
        dt = _parse_start(b)
        if dt is None:
            # Unparseable start: include rather than silently drop
            # so the operator can see a malformed event. The cron
            # sender skips events without a parseable start.
            upcoming.append(b)
            continue
        if now <= dt <= window_end:
            upcoming.append(b)
        else:
            filtered.append({"uid": b.get("uid", ""), "reason": "outside_window"})

    return {
        "meetings": upcoming,
        "within_minutes": within_minutes,
        "count": len(upcoming),
        "considered": report.get("considered", len(all_briefs)),
        "filtered": filtered,
    }


# #2565: every /api/v1/timeline item and entry says who wrote its title, so a
# client can tell the customer's verbatim calendar title (never rewritten,
# decision 2026-10-01) from text Ostler composed. Entries also carry
# title_verbatim, true only for the calendar source.
TIMELINE_SOURCE_CALENDAR = "calendar"
TIMELINE_SOURCE_OSTLER = "ostler"
TIMELINE_SOURCE_UNKNOWN = "unknown"


def _timeline_from_graph(past_days=730, limit=200, start=None, end=None,
                         ascending=False, outbound=False, destination=None):
    """Historic timeline rows from the People Graph - one entry PER MEETING.

    The Timeline is mainly a HISTORIC view, so its primary source is the graph
    (pwg:Meeting nodes ingested from the user's calendar history at install),
    NOT the live calendar API - that only looks forward and is usually
    unconfigured on a fresh customer box. One row per meeting (collapsing
    attendees with GROUP_CONCAT) - the old per-person path emitted the same
    meeting once per attendee, which was the #663 double-entry bug.

    Returns ``(rows, error)`` - newest first. ``error`` is a string when the
    graph query failed (so the caller can surface a degraded marker), else None.

    Every call is gated for ``destination`` (Archie 2026-11-17: the Timeline
    obeys the request's destination; undeclared = ``unknown``). ``outbound``
    is accepted for old callers and no longer changes anything. Same rule as
    the brief readers: each meeting's own level and EACH attendee's are read
    pairwise, and any pair the table withholds hides the meeting. owner_local
    sees every meeting; one with an L3, untagged or legacy level is labelled.
    """
    outbound = True   # the gate is unconditional; see the docstring
    from datetime import datetime, timedelta, timezone
    cutoff = (datetime.now(timezone.utc)
              - timedelta(days=max(1, past_days))).strftime("%Y-%m-%d")
    level_select = ''
    if outbound:
        level_select = (
            ' (GROUP_CONCAT(DISTINCT STR(?mpriv); SEPARATOR="|") AS ?mlevels) '
            '(GROUP_CONCAT(DISTINCT COALESCE(STR(?apriv), "none"); '
            'SEPARATOR="|") AS ?alevels)'
        )

        # level_where is spliced into the outer .format() below, so the helper
        # SQL is brace-escaped here; the literal braces stay as they were.
        def _esc(t):
            return t.replace('{', '{{').replace('}', '}}')
    try:
        page_rows = _sparql_select(
            ('PREFIX pwg: <{ns}>\n'
            'SELECT ?m ?date WHERE {{\n'
            '  ?m a pwg:Meeting ; pwg:meetingDate ?date .\n'
            '  FILTER(?date >= "{cutoff}"){start_f}{end_f}\n'
            '}} ORDER BY {order}(?date) LIMIT {limit}').format(
                ns=PWG_NS, cutoff=cutoff, limit=max(1, limit),
                # Window bounds (#106c). `start` is EXCLUSIVE (the newest day
                # the client already holds), `end` is EXCLUSIVE (the oldest).
                # Both are validated YYYY-MM-DD by the handler, so they are
                # safe to interpolate.
                start_f=(' FILTER(SUBSTR(STR(?date), 1, 10) > "{}")'.format(start)
                         if start else ''),
                end_f=(' FILTER(SUBSTR(STR(?date), 1, 10) < "{}")'.format(end)
                       if end else ''),
                order='ASC' if ascending else 'DESC',
            )
        )
        meeting_ids = list(dict.fromkeys(
            r.get('m', '') for r in page_rows if r.get('m')))
        if not meeting_ids:
            return [], None

        def _values(var, iris):
            for iri in iris:
                if any(c in iri for c in '<>"{}| \n\r\t'):
                    raise ValueError('unsafe timeline subject IRI')
            return 'VALUES ?{} {{ {} }}'.format(
                var, ' '.join('<{}>'.format(iri) for iri in iris))

        meeting_values = _values('m', meeting_ids)
        attendee_rows = _sparql_select(
            ('PREFIX pwg: <{ns}>\n'
             'SELECT ?m ?pa WHERE {{ {meeting_values}\n'
             '  ?m pwg:meetingAttendee ?pa .\n'
             '}}').format(ns=PWG_NS, meeting_values=meeting_values)
        )
        attendee_ids = list(dict.fromkeys(
            r.get('pa', '') for r in attendee_rows if r.get('pa')))
        level_where = ''
        if outbound:
            level_where = (
                '  ' + _esc(_pr.optional_level(
                    'm', 'mpriv', subjects=meeting_ids)) + '\n'
                '  OPTIONAL {{ ?m pwg:meetingAttendee ?pa . '
                + _esc(_pr.optional_level(
                    'pa', 'apriv', subjects=attendee_ids)) + ' }}\n'
            )
        rows = _sparql_select(
            ('PREFIX pwg: <{ns}>\n'
            'SELECT ?m ?date (SAMPLE(?summary) AS ?summary) '
            '(SAMPLE(?location) AS ?location) (SAMPLE(?allDay) AS ?allDay) '
            '(GROUP_CONCAT(DISTINCT ?name; SEPARATOR="|") AS ?attendees)'
            + level_select + '\n'
            'WHERE {{\n'
            '  {meeting_values}\n'
            '  ?m pwg:meetingDate ?date .\n'
            '  OPTIONAL {{ ?m pwg:meetingAttendee ?p . ?p pwg:displayName ?name }}\n'
            '  OPTIONAL {{ ?m pwg:meetingSummary ?summary }}\n'
            '  OPTIONAL {{ ?m pwg:meetingLocation ?location }}\n'
            '  OPTIONAL {{ ?m pwg:meetingAllDay ?allDay }}\n'
            + level_where +
            '}} GROUP BY ?m ?date ORDER BY {order}(?date)').format(
                ns=PWG_NS, meeting_values=meeting_values,
                order='ASC' if ascending else 'DESC',
            )
        )
    except Exception as exc:
        return [], str(exc)

    if outbound:
        def _lv(raw):
            vals = [v for v in (raw or "").split("|")]
            return [None if v in ("", "none") else v for v in vals] or [None]
        def _pairs(r):
            return [({"privacy_level": m}, a) for m in _lv(r.get("mlevels"))
                    for a in _lv(r.get("alevels"))]
        rows = [dict(r, _label=any(_pr.label_for(rec, own, destination)
                                   for rec, own in _pairs(r)))
                for r in rows
                if not any(_pr.outbound_hidden(rec, owner_level=own, destination=destination)
                           for rec, own in _pairs(r))]

    out = []
    for r in rows:
        attendees_raw = r.get("attendees", "") or ""
        participants = [a for a in attendees_raw.split("|")
                        if a and not _is_nameless_name(a)]
        out.append({
            # A graph Meeting with nobody attending is not a meeting: it is an
            # all-day entry, a reminder, a holiday or an expiry date the
            # calendar carried. Labelling those "meeting" put a MEETING chip
            # on every Timeline row (#106c, Andy's walk 2026-09-28).
            "kind": "meeting" if participants else "event",
            "date": (r.get("date") or "")[:10],
            # The full start and the calendar's all-day flag (I22): the
            # date alone made every past meeting "All day" in the app.
            "start": r.get("date") or "",
            "all_day": _graph_all_day(r.get("allDay")),
            "summary": r.get("summary", ""),
            "participants": participants,
            "location": r.get("location", ""),
            # #2565: pwg:meetingSummary is written verbatim from the calendar
            # event title by both writers (meeting_syncer/syncer.py and
            # ostler_fda/pwg_ingest.py ingest_calendar); nothing else writes it.
            "source": TIMELINE_SOURCE_CALENDAR,
            **({"privacy_label": "private"} if r.get("_label") else {}),
        })
    return out, None


def _timeline_conversations(past_days=730, limit=200, start=None, end=None,
                            outbound=False, destination=None):
    """Historic conversation rows for the Timeline, from Qdrant.

    Meetings live in Oxigraph as pwg:Meeting nodes; CONVERSATIONS do not. They
    live in the Qdrant `conversations` collection written by the conversation
    pipeline, and nothing in Oxigraph carries a datable per-conversation node.

    Without this leg the Timeline is meetings and nothing else. On the
    v1.0.15 walk that meant 200 of 200 rows had kind "meeting" on a box
    holding 337 conversations -- the endpoint looked healthy and full while
    silently representing one source out of several. A Timeline that shows
    only the calendar is a calendar.

    Returns ``(rows, error)`` -- ``error`` is a string when the collection was
    reachable but the read failed, so the caller can degrade visibly. A 404
    (collection absent, e.g. no conversation sources granted) is the
    empty-by-design path and returns ``([], None)``: nothing to show is not a
    fault, and must not paint an error on a healthy install.
    """
    from datetime import datetime, timedelta, timezone
    cutoff = (datetime.now(timezone.utc)
              - timedelta(days=max(1, past_days))).strftime("%Y-%m-%d")
    rows, points, next_offset = [], [], None
    page = 256
    try:
        # Read the WHOLE collection, then date-filter and sort (walk #27,
        # shape S5). This used to stop once it held limit*4 points in
        # point-id order, so a small `limit` dated the Timeline from an
        # arbitrary slice of conversations. The page count is a runaway
        # guard only (256 x 400 = 102,400 conversations).
        for _page in range(400):
            body = {
                "limit": page,
                "with_payload": True,
                "with_vector": False,
            }
            if next_offset is not None:
                body["offset"] = next_offset
            req = urllib.request.Request(
                QDRANT_URL.rstrip("/") + "/collections/conversations/points/scroll",
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
            )
            with _store_urlopen(req, timeout=10) as resp:
                result = json.loads(resp.read()).get("result", {}) or {}
            batch = result.get("points", []) or []
            points.extend(batch)
            next_offset = result.get("next_page_offset")
            if not batch or not next_offset:
                break
    except Exception as exc:
        if getattr(exc, "code", None) == 404:
            return [], None
        return [], str(exc)

    for p in points:
        payload = p.get("payload") or {}
        # The conversation pipeline has shipped several date field names over
        # time (CM047/CM048 schema alignment). Accept any of them rather than
        # dropping a whole source on a field rename -- a missing date is the
        # only disqualifier, since the Timeline is ordered by it.
        # EVENT dates only. created_at / ingested_at are when the row was
        # written, so a historic import was dated by its import day (Andy's
        # device walk, 2026-10-10). No event date: the row is dropped.
        raw_date = ""
        for key in ("occurred_at", "date", "timestamp", "started_at"):
            val = payload.get(key)
            if val:
                raw_date = str(val)
                break
        date = raw_date[:10]
        if not date or date < cutoff:
            continue
        if (start and date <= start) or (end and date >= end):
            continue
        # The payload's own level, for the request's destination, always
        # (undeclared = unknown). owner_local sees L3/untagged labelled.
        if _pr.outbound_hidden(payload, destination=destination):
            continue
        counterpart = (payload.get("contact_name")
                       or payload.get("wing")
                       or payload.get("participant")
                       or "")
        participants = [counterpart] if counterpart and not _is_nameless_name(
            counterpart) else []
        rows.append({
            "kind": "conversation",
            "date": date,
            # Deliberately NOT the message body. The Timeline is a
            # what-happened-when view; conversation content is L2+ and has its
            # own privacy-gated surfaces. A channel + counterpart is enough to
            # place the event without publishing what was said.
            # Channel AND counterpart, never the bare channel: a row that
            # says only "whatsapp" told the customer nothing (#106c).
            "summary": _conversation_title(payload.get("channel"),
                                           participants),
            "participants": participants,
            # #2565: this title is composed by Ostler (_conversation_title).
            "source": TIMELINE_SOURCE_OSTLER,
            **_pr.label_for(payload, None, destination),
        })

    # Truncate from the side nearest the window edge the client asked for:
    # a forward page (start given) keeps the EARLIEST rows after `start`.
    rows.sort(key=lambda r: r["date"], reverse=not (start and not end))
    rows = rows[:max(1, limit)]
    rows.sort(key=lambda r: r["date"], reverse=True)
    return rows, None


_CHANNEL_LABELS = {
    "whatsapp": "WhatsApp", "imessage": "iMessage", "im": "iMessage",
    "sms": "Text message", "email": "Email", "mail": "Email",
    "call": "Call", "phone": "Call", "slack": "Slack", "telegram": "Telegram",
    "signal": "Signal", "spoken": "Conversation",
}


def _conversation_title(channel, participants):
    """Human title for a conversation row: channel plus who it was with."""
    raw = (channel or "").strip()
    label = _CHANNEL_LABELS.get(raw.lower(), raw[:1].upper() + raw[1:] if raw
                                else "Conversation")
    if participants:
        return "{} with {}".format(label, participants[0])
    return "{} conversation".format(label)


def _timeline_photos(past_days=730, limit=200, destination=None):
    """Aggregated Photos rows for the Timeline: one row per (day, place).

    Source: the per-photo ``pwg:PhotoEvent`` nodes that
    ``vendor/ostler_fda/pwg_ingest.py`` ``ingest_photo_events`` writes from the
    Photos extract (``photos_events.json``). One node per photo, so the rows
    are aggregated here, never per photo: "Photos: 23 photos at <place>" for a
    place, "Photos: 23 photos on <date>" for a day with no place label.

    Privacy is fail-closed, as everywhere else (``pwg_privacy.is_l3``): a photo
    whose ``pwg:privacyLevel`` is L3, unparseable, or missing is not counted.
    Applied on the on-box Timeline and the outbound path alike, so no photo
    row is ever a surprise to either. Photos carry no names here; face
    attendees are never read.

    Read-only. Nothing here notifies, reminds or writes to the graph.

    Returns ``(rows, error)``, newest day first. ``error`` is a string when the
    graph query failed, else None.
    """
    from datetime import datetime, timedelta, timezone
    cutoff = (datetime.now(timezone.utc)
              - timedelta(days=max(1, past_days))).strftime("%Y-%m-%d")
    try:
        bindings = _sparql_select(
            'PREFIX pwg: <{ns}>\n'
            'SELECT ?photo ?date ?place ?priv WHERE {{\n'
            '  ?photo a pwg:PhotoEvent ; pwg:photoDate ?date .\n'
            '  OPTIONAL {{ ?photo pwg:photoPlace ?place }}\n'
            '  {pf_photo}\n'
            '  FILTER(STR(?date) >= "{cutoff}")\n'
            '}}'.format(ns=PWG_NS, cutoff=cutoff,
                        pf_photo=_pr.optional_level("photo", "priv"))
        )
    except Exception as exc:
        return [], str(exc)

    # One photo may carry several bindings (OPTIONAL fan-out). A photo is
    # hidden if ANY of its levels is L3 or none parses.
    photos = {}
    for b in bindings:
        ph = photos.setdefault(b.get("photo", ""), {
            "date": "", "place": "", "levels": []})
        raw_date = (b.get("date") or "")[:10]
        if raw_date and not ph["date"]:
            ph["date"] = raw_date
        if b.get("place") and not ph["place"]:
            ph["place"] = b["place"].strip()
        ph["levels"].append(b.get("priv"))

    groups = {}
    for ph in photos.values():
        if not ph["date"] or not ph["levels"]:
            continue
        if any(_pr.outbound_hidden(lvl, destination=destination) for lvl in ph["levels"]):
            continue
        key = (ph["date"], ph["place"])
        g = groups.setdefault(key, {"count": 0, "levels": set()})
        g["count"] += 1
        for lvl in ph["levels"]:
            parsed = _pr.level_of(lvl)
            if parsed:
                g["levels"].add(parsed)

    out = []
    for (day, place), g in groups.items():
        n = g["count"]
        noun = "photo" if n == 1 else "photos"
        if place:
            summary = "Photos: %d %s at %s" % (n, noun, place)
        else:
            summary = "Photos: %d %s on %s" % (n, noun, day)
        out.append({
            "kind": "photos",
            "date": day,
            "summary": summary,
            "location": place,
            "count": n,
            "privacy_level": max(g["levels"]) if g["levels"] else "L2",
        })
    out.sort(key=lambda r: (r["date"], r["location"]), reverse=True)
    if limit:
        out = out[:limit]
    return out, None




_TIMELINE_SENTINEL_SOURCE = {
    "calendar_error": "calendar",
    "meeting_error": "meetings",
    "conversation_error": "conversations",
    "photos_error": "photos",
}
_TIMELINE_DEGRADED_COPY = {
    "meetings": "Meetings could not be loaded just now, so they are missing from this list.",
    "conversations": "Conversations could not be loaded just now, so they are missing from this list.",
    "photos": "Photos could not be loaded just now, so they are missing from this list.",
    "calendar": "Calendar events could not be loaded just now.",
}


def _cap_interleaved(items, limit, newest_first=True):
    """Rows capped at ``limit``, round-robin across sources (CB136).

    With a plain sort-then-slice, one large source (a photo day per day for years)
    fills the whole cap and meetings or conversations never appear. Each source keeps
    its own order; the sources take turns until the cap is full. ``newest_first``
    False gives the ascending order a forward page needs.
    """
    ordered = sorted(items, key=lambda i: i.get("date") or "", reverse=newest_first)
    if not limit:
        return ordered
    buckets = {}
    order = []
    for it in ordered:
        fam = it.get("kind") or "other"
        if fam not in buckets:
            buckets[fam] = []
            order.append(fam)
        buckets[fam].append(it)
    out = []
    while len(out) < limit and any(buckets.values()):
        for fam in order:
            if buckets[fam] and len(out) < limit:
                out.append(buckets[fam].pop(0))
    out.sort(key=lambda i: i.get("date") or "", reverse=newest_first)
    return out


def api_timeline(days=7, past_days=730, limit=200, before=None, after=None,
                 outbound=False, destination=None):
    """Mainly-historic life timeline: past meetings/events + a short forward look.

    The Timeline is a HISTORIC view first. Its backbone is the People Graph
    (meeting/event nodes ingested from the user's calendar history at install),
    queried back ``past_days`` days (default ~2 years) - NOT the live calendar
    API, which only looks forward and is usually unconfigured on a fresh box.
    The live calendar is still queried for the next ``days`` days as a
    best-effort "upcoming" strip where it is configured.

    Output shape: {items: [{kind, date, summary, participants?, location?}],
                   entries: [...CM031 shape...], days, past_days, limit, count}
    Rows are newest-first and capped at ``limit``.

    Every source is gated for the request's ``destination`` (Archie
    2026-11-17; undeclared = ``unknown``, the strictest row). ``outbound`` is
    accepted for old callers (``?outbound=1``) and no longer changes anything.
    The live-calendar strip carries no level, so it is canonical L3: shown
    to owner_local only, labelled "private", and omitted everywhere else.
    """
    items = []
    cal_ok = pwg_privacy.may_leave(pwg_privacy.ABSENT, destination) in pwg_privacy.SERVING_VERDICTS

    # Future: calendar events (omitted outbound: no level to clear them by)
    try:
        cal_events = []
        try:
            if cal_ok:
                result = subprocess.run(
                    [ICAL_SCRIPT, str(days)],
                    capture_output=True, text=True, timeout=30,
                )
                cal_events.extend(parse_ical_output(result.stdout))
        except Exception:
            pass
        try:
            if cal_ok:
                cal_events.extend(query_google_calendar(days))
        except Exception:
            pass
        for e in cal_events:
            # Skip personal-admin all-day, attendee-less entries (holidays,
            # deliveries, reminders) so "This Week" shows meetings only. See #v152.
            if _is_personal_admin_event(e):
                continue
            items.append({
                "kind": "calendar",
                "date": e.get("start", ""),
                "all_day": e.get("all_day"),
                "summary": e.get("summary", ""),
                "location": e.get("location", ""),
                "attendees": e.get("attendees", []),
                # #2565: the customer's own calendar title, never rewritten.
                "source": TIMELINE_SOURCE_CALENDAR,
                "privacy_label": "private",  # untagged: owner_local only
            })
    except Exception as exc:
        items.append({"kind": "calendar_error", "error": str(exc),
                      "source": TIMELINE_SOURCE_OSTLER})

    # Past (the main event): historic meetings/events from the graph, one row
    # per meeting, back `past_days` days. This is what makes the Timeline a
    # historic view rather than a 7-day-forward calendar peek.
    # WINDOW (#106c). The Timeline opens on TODAY. Before this, graph
    # meetings had no upper bound and were sorted newest-first, so a year of
    # future all-day entries filled the 200-row cap and the list ended part
    # way through today with no history reachable at all.
    #   no params   -> everything up to today + `days`, newest first (the page
    #                  the client opens on, with today near the top)
    #   before=D    -> an OLDER page: rows strictly before D
    #   after=D     -> a LATER page: the earliest rows strictly after D
    from datetime import date as _date, timedelta as _td
    forward = bool(after) and not before
    window_start = after or None
    window_end = before or None
    if not before and not after:
        window_end = (_date.today() + _td(days=max(0, days) + 1)).isoformat()
    past_rows, past_err = _timeline_from_graph(
        past_days=past_days, limit=limit, start=window_start, end=window_end,
        ascending=forward, outbound=outbound, destination=destination)
    if past_err is not None:
        items.append({"kind": "meeting_error", "error": past_err,
                      "source": TIMELINE_SOURCE_OSTLER})
    else:
        items.extend(past_rows)

    # Conversations. A SECOND source, from Qdrant rather than the graph -- see
    # _timeline_conversations. Without it the Timeline is a calendar wearing a
    # different name: the v1.0.15 walk found 200/200 rows of kind "meeting" on
    # a box that also held 337 conversations.
    #
    # Failure here is reported, never fatal: a broken conversation store must
    # degrade this section, not empty the whole Timeline of its meetings.
    conv_rows, conv_err = _timeline_conversations(
        past_days=past_days, limit=limit, start=window_start, end=window_end,
        outbound=outbound, destination=destination)
    if conv_err is not None:
        items.append({"kind": "conversation_error", "error": conv_err,
                      "source": TIMELINE_SOURCE_OSTLER})
    else:
        items.extend(conv_rows)

    # Photos: aggregated per day and place from the PhotoEvent graph
    # (_timeline_photos). A failure is reported, never fatal.
    photo_rows, photo_err = _timeline_photos(past_days=past_days, limit=limit,
                                             destination=destination)
    # The same window as the graph rows: a page never carries photo days
    # outside its bounds (before/after are exclusive, as for meetings).
    if photo_err is None:
        photo_rows = [r for r in photo_rows
                      if (not window_start or (r.get("date") or "") > window_start)
                      and (not window_end or (r.get("date") or "") < window_end)]
    if photo_err is None:
        items.extend(photo_rows)
    # A photos failure is a STATUS, not a row: a row with no day would sort
    # first on every page and is not a timeline item. It is returned as
    # "photos_error" on the response, beside the items.

    # Newest first (it is mainly a historic timeline), then cap.
    # The live-calendar strip only belongs on the opening page; a paged
    # request must not re-emit it (duplicates) or leak outside its window.
    if before or after:
        items = [i for i in items if i.get("kind") != "calendar"]
    # CB136: a source that failed is a NAMED degraded state, never silently
    # dropped (its sentinel has no date, so the cap used to be able to drop it).
    # The cap is per source, round-robin, so one large source (photo days) cannot
    # starve meetings and conversations. Forward pages keep ascending order.
    # The error sentinels stay in items with their source (CM051 #2565: every item
    # names its source; tests/test_timeline_entries_carry_source.py), and are exempt
    # from the cap, so a failed source is never cut from the response.
    sentinel_rows = [it for it in items if it.get("kind") in _TIMELINE_SENTINEL_SOURCE]
    degraded = [{"source": _TIMELINE_SENTINEL_SOURCE[it["kind"]],
                 "reason": str(it.get("error") or "")[:200]} for it in sentinel_rows]
    kept = [it for it in items if it.get("kind") not in _TIMELINE_SENTINEL_SOURCE]
    items = _cap_interleaved(kept, limit, newest_first=not forward) + sentinel_rows
    items.sort(key=lambda i: i.get("date") or "", reverse=True)

    # CM031 PWG Companion decodes `entries: [{type, timestamp, title,
    # subtitle, attendees}]`. Map our `items: [{kind, date, summary,
    # location, attendees, participants}]` shape into that vocabulary
    # alongside the legacy field so both clients work. `timestamp` is
    # emitted as ISO-8601 where we can parse the existing date string.
    entries = []
    for it in items:
        kind = it.get("kind") or ""
        if kind in ("calendar_error", "meeting_error", "conversation_error", "photos_error"):
            # Surface but skip – CM031 does not render error sentinels.
            continue
        # Carry the row's real kind (#106c). This used to collapse every
        # non-meeting kind to "calendar", which the Hub maps to MEETING.
        if kind == "calendar":
            entry_type = "meeting" if it.get("attendees") else "event"
        elif kind == "conversation":
            entry_type = "message"
        else:
            entry_type = kind or "event"
        raw_date = it.get("date") or ""
        if kind == "photos":
            # A photo group is a DAY, not a moment: it keeps its date and says
            # All day, as the #251 contract fixture requires (the timeline row
            # time parser would stamp it with a clock time).
            timestamp, all_day = raw_date, True
        else:
            timestamp, all_day = _timeline_row_time(
                it.get("start") or raw_date, it.get("all_day"))
        if not timestamp:
            # No readable event date: never shown, and never as "today".
            continue
        # Attendee names come in two shapes:
        #   calendar items: list-of-dicts {name?, email?, role?}
        #   meeting items: a `participants` list-of-strings
        attendee_names = []
        if isinstance(it.get("participants"), list):
            attendee_names = [str(p) for p in it["participants"] if p]
        elif isinstance(it.get("attendees"), list):
            for a in it["attendees"]:
                if isinstance(a, dict):
                    nm = a.get("name") or a.get("email") or ""
                    if nm:
                        attendee_names.append(nm)
                elif isinstance(a, str):
                    attendee_names.append(a)
        # #2565: who wrote the title. An item with no source is reported as
        # "unknown", never guessed into either bucket, and never verbatim.
        source = it.get("source") or TIMELINE_SOURCE_UNKNOWN
        entries.append({
            "type": entry_type,
            "timestamp": timestamp,
            # A date with no time of its own: the app says "All day".
            "all_day": all_day,
            "title": it.get("summary") or "",
            "subtitle": it.get("location") or "",
            "attendees": attendee_names,
            "source": source,
            "title_verbatim": source == TIMELINE_SOURCE_CALENDAR,
        })

    # CB136: a named degraded state per failed source, beside the events. Notices
    # are not entries: an entry is an event with a source (test_timeline_entries_carry_source).
    degraded_notices = [{"source": d["source"],
                         "title": _TIMELINE_DEGRADED_COPY.get(d["source"], "Part of the timeline is unavailable right now")}
                        for d in degraded]

    return {
        "items": items,
        "degraded": degraded_notices,
        "photos_error": photo_err,
        "entries": entries,
        "days": days,
        "past_days": past_days,
        "before": before,
        "after": after,
        "limit": limit,
        "count": len(items),
    }


# ── Health x life-context convergence (#680) ─────────────────────────
# Apple Health daily summaries (from the CM031 companion) land in the
# graph as one HealthObservation per day, keyed by date so they JOIN the
# context already keyed by date (pwg:Meeting.meetingDate etc). Design
# contract: help, not score – store raw aggregates only, never derived
# "scores", rings, or goals. Health is L3 (private) by default.

_HEALTH_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Map the iOS HealthFields payload keys -> (graph predicate, kind).
# kind: "int" | "float" -> typed numeric literal; "str" -> escaped string.
_HEALTH_FIELDS = (
    ("steps",              "steps",            "int"),
    ("distance_metres",    "distanceMetres",   "float"),
    ("active_energy_kcal", "activeEnergyKcal", "float"),
    ("resting_heart_rate", "restingHeartRate", "float"),
    ("sleep_hours",        "sleepHours",       "float"),
    ("workout_minutes",    "workoutMinutes",   "float"),
    ("workout_types",      "workoutTypes",     "str"),
)


def _sparql_str_literal(value):
    """Escape a Python str as a quoted SPARQL string literal."""
    s = str(value)
    s = (s.replace("\\", "\\\\")
          .replace('"', '\\"')
          .replace("\n", "\\n")
          .replace("\r", "\\r")
          .replace("\t", "\\t"))
    return '"{}"'.format(s)


def _write_health_observation(fields):
    """Write one day's Apple Health summary into the graph (idempotent).

    `fields` is the iOS HealthFields payload (snake_case keys). Keyed by
    date so a re-POST of the same day overwrites it cleanly (HealthKit
    revises late-arriving samples, e.g. sleep). Returns True on write,
    False if there is no usable date. Raises on a graph failure so the
    caller can record it as degraded.
    """
    date = str(fields.get("date") or "").strip()[:10]
    if not _HEALTH_DATE_RE.match(date):
        return False

    subject = "{ns}health_obs_{date}".format(ns=PWG_NS, date=date)
    triples = [
        "<{s}> a pwg:HealthObservation .".format(s=subject),
        '<{s}> pwg:observationDate "{d}" .'.format(s=subject, d=date),
    ]
    for src_key, predicate, kind in _HEALTH_FIELDS:
        value = fields.get(src_key)
        if value is None:
            continue
        if kind == "int":
            try:
                lit = str(int(value))
            except (TypeError, ValueError):
                continue
        elif kind == "float":
            try:
                lit = repr(float(value))
            except (TypeError, ValueError):
                continue
        else:  # str
            text = str(value).strip()
            if not text:
                continue
            lit = _sparql_str_literal(text)
        triples.append(
            "<{s}> pwg:{p} {v} .".format(s=subject, p=predicate, v=lit)
        )

    level = str(fields.get("privacy_level") or "L3").strip() or "L3"
    triples.append('<{s}> pwg:privacyLevel {v} .'.format(
        s=subject, v=_sparql_str_literal(level)))
    triples.append('<{s}> pwg:source "ios" .'.format(s=subject))

    sparql = (
        "PREFIX pwg: <{ns}>\n"
        "DELETE {{ <{s}> ?p ?o }} WHERE {{ <{s}> ?p ?o }};\n"
        "INSERT DATA {{\n{body}\n}}"
    ).format(ns=PWG_NS, s=subject, body="\n".join(triples))
    _sparql_update(sparql)
    return True


# Read keys -> the JSON shape the iOS app / assistant consume. Graph
# predicates are camelCase; the API surface is snake_case (matches the
# rest of the iOS-facing surface).
_HEALTH_READ_FIELDS = (
    ("steps",            "steps",            int),
    ("distanceMetres",   "distance_metres",  float),
    ("activeEnergyKcal", "active_energy_kcal", float),
    ("restingHeartRate", "resting_heart_rate", float),
    ("sleepHours",       "sleep_hours",      float),
    ("workoutMinutes",   "workout_minutes",  float),
    ("workoutTypes",     "workout_types",    str),
)


def api_health_day(date):
    """Join a day's physiology with that day's life-context (#680).

    Returns the HealthObservation for `date` (physiology) alongside the
    meetings already in the graph for that date (context), so the
    assistant can explain the *why* behind the numbers – never a score.
    """
    date = str(date or "").strip()[:10]
    if not _HEALTH_DATE_RE.match(date):
        return {"error": "date must be YYYY-MM-DD"}, 400

    subject = "{ns}health_obs_{date}".format(ns=PWG_NS, date=date)
    physiology = {}
    try:
        rows = _sparql_select(
            "PREFIX pwg: <{ns}>\n"
            "SELECT ?p ?o WHERE {{ <{s}> ?p ?o }}".format(ns=PWG_NS, s=subject)
        )
    except Exception as exc:
        return {"date": date, "physiology": {}, "context": {"meetings": []},
                "has_data": False, "degraded": True, "reason": str(exc),
                "error": str(exc)}, 200

    by_pred = {r["p"].rsplit("#", 1)[-1]: r["o"] for r in rows if r.get("p")}
    for graph_key, api_key, caster in _HEALTH_READ_FIELDS:
        if graph_key in by_pred:
            try:
                physiology[api_key] = caster(by_pred[graph_key])
            except (TypeError, ValueError):
                physiology[api_key] = by_pred[graph_key]

    meetings = []
    try:
        mrows = _sparql_select(
            "PREFIX pwg: <{ns}>\n"
            "SELECT ?summary ?date ?location WHERE {{\n"
            "  ?m a pwg:Meeting ; pwg:meetingDate ?date .\n"
            "  OPTIONAL {{ ?m pwg:meetingSummary ?summary }}\n"
            "  OPTIONAL {{ ?m pwg:meetingLocation ?location }}\n"
            '  FILTER(STRSTARTS(STR(?date), "{date}"))\n'
            "}} ORDER BY ?date".format(ns=PWG_NS, date=date)
        )
        for r in mrows:
            meetings.append({
                "summary": r.get("summary", ""),
                "date": (r.get("date") or "")[:10],
                "location": r.get("location", ""),
            })
    except Exception:
        # Context is best-effort; physiology alone is still useful.
        pass

    return {
        "date": date,
        "physiology": physiology,
        "context": {"meetings": meetings},
        "has_data": bool(physiology),
    }, 200


def api_contacts_diff():
    """Tidy Contacts report: the contact-hygiene findings a Doctor UI renders.

    READ-ONLY. Wraps ``identity_resolver.tidy.TidyEngine.build_report()``, which
    reuses the existing identity resolver for duplicate detection and layers the
    low-quality (bare-handle) and incomplete (recoverable-field) passes on top.
    It writes NOTHING to the graph - every proposed merge / enrich is surfaced
    for an explicit, per-item user action via the separate apply path. This
    endpoint is the "diff" the user reviews before accepting anything.

    Returns ``TidyReport.to_dict()``:
        {schema_version, total_persons, counts, items: [TidyItem, ...]}
    On any failure (engine unavailable, Oxigraph down) it returns the degraded
    contract used across this server rather than raising, so the Doctor tab can
    render an honest "couldn't build the report" state instead of a 500.
    """
    try:
        # identity_resolver ships alongside contact_syncer under the import
        # pipeline, so it needs the SAME dual-layout resolution: dev repo root
        # (sibling of assistant_api/) OR the shipping ${OSTLER_DIR}/import-
        # pipeline/ (install.sh: `cp -R identity_resolver "$PIPELINE_DIR/"`).
        # Without the shipping root this import raises ModuleNotFoundError on a
        # real Hub and the Doctor tidy report silently degrades. See
        # _pipeline_import_roots().
        _ensure_pipeline_on_path()
        from identity_resolver.tidy import TidyEngine
    except Exception as exc:
        return {
            "schema_version": 1,
            "total_persons": 0,
            "counts": {},
            "items": [],
            "degraded": True,
            "reason": f"tidy engine unavailable: {exc}",
        }

    return _contacts_diff_cached(TidyEngine)


# ── Tidy report: built in the background, served from a cache (CM051 F18) ──
#
# Measured on a 6,700-person graph: the duplicate scan is O(n^2) over names
# (~22M pairs) and does not finish inside the Doctor proxy's 30s upstream
# timeout, so GET /api/v1/contacts/diff came back 502 at 30.04s and the
# customer's "Tidy your contacts" tab errored. In-process on a synthetic
# 6,700-person fixture build_report took 60.8s and stopped on its own 60s
# budget with a PARTIAL report. Raising the proxy timeout to minutes would
# just make the customer stare at a spinner, so the request path never builds
# the report any more: a background thread does, and the request returns the
# last finished report with its "as_of" time at once. With no report yet it
# returns at once with degraded=True, preparing=True and a reason the Doctor
# tab already renders. A stale report is served while a fresh one builds.
# Off the request path the scan gets a larger budget, so it completes instead
# of truncating.
_CONTACTS_DIFF_TTL_SECONDS = float(os.environ.get("OSTLER_CONTACTS_DIFF_TTL_SECONDS", "600"))
_CONTACTS_DIFF_BUILD_BUDGET_SECONDS = float(
    os.environ.get("OSTLER_CONTACTS_DIFF_BUILD_BUDGET_SECONDS", "900"))
_contacts_diff_lock = threading.Lock()
_contacts_diff_state = {"report": None, "as_of": 0.0, "building": False,
                        "last_error": "", "started": 0.0}


def _contacts_diff_build(engine_cls) -> None:
    engine = None
    try:
        engine = engine_cls(
            oxigraph_url=OXIGRAPH_URL, qdrant_url=QDRANT_URL,
            config={"fuzzy_match_max_seconds": _CONTACTS_DIFF_BUILD_BUDGET_SECONDS},
        )
        report = engine.build_report().to_dict()
        with _contacts_diff_lock:
            _contacts_diff_state.update(report=report, as_of=time.time(),
                                        last_error="")
    except Exception as exc:
        with _contacts_diff_lock:
            _contacts_diff_state["last_error"] = str(exc)[:200]
    finally:
        with _contacts_diff_lock:
            _contacts_diff_state["building"] = False
        if engine is not None:
            try:
                engine.close()
            except Exception:
                pass


def _contacts_diff_kick(engine_cls) -> None:
    """Start a background build unless one is running. Caller holds the lock."""
    if _contacts_diff_state["building"]:
        return
    _contacts_diff_state["building"] = True
    _contacts_diff_state["started"] = time.time()
    threading.Thread(target=_contacts_diff_build, args=(engine_cls,),
                     name="contacts-diff-build", daemon=True).start()


def _contacts_diff_cached(engine_cls) -> dict:
    now = time.time()
    with _contacts_diff_lock:
        report = _contacts_diff_state["report"]
        age = now - _contacts_diff_state["as_of"]
        if report is None or age > _CONTACTS_DIFF_TTL_SECONDS:
            _contacts_diff_kick(engine_cls)
        building = _contacts_diff_state["building"]
        last_error = _contacts_diff_state["last_error"]
        as_of = _contacts_diff_state["as_of"]
    if report is None:
        reason = ("Still preparing your contacts report. Check back in a minute."
                  if not last_error else f"Could not build the report: {last_error}")
        return {"schema_version": 1, "total_persons": 0, "counts": {},
                "items": [], "degraded": True, "preparing": not last_error or building,
                "reason": reason}
    out = dict(report)
    out["as_of"] = datetime.fromtimestamp(as_of, tz=timezone.utc).isoformat(timespec="seconds")
    out["refreshing"] = building
    return out


def _quarantine_quick_note(entry, reason):
    """Park a malformed quick note with a reason; never drop it silently.
    The raw point is kept (the owner's own words) in a 0600 file."""
    import time
    import uuid
    qdir = os.path.join(INGEST_DIR, "quarantine")
    os.makedirs(qdir, exist_ok=True)
    path = os.path.join(qdir, "quick-note-%d-%s.json" % (int(time.time()), uuid.uuid4().hex[:8]))
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"reason": reason, "point": entry}, fh, default=str)
    print("[ingest/ios] quick note quarantined: %s" % reason, flush=True)
    return path


def _ingest_quick_notes(batch):
    """Feed iOS quick_note points into the Save-to-Knowledge drain
    (EnrichQueue, KIND_KNOWLEDGE) so they reach the knowledge store.

    Level: the owner's own note, levelled like the Apple Notes importer
    (compartment 2, the floor; a declared L1 is raised, never lowered). A
    declared L3 is the writer-side short-circuit: not queued, so it never
    reaches Qdrant; it stays only in the ingest spool. An unreadable level
    fails closed to 3."""
    bn = _bn()
    out = {"seen": 0, "queued": 0, "withheld_l3": 0, "quarantined": 0}
    for entry in batch:
        fields = entry.get("payload") if isinstance(entry, dict) else None
        if not (isinstance(fields, dict) and fields.get("type") == "quick_note"):
            continue
        out["seen"] += 1
        try:
            pid = entry.get("id")
            text = fields.get("text")
            ts = fields.get("timestamp")
            reason = ""
            if not isinstance(pid, str) or not pid.strip():
                reason = "missing_id"
            elif not isinstance(text, str) or not text.strip():
                reason = "missing_text"
            elif not isinstance(ts, str) or not ts.strip():
                reason = "missing_timestamp"
            else:
                try:
                    datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
                except ValueError:
                    reason = "bad_timestamp"
            if reason:
                _quarantine_quick_note(entry, reason)
                out["quarantined"] += 1
                continue
            declared = bn.parse_level(fields.get("privacy_level"))
            level = 3 if declared is None and "privacy_level" in fields \
                else max(declared if declared is not None else 0,
                         bn.KNOWLEDGE_COMPARTMENT_LEVEL)
            if level >= 3:
                out["withheld_l3"] += 1
                continue
            text = text.strip()[:bn.QUICK_NOTE_TEXT_CAP_CHARS]
            tags = bn.clean_user_tags([fields.get("person_name"), fields.get("location_name")])
            ts = ts.strip()
            url = "ostler://quick-note/" + pid.strip()
            title = text.splitlines()[0][:80]
            ok = _enrich_queue().enqueue({
                "id": "qn-" + pid.strip(), "kind": bn.KIND_KNOWLEDGE,
                "source_kind": bn.QUICK_NOTE_SOURCE, "level": level,
                "url": url, "title": title, "text": "", "note": text,
                "timestamp": ts, "device": "ios", "user_tags": tags,
            })
            if ok:
                out["queued"] += 1
            else:
                _quarantine_quick_note(entry, "queue_refused")
                out["quarantined"] += 1
        except Exception as exc:  # noqa: BLE001 - one bad note never aborts the batch
            try:
                _quarantine_quick_note(entry, "error:" + type(exc).__name__)
            except Exception:
                pass
            out["quarantined"] += 1
    return out


def api_ingest_ios(payload):
    """Accept a batch from the CM031 iOS companion app.

    Two envelope shapes are accepted, normalised to one list:
      - {"points": [{"id", "payload": {"type", ...}}, ...]}  (the shape
        PWGUploadService actually sends: Qdrant-style points)
      - {"items":  [{"kind", "text", ...}, ...]}             (legacy)

    Every entry is spooled as a JSON line to INGEST_DIR for downstream
    enrichment – the API stays dumb. The ONE exception is health: a
    point whose payload.type == "health_daily_summary" is ALSO written
    straight into the graph as a per-day HealthObservation (#680), so
    the day's physiology becomes joinable with the day's life-context
    (meetings, calendar) already keyed by date. The graph write is
    best-effort: a graph failure never fails the ingest (the JSONL spool
    is the durable record).

    Rule 0.8 (PRODUCTISATION_CHECKLIST.md): this is NEW data arriving
    from the phone, so it pauses without Ostler Pro. Reads are untouched
    -- everything already spooled stays queryable on every endpoint.
    """
    paused = _subscription_paused("ios_ingest")
    if paused is not None:
        return paused

    import time
    import uuid

    if not isinstance(payload, dict):
        return {"error": "body must be a JSON object"}, 400

    # Accept the real iOS envelope ("points") or the legacy one ("items").
    batch = payload.get("points")
    if batch is None:
        batch = payload.get("items")
    if not isinstance(batch, list):
        return {"error": "body must contain a 'points' (or 'items') array"}, 400

    if len(batch) > 1000:
        return {"error": "too many items in one batch (max 1000)"}, 400

    # Route health points into the graph (idempotent per day). Best-effort:
    # collect failures but never abort the spool.
    health_written = 0
    health_errors = []
    for entry in batch:
        if not isinstance(entry, dict):
            continue
        fields = entry.get("payload")
        if not isinstance(fields, dict):
            continue
        if fields.get("type") != "health_daily_summary":
            continue
        try:
            if _write_health_observation(fields):
                health_written += 1
        except Exception as exc:  # noqa: BLE001 - never fail ingest on graph error
            health_errors.append(str(exc)[:120])

    qn = _ingest_quick_notes(batch)

    try:
        os.makedirs(INGEST_DIR, exist_ok=True)
        batch_id = str(uuid.uuid4())
        ts = int(time.time())
        path = os.path.join(INGEST_DIR, f"ios-{ts}-{batch_id[:8]}.jsonl")
        record = {
            "batch_id": batch_id,
            "received_at": ts,
            "source": "ios",
            "items": batch,
        }
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        result = {
            "ok": True,
            "batch_id": batch_id,
            "item_count": len(batch),
            # `accepted` mirrors `item_count` for the iOS UploadResult decoder
            # (F-10, 2026-05-27). Keep both keys for downstream compatibility.
            "accepted": len(batch),
            "path": path,
        }
        # 200 means spooled AND handed to the Knowledge drain (queued), not
        # yet searchable. Counts only; a quarantined note carries a reason
        # in INGEST_DIR/quarantine, never its text.
        if qn["seen"]:
            result["quick_notes"] = {k: qn[k] for k in
                                     ("queued", "withheld_l3", "quarantined")}
        if health_written:
            result["health_observations"] = health_written
        if health_errors:
            # Surface degraded graph writes without failing the request –
            # the spool succeeded, so the data is not lost.
            result["health_degraded"] = health_errors
        return result, 200
    except Exception as exc:
        return {"error": str(exc)}, 500


# ── Safari / Chrome browsing-extension ingest (HR015 #180) ──────────
#
# The browser extension POSTs each captured page to the Doctor proxy
# on :8089/api/safari/ingest; the Doctor validates the paired bearer
# against the ZeroClaw gateway's paired-token store, substitutes the
# per-install service token, and forwards to :8090 (this server). So
# by the time the request reaches THIS handler, the auth wall has
# already been enforced upstream.
#
# We embed the page (title + host + url) via the local Ollama
# embedder and upsert into the same ``safari_history`` Qdrant
# collection the install-time importer writes to. Sensitive domains
# are filtered here as belt-and-braces — the extension already
# filters client-side, and both surfaces are the exact same list so
# any change to the list is a PR across CM020 + HR015 + this repo.

# Persistent state file the Doctor reads to render the browsing-
# capture row. See doctor/agent/diagnostic_rules.check_browsing_capture.
_BROWSING_STATE_PATH = os.environ.get(
    "OSTLER_BROWSING_STATE_PATH",
    os.path.expanduser("~/.ostler/state/browsing_capture.json"),
)

# Mirror of ``_SENSITIVE_DOMAIN_SUBSTRINGS`` in
# ``ostler_fda/pwg_ingest.py`` and ``SensitiveDomains.swift``. Kept
# separate (not imported) so this server has no runtime dependency
# on ostler_fda's install-time importer machinery; drift is caught
# by ``tests/test_safari_ingest_endpoint.py`` (test_sensitive_domains
# _mirror_matches_pwg_ingest).
_SAFARI_SENSITIVE_DOMAIN_SUBSTRINGS = (
    # Banking / finance
    "bank", "paypal", "stripe.com", "wise.com", "revolut", "monzo",
    "barclays", "hsbc", "natwest", "lloyds", "santander", "halifax",
    "nationwide", "amex", "americanexpress", "mastercard", "visa.com",
    "coinbase", "binance", "kraken.com",
    # Medical / health
    "nhs.uk", "patient", "healthgrades", "webmd", "mayoclinic",
    "pharmacy", "doctolib", "zocdoc", "medical", "clinic", "hospital",
    "therapy", "psychology", "mentalhealth",
    # Adult
    "pornhub", "xvideos", "xnxx", "onlyfans", "xhamster", "redtube",
    # Auth / account-recovery surfaces
    "accounts.google.com", "appleid.apple.com", "login.microsoftonline",
)

# The Qdrant collection name the CM044 wiki Browsing page + person-
# matching reader BOTH scroll. Chrome + Safari visits land here in
# the same shape; readers key off url/title/domain, not source.
_SAFARI_QDRANT_COLLECTION = os.environ.get(
    "BROWSING_QDRANT_COLLECTION", "safari_history"
)

# Fallback embed dim when Ollama returns an empty vector for the
# first probe. nomic-embed-text is 768 today; overriding is fine.
_SAFARI_EMBED_DIM_FALLBACK = int(
    os.environ.get("BROWSING_EMBED_DIM", "768")
)


def _safari_is_sensitive_domain(domain):
    """True if ``domain`` (or the host extracted from a URL) matches
    the sensitive blocklist. Substring, case-insensitive, matches on
    subdomains too."""
    if not domain:
        return False
    d = domain.lower()
    return any(token in d for token in _SAFARI_SENSITIVE_DOMAIN_SUBSTRINGS)


def _safari_extract_host(url):
    """Return the lowercased host component of ``url`` or empty
    string on any parse failure. Never raises."""
    if not url or not isinstance(url, str):
        return ""
    try:
        parsed = urlparse(url)
        return (parsed.hostname or "").lower()
    except Exception:
        return ""


def _safari_qdrant_ensure_collection(vector_size):
    """Create the ``safari_history`` Qdrant collection if it does not
    already exist. Idempotent: a 200 on GET short-circuits. Any other
    error is left to bubble so ``api_safari_ingest`` can degrade the
    response with a clear ``error`` field."""
    base = QDRANT_URL.rstrip("/")
    collection = _SAFARI_QDRANT_COLLECTION
    # Probe first — GET on existing collection returns 200; a create
    # PUT on an existing collection errors.
    try:
        with urllib.request.urlopen(
            f"{base}/collections/{collection}", timeout=5
        ) as resp:
            if resp.status == 200:
                return
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        # 404: fall through to create
    body = json.dumps({
        "vectors": {"size": vector_size, "distance": "Cosine"}
    }).encode()
    req = urllib.request.Request(
        f"{base}/collections/{collection}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="PUT",
    )
    _store_urlopen(req, timeout=15)


def _safari_qdrant_upsert(point_id, vector, payload):
    """Upsert a single point into the safari_history collection.
    Returns True on success, False otherwise (never raises)."""
    if not vector:
        return False
    base = QDRANT_URL.rstrip("/")
    collection = _SAFARI_QDRANT_COLLECTION
    body = json.dumps({
        "points": [{
            "id": point_id,
            "vector": vector,
            "payload": payload,
        }]
    }).encode()
    # PUT /collections/{name}/points with wait=true for read-your-writes.
    req = urllib.request.Request(
        f"{base}/collections/{collection}/points?wait=true",
        data=body,
        headers={"Content-Type": "application/json"},
        method="PUT",
    )
    try:
        with _store_urlopen(req, timeout=30) as resp:
            return resp.status in (200, 202)
    except Exception:
        return False


def _safari_write_state(update):
    """Merge ``update`` into the browsing-capture state file for the
    Doctor. Best-effort: any I/O error is swallowed so a state write
    failure never fails the ingest request."""
    try:
        path = _BROWSING_STATE_PATH
        os.makedirs(os.path.dirname(path), exist_ok=True)
        current = {}
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    current = json.load(f) or {}
            except Exception:
                current = {}
        current.update(update)
        # Atomic replace to survive a Doctor read racing our write.
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(current, f, indent=2)
        os.replace(tmp, path)
    except Exception:
        pass


def api_safari_ingest(payload):
    """POST /api/safari/ingest — accept a single captured page from
    the Safari/Chrome extension.

    Expected body shape (single page, extension sends one at a time):
        {"url": "https://…", "title": "…", "html": "…",
         "timestamp": "2026-07-30T12:34:56Z", "device": "Safari"}

    The handler runs the same logic as the install-time importer in
    ``ostler_fda/pwg_ingest.ingest_browser_history`` but for one page
    at a time: sensitive-domain filter, Ollama embed of
    (title + host + url), Qdrant upsert into ``safari_history``.

    Rule 0.8: browser capture is one of the eleven named surfaces. It
    pauses without Ostler Pro. The extension keeps its own retry, so a
    402 here is not a lost page, it is a deferred one.
    """
    paused = _subscription_paused("safari_capture")
    if paused is not None:
        return paused

    import uuid as _uuid
    import time as _time

    if not isinstance(payload, dict):
        return {"error": "body must be a JSON object"}, 400

    url = _strip_tracking_url((payload.get("url") or "").strip())
    if not url:
        return {"error": "missing 'url'"}, 400
    title = (payload.get("title") or "").strip()
    html = payload.get("html") or ""  # accepted but not stored raw
    timestamp = (payload.get("timestamp") or "").strip()
    device = (payload.get("device") or "").strip() or "browser"
    # Lane 6: optional readable page text (capped) and visible dwell. The
    # raw text is never stored; it only feeds the summary worker, then is
    # dropped (see browsing_enrich.py).
    bn = _bn()
    text = bn.clamp_text(payload.get("text"), bn.TEXT_CAP_CHARS)
    dwell_ms = payload.get("dwell_ms")
    if not isinstance(dwell_ms, int) or isinstance(dwell_ms, bool) or not 0 <= dwell_ms <= 86_400_000:
        dwell_ms = None

    host = _safari_extract_host(url)

    # Sensitive-domain filter (server-side belt + braces; the
    # extension's client-side list is the primary).
    if _safari_is_sensitive_domain(host):
        _safari_write_state({
            "last_skipped_ts": int(_time.time()),
            "last_skipped_host": host,
        })
        # 200 not 4xx: the extension asked us politely to store this
        # and we chose not to. The extension logs "filtered" server-
        # side too, but the request is not an error.
        return {
            "ok": True,
            "stored": 0,
            "skipped_sensitive": 1,
            "reason": "sensitive_domain",
        }, 200

    # Build the embedding document. Match the install-time importer
    # shape (title + host + url) so the wiki Browsing page + person-
    # matching reader see the same signal regardless of source path.
    doc_parts = [p for p in (title, host, url) if p]
    doc = " ".join(doc_parts)
    if not doc:
        return {"error": "no embeddable content"}, 400

    # Stable point id (same url+timestamp is idempotent on re-post).
    point_id = str(_uuid.uuid5(
        _uuid.NAMESPACE_URL, f"browsing|safari_history|{url}|{timestamp}"
    ))

    # Embed. Any failure here is a hard fail — the client will retry.
    try:
        vector = _embed_text(doc)
    except Exception as exc:
        return {"error": f"embed failed: {type(exc).__name__}"}, 502

    if not vector:
        return {"error": "empty embedding vector"}, 502

    # Ensure the collection exists before the first upsert. On a
    # fresh Mac install the safari_history collection may not exist
    # until either the install-time importer or this handler creates
    # it. See feedback_qdrant_collections_no_self_create_fresh_install.
    try:
        _safari_qdrant_ensure_collection(len(vector))
    except Exception as exc:
        return {
            "error": f"qdrant collection ensure failed: {type(exc).__name__}"
        }, 502

    qdrant_payload = {
        "url": url,
        "domain": host,
        "title": title,
        "timestamp": timestamp,
        # Readers look for one of these date keys; provide aliases so
        # the Browsing timeline buckets correctly regardless of key.
        "visit_date": timestamp,
        "created_at": timestamp,
        "date": timestamp,
        "visit_count": 1,
        "source": "safari_extension_live",
        "type": "web_visit",
        "device": device,
        # HTML is intentionally NOT stored raw — we only stored what
        # the wiki reader can use. Setting a small html_len signal
        # lets us audit truncation behaviour without payload bloat.
        "html_len": len(html),
    }

    # Lane 6: page-text eligibility. The skip list is explicit and editable
    # (browsing_enrich.DEFAULT_TEXT_SKIPLIST plus the customer's own file).
    # A skip-listed page keeps its visit but no text is queued.
    skip_reason = bn.text_skip_reason(url) if text else ""
    want_text = bool(text) and not skip_reason
    qdrant_payload["summary_status"] = "pending" if want_text else "unsummarised"
    if dwell_ms is not None:
        qdrant_payload["dwell_ms"] = dwell_ms

    # A re-post of a visit that already exists (the extension's second send
    # with the text, or a retry) must never erase a stored summary, so an
    # existing point is left alone and only moved to "pending" if needed.
    existing = bn.qdrant_get_payload(QDRANT_URL, _SAFARI_QDRANT_COLLECTION, point_id)
    if existing is None:
        ok = _safari_qdrant_upsert(point_id, vector, qdrant_payload)
        if not ok:
            return {"error": "qdrant upsert failed"}, 502
    elif want_text:
        if (existing.get("summary_status") or "unsummarised") in ("unsummarised", "failed"):
            bn.qdrant_set_payload(
                QDRANT_URL, _SAFARI_QDRANT_COLLECTION, point_id,
                {"summary_status": "pending"} if dwell_ms is None
                else {"summary_status": "pending", "dwell_ms": dwell_ms},
            )
        else:
            want_text = False  # already pending or done

    summary_status = "skipped_text" if skip_reason else "unsummarised"
    if want_text:
        queued = _enrich_queue().enqueue({
            "id": point_id, "kind": bn.KIND_VISIT, "point_id": point_id,
            "url": url, "title": title, "text": text,
        })
        summary_status = "queued"
        if not queued:
            summary_status = "unsummarised"
            bn.qdrant_set_payload(
                QDRANT_URL, _SAFARI_QDRANT_COLLECTION, point_id,
                {"summary_status": "unsummarised"},
            )

    # Update the state file so the Doctor row can render "active,
    # last write N minutes ago". Best-effort; never fails the request.
    _safari_write_state({
        "last_write_ts": int(_time.time()),
        "last_write_host": host,
        "last_write_device": device,
    })

    return {"ok": True, "stored": 1, "id": point_id, "summary_status": summary_status}, 200


# ── Lane 6: page summaries, Save to Knowledge, browsing search ───────
#
# browsing_enrich.py holds the pure logic (skip list, prompts, queue). The
# functions below are the thin wiring to this server's own Qdrant, Ollama
# embedder and routes. The extension credential and Doctor proxy path for
# these routes live in CM051 vendor/doctor (see the CM051 PR).

_ENRICH_QUEUE = None
_ENRICH_QUEUE_LOCK = threading.Lock()


def _strip_tracking_url(url):
    """Drop known tracking params before the url is stored or keyed.
    url_clean.py lives beside this file (byte-identical to
    ostler_fda/url_clean.py; tests/test_url_clean.py checks parity)."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    from url_clean import strip_tracking
    return strip_tracking(url)


def _bn():
    """browsing_enrich lives beside this file; put the directory on
    sys.path so the import also works when this module is loaded by file
    path (the test harness and the vendored layout)."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import browsing_enrich
    return browsing_enrich


def _knowledge_store_up():
    """The catch-up predicate: the supervisor's --probe-ports verdict, via
    ostler_fda.sink_health.stores_answer (Qdrant AND Oxigraph through the
    proxy credential). If that module is not importable here, fall back to a
    bounded Qdrant reachability check. Unjudgeable means DOWN (retry, never
    quarantine)."""
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        for up in ("..", "../..", "../../.."):
            cand = os.path.normpath(os.path.join(here, up))
            if os.path.isfile(os.path.join(cand, "ostler_fda", "sink_health.py")) \
                    and cand not in sys.path:
                sys.path.insert(0, cand)
        from ostler_fda import sink_health
        return bool(sink_health.stores_answer())
    except ImportError:
        try:
            return _bn()._q(QDRANT_URL, "/collections") is not None
        except Exception:
            return False


def _enrich_summarise(job):
    bn = _bn()
    text = job.get("text") or ""
    if job.get("source_kind") == bn.QUICK_NOTE_SOURCE:
        # The owner's own words: stored verbatim (job["note"]), no model.
        return {"summary": "", "key_points": [], "entities": [], "tags": []}
    if job.get("kind") == bn.KIND_KNOWLEDGE:
        if not text.strip():
            return None
        raw = bn.ollama_generate(bn.knowledge_prompt(
            job.get("title", ""), job.get("url", ""), text,
            job.get("user_tags") or [], job.get("note") or "",
        ), timeout=300.0)
        return bn.normalise_knowledge_result(bn.extract_json(raw))
    raw = bn.ollama_generate(bn.visit_prompt(
        job.get("title", ""), job.get("url", ""), text,
    ))
    return bn.normalise_visit_result(bn.extract_json(raw))


def _enrich_store(job, result):
    """Write the outcome. ``job`` arrives WITHOUT its raw text."""
    bn = _bn()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    visit_id = job.get("point_id")
    if job.get("kind") == bn.KIND_KNOWLEDGE:
        point = bn.build_knowledge_point(
            url=job["url"], title=job.get("title", ""),
            timestamp=job.get("timestamp") or now, device=job.get("device", ""),
            visit_id=visit_id, result=result,
            user_tags=job.get("user_tags") or [], note=job.get("note") or "",
            failure_reason=job.get("failure_reason") or "",
            **({"source": bn.QUICK_NOTE_SOURCE, "notebook": bn.QUICK_NOTE_NOTEBOOK}
               if job.get("source_kind") == bn.QUICK_NOTE_SOURCE else {}),
        )
        if job.get("source_kind") == bn.QUICK_NOTE_SOURCE:
            point["compartment_level"] = job.get("level", bn.KNOWLEDGE_COMPARTMENT_LEVEL)
        vector = _embed_text(point["content"][:6000])
        bn.qdrant_ensure_collection(QDRANT_URL, bn.KNOWLEDGE_COLLECTION, len(vector))
        if not bn.qdrant_upsert(QDRANT_URL, bn.KNOWLEDGE_COLLECTION,
                                point["note_id"], vector, point):
            return False
        if visit_id:
            bn.qdrant_set_payload(QDRANT_URL, _SAFARI_QDRANT_COLLECTION, visit_id, {
                "saved_to_knowledge": True, "knowledge_id": point["note_id"],
            })
        return True
    if not visit_id:
        return False
    if result is None:
        return bn.qdrant_set_payload(QDRANT_URL, _SAFARI_QDRANT_COLLECTION, visit_id,
                                     {"summary_status": "failed",
                                      "summary_error": job.get("failure_reason") or "no_summary"})
    ok = bn.qdrant_set_payload(QDRANT_URL, _SAFARI_QDRANT_COLLECTION, visit_id, {
        "summary": result["summary"], "tags": result["tags"],
        "entities": result["entities"], "summary_status": "done",
        "summarised_at": now, "summary_model": bn.summary_model(),
    })
    # Make the entry findable by meaning: re-embed with the summary. Best
    # effort; the payload above is already stored.
    try:
        got = bn.qdrant_get_payload(QDRANT_URL, _SAFARI_QDRANT_COLLECTION, visit_id) or {}
        doc = " ".join(p for p in (
            got.get("title", ""), got.get("domain", ""), got.get("url", ""),
            result["summary"], " ".join(result["tags"]),
        ) if p)
        vec = _embed_text(doc)
        if vec:
            bn.qdrant_update_vector(QDRANT_URL, _SAFARI_QDRANT_COLLECTION, visit_id, vec)
    except Exception:
        pass
    return ok


def _enrich_queue():
    global _ENRICH_QUEUE
    with _ENRICH_QUEUE_LOCK:
        if _ENRICH_QUEUE is None:
            bn = _bn()
            _ENRICH_QUEUE = bn.EnrichQueue(bn.SPOOL_DIR, _enrich_summarise, _enrich_store,
                                           store_up=_knowledge_store_up)
            _ENRICH_QUEUE.start()
        return _ENRICH_QUEUE


def api_safari_save(payload):
    """POST /api/safari/save -- the user marked the open page as important.

    Body: {"url", "title", "text" (fuller readable text, capped at 200 KB),
           "timestamp", "device", "tags": [...], "note": "..."}

    An explicit user action: the text skip list does not apply, the
    sensitive-domain filter still does. The visit is stored (or reused),
    then a Knowledge item is written asynchronously by the summary worker
    into the SAME collection and shape the Evernote / Notes / Obsidian /
    Notion importers use, so the CM044 Knowledge wing renders it unchanged.
    The raw text is dropped once summarised.
    """
    # Rule 0.8: Save to Knowledge is browser capture too, so it pauses
    # without Ostler Pro exactly like api_safari_ingest. (CM051-only line:
    # CM041 source has no subscription gate.)
    paused = _subscription_paused("safari_capture")
    if paused is not None:
        return paused

    import uuid as _uuid
    import time as _time

    if not isinstance(payload, dict):
        return {"error": "body must be a JSON object"}, 400
    url = _strip_tracking_url((payload.get("url") or "").strip())
    if not url:
        return {"error": "missing 'url'"}, 400
    bn = _bn()
    title = (payload.get("title") or "").strip()
    timestamp = (payload.get("timestamp") or "").strip() or datetime.now(
        timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    device = (payload.get("device") or "").strip() or "browser"
    text = bn.clamp_text(payload.get("text"), bn.KNOWLEDGE_TEXT_CAP_CHARS)
    user_tags = bn.clean_user_tags(payload.get("tags"))
    note = bn.clean_note(payload.get("note"))
    host = _safari_extract_host(url)

    if _safari_is_sensitive_domain(host):
        return {"ok": True, "stored": 0, "skipped_sensitive": 1,
                "reason": "sensitive_domain"}, 200
    if not (text.strip() or note):
        return {"error": "nothing to save: send 'text' or 'note'"}, 400

    point_id = str(_uuid.uuid5(
        _uuid.NAMESPACE_URL, f"browsing|safari_history|{url}|{timestamp}"))
    existing = bn.qdrant_get_payload(QDRANT_URL, _SAFARI_QDRANT_COLLECTION, point_id)
    if existing is None:
        try:
            vector = _embed_text(" ".join(p for p in (title, host, url) if p))
        except Exception as exc:
            return {"error": f"embed failed: {type(exc).__name__}"}, 502
        if not vector:
            return {"error": "empty embedding vector"}, 502
        try:
            _safari_qdrant_ensure_collection(len(vector))
        except Exception as exc:
            return {"error": f"qdrant collection ensure failed: {type(exc).__name__}"}, 502
        if not _safari_qdrant_upsert(point_id, vector, {
            "url": url, "domain": host, "title": title, "timestamp": timestamp,
            "visit_date": timestamp, "created_at": timestamp, "date": timestamp,
            "visit_count": 1, "source": "safari_extension_live", "type": "web_visit",
            "device": device, "summary_status": "unsummarised",
            "saved_to_knowledge": True,
        }):
            return {"error": "qdrant upsert failed"}, 502
    else:
        bn.qdrant_set_payload(QDRANT_URL, _SAFARI_QDRANT_COLLECTION, point_id,
                              {"saved_to_knowledge": True})

    kid = bn.knowledge_id(url, timestamp)
    _enrich_queue().enqueue({
        "id": "k-" + kid, "kind": bn.KIND_KNOWLEDGE, "point_id": point_id,
        "url": url, "title": title, "text": text, "timestamp": timestamp,
        "device": device, "user_tags": user_tags, "note": note,
    })
    _safari_write_state({
        "last_write_ts": int(_time.time()),
        "last_write_host": host,
        "last_write_device": device,
    })
    return {"ok": True, "status": "queued", "id": kid, "visit_id": point_id}, 202


def _browsing_item(payload):
    return {
        "url": payload.get("url", ""),
        "title": payload.get("title", ""),
        "domain": payload.get("domain", ""),
        "timestamp": payload.get("timestamp") or payload.get("visit_date") or "",
        "summary": payload.get("summary", ""),
        "tags": payload.get("tags") or [],
        "entities": payload.get("entities") or [],
        # Entries written by the History.db / Chrome history importers carry
        # no page text and no field: they read as unsummarised.
        "summary_status": payload.get("summary_status") or "unsummarised",
        "source": payload.get("source", ""),
        "device": payload.get("device", ""),
        "knowledge_id": payload.get("knowledge_id", ""),
    }


# Runaway guard for the browsing keyword scan (pages of 1000). Not a sample:
# reaching it is reported in the response. 200 pages = 200,000 visits.
_BROWSING_SCAN_MAX_PAGES = 200
_BROWSING_SCAN_FIELDS = (
    "url", "title", "domain", "timestamp", "visit_date", "summary", "tags",
    "entities", "summary_status", "source", "device", "knowledge_id",
)


def api_browsing_search(q="", days=0, limit=10):
    """GET /api/v1/browsing/search?q=&days=&limit= -- what the assistant
    reads to answer "what did I read about X". Returns the visit with its
    summary, tags and entities so the entry means something; the assistant
    can fetch the full URL itself when it needs more.
    """
    bn = _bn()
    collection = _SAFARI_QDRANT_COLLECTION
    limit = max(1, min(int(limit or 10), 50))
    tokens = [t for t in re.findall(r"[a-z0-9]{3,}", (q or "").lower())]
    cutoff = None
    if days and int(days) > 0:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=int(days))).strftime("%Y-%m-%d")

    # SCAN THE WHOLE COLLECTION, THEN FILTER. This used to stop after 5 pages
    # of 1000, in point-id order, and filter afterwards: on the walk #27 box
    # (safari_history 8714 points) about 43% of browsing history could never
    # be found by keyword, whatever was asked. Point ids are hashes, so the
    # missing 43% was an arbitrary slice, not the oldest.
    #
    # Why not a Qdrant payload filter: the keyword test is a case-insensitive
    # substring over title, domain, summary, tags and entities, and Qdrant's
    # `match.text` without a full-text index is an exact, case-sensitive
    # substring. Creating that index is a write to the customer's collection.
    # So the scan stays, but it reads every page and only the fields the
    # filter needs. _BROWSING_SCAN_MAX_PAGES is a runaway guard, not a
    # sample size: if it is ever reached the response says so
    # (truncated + scanned) instead of silently answering from part of it.
    points = []
    offset = None
    truncated = False
    for page in range(_BROWSING_SCAN_MAX_PAGES):
        body = {"limit": 1000, "with_payload": list(_BROWSING_SCAN_FIELDS),
                "with_vector": False}
        if offset is not None:
            body["offset"] = offset
        try:
            res = bn._q(QDRANT_URL, f"/collections/{collection}/points/scroll", "POST", body)
        except Exception as exc:
            return {"results": [], "count": 0, "degraded": True,
                    "reason": type(exc).__name__}, 200
        r = res.get("result") or {}
        points.extend(r.get("points") or [])
        offset = r.get("next_page_offset")
        if offset is None:
            break
    else:
        truncated = offset is not None

    scored = {}
    for pt in points:
        pl = pt.get("payload") or {}
        ts = (pl.get("timestamp") or pl.get("visit_date") or "")
        if cutoff and ts and ts[:10] < cutoff:
            continue
        hay = " ".join([
            str(pl.get("title", "")), str(pl.get("domain", "")), str(pl.get("summary", "")),
            " ".join(pl.get("tags") or []), " ".join(pl.get("entities") or []),
        ]).lower()
        kw = sum(1 for t in tokens if t in hay)
        if tokens and kw == 0:
            continue
        scored[pt.get("id")] = (kw, 0.0, ts, pl)

    if tokens:
        try:
            vec = _embed_text(q)
            res = bn._q(QDRANT_URL, f"/collections/{collection}/points/search", "POST",
                        {"vector": vec, "limit": limit * 3, "with_payload": True})
            for hit in res.get("result") or []:
                pl = hit.get("payload") or {}
                ts = (pl.get("timestamp") or pl.get("visit_date") or "")
                if cutoff and ts and ts[:10] < cutoff:
                    continue
                prev = scored.get(hit.get("id"))
                kw = prev[0] if prev else 0
                scored[hit.get("id")] = (kw, float(hit.get("score") or 0.0), ts, pl)
        except Exception:
            pass  # keyword results still stand

    ranked = sorted(scored.values(), key=lambda v: (v[0], v[1], v[2]), reverse=True)
    seen, results = set(), []
    for _kw, _score, _ts, pl in ranked:
        key = pl.get("url", "")
        if key in seen:
            continue
        seen.add(key)
        results.append(_browsing_item(pl))
        if len(results) >= limit:
            break
    out = {"results": results, "count": len(results)}
    if truncated:
        out["truncated"] = True
        out["scanned"] = len(points)
    return out, 200


# ── Hub health helpers ───────────────────────────────────────────────
# Each helper returns a (key, result_dict) tuple so the parallel runner
# can fan out work and collect named results. Every helper is wrapped in
# a blanket try/except – a misbehaving dependency must NEVER propagate
# up to the endpoint handler.


def _subscription_paused(surface):
    """Rule 0.8: should this ingestion surface pause for an unpaid Hub?

    Returns a ``(body, status)`` 402 tuple when ongoing intelligence is
    paused, or ``None`` when the surface should carry on.

    Named surfaces, so a Doctor reading the log can say WHICH pipeline
    paused rather than "something is off". Pass the stable channel id.

    🔴 FAILS OPEN, ON PURPOSE, AND ONLY ON A FAILURE TO ASK. If the gate
    module cannot be imported or raises, the customer keeps their
    intelligence. A packaging mistake must never masquerade as a lapsed
    subscription -- that is a support call from someone who has paid. It
    must also never be invisible, so the reason is printed every time.
    The thing that makes this safe is that the gate module SHIPS BESIDE
    this file: install.sh L22685 does `cp -R assistant_api/. ` into
    ${OSTLER_DIR}/services/ical-server/, and this process already runs
    with that directory on sys.path (api_subscription_receipt has
    imported it the same way since PR #190).

    Apple-restraint language: "paused", never "locked". Data already
    ingested stays fully readable on every endpoint; only NEW data stops.
    """
    try:
        import subscription_gate  # type: ignore[import-not-found]
        if subscription_gate.is_active_or_grace():
            return None
        snapshot = subscription_gate.state_dict()
        # HR015 #928. The tier the customer's verified licence was issued
        # at. Reported ALONGSIDE the pause, never instead of it: the two
        # answer different questions, and an older Hub with no tier on
        # file must still pause correctly. `licence_tier` is resolved
        # defensively because this file also runs against Hubs whose
        # staged gate module predates it.
        tier_fn = getattr(subscription_gate, "licence_tier", None)
        if callable(tier_fn):
            lic_tier, lic_tier_state = tier_fn(snapshot)
        else:
            lic_tier, lic_tier_state = None, "unverified"
    except Exception as exc:
        print(
            f"WARNING: subscription gate unavailable for {surface} "
            f"({exc}); continuing to ingest. A customer is never paused "
            "because we could not ask.",
            file=sys.stderr,
            flush=True,
        )
        return None
    print(
        f"[subscription] {surface}: paused -- Ostler Pro is not active "
        f"(status={snapshot.get('status')}, source={snapshot.get('source')}, "
        f"licence={lic_tier or lic_tier_state}). "
        "Existing data stays available; new capture resumes on the next "
        "receipt push.",
        flush=True,
    )
    return (
        {
            "status": "paused",
            "reason": "subscription_inactive",
            "surface": surface,
            # The tier and its STATE are separate fields for the same
            # reason they are separate on disk: a client that sees
            # licence_tier=null must be able to tell "this Hub never
            # verified a licence" from "this Hub has no tier field",
            # and one nullable string cannot say both.
            "licence_tier": lic_tier,
            "licence_tier_state": lic_tier_state,
            "detail": (
                "Ostler Pro is not active, so new data is not being "
                "processed. Everything already in your Hub stays "
                "available. Subscribe in the Ostler app to resume."
            ),
        },
        402,
    )


def _start_subscription_expiry_ticker():
    """Walk the subscription state forward on a schedule. THE MISSING WIRE.

    ``subscription_gate.expire_check()`` shipped with ZERO production
    callers. Nothing anywhere in the installed Hub ever called it, so the
    state file install.sh wrote on day zero (``status=active``,
    ``expires_at=+30d``) still said ``active`` on day 300, and every Hub
    buyer had Ostler Pro free for life. Two independent sweeps found it
    on 2026-09-16.

    This runs it hourly inside the ical-server, which is the right host
    for three reasons: it is already a KeepAlive LaunchAgent
    (``com.ostler.ical-server``, install.sh L22729), so there is no new
    plist to bootstrap and no new EX_CONFIG failure mode on the install
    path; it is the process that already owns the gate module; and it is
    the process that serves the receipt push that writes the state.

    A daemon thread, so it can never hold up interpreter shutdown, and
    every tick is wrapped: a failure to walk the state must not take the
    Assistant API down with it.

    NOTE FOR ANYONE TEMPTED TO REMOVE THIS: deleting it will not restore
    the defect on its own, because ``is_active_or_grace`` now walks the
    state in-process on every read. That is deliberate belt and braces.
    What you WILL break is the Doctor banner and every support
    conversation, which read the persisted status.
    """
    interval = 3600

    def _tick():
        # Local import, matching this file's convention (there is no
        # module-level `import time`; every handler imports it locally).
        import time as _time

        while True:
            try:
                import subscription_gate  # type: ignore[import-not-found]
                subscription_gate.expire_check()
            except Exception as exc:
                print(
                    f"WARNING: subscription expiry tick failed ({exc}); "
                    "the in-process walk in is_active_or_grace still "
                    "gates ingestion correctly.",
                    file=sys.stderr,
                    flush=True,
                )
            _time.sleep(interval)

    thread = threading.Thread(
        target=_tick,
        name="subscription-expiry-ticker",
        daemon=True,
    )
    thread.start()
    print(
        f"subscription expiry ticker: started (every {interval}s)",
        flush=True,
    )
    return thread


def api_subscription_receipt(payload):
    """Accept a StoreKit receipt push from the iOS Companion (G1).

    Payload shape (from CM031's SubscriptionService): ``{"receipt_b64":
    "<base64 receipt>", "expires_at": "<ISO-8601 datetime>"}``.

    On a valid body the handler persists state via
    ``subscription_gate.refresh_from_companion`` and replies with the
    resulting status dict (``{"status": "active|grace|inactive"}``).

    Apple-restraint posture: the Hub never forwards the receipt to
    Apple's verifyReceipt endpoint. Server-side StoreKit 2 validation is
    the Companion's responsibility; the Hub trusts the paired-channel
    handshake (see install-time pairing) and uses the receipt only as a
    support breadcrumb in the on-disk state file.

    Returns (body, status_code) for the do_POST dispatcher.
    """
    # subscription_gate is lazily imported so missing-helper installs (or
    # very old vendor snapshots) cannot break unrelated POST routes at
    # module load time.
    try:
        # The vendored module sits alongside ical-server.py; the do_POST
        # dispatcher runs with the assistant_api/ directory on sys.path
        # already (because the file imports sibling modules elsewhere).
        import subscription_gate  # type: ignore[import-not-found]
    except ImportError as exc:
        return {"error": f"subscription_gate unavailable: {exc}"}, 500

    if not isinstance(payload, dict):
        return {"error": "body must be a JSON object"}, 400

    receipt_b64 = payload.get("receipt_b64")
    expires_at = payload.get("expires_at")

    if not isinstance(receipt_b64, str) or not receipt_b64.strip():
        return {"error": "receipt_b64 must be a non-empty string"}, 400

    if not isinstance(expires_at, str) or not expires_at.strip():
        return {"error": "expires_at must be an ISO-8601 string"}, 400

    # Validate expires_at parses as ISO-8601. Mirrors the parse rule used
    # by subscription_gate._parse_iso so we 400 before writing state.
    try:
        datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return {"error": "expires_at is not a valid ISO-8601 datetime"}, 400

    try:
        subscription_gate.refresh_from_companion(receipt_b64, expires_at)
        status = subscription_gate.state_dict().get("status", "inactive")
        return {"status": status}, 200
    except Exception as exc:
        return {"error": f"refresh failed: {exc}"}, 500


def _read_sync_marker(path):
    """Read raw stripped contents from a marker file.

    Returns the stripped contents if the file exists and is readable,
    otherwise None. Never raises.

    NOTE: this helper is intentionally permissive – it is also used by
    `_hub_queue_depth()` which writes integer text, not ISO-8601. For
    callers that want an ISO-8601 timestamp specifically, use
    `_read_iso8601_marker()` which validates + normalises the value.
    """
    try:
        if path.exists():
            text = path.read_text(encoding="utf-8", errors="replace").strip()
            return text or None
    except Exception:
        return None
    return None


def _read_iso8601_marker(path):
    """Read and validate an ISO-8601 UTC timestamp from a marker file.

    F-3 (2026-05-27): hardens the iOS-facing health surface against
    malformed marker contents. A garbled marker file now returns None
    rather than leaking an unparseable string back to the Companion
    (which would then fail JSON-decoding into Date).

    Returns a normalised "%Y-%m-%dT%H:%M:%SZ" string on success, or
    None if the file is missing, empty, unreadable, or contains a value
    that is not a recognised ISO-8601 form. Never raises.
    """
    raw = _read_sync_marker(path)
    if not raw:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%Y%m%dT%H%M%S"):
        try:
            dt = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return None


def api_recording_active():
    """Read the current recording state for the CM031 Live Activity.

    Wire contract (shared with the CM042 producer + CM031 consumer):

    - State file path: ``RECORDING_STATE_FILE``
      (default ``~/.ostler/recording_state.json``).
    - File missing → ``{"recording": null}``.
    - File mtime older than ``RECORDING_STALE_SECONDS`` (default 30s) →
      ``{"recording": null}``. We treat a stale heartbeat as a crashed
      producer rather than a live recording.
    - Malformed JSON, missing ``meeting_id`` / ``started_at`` / ``state``,
      or an unknown ``state`` value → ``{"recording": null}`` (logged at
      WARN, never 5xx).
    - Active body shape:

      ``{
          "recording": {
            "meeting_id": "<ULID>",
            "started_at": "<RFC3339 UTC>",
            "state": "recording" | "processing" | "transcript_saved" | "error",
            "hub_machine_name": "<string>",
            "participant_count": <int>?,
            "consent_basis": "one_party" | "all_party" | null,
            "jurisdiction": "<ISO>" | null
          }
      }``

    Read-only. Never raises. Returns a JSON-serialisable dict in every
    branch so the handler can wrap it in a 200 unconditionally.
   
    TWO FIELDS ARE NOT PURE PASS-THROUGH (HR015 #942), and the key set is
    unchanged either way:

    - ``jurisdiction``: when the producer writes null, this endpoint
      supplies the ISO country the Hub itself resolved at install from
      ``~/.ostler/posture/region.json``. A value the producer DID set is
      never overwritten.
    - ``consent_basis``: a basis other than ``all_party`` is WITHHELD
      (reported as null) when the resolved jurisdiction is one that
      requires every party to agree. This only ever removes a claim; it
      cannot add one.
    """
    from datetime import datetime, timezone

    # File missing → null (not a 404; the iOS Live Activity treats null
    # as "collapse the surface"). Use os.stat so we can read mtime in
    # the same syscall block.
    try:
        st = RECORDING_STATE_FILE.stat()
    except FileNotFoundError:
        return {"recording": None}
    except OSError as exc:
        print(
            f"WARNING: recording state stat failed at "
            f"{RECORDING_STATE_FILE}: {exc}",
            file=sys.stderr,
            flush=True,
        )
        return {"recording": None}

    # Staleness check. The producer is expected to heartbeat by
    # re-writing the file (atomic .tmp + rename bumps mtime) every few
    # seconds while the capture is active. A mtime older than the
    # staleness window means the producer is dead or stuck and the iOS
    # Live Activity should collapse.
    now_utc = datetime.now(timezone.utc)
    try:
        mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return {"recording": None}
    age_seconds = (now_utc - mtime).total_seconds()
    if age_seconds > RECORDING_STALE_SECONDS:
        return {"recording": None}

    # File present and fresh: parse + validate. Any structural problem
    # demotes to null so the consumer never sees half-populated bodies.
    try:
        raw = RECORDING_STATE_FILE.read_text(encoding="utf-8")
    except OSError as exc:
        print(
            f"WARNING: recording state read failed at "
            f"{RECORDING_STATE_FILE}: {exc}",
            file=sys.stderr,
            flush=True,
        )
        return {"recording": None}

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(
            f"WARNING: recording state JSON malformed at "
            f"{RECORDING_STATE_FILE}: {exc}",
            file=sys.stderr,
            flush=True,
        )
        return {"recording": None}

    if not isinstance(data, dict):
        print(
            f"WARNING: recording state top-level not an object at "
            f"{RECORDING_STATE_FILE}",
            file=sys.stderr,
            flush=True,
        )
        return {"recording": None}

    # Required fields. The producer is contractually obliged to emit
    # all three on every write; if any is missing we treat the whole
    # payload as unusable rather than guessing.
    meeting_id = data.get("meeting_id")
    started_at = data.get("started_at")
    state = data.get("state")
    if not (
        isinstance(meeting_id, str) and meeting_id
        and isinstance(started_at, str) and started_at
        and isinstance(state, str) and state in RECORDING_VALID_STATES
    ):
        print(
            f"WARNING: recording state missing or invalid required "
            f"fields at {RECORDING_STATE_FILE}: "
            f"meeting_id={type(meeting_id).__name__} "
            f"started_at={type(started_at).__name__} "
            f"state={state!r}",
            file=sys.stderr,
            flush=True,
        )
        return {"recording": None}

    # Optional fields. Coerce to None on a type mismatch rather than
    # propagating wrong-shape values to iOS, which would force a
    # Codable failure on the consumer side.
    hub_machine_name = data.get("hub_machine_name")
    if not isinstance(hub_machine_name, str):
        hub_machine_name = ""

    participant_count = data.get("participant_count")
    if not isinstance(participant_count, int) or isinstance(participant_count, bool):
        # bool is a subclass of int in Python; reject it explicitly so
        # the iOS Codable Int decode does not silently take True/False.
        participant_count = None

    consent_basis = data.get("consent_basis")
    if consent_basis is not None and consent_basis not in RECORDING_VALID_CONSENT:
        consent_basis = None

    jurisdiction = data.get("jurisdiction")
    if jurisdiction is not None and (
        not isinstance(jurisdiction, str) or not jurisdiction
    ):
        jurisdiction = None

    # ── THE HEAD (HR015 #942): a jurisdiction derived from a real input ──
    # The CM042 producer writes null when it could not resolve one. The Hub
    # can, from the region it persisted at install, so the Live Activity and
    # the widget -- which already render this field -- stop showing nothing.
    # A value the producer DID set is never overwritten: CM042 is the single
    # decider and knows more about the capture than this endpoint does.
    if jurisdiction is None:
        jurisdiction = _recording_device_jurisdiction()

    # ── THE HANDS (HR015 #942): behaviour CHANGES on the value ──
    # A "one_party" basis asserted in a country that requires every party to
    # agree is a claim this Hub will not repeat to the operator's phone. The
    # basis is withheld -- set back to null, which the contract already
    # defines as "not stated" -- so the surface shows no basis rather than a
    # reassuring and wrong one.
    #
    # WITHHOLDING IS THE ONLY SAFE DIRECTION. This never upgrades a basis and
    # never invents one: it cannot manufacture a consent nobody gave, and the
    # worst case is that a correctly-obtained all-party consent recorded under
    # the wrong label shows as unstated. Stopping short of a claim is the
    # materially better position #942 asks for.
    if (
        consent_basis is not None
        and consent_basis != "all_party"
        and _recording_requires_all_parties(jurisdiction)
    ):
        print(
            f"WARNING: withholding consent_basis={consent_basis!r} for "
            f"jurisdiction={jurisdiction!r}: that country requires every "
            f"party to agree, so a one-party basis is not reported",
            file=sys.stderr,
            flush=True,
        )
        consent_basis = None

    recording = {
        "meeting_id": meeting_id,
        "started_at": started_at,
        "state": state,
        "hub_machine_name": hub_machine_name,
        "participant_count": participant_count,
        "consent_basis": consent_basis,
        "jurisdiction": jurisdiction,
    }
    return {"recording": recording}


def _hub_check_zeroclaw():
    """Is ZeroClaw running? Uses pgrep rather than parsing ps output.

    Returns {"healthy": bool, "pid": int?} or {"healthy": False, "error": str}.
    """
    try:
        result = subprocess.run(
            ["pgrep", "-x", ZEROCLAW_PROCESS_NAME],
            capture_output=True, text=True,
            timeout=HUB_CHECK_TIMEOUT_SECONDS,
        )
        if result.returncode == 0 and result.stdout.strip():
            first_pid = result.stdout.strip().splitlines()[0]
            try:
                return {"healthy": True, "pid": int(first_pid)}
            except ValueError:
                return {"healthy": True}
        return {"healthy": False, "error": "process not found"}
    except subprocess.TimeoutExpired:
        return {"healthy": False, "error": "timeout"}
    except FileNotFoundError:
        return {"healthy": False, "error": "pgrep unavailable"}
    except Exception as exc:
        return {"healthy": False, "error": str(exc)[:80]}


def _hub_check_ollama():
    """Ping Ollama /api/tags. Reports the first model name if any."""
    url = OLLAMA_URL.rstrip("/") + "/api/tags"
    try:
        with urllib.request.urlopen(
            url, timeout=HUB_CHECK_TIMEOUT_SECONDS
        ) as resp:
            if resp.status != 200:
                return {"healthy": False, "error": f"http {resp.status}"}
            try:
                data = json.loads(resp.read())
            except (ValueError, json.JSONDecodeError):
                return {"healthy": True}
            models = data.get("models") or []
            first = ""
            if models and isinstance(models[0], dict):
                first = models[0].get("name") or models[0].get("model") or ""
            out = {"healthy": True}
            if first:
                out["model"] = first
            return out
    except Exception as exc:
        # urllib raises socket.timeout as URLError("timed out") on 3.10+;
        # surface that consistently.
        msg = str(exc)
        if "timed out" in msg.lower() or "timeout" in msg.lower():
            return {"healthy": False, "error": "timeout"}
        return {"healthy": False, "error": msg[:80]}


def _hub_check_pwg():
    """Count running Docker containers. Uses `docker ps -q`.

    A container count below the expected number flags the service as
    unhealthy but still reports the delta so the iOS side can show a
    helpful tooltip ("7 of 9 services up").
    """
    try:
        result = subprocess.run(
            ["docker", "ps", "-q"],
            capture_output=True, text=True,
            timeout=HUB_CHECK_TIMEOUT_SECONDS,
        )
        if result.returncode != 0:
            err = (result.stderr or "").strip()[:80] or "docker ps failed"
            return {
                "healthy": False,
                "containers_up": 0,
                "containers_expected": PWG_EXPECTED_CONTAINERS,
                "error": err,
            }
        up = len([line for line in result.stdout.splitlines() if line.strip()])
        return {
            "healthy": up >= PWG_EXPECTED_CONTAINERS,
            "containers_up": up,
            "containers_expected": PWG_EXPECTED_CONTAINERS,
        }
    except subprocess.TimeoutExpired:
        return {
            "healthy": False,
            "containers_up": 0,
            "containers_expected": PWG_EXPECTED_CONTAINERS,
            "error": "timeout",
        }
    except FileNotFoundError:
        return {
            "healthy": False,
            "containers_up": 0,
            "containers_expected": PWG_EXPECTED_CONTAINERS,
            "error": "docker not installed",
        }
    except Exception as exc:
        return {
            "healthy": False,
            "containers_up": 0,
            "containers_expected": PWG_EXPECTED_CONTAINERS,
            "error": str(exc)[:80],
        }


def _hub_check_caldav():
    """Report the last CalDAV refresh timestamp from the sync marker.

    Absence of a marker is treated as unhealthy but not an error – fresh
    installs have never synced.
    """
    ts = _read_iso8601_marker(CALDAV_LAST_REFRESH_FILE)
    if ts:
        return {"healthy": True, "last_refresh": ts}
    return {"healthy": False, "last_refresh": None, "error": "no refresh recorded"}


def _hub_power_state():
    """Parse `pmset -g batt` to classify power source.

    Returns "ac" | "battery" | "unknown". Never raises.
    """
    try:
        result = subprocess.run(
            ["pmset", "-g", "batt"],
            capture_output=True, text=True,
            timeout=HUB_CHECK_TIMEOUT_SECONDS,
        )
        if result.returncode != 0:
            return "unknown"
        text = result.stdout.lower()
        if "'ac power'" in text or "ac power" in text:
            return "ac"
        if "'battery power'" in text or "battery power" in text:
            return "battery"
        return "unknown"
    except Exception:
        return "unknown"


def _hub_queue_depth():
    """Read pending Marvin actions from the catch-up replay marker file.

    ZeroClaw does not currently expose a queryable endpoint for this, so
    v1 reads from an on-disk marker written by the catch-up path. Missing
    or unreadable file returns 0 (treat as empty queue). See TODO near
    QUEUE_DEPTH_FILE for follow-up.
    """
    raw = _read_sync_marker(QUEUE_DEPTH_FILE)
    if raw is None:
        return 0
    try:
        value = int(raw)
        return value if value >= 0 else 0
    except (TypeError, ValueError):
        return 0


# Map from unhealthy service to features unavailable while that service
# is down. Keep this centralised so the iOS side can rely on a stable
# vocabulary and we can grow it without chasing callers.
_DEGRADED_FEATURE_MAP = {
    "ollama":   ["assistant_chat", "it_guy"],
    "zeroclaw": ["assistant_chat", "it_guy", "email_triage"],
    "pwg":      ["people_search", "timeline", "wiki_live"],
    "caldav":   ["calendar_live"],
}


def _compute_degraded_features(services):
    """Collect the union of features unavailable given which services are down."""
    features = []
    seen = set()
    for name, status in services.items():
        if status.get("healthy"):
            continue
        for feat in _DEGRADED_FEATURE_MAP.get(name, []):
            if feat not in seen:
                seen.add(feat)
                features.append(feat)
    return features


def api_hub_health():
    """Compose the Hub health payload for the iOS Companion pill.

    Contract: HR015/HUB_PORTABILITY_PLAN.md "Health endpoint contract".
    Target: ≤500 ms end-to-end, ≤2 s per service, never raises.
    """
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout

    services = {}
    checks = {
        "zeroclaw": _hub_check_zeroclaw,
        "ollama":   _hub_check_ollama,
        "pwg":      _hub_check_pwg,
        "caldav":   _hub_check_caldav,
    }

    # Run in parallel – one slow check must not drag the others.
    # We deliberately do NOT use `with ThreadPoolExecutor(...) as pool`
    # because its __exit__ calls shutdown(wait=True) and would block on
    # any misbehaving check that ignores our per-future deadline. Daemon
    # threads + wait=False means a truly-hung check becomes orphaned
    # (best-effort) rather than blocking the HTTP response.
    pool = ThreadPoolExecutor(max_workers=len(checks))
    try:
        futures = {name: pool.submit(fn) for name, fn in checks.items()}
        # Outer bound is generous; individual checks time out internally.
        deadline = HUB_CHECK_TIMEOUT_SECONDS + 0.5
        for name, fut in futures.items():
            try:
                services[name] = fut.result(timeout=deadline)
            except FuturesTimeout:
                services[name] = {"healthy": False, "error": "timeout"}
            except Exception as exc:
                services[name] = {"healthy": False, "error": str(exc)[:80]}
    finally:
        # wait=False: don't block on stuck checks. cancel_futures cancels
        # any that haven't started yet (no-op here since max_workers ==
        # len(checks) so everything starts immediately).
        pool.shutdown(wait=False, cancel_futures=True)

    # Power state and queue depth are cheap – run inline.
    try:
        power_state = _hub_power_state()
    except Exception:
        power_state = "unknown"

    try:
        queue_depth = _hub_queue_depth()
    except Exception:
        queue_depth = 0

    last_sync = _read_iso8601_marker(LAST_SYNC_FILE)

    # Derive hub_status from service health + queue depth.
    all_healthy = all(s.get("healthy") for s in services.values())
    any_healthy = any(s.get("healthy") for s in services.values())
    if not any_healthy:
        hub_status = "offline_local"
    elif all_healthy and queue_depth == 0:
        hub_status = "online"
    else:
        # Either catching up (queue non-empty) or some upstream down.
        hub_status = "catching_up"

    return {
        "hub_status": hub_status,
        "hub_version": HUB_VERSION,
        "last_sync": last_sync,
        "queue_depth": queue_depth,
        "power_state": power_state,
        "services": services,
        "degraded_features": _compute_degraded_features(services),
    }


def api_health_detailed():
    """Enhanced /health: check each dependency reachable."""
    import time
    out = {"status": "ok", "timestamp": int(time.time()), "timezone": TIMEZONE, "checks": {}}

    # Qdrant
    try:
        with urllib.request.urlopen(QDRANT_URL.rstrip("/") + "/", timeout=3) as resp:
            out["checks"]["qdrant"] = {"ok": resp.status == 200}
    except Exception as exc:
        out["checks"]["qdrant"] = {"ok": False, "error": str(exc)[:80]}
        out["status"] = "degraded"

    # Oxigraph
    try:
        with urllib.request.urlopen(OXIGRAPH_URL.rstrip("/") + "/", timeout=3) as resp:
            out["checks"]["oxigraph"] = {"ok": resp.status in (200, 404)}
    except Exception as exc:
        out["checks"]["oxigraph"] = {"ok": False, "error": str(exc)[:80]}
        out["status"] = "degraded"

    # Ollama (for embeddings)
    try:
        with urllib.request.urlopen(EMBED_OLLAMA_URL.rstrip("/") + "/", timeout=3) as resp:
            out["checks"]["ollama"] = {"ok": resp.status == 200}
    except Exception as exc:
        out["checks"]["ollama"] = {"ok": False, "error": str(exc)[:80]}
        out["status"] = "degraded"

    # gws CLI. Probed ONLY when a Google connector is allowed: `gws --version`
    # is a spawn too. Not connected is the normal customer state, so it is
    # reported and does NOT degrade health.
    if not (google_connector_allowed(GOOGLE_CALENDAR_CONSENT_ID)
            or google_connector_allowed(GOOGLE_GMAIL_CONSENT_ID)):
        out["checks"]["gws"] = {"ok": False, "not_connected": True}
    else:
        try:
            r = subprocess.run(
                [GWS_BIN, "--version"],
                capture_output=True, text=True, timeout=3, env=GWS_ENV,
            )
            out["checks"]["gws"] = {"ok": r.returncode == 0}
        except Exception as exc:
            out["checks"]["gws"] = {"ok": False, "error": str(exc)[:80]}
            out["status"] = "degraded"

    # ical-query.sh
    out["checks"]["ical_script"] = {"ok": os.path.exists(ICAL_SCRIPT)}
    if not out["checks"]["ical_script"]["ok"]:
        out["status"] = "degraded"

    # Privacy coverage (reader-side observability). Untagged fact/signal
    # nodes are hidden by the fail-closed L3 reader as unknown-privacy. A
    # non-zero count is exactly the number of facts being silently withheld
    # -- surface it so a mass-hide is diagnosable rather than invisible. The
    # startup backfill should drive this to 0; a persistent non-zero count
    # means a producer is emitting untagged facts (see the CM048
    # RelationshipSignal residual).
    #
    # 🔴 THIS COUNTER CANNOT SEE CM048's NODES, SO ITS ZERO IS NOT A CLEAN
    # BILL OF HEALTH. count_untagged asks
    #     ?node a pwg:<Type> . FILTER NOT EXISTS { ?node pwg:privacyLevel ?e }
    # against the DEFAULT graph. CM048's nodes fail that on three independent
    # axes, each measured on the box 2026-09-18 and each sufficient alone:
    #     type      pwg:RelationshipSignal 0   urn:ostler:RelationshipSignal 471
    #     predicate pwg:privacyLevel       0   urn:ostler:privacyLevel       471
    #     graph     default                0   named                        471
    # So it returns 0, and the note below then reads "all fact/signal nodes
    # carry a privacyLevel" -- the reassuring answer, produced by a query that
    # cannot reach the corpus it claims to have checked.
    #
    # The readers above are now filtered on the predicate the data ACTUALLY
    # carries, so the hiding this note describes is real for facts and
    # signals. The COUNTER is still blind, and fixing it is a change to
    # contact_syncer/backfill_privacy.py with its own control and its own
    # blast radius, so it is not being smuggled into this PR. It is recorded
    # here, with its numbers, so the next reader does not take the 0 at face
    # value the way this note previously invited.
    try:
        # Same dual-layout resolution as the startup backfill so this
        # reader-side coverage counter is not silently absent on a real Hub.
        _ensure_pipeline_on_path()
        from contact_syncer import backfill_privacy as _bf
        _untagged = _bf.count_untagged(OXIGRAPH_URL)
        _n = _untagged.get("total", 0)
        out["checks"]["privacy_coverage"] = {
            "ok": True,  # informational: does not degrade overall health
            "untagged_fact_nodes": _n,
            "by_type": {t: _untagged.get(t, 0) for t in ("PersonFact",
                                                         "RelationshipSignal")},
            "note": (
                f"{_n} fact/signal node(s) carry no privacyLevel and are "
                "hidden by the fail-closed reader; run the privacy backfill"
                if _n else "all fact/signal nodes carry a privacyLevel"
            ),
        }
    except Exception as exc:
        out["checks"]["privacy_coverage"] = {"ok": True, "error": str(exc)[:80]}

    return out


# ── Wiki hydration status endpoint (CM044 #624 Part B) ───────────────


_WIKI_PEOPLE_PAYLOAD = ["display_name", "given_name", "family_name",
                        "emails", "phones", "icloud_uid"]


def _wiki_people_count():
    """Customer-visible people in the Qdrant ``people`` collection, or None if
    unreachable.

    v1.0.121: counts the points that pass ``people_rules.is_countable_person``
    (the ONE definition of a person for counting, see people_rules.py), not
    the raw ``points_count``. The raw number also counted points for unnamed
    or nameless records, a designed difference from the graph that the walk's
    people_count_agreement then graded as a disagreement. This reads QDRANT
    ONLY, on purpose: the probe counts the graph with the same definition, and
    the two stores must agree independently. A point carries no merge state,
    so ``merged=False``; why that is sound is written beside the definition.

    None (unreachable or a broken page) is reported as 'pending', never
    'done': we must not claim contacts are loaded when we cannot see them.
    """
    base = QDRANT_URL.rstrip("/") + "/collections/people/points/scroll"
    n = 0
    offset = None
    try:
        for _ in range(10000):
            body = {"limit": 1000, "with_payload": _WIKI_PEOPLE_PAYLOAD,
                    "with_vector": False}
            if offset is not None:
                body["offset"] = offset
            req = urllib.request.Request(
                base, data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                result = json.loads(resp.read())["result"]
            for pt in result.get("points", []):
                p = pt.get("payload") or {}
                if is_countable_person(
                        p.get("display_name"), p.get("given_name"),
                        p.get("family_name"), p.get("emails") or [],
                        p.get("phones") or [],
                        has_card=bool((p.get("icloud_uid") or "").strip())):
                    n += 1
            offset = result.get("next_page_offset")
            if offset is None:
                return n
        return None
    except Exception:
        return None


def _wiki_triples_count():
    """Oxigraph total triple count, or None if unreachable."""
    try:
        rows = _sparql_select("SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?o }")
        return int(rows[0]["n"]) if rows else 0
    except Exception:
        return None


def _wiki_read_compiler_status():
    """Read the wiki compiler's hydration status file (CM044 Part A), or
    None if it is absent or unreadable. This is the cross-process read:
    the file was written by the containerised compiler onto the shared
    host path."""
    try:
        p = Path(WIKI_HYDRATION_STATUS_FILE)
        if not p.is_file():
            return None
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def _wiki_eta_seconds(eta_utc):
    """Seconds from now until eta_utc (clamped at 0), or None."""
    if not eta_utc:
        return None
    try:
        eta = datetime.fromisoformat(str(eta_utc).replace("Z", "+00:00"))
        # Derive "now" in the parsed value's own tz so this does not
        # depend on a module-level timezone import.
        now = datetime.now(eta.tzinfo)
        return max(0, int((eta - now).total_seconds()))
    except Exception:
        return None


# A conversation whose state.json has not moved for this long, and which has
# neither failed nor finished, is surfaced as "stalled" (a subset of running).
CONVERSATION_STALL_SECONDS = 30 * 60


def _conversation_state_is_complete(st):
    """True when CM048 finished the whole pipeline for this conversation.

    CM048 (processor.py, seed.py ``already_enriched``) never writes
    ``current_step == "completed"`` for a real run: it leaves current_step on
    the last step it entered (or back on ``00_raw`` after a re-entry) and
    records the finished work in ``completed_steps``. ``09_bundle`` in
    ``completed_steps`` is the only record that the full pipeline ran, so that
    is the completion signal; ``current_step == "completed"`` is kept for
    states written by older/other producers."""
    if st.get("current_step") == "completed":
        return True
    return "09_bundle" in (st.get("completed_steps") or [])


def _conversation_state_is_stalled(st, now):
    try:
        stamp = str(st.get("last_updated_at") or "").replace("Z", "+00:00")
        last = datetime.fromisoformat(stamp)
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        return (now - last).total_seconds() > CONVERSATION_STALL_SECONDS
    except Exception:
        return False


def _wiki_conversations_progress():
    """Aggregate CM048 conversation processing state.json files.

    failed beats completed beats running. ``stalled`` is a subset of
    ``running`` (no update for CONVERSATION_STALL_SECONDS); it is reported,
    never promoted to a failure, so in-progress work cannot raise
    needs_attention on its own."""
    dispatched = completed = failed = running = stalled = 0
    now = datetime.now(timezone.utc)
    retrying = gave_up = 0
    try:
        if PROCESSING_DIR.exists():
            for d in PROCESSING_DIR.iterdir():
                sf = d / "state.json"
                if not sf.is_file():
                    continue
                dispatched += 1
                try:
                    st = json.loads(sf.read_text())
                except Exception:
                    # An unreadable state file is in-flight, not a success.
                    running += 1
                    continue
                if st.get("failed_step"):
                    failed += 1
                    if _conversation_retry_status(d, st) == "gave_up":
                        gave_up += 1
                    else:
                        retrying += 1
                elif _conversation_state_is_complete(st):
                    completed += 1
                else:
                    running += 1
                    if _conversation_state_is_stalled(st, now):
                        stalled += 1
    except Exception:
        pass
    return {"dispatched": dispatched, "completed": completed,
            "failed": failed, "running": running, "stalled": stalled,
            "retrying": retrying, "gave_up": gave_up}


def api_hydration_status():
    """Composite first-run hydration status for the wiki panel (CM044 #624).

    Combines live data-source counts (Qdrant people, Oxigraph triples),
    the wiki compiler's own progress file (org / person LLM summaries),
    and the CM048 conversation-processing state into a per-phase view so
    the wiki homepage can show a calm, honest progress panel during the
    first build.

    Honesty rules (no fake spinners, no premature 'done'):
      * an upstream we cannot reach is 'pending', never 'done';
      * an empty Qdrant collection is 'pending', never 'done with 0';
      * a phase is only 'running' when there is real in-flight work
        (total > 0 and not yet finished) -- total == 0 stays 'pending';
      * conversation failures surface as 'needs_attention', not swallowed
        into 'pending'.

    The payload is non-PII by construction: counts, phase keys, states,
    and an ETA only. No names, no content.
    """
    phases = []

    # 1. Contacts -- Qdrant people collection. Binary: the collection
    #    either has points (done) or does not (pending). We cannot know a
    #    target count, so we never report a partial 'running' here.
    people = _wiki_people_count()
    phases.append({
        "key": "contacts",
        "state": "done" if (people or 0) > 0 else "pending",
        "count": people if people is not None else 0,
    })

    # 2. Graph -- Oxigraph triples. Same binary shape as contacts.
    triples = _wiki_triples_count()
    phases.append({
        "key": "graph",
        "state": "done" if (triples or 0) > 0 else "pending",
        "count": triples if triples is not None else 0,
    })

    # 3. AI summaries -- the wiki compiler's own progress file. This is
    #    the slow phase (per-org / per-person LLM prose) and the one that
    #    carries an ETA.
    comp = _wiki_read_compiler_status()
    ai = {"key": "ai_summaries", "done": 0, "total": 0,
          "eta_utc": None, "eta_seconds": None}
    if comp is None:
        ai["state"] = "pending"            # compiler has not started yet
    elif comp.get("complete"):
        # v1018-D007: a DONE phase must carry its numbers.
        #
        # This branch used to set the state and return without touching the
        # counters, so `done`/`total` kept the 0/0 the initialiser above gave
        # them. A phase that had summarised everything therefore reported
        # "done, 0 of 0" -- structurally incapable of saying otherwise, on
        # every completed run, for every customer.
        #
        # Measured on the founder box 2026-08-11: the endpoint returned
        # `{state: "done", done: 0, total: 0}` while the status file it had
        # just read held `stage_done: 80, stage_total: 80`, and 333
        # summary-bearing pages sat on disk. `overall_state` was "complete",
        # so the customer was told the work had finished AND shown a zero.
        #
        # `count` rather than only done/total because that is the shape the
        # other terminal phases use (contacts, graph) and what a reader of a
        # finished phase actually wants: how many, not a ratio that is now
        # always N of N.
        done = int(comp.get("stage_done", 0) or 0)
        total = int(comp.get("stage_total", 0) or 0)
        ai["done"], ai["total"] = done, total
        ai["count"] = done
        ai["state"] = "done"
    else:
        done = int(comp.get("stage_done", 0) or 0)
        total = int(comp.get("stage_total", 0) or 0)
        ai["done"], ai["total"] = done, total
        if total <= 0:
            ai["state"] = "pending"        # no fake spinner with total 0
        elif done >= total:
            # Board #2562-G, MEASURED on a walk box: the compiler's status
            # file reported stage_done == stage_total == 200 while `complete`
            # stayed unset, and this branch trusted `complete` EXCLUSIVELY --
            # the mirror image of v1018-D007 above (there the flag said done
            # and the numbers were ignored; here the numbers say done and the
            # flag is ignored). The phase read "running" forever at 200/200,
            # never reaching the `elif comp.get("complete")` branch above no
            # matter how long the compiler had actually been finished.
            # done >= total is unambiguous once total is a real positive
            # number (the total <= 0 branch above already excludes the "no
            # work yet" case), so it is trusted here exactly like the
            # explicit `complete` flag is trusted above -- the NUMBERS are
            # the honesty rule this function's own docstring promises; a
            # missing or late upstream flag must not override them.
            ai["count"] = done
            ai["state"] = "done"
        else:
            ai["state"] = "running"
            ai["eta_utc"] = comp.get("eta_utc")
            ai["eta_seconds"] = _wiki_eta_seconds(comp.get("eta_utc"))
    phases.append(ai)

    # 4. Conversations -- CM048 processing. Failures surface loudly.
    conv = _wiki_conversations_progress()
    # ``failed`` still counts every failed conversation. One that the retry
    # scheduler still has attempts left for (``retrying``) is work in flight,
    # not a customer problem; only a conversation that spent the cap (or a
    # producer that reports no retry split) raises needs_attention.
    unrecovered = conv["failed"] - conv.get("retrying", 0)
    if unrecovered > 0:
        conv_state = "needs_attention"
    elif conv.get("retrying", 0) > 0:
        conv_state = "running"
    elif conv["dispatched"] == 0:
        conv_state = "pending"
    elif conv["completed"] >= conv["dispatched"]:
        conv_state = "done"
    else:
        conv_state = "running"
    conv_phase = {"key": "conversations", "state": conv_state, **conv}
    if unrecovered > 0:
        conv_phase["message"] = CONVERSATION_RETRY_GAVE_UP_MESSAGE
    phases.append(conv_phase)

    # Overall. Contacts / graph / ai_summaries gate completion; the
    # conversations phase is surfaced but a pending (zero-dispatched)
    # conversations phase does NOT hold the panel open, because a fresh
    # box may legitimately have no conversations to process. An actively
    # running or failing conversations phase still shows through.
    by_key = {p["key"]: p["state"] for p in phases}
    gating = [by_key["contacts"], by_key["graph"], by_key["ai_summaries"]]
    if any(p["state"] == "needs_attention" for p in phases):
        overall = "needs_attention"
    elif all(s == "done" for s in gating) and by_key["conversations"] != "running":
        overall = "complete"
    elif any(p["state"] in ("running", "done") for p in phases):
        overall = "running"
    else:
        overall = "pending"

    # Board #2562-G (Andy's decision): one failed phase must never hide the
    # whole wiki. `overall_state` reads `needs_attention` the moment
    # conversations has ANY failure, which a customer's own mailbox/chat
    # history can produce at scale (10 of 17 dispatched, measured on a walk
    # box) with the wiki itself -- contacts, graph, ai_summaries -- fully
    # built underneath. `wiki_ready` answers the narrower, correct question
    # for gating the wiki frame: are the phases that actually BUILD the wiki
    # done, independent of conversations (which is surfaced, never
    # suppressed, but must not be a gate on content that is already there).
    wiki_ready = all(s == "done" for s in gating)

    return {
        "overall_state": overall,
        "wiki_ready": wiki_ready,
        "phases": phases,
        "generated_at": datetime.utcnow().isoformat() + "Z",
    }


_INTEREST_PRIVACY_KEYS = ("privacy_level", "privacy")


def _interest_privacy_verdict(it):
    """Verdict for one CM059 interest record, reading both level keys.

    Each key goes through ``pwg_privacy.provenance_verdict`` (so an
    unparseable value is ``unknown`` and withheld, per the 133 rule). The
    strictest verdict wins: l3, then unknown, then ok, then legacy_untagged.
    A non-dict record has no level on either key, as before.
    """
    raws = [it.get(k) if isinstance(it, dict) else None
            for k in _INTEREST_PRIVACY_KEYS]
    verdicts = [_level_verdict(raw) for raw in raws]
    for strict in ("l3", "unknown", "l0"):
        if strict in verdicts:
            return strict
    if "ok" in verdicts:
        return "ok"
    return "legacy_untagged"


def _level_verdict(raw):
    """One raw level's verdict. An unmigrated L0 is withheld through
    ``pwg_privacy.legacy_l0_guard`` (LEGACY); everything else is
    provenance_verdict's answer."""
    if pwg_privacy.legacy_l0_guard(raw):
        return "l0"
    return pwg_privacy.provenance_verdict(raw)


def api_preferences(domain=None, min_confidence=0.0, limit=0, polarity=None, destination=None):
    """Read the CM059 interest-profile artefact and return a flat, filtered,
    score-sorted list of interest records for the daemon's pwg_preferences
    tool.

    Read-only and degrades calm:
      * artefact absent  -> {"interests": [], "count": 0} with 200, never 5xx,
        so the daemon's tool returns "I don't have a preference profile yet"
        rather than erroring;
      * unreadable/corrupt artefact -> the same empty shape + a "degraded"
        flag and reason.

    Provenance is preserved verbatim: every record keeps its `sources`
    (platform provenance), `confidence`, `polarity` and `evidence` untouched.

    Filters (all optional, applied before the limit):
      * domain          - exact match on the record's `domain`
      * min_confidence  - keep records with confidence >= threshold
      * polarity        - "like" | "dislike"
    Sorted by `score` descending; `limit` (>0) truncates after sorting.
    """
    try:
        with open(INTEREST_PROFILE_PATH, encoding="utf-8") as fh:
            artefact = json.load(fh)
    except FileNotFoundError:
        return {"interests": [], "count": 0, "source_path": INTEREST_PROFILE_PATH}
    except Exception as exc:
        return {
            "interests": [],
            "count": 0,
            "degraded": True,
            "reason": str(exc)[:200],
            "source_path": INTEREST_PROFILE_PATH,
        }

    interests = artefact.get("interests", [])
    if not isinstance(interests, list):
        interests = []

    # GDPR Art. 9 special-category topics are never RETURNED (board row 2471).
    # The profile keeps them; this read-out withholds them, using the SAME
    # list the Front Page uses (sensitive_topics.py beside this file is
    # GENERATED from vendor/cm059_editor/compiler/sensitive_topics.py). If
    # the list cannot load, nothing is returned: fail closed, said out loud.
    try:
        import sensitive_topics as _art9
    except Exception as exc:  # noqa: BLE001
        return {
            "interests": [],
            "count": 0,
            "degraded": True,
            "reason": "special-category filter unavailable: " + str(exc)[:160],
            "source_path": INTEREST_PROFILE_PATH,
        }
    # Privacy gate, applied before the counts and the limit. A row is withheld
    # if EITHER the Art. 9 filter OR the per-interest level gate applies, and
    # is counted once (an Art. 9 hit is tallied as ``l3``). An interest record
    # is served only when ITS OWN level (privacy or privacy_level) parses to
    # L0/L1/L2, strictest of the two. An untagged
    # record is legacy_untagged: served, and counted so the response shows how
    # many have no readable level yet. An unparseable level is unknown: withheld.
    withheld = _new_withheld()
    visible = []
    for it in interests:
        if not isinstance(it, dict):
            _count_withheld(withheld, "unknown")
            continue
        if any(_art9.is_sensitive_topic(it.get(k))
               for k in ("subject", "name", "label", "title") if it.get(k)):
            withheld["l3"] += 1
            continue
        verdict = _interest_privacy_verdict(it)
        if _count_withheld(withheld, verdict, destination):
            visible.append(it)
    interests = visible

    if domain:
        interests = [it for it in interests if it.get("domain") == domain]
    if polarity:
        interests = [it for it in interests if it.get("polarity") == polarity]
    if min_confidence > 0.0:
        interests = [
            it for it in interests
            if float(it.get("confidence") or 0.0) >= min_confidence
        ]

    interests.sort(key=lambda it: float(it.get("score") or 0.0), reverse=True)
    if limit and limit > 0:
        interests = interests[:limit]

    return {
        "interests": interests,
        "count": len(interests),
        "withheld": _withheld_view(withheld),
        "legacy_untagged": withheld["legacy_untagged"],
        "generated_at": artefact.get("generated_at"),
        "schema_version": artefact.get("schema_version"),
    }


def _sparql_select_unscoped(sparql):
    """Like ``_sparql_select`` but WITHOUT the CM048 user-graph UNION scoper.

    The derived-preferences read names its own graph (the derived named graph),
    and ``_graph_scoped`` wraps the WHERE body in a UNION that would match an
    explicitly-named graph once per user graph in scope -- doubling every row.
    Store auth is injected by the ``ostler_store_auth`` .pth shim, same as
    ``_sparql_select``. Returns flat binding dicts ({var: value})."""
    req = urllib.request.Request(
        OXIGRAPH_URL.rstrip("/") + "/query",
        data=sparql.encode("utf-8"),
        headers={
            "Content-Type": "application/sparql-query",
            "Accept": "application/sparql-results+json",
        },
    )
    resp = _store_urlopen(req, timeout=30)
    data = json.loads(resp.read())
    return [{k: v["value"] for k, v in b.items()}
            for b in data.get("results", {}).get("bindings", [])]


# An in_progress derive record older than this has stopped moving (a killed
# pass). Mirrors STALE_AFTER_S in vendor/doctor/agent/derived_preferences_status.py.
_DERIVE_STALE_AFTER_S = 3 * 3600


def _derive_pass_stale():
    """True when the derive runner's status file says a pass is in progress and
    its last stamp is more than _DERIVE_STALE_AFTER_S old, or has no usable
    stamp. Any other state, or no file, is not stale."""
    base = os.environ.get("OSTLER_DIR") or os.path.expanduser("~/.ostler")
    try:
        rec = json.loads(Path(base, "state", "derived-preferences.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - no file or unreadable: not a stale pass
        return False
    if not isinstance(rec, dict) or rec.get("outcome") != "in_progress":
        return False
    prog = rec.get("progress") if isinstance(rec.get("progress"), dict) else {}
    stamp = _retry_parse_iso(prog.get("updated_at")) or _retry_parse_iso(prog.get("started_at")) \
        or _retry_parse_iso(rec.get("last_run_at"))
    if stamp is None:
        return True
    return datetime.now(timezone.utc) - stamp > timedelta(seconds=_DERIVE_STALE_AFTER_S)


def _still_learning_note():
    """While no derived preference is served yet (the first pass runs for tens
    of minutes on a fresh box), say how many interests the profile holds so
    the page is never blank. Counts the same non-sensitive records
    api_preferences() serves. A pass that was killed part-way is reported as
    stale, not as still learning."""
    prof = api_preferences()
    n = 0 if prof.get("degraded") else int(prof.get("count") or 0)
    if _derive_pass_stale():
        return {"status": "stale", "interests_so_far": n,
                "text": "Last preferences pass did not finish"}
    return {"interests_so_far": n, "text": f"Still learning: {n} interests found so far"}


def api_preferences_derived(limit=8, min_confidence=0.4, tier=None, destination=None):
    """GET /api/v1/preferences/derived -- derived affinities ("What you like")
    from the derived named graph; see _api_preferences_derived_core. An empty
    answer also carries ``still_learning`` (see _still_learning_note)."""
    if os.environ.get("OSTLER_DERIVED_PREFERENCES_ENABLED", "").lower() in {"0", "false", "no"}:
        return {"generated_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                "items": [], "degraded": False, "disabled": True,
                "disabled_reason": "Derived preferences are disabled in this release."}
    result = _api_preferences_derived_core(limit=limit, min_confidence=min_confidence, tier=tier,
                                           destination=destination)
    if not result.get("items"):
        result["still_learning"] = _still_learning_note()
    return result


def _api_preferences_derived_core(limit=8, min_confidence=0.4, tier=None,
                                  destination=None):
    """GET /api/v1/preferences/derived -- derived affinities ("What you like")
    from the derived named graph, built through the CM019 producer builder
    (vendored verbatim in derived_preferences.py beside this file).

    Read-only; ALWAYS returns 200 with a ``degraded`` flag on any failure
    (silent-empty rule), never 5xx. An absent/empty derived graph degrades with
    a reason rather than returning a healthy-looking empty list."""
    import os as _os
    import sys as _sys
    _ts = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        # Sibling module; the server's own dir is on sys.path (run as a script),
        # but insert it explicitly so a test harness importing the handler also
        # resolves it. A normal import registers it in sys.modules, which the
        # @dataclass machinery needs under `from __future__ import annotations`.
        _d = _os.path.dirname(_os.path.abspath(__file__))
        if _d not in _sys.path:
            _sys.path.insert(0, _d)
        import derived_preferences as _dp
    except Exception as exc:  # noqa: BLE001
        return {"generated_at": _ts, "items": [], "degraded": True,
                "cannot_check": "derived module unavailable: " + type(exc).__name__}
    reader = _dp.DerivedGraphReader(_sparql_select_unscoped, destination=destination)
    return _dp.build_derived_preferences_response(
        reader, USER_ID, limit=limit, min_confidence=min_confidence, tier=tier)


# ----------------------------------------------------------------------
# Slow-request instrumentation (v1.0.121 batch-2).
#
# The access log is suppressed (Handler.log_message), so when the assistant's
# pwg_people tool hit its 15s timeout on 5 of 10 chat openings there was no
# record of WHY the server was slow. A request slower than the threshold now
# writes ONE line to stdout (launchd points that at ical-server.log); a fast
# request writes nothing. The line carries the route TEMPLATE and numbers
# only: never a query string, a body, a name, a slug or any identifier.
# ----------------------------------------------------------------------
_SLOW_REQUEST_DEFAULT_S = 2.0
_inflight_lock = threading.Lock()
_inflight_count = 0
_req_ctx = threading.local()

# Dynamic route shapes -> template. Anything with an identifier in it MUST be
# listed here: _route_template fails closed, so an unlisted dynamic route logs
# as /api/v1/<resource>/{masked}, never with the identifier.
_ROUTE_TEMPLATES = (
    (re.compile(r"^/api/v1/people/[^/]+/(enrichment|forget|minor|suppress-suggestions)$"),
     r"/api/v1/people/{slug}/\1"),
    (re.compile(r"^/api/v1/people/[^/]+/minor-suggestion/dismiss$"),
     "/api/v1/people/{slug}/minor-suggestion/dismiss"),
    (re.compile(r"^/api/v1/person/[^/]+/timeline$"), "/api/v1/person/{slug}/timeline"),
    (re.compile(r"^/api/v1/topics/[^/]+/mentions$"), "/api/v1/topics/{topic}/mentions"),
    (re.compile(r"^/api/v1/conversation/[^/]+/speakers$"), "/api/v1/conversation/{id}/speakers"),
    (re.compile(r"^/api/v1/conversation/status/[^/]+$"), "/api/v1/conversation/status/{id}"),
    (re.compile(r"^/api/v1/memory/assert/pending/[^/]+$"), "/api/v1/memory/assert/pending/{id}"),
    (re.compile(r"^/api/v1/memory/correct/[^/]+$"), "/api/v1/memory/correct/{id}"),
)

# Every STATIC route the Handler serves (no identifier in any of them). A path
# is printed verbatim ONLY if the whole path is in this set. Adding a static
# route to the Handler without listing it here only loses detail in the log
# (it is masked); it can never leak.
_STATIC_ROUTES = frozenset({
    "/", "/health", "/email", "/calendar", "/calendar/today",
    "/people", "/people/search", "/people/context", "/people/stale",
    "/people/recent", "/people/birthdays",
    "/api/v1/people", "/api/v1/people/search", "/api/v1/people/context",
    "/api/v1/people/stale", "/api/v1/people/recent", "/api/v1/people/birthdays",
    "/api/v1/calendar", "/api/v1/calendar/today",
    "/api/v1/browsing/search", "/api/v1/email/recent", "/api/v1/minors",
    "/api/v1/minors/suggestions", "/api/v1/suggestions", "/api/v1/meeting/upcoming",
    "/api/v1/timeline", "/api/v1/health/day", "/api/v1/contacts/diff",
    "/api/v1/coach/recent", "/api/v1/memory", "/api/v1/employer",
    "/api/v1/hub/health", "/api/v1/hydration/status", "/api/v1/decisions",
    "/api/v1/topics", "/api/v1/commitments", "/api/v1/reply-debt",
    "/api/v1/recording/active", "/api/v1/preferences",
    "/api/v1/preferences/derived", "/api/v1/conversation/process",
    "/api/v1/conversation/upload-part", "/api/v1/conversation/retry-failed",
    "/api/v1/speakers/identify", "/api/v1/speakers/correct",
    "/api/v1/ingest/ios", "/api/v1/subscription/receipt",
    "/api/safari/ingest", "/api/safari/save", "/api/v1/memory/assert",
})
_KNOWN_RESOURCES = frozenset(
    (p.split("/")[3] if p.startswith("/api/v1/") and len(p.split("/")) > 3
     else p.split("/")[1])
    for p in _STATIC_ROUTES) - {""}


def _route_template(path):
    """Path -> route template with no identifier in it, failing CLOSED.

    1. a known dynamic shape -> its template;
    2. the WHOLE path is a known static route -> printed as is;
    3. anything else -> /api/v1/<first resource segment>/{masked} (or
       /{masked} when even that segment is not a known resource).
    No per-segment guessing: a single-word slug is indistinguishable from a
    resource name, so nothing outside the two lists above is ever printed.
    The query string is never passed in (callers hand over the path only)."""
    for rx, tpl in _ROUTE_TEMPLATES:
        m = rx.match(path)
        if m:
            return m.expand(tpl)
    if path in _STATIC_ROUTES:
        return path
    segs = [x for x in path.split("/") if x]
    if segs[:2] == ["api", "v1"]:
        res, prefix = (segs[2] if len(segs) > 2 else ""), "/api/v1/"
    else:
        res, prefix = (segs[0] if segs else ""), "/"
    if res in _KNOWN_RESOURCES:
        return prefix + res + "/{masked}"
    return prefix + "{masked}"


def _slow_request_threshold_s():
    try:
        return float(os.environ.get("OSTLER_ICAL_SLOW_REQUEST_S", _SLOW_REQUEST_DEFAULT_S))
    except (TypeError, ValueError):
        return _SLOW_REQUEST_DEFAULT_S


def _store_kind_for_url(url):
    for kind, base in (("embed", EMBED_OLLAMA_URL), ("qdrant", QDRANT_URL),
                       ("oxigraph", OXIGRAPH_URL)):
        if base and url.startswith(str(base).rstrip("/")):
            return kind
    return None


def _store_urlopen(req, *args, **kwargs):
    """urllib.request.urlopen, plus per-request qdrant/oxigraph/embed timing
    (time to response headers) for the slow-request line. Same behaviour and
    same exceptions as urlopen; the timing is only recorded."""
    t0 = time.monotonic()
    try:
        return urllib.request.urlopen(req, *args, **kwargs)
    finally:
        try:
            store = getattr(_req_ctx, "store", None)
            if store is not None:
                kind = _store_kind_for_url(str(getattr(req, "full_url", req)))
                if kind:
                    store[kind] += time.monotonic() - t0
        except Exception:
            pass


def _instrumented(fn):
    """Wrap a Handler.do_* method: count in-flight requests and emit the
    slow-request line when it ran longer than the threshold."""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        global _inflight_count
        t0 = time.monotonic()
        _req_ctx.store = {"qdrant": 0.0, "oxigraph": 0.0, "embed": 0.0}
        self._ical_status = None
        with _inflight_lock:
            _inflight_count += 1
            at_start = _inflight_count
        try:
            return fn(self, *args, **kwargs)
        finally:
            with _inflight_lock:
                at_end = _inflight_count
                _inflight_count -= 1
            try:
                dur = time.monotonic() - t0
                if dur > _slow_request_threshold_s():
                    st = _req_ctx.store
                    print(
                        "[slow-request] route=%s method=%s status=%s duration_s=%.3f "
                        "inflight_start=%d inflight_end=%d "
                        "qdrant_s=%.3f oxigraph_s=%.3f embed_s=%.3f" % (
                            _route_template(urlparse(self.path).path),
                            fn.__name__[3:], self._ical_status, dur,
                            at_start, at_end,
                            st["qdrant"], st["oxigraph"], st["embed"]),
                        flush=True)
            except Exception:
                pass
            _req_ctx.store = None
    return wrapper


def _is_loopback_client(client_address):
    """True when the HTTP peer is this Mac's loopback (127.0.0.0/8 or ::1)."""
    import ipaddress
    try:
        host = client_address[0]
        return ipaddress.ip_address(str(host).split("%", 1)[0]).is_loopback
    except (TypeError, ValueError, IndexError):
        return False


class Handler(BaseHTTPRequestHandler):
    # Destination of the current request (Archie, 2026-11-17). Undeclared or
    # unknown = cloud (fail closed). Set per request in do_GET and do_POST.
    _destination = pwg_privacy.DEFAULT_DESTINATION

    def log_message(self, format, *args):
        pass

    def end_headers(self):
        # Every route response is tagged with the destination it was served for.
        self.send_header("X-Ostler-Served-For", self._destination)
        super().end_headers()

    def _declare_destination(self, parsed):
        # Header only (Archie 2026-11-17). A ``?destination=`` query string is
        # IGNORED, never an error: a browser page can GET loopback with a query
        # string and no CORS preflight, so a query value would be a drive-by
        # owner_local claim. A custom header forces a preflight. ``parsed`` is
        # kept in the signature for the callers and deliberately unread.
        declared = self.headers.get("X-Ostler-Destination")
        dest = pwg_privacy.resolve_destination(declared)
        # owner_local serves L3 (labelled). A request can only claim it from
        # this Mac's loopback: a remote caller declaring owner_local is read
        # as unknown (strictest row), so L3 never leaves the box on a header.
        if dest == pwg_privacy.OWNER_LOCAL and not _is_loopback_client(self.client_address):
            dest = pwg_privacy.DEFAULT_DESTINATION
        self._destination = dest

    def send_response(self, code, message=None):
        self._ical_status = code
        super().send_response(code, message)

    # ── Security guards (v1.0.10 lockdown) ───────────────────────────────
    def _send_guard_error(self, code, message):
        """Emit a small JSON error for a rejected request and return."""
        body = json.dumps({"error": message}).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        # HEAD has no body; GET/POST/OPTIONS do.
        if self.command != "HEAD":
            self.wfile.write(body)

    def _host_allowed(self):
        """Reject Host headers that are not this loopback service.

        Defeats DNS-rebind: BaseHTTPRequestHandler performs no Host
        validation, so a browser coerced into resolving an attacker
        hostname to 127.0.0.1 would otherwise reach us with that hostname
        in Host. Only 127.0.0.1 / localhost / ::1 (any port, or none) pass.
        The operator-configured bind host is also accepted so an explicit
        OSTLER_API_BIND still works.
        """
        raw = self.headers.get("Host")
        if not raw:
            # HTTP/1.0 clients may omit Host entirely; that cannot be a
            # rebind (no hostname was resolved), so allow it.
            return True
        # Strip the port. Bracketed IPv6 keeps its brackets ([::1]:8089).
        # Case-folded so `Host: LocalHost` (or a mixed-case IPv6 literal) is
        # not spuriously 403'd.
        host = raw.strip()
        if host.startswith("["):
            hostname = host.split("]")[0] + "]"
        else:
            hostname = host.rsplit(":", 1)[0] if ":" in host else host
        hostname = hostname.lower()
        allowed = set(_ALLOWED_HOST_NAMES)
        bind = os.environ.get("OSTLER_API_BIND", "127.0.0.1").strip().lower()
        if bind and bind != "0.0.0.0":
            allowed.add(bind)
        return hostname in allowed

    def _presented_token(self):
        """Pull the caller's service token from either accepted header."""
        auth = (self.headers.get("Authorization") or "").strip()
        if auth:
            parts = auth.split(None, 1)
            if len(parts) == 2 and parts[0].lower() == "bearer":
                return parts[1].strip()
        xhdr = (self.headers.get("X-Ostler-Service") or "").strip()
        if xhdr:
            return xhdr
        return ""

    def _authorized(self):
        """True iff this request may proceed to a non-public endpoint.

        Constant-time compare against the configured token. Fails closed
        when no token is configured -- there is no environment escape
        hatch (a plist-writable opt-out would defeat the auth)."""
        expected = _expected_service_token()
        if not expected:
            # No server-side token -> misconfiguration. Fail CLOSED,
            # unconditionally. Never serve non-public data without a token.
            return False
        presented = self._presented_token()
        if not presented:
            return False
        return hmac.compare_digest(presented, expected)

    def _is_public_get(self, path):
        return path in _PUBLIC_GET_PATHS

    def _guard(self, method, path):
        """Run the Host allowlist + service-token check before any route
        dispatch. Returns True if the request may proceed; otherwise emits
        the appropriate 403/401 response and returns False.

        `path` is the request path (already alias-normalised for GET).
        `method` is "GET" | "POST" | "OPTIONS"."""
        if not self._host_allowed():
            self._send_guard_error(403, "Forbidden: host not allowed")
            return False
        # Public, PII-free, write-free routes skip the token check so the
        # Doctor proxy liveness probe and the browser hydration-panel poll
        # keep working even before the token is provisioned.
        if method == "GET" and self._is_public_get(path):
            return True
        if method == "OPTIONS" and path == "/api/v1/hydration/status":
            # CORS preflight for the public hydration poll -- browsers never
            # attach the Authorization header to a preflight, so it must be
            # allowed through the token gate (the actual GET is public too).
            return True
        if not self._authorized():
            self._send_guard_error(401, "Unauthorized: missing or invalid service token")
            return False
        return True

    def _send_hydration_cors(self):
        """Emit Access-Control-Allow-Origin for the hydration route ONLY.

        The request Origin is reflected back only when it is in the
        allowlist (wiki + Tauri Hub webview). Scoped to this single route
        so no other endpoint leaks CORS -- a guard test asserts exactly
        that.
        """
        origin = self.headers.get("Origin")
        if origin in WIKI_HYDRATION_ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    @_instrumented
    def do_OPTIONS(self):
        # Preflight support for the hydration route (browsers may send it
        # if a custom header ever creeps into the fetch). Other paths get
        # a plain 405 with no CORS headers.
        parsed = urlparse(self.path)
        if not self._guard("OPTIONS", parsed.path):
            return
        if parsed.path == "/api/v1/hydration/status":
            self.send_response(204)
            self._send_hydration_cors()
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()
            return
        self.send_response(405)
        self.end_headers()

    # Map /api/v1/... paths the iOS app calls to the legacy unprefixed
    # paths so existing handler blocks serve both. Legacy callers keep
    # working; CM031 (PWG Companion) gets its versioned URLs.
    _VERSIONED_TO_LEGACY = {
        "/api/v1/people":           "/people",
        "/api/v1/people/search":    "/people/search",
        "/api/v1/people/context":   "/people/context",
        "/api/v1/people/stale":     "/people/stale",
        "/api/v1/people/recent":    "/people/recent",
        "/api/v1/people/birthdays": "/people/birthdays",
        "/api/v1/calendar":         "/calendar",
        "/api/v1/calendar/today":   "/calendar/today",
    }

    _POST_ONLY_PATHS = frozenset({
        "/api/v1/speakers/identify",
        "/api/v1/speakers/correct",
        "/api/v1/conversation/upload-part",
        "/api/safari/ingest",
        "/api/safari/save",
    })
    _FORGET_PATH_RE = re.compile(r"^/api/v1/people/[^/]+/forget$")

    @classmethod
    def _is_post_only_path(cls, path):
        return path in cls._POST_ONLY_PATHS or bool(cls._FORGET_PATH_RE.match(path))

    @_instrumented
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in self._VERSIONED_TO_LEGACY:
            parsed = parsed._replace(path=self._VERSIONED_TO_LEGACY[parsed.path])
        self._declare_destination(parsed)

        # Host allowlist + service-token auth BEFORE any route dispatch.
        if not self._guard("GET", parsed.path):
            return

        if parsed.path == "/health":
            # Bare /health is public (liveness for the Doctor proxy). The
            # detailed=1 variant leaks per-instance dependency reachability
            # (Qdrant/Oxigraph/Ollama) and the untagged-fact-node count, so
            # it is gated behind the service token like any other non-public
            # surface.
            detailed = parse_qs(parsed.query).get("detailed", ["0"])[0] in ("1", "true")
            if detailed and not self._authorized():
                self._send_guard_error(
                    401, "Unauthorized: detailed health requires the service token"
                )
                return
            try:
                result = api_health_detailed() if detailed else {"status": "ok"}
            except Exception as exc:
                result = {"status": "error", "error": str(exc)}
            status_code = 200 if result.get("status") == "ok" else 503 if result.get("status") == "error" else 200
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path.startswith("/email"):
            params = parse_qs(parsed.query)
            query = params.get("q", ["is:unread"])[0]
            max_results, err = _safe_int(params, "max", 10)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return

            result = query_gmail(query, max_results)

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path.startswith("/calendar"):
            params = parse_qs(parsed.query)
            days, err = _safe_int(params, "days", 7)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            if parsed.path == "/calendar/today":
                days = 1

            status, result = build_calendar_response(days)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/people":
            params = parse_qs(parsed.query)
            sort = params.get("sort", [None])[0]
            status = 200
            try:
                result = people_list(sort=sort)
            except Exception as e:
                result = {"people": [], "total": 0, "degraded": True,
                          "reason": str(e), "error": str(e)}
            if _page_wanted(params) and isinstance(result.get("people"), list):
                everyone = result["people"]
                page, meta, perr = _paginate(
                    everyone, params,
                    _page_version(everyone, lambda p: str(p.get("id", ""))
                                  if isinstance(p, dict) else str(p)))
                if perr:
                    result, status = perr
                else:
                    result = dict(result, people=page, **meta)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/api/v1/browsing/search":
            params = parse_qs(parsed.query)
            limit, err = _safe_int(params, "limit", 10)
            days, err2 = _safe_int(params, "days", 0)
            if err or err2:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err or err2).encode())
                return
            try:
                result, status = api_browsing_search(
                    params.get("q", [""])[0], days, limit)
            except Exception as exc:
                result, status = {"error": str(exc)}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/people/search":
            params = parse_qs(parsed.query)
            q = params.get("q", [""])[0]
            if not q:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": "Missing ?q= parameter"}).encode())
                return
            limit, err = _safe_int(params, "limit", 5)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            try:
                result = people_search(q, limit=limit, destination=self._destination)
            except Exception as e:
                result = {"results": [], "count": 0, "query": q,
                          "degraded": True, "reason": str(e), "error": str(e)}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/people/context":
            params = parse_qs(parsed.query)
            name = params.get("name", [""])[0]
            if not name:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": "Missing ?name= parameter"}).encode())
                return
            try:
                result = person_context(name, destination=self._destination)
            except Exception as e:
                result = {"query": name, "found": False,
                          "degraded": True, "reason": str(e), "error": str(e)}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/people/stale":
            params = parse_qs(parsed.query)
            months, err = _safe_int(params, "months", 3)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            limit, err = _safe_int(params, "limit", 5)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            try:
                result = people_stale(months=months, limit=limit)
            except Exception as e:
                result = {"contacts": [], "degraded": True, "reason": str(e), "error": str(e)}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/people/recent":
            params = parse_qs(parsed.query)
            days, err = _safe_int(params, "days", 7)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            limit, err = _safe_int(params, "limit", 5)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            try:
                result = people_recent(days=days, limit=limit)
            except Exception as e:
                result = {"contacts": [], "degraded": True, "reason": str(e), "error": str(e)}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/people/birthdays":
            params = parse_qs(parsed.query)
            days, err = _safe_int(params, "days", 7)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            try:
                result = people_birthdays(days=days)
            except Exception as e:
                result = {"people": [], "degraded": True, "reason": str(e), "error": str(e)}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/api/v1/email/recent":
            params = parse_qs(parsed.query)
            hours, err = _safe_int(params, "hours", 24)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            limit, err = _safe_int(params, "limit", 20)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            try:
                status, result = fetch_recent_emails(hours=hours, limit=limit)
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode())
                return
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path in ("/api/v1/minors", "/api/v1/minors/suggestions"):
            try:
                if parsed.path == "/api/v1/minors":
                    result, status = api_minors_list()
                else:
                    result, status = api_minors_suggestions()
            except Exception as exc:
                result, status = {"error": type(exc).__name__}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/api/v1/suggestions":
            try:
                result = api_suggestions()
            except Exception as exc:
                result = {"birthdays": [], "stale_contacts": [], "recent_meetings": [],
                          "degraded": True, "reason": str(exc), "error": str(exc)}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Pre-meeting brief endpoint. Read-only; degrades to
        # meetings=[] on People Graph failure rather than 5xx so the
        # iOS notification surface and the cron sender can keep
        # polling without raising the operator-visible Hub-offline
        # pill on a transient Oxigraph blip.
        if parsed.path == "/api/v1/meeting/upcoming":
            params = parse_qs(parsed.query)
            within_minutes, err = _safe_int(params, "within_minutes", 120)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            try:
                result = api_meeting_upcoming(within_minutes=within_minutes,
                                              destination=self._destination)
            except Exception as exc:
                result = {
                    "meetings": [],
                    "within_minutes": within_minutes,
                    "degraded": True,
                    "reason": str(exc)[:200],
                }
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/api/v1/timeline":
            params = parse_qs(parsed.query)
            days, err = _safe_int(params, "days", 7)
            if not err:
                past_days, err = _safe_int(params, "past_days", 730)
            if not err:
                limit, err = _safe_int(params, "limit", 200)
            before = after = None
            if not err:
                before, err = _safe_iso_day(params, "before")
            if not err:
                after, err = _safe_iso_day(params, "after")
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            try:
                outbound = (params.get("outbound") or [""])[0].strip().lower() in (
                    "1", "true", "yes")
                result = api_timeline(days=days, past_days=past_days,
                                      limit=limit, before=before, after=after,
                                      outbound=outbound,
                                      destination=self._destination)
            except Exception as exc:
                # `entries` mirrors `items` per the iOS ServerTimelineResponse
                # decoder (F-1, 2026-05-27). Without it the Companion drops
                # straight to its hard-error path instead of the soft-degraded
                # empty state.
                result = {"items": [], "entries": [], "days": days, "count": 0,
                          "degraded": True, "reason": str(exc), "error": str(exc)}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Health x life-context join (#680): a day's physiology + that
        # day's context. Default date = today (UTC). Help, not score.
        if parsed.path == "/api/v1/health/day":
            params = parse_qs(parsed.query)
            date = params.get("date", [datetime.utcnow().strftime("%Y-%m-%d")])[0]
            try:
                result, status = api_health_day(date)
            except Exception as exc:
                result, status = {"date": date, "physiology": {},
                                  "context": {"meetings": []}, "has_data": False,
                                  "degraded": True, "reason": str(exc),
                                  "error": str(exc)}, 200
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Tidy Contacts report (#588): read-only contact-hygiene findings.
        if parsed.path == "/api/v1/contacts/diff":
            try:
                result = api_contacts_diff()
            except Exception as exc:
                result = {"schema_version": 1, "total_persons": 0,
                          "counts": {}, "items": [],
                          "degraded": True, "reason": str(exc), "error": str(exc)}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Coach recent observations (CM048 tier 3)
        if parsed.path == "/api/v1/coach/recent":
            params = parse_qs(parsed.query)
            # user_id is required (rebrand sweep PR-2 / audit P1-6).
            # Previously coach_recent silently defaulted to "andy"; on
            # a customer Hub that scopes the query to a non-existent
            # user and returns empty without warning.
            user_id_values = params.get("user_id") or []
            user_id = user_id_values[0].strip() if user_id_values else ""
            if not user_id:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({
                    "error": "user_id query parameter is required",
                }).encode())
                return
            hours, err = _safe_int(params, "hours", 168)  # default 7 days
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            limit, err = _safe_int(params, "limit", 10)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            try:
                result = coach_recent(
                    user_id=user_id, hours=hours, limit=limit
                )
            except Exception as exc:
                print(f"ERROR: /api/v1/coach/recent failed: {exc}",
                      file=sys.stderr, flush=True)
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(exc)}).encode())
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Memory tab: list facts about the user (CM031 iOS Companion
        # v1.0 LB). Never 5xx -- api_memory_list returns the degraded
        # shape on any upstream failure so the iOS Memory tab can pick
        # between empty-state and degraded-banner UX.
        if parsed.path.startswith("/api/v1/memory/assert/pending/"):
            try:
                result, status = api_memory_assert_pending(
                    parsed.path.rsplit("/", 1)[-1])
            except Exception as exc:
                result, status = {"error": type(exc).__name__}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/api/v1/memory":
            try:
                result = api_memory_list(destination=self._destination)
            except Exception as exc:
                result = {
                    "facts": [],
                    "count": 0,
                    "degraded": True,
                    "reason": f"unexpected_error: {exc}",
                }
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Deterministic current-employer resolution for the operator.
        # The daily-brief agent calls this instead of guessing an
        # employer from the flat fact list. Never 5xx: returns
        # {"found": false} when there is no evidence.
        if parsed.path == "/api/v1/employer":
            result = _current_employer_safe(outbound=True, destination=self._destination)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Hub health endpoint (HR015 Hub portability). Must never 5xx;
        # on catastrophic failure we fall through to offline_local so the
        # iOS pill can still make a decision.
        if parsed.path == "/api/v1/hub/health":
            try:
                result = api_hub_health()
            except Exception as exc:
                result = {
                    "hub_status": "offline_local",
                    "hub_version": HUB_VERSION,
                    "last_sync": None,
                    "queue_depth": 0,
                    "power_state": "unknown",
                    "services": {},
                    "degraded_features": [],
                    "error": str(exc)[:200],
                }
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Wiki first-run hydration panel (CM044 #624). Reachable through
        # the Doctor auth proxy at /api/v1/* (add to DOCTOR_PROXY_PATHS).
        # CORS is emitted on this route only, allowlisted to the wiki and
        # Tauri Hub origins. Degrades calm: any failure returns a pending
        # payload with 200 so the panel never breaks the homepage.
        if parsed.path == "/api/v1/hydration/status":
            try:
                result = api_hydration_status()
            except Exception as exc:
                result = {"overall_state": "pending", "phases": [],
                          "error": str(exc)[:200]}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._send_hydration_cors()
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # By exact person URI (no slug resolution, so no slug 409).
        # GET /api/v1/people/timeline?uri=<person_uri>&limit=N&days=N
        if parsed.path == "/api/v1/people/timeline":
            params = parse_qs(parsed.query)
            uri = (params.get("uri", [""])[0] or "").strip()
            try:
                limit = int(params.get("limit", ["50"])[0])
            except (ValueError, TypeError):
                limit = 50
            days_raw = params.get("days", [None])[0]
            try:
                days = int(days_raw) if days_raw is not None else None
            except (ValueError, TypeError):
                days = None
            result, status = person_timeline_by_uri(uri, limit=limit, days=days,
                                                    destination=self._destination)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return
        # Unified cross-channel relationship timeline for one person.
        # GET /api/v1/person/{slug}/timeline?limit=N&days=N
        if (parsed.path.startswith("/api/v1/person/")
                and parsed.path.endswith("/timeline")):
            slug = parsed.path[len("/api/v1/person/"):-len("/timeline")]
            params = parse_qs(parsed.query)
            try:
                limit = int(params.get("limit", ["50"])[0])
            except (ValueError, TypeError):
                limit = 50
            days_raw = params.get("days", [None])[0]
            days = None
            if days_raw is not None:
                try:
                    days = int(days_raw)
                except (ValueError, TypeError):
                    days = None
            try:
                result, status = person_timeline(slug, limit=limit, days=days,
                                                 destination=self._destination)
            except Exception as exc:
                result, status = {
                    "found": False,
                    "degraded": True,
                    "reason": str(exc),
                    "error": str(exc),
                }, 503
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return
        # ── Moat read endpoints (v1.0.1) ────────────────────────────────
        # Read-only graph queries backing the daemon recall tools. Each
        # wraps its handler in a try/except so a handler bug degrades to a
        # 503 JSON body rather than leaking a 500/stack to the client.
        # NOTE: these /api/v1/* paths need DOCTOR_PROXY_PATHS entries so the
        # daemon can reach them through the Doctor auth proxy.
        # GET /api/v1/decisions?about=<slug>&q=<text>&limit=N
        if parsed.path == "/api/v1/decisions":
            params = parse_qs(parsed.query)
            limit, err = _moat_limit(params)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            about = params.get("about", [None])[0]
            query = params.get("q", [None])[0]
            try:
                result, status = decisions_list(
                    about=about, query=query, limit=limit,
                    destination=self._destination,
                )
            except Exception as exc:
                result, status = {
                    "decisions": [], "count": 0, "degraded": True,
                    "reason": str(exc)[:200],
                }, 503
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # GET /api/v1/topics/<slug>/mentions  (checked before the bare
        # /api/v1/topics list so the longer path wins).
        if (parsed.path.startswith("/api/v1/topics/")
                and parsed.path.endswith("/mentions")):
            slug = parsed.path[len("/api/v1/topics/"):-len("/mentions")]
            params = parse_qs(parsed.query)
            limit, err = _moat_limit(params)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            try:
                result, status = topic_mentions(slug, limit=limit)
            except Exception as exc:
                result, status = {
                    "slug": slug, "mentions": [], "count": 0,
                    "degraded": True, "reason": str(exc)[:200],
                }, 503
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # GET /api/v1/topics?q=<text>&limit=N
        if parsed.path == "/api/v1/topics":
            params = parse_qs(parsed.query)
            limit, err = _moat_limit(params)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            query = params.get("q", [None])[0]
            try:
                result, status = topics_list(query=query, limit=limit,
                                             destination=self._destination)
            except Exception as exc:
                result, status = {
                    "topics": [], "count": 0, "degraded": True,
                    "reason": str(exc)[:200],
                }, 503
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # GET /api/v1/commitments?owner=<user|other>&due_before=<iso>&status=open&limit=N
        if parsed.path == "/api/v1/commitments":
            params = parse_qs(parsed.query)
            limit, err = _moat_limit(params)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            owner = params.get("owner", [None])[0]
            due_before = params.get("due_before", [None])[0]
            status_param = params.get("status", ["open"])[0]
            try:
                result, status = commitments_list(
                    owner=owner, due_before=due_before,
                    status=status_param, limit=limit,
                    destination=self._destination,
                )
            except Exception as exc:
                result, status = {
                    "commitments": [], "count": 0, "degraded": True,
                    "reason": str(exc)[:200],
                }, 503
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # GET /api/v1/reply-debt?limit=N&threshold_hours=F&lookback_days=N&include_group=0|1
        # The daily-brief headline: "you owe a reply to N people". Read-only;
        # degrades to {count:0, debts:[], degraded:true} when the CM048
        # detector / its snapshot is not reachable so the brief omits the line
        # rather than going red. (CM048 reply-debt detector, JTBD#1.)
        if parsed.path == "/api/v1/reply-debt":
            params = parse_qs(parsed.query)
            limit, err = _safe_int(params, "limit", 50)
            if not err:
                lookback_days, err = _safe_int(params, "lookback_days", 90)
            threshold_hours = None
            if not err and "threshold_hours" in params:
                threshold_hours, err = _safe_float(
                    params, "threshold_hours", 6.0
                )
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            include_group = params.get(
                "include_group", ["0"]
            )[0].strip().lower() in ("1", "true", "yes")
            try:
                result, status = api_reply_debt(
                    threshold_hours=threshold_hours,
                    lookback_days=lookback_days,
                    include_group=include_group,
                    limit=limit,
                    destination=self._destination,
                )
            except Exception as exc:
                result, status = {
                    "count": 0, "brief_line": "", "debts": [],
                    "degraded": True,
                    "reason": f"reply_debt_failed: {str(exc)[:200]}",
                }, 200
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Recording state (CM042 producer → CM031 Live Activity).
        # Read-only. Never 5xx: any failure demotes to recording=null so
        # the iOS Live Activity collapses cleanly. See api_recording_active
        # for the full wire contract.
        if parsed.path == "/api/v1/recording/active":
            try:
                result = api_recording_active()
            except Exception as exc:
                # Defensive belt-and-braces: api_recording_active is
                # already written to never raise, but if a future
                # refactor regresses that guarantee we still hand the
                # consumer a usable null response rather than 500.
                print(
                    f"WARNING: api_recording_active raised "
                    f"unexpectedly: {exc}",
                    file=sys.stderr,
                    flush=True,
                )
                result = {"recording": None}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Conversation processing status (CM048)
        # Per-slug person enrichment for the iOS / Hub person card.
        # GET /api/v1/people/{slug}/enrichment
        if (parsed.path.startswith("/api/v1/people/")
                and parsed.path.endswith("/enrichment")):
            slug = parsed.path[len("/api/v1/people/"):-len("/enrichment")]
            try:
                result, status = person_enrichment(slug, destination=self._destination)
            except Exception as exc:
                result, status = {
                    "found": False,
                    "degraded": True,
                    "reason": str(exc),
                    "error": str(exc),
                }, 503
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if (
            parsed.path.startswith("/api/v1/conversation/")
            and parsed.path.endswith("/speakers")
        ):
            # /api/v1/conversation/{id}/speakers -> Hub-inferred speaker
            # identity feedback for the device to confirm + bind locally.
            middle = parsed.path[len("/api/v1/conversation/"):-len("/speakers")]
            conversation_id = middle.strip("/")
            if not conversation_id:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": "Missing conversation_id"}).encode())
                return
            result, status = api_conversation_speakers(conversation_id)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path.startswith("/api/v1/conversation/status/"):
            conversation_id = parsed.path.split("/api/v1/conversation/status/", 1)[1]
            conversation_id = conversation_id.strip("/")
            if not conversation_id:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": "Missing conversation_id"}).encode())
                return
            result, status = api_conversation_status(conversation_id)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Preferences read-path (CM059 producer -> daemon pwg_preferences
        # tool). Serves the stable interest-profile artefact, filtered and
        # sorted. Absent artefact -> empty list + 200 so the daemon degrades
        # gracefully; provenance (sources/confidence/polarity) is preserved.
        # Sits behind the Doctor auth proxy at /api/v1/* like the rest.
        # Derived preferences ("What you like"): abstract affinities derived
        # from the compiled interests, read from the derived named graph via
        # the CM019 producer builder. Degrades (200 + degraded) when the graph
        # is empty/unavailable so the digest + pwg_ tool never see a fake empty.
        if parsed.path == "/api/v1/preferences/derived":
            params = parse_qs(parsed.query)
            limit, err = _safe_int(params, "limit", 8)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            min_conf, err = _safe_float(params, "min_confidence", 0.4)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            # No ?tier= means "not asked": broad, falling back to all while a
            # pre-tier graph waits for the next derive run. An explicit value is strict.
            raw_tier = (params.get("tier", [""])[0] or "").strip().lower()
            tier = raw_tier or None
            if tier is not None and tier not in ("broad", "specific", "all"):
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(
                    {"error": "tier must be broad, specific or all"}).encode())
                return
            result = api_preferences_derived(limit=limit, min_confidence=min_conf, tier=tier,
                                             destination=self._destination)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/api/v1/preferences":
            params = parse_qs(parsed.query)
            limit, err = _safe_int(params, "limit", 0)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            min_conf, err = _safe_float(params, "min_confidence", 0.0)
            if err:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(err).encode())
                return
            domain_vals = params.get("domain") or []
            domain = domain_vals[0].strip() if domain_vals else None
            polarity_vals = params.get("polarity") or []
            polarity = polarity_vals[0].strip() if polarity_vals else None
            paged = bool(params.get("cursor") or params.get("fields"))
            status = 200
            try:
                result = api_preferences(
                    destination=self._destination,
                    domain=domain or None,
                    min_confidence=min_conf,
                    # Cursor/fields paginate the whole filtered set themselves.
                    limit=0 if paged else limit,
                    polarity=polarity or None,
                )
            except Exception as exc:
                result = {
                    "interests": [],
                    "count": 0,
                    "degraded": True,
                    "reason": str(exc)[:200],
                }
            if paged and isinstance(result.get("interests"), list):
                allrows = result["interests"]
                # The artefact's own stamp plus the filter, and the length,
                # name the set a cursor was issued for.
                version = "%s|%s|%s|%s|%s|%d" % (
                    result.get("generated_at"), domain, polarity, min_conf,
                    result.get("schema_version"), len(allrows))
                pparams = dict(params)
                if limit and limit > 0:
                    pparams["limit"] = [str(limit)]
                else:
                    pparams.pop("limit", None)
                page, meta, perr = _paginate(allrows, pparams, version)
                if perr:
                    result, status = perr
                else:
                    result = dict(result, interests=page, count=len(page),
                                  total=len(allrows), **meta)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # A known POST-only path asked with GET is a method error, not a
        # missing route (the client should be told which verb to use).
        if self._is_post_only_path(parsed.path):
            self.send_response(405)
            self.send_header("Allow", "POST")
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"error": "Method not allowed; use POST"}).encode())
            return

        self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"error": "Not found", "endpoints": {
            "/calendar?days=N": "Events for next N days (iCloud + Google Calendar)",
            "/calendar/today": "Today's events",
            "/api/v1/people?sort=recency": "Full people list for the Hub People tab (id, name, slug, wiki_url, role, recency)",
            "/people/search?q=fintech": "Semantic people search",
            "/people/context?name=Jane": "Everything known about a person (+ relationship signals)",
            "/api/v1/people/{slug}/enrichment": "Per-slug person card payload (org, role, identifiers, meetings, per-source last-contact)",
            "/api/v1/person/{slug}/timeline?limit=50&days=N": "Unified cross-channel relationship timeline for one person (meetings + conversations + last-contact markers, newest-first)",
            "/api/v1/decisions?about=<slug>&q=<text>&limit=N": "Typed pwg:Decision nodes (what was decided), newest first",
            "/api/v1/topics?q=<text>&limit=N": "Conversation topics ranked by mention weight",
            "/api/v1/topics/{slug}/mentions": "Conversations a topic appears in, newest first",
            "/api/v1/commitments?owner=<user|other>&due_before=<iso>&status=open&limit=N": "Open commitments (pwg:OutstandingTodo), newest first",
            "/people/stale?months=3&limit=5": "Contacts not spoken to in N months",
            "/people/recent?days=7&limit=5": "Recently met people (from meetings)",
            "/people/birthdays?days=7": "Upcoming birthdays",
            "/email?q=is:unread": "Gmail query (default: unread)",
            "/api/v1/email/recent?hours=24&limit=20": "Recent emails (subject + snippet only)",
            "/api/v1/suggestions": "Composite: birthdays + stale contacts + recent meetings",
            "/api/v1/minors": "Owner's under-18 list (slug + name only; 503 if unreadable)",
            "/api/v1/minors/suggestions": "Contacts who look under 18 from their birthday (the Hub asks, never marks)",
            "/api/v1/timeline?days=7": "Merged calendar + meetings timeline",
            "/api/v1/contacts/diff": "Tidy Contacts report (read-only hygiene findings)",
            "/api/v1/meeting/upcoming?within_minutes=120": "Enriched pre-meeting briefs for events starting within the window",
            "/api/v1/coach/recent?hours=168&limit=10": "Recent coaching observations (CM048)",
            "/api/v1/conversation/status/{id}": "Conversation processing status (CM048)",
            "/api/v1/conversation/{id}/speakers": "Hub-inferred speaker-identity suggestions for the device to confirm (CM048, text-only, opaque voice_fingerprint_ref)",
            "/api/v1/hub/health": "Hub status for iOS Companion pill (online / catching_up / offline_local)",
            "/api/v1/memory": "Facts Ostler has learnt about the user (CM031 Memory tab)",
            "/api/v1/preferences?domain=Music&min_confidence=0.3&limit=20": "Compiled interest profile from the CM059 artefact (score-sorted; preserves sources/confidence/polarity provenance)",
            "POST /api/v1/conversation/process": "Submit conversation for processing (CM048)",
            "POST /api/v1/conversation/retry-failed": "Re-arm and retry failed conversations now",
            "POST /api/v1/ingest/ios": "Batch upload from the iOS companion (application/json)",
            "POST /api/safari/ingest": "Live capture from the Safari/Chrome extension (HR015 #180). One page per POST; behind the Doctor paired-bearer wall.",
            "/api/v1/health/day?date=YYYY-MM-DD": "A day's Apple Health physiology joined to that day's life-context (defaults to today)",
            "POST /api/v1/speakers/identify": "Name transcript speakers (body: {transcript, attendees, timestamp, duration, source})",
            "POST /api/v1/speakers/correct": "Store a speaker-name correction (body: {corrections:[{label, display_name}]})",
            "POST /api/v1/conversation/upload-part": "Chunked transcript upload (body: {meeting_id, part_index, part_total, transcript})",
            "POST /api/v1/memory/correct/{id}": "Correct or forget a memory fact (body: {\"newValue\":...} or {\"forget\":true})",
            "/health": "Health check (pass ?detailed=1 for dependency checks)",
        }}).encode())

    @_instrumented
    def do_POST(self):
        parsed = urlparse(self.path)
        self._declare_destination(parsed)

        # Host allowlist + service-token auth BEFORE any route dispatch.
        # No POST route is public: every POST either writes facts, mutates
        # memory, or triggers destructive erasure.
        if not self._guard("POST", parsed.path):
            return

        # Route: POST /api/v1/people/{slug}/forget – no body required.
        # Handled before body validation because the iOS contract
        # (CM031 ForgetPersonService PR #90) sends an empty body, and
        # the validation below would 411 it on Content-Length: 0.
        if (parsed.path.startswith("/api/v1/people/")
                and parsed.path.endswith("/forget")):
            slug = parsed.path[len("/api/v1/people/"):-len("/forget")]
            # The body is ignored, but an oversized one is still refused
            # (this branch runs before the general body-size check below).
            try:
                _forget_clen = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                _forget_clen = 0
            if _forget_clen > 65536:
                self.send_response(413)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": "Body too large (max 65536 bytes)"}).encode())
                return
            forget_uri = None
            if _forget_clen > 0:
                try:
                    _forget_body = json.loads(self.rfile.read(_forget_clen) or b"{}")
                except ValueError:
                    _forget_body = None
                if not isinstance(_forget_body, dict):
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"error": "Body must be a JSON object"}).encode())
                    return
                forget_uri = _forget_body.get("person_uri")
            try:
                result, status = api_people_forget(slug, person_uri=forget_uri)
            except Exception as exc:
                result, status = {"error": str(exc)}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Route: POST /api/v1/people/{slug}/minor-suggestion/dismiss, body
        # ignored (the Hub UI may send none), handled before body validation.
        if (parsed.path.startswith("/api/v1/people/")
                and parsed.path.endswith("/minor-suggestion/dismiss")):
            slug = parsed.path[len("/api/v1/people/"):-len("/minor-suggestion/dismiss")]
            # Drain the body before replying. The oa client sends `{}`; an
            # unread body on a keep-alive socket made the reply race the
            # client's write and reset the connection. Cap it, as forget does.
            try:
                _dismiss_clen = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                _dismiss_clen = 0
            if _dismiss_clen > 65536:
                self.send_response(413)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": "Body too large (max 65536 bytes)"}).encode())
                return
            if _dismiss_clen > 0:
                self.rfile.read(_dismiss_clen)
            try:
                result, status = api_minors_dismiss(slug)
            except Exception as exc:
                result, status = {"error": type(exc).__name__}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Security: content-type must be JSON
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self.send_response(415)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"error": "Content-Type must be application/json"}).encode())
            return

        # Security: reject oversized bodies
        try:
            clen = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            clen = 0
        if clen <= 0:
            self.send_response(411)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"error": "Content-Length required"}).encode())
            return
        if clen > MAX_POST_BYTES:
            self.send_response(413)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"error": f"Body too large (max {MAX_POST_BYTES} bytes)"}).encode())
            return

        # Read and parse body
        try:
            body = self.rfile.read(clen)
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"error": f"Invalid JSON: {exc}"}).encode())
            return
        except Exception as exc:
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"error": f"Body read failed: {exc}"}).encode())
            return

        # Route: POST /api/v1/people/{slug}/minor, body {"minor": bool}.
        # Owner-set under-18 registry (118). See api_people_set_minor.
        if (parsed.path.startswith("/api/v1/people/")
                and parsed.path.endswith("/minor")):
            slug = parsed.path[len("/api/v1/people/"):-len("/minor")]
            try:
                result, status = api_people_set_minor(slug, payload)
            except Exception as exc:
                result, status = {"error": type(exc).__name__}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Route: POST /api/v1/people/{slug}/suppress-suggestions
        # Owner-settable do-not-suggest flag ("mark as deceased" / "stop
        # suggesting"). Body: {"suppressed": bool, "reason": str}.
        if (parsed.path.startswith("/api/v1/people/")
                and parsed.path.endswith("/suppress-suggestions")):
            slug = parsed.path[len("/api/v1/people/"):-len("/suppress-suggestions")]
            try:
                result, status = api_people_suppress_suggestions(slug, payload)
            except Exception as exc:
                result, status = {"error": str(exc)}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Route
        if parsed.path == "/api/v1/conversation/process":
            try:
                result, status = api_conversation_process(payload)
            except Exception as exc:
                result, status = {"error": str(exc)}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/api/v1/conversation/upload-part":
            try:
                result, status = api_conversation_upload_part(payload)
            except Exception as exc:
                result, status = {"error": str(exc)}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/api/v1/speakers/identify":
            try:
                result, status = api_speakers_identify(payload)
            except Exception as exc:
                result, status = {"error": str(exc)}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/api/v1/speakers/correct":
            try:
                result, status = api_speakers_correct(payload)
            except Exception as exc:
                result, status = {"error": str(exc)}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/api/v1/conversation/retry-failed":
            try:
                result, status = api_conversation_retry_failed(payload)
            except Exception as exc:
                result, status = {"error": str(exc)}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/api/v1/ingest/ios":
            try:
                result, status = api_ingest_ios(payload)
            except Exception as exc:
                result, status = {"error": str(exc)}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        if parsed.path == "/api/v1/subscription/receipt":
            # G1 (2026-05-27): iOS Companion pushes a fresh StoreKit
            # receipt after every transaction success / restore + on
            # every app foreground. The Hub's subscription_gate (G0,
            # PR #190) persists the state for ongoing-intelligence
            # pipelines to consult via is_active_or_grace().
            try:
                result, status = api_subscription_receipt(payload)
            except Exception as exc:
                result, status = {"error": str(exc)}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Live browsing capture from the Safari / Chrome extension
        # (HR015 #180). Behind the Doctor proxy's paired-bearer wall
        # (proxy.py DEFAULT_PROXY_PATHS includes /api/safari/ingest).
        if parsed.path == "/api/safari/ingest":
            try:
                result, status = api_safari_ingest(payload)
            except Exception as exc:
                result, status = {"error": str(exc)}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Lane 6: "Save to Knowledge" from the extension. Same auth wall as
        # ingest (_guard above, Doctor paired-bearer or extension token
        # upstream); never reachable without credentials.
        if parsed.path == "/api/safari/save":
            try:
                result, status = api_safari_save(payload)
            except Exception as exc:
                result, status = {"error": str(exc)}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # User-asserted fact: POST /api/v1/memory/assert. Banks a fact the
        # user stated in chat ("Jane is my wife") as an authoritative,
        # user_asserted PersonFact in Oxigraph. Body shape:
        #   {"subject": ..., "fact_text": ..., "relationship"?: ...,
        #    "asserted_via"?: ...}
        # Registered before the prefix-matched /memory/correct/ route below
        # so the exact path wins.
        if parsed.path == "/api/v1/memory/assert":
            # Router-level breadcrumb: record that the route was reached and
            # the raw top-level body shape BEFORE handing to the handler, so
            # even a handler exception leaves a trace in the log. L1-safe:
            # keys/shape only, never PII values.
            try:
                if isinstance(payload, dict):
                    _shape = f"keys={sorted(payload.keys())}"
                elif isinstance(payload, list):
                    _shape = f"list[{len(payload)}]"
                else:
                    _shape = f"<{type(payload).__name__}>"
                print(
                    f"[memory/assert] POST received: {_shape}",
                    file=sys.stderr, flush=True,
                )
            except Exception:
                pass
            try:
                result, status = api_memory_assert(payload)
            except Exception as exc:
                result, status = {"error": str(exc)}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        # Memory tab correction: POST /api/v1/memory/correct/{fact_id}.
        # Body is {"newValue": "..."} or {"forget": true}. The fact_id
        # is the URI suffix (or the full URI) returned by
        # GET /api/v1/memory. Append-only: every call is a new row in
        # memory_corrections, with the latest row per fact_id winning
        # on the next GET.
        if parsed.path.startswith("/api/v1/memory/correct/"):
            fact_id = parsed.path[len("/api/v1/memory/correct/"):]
            fact_id = fact_id.strip("/")
            try:
                result, status = api_memory_correct(fact_id, payload)
            except Exception as exc:
                result, status = {"error": str(exc)}, 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result, indent=2).encode())
            return

        self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"error": "Not found (POST)"}).encode())


def _run_privacy_backfill_on_startup():
    """Tag any untagged PersonFact/RelationshipSignal nodes BEFORE serving.

    The person-fact readers fail closed on unknown privacy: an untagged
    fact is treated as L3 and hidden. On any hydrated graph ~85% of
    historical fact/signal nodes carry no pwg:privacyLevel, so serving
    /people/* before they are tagged would silently hide most facts.

    Running the idempotent backfill here -- in the reader's own process,
    before serve_forever() -- is the tightest possible ordering guarantee:
    the graph is fully tagged before the first /people/* request is
    answered. Idempotent (only untagged nodes match, so a re-run on the
    next boot is a no-op) and fail-safe (any error is logged and the
    server still starts; the reader stays fail-closed so a failed backfill
    hides facts, it never leaks them). Opt out with
    OSTLER_PRIVACY_BACKFILL=0.
    """
    flag = os.environ.get("OSTLER_PRIVACY_BACKFILL", "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        print("privacy backfill: disabled via OSTLER_PRIVACY_BACKFILL",
              flush=True)
        return
    try:
        # Resolve contact_syncer on BOTH the dev repo layout and the CM051
        # shipping layout (services/ical-server/ vs import-pipeline/) -- see
        # _pipeline_import_roots(). Without the shipping root this import raises
        # ModuleNotFoundError on a real Hub and the every-boot sweep is inert.
        _ensure_pipeline_on_path()
        from contact_syncer import backfill_privacy as _bf
        result = _bf.run_startup_backfill(OXIGRAPH_URL, apply=True)
        print(
            "privacy backfill: {status} (untagged={total}, "
            "applied={applied}, levels={by_level})".format(
                status=result.get("status"),
                total=result.get("total", 0),
                applied=result.get("applied", 0),
                by_level=result.get("by_level", {}),
            ),
            flush=True,
        )
    except Exception as exc:  # never block startup on the backfill.
        print(
            f"WARNING: privacy backfill skipped ({exc}); readers remain "
            "fail-closed, so untagged facts stay hidden (not leaked).",
            file=sys.stderr,
            flush=True,
        )


if __name__ == "__main__":
    # Bind to loopback by default (audit finding §5.1: loopback-only is
    # safer for the productised single-Mac topology). The iOS Companion
    # reaches the Hub over Tailscale, which gives the Mac a stable
    # 100.x private IP; setting OSTLER_API_BIND="0.0.0.0" enables direct
    # LAN exposure for dev or for users who don't want Tailscale.
    BIND_HOST = os.environ.get("OSTLER_API_BIND", "127.0.0.1")
    # Tag the historical privacy coverage gap before answering /people/*.
    _run_privacy_backfill_on_startup()
    # Walk the subscription state forward from here on. Before this line
    # existed, expire_check() had no production caller at all and no
    # trial ever ended. See _start_subscription_expiry_ticker.
    _start_subscription_expiry_ticker()
    # Service-token auth posture (v1.0.10 lockdown). Loud so a missing token
    # is never silent: without it, every non-public endpoint fails closed
    # (401). There is no environment escape hatch.
    if _expected_service_token():
        print(
            "Service-token auth ENABLED "
            f"(reading {'/'.join(_SERVICE_TOKEN_ENV_VARS)}); "
            "non-public endpoints require Authorization: Bearer / X-Ostler-Service."
        )
    else:
        print(
            "WARNING: no service token configured "
            f"({'/'.join(_SERVICE_TOKEN_ENV_VARS)} unset) -- non-public "
            "endpoints will fail closed with HTTP 401. Set OSTLER_SERVICE_TOKEN "
            "(injected by the CM051 launchd plist) to enable access.",
            file=sys.stderr,
            flush=True,
        )
    print(f"Assistant API running on http://{BIND_HOST}:{PORT}")
    print("Endpoints: /calendar, /people/{search,context,stale,recent,birthdays}, /email, /api/v1/email/recent, /api/v1/suggestions, /api/v1/timeline, /api/v1/contacts/diff, /api/v1/meeting/upcoming, /api/v1/reply-debt, /api/v1/hub/health, /api/v1/health/day, /api/v1/memory, POST /api/v1/ingest/ios, POST /api/safari/ingest, POST /api/v1/people/{slug}/forget, POST /api/v1/speakers/identify, POST /api/v1/speakers/correct, POST /api/v1/conversation/upload-part, POST /api/v1/memory/correct/{id}, POST /api/v1/memory/assert, /health")
    if BIND_HOST == "0.0.0.0":
        print(
            "WARNING: OSTLER_API_BIND=0.0.0.0 exposes the Assistant API on "
            "every network interface. Default is 127.0.0.1 (loopback). "
            "Use Tailscale for remote access where possible.",
            file=sys.stderr,
            flush=True,
        )
    # ONE SLOW HANDLER MUST NEVER TAKE THE WHOLE API DOWN.
    #
    # This was a plain HTTPServer, which serves exactly one request at a time.
    # Measured on the v1.0.98 founder box: GET /api/v1/contacts/diff spent 126s
    # inside the duplicate scan, and for that entire window /health and
    # /calendar/today both returned 000 (curl rc=28, connect never answered) --
    # so the iOS app showed "Hub offline" and the assistant answered nothing
    # until the process was restarted. A single report route could deny service
    # to the customer's whole Hub.
    #
    # The diff route's own cost is fixed separately (identity_resolver/
    # batch_resolver.py: the edit distance is no longer computed for all 6.5M
    # pairs). This is the structural half: no future slow handler gets to do
    # the same thing again.
    #
    # SAFE TO THREAD, checked rather than assumed. Handler state is per-request
    # (BaseHTTPRequestHandler instantiates one per connection). The module-level
    # tables the handlers read -- _ALLOWED_HOST_NAMES, _PUBLIC_GET_PATHS,
    # _SLUG_TRANSLIT, WIKI_HYDRATION_ALLOWED_ORIGINS, GWS_ENV,
    # _ASSERT_FIELD_ALIASES, _MEMORY_SOURCE_LABELS, _DEGRADED_FEATURE_MAP -- are
    # read-only after import (zero mutation sites). The only two mutable globals
    # are idempotent: _PLAINTEXT_WARNED is a warn-once flag whose worst race
    # prints the warning twice, and _reply_debt_service memoises an
    # importlib.import_module whose worst race re-enters an import that
    # sys.modules already makes idempotent.
    #
    # daemon_threads: a hung handler must not keep the process alive at
    # shutdown, or launchd's stop turns into a kill.
    ThreadingHTTPServer.daemon_threads = True
    # v1.0.107 #11: failed conversations are retried on a backoff, never lost.
    _start_conversation_retry_thread()
    # Spooled memory/assert facts: attached when the model is free, and a
    # restart resumes them from the encrypted spool.
    _start_assert_spool_thread()
    # F18: warm the Tidy report off the request path, after the stores settle,
    # so the Doctor tab's first visit is served from the cache.
    _warm = threading.Timer(120.0, api_contacts_diff)
    _warm.daemon = True
    _warm.start()
    # Lane 6: resume any spooled page-summary jobs left by a restart.
    try:
        _enrich_queue()
    except Exception as exc:
        print(f"[browsing] summary worker not started: {exc}", file=sys.stderr, flush=True)
    ThreadingHTTPServer((BIND_HOST, PORT), Handler).serve_forever()
