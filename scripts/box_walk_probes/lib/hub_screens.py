#!/usr/bin/env python3
"""Screen checks: open the Hub the way a customer does and judge what it SHOWS.

Why this exists (Andy, walk of v1.0.105, 2026-09-28): every walk probe drove
the box over ssh and asked the ENGINE questions. None opened a page. So an
unstyled wiki (every stylesheet a 401), a Timeline that ended part way through
today, every row labelled MEETING, companies in People and a "Not me" that did
not stick all passed six walks in a row. This script is the missing instrument.

Two halves, kept apart on purpose:

  collect(base, token, out_dir, allow_write) -> facts   (needs a browser)
  judge(facts) -> list of (name, ok, detail)            (pure; mutation-tested)

The judge never sees the browser, so every assertion can be shown to fail on a
mutated fact (--self-test) without a box. The collector saves a PNG of each
page, and the WIKI screenshot is the evidence the tag gate demands.

Usage:
  hub_screens.py collect --base URL --token-file F --out DIR [--allow-write]
                         [--tailscale-running yes|no|unknown]
  hub_screens.py judge FACTS.json
  hub_screens.py --self-test

Exit codes: 0 pass, 1 fail, 78 CANNOT-RUN (no browser / page never loaded).
"""
import json
import hashlib
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from customer_read import activate_element_with_keyboard, click_error_text, click_target

EX_PASS, EX_FAIL, EX_CANNOT = 0, 1, 78
# An arm whose precondition did not arise: neither a pass nor a fail nor a
# CANNOT-RUN, and never counted as any of them.
NA = "N/A"


class CannotRun(Exception):
    pass

BARE_CHANNEL_TITLES = {"whatsapp", "sms", "im", "email", "imessage", "mail", "call"}
ORG_MARKERS = re.compile(
    r"\b(ltd|limited|inc|llc|plc|gmbh|co\.|company|corp|corporation|group|"
    r"promotions?|newsletter|no-?reply|noreply|research|card|bank|support|"
    r"team|store|shop|official|services?|solutions|foundation|association|"
    r"council|institute|university|academy|club|magazine|news)\b",
    re.IGNORECASE,
)
ROLE_LOCAL = re.compile(
    r"^(no-?reply|noreply|do-?not-?reply|support|help(desk)?|team|info|news(letter)?|"
    r"promo(tions?)?|marketing|notifications?|alerts?|hello|contact|sales|billing)\b",
    re.IGNORECASE,
)


def _org_like(name):
    """An organisation or automated sender shown as a person. A name that is an
    email address (a provisional name, #2361) is judged by its LOCAL PART only:
    the domain says where a person works (".co.uk", "...group.com"), not what
    they are."""
    n = (name or "").strip()
    if "@" in n:
        return bool(ROLE_LOCAL.search(n.split("@", 1)[0]))
    if re.search(r"^[\w-]+(\.[\w-]+)*\.(com|net|org|io|co|uk|hk|de|fr)$", n, re.IGNORECASE):
        return True
    return bool(ORG_MARKERS.search(n))


DEFAULT_FONTS = ("times", "serif")  # the browser default when no stylesheet applied


# ---------------------------------------------------------------------------
# judge: pure
# ---------------------------------------------------------------------------

