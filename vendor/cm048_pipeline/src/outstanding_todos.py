"""Outstanding TODOs extraction for pre-meeting briefs.

Walks the enrichment markdown's ``## Action items`` table and emits a
per-conversation sidecar containing every action item (regardless of
owner) cross-linked to the conversation's non-user participants.

The pre-meeting brief subagent (CM041 ``meeting_syncer/brief.py``)
queries Oxigraph for ``pwg:OutstandingTodo`` triples linked to each
upcoming meeting's attendees and surfaces them as "things you said
you'd follow up on" / "things they said they'd follow up on".

# Why a separate sidecar?

The existing ``reminders_candidates`` sidecar (Phase C stub) filters
action items to the user-owned subset for Apple Reminders push. The
brief use case is reciprocal: we want commitments in BOTH directions
attached to the OTHER participant so the brief surfaces them when
that person comes back into view (a meeting next week).

# Shape

``outstanding_todos.json``::

    {
      "todos": [
        {
          "todo_id": "<deterministic UUIDv5 from convo + owner + text>",
          "subject_person_ids": ["other:alice-chen", "other:bob-tan"],
          "owner": "user" | "other:<slug>" | "<unowned>",
          "owner_display": "Andrew Operator",
          "action_text": "send the deck",
          "deadline": "2026-05-30" | null,
          "priority": "high" | "medium" | "low" | null,
          "source_conversation_id": "2026-04-15_alice_zoom",
          "source_conversation_date": "2026-04-15",
          "status": "open",
          "created_at": "<RFC3339 UTC>"
        },
        ...
      ]
    }

``subject_person_ids`` enumerates every non-user participant of the
source conversation; those are the people who are relevant to the
brief regardless of who owns the action. A todo "John sends Alice the
deck" extracted from a 1:1 with Alice surfaces when meeting Alice.
A todo extracted from a 3-person work meeting with Alice + Bob
surfaces when meeting EITHER Alice or Bob (whichever comes first).

# Best-effort parsing

The Action items table in the enrichment markdown is LLM-generated
and can drift from the expected schema (Owner | Action | Deadline |
Priority | Notes). The parser is forgiving: it accepts any column
order as long as a row contains an Owner-ish and Action-ish cell,
emits the unowned sentinel / null for missing fields, and skips rows
that look entirely empty. Quality improvements ship in v1.0.1; for
v1.0 best-effort plus the existing reminders_candidates sidecar is
the floor.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .participants import normalise_participants
from . import bulk_classifier as _bulk_classifier
from . import scam_guard as _scam_guard

logger = logging.getLogger(__name__)


# Limit on rendered text fields to keep Oxigraph triples bounded and
# prevent an LLM that ran away on a single action row from blowing up
# the brief payload. 600 chars is comfortable for any real action item
# and well under the SPARQL literal-size ceiling.
_MAX_TEXT_LEN = 600

# Sentinel for "unowned / unknown owner" in the structured ``owner``
# field. Matches the U+2014 em-dash character that the enrichment
# prompt uses in blank table cells, so the brief view can render
# exactly what the model produced. Spelled as a Python unicode escape
# so the source file itself never contains a literal em-dash byte
# (project lint guard).
UNOWNED = chr(0x2014)  # U+2014 EM DASH


@dataclass
class OutstandingTodo:
    """One action item extracted from a conversation, cross-linked to
    every non-user participant.

    Attributes
    ----------
    todo_id:
        Deterministic UUIDv5 derived from conversation_id + owner +
        action_text. Re-runs of the extractor produce the same id so
        Oxigraph upserts are idempotent.
    subject_person_ids:
        Every non-user participant's ``id`` from the conversation
        metadata (e.g. ``["other:alice-chen"]``). The brief queries
        Oxigraph for todos where ``pwg:aboutPerson`` matches any of
        the upcoming meeting's attendees.
    owner:
        ``"user"`` (the operator owns the action), ``"other:<slug>"``
        (a specific participant owns it), or ``UNOWNED`` (the em-dash
        sentinel; left in the brief so the human can chase it).
    owner_display:
        Human-readable owner name (the table's literal cell value).
        Preserved verbatim so the brief can render exactly what the
        enrichment said, even if the structured owner field was
        ambiguous.
    action_text:
        The action item itself, verbatim from the table.
    deadline:
        ISO date string if present, else ``None``. Explicit ISO dates
        pass through verbatim; relative phrasings ("by Friday", "next
        week", "tomorrow", "in 3 days") are resolved against the source
        conversation date. Absent / unparseable -> ``None`` (never
        guessed).
    priority:
        ``"high"`` / ``"medium"`` / ``"low"`` if extractable from the
        table cell, else ``None``. The enrichment prompt's heuristic
        is "urgent / ASAP / this week -> high; whenever / low priority
        -> low; everything else -> medium".
    source_conversation_id:
        The conversation this todo was extracted from. Brief readers
        use this to deep-link back to the source markdown.
    source_conversation_date:
        ISO date of the source conversation. Used by the brief to
        say "you discussed this on 2026-04-15".
    status:
        ``"open"`` by default. Flipped to ``"closed"`` only when the
        Action / Notes / Status cell carries unambiguous completion
        language ("done", "already sent", an explicit ``Status: done``
        column). Conservative: a weak or absent signal stays open so
        the brief never silently drops a live commitment.
    created_at:
        RFC3339 UTC timestamp of when the extractor ran.
    """

    todo_id: str
    subject_person_ids: list[str]
    owner: str
    owner_display: str
    action_text: str
    deadline: str | None
    priority: str | None
    source_conversation_id: str
    source_conversation_date: str
    status: str = "open"
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict:
        return asdict(self)


# ── Parsing ─────────────────────────────────────────────────────────


# Match a markdown table. The Action items section can appear in any of
# the work / coaching / one-on-one variants; the heading is always
# "## Action items" per _conventions.md and the variant prompts.
#
# The prompts pin this heading to English (``language_instruction`` in
# src/language.py), so the first alternative is the one that matches in
# practice. The localised aliases are a safety net: a small local model
# that translates the heading anyway must not make every todo in a
# non-English conversation vanish silently.
_ACTION_HEADING_ALIASES = (
    "Action\\s+items",
    # German
    "Aufgaben", "Aktionspunkte", "Handlungspunkte", "Ma\u00dfnahmen", "To-dos",
    # French
    "Actions?\\s+\u00e0\\s+mener", "Points\\s+d['\u2019]action", "T\u00e2ches", "Actions",
    # Spanish
    "Acciones", "Tareas", "Elementos\\s+de\\s+acci\u00f3n", "Puntos\\s+de\\s+acci\u00f3n",
    # Italian
    "Azioni", "Attivit\u00e0", "Punti\\s+d['\u2019]azione",
    # Japanese
    "\u30a2\u30af\u30b7\u30e7\u30f3\u30a2\u30a4\u30c6\u30e0", "\u30a2\u30af\u30b7\u30e7\u30f3", "\u30bf\u30b9\u30af", "\u3084\u308b\u3053\u3068", "\u884c\u52d5\u9805\u76ee",
    # Chinese (simplified + traditional)
    "\u884c\u52a8\u9879", "\u5f85\u529e\u4e8b\u9879", "\u5f85\u8fa6\u4e8b\u9805", "\u884c\u52d5\u9805\u76ee", "\u4efb\u52a1", "\u4efb\u52d9",
)
_ACTION_HEADING_RE = re.compile(
    r"^##\s+(?:" + "|".join(_ACTION_HEADING_ALIASES) + r")\s*$",
    re.IGNORECASE | re.MULTILINE,
)

# Localised table column names -> the canonical English key the rest of
# the extractor reads. Same safety-net purpose as the heading aliases.
_COLUMN_ALIASES = {
    "owner": (
        "verantwortlich", "zust\u00e4ndig", "responsable", "responsabile",
        "propri\u00e9taire", "\u62c5\u5f53", "\u62c5\u5f53\u8005", "\u8d1f\u8d23\u4eba", "\u8ca0\u8cac\u4eba", "\u8d1f\u8d23\u8005",
    ),
    "action": (
        "aufgabe", "ma\u00dfnahme", "massnahme", "t\u00e2che", "acci\u00f3n", "tarea",
        "azione", "attivit\u00e0", "\u30bf\u30b9\u30af", "\u5185\u5bb9", "\u4e8b\u9879", "\u4e8b\u9805", "\u4efb\u52a1", "\u4efb\u52d9",
    ),
    "deadline": (
        "frist", "f\u00e4lligkeit", "termin", "\u00e9ch\u00e9ance", "d\u00e9lai", "plazo",
        "fecha l\u00edmite", "scadenza", "\u671f\u9650", "\u7de0\u5207", "\u622a\u6b62\u65e5\u671f", "\u622a\u6b62", "\u671f\u9650",
    ),
    "priority": (
        "priorit\u00e4t", "priorit\u00e9", "prioridad", "priorit\u00e0", "\u512a\u5148\u5ea6",
        "\u4f18\u5148\u7ea7", "\u512a\u5148\u9806\u4f4d", "\u4f18\u5148\u7d1a", "\u512a\u5148\u7d1a",
    ),
    "notes": (
        "notizen", "anmerkungen", "bemerkungen", "remarques", "notes", "notas",
        "note", "\u5099\u8003", "\u5907\u6ce8", "\u5099\u8a3b", "\u30e1\u30e2",
    ),
    "status": ("status", "statut", "estado", "stato", "\u72b6\u6cc1", "\u72b6\u6001", "\u72c0\u614b"),
}
_COLUMN_LOOKUP = {
    alias: canon for canon, aliases in _COLUMN_ALIASES.items() for alias in aliases
}

# Match the next H2 heading after Action items so we know where the
# table ends. Anchoring to "^## " avoids accidentally matching ###
# subsection headings inside the table content.
_NEXT_H2_RE = re.compile(r"^##\s+\S", re.MULTILINE)


def parse_action_items_table(enrichment_md: str) -> list[dict[str, str]]:
    """Parse the ``## Action items`` markdown table.

    Returns a list of row-dicts keyed by lowercased column name. Empty
    if no Action items section exists or the section contains no table
    rows.

    Tolerant of:
    - Missing columns (returns ``""`` for the missing cell).
    - Extra columns beyond the canonical Owner/Action/Deadline/Priority/Notes.
    - "_Nothing to report._" placeholder rows (returns ``[]``).
    - Pipe characters inside cells (only splits on the outer column
      separators).
    """
    if not enrichment_md:
        return []

    heading = _ACTION_HEADING_RE.search(enrichment_md)
    if not heading:
        return []

    # Slice the markdown from the heading to the next ## section (or EOF).
    start = heading.end()
    remainder = enrichment_md[start:]
    next_h2 = _NEXT_H2_RE.search(remainder)
    section = remainder[:next_h2.start()] if next_h2 else remainder

    # Identify table rows. Markdown tables start with a header line
    # ``| Owner | Action | ... |`` followed by a separator
    # ``| --- | --- | ... |``. We look for the separator to lock onto
    # the table structure even if the LLM put prose above it.
    lines = section.strip().splitlines()
    sep_idx = None
    for i, line in enumerate(lines):
        if re.match(r"^\s*\|[\s\-:|]+\|\s*$", line):
            sep_idx = i
            break

    if sep_idx is None or sep_idx == 0:
        return []

    header_line = lines[sep_idx - 1]
    body_lines = lines[sep_idx + 1:]

    header_cells = _split_row(header_line)
    if not header_cells:
        return []
    column_keys = [
        _COLUMN_LOOKUP.get(c.strip().lower(), c.strip().lower())
        for c in header_cells
    ]

    rows: list[dict[str, str]] = []
    for line in body_lines:
        if not line.strip():
            continue
        # Stop at the first non-table line (LLMs sometimes append prose
        # below the table without a blank-line gap).
        if not line.lstrip().startswith("|"):
            break
        cells = _split_row(line)
        if not cells:
            continue
        # Pad short rows with empty cells; truncate long rows.
        cells = cells[:len(column_keys)] + [""] * max(
            0, len(column_keys) - len(cells)
        )
        row = {column_keys[i]: cells[i].strip() for i in range(len(column_keys))}
        # Drop rows where every cell is empty / placeholder.
        if all(_is_blank_cell(v) for v in row.values()):
            continue
        rows.append(row)

    return rows


def _split_row(line: str) -> list[str]:
    """Split a markdown table row into cells.

    Strips the leading + trailing pipe, then splits on internal pipes.
    Does NOT support escaped pipes inside cells (the enrichment prompt
    instructs the LLM to use the em-dash sentinel for missing cells,
    not pipes).
    """
    stripped = line.strip()
    if not stripped.startswith("|") or not stripped.endswith("|"):
        return []
    inner = stripped[1:-1]
    return inner.split("|")


# Blank-cell placeholders the LLM may emit. The em-dash (U+2014) and
# en-dash (U+2013) are constructed via chr() at module load so this
# source file itself never contains a literal dash byte that would
# trip the project lint guard.
_BLANK_CELL_VALUES = frozenset({
    "", "-", chr(0x2014), chr(0x2013), "n/a", "na", "none", "_none_",
})


def _is_blank_cell(value: str) -> bool:
    """Treat empty, em-dash, en-dash, hyphen, "n/a" placeholders as blank."""
    return value.strip().lower() in _BLANK_CELL_VALUES


# ── Owner resolution ────────────────────────────────────────────────


def resolve_owner(owner_cell: str, participants: list[dict]) -> tuple[str, str]:
    """Map an Owner cell to a structured (owner_id, owner_display) pair.

    The enrichment prompt instructs the LLM to use the participant's
    display name in the Owner column (e.g. ``Andrew Operator`` or
    ``Alice Chen``). We resolve back to the structured participant id
    so the brief subagent can filter by owner.

    Match strategy:
    1. Exact case-insensitive match on participant display name.
    2. First-token match (``Andrew`` -> ``Andrew Operator``).
    3. Fall back to the ``UNOWNED`` sentinel.

    Returns
    -------
    tuple[str, str]
        ``(owner_id, owner_display)`` where ``owner_id`` is one of
        ``"user"``, ``"other:<slug>"``, or ``UNOWNED`` for unowned.
    """
    cell = owner_cell.strip()
    if _is_blank_cell(cell):
        return (UNOWNED, UNOWNED)

    cell_lower = cell.lower()

    # Exact display match first.
    for p in participants:
        display = (p.get("display") or "").strip()
        if display and display.lower() == cell_lower:
            return (p.get("id") or UNOWNED, display)

    # First-token match (handles "Andrew" -> "Andrew Operator").
    cell_first = cell.split()[0].lower() if cell else ""
    if cell_first:
        for p in participants:
            display = (p.get("display") or "").strip()
            disp_first = display.split()[0].lower() if display else ""
            if disp_first and disp_first == cell_first:
                return (p.get("id") or UNOWNED, display)

    # No match: keep the literal cell so the brief reader can chase it.
    return (UNOWNED, cell[:_MAX_TEXT_LEN])


# ── Priority + deadline normalisation ───────────────────────────────


_PRIORITY_TOKENS = {
    "high": {
        "high", "urgent", "asap", "critical", "blocker",
        "hoch", "dringend", "kritisch",
        "haute", "\u00e9lev\u00e9e", "\u00e9lev\u00e9", "urgente", "alta", "alto", "urgentissimo",
        "\u9ad8", "\u7dca\u6025", "\u7d27\u6025", "\u91cd\u8981",
    },
    "medium": {
        "medium", "med", "normal", "this week",
        "mittel", "moyenne", "moyen", "media", "medio",
        "\u4e2d", "\u666e\u901a", "\u4e00\u822c",
    },
    "low": {
        "low", "whenever", "nice to have", "nice-to-have",
        "niedrig", "gering", "basse", "faible", "baja", "bajo", "bassa", "basso",
        "\u4f4e",
    },
}


def normalise_priority(cell: str) -> str | None:
    """Map a Priority cell to one of ``high`` / ``medium`` / ``low`` /
    ``None``. Tolerant of free-text the LLM may produce."""
    if _is_blank_cell(cell):
        return None
    v = cell.strip().lower()
    for bucket, tokens in _PRIORITY_TOKENS.items():
        # Single-character CJK tokens match the whole cell only: as a
        # substring they would fire inside unrelated words.
        if v in tokens or any(len(t) > 1 and t in v for t in tokens):
            return bucket
    return None


# ISO date matcher. Tolerates YYYY-MM-DD and YYYY/MM/DD.
_ISO_DATE_RE = re.compile(r"\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b")

# Weekday name -> Monday=0 .. Sunday=6 index, matching date.weekday().
# Common abbreviations included so "by Fri" resolves the same as
# "by Friday".
_WEEKDAYS = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}
_WEEKDAY_RE = re.compile(
    r"\b(?:by|on|next|this|due)?\s*"
    r"(monday|mon|tuesday|tues|tue|wednesday|wed|thursday|thurs|thur|thu|"
    r"friday|fri|saturday|sat|sunday|sun)\b",
    re.IGNORECASE,
)

# "next week" / "this week" -> resolve conservatively to the END of the
# target week (the upcoming or current Sunday) so the brief never claims
# a deadline EARLIER than the real one.
_THIS_WEEK_RE = re.compile(r"\bthis\s+week\b", re.IGNORECASE)
_NEXT_WEEK_RE = re.compile(r"\bnext\s+week\b", re.IGNORECASE)

# "in N days" / "in a day" / "in N weeks".
_IN_N_DAYS_RE = re.compile(
    r"\bin\s+(a|an|\d+)\s+(day|days|week|weeks)\b", re.IGNORECASE
)

_WORD_NUMBERS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7,
}


def _parse_anchor(anchor: str | date | None) -> date | None:
    """Coerce a conversation-date anchor (ISO string or ``date``) to a
    ``date`` object. Returns ``None`` if unparseable so relative-date
    resolution degrades to "no deadline" rather than guessing off an
    arbitrary anchor."""
    if anchor is None:
        return None
    if isinstance(anchor, date) and not isinstance(anchor, datetime):
        return anchor
    if isinstance(anchor, datetime):
        return anchor.date()
    m = _ISO_DATE_RE.search(str(anchor))
    if not m:
        return None
    y, mo, d = m.groups()
    try:
        return date(int(y), int(mo), int(d))
    except ValueError:
        return None


def _next_weekday(anchor: date, target_idx: int, *, force_next: bool) -> date:
    """Return the date of the next occurrence of ``target_idx`` weekday
    on or after ``anchor``.

    ``force_next`` (for "next Friday") always skips to the following
    week even when the anchor already falls on that weekday; the plain
    "by Friday" form resolves to the same-day occurrence if today is
    that weekday, else the upcoming one.
    """
    delta = (target_idx - anchor.weekday()) % 7
    if force_next:
        delta = delta or 7
        # "next Friday" when today is Mon = this coming Friday is the
        # natural reading; only bump by a week when the bare-offset
        # would land on the anchor itself (today is Friday).
    return anchor + timedelta(days=delta)


def normalise_deadline(
    cell: str, anchor: str | date | None = None
) -> str | None:
    """Normalise a Deadline cell to an ISO date string, or ``None``.

    Resolution order:
    1. Explicit ISO date (``2026-05-30`` / ``2026/05/30``) -> verbatim.
    2. Relative forms resolved against ``anchor`` (the conversation
       date): ``tomorrow``, ``today``, weekday names (``by Friday``,
       ``next Tuesday``), ``this week`` / ``next week`` (-> end of that
       week), ``in N days`` / ``in N weeks``.
    3. Anything else -> ``None`` (the brief falls back to the source
       conversation date when the deadline is null).

    ``anchor`` is optional and backwards-compatible: callers that do not
    pass it get ISO-only behaviour (relative forms return ``None``
    rather than resolving off an arbitrary "today"). This keeps the
    function pure and deterministic -- it never reads the wall clock.
    """
    if _is_blank_cell(cell):
        return None

    # 1. Explicit ISO date always wins (it is unambiguous).
    m = _ISO_DATE_RE.search(cell)
    if m:
        y, mo, d = m.groups()
        try:
            return date(int(y), int(mo), int(d)).isoformat()
        except ValueError:
            return None

    base = _parse_anchor(anchor)
    if base is None:
        # No anchor -> we cannot honestly resolve a relative phrase.
        return None

    text = cell.strip().lower()

    if re.search(r"\b(?:today|heute|aujourd['\u2019]hui|hoy|oggi)\b|\u4eca\u65e5|\u4eca\u5929", text):
        return base.isoformat()
    # "morgen" is "tomorrow" in German and Dutch. English "morning" does
    # not match: \b needs a word boundary right after "morgen".
    if re.search(r"\b(?:tomorrow|morgen|demain|ma\u00f1ana|domani)\b|\u660e\u65e5|\u660e\u5929", text):
        return (base + timedelta(days=1)).isoformat()

    n_days = _IN_N_DAYS_RE.search(text)
    if n_days:
        qty_raw, unit = n_days.groups()
        qty = (
            int(qty_raw) if qty_raw.isdigit()
            else _WORD_NUMBERS.get(qty_raw, 1)
        )
        days = qty * (7 if unit.startswith("week") else 1)
        return (base + timedelta(days=days)).isoformat()

    # "next week" / "this week" -> the Sunday that ends that week.
    if _NEXT_WEEK_RE.search(text):
        this_sunday = _next_weekday(base, 6, force_next=False)
        return (this_sunday + timedelta(days=7)).isoformat()
    if _THIS_WEEK_RE.search(text):
        return _next_weekday(base, 6, force_next=False).isoformat()

    wd = _WEEKDAY_RE.search(text)
    if wd:
        name = wd.group(1).lower()
        target = _WEEKDAYS.get(name)
        if target is not None:
            force_next = bool(re.search(r"\bnext\b", text))
            return _next_weekday(
                base, target, force_next=force_next
            ).isoformat()

    return None


# ── Status detection ────────────────────────────────────────────────


# Phrases that signal an action item was reported as ALREADY DONE in
# the conversation (the enrichment may surface a retrospective "we did
# X" item, or a later corroborating turn). Conservative by design: only
# unambiguous completion language flips the default ``open`` status.
# Anything fuzzy stays open so the brief errs towards reminding rather
# than silently dropping a live commitment.
_DONE_PHRASES = (
    "already done", "already sent", "already sorted", "already handled",
    "now done", "now complete", "now completed", "marked done",
    "marked complete", "[done]", "[x]", "(done)",
    "✓", "✅", "☑",
    "done -", "done:", "done.", "closed off",
    "wrapped up", "taken care of", "sorted out",
    "has been done", "has been sent", "was sent", "was completed",
    "no longer needed", "no longer required",
    # The owner reporting the thing went out, in the words a chat uses
    # (Mini16, 2026-10-19: "Sent and cc'd you" in a later turn, todo still
    # open). "sent" alone is NOT here: "to be sent by Friday" is a plan.
    "sent and cc", "sent, cc", "cc'd you", "cc'ed you", "cced you",
    "sent it", "sent it over", "sent you", "sent over", "sent this",
    "sent them", "sent that", "emailed it", "emailed you", "shared it",
    # German / French / Spanish / Italian / Japanese / Chinese
    "erledigt", "abgeschlossen", "bereits gesendet", "bereits erledigt",
    "d\u00e9j\u00e0 fait", "d\u00e9j\u00e0 envoy\u00e9", "termin\u00e9", "r\u00e9solu",
    "ya hecho", "ya enviado", "completado", "resuelto",
    "gi\u00e0 fatto", "gi\u00e0 inviato", "completato", "risolto",
    "\u5b8c\u4e86", "\u5bfe\u5fdc\u6e08\u307f", "\u9001\u4fe1\u6e08\u307f", "\u5b8c\u6210\u6e08\u307f",
    "\u5df2\u5b8c\u6210", "\u5df2\u53d1\u9001", "\u5df2\u767c\u9001", "\u5df2\u89e3\u51b3",
)

# Tokens that, when the cell is JUST this word, mean done. Guards
# against "done" appearing as a substring of unrelated words.
_DONE_EXACT = frozenset({
    "done", "complete", "completed", "closed", "resolved",
    "erledigt", "fait", "hecho", "fatto", "\u5b8c\u4e86", "\u6e08\u307f", "\u5b8c\u6210",
})


# Words that only count when they stand alone as a whole word: "completed"
# inside "Get the form completed" or "resolved" inside "Reconsider the
# resolved items" is a plan or a noun, not a report. Matched at word
# boundaries, never as a substring (the old "done " substring closed
# "Get it done by Friday").
_DONE_WORDS = ("completed", "resolved")


def _word_bounded(phrase: str) -> "re.Pattern[str]":
    """A phrase matched only at word boundaries, so "sent you" does not
    fire inside "present your findings" and "done." does not fire inside
    "undone." (Archie, #92). Punctuation inside the phrase is kept literal;
    the boundary is "no letter on either side"."""
    return re.compile(r"(?<![a-z])" + re.escape(phrase) + r"(?![a-z])")


_DONE_PHRASE_RE = tuple(_word_bounded(p) for p in _DONE_PHRASES)
_WORD_RE = {w: _word_bounded(w) for w in _DONE_WORDS}

# A completion phrase preceded by one of these, within a few words, is a
# denial of completion, not a report: "not done", "isn't sent yet", "hasn't
# been sent", "never sent", "still not done", "not yet completed".
_NEGATION_RE = re.compile(
    r"(?:\b(?:not|never|nor|isn't|wasn't|hasn't|haven't|hadn't|aren't|weren't|didn't|don't|doesn't|won't|can't|couldn't|un)"
    r"|n't|\bstill\b|\byet\b)\s*(?:\w+\s+){0,3}$"
)


def _negated(text: str, at: int) -> bool:
    """True when the phrase starting at ``at`` is denied by what precedes it,
    or is the tail of "undone" / "unsent"."""
    before = text[:at]
    if before.endswith("un"):
        return True
    return bool(_NEGATION_RE.search(before[-60:]))


def _has_done_language(text: str) -> bool:
    """Whole-phrase / whole-word completion language in lower-cased text,
    not denied by a negation in front of it."""
    for rx in _DONE_PHRASE_RE:
        for m in rx.finditer(text):
            if not _negated(text, m.start()):
                return True
    # A standalone "completed" / "resolved" counts only as a report: the
    # whole cell ("Completed"), or after a reporting word ("now completed",
    # "all resolved", "it's completed"). Inside a plan ("get the form
    # completed before the meeting", "to be resolved next week") or as an
    # adjective ("the resolved items") it stays open.
    for rx in _WORD_RE.values():
        for m in rx.finditer(text):
            if _negated(text, m.start()):
                continue
            before = text[:m.start()].rstrip()
            if not before or re.search(
                r"(?:^|\s)(?:now|already|all|is|are|was|were|been|its|it's|marked|status)$", before
            ):
                return True
    return False


_QUOTE_LINE_RE = re.compile(r"^\s*(?:>|\|)\s?.*$", re.M)
_FORWARD_RE = re.compile(
    r"(?is)(?:^|\n)\s*(?:-{2,}\s*)?(?:forwarded message|fwd:|fw:|begin forwarded message|"
    r"\(forwarded from [^)]*\)|forwarded from [^:\n]*:).*$"
)


def strip_quoted_and_forwarded(text: str) -> str:
    """Drop quoted lines (">" / "|" prefixed, as Telegram inlines a reply's
    parent) and everything from a forward marker on. Neither is the owner's
    words: a quoted "I've sent it" is the OTHER party's sentence inside the
    owner's reply, and a forwarded mail's "done" is its original author's
    (edge-case matrix 2026-10-19, section 1)."""
    if not text:
        return text
    out = _FORWARD_RE.sub("", text)
    out = _QUOTE_LINE_RE.sub("", out)
    return out


def _attributed_to_someone_else(cell: str, owner_display: str, participants: list[dict]) -> bool:
    """A Notes cell that credits a NON-owner with the report ("Sam: sent you
    the contract", "Sam said she sent it", "Sam has sent it over") cannot
    close the owner's todo: the other party sending their thing is not the
    owner doing theirs (Archie, #92). Attribution is read from a leading
    participant name (display or first token) followed by a colon, "said",
    "says", "has", "had", "confirmed" or "sent". The owner's own name
    attributes to the owner and is fine."""
    low = (cell or "").strip().lower()
    if not low:
        return False
    owner_low = (owner_display or "").strip().lower()
    owner_first = owner_low.split()[0] if owner_low else ""
    for p in participants or []:
        disp = (p.get("display") or "").strip().lower()
        if not disp:
            continue
        if disp == owner_low or (owner_first and disp.split()[0] == owner_first):
            continue
        for name in {disp, disp.split()[0]}:
            if re.match(
                r"^" + re.escape(name)
                + r"\b\s*(?::|(?:said|says|has|had|have|confirmed|sent|emailed|shared|wrote|told|mentioned)\b)",
                low,
            ):
                return True
    return False

    owner_display: str = "",
    participants: list[dict] | None = None,




def detect_status(
    action_cell: str,
    notes_cell: str = "",
    status_cell: str = "",
    owner_display: str = "",
    participants: list[dict] | None = None,
) -> str:
    """Return ``"open"`` (default) or ``"closed"``.

    Scans the Action / Notes / explicit Status cells for unambiguous
    completion language. Defaults to ``open`` -- a commitment is live
    until the conversation explicitly says otherwise, so the brief
    never drops a real follow-up on a weak signal.

    A dedicated ``Status`` column (if the enrichment emits one) takes
    precedence: an explicit ``done`` / ``closed`` cell closes the todo.

    Completion language is matched at word boundaries ("present your
    findings" is not "sent you"), a negation in front of it denies it
    ("not sent yet", "undone"), and a Notes cell that credits a non-owner
    participant with the report does not close the owner's todo.
    """
    # 1. Explicit Status column wins.
    s = (status_cell or "").strip().lower()
    if s and not _is_blank_cell(status_cell):
        if s in _DONE_EXACT or _has_done_language(s):
            return "closed"
        # An explicit "open" / "in progress" / "pending" stays open.
        return "open"

    # 2. Otherwise scan action + notes for completion phrases. A Notes
    # cell that is just the word ("Completed") is a report on its own; a
    # Notes cell credited to someone else is not a report by the owner.
    # Quoted and forwarded text is someone else's words whoever pasted it.
    notes = strip_quoted_and_forwarded(notes_cell or "")
    action_cell = strip_quoted_and_forwarded(action_cell or "")
    if _attributed_to_someone_else(notes, owner_display, participants or []):
        notes = ""
    notes_alone = notes.strip().lower()
    if notes_alone in _DONE_EXACT:
        return "closed"
    haystack = f"{action_cell or ''}  {notes}".strip().lower()
    if not haystack:
        return "open"
    if haystack in _DONE_EXACT:
        return "closed"
    if _has_done_language(haystack):
        return "closed"
    return "open"


# ── Extractor entry point ───────────────────────────────────────────


def _deterministic_todo_id(
    conversation_id: str, owner_id: str, action_text: str
) -> str:
    """Stable UUIDv5 so re-runs upsert the same triples."""
    seed = (
        f"pwg://cm048/{conversation_id}/todo/"
        f"{owner_id}/"
        f"{hashlib.sha256(action_text.encode()).hexdigest()}"
    )
    return str(uuid.uuid5(uuid.NAMESPACE_URL, seed))


# A conversation older than this yields no open todos. A first import posts
# every thread it finds, and a decade of mail would otherwise mint thousands
# of "open" promises nobody remembers (edge-case matrix 2026-10-19; the Mini16
# brief listed a year-old inbound introduction). The brief ages rows out too
# (ostler-assistant catchup.rs), but a row that is never written is cheaper
# than one that is written and then hidden.
TODO_MAX_AGE_DAYS = 180


def _conversation_is_too_old(conversation_date: str, today: "date | None") -> bool:
    try:
        d = date.fromisoformat((conversation_date or "")[:10])
    except ValueError:
        return False  # unknown age is not old
    return ((today or datetime.now(timezone.utc).date()) - d).days > TODO_MAX_AGE_DAYS


def extract_outstanding_todos(
    enrichment_md: str,
    metadata: dict,
    today: "date | None" = None,
    *,
    transcript: str = "",
) -> list[OutstandingTodo]:
    """Parse the enrichment markdown's Action items table into todos.

    Parameters
    ----------
    enrichment_md:
        Full enrichment markdown body (with frontmatter or without;
        the parser only looks at ``## Action items`` onward).
    metadata:
        Conversation metadata dict (the same shape ``processor.py``
        passes through). Must contain ``conversation_id``, ``date``,
        and ``participants``.

    Returns
    -------
    list[OutstandingTodo]
        Empty if no Action items section or no non-blank rows. Skips
        rows where the Action cell is blank (an owner with no action
        is noise).
    """
    conversation_id = str(metadata.get("conversation_id") or "")
    conversation_date = str(metadata.get("date") or "")
    participants = list(normalise_participants(metadata.get("participants")))

    if not conversation_id:
        return []
    if _conversation_is_too_old(conversation_date, today):
        return []

    # A commitment is the user's own words. Inbound bulk, marketing,
    # newsletter, job-alert and transactional mail ("click to confirm your
    # place on the waitlist") is never one: the extractor reads a sales CTA
    # as an action item owned by "You". The processor stamps
    # ``non_relational`` before enrichment; classify again here so a caller
    # that did not (resume, backfill, tests) cannot slip it through.
    if metadata.get("non_relational") or _bulk_classifier.is_non_relational(metadata):
        logger.info(
            "outstanding_todos: %s is bulk/automated mail, no commitments",
            conversation_id,
        )
        return []

    others = [
        p for p in participants
        if (p.get("role") or "other") != "user" and p.get("id")
    ]
    subject_person_ids = [p["id"] for p in others]

    # If the conversation had no non-user participants the brief use
    # case doesn't apply (there's no person to surface these against).
    if not subject_person_ids:
        return []

    # Junk, spam or fraud mail produces no todo at all, and a payment todo
    # from someone the owner has never written to is dropped (scam_guard).
    # Counted in the log by reason, never shown.
    junk = _scam_guard.junk_reason(metadata)
    withheld: dict[str, int] = {}
    rows = parse_action_items_table(enrichment_md)
    todos: list[OutstandingTodo] = []
    for row in rows:
        # Best-effort column lookup; be tolerant of header variations.
        action_text = (row.get("action") or row.get("task") or "").strip()
        if _is_blank_cell(action_text):
            continue
        # Truncate runaway LLM cells.
        action_text = action_text[:_MAX_TEXT_LEN]
        why = _scam_guard.todo_withheld_reason(
            action_text, metadata, transcript=transcript, junk=junk
        )
        if why:
            withheld[why] = withheld.get(why, 0) + 1
            continue

        owner_id, owner_display = resolve_owner(
            row.get("owner") or "", participants
        )
        # Resolve relative deadlines ("by Friday", "next week") against
        # the conversation date; explicit ISO dates ignore the anchor.
        deadline = normalise_deadline(
            row.get("deadline") or "", anchor=conversation_date
        )
        priority = normalise_priority(row.get("priority") or "")
        # Open by default; flip to closed only on unambiguous completion
        # language in the Action / Notes / Status cells.
        status = detect_status(
            action_text,
            notes_cell=row.get("notes") or "",
            status_cell=row.get("status") or "",
            owner_display=owner_display,
            participants=participants,
        )

        todo = OutstandingTodo(
            todo_id=_deterministic_todo_id(
                conversation_id, owner_id, action_text
            ),
            subject_person_ids=list(subject_person_ids),
            owner=owner_id,
            owner_display=owner_display[:_MAX_TEXT_LEN],
            action_text=action_text,
            deadline=deadline,
            priority=priority,
            source_conversation_id=conversation_id,
            source_conversation_date=conversation_date,
            status=status,
        )
        todos.append(todo)

    if withheld:
        logger.warning(
            "outstanding_todos: withheld %s for %s",
            ", ".join(f"{k}={v}" for k, v in sorted(withheld.items())),
            conversation_id,
        )
    return todos


def write_sidecar(
    state_dir: Path,
    todos: list[OutstandingTodo],
) -> Path:
    """Persist the extracted todos as ``outstanding_todos.json`` in
    the per-conversation state dir.

    Always writes (even when empty) so downstream pipeline stages can
    distinguish "extractor ran, nothing to report" from "extractor
    never ran".
    """
    out_path = state_dir / "outstanding_todos.json"
    payload = {
        "todos": [t.to_dict() for t in todos],
        "extracted_at": datetime.now(timezone.utc).isoformat(),
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False)
    )
    return out_path


def load_sidecar(state_dir: Path) -> list[OutstandingTodo]:
    """Read the outstanding_todos.json sidecar back as dataclasses.

    Returns an empty list if the sidecar is missing or malformed;
    callers (the Oxigraph writer) treat that as "no todos for this
    conversation" rather than an error.
    """
    src = state_dir / "outstanding_todos.json"
    if not src.exists():
        return []
    try:
        raw = json.loads(src.read_text())
    except (OSError, json.JSONDecodeError):
        logger.warning(
            "outstanding_todos.json malformed at %s; treating as empty",
            src,
        )
        return []
    todos_raw = raw.get("todos") or []
    out: list[OutstandingTodo] = []
    for t in todos_raw:
        try:
            out.append(OutstandingTodo(
                todo_id=t["todo_id"],
                subject_person_ids=list(t.get("subject_person_ids") or []),
                owner=t.get("owner") or UNOWNED,
                owner_display=t.get("owner_display") or UNOWNED,
                action_text=t.get("action_text") or "",
                deadline=t.get("deadline"),
                priority=t.get("priority"),
                source_conversation_id=t.get("source_conversation_id") or "",
                source_conversation_date=t.get("source_conversation_date") or "",
                status=t.get("status") or "open",
                created_at=t.get("created_at") or datetime.now(timezone.utc).isoformat(),
            ))
        except (KeyError, TypeError) as exc:
            logger.warning(
                "Skipping malformed todo entry in %s: %s", src, exc
            )
    return out
