# Vendored: generate_pwg_context.py

`bin/generate_pwg_context.py` is vendored from the `ostler-assistant`
repository. It is the personal-context digest generator that gives the
local assistant baseline awareness of the customer's people, meetings,
and preferences without the 9B local model having to call a tool every
turn.

> **DIVERGENT (grafted) copy -- NOT byte-identical to upstream.** This
> file was originally vendored byte-for-byte at `f441f09f` but has since
> carried CM051-local read-side fixes ahead of the upstream (see
> "Local divergence" below). Do NOT re-vendor with a clean `cp` -- that
> would silently drop the grafted fixes. Re-apply the patches on refresh.

| Field | Value |
|-------|-------|
| Upstream repo | `ostler-ai/ostler-assistant` |
| Upstream path | `scripts/generate_pwg_context.py` |
| Original vendor commit | `f441f09f` (feat(assistant): inject personal-graph CONTEXT.md digest + lookup guidance) |
| Original SHA-256 | `58d0c5e31d899ad994fb9413bd8d6d511d27433c84acaf01cff7119b2254a613` (pre-graft, historical) |
| Current SHA-256 | `3175afc1e5297d168e15e0556f30dd42781ae25f09d1d1ec4e25e8ad19a0f2ff` (v1.0.137: the disabled digest says so without reading the derived route. Earlier: walk 134E About-you gates and model-route destination) |
| Vendored | 2026-06-02 (v1.0.1 launch-blocker #608) |
| Diverged | 2026-06-28 (calendar-owner attribution, BATCH1 #3) |
| Last divergence | 2026-11-19, walk 134E (item 16, About-you gate). Before: 2026-11-02 (size cap trims lines not blocks and keeps Preferences, walk 121, item 14). Earlier: item 13 (2026-10-31, derived preferences) and item 11 (2026-10-18) and the owner brief (item 12). NOT upstream. |

## Local divergence (grafted on top of `f441f09f`)

These fixes MUST be preserved across any re-vendor. Six of the seven are NOT
upstream; item 6 IS, and is listed anyway because a re-vendor still has to
carry it deliberately rather than assume a clean `cp` reproduces it. Read each
item's own last lines for its upstream status rather than this header, which is
the kind of blanket claim that goes stale one item at a time:

1. `_calendar_by_owner_section` -- calendar events selected with
   `pwg:sourceCalendar` / `pwg:calendarType`, grouped and labelled by
   owner, L3 dropped, so the model is handed pre-attributed facts and can
   never merge one person's trip into another's (BATCH1 #3, `838f7a1`).
2. Un-attributed upcoming-calendar section retired from `_meetings_section`
   (calendar-kind rows no longer leak un-attributed) (BATCH1 #3 F1,
   `af7fb1b`).
3. Unknown-owner calendar rows render under **"Unattributed"** (rendered
   LAST), never silently under "Your calendar" -- an unknown-owner event is
   never attributed to the operator (BATCH1 #3 F2, the fail-open fix).
4. **Service-token authentication** (2026-08-18). **BACKPORT, not a new
   fix.** The pinned base `f441f09f` sends no `Authorization` header, so
   every `/api/v1/*` read has returned 401 since the ical-server data
   plane was locked at v1.0.10 (#200), and `CONTEXT.md` had never been
   produced on any install. Upstream fixed this in **ostler-assistant PR
   #232** ("v1.0.11 data-dark fix") and even gates it in CI, job
   "Context Digest Auth", step "Digest writer sends service-token auth".
   That gate has been green throughout. **It guards the copy that does
   not ship.** The release tarball carries the daemon binary and its
   `.app`, never `scripts/`, so the copy customers run is THIS one,
   pinned before #232, in a repo that had no such gate. The gate and the
   defect were not on different surfaces; they were in different
   repositories.

   Implemented to MATCH upstream so the eventual re-vendor is a merge
   and not a puzzle: same env var names (`OSTLER_SERVICE_TOKEN`, then
   `PWG_SERVICE_TOKEN`, then `$OSTLER_SERVICE_TOKEN_FILE` else
   `~/.ostler/secrets/service_token`), and both accepted header forms
   (`Authorization: Bearer` and `X-Ostler-Service`).

5. **Loud failure** (2026-08-18). **This half is NOT upstream, and is
   owed to it.** Upstream #232 fixed the auth and left both honesty
   defects in place: its `_get_json` still catches `HTTPError` in the
   same tuple as `URLError` and returns `None`, and its `main()` still
   prints "no data available (ical-server down or empty graph)" and
   returns 0. Upstream's own `_service_token` docstring predicts the
   consequence in writing: requests "will 401 against a locked server
   (surfaced by the caller as 'no data')". So the next silent failure of
   this pipeline is already paid for upstream.

   This copy instead: `_get_json` / `_sparql_select` RECORD every
   non-delivery with the status observed; `main` exits non-zero when the
   digest is empty (2) or degraded (3); and the invented failure cause
   (both halves of which were false on the install that surfaced this)
   is replaced by a report of what was measured. Regression suite:
   `context-refresh/tests/test_context_digest_auth.py`, plus the
   corrected `tests/test_context_refresh_wired.sh`, both wired in
   `.github/workflows/context-digest-auth.yml`.

   **Re-vendor guidance.** A re-vendor from current upstream main takes
   divergence 4 natively and DROPS 1, 2, 3, 5, 6 and 7. Carry them across, or
   land them upstream first. Divergence 6 IS filed upstream
   (ostler-assistant#394) and will stop needing to be carried the moment
   that merges and the vendor pin moves past it; until then it is carried
   like the rest.

6. **One route to the graph** (2026-09-09). The "Looking something up"
   paragraph told the model to fetch people live with `http_request`
   against `http://127.0.0.1:8090/api/v1/people/*`. That route works and
   `install.sh` enables `allow_private_hosts` for it deliberately, but it
   is invisible to everything that asks WHICH tool answered a turn.
   `assistant_answers_grounded` grades on a `pwg_` tool having run, so a
   correct answer fetched that way scores `memory_only`, which is one of
   the two shapes behind that probe's FAIL on the v1.0.79 walk; and the
   daemon's consolidation gate keyed live-graph state on the same prefix,
   so a count fetched that way was memorised as though it were durable.
   The paragraph now names `pwg_people` and `pwg_person_timeline`.
   UPSTREAM NOW CARRIES THE SAME EDIT plus a test: ostler-assistant#394,
     merged 2026-09-09 as `a9af0595878a423aa6b536fc560dd035510658d4`.
     So this item is a MIRROR, not a graft, unlike items 1 to 5. It is
     still listed because this copy is the one that SHIPS: the release
     tarball carries the daemon and its `.app` and never `scripts/`, so
     an upstream fix reaches a customer only by being here too.

7. **A gap the digest could not read must not look like a gap that is
   empty** (2026-09-16, HR015 #948). **NOT upstream.** A section renders
   only when it has content, so one whose source returned 401 or 400 was,
   in the document the model reads, byte for byte identical to one whose
   source answered and held nothing. The difference was measured all
   along, into `_FAILURES`, a stderr report and the exit code, and none of
   those three reach the model composing the customer's daily brief. Four
   briefs reached a phone; one announced "trips to places like New York in
   September 2026 and Singapore later that year" for a customer with no
   such trips.

   This copy now renders three states rather than two, in the digest
   itself: items, "nothing stored", and "COULD NOT BE READ" with the
   status actually observed (`_run_section`,
   `_unreadable_and_empty_block`). The block is emitted BEFORE the content
   sections because the `MAX_CHARS` clip cuts from the end. And when no
   section produced content, the prior `CONTEXT.md` is still kept, because
   a stale digest beats no digest, but is stamped `NOT REFRESHED`
   idempotently so an hour-old refusal is not recited as today's news.

   Regression suite:
   `tests/test_a_brief_cannot_fill_a_gap_it_was_never_shown.sh`, wired in
   `.github/workflows/context-digest-auth.yml`. Item 5 is its nearest
   relative and the pair is the point: item 5 made the failure loud to
   LAUNCHD, item 7 makes it visible to the MODEL. Carrying one without the
   other leaves the brief writer blind again.

8. **The digest must know its owner** (2026-10-07, v1.0.107 candidate #10).
   NOT upstream. Measured on a candidate box: CONTEXT.md was 1,966 bytes, had
   no section about the owner, said "nothing stored" for preferences and key
   organisations, and listed calendar organiser mailboxes and the owner as
   "People you interact with most". Asked "Where have I worked?", the
   assistant said it had no record. Fixes, each with a seed-fixture test in
   `tests/test_digest_knows_its_owner.py` (a real SPARQL engine, pyoxigraph):
   - new `## About you` (name; `- Work:` organisations comma-separated,
     current first, from `/api/v1/employer`, LinkedIn `career_position`
     PersonFacts and the me-card `pwg:organization`; roles; places; family);
   - People ranked by real interaction counts (`pwg:RelationshipSignal`
     `totalMessages` plus `pwg:Meeting` attendance), owner and mailboxes
     excluded, replacing `/api/v1/suggestions` organisers;
   - Preferences read `/api/v1/preferences` (the interest profile) before
     the coach surface;
   - Key organisations ranked from the people the owner interacts with;
   - Recent meetings and Calendar also read `pwg:Meeting` directly (calendar
     rows go under "Unattributed": the node has no owner field);
   - Oxigraph bearer (`secrets/oxigraph_token`), which the store now requires;
   - L3 withheld in the user-asserted section too;
   - owner identity read from `$OSTLER_DIR/config/.env` and `$OSTLER_DIR/.env`
     because this LaunchAgent's plist carries only PATH.
7. **v1.0.107 privacy (CM051 #2672):** the "Confirmed by you" SPARQL now
   PROJECTS `?level`. It was bound in an OPTIONAL clause but not returned, so
   the L3 withholding check always read None and L3 user-asserted facts reached
   CONTEXT.md. Pinned by `context-refresh/tests/test_confirmed_section_projects_the_privacy_level.py`.
9. **A contact's place is not the owner's** (2026-10-10, cut #17 F12). NOT
   upstream (the About-you section is itself graft 8). The Places query keyed on
   `urn:ostler:userId`, which names whose graph a CM048 fact lives in, not who
   it is about; a contact's "is based in <city>" fact (`urn:ostler:about` =
   their person URN) was rendered on the owner's Places line and recited for
   "what do you know about me". Location facts whose `urn:ostler:about` is set
   and is not `urn:ostler:user/<USER_ID>` are now skipped. Pinned by the
   `test_f12_*` tests in `tests/test_digest_knows_its_owner.py`.

10. **A contact's family fact is not the owner's** (2026-10-12, DMG #24). NOT
   upstream. Item 9 filtered the location bucket only; the family/relationship
   bucket kept any subject, so "<raw phone> has a son" (a fact ABOUT a contact)
   printed on the owner's "Family and close people" line. Now a family fact is
   kept only when `urn:ostler:about` is the owner (or absent, legacy), or the
   owner's name is in the text (owner is one end of the relation); any fact
   carrying a raw phone-shaped run is dropped. `_PHONE_RUN` mirrors the shared
   `person_label` phone gate (vendor/cm059_editor/compiler/frontpage.py); it is
   restated here because this script ships standalone and cannot import the
   compiler. Pinned by `test_family_*` in `tests/test_digest_knows_its_owner.py`.
    **#25 tightening (2026-10-13):** untagged legacy facts are no longer kept
    (walk #24: "<A> met <B> at a party", "<A> has a son", about other people).
    Kept only when `about` is the owner, or a kinship fact has the owner as
    subject or object (`_owner_is_kin_end`).
    **#27 (2026-10-13):** the same rule now holds for PLACES: a location fact is
    kept only when `about` is the owner, or it is untagged AND the owner is its
    explicit subject; an untagged contact location is dropped. Swept: this
    `urn:ostler:Fact` reader is the only untagged-keep in About you; Work reads
    are anchored on the owner's URIs (`pwg:aboutPerson`) and need no change.

11. **People ranked from the dates messaging ingest writes** (2026-10-18,
   walk #31 on v1.0.108). NOT upstream. "People you interact with most" read
   only `pwg:RelationshipSignal pwg:totalMessages` (written by the LinkedIn
   messages importer alone) and `pwg:meetingAttendee` (calendar invites
   only). The shipped iMessage / WhatsApp ingest
   (`vendor/ostler_fda/pwg_ingest.py` `_update_last_contact`) and email ingest
   (`vendor/cm021/src/cli.py`) store one `pwg:lastContact*` date per channel
   and discard the message count, so a customer who texts and emails but
   sends no invites got "nothing stored". A third arm now ranks anyone in
   touch in the last `RECENT_CONTACT_DAYS` (90), below every counted
   interaction, by recency then channel count; names with no letter (a phone
   placeholder) are skipped. Pinned by `test_red_v1_0_108_*`,
   `test_green_people_ranked_from_last_contact_dates` and the producer
   contract `test_every_shipped_last_contact_predicate_is_read` in
   `tests/test_digest_knows_its_owner.py`.
   The recency arm is an addition: if its read fails the counted ranking
   still renders (the failure stays recorded). Pinned by
   `test_green_a_failed_recency_read_keeps_the_counted_ranking`.

12. **The owner brief** (2026-10-07, Lane 7). NOT upstream. Four sections
   added to the digest, each read from a shipped source: `Routines and
   priorities` (`pwg:Meeting` timing + `GET /api/v1/commitments`), `Tastes`
   (`GET /api/v1/preferences`, Food / Music / Film & TV, the profile's own
   score), `Autonomy calibration` (asserted + corrected counts, and only the
   `[autonomy]` table of `assistant-config/config.toml`) and `Channel style`
   (`pwg:userMessages` / `pwg:otherMessages` counts, no text). Also: the digest
   now drops whole low-priority sections to meet `MAX_CHARS` and declares them
   ("Left out to fit the size cap"), and `_user_asserted_section` now SELECTs
   `?level` (it filtered on a variable the query never returned, so an L3
   asserted fact reached the digest). Guarded by
   `tests/test_owner_brief.py`. A re-vendor from upstream drops all of it.

13. **Derived preferences ("What you like") reach the digest** (2026-10-31,
   v1.0.121 trial box). NOT upstream. The derive job writes the derived named
   graph and `GET /api/v1/preferences/derived` serves it, but the Preferences
   section read only `GET /api/v1/preferences` (the CM059 interest profile),
   so the walk probe `derived_preferences_reach_digest_and_tool` failed its
   digest arm. `_preferences_section` now also reads the derived route
   (`tier=all`, the tier the probe reads) and renders two labelled lines,
   "What you like (derived from your history)" and "Not keen on (derived from
   your history)" (negative strength), ABOVE the interest-profile lines, which
   are kept unchanged (`_profile_preferences_lines`). Privacy: L3, "private"
   and any level outside L0 to L2 are withheld (fail closed) even though the
   route already filters. A degraded 200 (`degraded` + `cannot_check`) is said
   inline when the section has other content, else on the section's gap line
   (`_SECTION_NOTES`), and does not move the exit code; a refused read is
   recorded by `_get_json` and reads COULD NOT BE READ. Guarded by
   `context-refresh/tests/test_digest_reads_derived_preferences.py` (payload
   built by the vendored producer, RED pinned to the trial-tree SHA). For
   v1.0.137 the installer sets `OSTLER_DERIVED_PREFERENCES_ENABLED=0`; this
   copy then says "disabled in this release" without reading the derived route.
   `tests/test_derive_preferences_is_scheduled.sh` proves that no-read control.
   A re-vendor from upstream drops this graft.

14. **The size cap trims lines, and Preferences outlives Channel style**
   (2026-11-02, walk 121). NOT upstream. Over the cap the digest dropped whole
   blocks, and Preferences (carrying the derived "What you like" lines of item
   13) went before the counts-only Channel style. `Channel style` is now the
   LAST block, so it is the first dropped, and the cap shrinks a block a LINE
   at a time (`_trim_calendar_one`: past events oldest first, then undated,
   then upcoming furthest first, so the nearest upcoming event goes last)
   before it drops any block whole. Trimmed blocks are said under "What is not
   in this digest" ("Shortened to fit the size cap"), never silently.
   Guarded by `context-refresh/tests/test_digest_size_cap_keeps_preferences.py`
   and `test_digest_cap_trims_lines_not_blocks.py`. A re-vendor from upstream
   drops it.

15. **The digest declares its destination by model route** (2026-11-18,
   Archie ruling). NOT upstream. CONTEXT.md is injected into the system
   prompt of whichever model answers, so every gated `_get_json` read now
   sends `X-Ostler-Destination`: `owner_own_brief` when every configured
   model is a loopback model on this Mac, otherwise `cloud_model`. The
   route is computed once per run by `route_destination()` from the
   assistant config. Anything unreadable, unknown or ambiguous (no config,
   a model route, a `:cloud` model, a non-loopback `base_url`, an unknown
   named fallback) fails closed to `cloud_model`. An undeclared read is
   treated as the strictest row, so it would leave the digest empty. Guarded
   by `context-refresh/tests/test_digest_declares_model_route.py`, wired in
   `.github/workflows/context-digest-auth.yml`. A re-vendor from upstream
   drops it.

16. **The owner's About-you entries are the owner's only** (2026-11-19, walk
   134E, CM051 #3620). NOT upstream. (a) The family gate is STRUCTURAL: a
   tagged fact whose `urn:ostler:about` is not the owner URI is never admitted,
   whatever its text says, so object-end kin facts tagged to the other party
   ("<Y> is the sister of <Owner>") are dropped. (b) The kinship text arm runs
   only on UNTAGGED facts, and only when the owner is the sentence subject
   (`re.match`, not a mid-sentence possessive or "of <Owner>"). (c) The
   untagged Places arm anchors the owner name with `\b`, so "<Owner>rr lives in
   <city>" is not the owner's place. Pinned by `test_family_*`,
   `test_places_*` and `test_family_a_contacts_fact_with_owner_only_as_possessive_is_absent`
   in `tests/test_digest_knows_its_owner.py`. The Current SHA-256 row hashes only
   the `.py`, so this VENDOR.md edit does not move it. A re-vendor from upstream
   drops this item.

## Why vendored rather than shipped in the assistant release

The assistant release tarball (`release/build-binary.sh` +
`release/wrap-in-app-bundle.sh`) bundles the daemon binary and its
`.app` wrapper only; it does not carry `scripts/`. The installer is
the half that owns the LaunchAgent wiring (the script's own docstring
says "the CM051 installer wires a LaunchAgent that calls this"), so
the script has to reach the customer's disk through CM051. Vendoring a
byte-identical copy is the self-contained launch-fix and mirrors the
existing `vendor/` pattern in this repo.

## Post-launch follow-up

Dedupe by adding `scripts/generate_pwg_context.py` to the assistant
release bundle and having CM051 reference the extracted path, removing
this copy. Tracked as a post-launch tidy; not a launch blocker.

## Refresh procedure

This is a **grafted** copy (see "Local divergence"). Do NOT `cp` over it
blindly -- re-apply the local patches after taking the upstream base:

```sh
cp /path/to/ostler-assistant/scripts/generate_pwg_context.py \
   context-refresh/bin/generate_pwg_context.py
# RE-APPLY the local divergence patches listed above (calendar-owner
# attribution + Unattributed bucket), then:
shasum -a 256 context-refresh/bin/generate_pwg_context.py   # update Current SHA-256 above
```

The `vendor-integrity` workflow watches `context-refresh/**`, so a refresh
that drops the graft (or forgets to update the SHA) is caught pre-merge.

Pure Python standard library (urllib, json, pathlib, datetime); no
pip dependencies, so it runs under any `python3` on the customer Mac.