def judge(f):
    out = []

    def add(name, ok, detail=""):
        # ok is True (pass), False (fail), None (CANNOT-RUN: not measured)
        # or NA (the arm's precondition did not arise on this box).
        out.append((name, ok if ok is None or ok == NA else bool(ok), detail))

    w = f.get("wiki") or {}
    css = w.get("stylesheets") or []
    bad_css = [s for s in css if "text/css" not in (s.get("content_type") or "")
               or int(s.get("status") or 0) >= 400]
    add("wiki: the page loaded inside the app", w.get("loaded"), w.get("error", ""))
    add("wiki: it references stylesheets", len(css) > 0, "0 stylesheets seen")
    add("wiki: every stylesheet arrived as text/css",
        css and not bad_css,
        "; ".join("{} {} {}".format(s.get("status"), s.get("content_type"), redact_url(s.get("url", ""))[-60:])
                  for s in bad_css[:4]))
    bg = (w.get("header_bg") or "").replace(" ", "")
    add("wiki: the theme header is painted",
        w.get("header_found") and bg not in ("", "rgba(0,0,0,0)", "transparent"),
        "header_found={} bg={}".format(w.get("header_found"), w.get("header_bg")))
    font = (w.get("body_font") or "").lower()
    add("wiki: the body font is the theme's, not the browser default",
        font and not any(font.strip().strip('"').startswith(d) for d in DEFAULT_FONTS),
        "font={}".format(w.get("body_font")))
    add("wiki: a screenshot was saved", w.get("screenshot"), "no PNG")
    js = w.get("scripts") or []
    bad_js = [x for x in js if int(x.get("status") or 0) >= 400
              or "javascript" not in (x.get("content_type") or "")]
    add("wiki: every wiki script arrived as JavaScript", not bad_js,
        "; ".join("{} {} {}".format(x.get("status"), x.get("content_type"), redact_url(x.get("url", ""))[-60:])
                  for x in bad_js[:4]))
    denied = w.get("denied") or []
    add("wiki: no request was refused 401 while the wiki loaded", not denied,
        "{} refused, e.g. {}".format(len(denied), (redact_url(denied[0].get("url", ""))[-60:] if denied else "")))
    add("wiki: loaded through the signed session path (/wiki/s/...)",
        w.get("frame_url_session"), "frame did not use /wiki/s/")
    add("engine: checked in WebKit, the engine Ostler.app uses",
        f.get("engine") == "webkit", "engine={}".format(f.get("engine")))
    pl = f.get("person_link") or {}
    if not pl.get("person_checked"):
        add("chat: a person link opens inside the app, sidebar still there", None,
            "NOT MEASURED: needs --allow-write and HUB_SCREENS_PERSON (the seed person)")
    else:
        add("chat: no reply link points at the raw wiki port (:8044)",
            pl.get("raw_port_links", 0) == 0,
            "{} raw :8044 link(s) in the reply".format(pl.get("raw_port_links")))
        asks = pl.get("asks") or []
        if not asks or not all(a.get("replied") for a in asks):
            add("chat: every one of 3 replies carries an in-app person link", None,
                "NOT MEASURED: {} of {} asks got a reply; per ask: {}".format(
                    sum(1 for a in asks if a.get("replied")), len(asks) or 3,
                    "; ".join("{} {}s".format(a.get("status", "?"), a.get("elapsed_s", "?")) for a in asks) or "none recorded"))
        else:
            add("chat: every one of 3 replies carries an in-app person link",
                all(a.get("anchor") for a in asks),
                "{} of {} replies carried a link".format(
                    sum(1 for a in asks if a.get("anchor")), len(asks)))
        pg = pl.get("page") or {}
        st = pg.get("state")
        seen = "page state={} heading_names_person={} h1_read={!r} expected={!r}".format(
            st, pg.get("heading_names_person"), pg.get("h1_read"), pg.get("expected"))
        if st in ("rendered", "not_built", "raw_404"):
            add("chat: the linked person page is not the raw wiki 404",
                st in ("rendered", "not_built"), seen)
        else:
            add("chat: the linked person page is not the raw wiki 404", None,
                "NOT MEASURED: " + seen)
        if st == "not_built":
            add("chat: a not-yet-built person page says it is still being written",
                True, seen)
        else:
            add("chat: a not-yet-built person page says it is still being written",
                NA, "page is not the not-built page: " + seen)
        if "link_is_this_person" in pl:
            add("chat: the asked person's own link is present for opening",
                pl.get("link_is_this_person"), "link_is_this_person={}".format(pl.get("link_is_this_person")))
        if st == "rendered":
            add("chat: a rendered person page names that person in its heading",
                pg.get("heading_names_person"), seen)
        else:
            add("chat: a rendered person page names that person in its heading",
                NA, "page is not rendered: " + seen)
        rp = pl.get("real_person")
        if not rp:
            add("chat: a real person's compiled page renders with their name", None,
                "NOT MEASURED: " + (os.environ.get("HUB_SCREENS_REAL_PERSON_DETAIL")
                    or "no real person was chosen (the runner exports HUB_SCREENS_REAL_PERSON; "
                       "see lib/real_person_choose.sh)"))
        elif (rp.get("link_miss") or {}).get("classification") == "slug_format_mismatch" and not rp.get("anchor"):
            lm = rp["link_miss"]
            add("chat: a real person's compiled page renders with their name", None,
                "CANNOT-RUN (harness): the reply linked the asked person's page under a slug the probe did "
                "not expect; expected_sha8={} linked_sha8s={} heading_names_person=True (names withheld)".format(
                    lm.get("expected_slug_sha8"), ",".join(lm.get("linked_slug_sha8s") or [])))
        elif (rp.get("link_miss") or {}).get("classification") == "assistant_linked_wrong_person" and not rp.get("anchor"):
            lm = rp["link_miss"]
            add("chat: a real person's compiled page renders with their name", False,
                "FAIL (PRODUCT) assistant_linked_wrong_person: the reply linked someone else; "
                "expected_sha8={} linked_sha8s={} heading_names_person=False (names withheld); {}".format(
                    lm.get("expected_slug_sha8"), ",".join(lm.get("linked_slug_sha8s") or []),
                    fmt_miss_inputs(rp["miss_inputs"]) if rp.get("miss_inputs") else ""))
        elif (rp.get("wait") or {}).get("state") == "timeout" and not rp.get("anchor"):
            wt = rp["wait"]
            add("chat: a real person's compiled page renders with their name", None,
                "CANNOT-RUN (harness): no reply within the budget; " + fmt_wait(wt["budget"], wt)
                + (" " + fmt_miss_inputs(rp["miss_inputs"]) if rp.get("miss_inputs") else ""))
        elif rp.get("error") or not rp.get("page"):
            add("chat: a real person's compiled page renders with their name", None,
                "NOT MEASURED: anchor={} error={} {}".format(
                    rp.get("anchor"), rp.get("error"),
                    fmt_miss_inputs(rp["miss_inputs"]) if rp.get("miss_inputs") else "miss_inputs=not recorded"))
        else:
            rpg = rp["page"]
            add("chat: a real person's compiled page renders with their name",
                rp.get("anchor") and rp.get("link_is_this_person", True) is True
                and rpg.get("state") == "rendered" and rpg.get("heading_names_person"),
                "anchor={} page state={} heading_names_person={} (name withheld)".format(
                    rp.get("anchor"), rpg.get("state"), rpg.get("heading_names_person")))
        if pl.get("selection_refused"):
            add("chat: a person link opens inside the app, sidebar still there", None,
                "CANNOT-RUN: " + pl["selection_refused"])
        else:
            add("chat: a person link opens inside the app, sidebar still there",
                pl.get("url_in_app") and pl.get("sidebar_present") and pl.get("person_frame_loaded"),
                pl.get("error") or "in_app={} sidebar={} frame={}".format(
                    pl.get("url_in_app"), pl.get("sidebar_present"), pl.get("person_frame_loaded")))

    t = f.get("timeline") or {}
    rows = t.get("rows") or []
    today = t.get("today") or ""
    add("timeline: it has rows", len(rows) > 0, t.get("error", "no rows"))
    add("timeline: it opens with Today in view", t.get("today_in_view"),
        "today anchor top={}".format(t.get("today_top")))
    past = [r for r in rows if r.get("day") and today and r["day"] < today]
    add("timeline: history is reachable by scrolling",
        len(past) > 0, "0 rows before today after scrolling down")
    kinds = {r.get("kind") for r in rows}
    screen_kinds = sorted(k for k in kinds if k)
    box_kinds = t.get("box_kinds")
    if not isinstance(box_kinds, list):
        add("timeline: rows are not all one type", None,
            "NOT MEASURED: the box's own kinds were not read ({}); screen kinds={}".format(
                t.get("box_kinds_error") or "no box_kinds fact", screen_kinds))
    elif not box_kinds:
        add("timeline: rows are not all one type", None,
            "NOT MEASURED: the timeline API holds no items; screen kinds={}".format(screen_kinds))
    elif len(box_kinds) == 1:
        add("timeline: rows are not all one type", True,
            "box holds one kind ({}); screen shows {}".format(box_kinds[0], screen_kinds))
    else:
        add("timeline: rows are not all one type",
            len(rows) < 10 or len(screen_kinds) > 1,
            "box holds {}; screen shows {} over {} rows".format(box_kinds, screen_kinds, len(rows)))
    bare = [r for r in rows if (r.get("title") or "").strip().lower() in BARE_CHANNEL_TITLES]
    add("timeline: no row is titled with a bare channel name",
        not bare, "{} bare titles".format(len(bare)))

    p = f.get("people") or {}
    names = p.get("names") or []
    orgs = [n for n in names if _org_like(n)]
    add("people: it has rows", len(names) > 0, p.get("error", "no rows"))
    add("people: no organisations or automated senders among the rows on screen",
        not orgs, "{} of {}: {}".format(len(orgs), len(names),
                                         ", ".join(sorted(set(orgs))[:3]) if orgs else ""))
    # EVERY row, not the screen. Ostler DMG #21 (ostler-assistant #514): the
    # page mounts only its first window of rows (100 of 6,700 on the walk box),
    # so the screen alone would judge 1.5% of the list and pass an organisation
    # at row 6,500. The full list comes from the same people API the page
    # renders, read with the same token.
    api = p.get("api") or {}
    api_names = api.get("names")
    full = "people: no organisations or automated senders in the list (every row, from the people API)"
    if api.get("error") or api_names is None:
        add(full, None, "NOT MEASURED: " + (api.get("error") or "the people API was not read"))
    elif names and not api_names:
        add(full, None, "NOT MEASURED: the people API returned 0 rows while the screen showed {}".format(len(names)))
    else:
        api_orgs = [n for n in api_names if _org_like(n)]
        add(full, not api_orgs, "{} of {}: {}".format(
            len(api_orgs), len(api_names), ", ".join(sorted(set(api_orgs))[:3]) if api_orgs else ""))

    h = f.get("home") or {}
    if h.get("not_me_checked"):
        add("home: a card marked Not me stays gone after a reload",
            h.get("not_me_gone_after_reload"),
            "card {} came back".format(h.get("not_me_card", "")[:40]))

    s = f.get("settings") or {}
    ts_ui, ts_real = s.get("tailscale_toggle"), f.get("tailscale_running")
    if ts_real in ("yes", "no") and ts_ui is not None:
        add("settings: the Tailscale switch matches whether Tailscale is running",
            (ts_ui is True) == (ts_real == "yes"),
            "switch={} running={}".format(ts_ui, ts_real))

    c = f.get("cost") or {}
    add("bursar: the page renders its totals", c.get("loaded"), c.get("error", ""))
    return out


# ---------------------------------------------------------------------------
# collect: needs Playwright
# ---------------------------------------------------------------------------


# Case-insensitive, and stops at quotes and brackets: a Playwright timeout
# quotes the whole locator, whose href filters carry the slug in both cases.
_PEOPLE_SEG = re.compile(r"(/people/)[^/?#\s\"'\]\)]+", re.I)


def redact_url(url):
    """Never record a person's slug: the walk record is public (CM051)."""
    return _PEOPLE_SEG.sub(r"\1<redacted>", url or "")

PEOPLE_API_PATH = "/api/v1/people?sort=recency"
TIMELINE_API_PATH = "/api/v1/timeline?days=7&past_days=730&limit=500"


def timeline_api_kinds(status, body):
    """The kinds the Hub's own timeline API holds, as judge facts:
    {"box_kinds": [sorted kinds]} or {"box_kinds_error": why}. Pure, so
    --self-test covers it. A non-200 or malformed answer is an error (NOT
    MEASURED), never an empty list: an empty list would read as "one kind"."""
    if status != 200:
        return {"box_kinds_error": "timeline API answered HTTP {}".format(status)}
    try:
        doc = json.loads(body)
    except Exception as exc:
        return {"box_kinds_error": "timeline API body is not JSON ({})".format(str(exc)[:80])}
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        return {"box_kinds_error": "timeline API body has no items list"}
    return {"box_kinds": sorted({i.get("kind") for i in doc["items"]
                                 if isinstance(i, dict) and i.get("kind")})}


def people_api_facts(status, body):
    """The people API's answer as judge facts: {"names": [...], "total": n} or
    {"error": why}. Pure, so --self-test covers it. A degraded or non-200
    answer is an error (NOT MEASURED), never an empty list: an empty list
    would read as "no organisations" and pass."""
    if status != 200:
        return {"error": "people API answered HTTP {}".format(status)}
    try:
        doc = json.loads(body)
    except Exception as exc:
        return {"error": "people API body is not JSON ({})".format(str(exc)[:80])}
    if not isinstance(doc, dict) or not isinstance(doc.get("people"), list):
        return {"error": "people API body has no people list"}
    if doc.get("degraded"):
        return {"error": "people API answered degraded ({})".format(str(doc.get("reason", ""))[:80])}
    names = [(r.get("name") or "") if isinstance(r, dict) else "" for r in doc["people"]]
    return {"names": names, "total": doc.get("total", len(names))}


def collect_people(page, base, token, out_dir, timeout_ms=45000):
    """People: the screen (first rows appear, a sample is judged) and the full
    list from the people API the page itself reads. One authenticated GET over
    the forwarded loopback port; read-only."""
    pp = {}
    page.wait_for_selector("[data-person-row]", timeout=timeout_ms)
    pp["names"] = page.evaluate("""() => Array.from(
        document.querySelectorAll('[data-person-row]')).map(
          e => e.getAttribute('data-person-name') || '')""")
    page.screenshot(path=os.path.join(out_dir, "people.png"))
    try:
        r = page.context.request.get(base + PEOPLE_API_PATH, timeout=60000,
                                     headers={"Authorization": "Bearer " + token})
        pp["api"] = people_api_facts(r.status, r.text())
    except Exception as exc:
        pp["api"] = {"error": "people API unreachable: " + _err(exc, 120)}
    return pp


def _scrub_name(text, name):
    """Remove a real person's name (any case) and their slug from text bound for
    the walk record."""
    if not name:
        return text
    slug = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")
    for pat in (re.escape(name), re.escape(slug)):
        if pat:
            text = re.sub(pat, "<withheld>", text, flags=re.IGNORECASE)
    return text


def _err(exc, n=200):
    """An exception as it may enter the public record: Playwright quotes the
    frame URL, and a person page URL carries the person's slug."""
    return redact_url(str(exc))[:n]


def click_navigation(page, selector, out_dir, label, console_errors, timeout_ms=30000):
    """Keep the complete redacted keyboard-activation failure beside the screenshot."""
    try:
        click_target(page, selector, out_dir, label, console_errors, timeout_ms=timeout_ms)
    except Exception as exc:
        path = os.path.join(out_dir, label + "-error.txt")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(click_error_text(exc) + "\n")
        raise RuntimeError("%s; full redacted failure: %s" % (_err(exc), path)) from exc


SIGNED_WIKI_IFRAME = 'iframe[src^="/wiki/s/"]'


def signed_wiki_frame(page):
    element = page.query_selector(SIGNED_WIKI_IFRAME)
    return element, element.content_frame() if element else None


def slug_link_selector(slug):
    """Like person_link_selector, from a slug the runner took from the people API
    (which can carry a disambiguation suffix a name cannot reproduce)."""
    slug = re.sub(r"[^a-z0-9-]+", "", (slug or "").casefold()).strip("-")
    return 'main a[href*="/People/{0}/"], main a[href*="/people/{0}/"]'.format(slug) if slug else None


ANY_PERSON_LINK = 'main a[href*="/People/"], main a[href*="/people/"]'


def link_fingerprint(hrefs):
    """sha256[:8] of the sorted person-link slugs: tells a reply that linked
    someone else from one that linked nobody, without carrying a name."""
    slugs = sorted({(h or "").rstrip("/").rsplit("/", 1)[-1].casefold() for h in hrefs})
    return hashlib.sha256("\n".join(slugs).encode("utf-8")).hexdigest()[:8] if slugs else ""


def _sha8(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:8]


def classify_link_miss(expected_slug, hrefs, heading_names_person):
    """The reply linked SOMEONE but not the asked slug. Decide whose fault, from
    evidence, with no names: sha8 of the expected slug, sha8 of each linked slug,
    and whether the linked page's own heading names the asked person.

    heading matches  -> the link WAS the asked person's page under another slug
                        format: a HARNESS slug mismatch (CANNOT-RUN, not a fail).
    heading differs  -> the assistant linked a different person: PRODUCT FAIL
                        (assistant_linked_wrong_person)."""
    slugs = sorted({(h or "").rstrip("/").rsplit("/", 1)[-1].casefold() for h in hrefs} - {""})
    out = {"expected_slug_sha8": _sha8(expected_slug),
           "linked_slug_sha8s": [_sha8(x) for x in slugs],
           "linked_heading_names_person": bool(heading_names_person)}
    out["classification"] = "slug_format_mismatch" if heading_names_person else "assistant_linked_wrong_person"
    return out


WAIT_S = 240          # the FLOOR of the chat wait; the budget scales up from measured turns
WAIT_CAP_S = 600      # hard cap: a reply that never arrives cannot hang the walk
WAIT_K = 3.0


def chat_wait_budget(turn_secs, k=WAIT_K, floor=WAIT_S, cap=WAIT_CAP_S):
    """Budget for one chat turn, sized from this walk's own earlier turns:
    clamp(max(floor, k * p90), cap). p90 is nearest-rank. With no earlier turn
    it is the floor. Returns the budget AND its inputs, so the walk can print both."""
    xs = sorted(float(x) for x in turn_secs if x is not None and float(x) > 0)
    p90 = xs[min(len(xs) - 1, max(0, int(-(-0.9 * len(xs) // 1)) - 1))] if xs else None
    raw = max(floor, k * p90) if p90 is not None else floor
    return {"budget_s": round(min(raw, cap), 1), "p90_s": None if p90 is None else round(p90, 1),
            "turns": len(xs), "k": k, "floor_s": floor, "cap_s": cap, "capped": raw > cap}


def frame_is_done(payload):
    """True for the chat socket's done frame ({"type": "done"}), the same frame
    lib/assistant_chat.py ws_chat ends a turn on."""
    try:
        if isinstance(payload, (bytes, bytearray)):
            payload = payload.decode("utf-8", "replace")
        return json.loads(payload).get("type") == "done"
    except Exception:
        return False


def wait_for_reply(is_done, budget_s, clock=time.time, sleep=time.sleep, poll_s=3):
    """Poll until is_done() or the budget runs out. Returns state done|timeout
    and the actual elapsed seconds (never a bare timeout)."""
    t0 = clock()
    while True:
        if is_done():
            return {"state": "done", "elapsed_s": round(clock() - t0, 1)}
        if clock() - t0 >= budget_s:
            return {"state": "timeout", "elapsed_s": round(clock() - t0, 1)}
        sleep(poll_s)


def fmt_wait(b, w):
    return ("wait budget={}s (p90 of {} earlier turn(s)={}s x k={}, floor {}s, cap {}s, capped={}) "
            "state={} elapsed={}s").format(b["budget_s"], b["turns"], b["p90_s"], b["k"], b["floor_s"],
                                           b["cap_s"], b["capped"], w["state"], w["elapsed_s"])


def miss_inputs(expected_slug, hrefs, new_links, reply_len, elapsed_s, wait_s=WAIT_S):
    """Everything needed to tell a load timeout from a product non-answer from a
    slug mismatch, with no names: hashes, counts, lengths, seconds."""
    slugs = sorted({(h or "").rstrip("/").rsplit("/", 1)[-1].casefold() for h in hrefs} - {""})
    return {"any_person_link": new_links > 0, "new_person_links": int(new_links),
            "expected_slug_sha8": _sha8(expected_slug),
            "linked_slug_sha8s": [_sha8(x) for x in slugs],
            "reply_len": int(reply_len), "elapsed_s": round(float(elapsed_s), 1),
            "wait_s": wait_s, "timed_out": float(elapsed_s) >= wait_s - 3}


def fmt_miss_inputs(m):
    return ("any_person_link={} new_person_links={} expected_sha8={} linked_sha8s={} "
            "reply_len={} elapsed={}s of {}s timed_out={} (names withheld)").format(
        m.get("any_person_link"), m.get("new_person_links"), m.get("expected_slug_sha8"),
        ",".join(m.get("linked_slug_sha8s") or []) or "-", m.get("reply_len"),
        m.get("elapsed_s"), m.get("wait_s"), m.get("timed_out"))


def person_link_selector(name):
    """The chat link to THIS person's page, never merely the newest wiki link.

    v1.0.106 c6 quiet re-run: two seed asks replied late, their links landed
    during the real-person ask, and the probe clicked the newest link, which
    was the seed's page, and judged it as the real person's."""
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").casefold()).strip("-")
    # The trailing slash keeps jane-doe from matching jane-doe-smith.
    return 'main a[href*="/People/{0}/"], main a[href*="/people/{0}/"]'.format(slug) if slug else None


def click_own_person_link(page, name):
    """Activate only the asked person's link; absence is measured, not substituted."""
    link = page.locator(person_link_selector(name)).last
    if link.count() == 0:
        return False
    activate_element_with_keyboard(link, person_link_selector(name), timeout_ms=30000)
    return True


def _wait_chat_idle(page, max_s=WAIT_CAP_S, stable_s=10):
    """Until the chat transcript stops growing: a reply still streaming, or a
    queued ask, must not be read as the answer to the next one."""
    t0, last, since = time.time(), -1, time.time()
    while time.time() - t0 < max_s:
        n = len(page.inner_text("main"))
        if n != last:
            last, since = n, time.time()
        elif time.time() - since >= stable_s:
            return True
        time.sleep(2)
    return False


def _norm(t):
    return " ".join((t or "").split()).casefold()


def classify_person_page(html, name):
    """Classify the IFRAME document's markup (never the app shell around it):
    raw_404 (the wiki server's bare error page), not_built (the proxy's styled
    'still being written' page), rendered (a page with an h1) or blank (no h1
    and no marker: still loading). Pure, so --self-test runs it on markup.

    v1.0.106 candidate 6 walk: the old reader took the first /wiki/ frame 4s
    after the click and read an h1 that was not there yet, so a page that the
    screenshot shows rendered, heading and all, was recorded as 'unnamed'."""
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.depth_h1, self.skip, self.h1, self.text = 0, 0, [], []

        def handle_starttag(self, tag, attrs):
            if tag in ("script", "style"):
                self.skip += 1
            elif tag == "h1":
                self.depth_h1 += 1

        def handle_endtag(self, tag):
            if tag in ("script", "style") and self.skip:
                self.skip -= 1
            elif tag == "h1" and self.depth_h1:
                self.depth_h1 -= 1
                self.h1.append("\n")

        def handle_data(self, data):
            if self.skip:
                return
            self.text.append(data)
            if self.depth_h1:
                self.h1.append(data)

    p = P()
    p.feed(html or "")
    txt = _norm(" ".join(p.text))
    h1 = _norm(" ".join(p.h1))
    raw404 = ("error code: 404" in txt) or ("file not found" in txt)
    not_built = "is still being written" in txt
    named = bool(name) and _norm(name) in h1
    if raw404:
        state = "raw_404"
    elif not_built:
        state = "not_built"
    elif h1:
        state = "rendered"
    else:
        state = "blank"
    return {"state": state, "heading_names_person": named, "h1": h1}


def _person_page_facts(page, name, public_name=True, wait_s=30):
    """What the person page actually shows: never trust 'the sidebar stayed'.
    Reads the document INSIDE the app's wiki iframe, polling until it is past
    loading. The h1 text and the expected name are kept only for the seed
    person (public_name); a real person's are withheld from every record."""
    t0, facts = time.time(), {"state": "no_frame"}
    while True:
        try:
            el = page.query_selector('iframe[src*="/wiki/"]') or page.query_selector("iframe")
            frame = el.content_frame() if el else None
            if frame is not None:
                try:
                    frame.wait_for_load_state("load", timeout=10000)
                except Exception:
                    pass
                facts = classify_person_page(frame.content(), name)
        except Exception as exc:
            facts = {"state": "unreadable", "error": _err(exc, 120)}
        if facts["state"] in ("rendered", "not_built", "raw_404") or time.time() - t0 > wait_s:
            break
        time.sleep(2)
    h1 = facts.pop("h1", None)
    if public_name:
        facts["h1_read"], facts["expected"] = h1, name
    else:
        facts["h1_read"] = facts["expected"] = "<withheld>"
    return facts

def collect(base, token, out_dir, allow_write=False, tailscale_running="unknown"):
    from playwright.sync_api import sync_playwright

    os.makedirs(out_dir, exist_ok=True)
    facts = {"tailscale_running": tailscale_running}
    today = time.strftime("%Y-%m-%d")

    with sync_playwright() as pw:
        engine = os.environ.get("HUB_SCREENS_ENGINE", "webkit")
        facts["engine"] = engine
        try:
            browser = getattr(pw, engine).launch(headless=True)
        except Exception as exc:
            raise CannotRun("the {} engine would not launch ({}); run "
                            "`python -m playwright install {}` on the driver. "
                            "No fallback to another engine.".format(engine, str(exc)[:120], engine))
        ctx = browser.new_context(viewport={"width": 1280, "height": 900})
        ctx.add_init_script(
            "try { localStorage.setItem('zeroclaw_token', %s); } catch (e) {}" % json.dumps(token))
        page = ctx.new_page()
        console_errors = []
        page.on("console", lambda m: console_errors.append("%s: %s" % (m.type, m.text[:300])) if m.type in ("error", "warning") else None)
        page.on("pageerror", lambda e: console_errors.append("pageerror: %s" % str(e)[:300]))
        done_count = [0]   # chat socket done frames seen so far

        def _on_ws(ws):
            ws.on("framereceived", lambda payload: done_count.__setitem__(0, done_count[0] + (1 if frame_is_done(payload) else 0)))
        page.on("websocket", _on_ws)
        turn_secs = []     # elapsed of this walk's completed chat turns
        if os.environ.get("HUB_SCREENS_RED_CONTROL") == "strip-wiki-session":
            # RED CONTROL: reproduce v1.0.105. There the wiki's stylesheets and
            # scripts were fetched from /wiki/... with no credential. Rewrite every
            # non-document request under /wiki/s/<session>/ back to /wiki/, so the
            # check must go RED if it can see that failure at all.
            import re as _re

            def _strip(route, request):
                if request.resource_type != "document":
                    return route.continue_(url=_re.sub(r"/wiki/s/[^/]+/", "/wiki/", request.url))
                return route.continue_()
            page.route("**/wiki/s/**", _strip)
            facts["red_control"] = "strip-wiki-session"

        def nav(path):
            # Client-side, as the app does. A direct GET of /wiki reaches the
            # gateway's wiki PROXY (a 401 without a token), not the Hub page.
            if not page.url.startswith(base):
                page.goto(base + "/", wait_until="domcontentloaded", timeout=45000)
                time.sleep(2)
            link = page.locator('a[href="%s"]' % path)
            if link.count() > 0:
                label = "nav" + re.sub(r"[^a-z0-9]+", "-", path.lower()).strip("-")
                click_navigation(page, 'a[href="%s"]' % path, out_dir, label, console_errors)
            else:
                page.evaluate("p => { history.pushState({}, '', p);"
                              " dispatchEvent(new PopStateEvent('popstate')); }", path)
            time.sleep(1)

        # -- wiki (first: the check Andy cannot launch without) -------------
        sheets, scripts, denied = [], [], []

        def on_resp(r):
            try:
                rt = r.request.resource_type
                row = {"url": redact_url(r.url), "status": r.status,
                       "content_type": r.headers.get("content-type", "")}
                if rt == "stylesheet":
                    sheets.append(row)
                elif rt == "script" and "/wiki/" in r.url:
                    scripts.append(row)
                if r.status == 401:
                    denied.append(row)
            except Exception:
                pass

        page.on("response", on_resp)
        w = {"loaded": False, "stylesheets": sheets, "scripts": scripts, "denied": denied}
        try:
            nav("/wiki")
            page.wait_for_selector(SIGNED_WIKI_IFRAME, timeout=45000)
            element, frame = signed_wiki_frame(page)
            if frame is None:
                raise RuntimeError("no signed wiki frame")
            frame.wait_for_load_state("load", timeout=45000)
            w["frame_url_session"] = (element.get_attribute("src") or "").startswith("/wiki/s/")
            time.sleep(2)
            info = frame.evaluate("""() => {
                const h = document.querySelector('.md-header, header');
                return {
                  header_found: !!h,
                  header_bg: h ? getComputedStyle(h).backgroundColor : '',
                  body_font: getComputedStyle(document.body).fontFamily,
                };
            }""")
            w.update(info)
            w["loaded"] = True
            shot = os.path.join(out_dir, "wiki.png")
            page.screenshot(path=shot, full_page=False)
            w["screenshot"] = shot
        except Exception as exc:
            w["error"] = _err(exc)
        page.remove_listener("response", on_resp)
        facts["wiki"] = w

        # -- timeline ------------------------------------------------------
        t = {"today": today}
        try:
            nav("/timeline")
            page.wait_for_selector("[data-timeline-row]", timeout=45000)
            time.sleep(1.5)
            box = page.evaluate("""() => {
                const el = document.querySelector('[data-timeline-today]');
                if (!el) return null;
                const r = el.getBoundingClientRect();
                return {top: r.top, h: window.innerHeight};
            }""")
            t["today_top"] = box and box["top"]
            t["today_in_view"] = bool(box) and -5 <= box["top"] < box["h"] * 0.6
            page.screenshot(path=os.path.join(out_dir, "timeline.png"))
            for _ in range(8):
                page.evaluate("""() => {
                    const s = document.querySelector('[data-timeline-older]');
                    if (s) s.scrollIntoView({block: 'end'});
                }""")
                time.sleep(1.2)
            t["rows"] = page.evaluate("""() => Array.from(
                document.querySelectorAll('[data-timeline-row]')).map(e => ({
                  kind: e.getAttribute('data-timeline-kind'),
                  day: e.getAttribute('data-timeline-day'),
                  title: e.getAttribute('data-timeline-title')}))""")
        except Exception as exc:
            t["error"] = _err(exc)
        try:
            r = page.context.request.get(base + TIMELINE_API_PATH, timeout=60000,
                                         headers={"Authorization": "Bearer " + token})
            t.update(timeline_api_kinds(r.status, r.text()))
        except Exception as exc:
            t["box_kinds_error"] = "timeline API unreachable: " + _err(exc, 120)
        facts["timeline"] = t

        # -- people --------------------------------------------------------
        pp = {}
        try:
            nav("/people")
            pp = collect_people(page, base, token, out_dir)
        except Exception as exc:
            pp["error"] = _err(exc)
        facts["people"] = pp

        # -- settings: Tailscale switch -----------------------------------
        st = {}
        try:
            nav("/preferences")
            page.wait_for_selector("[role=switch]", timeout=30000)
            st["tailscale_toggle"] = page.evaluate("""() => {
                const rows = Array.from(document.querySelectorAll('*')).filter(
                  n => n.children.length === 0 && /Tailscale/i.test(n.textContent || ''));
                for (const r of rows) {
                  let n = r;
                  for (let i = 0; i < 6 && n; i++, n = n.parentElement) {
                    const sw = n.querySelector && n.querySelector('[role=switch]');
                    if (sw) return sw.getAttribute('aria-checked') === 'true';
                  }
                }
                return null;
            }""")
        except Exception as exc:
            st["error"] = _err(exc)
        facts["settings"] = st

        # -- bursar --------------------------------------------------------
        c = {"loaded": False}
        try:
            nav("/cost")
            page.wait_for_selector("text=/work done/i", timeout=30000)  # v1.0.112 Bursar copy: "Work done" card; "model calls" no longer on the page
            c["loaded"] = True
            page.screenshot(path=os.path.join(out_dir, "cost.png"))
        except Exception as exc:
            c["error"] = _err(exc)
        facts["cost"] = c

        # -- a chat citation to a person page stays inside the app ----------
        pl = {"person_checked": False}
        who = os.environ.get("HUB_SCREENS_PERSON") or os.environ.get("OSTLER_GATE_KNOWN_PERSON")
        if allow_write and who:
            pl["person_checked"] = True
            try:
                nav("/chat")
                # Ask THREE times. Whether a reply links the person depended on
                # the model's formatting (a path in backticks carried no anchor
                # on v1.0.106 candidate 5), so one lucky reply proves nothing.
                sel = 'main a[href*="/wiki/"], main a[href*=":8044"]'
                asks = []
                for _ in range(3):
                    _wait_chat_idle(page)
                    before = page.locator(sel).count()
                    before_text = len(page.inner_text("main"))
                    box = page.wait_for_selector("textarea", timeout=30000)
                    box.fill("Who is {}? Include a link to their wiki page.".format(who))
                    box.press("Enter")
                    got, replied = False, False
                    done0 = done_count[0]
                    bud = chat_wait_budget(turn_secs)
                    w = wait_for_reply(lambda: page.locator(sel).count() > before or done_count[0] > done0,
                                       bud["budget_s"])
                    if w["state"] == "done":
                        turn_secs.append(w["elapsed_s"])
                    replied = (w["state"] == "done"
                               or len(page.inner_text("main")) > before_text + len(who) + 80)
                    got = page.locator(sel).count() > before
                    if replied and not got:
                        time.sleep(5)
                        got = page.locator(sel).count() > before
                    print("  seed ask: " + fmt_wait(bud, w))
                    asks.append({"replied": replied, "anchor": got,
                                 "status": ("got" if got else "replied-no-link" if replied else "timed-out"),
                                 "elapsed_s": w["elapsed_s"], "wait": fmt_wait(bud, w)})
                pl["asks"] = asks
                _wait_chat_idle(page)
                pl["link_is_this_person"] = page.locator(person_link_selector(who)).count() > 0
                pl["raw_port_links"] = page.locator('main a[href*=":8044"]').count()
                if not pl["link_is_this_person"]:
                    pl["selection_refused"] = "asked-person link absent; no generic fallback was clicked"
                else:
                    click_own_person_link(page, who)
                    time.sleep(4)
                    pl["url_in_app"] = page.url.startswith(base)
                    pl["sidebar_present"] = page.locator('a[href="/timeline"]').count() > 0
                    fr = next((f2 for f2 in page.frames if "/wiki/" in (f2.url or "")), None)
                    pl["person_frame_loaded"] = fr is not None
                    pl["page"] = _person_page_facts(page, who, public_name=True)
                    page.screenshot(path=os.path.join(out_dir, "person.png"))
                    pl["screenshot"] = os.path.join(out_dir, "person.png")
                # A real person WITH a compiled page must render their own
                # heading (name withheld from every public record: only the
                # facts below are kept, never the name).
            except Exception as exc:
                pl["error"] = _err(exc)
            real = os.environ.get("HUB_SCREENS_REAL_PERSON")
            if real:
                # The seed ask above leaves the page ON the person page, where
                # there is no chat box: go back to chat first (candidate 6 timed
                # out here, and the arm silently read as NOT MEASURED).
                rp = {"checked": True}
                mine = (slug_link_selector(os.environ.get("HUB_SCREENS_REAL_PERSON_SLUG"))
                        or person_link_selector(real))
                try:
                    nav("/chat")
                    _wait_chat_idle(page)
                    before = page.locator(mine).count()
                    any_before = page.locator(ANY_PERSON_LINK).count()
                    box = page.wait_for_selector("textarea", timeout=30000)
                    box.fill("Who is {}? Include a link to their wiki page.".format(real))
                    box.press("Enter")
                    rtext0 = len(page.inner_text("main"))
                    done1 = done_count[0]
                    bud = chat_wait_budget(turn_secs)
                    w = wait_for_reply(lambda: page.locator(mine).count() > before or done_count[0] > done1,
                                       bud["budget_s"])
                    if w["state"] == "done" and page.locator(mine).count() <= before:
                        time.sleep(5)   # the link can land just after the done frame
                    elapsed = w["elapsed_s"]
                    rp["wait"] = {"state": w["state"], "elapsed_s": elapsed, "budget": bud}
                    print("  real-person ask: " + fmt_wait(bud, w))
                    # Only a link to THIS person's page counts, never the
                    # newest link in the chat.
                    rp["anchor"] = page.locator(mine).count() > before
                    # Product miss vs harness miss: did the reply link ANYONE?
                    # Hashed, no names.
                    new_links = max(0, page.locator(ANY_PERSON_LINK).count() - any_before)
                    rp["any_person_link"] = new_links > 0
                    hrefs = page.eval_on_selector_all(
                        ANY_PERSON_LINK, "els => els.map(e => e.getAttribute('href') || '')")
                    rp["person_links_fp"] = link_fingerprint(hrefs)
                    want = (os.environ.get("HUB_SCREENS_REAL_PERSON_SLUG")
                            or re.sub(r"[^a-z0-9]+", "-", real.casefold()).strip("-"))
                    # Recorded BEFORE any activation, so an error later cannot lose it.
                    rp["miss_inputs"] = miss_inputs(want, hrefs, new_links,
                                                    max(0, len(page.inner_text("main")) - rtext0), elapsed,
                                                    wait_s=bud["budget_s"])
                    print("  real-person ask: anchor={} {}".format(rp["anchor"], fmt_miss_inputs(rp["miss_inputs"])))
                    rp["link_is_this_person"] = rp["anchor"]
                    if not rp["anchor"] and rp["any_person_link"]:
                        # Instrument, don't guess: open what WAS linked and read
                        # its own heading against the asked person.
                        activate_element_with_keyboard(page.locator(ANY_PERSON_LINK).last, "linked person", timeout_ms=30000)
                        time.sleep(4)
                        pf = _person_page_facts(page, real, public_name=False)
                        rp["link_miss"] = classify_link_miss(want, hrefs, pf.get("heading_names_person"))
                    if rp["anchor"]:
                        activate_element_with_keyboard(page.locator(mine).last, "asked-person link", timeout_ms=30000)
                        time.sleep(4)
                        rp["page"] = _person_page_facts(page, real, public_name=False)
                        # NO screenshot: the page shows a real person's name, and the
                        # walk record is public (CM051). Facts only, name withheld.
                except Exception as exc:
                    rp["error"] = _scrub_name(_err(exc), real)
                pl["real_person"] = rp
        facts["person_link"] = pl

        # -- home: Not me persists (WRITES: walk boxes only) ---------------
        hm = {"not_me_checked": False}
        if allow_write:
            try:
                page.goto(base + "/", wait_until="domcontentloaded", timeout=45000)
                btn = page.wait_for_selector("button:has-text('Not me')", timeout=30000)
                card = btn.evaluate("b => { let n=b; for (let i=0;i<8&&n;i++,n=n.parentElement)"
                                    " { const h=n.querySelector&&n.querySelector('h3,h2');"
                                    " if (h) return h.textContent; } return ''; }")
                activate_element_with_keyboard(btn, "Not me button", timeout_ms=30000)
                time.sleep(3)
                page.reload(wait_until="domcontentloaded")
                time.sleep(4)
                hm.update({"not_me_checked": True, "not_me_card": card,
                           "not_me_gone_after_reload":
                               bool(card) and page.locator("text=" + json.dumps(card)).count() == 0})
            except Exception as exc:
                hm["error"] = _err(exc)
        facts["home"] = hm

        browser.close()
    return facts


# ---------------------------------------------------------------------------
# self-test: every assertion must be able to fail
# ---------------------------------------------------------------------------

def _good():
    return {
        "tailscale_running": "yes", "engine": "webkit",
        "person_link": {"person_checked": True, "url_in_app": True, "sidebar_present": True,
                        "person_frame_loaded": True, "raw_port_links": 0,
                        "link_is_this_person": True,
                        "asks": [{"replied": True, "anchor": True}] * 3,
                        "page": {"state": "not_built", "heading_names_person": False},
                        "real_person": {"checked": True, "anchor": True, "link_is_this_person": True,
                                        "page": {"state": "rendered", "heading_names_person": True}}},
        "wiki": {"loaded": True, "header_found": True, "header_bg": "rgb(122, 31, 31)",
                 "body_font": '"Inter", sans-serif', "screenshot": "/tmp/w.png",
                 "frame_url_session": True, "denied": [],
                 "scripts": [{"url": "u/wiki/s/x/assets/b.js", "status": 200,
                              "content_type": "application/javascript"}],
                 "stylesheets": [{"url": "u/assets/main.css", "status": 200,
                                  "content_type": "text/css"}]},
        "timeline": {"today": "2026-09-28", "today_in_view": True, "today_top": 40,
                     "box_kinds": ["meeting", "message"],
                     "rows": [{"kind": "meeting", "day": "2026-09-28", "title": "Lunch"},
                              {"kind": "message", "day": "2026-09-20",
                               "title": "WhatsApp with A"}] * 6},
        "people": {"names": ["person one", "person two", "someone" + "@" + "examplemail.co.uk", "a.person" + "@" + "bigco-group.com"],
                   "api": {"names": ["person one", "person two", "someone" + "@" + "examplemail.co.uk",
                                     "a.person" + "@" + "bigco-group.com", "person three", "person four"]}},
        "home": {"not_me_checked": True, "not_me_card": "X", "not_me_gone_after_reload": True},
        "settings": {"tailscale_toggle": True},
        "cost": {"loaded": True},
    }


MUTANTS = [
    ("wiki stylesheet served as JSON 401", lambda f: f["wiki"]["stylesheets"].__setitem__(
        0, {"url": "u", "status": 401, "content_type": "application/json"})),
    ("wiki script refused", lambda f: f["wiki"]["scripts"].__setitem__(
        0, {"url": "u", "status": 401, "content_type": "application/json"})),
    ("wiki 401 in the network log", lambda f: f["wiki"]["denied"].append({"url": "u", "status": 401})),
    ("wiki not on the session path (v1.0.105 behaviour)",
     lambda f: f["wiki"].update(frame_url_session=False)),
    ("checked in chromium, not webkit", lambda f: f.update(engine="chromium")),
    ("person link left the app", lambda f: f["person_link"].update(sidebar_present=False)),
    ("chat reply links the raw wiki port", lambda f: f["person_link"].update(raw_port_links=1)),
    ("person link opens the raw wiki 404 page (sidebar intact)",
     lambda f: f["person_link"].update(page={"state": "raw_404", "heading_names_person": False})),
    ("the seed link clicked was another reply's link",
     lambda f: f["person_link"].update(link_is_this_person=False)),
    ("the real-person link clicked was another reply's link",
     lambda f: f["person_link"]["real_person"].update(link_is_this_person=False)),
    ("a rendered person page names someone else",
     lambda f: f["person_link"].update(page={"state": "rendered", "heading_names_person": False})),
    ("a real person's page renders but names someone else",
     lambda f: f["person_link"].update(real_person={"checked": True, "anchor": True,
                                                    "page": {"state": "rendered",
                                                             "heading_names_person": False}})),
    ("a real person's compiled page does not render",
     lambda f: f["person_link"].update(real_person={"checked": True, "anchor": True,
                                                    "page": {"state": "raw_404"}})),
    ("one of 3 replies carried no person link (path in backticks)",
     lambda f: f["person_link"].update(asks=[{"replied": True, "anchor": True},
                                             {"replied": True, "anchor": False},
                                             {"replied": True, "anchor": True}])),
    ("wiki header unpainted", lambda f: f["wiki"].update(header_bg="rgba(0, 0, 0, 0)")),
    ("wiki browser-default font", lambda f: f["wiki"].update(body_font="Times")),
    ("wiki never loaded", lambda f: f["wiki"].update(loaded=False)),
    ("wiki no screenshot", lambda f: f["wiki"].update(screenshot=None)),
    ("timeline opens a year ahead", lambda f: f["timeline"].update(today_in_view=False)),
    ("timeline has no history", lambda f: f["timeline"].update(
        rows=[{"kind": "meeting", "day": "2026-09-29", "title": "x"}] * 3)),
    ("timeline all MEETING", lambda f: f["timeline"].update(
        rows=[{"kind": "meeting", "day": "2026-09-20", "title": "t%d" % i} for i in range(12)])),
    ("timeline box unknown but all MEETING on screen", lambda f: f["timeline"].update(
        box_kinds=None, box_kinds_error="HTTP 401",
        rows=[{"kind": "meeting", "day": "2026-09-20", "title": "t%d" % i} for i in range(12)])),
    ("timeline bare channel title", lambda f: f["timeline"]["rows"].append(
        {"kind": "message", "day": "2026-09-20", "title": "whatsapp"})),
    ("people contains a company", lambda f: f["people"]["names"].append("acme promotions")),
    ("people contains a role address", lambda f: f["people"]["names"].append("support@example.com")),
    ("people contains a domain as a name", lambda f: f["people"]["names"].append("Examplefare.co.uk")),
    ("people API list holds a company the screen window never rendered",
     lambda f: f["people"]["api"]["names"].append("acme promotions")),
    ("people API list holds a role address past the screen window",
     lambda f: f["people"]["api"]["names"].append("noreply@example.com")),
    ("not me came back", lambda f: f["home"].update(not_me_gone_after_reload=False)),
    ("tailscale switch disagrees", lambda f: f["settings"].update(tailscale_toggle=False)),
    ("bursar did not render", lambda f: f["cost"].update(loaded=False)),
]


def self_test():
    import copy
    f0 = copy.deepcopy(_good())
    f0["person_link"] = {"person_checked": False}
    row = [ok for n, ok, _ in judge(f0) if n.startswith("chat: a person link")]
    if row != [None]:
        print("SELF-TEST FAIL: an unmeasured person link must be an explicit CANNOT-RUN row, got {}".format(row))
        return EX_FAIL
    print("  ok    unmeasured person link is an explicit CANNOT-RUN row")
    # PRIVACY ARM: no person slug may reach the public walk record, through
    # the network recorder or a failure detail.
    slug = "zz-real-person-slug"
    leak = copy.deepcopy(_good())
    leak["wiki"]["stylesheets"] = [{"url": "http://h/wiki/s/k/People/%s/x.css" % slug,
                                    "status": 404, "content_type": "text/html"}]
    leak["wiki"]["denied"] = [{"url": "http://h/wiki/People/%s/" % slug, "status": 401}]
    printed = " ".join(d for _, _, d in judge(leak))
    if slug in printed or slug in redact_url("http://h/wiki/People/%s/?a=1" % slug):
        print("SELF-TEST FAIL: a person slug reached the record: redact_url is not applied")
        return EX_FAIL
    print("  ok    no person slug reaches the record (network rows and failure details)")
    # EXCEPTION ARM: a Playwright error quotes the frame URL, slug and all.
    exc = RuntimeError('Timeout 30000ms exceeded.\nnavigated to "http://127.0.0.1:30330/wiki/s/k/People/%s/"' % slug)
    err = copy.deepcopy(_good())
    err["person_link"]["error"] = _err(exc)
    err["person_link"]["sidebar_present"] = False
    err["person_link"]["real_person"] = {"checked": True, "anchor": True, "error": _err(exc)}
    printed = " ".join(d for _, _, d in judge(err)) + json.dumps(err)
    if slug in printed or slug in _err(exc):
        print("SELF-TEST FAIL: a person slug in an exception reached the record: _err is not applied")
        return EX_FAIL
    print("  ok    no person slug reaches the record through an exception message")
    # LOCATOR ARM: a timeout on the own-link wait quotes the selector, which
    # carries the slug under /People/ and /people/.
    loc_exc = RuntimeError("Locator.click: Timeout 30000ms exceeded.\nCall log:\nwaiting for locator('"
                           + person_link_selector("Jane Doe") + "').last")
    loc = copy.deepcopy(_good())
    loc["person_link"]["real_person"] = {"checked": True, "anchor": True, "error": _err(loc_exc)}
    printed = " ".join(d for _, _, d in judge(loc)) + json.dumps(loc)
    if "jane-doe" in printed.lower():
        print("SELF-TEST FAIL: a person slug in a quoted locator reached the record: redaction is case-sensitive or overruns")
        return EX_FAIL
    print("  ok    no person slug reaches the record through a quoted locator (either case)")
    # MARKUP ARMS: the classifier runs on the iframe document's markup, and
    # each of the three pages it must tell apart is a fixture here.
    rendered = ('<html><head><style>h1{x:1}</style></head><body><nav>People'
                ' &gt; Jane Doe</nav><article class="md-content__inner"><h1 id="jane-doe">'
                '\n  Jane   Doe\n</h1><p>Works at Acme Corp.</p></article></body></html>')
    # The gateway's not-built page, as wiki_proxy.rs person_page_not_built emits it.
    not_built = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Jane Doe'
                 '</title><style>h1{font-size:22px}</style></head><body><main><h1>Jane Doe</h1>'
                 '<p>Jane Doe&#39;s page is still being written. It appears after the next'
                 ' wiki update.</p></main></body></html>')
    raw_404 = ('<html><head><title>Error response</title></head><body><h1>Error response'
               '</h1><p>Error code: 404</p><p>Message: File not found.</p></body></html>')
    blank = '<html><body><div id="app"></div></body></html>'
    arms = [("rendered", rendered, "rendered", True), ("not_built", not_built, "not_built", True),
            ("raw_404", raw_404, "raw_404", False), ("blank (loading)", blank, "blank", False)]
    for label, html, want, named in arms:
        got = classify_person_page(html, "Jane Doe")
        if got["state"] != want or got["heading_names_person"] != named:
            print("SELF-TEST FAIL: {} markup classified {} (heading_names_person={}), want {} ({})".format(
                label, got["state"], got["heading_names_person"], want, named))
            return EX_FAIL
        print("  ok    {} markup classified {}".format(label, want))
    if classify_person_page(rendered, "John Smith")["heading_names_person"]:
        print("SELF-TEST FAIL: a rendered page for another person was read as naming the asked person")
        return EX_FAIL
    print("  ok    a rendered page for another person does not name the asked person")
    # OWN-LINK ARM: the selector for a person matches that person's page and
    # no other person's.
    own = person_link_selector("Jane Doe")
    if not own or "/People/jane-doe/" not in own or "john-smith" in own \
            or person_link_selector("John Smith") == own:
        print("SELF-TEST FAIL: person_link_selector does not single out the asked person: {!r}".format(own))
        return EX_FAIL
    print("  ok    the link selector singles out the asked person's page")
    # ACTIVATION ARM: exercise the production helper with an absent own link and an
    # available generic link. The generic link must never become the substitute.
    class FakeLink:
        def __init__(self, page, selector, count):
            self.page, self.selector, self.count_value = page, selector, count
        @property
        def last(self):
            return self
        def count(self):
            return self.count_value
        def evaluate(self, expression):
            if expression == "el => document.activeElement === el":
                return bool(self.page.focused) and self.page.focused[-1] == self.selector
            if "getBoundingClientRect" in expression:
                self.page.state_reads.append(self.selector)
                return {"present": True, "target": "a", "visible": True, "enabled": True,
                        "in_viewport": True, "covered_by": None}
            raise AssertionError("unexpected state expression")
        def focus(self, timeout):
            self.page.focused.append(self.selector)
        def press(self, key, timeout):
            if key != "Enter" or not self.page.focused or self.page.focused[-1] != self.selector:
                raise AssertionError("Enter pressed without the asked-person link focused")
            self.page.activated.append((self.selector, key))
        def click(self):
            raise AssertionError("raw pointer activation is forbidden")
    class FakePage:
        def __init__(self, own_count):
            self.own_count, self.state_reads, self.focused, self.activated = own_count, [], [], []
        def locator(self, selector):
            return FakeLink(self, selector, self.own_count if selector == own else 1)
    present = FakePage(1)
    if not click_own_person_link(present, "Jane Doe") or present.state_reads != [own] \
            or present.focused != [own] or present.activated != [(own, "Enter")]:
        print("SELF-TEST FAIL: the present own-link path did not evaluate, focus and Enter exactly the asked person's link")
        return EX_FAIL
    absent = FakePage(0)
    if click_own_person_link(absent, "Jane Doe") or absent.state_reads or absent.focused or absent.activated:
        print("SELF-TEST FAIL: an absent own link fell through to a generic link")
        return EX_FAIL
    print("  ok    own-link keyboard activation has positive and no-generic-fallback controls")
    missing = copy.deepcopy(_good())
    missing["person_link"].update(link_is_this_person=False,
                                  selection_refused="asked-person link absent; no generic fallback was clicked")
    own_row = [ok for n, ok, _ in judge(missing) if n.startswith("chat: the asked person's own link")]
    open_row = [ok for n, ok, _ in judge(missing) if n.startswith("chat: a person link opens")]
    if own_row != [False] or open_row != [None]:
        print("SELF-TEST FAIL: absent own link must stay a product FAIL with destination CANNOT-RUN, got {} / {}".format(
            own_row, open_row))
        return EX_FAIL
    print("  ok    absent own link stays red while its destination is honestly unmeasured")
    # N/A ARM: 'still being written' is judged only on the not-built page.
    na = copy.deepcopy(_good())
    na["person_link"]["page"] = {"state": "rendered", "heading_names_person": True}
    row = [ok for n, ok, _ in judge(na) if n.startswith("chat: a not-yet-built")]
    if row != [NA]:
        print("SELF-TEST FAIL: the still-being-written arm on a rendered page must be N/A, got {}".format(row))
        return EX_FAIL
    print("  ok    still-being-written arm is N/A on a rendered page")
    # PEOPLE API ARMS: an unread, degraded or failed people API is NOT
    # MEASURED, never an empty list that reads as "no organisations".
    full = "people: no organisations or automated senders in the list"
    for label, api in [("API not read", None),
                       ("API degraded", people_api_facts(200, json.dumps(
                           {"people": [], "total": 0, "degraded": True, "reason": "qdrant down"}))),
                       ("API 401", people_api_facts(401, "")),
                       ("API not JSON", people_api_facts(200, "<html>")),
                       ("API 0 rows while the screen has rows", people_api_facts(200, json.dumps(
                           {"people": [], "total": 0})))]:
        u = copy.deepcopy(_good())
        if api is None:
            u["people"].pop("api")
        else:
            u["people"]["api"] = api
        row = [ok for n, ok, _ in judge(u) if n.startswith(full)]
        if row != [None]:
            print("SELF-TEST FAIL: {} must be an explicit CANNOT-RUN row, got {}".format(label, row))
            return EX_FAIL
        print("  ok    {} is an explicit CANNOT-RUN row".format(label))
    got = people_api_facts(200, json.dumps({"people": [{"name": "a b"}, {"name": None}], "total": 2}))
    if got != {"names": ["a b", ""], "total": 2}:
        print("SELF-TEST FAIL: people_api_facts misread a good body: {}".format(got))
        return EX_FAIL
    print("  ok    people_api_facts reads every name from a good body")
    for st, body, want in ((200, json.dumps({"items": [{"kind": "event"}, {"kind": "event"}, {"kind": "message"}, {}]}),
                            {"box_kinds": ["event", "message"]}),
                           (401, "{}", None), (200, "not json", None), (200, "{}", None)):
        got = timeline_api_kinds(st, body)
        if (want is not None and got != want) or (want is None and "box_kinds_error" not in got):
            print("SELF-TEST FAIL: timeline_api_kinds misread HTTP {} {!r}: {}".format(st, body[:20], got))
            return EX_FAIL
    print("  ok    timeline_api_kinds reads kinds from a good body and errors on a bad one")
    base = judge(_good())
    bad = [n for n, ok, _ in base if not ok]
    if bad:
        print("SELF-TEST BROKEN: the good fixture fails: " + "; ".join(bad))
        return EX_FAIL
    missed = []
    for name, mutate in MUTANTS:
        f = copy.deepcopy(_good())
        mutate(f)
        if all(ok for _, ok, _ in judge(f)):
            missed.append(name)
        else:
            print("  ok    mutant caught: " + name)
    if missed:
        print("SELF-TEST FAIL: mutants NOT caught: " + "; ".join(missed))
        return EX_FAIL
    print("SELF-TEST PASS: good fixture passes, {} of {} mutants caught".format(
        len(MUTANTS), len(MUTANTS)))
    return EX_PASS


def main(argv):
    if argv[:1] == ["--self-test"]:
        return self_test()
    if argv[:1] == ["judge"]:
        facts = json.load(open(argv[1]))
    elif argv[:1] == ["collect"]:
        a = {"--allow-write": False, "--tailscale-running": "unknown"}
        i = 1
        while i < len(argv):
            if argv[i] == "--allow-write":
                a["--allow-write"] = True
                i += 1
            else:
                a[argv[i]] = argv[i + 1]
                i += 2
        try:
            token = open(a["--token-file"]).read().strip()
        except Exception as exc:
            print("CANNOT-RUN: token unreadable: {}".format(exc))
            return EX_CANNOT
        try:
            facts = collect(a["--base"], token, a["--out"], a["--allow-write"],
                            a["--tailscale-running"])
        except ImportError as exc:
            print("CANNOT-RUN: no browser on this driver ({}); install Playwright".format(exc))
            return EX_CANNOT
        except CannotRun as exc:
            print("CANNOT-RUN: {}".format(exc))
            return EX_CANNOT
        json.dump(json.loads(redact_url(json.dumps(facts))), open(os.path.join(a["--out"], "facts.json"), "w"), indent=1)
    else:
        print(__doc__)
        return 2
    results = judge(facts)
    for name, ok, detail in results:
        tag = "  N/A   " if ok == NA else ("  ok    " if ok else ("  CANNOT " if ok is None else "  FAIL  "))
        print(tag + name + ("" if ok or not detail else "  -- " + detail))
    fails = [n for n, ok, _ in results if ok is False]
    cannot = [n for n, ok, _ in results if ok is None]
    na = [n for n, ok, _ in results if ok == NA]
    print("EXAMINED: {} screen assertions ({} not measured, {} not applicable)".format(
        len(results), len(cannot), len(na)))
    if fails:
        return EX_FAIL
    return EX_CANNOT if cannot else EX_PASS


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
