# cm041/assistant_api: a divergence the patch tool REFUSED to record

**Hand-built 2026-09-19, CM051 #2220. Location and shape only, never content.**

Per-tree record, following `cm041_contact_syncer.UNRECORDED.md`. It does not
supersede `WRITER_READER_MISMATCHES.UNRECORDED.md`, which still stands, still
mentions `cm041/assistant_api`, and is still the pointer for `ostler_fda` and
`doctor`. Only this tree's pointer moved here.

It is a record, not an instrument. Nothing reads it and it cannot be applied.
Its whole job is to stop the next `sync_vendor.sh` deleting this edit without
anyone knowing it existed. That matters more here than on the other entries in
this directory, because the edit it protects is a GDPR Article 17 erasure.

## What diverges

`vendor/cm041/assistant_api/ical-server.py`, the function
`_forget_person_update`, and nothing else in the tree.

Board rows 960 and 2217. The shipped erasure deleted every triple where the
person is the SUBJECT and every triple where the person is the OBJECT. The
second removes a fact's LINK to the person and leaves the fact NODE, so the
sentence a customer asked to have erased stayed in the graph and kept being
returned by a reader that lists facts by `belongsToUser`.

The graft adds fact-collecting clauses that run BEFORE the link delete, scoped
by fact TYPE plus the fact-to-person PREDICATE, for both vocabularies. The
scoping is the design, not a detail: keying on any predicate instead erases a
meeting both people attended and a bystander's entire record through a
`spouseOf` edge, which is a worse defect than the one being fixed.

## Why it is GRAFTED rather than re-vendored

The vendored copy is 1,151 lines ahead of CM041 main (board row 2218), so a
re-vendor destroys shipped behaviour and no upstream fix reaches a customer
without a graft. `VENDOR_MANIFEST.toml` records `shipping_bugfixes_grafted` for
this tree. The same fix is still owed UPSTREAM so the two converge.

## The refusal, re-measured rather than inherited

Run 2026-09-19 against a CM041 worktree checked out at EXACTLY the pinned sha
`9be482d3`, so no upstream work could be folded in:

    CM041=<worktree at the pin> scripts/regenerate_divergence_patch.sh \
        cm041/assistant_api --write

It exited non-zero and wrote nothing. `vendor/divergences/cm041_assistant_api.patch`
is byte-identical before and after: 3,040 lines, 137,506 bytes, zero differing
lines. Nothing was published.

THE REASON, AND THE FIRST VERSION OF THIS PARAGRAPH WAS WRONG IN A WAY THAT
MATTERS MORE THAN THE REFUSAL. It said the tool had detected a value of
personal-contact shape that upstream still carried and the vendored tree had
scrubbed, and that a re-vendor was blocked until CM041 removed it at source.

**There was never any PII in CM041.** Board row 2207 had already established
this before the sentence above was written, and states the cost of getting it
wrong exactly: the wrong wording sends the next reader hunting a breach that
does not exist.

What is actually true. Upstream `assistant_api/API.md` carried an ALL-ZEROS
NANP placeholder, which CM041's own fixture gate tolerates BY NAME at
`tests/test_fixtures_have_no_real_contact_detail.py:173` as an obvious
placeholder. The vendored copy had changed it, so it landed on the MINUS side
of the regenerated diff and the tool refused. **The tool was not detecting a
leak. It was refusing to certify an uncertifiable shape**, because its allowlist
admits only STANDARDS-RESERVED values, and a convention is not a standard.

The MEASUREMENT above is unchanged and nothing was published. Only the reading
of why it refused was wrong, and the corrected reading makes the remaining work
smaller rather than larger.

`SYNC_ACCEPT_DIVERGENCE_LOSS=1` was not used and must not be, which is unchanged
and is about this graft rather than about the placeholder.

## What is owed, and by whom

1. Re-pin, which is a small job rather than a project. Row 2207 measures this
   tree as ONE commit behind, and CM041 #173 already moves four occurrences of
   the placeholder to a NANP 555-01xx value, checked as a PROPERTY rather than
   as a string, with that repo's own PII gate passing. So this constraint
   retires on a re-pin and needs no new work here.
2. Push the same erasure fix upstream to CM041 so the two converge.

Neither is done. Recording that plainly, including the part where the first
account of it was wrong, is the whole point of this file.

## 2026-09-19 -- L3 filter on the two relationship-signal readers (CM051 #2266, board row 2213)

WHAT: `?spriv` added to both signals SELECTs, `OPTIONAL {{ ?signal
<urn:ostler:privacyLevel> ?spriv }}` added to both WHERE clauses, `LIMIT 1`
raised to `LIMIT 10`, and `pwg_privacy.filter_l3_facts(...)` applied to the
result at both sites (person_context, owner `person.get("priv")`;
person_enrichment, owner `row.get("priv")`).

WHY IT IS HERE AND NOT IN THE PATCH. `scripts/regenerate_divergence_patch.sh
cm041/assistant_api --write` was RUN, not assumed, and twice:

  against the CM041 checkout as found (HEAD 82f4537)
      REFUSED -- the source has advanced past the pin. Correct: regenerating
      there would fold upstream #137 into the patch and record it as a local
      edit to this repo.

  against a worktree detached at EXACTLY the pin 9be482d3, so no upstream
  commit could be folded in
      REFUSED -- the patch it would record carries PII-shaped content. Pattern
      name only, value deliberately not reproduced. The tool names the MINUS
      side as the likely location: upstream still carries a value the vendored
      tree has scrubbed, so recording the divergence would publish it back into
      this PUBLIC repo.

That second refusal is the tool working, not a bug, and it is the same refusal
already recorded on this tree. It is NOT clearable by re-syncing: a re-sync
deletes the vendored side, which is where the scrub lives. It clears by removing
the value from the SOURCE, re-pinning, and bringing the graft forward. CM041 #173
is the upstream half of that and is already cited on this tree's hold_ack.

CONSEQUENCE, STATED PLAINLY: `verify = "full"` on this tree cannot reconstruct
while this graft is unrecorded, and a `sync_vendor.sh` that accepts divergence
loss would DELETE this privacy fix silently. A sync refusal on this tree is
EXPECTED and correct. Do not pass SYNC_ACCEPT_DIVERGENCE_LOSS=1.

RE-APPLY AFTER ANY sync_vendor.sh OF THIS TREE.

## 2026-09-28: service senders withheld from reconnect and birthday suggestions

Location: `vendor/cm041/assistant_api/ical-server.py`, new `_is_service_sender`
(with `_SERVICE_SENDER_NAMES`, `_SERVICE_MAILBOX_LOCALPARTS`) directly above
`_is_nameless_name`, and one call at each of the two suggestion loops (after
`_is_not_a_person_to_suggest`). Shape: suggestion-only screen, nothing hidden or
deleted. Reason: a "You and Skype have gone quiet" card on the v1.0.105 console
walk. Guarded by `tests/test_service_senders_get_no_reconnect_card.py`. Must be
upstreamed to CM041 before the next `sync_vendor.sh` of this tree.
## Second graft: the Timeline window, types and titles (CM051 #2469, 2026-09-28)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/ical-server.py`,
functions `_timeline_from_graph`, `_timeline_conversations`, `api_timeline`,
the `/api/v1/timeline` handler, and new helpers `_safe_iso_day`,
`_conversation_title`, `_CHANNEL_LABELS`.

Why: on the owner's v1.0.105 walk the Timeline opened a year ahead and ended part
way through today (the graph query had no upper date bound and sorted
newest-first, so future all-day entries filled the 200-row cap), labelled every
row MEETING (the entries mapper collapsed every non-meeting kind to
`calendar`), and titled conversations with the bare channel. The graft adds an
opening window (up to today + `days`) and `before=`/`after=` paging
(validated YYYY-MM-DD before any SPARQL interpolation), real kinds, and
titles that name who.

Recorded here, not as a patch, for the same reason as the erasure graft above:
the tree's patch cannot be regenerated. Guarded by
`tests/test_the_timeline_opens_on_today.py`. Retire by landing it in CM041
`assistant_api/ical-server.py` and re-pinning.

## Third graft: role-address-only names are not listed as people (CM051 #2489, 2026-09-30)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/ical-server.py`,
new `_ROLE_ADDRESS_LOCAL_RE` and `_is_role_address_name` directly above
`_is_service_sender`, and one `continue` in `people_list` right after the
empty-name skip. Shape: the People LIST only; nothing is deleted, and search
and the assistant still find the record. Reason: on the v1.0.106 walk the
People list showed records whose only name was a support or promotions
mailbox. Judged by the local part, never the domain. Guarded by
`tests/test_role_addresses_are_not_listed_as_people.py`. Recorded here, not as
a patch, for the same reason as the grafts above. Retire by landing it in
CM041 and re-pinning.

## Fourth graft: the Hub's own people count applies the locked nameless filter (CM051 #2568, 2026-10-01)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/ical-server.py`,
one `continue` in `people_list`, replacing `if not name: continue` with
`if _is_nameless_name(name): continue` (the role-address check above still
runs right after it, unchanged). Shape: the People LIST only; nothing is
deleted. Reason: `if not name` only caught an EMPTY display name -- case 1
of `_is_nameless_name`'s three. A WhatsApp-JID-shaped or bare-phone-shaped
"name" (cases 2 and 3) passed straight through, so the Hub's own count
included rows the wiki (`compiler/nameless.py`) and iOS (`PersonNameFilter`)
both hide -- the Hub/wiki count gap. `_is_nameless_name` itself is untouched
(no new predicate, reused the LOCKED one, Ref #664). Guarded by
`tests/test_nameless_filter_applies_to_the_hub_people_count.py`. Recorded
here, not as a patch, for the same reason as the grafts above. Retire by
landing it in CM041 and re-pinning.

## Fifth graft: ai_summaries trusts its own numbers, and wiki_ready ignores conversations (board #2562-G, v1.0.107 candidate #5, 2026-10-03)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/ical-server.py`,
function `api_hydration_status`. Regeneration tool re-run today: CANNOT-RUN
(no `$CM041` source checkout available in this environment to verify
against), not a refusal -- recorded here by location and shape rather than
left unrecorded while the tool cannot be exercised.

Two changes, both inside `api_hydration_status`:

- The `ai_summaries` phase's `else` branch (compiler status present, `complete`
  not set) gained one new arm: when `done >= total` (and `total > 0`, the
  existing zero-total branch above still owns "no work yet"), the phase now
  reads "done" the same way the explicit `complete` flag already does two
  branches up. MEASURED on a walk box: stage_done=200, stage_total=200,
  `complete` unset, phase stuck at "running" forever -- the branch trusted
  the upstream flag exclusively and never compared the numbers it already
  had. Mirrors v1018-D007 above in this same function (there the flag said
  done and the numbers were ignored; here the numbers say done and the flag
  is ignored).
- A new top-level `wiki_ready` boolean in the returned dict: `all(s == "done"
  for s in gating)`, reusing the `gating` list (contacts/graph/ai_summaries)
  the function already computes for `overall_state`. The owner's decision: one
  failed phase must never hide the whole wiki. `overall_state` reads
  "needs_attention" the instant conversations has any failure (MEASURED on
  the same walk box: 10 of 17 dispatched), with the wiki itself fully built
  underneath. `wiki_ready` answers the narrower question a wiki-frame gate
  actually needs, independent of conversations, which is still surfaced via
  `overall_state` and the `conversations` phase's own counts, never hidden.

Shape: additive. No existing field, key or branch removed; `overall_state`'s
own semantics are untouched. Guarded by
`tests/test_wiki_ready_ignores_conversations_and_ai_summaries_trusts_its_own_numbers.py`.
Recorded here, not as a patch, for the same reason as the grafts above.
Retire by landing it in CM041 and re-pinning.

## Fifth graft: a processor crash's failure_reason keeps the tail, not the head (CM051 walk #5, v1.0.107)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/ical-server.py`,
`_conversation_process_background`: one line, `result.stderr[:500]` ->
`result.stderr[-500:]`, on the branch that records a `failed_step=
"processor"` reason when the `pwg-convo` CLI subprocess exits non-zero.
Shape: diagnostic text only, nothing is deleted and no decision changes.
Reason: a crashing subprocess writes its INFO-level progress logging FIRST
and any traceback/exception message LAST, so the first 500 characters of a
long stderr stream is guaranteed to be ordinary logging with the real error
cut off before it ever printed. Measured on a cold v1.0.107 install: every
"processor"-failed conversation's `failure_reason` ended abruptly mid
log-line, e.g. `"...src.processor: Enriching 2026-10-03_0e"` -- not a
reason at all. The sibling `str(exc)[:500]` branch a few lines below (a
single exception's own message, not a multi-line subprocess log) is
untouched on purpose -- that shape puts the useful part first. Matches
CM041 PR #190 (upstream, not yet merged at time of writing). Guarded by
`tests/test_vendored_conversation_process_failure_reason.py`. Recorded
here, not as a patch, for the same reason as the grafts above. Retire by
landing CM041 PR #190 and re-pinning.

## Sixth graft: a transient processor crash is retried once before the conversation job is marked failed (CM051 walk #5, v1.0.107)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/ical-server.py`,
`_conversation_process_background`: the single `_invoke_pwg_convo(...)` call
is now a bounded loop (max 2 attempts, 15s backoff) that retries ONLY on a
non-zero exit or a timeout; `FileNotFoundError` (pwg-convo missing from
PATH) and any other setup/config exception break the loop immediately and
are not retried, since those are deterministic. Shape: control flow only --
every existing failure-reason string and the step name are unchanged;
`state["retry_count"]` now reflects attempts actually made instead of
always being left at its initial 0. Reason: 4 of 18 cold-install
conversation jobs failed_step=processor, all created in the same second (a
backfill burst, identical metadata shape), all crashing during the first or
second Ollama call. Re-running the exact saved input for all 4 in
isolation, and again concurrently in the original 4-at-once shape, on the
same box, succeeded cleanly every time (exit 0, full pipeline) -- the input
is provably processable, so this is a transient cold-start contention
window (Ollama/model still loading while install.sh is also still running
its own setup steps), not legitimately unprocessable input. CM052's
cli.py (~446-481) watermarks a conversation on a successful POST
regardless of this downstream failure, so nothing else ever retries it;
this is the smallest fix that does not require touching CM052. Matches
CM041 PR #190 (upstream, not yet merged at time of writing). Guarded by
`tests/test_vendored_conversation_process_failure_reason.py`
(`TestConversationProcessBackgroundRetry`-equivalent cases). Recorded
here, not as a patch, for the same reason as the grafts above. Retire by
landing CM041 PR #190 and re-pinning.

## Seventh graft: the Hub's People list excludes service/notification senders, prefers a known real name over a bare identifier, and excludes the owner (CM051 walk #6, v1.0.107)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/ical-server.py`,
three additions in and around `people_list`, plus three new module-level
helpers (`_looks_like_bare_email_or_phone`, `_SERVICE_NAME_SUFFIX_WORDS` +
`_is_automated_or_service_name`, `_load_people_list_self_uris`). Shape:
exclusion/relabelling only, nothing deleted.

The owner's screen read of the People page on macmini16-walk found the top 10
"recent" rows mostly wrong, in three ways (synthetic shapes standing in
for the real rows, never quoted): (1) 6 of 10 were non-people -- a carrier
notification sender, a marketplace, an email SUBJECT LINE, an all-caps
company name, a `#`-prefixed handle, a "Rate advice"-style service --
shapes `_is_nameless_name` (empty / WhatsApp-JID / bare-phone only) and
this vendor's own `_is_role_address_name` (role mailboxes) were never
designed to catch; (2) 1 of 10 showed a known contact (proven by an
`icloud_contact_uid` identifier) by their bare email although
given_name/family_name were present on the SAME record -- the write-time
precedence rule never re-fires once a point already has a stored name, and
the read layer trusted the stored value as-is; (3) 2 of 10 were the OWNER
himself, once by name and once by his own email -- two separate Person
nodes for the same physical person, neither excluded.

`_load_people_list_self_uris` is a LOCAL reimplementation of the concept in
CM041 source's `person_facts.sources.load_self_uris`, not an import of it:
`person_facts` is a sibling package in the CM041 source repo but is NOT
part of this vendored `vendor/cm041` tree (measured: assistant_api,
contact_syncer, identity_resolver, meeting_syncer, ostler_hygiene only).
An import would have worked in CM041's own test suite and silently no-op'd
on every shipped install -- the exact "ships dark" shape this fix exists to
avoid elsewhere in this tree.

Matches CM041 PR #191 -- CORRECTED 2026-10-04: this previously cited PR #192,
which does not carry this content. #191 squash-merged to CM041 main as
`51aba0f` and its 4-commit log (readable via `gh pr view 191 --json commits`)
confirms rounds 1 AND 2 of this walk landed there, not round 1 alone as an
earlier draft of this entry assumed. #192 was opened on the mistaken belief
that rounds 2-3 were still unmerged, found CONFLICTING against CM041 main for
exactly this reason (its branch replayed round-1/2 content already present at
`51aba0f`), and was closed in favour of #193, which carries ONLY round 3 (see
the Eighth graft below) -- adapted here to run alongside this vendor's own
`_is_role_address_name` check, which CM041 source does not yet have. Guarded
by `vendor/cm041/assistant_api/tests/test_people_list_endpoint.py` (ported
from CM041 source's own file of the same name, with this vendor's
Authorization-token enforcement wired into the test harness -- CM041
source's copy of `ical-server.py` does not enforce it in this test
context). RED confirmed against the unmodified vendored `ical-server.py`
via `git stash`, GREEN after. Recorded here, not as a patch, for the same
reason as the grafts above. Retire by re-pinning to CM041 main, which
already contains this via #191 (`51aba0f`) -- no further PR to land for
rounds 1-2.

## Eighth graft: owner-exclusion by email/phone, plus the plist delivery that feeds it (CM051 walk #6 round 3, v1.0.107, #2629)

Tree `cm041/assistant_api`, same file, same function
(`_load_people_list_self_uris`). The Seventh graft's owner-exclusion arm
could only match by NAME (`USER_NAME`, confirmed delivered to this process's
LaunchAgent plist) or by `USER_ID`-derived anchor. Archie's round-3 review
found that insufficient: the box's own screen read showed the owner also
duplicated by his own EMAIL, which no arm there could reach.

Two coupled changes, one PR (#2629), both needed together:

1. `install.sh`'s `com.ostler.ical-server` LaunchAgent plist heredoc now also
   writes `USER_EMAIL` and `USER_PHONE` into `EnvironmentVariables`, same
   `<key>X</key><string>${X}</string>` pattern as the pre-existing `USER_NAME`
   key. Verified `plutil -lint`: OK; `tests/test_v1010_ical_doctor_service_auth.sh`:
   7/7 pass; no `--` inside any XML comment (checked explicitly, CM051's own
   XML-comment gate catches that class).
2. `_load_people_list_self_uris`'s email arm now reads `USER_EMAIL` (falling
   back to the historically-named but unwired `CARDDAV_USERNAME`); a new
   phone arm reads `USER_PHONE`, matching on a shared 7+ digit SUFFIX rather
   than full equality, to tolerate a stored number carrying a country-code
   prefix the configured value omits (or vice versa) -- KNOWN LIMIT: not a
   full E.164 normaliser.

MEASURED REGENERATE REFUSAL (Archie's requirement for this entry, run
2026-10-04 with `VENDOR_SRC_CM041_ASSISTANT_API` pointed at a CM041 source
checkout): `scripts/regenerate_divergence_patch.sh cm041/assistant_api`
refuses with

    The SOURCE has advanced past the pin. Unshipped commits touching this tree:
        72bf3a3 fix: reword the phone-suffix comment to avoid a literal PII-shaped example
        81daa9e fix: owner-email/phone self-exclusion arms read USER_EMAIL/USER_PHONE; correct a wrong CM044 claim (walk #6 round 3)
        51aba0f fix(assistant_api,identity_resolver): People list excludes service senders, ... (#191)
        6307197 fix(assistant_api): a processor crash's failure_reason must keep the tail, not the head (walk #5) (#190)
        4940790 fix(people): the Hub's own count now applies the locked nameless filter (#183)

    REFUSED: this is a RE-PIN, not a graft to record.

Exactly the tool's documented behaviour for a tree whose pin trails its
source by several commits (exit 1, not a crash) -- regenerating now would
fold four unrelated, already-upstream commits into the divergence patch as
if they were local edits to this repo. This is NOT a new defect: the pin has
trailed CM041 main since before this walk; it is recorded here because
Archie asked for the measurement, not because this graft caused it.

Guarded by `vendor/cm041/assistant_api/tests/test_people_list_endpoint.py`,
class `TestLoadPeopleListSelfUris`:
`test_user_email_match_contributes_that_persons_uri`,
`test_user_email_takes_precedence_over_carddav_username`,
`test_user_phone_match_contributes_that_persons_uri`,
`test_user_phone_match_tolerates_a_country_code_prefix_mismatch`, and the
negative control `test_control_a_short_shared_phone_suffix_does_not_false_match`
(a short shared tail must NOT false-match). RED confirmed against the
unmodified vendored `ical-server.py` via `git stash`, GREEN after.

Matches CM041 PR #193 -- UPDATED 2026-10-04: merged to CM041 main as
`c6230ac` shortly after this entry was first written (supersedes the
now-closed #192, see the correction above). Recorded here, not as a patch,
for the same reason as the grafts above. Retire by re-pinning to CM041
main, which now contains this via #193.

## Ninth graft: widened service/notification coverage + email-name duplicate precedence (CM051 walk #6 round 4, v1.0.107)

Tree `cm041/assistant_api`, same file, `_is_automated_or_service_name`
(widened), two new helpers (`_is_service_mailbox_name`,
`_SERVICE_NAME_PHRASE_RE`/`_MARKETPLACE_BRAND_RE`/`_SERVICE_MAILBOX_LOCAL_RE`),
and `people_list`'s main loop (a new `human_named_emails` precomputation
plus a new skip branch). Shape: widening + one new exclusion branch,
nothing deleted.

Archie's SECOND screen-read of macmini16-walk's People page (2,584 rows,
post-round-3) found two more defect classes: (1) 12 rows that are
services/notifications/subject lines round 1-3's checks could not reach --
7 where the vocabulary word (rewards/gift/update/delivery) is not the LAST
word (round 1 checked last-word-only), 1 marketplace-brand row, and 4
"service mailbox" rows whose NAME IS an email address (3 brand-bearing, 1
`ebill`-prefixed); (2) 3 rows named by a bare email address while a
separate, human-named row shares that same address -- two Person records
for one real contact. Still uncarded-only throughout, per Archie's
explicit instruction.

Widened vocabulary and the new marketplace-brand/service-local regexes are
independently-written copies of the SAME shapes CM051's own box-walk audit
tooling already uses (`scripts/box_walk_probes/lib/customer_read.py`:
`SERVICE_PHRASE`, `MARKETPLACES`, `SERVICE_LOCAL`) -- not an import, for
the same reason `_load_people_list_self_uris` reimplements rather than
imports `person_facts`: this file ships to a vendor tree that does not
carry CM051's `scripts/` directory. Two independent implementations
agreeing is a stronger signal than one shared one.

MEASURED on macmini16-walk, read-only, same box as the Eighth graft's
regenerate-refusal measurement: 2,584 -> 2,567 (delta 17). Breakdown:
self-exclusion 4 (already proven round 3), nameless 194 (pre-existing),
automated-or-service 38 (pre-existing round 1-2 catches plus this round's
widened vocabulary -- the 3 brand-bearing service-mailbox rows are caught
here too, since an email address containing a marketplace brand token now
also trips this check), service_mailbox 1 (the `ebill` row specifically),
email_collision_dup 3 (matches Archie's reported count exactly). The box
was still background-hydrating during measurement (created_at timestamps
spanning the same session), so a repeat measurement will not reproduce
bit-for-bit -- the SHAPE of each number was validated against Archie's
facts file, not an exact repeat count.

Guarded by `vendor/cm041/assistant_api/tests/test_people_list_endpoint.py`,
classes `TestServiceShapesRound4`, `TestServiceMailboxNames`,
`TestEmailNamePrecedenceRound4` -- including controls for word-boundary
(no substring false-positive), carded-always-wins (using an `ebill`-shaped
local part specifically, since this vendor's own PRE-EXISTING
`_is_role_address_name` check already catches `no-reply@`-shaped names
UNCONDITIONALLY and would have confounded a card-gating test built on that
vocabulary), lone-email-unaffected, and the given/family-on-itself case
that round 1's existing upgrade handles, not this one's. RED confirmed
against the unmodified vendored `ical-server.py` via `git stash`, GREEN
after.

Matches CM041 PR #194 -- UPDATED 2026-10-07: merged to CM041 main as
`a5cbb52` since this entry was first written. Recorded here, not as a
patch, for the same reason as the grafts above. Retire by re-pinning to
CM041 main, which now contains this via #194.

## Tenth graft: suggestion producers never applied the People-list filters (CM051 walk #6 candidate #10)

Tree `cm041/assistant_api`, same file: `people_stale`, `people_recent`,
`people_birthdays`, plus a new reusable helper, `_load_carded_uris(uris)`.
Matches CM041 PR #195 (upstream, open at time of writing).

Archie: the phone's People tab reads `/api/v1/suggestions`
(`api_suggestions`, a composite of these three producers), which never
applied the filters `people_list()` already uses -- an organisation, an
unresolved service record, or the owner's own entry could all surface as
a suggestion.

**This vendor tree was ALREADY AHEAD of CM041 source on part of this**,
which changes the shape of the graft from a straight port. `people_stale`
and `people_birthdays` already call this vendor's OWN
`_is_not_a_person_to_suggest` (exact `USER_NAME` string match, plus
`#`-shortcode and bare-address shapes) and `_is_service_sender` (a fixed
brand denylist, e.g. `paypal`/`skype`, plus an all-role-mailbox address
check) -- both measured and walked on real boxes (v1.0.100, v1.0.105) per
their own docstrings. `people_recent` had NEITHER mechanism at all, the
exact same gap as CM041 source.

Decision: ADD CM041's new checks (`_load_people_list_self_uris`,
`_is_automated_or_service_name`, `_is_service_mailbox_name`, uncarded-only)
as a SECOND, complementary layer in `people_stale`/`people_birthdays`,
not a replacement -- grafting upstream over a vendor-side improvement, or
deleting one to make room, is the exact failure this manifest's own
history already warns about. The two layers catch different things: this
vendor's own checks reach a brand denylist and an exact-name match; the
new checks reach an owner identified by email/phone (not just an exact
`USER_NAME` string) and shape patterns (notification phrasing, marketplace
brands, `ebill`-style mailboxes) no fixed denylist enumerates. Neither of
this vendor's own two checks is card-gated -- a PRE-EXISTING property of
its own mechanism, unchanged here, not something this graft fixes or
widens. `people_recent` gets BOTH mechanisms, brought up to the same
(now doubly-protected) standard as the other two.

MEASURED, not assumed: `_is_service_mailbox_name` is fully subsumed by
this vendor's own `_is_not_a_person_to_suggest` for every email-shaped
case (its "contains @, no space" rule is unconditional and strictly
broader), confirmed by this PR's own test suite -- two of the twelve new
tests pass on UNMODIFIED code too and are labelled as controls, not
isolating proof, rather than claiming coverage the measurement does not
show.

Guarded by
`vendor/cm041/assistant_api/tests/test_suggestions_apply_people_list_filters.py`,
12 tests (ported from CM041 PR #195, adapted: the owner-dropped tests use
`USER_EMAIL` + `_load_people_list_self_uris`'s dynamic email-match arm
rather than `USER_NAME`, since this vendor's `_is_not_a_person_to_suggest`
reads `USER_NAME` as a MODULE-LEVEL global frozen at import time, which a
test-time env patch cannot reach). RED confirmed against the unmodified
vendored `ical-server.py` via `git stash` (7 of 12 fail -- the 2
subsumed-shape controls above pass on both sides, by design, alongside
the 3 carded-human-stays controls), GREEN after.

Retire by landing CM041 PR #195 and re-pinning.

## Eleventh graft: conversation_id ignored metadata.meeting_id, causing silent data loss (CM051 v1.0.107 candidate #10)

Tree `cm041/assistant_api`, same file: `api_conversation_process`, plus two
new helpers, `_is_safe_meeting_id` and `_resolve_fallback_conversation_id`.
Matches CM041 PR #196 (upstream, open at time of writing).

`conversation_id` was built as `date_firstTwoSpeakerLabels_type` and
ignored `metadata.meeting_id`, the per-session UUID the iOS/Watch app
sends with every recording. Every Watch conversation on the same day
collided as `<date>_s1_wearable`: the second POST overwrote the first
conversation's raw transcript, CM048 then skipped the overwritten one as
already-complete, and the Hub still returned 202 so the app deleted its
(now only) copy. The conversation was gone. Affects any capture path
whose speaker labels repeat on the same day, including the Mac's.

This vendor tree's `api_conversation_process` has its own divergence from
CM041 source (the Rule 0.8 subscription-pause gate, and a pre-flight probe
of the `pwg-convo` CLI via `_invoke_pwg_convo` in place of CM041's direct
`OSTLER_VENV_PYTHON` subprocess call) -- both untouched by this graft. The
id-generation block the graft touches is byte-identical between the two
trees before this change, so the port is a straight copy of the new
block, not an adaptation.

`conversation_id` now prefers `metadata.meeting_id` when it validates as a
UUID or a path-safe slug (`_is_safe_meeting_id`: no `/`, `.`, or
whitespace). Falls back to the old date+label scheme otherwise, guarded
by `_resolve_fallback_conversation_id`: if the target already holds a
DIFFERENT raw transcript, suffix instead of overwriting; a resend of
identical content reuses the same id.

Guarded by
`vendor/cm041/assistant_api/tests/test_conversation_process_meeting_id.py`,
7 tests (ported from CM041 PR #196, adapted for this tree's own
divergence: `_invoke_pwg_convo` is stubbed so the pre-flight probe and the
background processor's own call both succeed without a real `pwg-convo`
binary on PATH, and `_subscription_paused` is stubbed directly because
`assistant_api/subscription_gate.py` sits on `sys.path` in this test
environment -- same mechanism the gate's own docstring describes for
production -- and reports the default unlicensed state as paused rather
than failing open). RED confirmed against the unmodified vendored
`ical-server.py` via `git checkout origin/main --
vendor/cm041/assistant_api/ical-server.py` (4 of 7 fail, including the
exact overwrite scenario), GREEN after.

Wired into CI by `.github/workflows/walk-meeting-id-collision-guard.yml`
in the same diff (new-tests-must-be-wired gate).

Retire by landing CM041 PR #196 and re-pinning.

## Eleventh graft: the conversation-status endpoint reads the path CM048 actually writes (H2b, v1.0.107)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/ical-server.py`,
module-level `PROCESSING_DIR`. Matches CM041 PR #197.

`GET /api/v1/conversation/status/{id}` (`api_conversation_status`) read
`PROCESSING_DIR` derived from `PWG_HOME`, which defaults to `~/.pwg`.
CM048's real processor (`andygmassey/CM048-PWG-Conversation-Processing`,
installed on this Hub at `${OSTLER_DIR}/services/cm048`, invoked here via
`pwg-convo`) writes each conversation's `state.json` under the two-zone
engine room, `~/.ostler/processing`, by default -- confirmed at
`src/ostler_paths.py:42-44` (`processing_dir()`), `src/settings.py:93-94`
(`Settings.processing_state_dir` default) and the shipped production
config `settings.yaml.production:143`
(`processing_state_dir: ~/.ostler/processing`); the real write is
`src/processor.py:88` (and 480, 590). CM048's own two-zone migration
(`ostler_paths.py:124-128`, `_ENGINE_ROOM_MAPPING`) moves `.pwg/processing`
to `.ostler/processing` and removes the legacy root on first launch, so
past first launch `~/.pwg/processing` does not exist at all, and this
endpoint was reading a directory CM048 could never write to -- a phone
polling status never saw "completed".

`PROCESSING_DIR` now resolves independently of `PWG_HOME`, honouring the
same override chain CM048's own `settings.py:270-276` uses
(`OSTLER_PROCESSING_DIR` > `OSTLER_STATE_DIR` > `PWG_PROCESSING_DIR`),
defaulting to `~/.ostler/processing`. `COACH_DB` and `CONVERSATIONS_DIR`
still derive from `PWG_HOME` and share the same stale-default shape; that
is a separate, pre-existing divergence, flagged not fixed here, to keep
this graft to the one reported defect.

The brief that opened this ticket named `andygmassey/CM052` ("PWG AI
Conversation Ingest") as the writer. That repo contains no code that
writes a processing marker anywhere; the real writer is the separate,
still-independently-existing `andygmassey/CM048-PWG-Conversation-Processing`
repo, confirmed by reading it rather than assumed from the brief.

Guarded by
`vendor/cm041/assistant_api/tests/test_conversation_status_processing_path.py`
(ported from CM041 PR #197), 3 tests. RED confirmed against the unmodified
vendored `ical-server.py` via `git checkout origin/main --
vendor/cm041/assistant_api/ical-server.py` (no stash): 2 of 3 fail (default
resolves to `.pwg/processing`, env-override chain unhonoured). GREEN
after. Full vendor `assistant_api` suite: 130 passed, 5 failed, both before
and after this graft, same 5 test names each time (the pre-existing,
unrelated `test_ical_server_wire_shape.py` gap already named in the Tenth
graft's own sibling PR #2658 -- iOS-ingest subscription-gate shape plus an
organisation-key test with a real, unmocked network dependency) -- confirmed
unchanged by running the full suite against the pre-fix file via the same
`git checkout origin/main --` swap, not `git stash`.

Retire by landing CM041 PR #197 and re-pinning.

## Eleventh graft: browsing page summaries, Save to Knowledge, browsing search (CM051 Lane 6)

Tree `cm041/assistant_api`. Files: `ical-server.py` (`api_safari_ingest`
extended; new `api_safari_save`, `api_browsing_search`, `_enrich_*` wiring,
routes `POST /api/safari/save` and `GET /api/v1/browsing/search`, worker
resume on startup), new sibling module `browsing_enrich.py` (copied
byte-identical from CM041), `TOOLS.md` is NOT changed here (it differs from
upstream already and the BROWSING routing line is owed in the same re-pin).
Matches CM041 branch `claude/lane6-page-summaries` (open at time of writing,
not yet on CM041 main, so no sha exists to ack; the manifest ack is OWED
after that merge, same shape as #2642 and #2658).

What the measurement found first. The shipped `api_safari_ingest` stored
only url, title, domain, timestamp (plus `html_len`); it never summarised
anything, although the extension README claimed it did. There was no browsing
read endpoint at all: nothing in this tree reads `safari_history` except the
wiki, so "the assistant's existing history search" does not exist and
`/api/v1/browsing/search` is new.

Behaviour added. Optional `text` (clamped to 20480 chars) and `dwell_ms` on
ingest. Text goes to a spool-backed, bounded, rate limited worker that yields
to the chat lease (`~/.ostler/run/ollama-user-active`, same contract as
CM024 and CM048), calls the loopback Ollama, writes summary, tags and
entities onto the stored visit, and DELETES the raw text. Skip-listed pages
(explicit default list plus the customer's own
`~/.ostler/config/browsing_text_skiplist.txt`) keep the visit and capture no
text. History.db and Chrome history rows have no field and read as
`unsummarised`. Save to Knowledge writes a `web_clip` item to the
`evernote_knowledge` collection at `compartment_level` 2 in the importers'
shape, linked to the visit.

THE ONE CM051-ONLY LINE. `api_safari_save` calls
`_subscription_paused("safari_capture")` first (Rule 0.8, browser capture
pauses without Ostler Pro). CM041 source has no subscription gate, so this
is a divergence by construction, pinned by
`TestD_VendoredSubscriptionGate` in the vendored test. The startup hunk
also differs in context only (`ThreadingHTTPServer` here).

Doctor: `vendor/doctor/agent/proxy.py` widens the extension credential from
one path to exactly two POST paths (`/api/safari/ingest`,
`/api/safari/save`), pinned by
`tests/test_extension_credential_covers_the_save_route.py`, which also pins
that every other path, GET, a remote caller and a wrong token stay refused.
`install.sh` DOCTOR_PROXY_PATHS gains `/api/safari/save` and
`/api/v1/browsing/search`. The proxy.py change has no upstream (HR015) twin
yet: OWED, and it is a security-boundary change that wants a human read.

Guarded by `vendor/cm041/assistant_api/tests/test_browsing_enrich.py`
(20 tests). Retire by landing the CM041 branch and re-pinning.

## Twelfth graft: the hydration conversations counter follows CM048 completions (v1.0.107 #11)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/ical-server.py`,
functions `_wiki_conversations_progress`, `_conversation_state_is_complete`,
`_conversation_state_is_stalled`. Matches CM041 PR #201.

`GET /api/v1/hydration/status` counted a conversation completed only when
`state.json` had `current_step == "completed"`. CM048 never writes that for a
real run: it leaves `current_step` on the last step entered (or back on
`00_raw` after a re-entry) and records finished work in `completed_steps`, with
`09_bundle` as the terminal step (CM048 `src/seed.py` `already_enriched`).
Measured read-only on a walk box: 84 of 90 "running" had `09_bundle` done, so
the counter sat flat while pwg-convo logged completions. Completed is now
`09_bundle` in `completed_steps`; `stalled` (subset of running, no update for
30 minutes) is added and never promoted to a failure.

Test `vendor/cm041/assistant_api/tests/test_hydration_conversations_counter.py`
(5 tests), wired in `.github/workflows/walk-meeting-id-collision-guard.yml`.

Upstream landed as CM041 #201, squash sha `1e18c6b0`, acked in `hold_ack_shas`
in `vendor/VENDOR_MANIFEST.toml`. Retire by re-pinning.

## Thirteenth graft: the coach reader read a path the writer never wrote (CM051 v1.0.107 #11)

Mirrors CM041 PR #202. `vendor/cm041/assistant_api/ical-server.py`:
`COACH_DB`, `coach_recent`, and the `/api/v1/coach/recent` handler.

CM048 writes coach observations to `~/.ostler/coach/observations.db`
(`vendor/cm048_pipeline/src/ostler_paths.py:52`, `ingest.py` `_write_coach`),
SQLCipher-encrypted. The reader defaulted to `PWG_HOME/coach/...`
(`~/.pwg`), opened an empty file and returned an empty list, silently.

Now: `COACH_DB` is `~/.ostler/coach/observations.db` (`OSTLER_COACH_DB`
overrides, `PWG_HOME` no longer does). An ABSENT db is a fresh box (the writer creates it on the first
observation; the context-refresh generator polls and counts non-200 as failure):
200 with `observations: []` and `db_state: "absent"`. An existing db with no
key, a wrong key or a missing table raises `CoachDbError`, logs to stderr and
answers HTTP 500 with an `error` and no `observations` key. The key is the one
already resolved at import by `resolve_db_key()` (CM051 #1956 precedent, which
CM041 source does not carry; that is why this file differs from upstream there).

The walk probe `db_key_reaches_every_service` had the same hard-coded
`~/.pwg` path (and created the 0-byte decoy by connecting to it); it now
resolves the writer's path and never creates the file.

Guarded by `vendor/cm041/assistant_api/tests/test_coach_reader_matches_writer.py`
(7 tests; one loads the vendored CM048 `coach_db_path()` itself). Retire by
landing CM041 #202 and re-pinning. ACKED: CM041 #202 merged as 9f2b883c859d53d65e65fcac1e461c1afe8edea1 and that sha is in the VENDOR_MANIFEST hold_ack for this tree. The pin is still held.

## Fourteenth graft: failed conversations retry automatically on a backoff and are never lost (CM051 v1.0.107 #11)

Tree `cm041/assistant_api`, same file. Matches CM041 #203, squash sha
`e1de0cfdb696d21475ff0e89f161ddcf7d08d442`, acked in `hold_ack_shas`.

2 of 129 conversations failed at the processor step on the walk box
(macmini16-walk). The one in-process retry above was spent
(`retry_count=1`) and the only thing that resumes a failed conversation is
the manual `pwg-convo retry-all`, which nothing schedules and a customer
cannot run. They sat failed forever and the hydration panel showed
`needs_attention` with no way out.

Added to this tree's `ical-server.py`: `CONVERSATION_RETRY_*` constants,
`_conversation_process_tracked`, `_preserve_cm048_progress`,
`_retry_one_conversation`, `_conversation_retry_sweep`,
`_conversation_retry_rearm`, `_start_conversation_retry_thread`,
`api_conversation_retry_failed` (`POST /api/v1/conversation/retry-failed`),
the sidecar helpers, and edits to `_conversation_process_background` (one
call before its final state write), `api_conversation_process` (thread
target), `_wiki_conversations_progress` (`retrying`, `gave_up`),
`api_hydration_status` (retrying is `running`, spent cap is
`needs_attention` with a `message`), the POST router, and `__main__` (thread
start). Bookkeeping is a sidecar `auto_retry.json`, NOT a new state.json key,
because `PipelineState.from_dict` was `cls(**data)` and rejects an unknown
key. The retry re-runs `_invoke_pwg_convo(["process", ...])`, this tree's own
CM048 invocation (CM041 source uses `OSTLER_VENV_PYTHON -m src.cli`), the
one adaptation against the source graft.

The `09_bundle` completion predicate and `stalled` (CM041 #201, the Twelfth graft above) are now in this tree, so `retrying` / `gave_up` sit beside `stalled`.

### What a future sync must preserve

All of the above. Guarded by
`vendor/cm041/assistant_api/tests/test_failed_conversation_auto_retry.py`
(12 tests, 12 fail against main's ical-server) and by
`tests/test_vendored_conversation_process_failure_reason.py`, whose fixture
now loads the real `_preserve_cm048_progress` helpers. Wired into
`.github/workflows/failed-conversations-auto-retry-guard.yml`.

## Fifteenth graft: a 14+ digit internal id is never shown as a phone (CM051 v1.0.107 #12)

Tree `cm041/assistant_api`, same file. Matches CM041 #204, squash sha
`c05b35edd6441976fe2b068c90bd4d13e88fa004`, acked in `hold_ack_shas`. The
four ical-server.py hunks applied unchanged (offsets only), so the changed
lines are identical to upstream.

Walk #11 measured 1 of 2,571 Hub People rows showing a 17-digit internal id
(a WhatsApp linked-device id or another app's id written before the writer
fixes) as its phone. `people_list` and `person_enrichment` took `phones[0]`
with no check. Added `_displayable_phone`: under 14 digits shown as stored,
over 15 never, 14 or 15 only when `identity_resolver.normalise.is_valid_phone`
says valid (hidden if that check cannot run). Read-side only; the graph is
untouched. Edits: `person_enrichment` (identifier loop and Qdrant payload
phones) and `people_list` (payload phones and identifier phones).

### What a future sync must preserve

`_displayable_phone` and its four call sites. Guarded by
`vendor/cm041/assistant_api/tests/test_people_list_endpoint.py` class
`TestPeopleListNeverShowsAnInternalIdAsAPhone` (6 tests: 5 fail against main's
ical-server, the ordinary-number control passes on both), wired in
`.github/workflows/walk6-people-list-correctness-guard.yml`. Retire by
re-pinning.

## Sixteenth graft: an encrypted connection gets its own Row class (CM051 v1.0.107 walk #12)

Tree `cm041/assistant_api`, same file. Matches CM041 #205 (open at graft
time; ack its squash sha in `hold_ack_shas` when it merges). The helper and
both call-site lines are identical to upstream.

Walk #12 FAIL `db_key_reaches_every_service`: the box's ical-server.err read
`Row() argument 1 must be sqlite3.Cursor, not sqlcipher3.dbapi2.Cursor` and
every coach read returned 500. Added `_row_factory_for(conn)`, which returns
the Row class of the module that made the connection. Edits:
`conn.row_factory` in `coach_recent` and in `_memory_corrections_connect`.

### What a future sync must preserve

`_row_factory_for` and its two call sites. Guarded by
`vendor/cm041/assistant_api/tests/test_row_factory_on_sqlcipher_connection.py`
(unfixed: 3 failed, control passed; fixed: 4 passed), run on a real sqlcipher3
connection by `.github/workflows/db-key-delivery-and-recovery.yml`. Retire by
re-pinning.

## Seventeenth graft: People list hides business-shaped names (CM051 cut #15, walk #14)

Tree `cm041/assistant_api`, same file. Matches CM041 #206, pre-merge head
`f9458b91e18f38040ccb10305ee75732dd68fb4a` (acked in `hold_ack_shas`; swap for
the squash sha on merge). The ical-server.py hunks applied unchanged.

Walk #14 measured 33 of 7,815 Hub People rows that were businesses or
automated senders ("<brand> official", "<x> swimming gear store",
"<x> hk official"). Added `_is_business_shaped_name` and one call from
`_is_automated_or_service_name`: corporate last word (official, ltd, limited,
inc, ...) after at least one word; retail last word (store, shop, ...) only
with three or more words; support/customer-service team endings; noreply.
Uncarded records only (existing Contacts-card gate). "HK" alone is never a
signal. Round 2 (walk probe hub_screens.py _org_like requires zero): a STRONG tier of institutional words (official, ltd, solutions, group, university...) hides a row even when it HAS a Contacts card; a WEAK tier (club, news, bank, team, store...) stays uncarded-only and needs 3+ words. Read-side only.

### What a future sync must preserve

`_BUSINESS_*` constants, `_is_business_shaped_name`, and its call in
`_is_automated_or_service_name`. Guarded by
`vendor/cm041/assistant_api/tests/test_people_list_endpoint.py` class
`BusinessShapedNameFilterTests`. Retire by re-pinning past the CM041 merge.

## Person-removal audit (CM051 cut #15 follow-up, walk #15 orphan vector; CM041 #210, squash e1107d6c)

Tree `cm041/assistant_api`. NEW CM041/HR015-side behaviour, not a graft of merged upstream: `_audit_person_removal` (loads `person_audit.py` by path from the server's own directory) and one call in `api_people_forget` before `_forget_person_update` runs (reason `user_forget`).
Added `person_audit.py` (byte-identical copy in every tree that carries one;
`tests/test_person_removal_audit.py::test_the_four_copies_are_byte_identical`
pins that) and ONE `record_person_removal(uri, component, reason)` call placed
immediately BEFORE the removal. It appends a digest-and-shape-only JSON line to
`~/.ostler/logs/person-deletions.jsonl`; never a name, never the URI; never
raises. No SPARQL, no store write and no control flow of the writer changed.

### What a future sync must preserve

The `record_person_removal` call at each site above, and `person_audit.py`.
Guarded by `tests/test_person_removal_audit.py` (each writer's removal lands in
the log: red against origin/main, green here), which also covers the
`people_stores_reconcile` join. Retire by re-pinning past the upstream merge.


## cm041/assistant_api: memory/assert answers inside a budget (CM051 walk #15, CM041 #208)

Tree `cm041/assistant_api`, file `ical-server.py`. Graft of CM041 #208 ahead of
a re-pin; the identical edit (one script applied to both copies) is on the
CM041 branch `fix/memory-assert-search-budget`.

Location and shape. `_embed_text` gains a `timeout` parameter (default 30, as
before). `people_search` gains `timeout` as ONE budget for embed + Qdrant
together and raises TimeoutError when it is spent. Beside
`_ASSERT_DISAMBIGUATION_MARGIN`: `_ASSERT_SEARCH_BUDGET_S` (env
`OSTLER_ASSERT_SEARCH_BUDGET_S`, default 8) and `_is_timeout`. In
`api_memory_assert`, step 2 calls people_search with that budget, logs the
duration (no PII), and on timeout continues with no search hits. After the
exact-displayName Oxigraph lookup, if no person resolved and the search had
timed out, the handler returns 503 `identity_resolution_timeout` with
`retry_after_seconds` and writes nothing.

### What a future sync must preserve

All of the above until the pin passes the CM041 #208 merge. Guarded by
`tests/test_memory_assert_answers_inside_the_probe_timeout.py` (workflow
`memory-assert-answers-under-load.yml`): 3 of 4 fail on the pre-graft server,
4 of 4 pass with it. Retire by re-pinning past the CM041 merge.

## cm041/assistant_api: memory/assert spools on budget exhaustion (CM051 walk #15 follow-up, CM041 spool PR)

Tree `cm041/assistant_api`, file `ical-server.py`. Graft of the CM041 branch
`fix/memory-assert-spool` (one script applied to both copies), stacked on the
#208 budget graft above.

Location and shape. `api_memory_assert` keeps validation and hands steps 2-5
to a new `_assert_resolve_and_write(..., budget, spool_on_timeout, fact_id,
person_id, privacy_level)`. On budget exhaustion with no exact-name match the
request path calls `_spool_assertion` and answers 202 `accepted_pending`
(spool_id, fact_id, status_url) instead of 503. New beside the budget
constants: `_ASSERT_PRIVACY_LEVEL`, `ASSERT_SPOOL_DB` (SQLCipher via
`_secure_connect` and the installed key, as `_memory_corrections_connect`),
`_assert_spool_connect`, `_spool_assertion`, `_assert_fact_person`,
`_assert_spool_sweep` (single-flight; ASK the fact URI first so a re-run is a
no-op; writes the spooled ids, timestamp and level), `_assert_spool_loop`,
`_start_assert_spool_thread` (started in main beside the Lane 6 worker), and
`api_memory_assert_pending` behind GET `/api/v1/memory/assert/pending/<id>`.
The PersonFact level is written from the parameter (default "L1", unchanged).

### What a future sync must preserve

All of the above until the pin passes the CM041 spool merge. Guarded by
`tests/test_memory_assert_answers_inside_the_probe_timeout.py`: 3 of 6 fail on
the budget-only server, 6 of 6 pass with it; mutants (resolver drops the
spooled fact_id; level hardcoded) each go red.

Extended for the Doctor surface (same PR): `ASSERT_SPOOL_STATUS` and
`_write_assert_spool_status` (counts and timestamps only, 0600, written after
every spool and every sweep), and the sweep closes a row as done only for a
`stored` / `created_person` answer, so a `needs_disambiguation` 200 parks the
row instead of closing it.
## Generated, not grafted: hub_contract.yaml (CM051 #2676, Lane 10)

Tree `cm041/assistant_api`, new file `vendor/cm041/assistant_api/hub_contract.yaml`.
No CM041 source file is edited and CM041 upstream has no such file.

It is GENERATED in CM051 by `scripts/gen_hub_contract.py` from the vendored
`ical-server.py`, the vendored Doctor, the store-proxy heredoc in `install.sh`
and the ostler-assistant gateway source. It lives in this tree because the
routes it describes are this tree's routes.

### What a future sync must preserve

A wholesale `sync_vendor.sh` of this tree deletes the file. After any sync or
graft that touches `ical-server.py`, regenerate it with
`python3 scripts/gen_hub_contract.py --gateway-src <ostler-assistant checkout>`.
`hub-contract.yml` job `contract-is-current` reds on a stale or missing copy.

## Eighteenth graft: speaker naming, chunked conversation upload, 405 on POST-only paths (Lane 11)

Source: CM041 branch `claude/lane11-hub-route-gaps` (same shape as the Lane 6
graft above and #2658). Not yet on CM041 main, so there is no sha to put in
`hold_ack_shas`: that ack is OWED the moment the CM041 PR merges.

Files. `assistant_api/speaker_identify.py` and
`assistant_api/conversation_upload.py` are byte-identical to CM041. The four
new tests (`test_lane11_routes.py`, `test_speaker_identify.py`,
`test_conversation_upload.py`) are byte-identical too. `ical-server.py` takes 8
hunks, all applied with the CM041 diff and no hand edit: the route docs, the
`_POST_ONLY_PATHS` 405 for GET on a POST-only path, the forget 64 KiB body cap,
three adapters (`api_speakers_identify`, `api_speakers_correct`,
`api_conversation_upload_part`), their three dispatch blocks and the endpoint
index.

Behaviour added. `POST /api/v1/speakers/identify` (CM042 RemoteCapture wire
shape), `POST /api/v1/speakers/correct` (stores a correction so later
transcripts get the name; also takes CM031's `SpeakerUpdateRequest` shape),
`POST /api/v1/conversation/upload-part` (parts under one `meeting_id`,
reassembled server-side, then the normal `conversation/process`).

NOT grafted, deliberately: CM041 upstream's `api_people_forget` is the OLDER
one. This tree's forget is already the complete one (graph-aware, fact nodes
scoped by type, honest not-found, audit). The gateway's new
`POST /api/v1/people/<slug>/forget` reaches THIS handler. Backporting this
tree's forget to CM041 is separate, and until it lands a re-vendor from CM041
must not overwrite it.

Guarded by the three vendored tests (25) and
`tests/test_lane11_client_calls_pass_the_contract.py`. Retire by landing the
CM041 branch and re-pinning.

## Nineteenth graft: forget writes a tombstone every people syncer respects (Lane 18)

Source: CM041 PR #200, squash merge `e39af73bc6cb1dd0d7a65fcf7a7a01e548f5f6a9`
(pre-merge head `cb98e00`), same shape as the Lane 11 graft above and #2658.
Acked in `hold_ack_shas` of the four touched cm041 trees (assistant_api,
contact_syncer, identity_resolver, meeting_syncer). Retire by re-pinning past it.

`api_people_forget` here and in CM041 are now the SAME handler: CM041 took this
tree's graph-aware forget (fact nodes by type, honest not-found, audit) in its
backport commit, so the Eighteenth graft's "NOT grafted, CM041 has the older one"
warning no longer applies. Only the new hunk is grafted here: the tombstone is
written BEFORE the erase (`identity_resolver/forget_tombstone.py`, salted
digests, no clear identifier), and the response gains `tombstone_written`.

Files, all applied with the CM041 diff: `assistant_api/ical-server.py` (one
hunk); `identity_resolver/forget_tombstone.py` (new, byte-identical to CM041);
`identity_resolver/resolver.py` (`_resolve_tiers` returns match_type
`forgotten`, `create_person` raises; applied by hand because this tree wraps
resolve in a degrade-to-new boundary the CM041 hunk context does not have);
`contact_syncer/{syncer,facebook_friends,instagram_social,linkedin_career,
linkedin_connections,linkedin_messages}.py`; `meeting_syncer/syncer.py`.
`contact_syncer/syncer.py` and `facebook_friends.py` each needed one hunk by
hand (context differs). NOT grafted: `whatsapp_bridge/bridge.py`, which is not
vendored in this repo (CM041 has the tombstone check there).

`vendor/ostler_fda/` is CM051-only here (upstream HR015, private, not available
to this session): `forget_tombstone.py` is copied byte-identical and
`pwg_ingest.py` skips a tombstoned person in `ingest_imessage`,
`ingest_whatsapp`, `ingest_calendar`, `ingest_photos_people` and
`ingest_mail_contacts` (new `_is_forgotten`). The HR015 twin is OWED and
`vendor/divergences/ostler_fda.patch` is NOT regenerated (no HR015 checkout).

Guarded by `tests/test_forget_tombstone_every_syncer.py` (18) and
`tests/test_forget_tombstone_ostler_fda.py` (10). Retire by landing the CM041
and HR015 changes and re-pinning.

Tree `cm041/assistant_api`: the Nineteenth graft above covers `ical-server.py` (forget tombstone hunk), `hub_contract.yaml` (regenerated; speakers/identify on :8090 with the service token, nothing on the gateway) and the Lane 11 files listed in the Lane 11 graft.
## Person-removal audit (CM051 cut #15 follow-up, walk #15 orphan vector)

Tree `cm041/assistant_api`. NEW CM041/HR015-side behaviour, not a graft of merged upstream: `_audit_person_removal` (loads `person_audit.py` by path from the server's own directory) and one call in `api_people_forget` before `_forget_person_update` runs (reason `user_forget`).
Added `person_audit.py` (byte-identical copy in every tree that carries one;
`tests/test_person_removal_audit.py::test_the_four_copies_are_byte_identical`
pins that) and ONE `record_person_removal(uri, component, reason)` call placed
immediately BEFORE the removal. It appends a digest-and-shape-only JSON line to
`~/.ostler/logs/person-deletions.jsonl`; never a name, never the URI; never
raises. No SPARQL, no store write and no control flow of the writer changed.

### What a future sync must preserve

The `record_person_removal` call at each site above, and `person_audit.py`.
Guarded by `tests/test_person_removal_audit.py` (each writer's removal lands in
the log: red against origin/main, green here), which also covers the
`people_stores_reconcile` join. Retire by re-pinning past the upstream merge.


## People list judges human evidence, not only the name (CM051 F7, walk #16)

Tree `cm041/assistant_api`. NEW CM051-side behaviour, not a graft of merged upstream. `ical-server.py` gains `_is_non_human_person` (with `_address_is_automated`, `_junk_name_reason`, `_is_plausible_email`, `_is_plausible_phone` and their vocabulary constants, inserted immediately before the "Cut #15 (walk #14)" block comment) and three call sites: `people_list` (before the "Sort keys" comment), `people_search` (after its `_is_nameless_name` check) and `people_stale` (after its `_is_nameless_name` check). It applies to UNCARDED records only (a Contacts card always wins) and hides, from the list only: organisation-worded names, handle/id/calendar-id/no-letter names with no given or family name, a record whose only identifiers are single-token non-phone non-email values (an alphanumeric sender id), and a record whose every email address is shaped like a bulk or brand mailbox. A record with no identifier at all is left alone.

The predicates mirror `scripts/box_walk_probes/lib/customer_read.py` (CM051 #2768) so the list and the judge agree; `tests/test_people_have_human_evidence.py` pins the address rule against the cm021 copy.

### What a future sync must preserve

`_is_non_human_person` and its three call sites. Guarded by `tests/test_people_have_human_evidence.py` (8 tests: 7 red on origin/main), run by `.github/workflows/people-have-human-evidence.yml`. Retire by landing the same change in CM041 `assistant_api/ical-server.py` and re-pinning.

### F7 follow-ups (same graft, same guard)

`people_list` (a) no longer applies the cut #15 name-SHAPE rules (`_is_organisation_name`, `_is_automated_or_service_name`, `_is_service_mailbox_name`) to a record that carries a given or family name (they hid real people on the walk box: names typed in capitals, "Name - Role"); (b) hides a social-only, handle-only node (single-token name, an `instagram_username` identifier, no given/family, no card, no phone/email/LinkedIn) from the default list only (ruling: Archie); (c) drops a Contacts card matching `ASSISTANT_EMAIL` / `ASSISTANT_PHONE` (`_is_assistant_identity`), delivered by new plist keys in `install.sh`. Guarded by `tests/test_people_have_human_evidence.py` (12 tests).

## Memory "About you" holds only the owner's facts (CM051 F12b, cut #17 iOS walk)

Tree `cm041/assistant_api`. NEW CM051-side behaviour, not a graft of merged upstream. `ical-server.py` `api_memory_list`: `_memory_query_facts` scopes by whose memory a fact is in (`urn:ostler:userId`, `pwg:belongsToUser`), so facts ABOUT other people (a contact at an event, a relative's job) were listed in "About you". A fact now stays in `facts` only when its subject (`?about`) is the owner (`USER_URI` or `urn:ostler:user/<USER_ID>`, case-folded) or is unset (legacy writers, same rule as CM051 #2770). Every other fact moves to a new `about_others` list carrying `about_name`, so "who is my wife" keeps its answer. `count` counts `facts` only.

### What a future sync must preserve

The owner-subject split in `api_memory_list` and the `about_others` key. Guarded by `tests/test_memory_about_you.py` (4 tests; the straight arm and the about_others test fail on the pre-fix reader), run by `.github/workflows/writer-reader-vocabulary.yml`. `tests/test_writer_reader_vocabulary_contracts.py::test_the_memory_endpoint_itself_returns_the_cm048_facts` now seeds owner-subject rows (its rows had been about other people). Retire by landing the same change in CM041 `assistant_api/ical-server.py` and re-pinning.

## Timeline dates: ISO 8601 with offset, event dates only (CM031 device walk, 2026-10-10)

Tree `cm041/assistant_api`. NEW CM051-side behaviour, not a graft of merged upstream (the CM041 port is CM041 #213, on hold). `ical-server.py`: `_to_iso8601` now delegates to a new `_timeline_timestamp` (inserted immediately after it), which returns full ISO 8601 with the Hub's local offset (a bare date becomes local noon) or "" when unreadable. `_timeline_conversations` reads only event-date keys (`occurred_at`, `date`, `timestamp`, `started_at`; no `created_at` / `ingested_at`). `api_timeline`'s `entries` loop skips `conversation_error`, drops a row whose timestamp is "", and adds `all_day` to each entry.

### What a future sync must preserve

`_timeline_timestamp` and its use by `_to_iso8601`, the event-date key list, and the three `entries` changes. Guarded by `tests/test_timeline_dates_are_event_dates_with_offset.py` (7 tests: 7 red on the branch base), run by `.github/workflows/timeline-dates-with-offset.yml`. Retire by landing CM041 #213 (rebased on this) and re-pinning.

### F7b (walk #17): organisations with no legal-form suffix

Tree `cm041/assistant_api`: `ical-server.py` adds `_org_phrase_reason` (a trailing parenthesised ACRONYM after at least three words and no comma, or a final Solutions/Services/Marketing phrase after at least two words, optionally followed by a parenthesised descriptor) and `_person_name_before_org_phrase` (a card-less record with a single-token given and family name whose display name starts with them and continues with an organisation phrase of its own shows as the person's name). `_is_non_human_person` calls the first; `people_list` calls the second before the assistant-identity check. All-caps names are deliberately NOT a signal (ruling). Guarded by `tests/test_people_have_human_evidence.py` (14 tests).

### F7c (walk #17): organisation cards and two-word "Inc" names

Tree `cm041/assistant_api`: `_is_non_human_person` now returns `organisation_card` for a CARDED record with no given name whose name matches the judge's legal-form sets (`_ORG_NAME_RE` / `_ORG_SHORT_FORM_RE`, copied from `customer_read.py` ORG_NAME / ORG_SHORT_FORM); `people_list` hides it. A person's card has a given name, so it stays. `_is_organisation_name` and `_is_business_shaped_name` no longer treat a two-word name ending in "inc" as an organisation ("... inc" needs three words). Guarded by `tests/test_people_have_human_evidence.py`.
## Tidy report built in the background, served from a cache (CM051 F18, #18 Mini16)

Tree `cm041/assistant_api`. NEW CM051-side behaviour, not a graft of merged upstream. `ical-server.py` `api_contacts_diff` no longer runs `TidyEngine.build_report()` on the request path: `_contacts_diff_cached` serves the last finished report with `as_of` (and `refreshing` while a new one builds), or answers at once with `degraded: true, preparing: true` and a reason when none exists yet. `_contacts_diff_build` runs in a daemon thread with `fuzzy_match_max_seconds` raised to `OSTLER_CONTACTS_DIFF_BUILD_BUDGET_SECONDS` (900), since it is off the request path. Reports go stale after `OSTLER_CONTACTS_DIFF_TTL_SECONDS` (600). A daemon `threading.Timer` warms the cache 120s after start. A module-level `import time` is added.

### What a future sync must preserve

`_contacts_diff_cached`, `_contacts_diff_build`, `_contacts_diff_kick`, the state dict and lock, and the warm-up timer in `main`. Guarded by `tests/test_contacts_diff_answers_fast_at_scale.py` (the 6,700-person arm fails on the pre-fix server), run by `.github/workflows/contacts-diff-fast.yml`. Retire by landing the same change in CM041 and re-pinning.

### F7d (walk #18): "<Word> Inc" and a final organisation word

Tree `cm041/assistant_api`: `_ORG_NAME_RE` gains `inc` as a legal form (a two-word "<Word> Inc" is an organisation, shared with the judge), and `_ORG_FINAL_WORD_RE` (bank, banking, team, alumni after at least two other words; a two-word "<given> Bank" stays a person) is applied in `_is_non_human_person` for uncarded records and for org cards. The two older rules that exempted a two-word "inc" name (`_is_organisation_name`, `_is_business_shaped_name`) are restored to their original behaviour. The judge (`customer_read.py` `ORG_NAME`, `ORG_FINAL_WORD`) carries the same patterns; `tests/test_people_have_human_evidence.py` pins them equal (pattern and flags) and agrees on every fixture.

Tree `cm041/assistant_api`, F7d round 2: `_ORG_FINAL_WORD_RE` now covers every word `hub_screens.ORG_MARKERS` flags (final word after at least two other words), and `_ORG_INSTITUTION_OF_RE` ("University of X", "College of X", "Institute of X", "Academy of X") and `_ORG_THE_GROUP_RE` ("The ... Group" or "... Team") are added; all three are mirrored in `customer_read.py` and pinned equal by the parity test. A two-word "<given> <marker>" still stays.

## Browsing summaries ask for the chat context window (walk #19 Ollama starvation, part 3)

Tree `cm041/assistant_api`. A CM051-side graft, mirrored upstream as CM041 #214 (open). `browsing_enrich.py` `_num_ctx()` fell back to 8192 when `OSTLER_ENRICH_NUM_CTX` was unset or empty; it now falls back to a new module constant `CHAT_NUM_CTX = 32768`, the daemon's `OLLAMA_NUM_CTX`. An operator value still wins. The comment above `PROMPT_CHARS_VISIT` no longer claims an 8192 window. Why: summaries use the chat model, Ollama keys a loaded runner on (model, num_ctx), and a smaller window reloads the chat model on every switch (CM051 #2804, which makes `OSTLER_ENRICH_NUM_CTX` empty on every tier and so would have left this module at 8192).

### What a future sync must preserve

`CHAT_NUM_CTX` and the `_num_ctx` fallback to it. Guarded by `TestE_SummaryContextIsTheChatWindow` in `tests/test_browsing_enrich.py` (5 tests, 4 red on the old `_num_ctx`), run by `.github/workflows/browsing-summaries-and-save.yml`. Retire by landing CM041 #214 and re-pinning.

## hub_contract.yaml regenerated for the Doctor reminders turn-on route (CM051, 2026-10-11)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/hub_contract.yaml`
only. Generated, not hand-edited: `scripts/gen_hub_contract.py --gateway-src
<ostler-assistant main>` added one route, `doctor POST
/api/v1/reminders/turn-on` (source `vendor/doctor/agent/web_ui.py`), taking
the file from 260 to 261 routes. `--check` against assistant main (which
carries the `reminders_list` status field) reports current. The contract does
not track the `/api/status` body, so `reminders_list` does not appear in it.

## The People rules move to people_rules.py (CM051, 2026-10-12)

Tree `cm041/assistant_api`, files `vendor/cm041/assistant_api/ical-server.py`
and NEW `vendor/cm041/assistant_api/people_rules.py`.

- 41 module-level definitions (the seven People rules `_looks_like_bare_email_or_phone`,
  `_is_nameless_name`, `_is_role_address_name`, `_is_organisation_name`,
  `_is_automated_or_service_name`, `_is_service_mailbox_name`,
  `_is_non_human_person`, plus every regex, set and helper they reach) moved
  VERBATIM out of ical-server.py into the stdlib-only people_rules.py;
- ical-server.py imports them (`from people_rules import (...)`) after putting
  `<services>/shared` (installed) and its own directory (repo) on sys.path;
- why: cm048's reminders_push must apply the same rules from its own venv,
  which cannot import ical-server.py. One source, two importers.
- install.sh 3.10a lays people_rules.py into `${OSTLER_DIR}/services/shared/`
  and the ical-server block removes the bundled duplicate. The .app and
  tarball already bundle the whole `assistant_api/` directory, so no
  packaging list changes.

Behaviour pinned by a golden table generated from the PRE-move ical-server.py
(`tests/fixtures/people_rules_golden.json`, `tests/test_people_rules_is_stdlib_only.py`).
CM041 upstream needs the same split, or the next re-sync of this tree
reverts it: that is what this record is for.

## /people/context finds a person by a merged-away human name (CM051, 2026-10-14)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/ical-server.py`,
function `person_context`, and nothing else in the tree.

- v1.0.107 F&F blocker, measured on the Mini16 #27 box: a contact merge types
  the human-named nodes `pwg:RetiredPerson` + `pwg:mergedInto <survivor>`, and
  the live survivor can keep only a phone or email as `pwg:displayName`. The
  lookup matched `?person a pwg:Person ; pwg:displayName` only, so the
  assistant's `pwg_people` tool got `found: false` for that person's name.
- The name now matches on the survivor OR on any node merged into it along
  the whole `pwg:mergedInto+` chain (merges of merges exist; see
  `identity_resolver/retirement.py::resolve_to_live_person`), returning only a
  live, non-retired terminus. Rows are collapsed to one per survivor.
- When the survivor's own name is empty or only an identifier
  (`people_rules._looks_like_bare_email_or_phone`, reused, not a second
  detector), the matched human name becomes the entry `name`; `slug` and
  `wiki_url` stay keyed to the name on record so the link still resolves.
- NOT done here: renaming the survivor in the graph (v1.0.108).

Pinned by `tests/test_person_context_finds_merged_names.py` (real pyoxigraph
engine, cast names): 7 pass on the graft, 4 fail on the pre-graft
ical-server.py, and the two-hop test fails on a one-hop mutant. CM041 upstream
needs the same change, or the next re-sync of this tree reverts it.
Review round 1: the SPARQL LIMIT is 50 ROWS and the cap of 5 applies to
PEOPLE after the dedupe, so one survivor's merged-away names cannot crowd the
asked-for person out (`test_retired_names_do_not_crowd_out_the_target`: red
on the 5-row cap, green after).

## One merge-aware person resolver for every slug- and name-keyed read (CM051, 2026-10-14)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/ical-server.py`.

- New helpers beside `person_context`: `_LIVE_TERMINUS_SPARQL`,
  `_merge_aware_name_rows`, `_rank_name_rows`, `_resolve_person_by_slug`,
  `_resolve_person_by_exact_name`, `_merged_cluster`.
- Callers moved onto them: `person_context` (its UNION replaced by the shared fragment; the plain `a pwg:Person` arm also returned merged duplicates), `person_enrichment`, `person_timeline`,
  `api_people_forget` (now erases the survivor and every node merged into it,
  tombstones the whole cluster's identifiers, deletes Qdrant points for the
  cluster, and reports `nodes_erased`), `_resolve_person_uri_by_name`
  (memory/assert), `decisions_list` (about=slug matches decisions filed on
  any merged node), `_speaker_directory_rows`, and `people_birthdays` (one
  entry per live person URI instead of a dedupe by name; adds `person_uri`).
- Why: walk #27 (Mini16) has 1079 mergedInto subjects, 145 of them still
  typed `pwg:Person`; each of these reads could land on the dead duplicate,
  and birthdays listed 48 two-named people twice.
- No patch: same refusal as the entries above (the pin cannot be regenerated
  without folding in unrelated work). Upstream mirror owed in CM041.
- Test: `vendor/cm041/assistant_api/tests/test_person_reads_follow_merges.py`.
## Filter and group before the cap, never after it (CM051, 2026-10-14)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/ical-server.py`.

- `api_browsing_search`: reads every page of `safari_history` (only the
  fields the filter and the item need) before the keyword filter, instead of
  5 pages of 1000 in point-id order. `_BROWSING_SCAN_MAX_PAGES` (200) is a
  runaway guard; reaching it adds `truncated` and `scanned` to the response.
- `people_recent`: one row per attendee (`MAX(?date)` grouped by person,
  merged nodes excluded) with no row cap; the screens run over people and
  `limit` caps the people that pass. Was `LIMIT limit*3` over meeting x
  attendee rows.
- `people_stale`: pages every stale point (`_STALE_SCAN_MAX_PAGES`) instead
  of the first max(limit*5, limit+20) in id order; the recheck queries are
  batched by 500.
- `_timeline_conversations`: reads the whole `conversations` collection
  instead of stopping at limit*4 points.
- Why: walk #27, about 43% of 8714 browsing visits unfindable, and "who did I
  meet recently" returning one person in a busy week.
- No patch: same refusal as the entries above. Upstream mirror owed in CM041.
- Test: `vendor/cm041/assistant_api/tests/test_filter_before_limit.py`.

## The automatic conversation retry waits for a quiet machine (CM051, 2026-10-14, walk #27)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/ical-server.py`
(and its test `tests/test_failed_conversation_auto_retry.py`).
`scripts/regenerate_divergence_patch.sh cm041/assistant_api --write` with
`CM041=~/Developer/CM041-People-Graph` REFUSED (exit 1, PII-shaped content on
the patch, pattern `+1[[...`), so this edit is recorded here.

- NEW constant `CONVERSATION_RETRY_MAX_LOAD_PER_CORE = 0.75`, after
  `CONVERSATION_RETRY_TIMEOUT_SECONDS`;
- NEW `_conversation_retry_busy_reason()` before `_conversation_retry_sweep`:
  "processing" while any first dispatch is in `_CONVERSATIONS_IN_FLIGHT`,
  "load" when the 1-minute load average per core is over the constant;
- `_conversation_retry_sweep` gains a `busy` count and returns before
  selecting anything when the machine is busy, so no attempt and no sidecar
  is spent.

Why: walk #27, 29 conversations failed "Processing timed out (15 min limit)"
in one busy hour; a retry run in that hour joins the same model queue.
CM041 upstream needs the same change (CM041 owns the CM041 #203 retry it
extends), or the next re-sync of this tree reverts it.

## 2026-10-15 phone-only people are shown, provisional (fix/phone-only-people-shown)

`people_rules.py`:
- `_is_nameless_name` no longer hides a bare phone number (7+ digits). It now
  excludes only: empty, WhatsApp JID, short code (6 digits or fewer), and an
  alphanumeric sender ID (one upper-case token with a digit or separator).
  NEW `_is_short_code`, `_is_alphanumeric_sender_id`,
  `_is_provisional_phone_name`, `_is_bare_phone_shape`, `_digit_count`.
- `_is_non_human_person` returns None for a provisional phone name (the
  `no_letters` / `handle_no_channel` junk shapes used to drop it).

`ical-server.py`: People list and search rows carry `provisional_name: true`
when the name is the phone number.

Why: the owner's display-name ruling 2026-08-10 (tier 0 phone, tier 1 email, tier 2
human; shown provisional, never dropped). Studio #29 showed 42 of 51 stored
people; the 9 missing were phone-only. CM041 upstream and CM044
`compiler/nameless.py` (and CM031 `PersonNameFilter`) carry the same
predicate and need the same change, or the surfaces drift again.

## cm041/assistant_api: Forget says done only when both stores are purged (walk #28, sweep V17)

`vendor/cm041/assistant_api/ical-server.py`, `api_people_forget`:
- `forgotten:true` / 200 only when Oxigraph AND Qdrant were purged; otherwise
  503 with `stores_remaining` and `retry:true`. A Qdrant 404 (no `people`
  collection) counts as purged: nothing is held.
- the audit line behind "already forgotten" moved out of
  `_queue_wiki_recompile` (also called by memory/assert and the not-found
  branch) into `_record_forget_audit`, called only after a complete purge.
- an unreadable tombstone is named in `reason` via `forget_tombstone.problem()`.
- the recompile is queued only when the graph half went.
Guarded by `vendor/cm041/assistant_api/tests/test_forget_reports_only_what_it_erased.py`.
Upstream CM041 mirror OWED, or the next re-sync of this tree reverts it.
## A one-word name that is just the sender's domain is not a person (CM051, 2026-10-15, v1.0.107 walk #28)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/people_rules.py`.

- new `_domain_brand_names`, `_name_is_sender_domain`, `_name_parts_echo_address`;
- `_address_is_automated`: the brand-mailbox test also accepts the domain's affix and short-TLD spellings (local part "brightwell" at `brightwell-mail.example.com`);
- `_is_non_human_person`: for an UNCARDED record, a one-word name equal to the domain of one of its own email addresses is hidden (reason `name_is_sender_domain`, or `automated_address` when the address alone already says so), unless a given/family name exists that was not echoed from that address. A Contacts card still always wins.

WHY: the owner's console walk listed organisations as people ("Glimmer" writing from an "events" mailbox at `glimmer.example.com` is the invented shape). Shape rule, no company list; same as CM044 #344 and ostler_fda `organisation_reason`. CM041 upstream needs the same change, or the next re-sync of this tree reverts it. Guarded by `tests/test_organisation_senders_are_not_people.py` and the existing `tests/test_people_have_human_evidence.py` (20 passed).
## Reply debt: never the all-clear when the source is unreadable (CM051 #30, studio29), tree cm041/assistant_api

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/ical-server.py`,
`api_reply_debt` and the comment block above it. Recorded by hand for the same
reason as the sections above.

- the exception branch keeps a source's own `reason` code (and `detail`)
  instead of flattening everything to `reply_debt_failed: ...`;
- a degraded payload has its `brief_line` forced to `""`, so the all-clear copy
  can never ride on `degraded: true`;
- the comments no longer say this process reads chat.db; it reads the snapshot
  the signed iMessage feed writes.

WHY: the endpoint answered HTTP 200 "No replies owed - you're all caught up."
with `degraded: false` while it could not read Messages at all. Guarded by
`tests/test_reply_debt_never_opens_protected_data.py`. CM041 upstream needs the
same change, or the next re-sync reverts it.

---

## Brief calendar and mail read the local ingested stores (brief #29 empty sections)

`vendor/cm041/assistant_api/ical-server.py`. `/calendar` and `/calendar/today`
(`build_calendar_response`) read `~/.ostler/imports/fda/calendar_events.json`
first; iCloud CalDAV and Google are optional extras. `/api/v1/email/recent`
(`fetch_recent_emails`) reads `apple_mail.json` from the same directory: `count`
is mail RECEIVED in the window, `unread_total` is the measured unread figure,
and the old gws Gmail path survives only as `_fetch_recent_emails_gws`, used
when the local file is absent. A failed read returns 503 `degraded`, never
200 with an empty list. Customer installs have no CalDAV pairing and no gws
credential, so the old paths always answered empty.

### What a future sync must preserve

The local-first order and the 503 on failure. Guarded by
`vendor/cm041/assistant_api/tests/test_brief_reads_local_stores.py`. Retire by
upstreaming to CM041 and re-pinning.
## assert-spool sweep: one bad row no longer aborts the pass (walk #29 F1)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/ical-server.py` (the Doctor half is recorded in `WRITER_READER_MISMATCHES.UNRECORDED.md`, tree `doctor`).

`_assert_spool_sweep` in `assistant_api/ical-server.py` now wraps each row. A
data-shaped error (ValueError, TypeError, KeyError, AttributeError,
UnicodeError) counts an attempt against that row and moves it to state
`quarantined` after `OSTLER_ASSERT_SPOOL_MAX_ATTEMPTS` (5), keeping it, with a
reason of exception type and file:line only. Outage-shaped errors count against
nobody. `assert_spool_status.json` gains `quarantined`; the Doctor
(`diagnostic_rules.check_parked_facts`) shows it. WHY: an unparseable
`asserted_at` raised out of the loop every 20 s, 1,032+ times, and starved the
rows behind it. Guarded by `tests/test_spool_sweep_quarantines_a_bad_row.py`.
CM041 and Doctor upstream need the same change, or the next re-sync reverts it.
## optional pagination on /api/v1/preferences and /api/v1/people (walk #29)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/ical-server.py`.

`ical-server.py` gains `_paginate` and optional `limit`, `cursor` (opaque; `start`
for page one) and `fields` on both list routes (`/api/v1/people` is aliased to
`/people`, one handler). With none of the new parameters, and `limit` alone on
preferences, the response is byte-identical to before. WHY: preferences answered
55 MB (97,173 items), people 2 MB. Guarded by
`tests/test_api_list_pagination_is_additive.py` (goldens captured from the
pre-change server). CM041 upstream needs the same change or a re-sync reverts it.
## 2026-10-15 sender IDs are decided by HANDLE, not display name (fix/phone-only-people-shown)

`people_rules.py`: `_is_alphanumeric_sender_id(name)` (the all-caps-name rule,
which hid a real uncarded "JOHN" and "R2D2") is REPLACED by
`_is_sender_id_handle` / `_all_handles_are_sender_ids`; `_is_nameless_name`
takes `handles=`. A person is hidden only when uncarded AND every handle is an
alphanumeric sender ID or a short code (6 digits or fewer); no handles is no
evidence (shown). `ical-server.py`: people_search, people_list and
people_stale pass phones + emails (+ identifier-table handles in the list).
Golden: `tests/fixtures/people_rules_golden.json` (`by_handle`). CM041 upstream
and CM044 `compiler/nameless.py` need the same change.
## 2026-10-15 iOS Quick Note feeds the Save-to-Knowledge drain (fix/quick-note-into-knowledge-drain)

`ical-server.py`: `api_ingest_ios` now calls new `_ingest_quick_notes`, which
queues each `quick_note` point on the existing EnrichQueue (KIND_KNOWLEDGE);
malformed points go to `INGEST_DIR/quarantine/` with a reason; level is
max(declared, 2), L3 or unreadable is withheld (never queued). `_enrich_summarise`
/ `_enrich_store` branch on `source_kind == ios_quick_note` (no model; source
and notebook set). `browsing_enrich.py`: `build_knowledge_point` takes optional
`source`/`notebook`; `parse_level`; quick-note constants; an empty summary no
longer renders an empty section. Guarded by
`tests/test_quick_note_reaches_knowledge_store.py`. CM041 upstream needs the same.

## 2026-10-15 EnrichQueue retries through a store outage instead of dropping (fix/quick-note-into-knowledge-drain)

`browsing_enrich.py` `EnrichQueue`: the job file is removed only after `store`
succeeds. A store failure while `store_up()` is False keeps the file and backs
off (30 s doubling, cap 900 s, `next_retry_at`/`outage_retries` in the file,
so a restart resumes it) and counts against nobody; with the store up it counts
`store_attempts` and quarantines at 3 to `<spool>/quarantine/` with a reason.
Knowledge jobs no longer age out. `ical-server.py` `_knowledge_store_up` calls
`ostler_fda.sink_health.stores_answer` (the `--probe-ports` predicate), falling
back to a Qdrant reachability check. Guarded by
`tests/test_enrichqueue_retries_not_drops.py`. CM041 upstream needs the same.

Tree `vendor/cm041/assistant_api` (quick-note and enrich-queue PR), every file
touched: `vendor/cm041/assistant_api/ical-server.py` (quick-note routing in
`api_ingest_ios`, `_knowledge_store_up`, quick-note branches in
`_enrich_summarise`/`_enrich_store`), `vendor/cm041/assistant_api/browsing_enrich.py`
(`EnrichQueue` retry/quarantine, `parse_level`, optional `source`/`notebook`),
and `vendor/cm041/assistant_api/hub_contract.yaml` (GENERATED by
`scripts/gen_hub_contract.py`: the ingest_ios 200 response gains `quick_notes`).
Regenerate the contract after any sync; the two code files need the CM041
upstream change or a re-sync reverts them.

## 2026-10-17 v1.0.108 batch 2: do-not-suggest (deceased) excludes a person from every proactive surface (CM041 #216, 8aca5ccc)

Tree: `cm041/assistant_api`. Pin HELD; 8aca5ccc added to `hold_ack_shas` (grafted, pin held).

- `vendor/cm041/assistant_api/ical-server.py`: all 9 hunks of upstream e1107d6c..8aca5ccc for this file. These are `_identifiers_shared_with_other_than`, `_is_fixed_line`, `api_people_suppress_suggestions`, `_suppressed_identity_index`, the fail-closed reads in `people_stale`, `people_recent` and `people_birthdays`, and the `POST /api/v1/people/{slug}/suppress-suggestions` route.
- Method: patch(1) failed 2 of 9 hunks against this tree, so each hunk's added lines were inserted at an explicit, uniquely matched anchor. Measured: the sorted multiset of changed lines equals upstream's (320 insertions, 0 deletions).
- No real name or number is in the vendored code. The upstream test names a real person and carries two numbers; the CM051 port does not.
- Proof: `tests/test_cm041_deceased_excluded_from_proactive_surfaces.py` (18). Scenarios: a deceased person is excluded from reconnect, follow-up and birthdays; a living relative sharing the family landline and family email stays visible; a new node minted after suppression stays excluded; a merge survivor stays excluded. Also covered: the endpoint record and clear, and fixed-line classification. 17 of 18 fail on the pre-graft file.
- Retire: re-pin `cm041/assistant_api` past 8aca5ccc.

## hub_contract.yaml regenerated for the Doctor-native suppress-suggestions route (CM051, 2026-10-17)

Tree `cm041/assistant_api`, file `vendor/cm041/assistant_api/hub_contract.yaml`
only. Generated, not hand-edited: `scripts/gen_hub_contract.py --gateway-src
<ostler-assistant main>` added one route, `doctor POST
/api/v1/people/{slug}/suppress-suggestions` (source `vendor/doctor/agent/web_ui.py`,
`auth: none`), taking the file from 263 to 264 routes. `--check` against
assistant main reports current. This is the loopback half of CM041 #216 (the
8aca5ccc graft above): the ical handler `api_people_suppress_suggestions`
already shipped on :8090, but the wiki "Stop suggesting" button is an unpaired
browser that cannot use the paired-bearer `DOCTOR_PROXY_PATHS` proxy, so the
Doctor now serves it as a NATIVE unauthenticated route (same trust model as
`/api/v1/wiki/correct`) that forwards to the ical endpoint with the service
token. The new route is recorded against the `doctor` tree in
`WRITER_READER_MISMATCHES.UNRECORDED.md`; no `ical-server.py` change here.
Regenerate the contract after any sync.

## Decisions tool reads the wiki Decisions store (CM051 v1.0.108, wow gate item 2)

Tree `cm041/assistant_api`, same file. Matches CM041 #211, pre-merge head
`8bb544210dcb4857da304326bb75c0affa945c07` (acked in `hold_ack_shas`; swap for
the squash sha on merge). The ical-server.py hunks applied unchanged.

`decisions_list` (GET /api/v1/decisions, what the assistant's `pwg_decisions`
tool calls) read only Oxigraph `pwg:Decision` nodes, while the wiki Decisions
page reads the Qdrant `conversations` collection (`type == "decision"`). Added
`_decision_facts_from_conversations` and a merge into `decisions_list`:
conversations rows are listed, graph rows kept, duplicates collapsed on summary,
L3 withheld, an unreadable store reported as `conversations_unreadable`, and a
down graph no longer blanks the answer when conversations can speak.

### What a future sync must preserve

`_decision_facts_from_conversations` and the two edits in `decisions_list`.
Guarded by `vendor/cm041/assistant_api/tests/test_decisions_one_source_of_truth.py`
(3 of 6 arms fail against main's ical-server). Retire by re-pinning.

## coach_recent tolerates an uninitialised coach db (CM051, 2026-10-18, walk #31)

Tree `cm041/assistant_api`. Files: `vendor/cm041/assistant_api/ical-server.py`,
function `coach_recent` only, and its test
`vendor/cm041/assistant_api/tests/test_coach_reader_matches_writer.py`,
`test_zero_byte_decoy_never_masks_the_real_db` only.

Walk #31 (v1.0.108): a 0-byte file at the writer's path turned
`GET /api/v1/coach/recent` into a 500 ("no such table: observations"), and
context-refresh then exited 3 on every tick. The graft returns a DECLARED
empty, HTTP 200, for two more states beside the existing `db_state: "absent"`:
a 0-byte file (`db_state: "empty"`) and a keyed db with no observations table
(`db_state: "no_table"`). Every other read failure (wrong key, corruption,
missing key against an encrypted file) still raises `CoachDbError` and 500s.
The decoy test now asserts the declared `db_state` rather than a raise; the
path-drift it was written for stays held by `test_reader_path_equals_writer_path`.

- Proof: `tests/test_install_creates_the_coach_db_keyed.py` drives the real
  ical-server; 3 of its reader cases fail on the pre-graft file with 500.
- Owed upstream to CM041 so the two converge. Retire on a re-pin that carries it.

## A stale local store says so, and one event is one row (CM051, 2026-10-19, the Mini16 morning brief)

Tree `cm041/assistant_api`. NEW CM051-side behaviour in `ical-server.py`; CM041 main has no local-store calendar path to carry it. `build_calendar_response` and `fetch_recent_emails` already reported `local_store_age_seconds` and nothing acted on it: on 2026-10-19 the Hub served a 45-hour-old calendar (163617s) as a 200 with `degraded` unset, and the brief presented it as today's. Both now mark the body `degraded: true` and `stale: true`, with a one-line reason in `errors`, once the store is older than three writer intervals (`local_store_stale_after_s()`, three times `OSTLER_FDA_RERUN_INTERVAL_S`, default 3 hours). The events are still served; the reader decides. Dedup moved from the `(summary, start)` set to `collapse_duplicate_events`, which also folds two rows with the same start, end and calendar whose titles are two spellings of one event (a shared 4+ character token carrying a digit, or the shorter title's significant words all in the longer), keeping the longer title: one flight with two titles reached the brief as "a related event at the same time".

### What a future sync must preserve

`_writer_interval_s`, `local_store_stale_after_s`, `_stale_detail`, `_same_calendar_event`, `collapse_duplicate_events`, their use in `build_calendar_response` and `fetch_recent_emails`. Guarded by `vendor/cm041/assistant_api/tests/test_brief_reads_local_stores.py` (five tests under "Staleness" and "Duplicates"; four fail against the pre-change server, the fresh-store one is the negative control). Retire by landing the local-store path in CM041 (`CM041 #220` covers the dedup) and re-pinning.

## 2026-10-19 v1.0.111: conversation/process takes CM052's shape; privacy_level proven intact (CM041 #221, 2615d915)

Tree: `cm041/assistant_api`. Pin HELD; 2615d915 added to `hold_ack_shas` (grafted, pin held).

- `vendor/cm041/assistant_api/ical-server.py`: both hunks of upstream 2615d915 for this file. `_participant_slug_label` (CM052 sends participants as dicts; `str.replace` on a dict was a 500, so no CM052 conversation with participants reached CM048), and `api_conversation_process` keeping a producer's stable `conversation_id` (a changed re-post updates the bundle instead of writing a second one beside it).
- Method: patch(1) at fuzz 0 failed the second hunk on line offset only, so both were applied by exact string replacement. Measured: the sorted multiset of changed lines equals upstream #221's (31 lines).
- Recorded HERE, not in the patch: `regenerate_divergence_patch.sh --write` refuses this tree because upstream still carries a phone-shaped value the vendored copy has scrubbed (minus side). Recording the patch would publish it.
- Proof: `tests/test_cm041_conversation_process_privacy_passthrough_vendored.py` (6), ported from #221's own test with three named vendored differences (the subscription gate, the `pwg-convo --help` probe, the `PWG_CONVO_BIN` argv) and the CM051 synthetic cast. 6 pass on the graft; 5 of 6 fail on the pre-graft vendor.
- Retire: re-pin `cm041/assistant_api` past 2615d915.

## 2026-10-19 v1.0.112: conversation routes refuse path traversal (CM041 #225, e2dffc09)

Tree: `cm041/assistant_api`. Pin HELD; e2dffc09 added to `hold_ack_shas` (grafted, pin held).

- `vendor/cm041/assistant_api/ical-server.py`: all eight upstream hunks of e2dffc09 for this file: `_id_token`, `_SAFE_CONVERSATION_ID_RE`, `_valid_conversation_id`, the stricter `_safe_conversation_dir` (single segment, no symlink, not the root), its use in `_conversation_process_background`, `_resolve_fallback_conversation_id` and `api_conversation_status`, and the 400 on an invalid id in `api_conversation_process`.
- Method: patch(1) at fuzz 0 failed 2 of 8 hunks on layout (the vendored file orders these functions differently), so all were applied by exact string replacement, each asserted to occur once. Diffstat +54/-14, equal to upstream's for this file.
- Recorded HERE, not in the patch, for the same reason as the #221 entry above: `regenerate_divergence_patch.sh --write` refuses this tree on an upstream phone-shaped value.
- Proof: `tests/test_cm041_conversation_path_safety_vendored.py` (16 tests; 34 failures on the pre-graft file, 0 after) and `tests/test_cm041_conversation_path_safety_mutants_vendored.py` (8 of 8 mutants killed, unmutated control green). Ported from #225's tests with three vendored differences: an ostler_security stub when the package is absent, the Pro subscription gate held open, and the pwg-convo `--help` probe answered as installed. Wired in walk6-people-list-correctness-guard.yml.
- Retire: re-pin `cm041/assistant_api` past e2dffc09.

## 2026-10-23 118: hub_contract.yaml carries the four under-18 Doctor proxy rows

Tree: `cm041/assistant_api`. Pin HELD. No `ical-server.py` change in this entry (the under-18 routes graft is a separate PR).

- `vendor/cm041/assistant_api/hub_contract.yaml`: GENERATED, not hand-edited. `scripts/gen_hub_contract.py --gateway-src <ostler-assistant @ hub-v0.5.23>` adds four Doctor rows because install.sh DOCTOR_PROXY_PATHS gained `/api/v1/minors`, `/api/v1/minors/suggestions`, `/api/v1/people/{slug}/minor` and `/api/v1/people/{slug}/minor-suggestion/dismiss`. They are marked `upstream_missing: true`, which is the truth until the graft lands.
- Proof: `python3 scripts/gen_hub_contract.py --gateway-src <hub-v0.5.23> --check` reports current (284 routes).
- Retire: the graft PR regenerates this file again with the ical routes present.

## 2026-10-23 118: the under-18 setter, suggestion and dismissal routes (CM041 #236)

Tree: `cm041/assistant_api`. Pin HELD. Source: CM041 #236 head 6249d1fe5ccea7d44deabfbca19c4bcc21ffe256.

- `ical-server.py`: `_personal_identifiers_for` factored out of `api_people_suppress_suggestions`; the minors block (`MinorsRegistryUnreadable` through `api_minors_dismiss`, placed after `api_people_forget` so the forget tests that slice from `_forget_audit_has` do not pick it up); GET `/api/v1/minors` and `/api/v1/minors/suggestions`; POST `/api/v1/people/{slug}/minor` and `.../minor-suggestion/dismiss`. Applied with patch(1) at fuzz 0, 0 rejected hunks. `API.md` likewise.
- `tests/test_minors_setter.py` copied verbatim (27 tests). It needs the real `ostler_security`, so the workflow installs `./vendor/ostler_security` first.
- `hub_contract.yaml` regenerated against hub-v0.5.23; the four Doctor rows now resolve to `ical` rows instead of `upstream_missing`.
- Proof: 27 passed in a clean venv with only pytest, httpx, fastapi, rapidfuzz and `./vendor/ostler_security` installed. Wired in minors-registry-row.yml.
- Retire: re-pin `cm041/assistant_api` past the CM041 #236 squash.
## 2026-10-22: re-vendor to CM041 main 07a22b4c (pin 6c2912fe -> 07a22b4c)

Measured per upstream commit: every commit in 6c2912fe..07a22b4c except three
was already grafted into ical-server.py. The three were 3-way cherry-picked onto
the vendored file:
- #215 (07a22b4c) GET /api/v1/preferences/derived, plus derived_preferences.py
  and contract/derived_preferences_response.example.json (byte-identical to
  upstream). hub_contract.yaml regenerated (265 routes). Supersedes CM051 #2956's
  vendoring of the same route.
- #232 (e33abeb) per-row privacy_level on /api/v1/commitments, applied to the
  vendored allow-list scope (no read_across_graphs; see
  tests/test_no_vendored_caller_of_read_across_graphs.py).
- #231 (42d7310) the meeting brief reads the calendar in-process. CM051 ADAPTS
  it: upstream's calendar_payload (iCloud script plus Google only) is NOT taken;
  `_calendar_events_in_process` reads build_calendar_response (local store
  first) and RAISES on a non-200, so /meeting/upcoming says degraded instead of
  an empty 200.

KEPT: everything recorded above in this file. browsing_enrich.py is the vendored
copy unchanged. API.md keeps the vendored text (it drops upstream's
/meeting/upcoming example section).

WHY THE PATCH IS NOT REGENERATED: regenerate_divergence_patch.sh refuses (a
US-format example number in the API.md section the vendored copy drops would
land on the MINUS side). The checked-in patch is stale against the new pin;
the content gate reads RED for this tree, as on main before this change.

Guarded by tests/test_vendored_cm041_revendor_07a22b4c_routes.py (5 pass here,
5 fail on the pre-re-vendor tree).

## 2026-10-23: round 2, pin 07a22b4c -> f2ef7891 (CM041 #233, #234, #235)

All three commits touch only assistant_api. derived_preferences.py is byte-identical
to upstream at f2ef7891 (#235: L3 and unparseable levels never served, privacy_level emitted) (it was byte-identical at 07a22b4c too). ical-server.py
takes #234 (the ?tier= parameter, 400 on an unknown tier, tier passed to the
builder) by 3-way merge, clean, 14 of 14 added lines present. hub_contract.yaml
regenerated. No new divergence. Guarded by
tests/test_vendored_cm041_revendor_07a22b4c_routes.py (4 tier/round-robin
arms red on the 07a22b4c tree) and, for #225 already grafted in v1.0.112,
tests/test_vendored_conversation_routes_refuse_path_traversal.py.

## 2026-10-23 P13: a short code is up to 8 digits with no country code (cm041/assistant_api people_rules.py)

Tree `cm041/assistant_api`, file `people_rules.py` (CM051-only, see the 2026-10-12
move above; no upstream copy). v1.0.117 walk: a 7-digit SMS short code was
listed as a person. `_is_short_code` / `_is_sender_id_handle` treated only 6
digits or fewer as a short code. Now `_is_short_code_shape`: 6 or fewer whatever
the punctuation, or 7 to 8 with no leading "+"; `_is_provisional_phone_name`
excludes that shape. Same rule as CM044 `compiler/nameless.py` and CM031
`PersonNameFilter` (their P13 PRs). `tests/fixtures/people_rules_golden.json`:
11 rows flipped, every one a 7-digit no-"+" value (`(555) 0100`, `1234567`),
measured by recomputing the table and checking each delta's input. Pinned by
`tests/test_people_rules_short_codes_up_to_8_digits.py`.

## 2026-10-23: vendored test_people_list_endpoint.py agrees with P13 (people-list-correctness)

Tree `cm041/assistant_api`, file `tests/test_people_list_endpoint.py`. After the
re-vendor met main's P13 rule (CM051 #3143, `people_rules.py`: a 7 to 8 digit
sender with no leading "+" is a short code), the upstream test still asserted
the 7-digit sender 4477009 appears in `names` (line 337), so people-list-correctness
failed on Python 3.11, 3.12 and 3.13. The rule is unchanged; the test now asserts
that sender is EXCLUDED (`assertNotIn`) and its docstring states the P13 shape.
57 tests pass in the file. UPSTREAM OWES THE SAME TEST FIX in CM041, otherwise the
next re-vendor brings the clash back. Retire: when CM041 carries the P13 rule and
this assertion, and the re-vendor makes the file byte-identical.

## 2026-10-24: strip tracking params at the extension POST and Save to Knowledge (CM051 #3043; upstream CM041 #227, OPEN)

Tree `cm041/assistant_api`. Pin NOT moved. Grafted ahead of the upstream merge.
Upstream head at graft: CM041 #227 b1374d25.

- `url_clean.py`: NEW file, byte-identical to `assistant_api/url_clean.py` at b1374d25
  (diff -q against the upstream blob: identical, 106 lines) and to
  `vendor/ostler_fda/url_clean.py` (parity checked by `tests/test_url_clean.py`).
- `ical-server.py`: new helper `_strip_tracking_url(url)` (imports `url_clean` from the
  file's own directory), and `api_safari_ingest` and `api_safari_save` wrap the
  posted url in it before it is stored or keyed. Two call sites, one helper.
- `tests/test_url_clean_ingest.py`: NEW, drives both handlers.
- Proof: `vendor/cm041/assistant_api/tests/test_url_clean_ingest.py` (4), wired in
  `url-clean.yml`.
- Retire: when CM041 #227 merges, re-pin past it.

## 2026-10-25: owner name re-worded to a role in one comment (CM051 #3154)

Tree `cm041/assistant_api`. Pin NOT moved. Comment-only, no behaviour change.

- `ical-server.py`, the section comment above the under-18 registry (about line 3746):
  "(Andy 2026-10-19, 118)" is now "(the owner 2026-10-19, 118)". One line. The merge of
  main into #3154 carried the re-word; this entry records it so the divergence gate
  sees it described.
- Retire: when CM041 carries the same re-word and a re-vendor makes the file
  byte-identical.

## 2026-10-28: person_enrichment and the person timeline withhold L3 meetings (upstream CM041 #240 fe3290d7, MERGED; re-vendor for 119)

Tree `cm041/assistant_api`. Pin NOT moved (688463bb). A mechanical re-vendor is refused by
`sync_vendor.sh` (the vendored tree is ahead of upstream, v1018-D684), so the one upstream
change was grafted.

- `ical-server.py`: the `git diff 688463bb fe3290d7 -- assistant_api/ical-server.py` hunks, applied
  with `git apply` and no conflict (34 added, 6 removed). Meetings served by person_enrichment
  and the person timeline use the stricter of meeting and person level, withhold L3 and any
  unparseable level, carry `privacy_level`, and the limit applies to visible rows.
- `tests/test_meeting_routes_privacy.py`: ported from upstream with one named difference, SLUG is
  `jane-doe` because the vendored `tests/test_person_context_meetings_privacy.py` helper uses
  a different synthetic person name from upstream. The other two upstream test edits
  (`test_person_enrichment_endpoint.py`, `test_person_timeline_endpoint.py`) are not vendored.
- Proof: 8 pass on the graft, 8 fail on the pre-graft ical-server, 6 fail with the L3 filter
  mutated out (pyoxigraph/rdflib/cryptography venv, `PYTHONPATH=vendor`).
- Retire: re-pin past fe3290d7.
## 2026-10-24: I22, a past meeting keeps its time and the calendar's all-day flag (graft of CM041 #238)

Tree `cm041/assistant_api`. Location and shape only:

- `ical-server.py`: two new functions, `_graph_all_day` and `_timeline_row_time`, directly
  before `# Google Calendar via gws CLI`.
- `_timeline_from_graph`: the SELECT adds `(SAMPLE(?allDay) AS ?allDay)` and an OPTIONAL
  `pwg:meetingAllDay` clause. Each row gains `start` (the full `meetingDate`) and `all_day`.
- `api_timeline`: live-calendar items carry the parser's `all_day`. The entries loop takes
  `(timestamp, all_day)` from `_timeline_row_time(start or date, all_day)`, and the entry's
  `all_day` is that value. Before, it was a regex over the date already cut to 10 characters,
  so it was true for every graph meeting. The unused `raw_s` local is gone.
- New file `tests/test_timeline_keeps_meeting_time.py`, the same file as upstream #238.
  It is tree-agnostic, so it runs unchanged here.

The writer half is `vendor/ostler_fda/pwg_ingest.py` (see `ostler_fda.UNRECORDED.md`, same date).
Regeneration was not attempted: this tree's refusal is standing (sections above).
Retire when CM041 #238 merges and a re-vendor brings the tree byte-identical; its squash sha
then goes into hold_ack_shas.

## 2026-10-28 119: hub_contract.yaml regenerated against hub-v0.5.29

Tree: `cm041/assistant_api`. Pin HELD. No `ical-server.py` change in this entry.

- `vendor/cm041/assistant_api/hub_contract.yaml`: GENERATED, not hand-edited. `scripts/gen_hub_contract.py --gateway-src <ostler-assistant @ hub-v0.5.29 = 9c6c2b55>` re-derives the gateway rows for the re-pinned daemon (CM051 #3192; contract-is-current was RED against the new pin).
- Proof: `python3 scripts/gen_hub_contract.py --gateway-src <hub-v0.5.29> --check` reports current (279 routes).
- Retire: the next hub re-pin regenerates this file again.

## 2026-10-28 119: hub_contract.yaml checked against hub-v0.5.30, no regeneration needed

Tree: `cm041/assistant_api`. Pin HELD. No `ical-server.py` change in this entry.

- `vendor/cm041/assistant_api/hub_contract.yaml`: UNCHANGED by this re-pin. `scripts/gen_hub_contract.py --gateway-src <ostler-assistant @ hub-v0.5.30 = 610b0c5c> --check` reports current (279 routes): hub-v0.5.29..hub-v0.5.30 touches no gateway route (oa #642 security re-land, #643 version bump).
- Control: the same check against a copy of that source with one route path renamed reports STALE, rc 1.
- Retire: the next hub re-pin regenerates or re-checks this file again; the 0.5.29 entry above still describes the file's contents.

## 2026-10-29 NEW-119 row 2471a: /api/v1/preferences never returns an Art. 9 topic

Tree `cm041/assistant_api`. Pin HELD.

- `ical-server.py` `api_preferences`: after reading the CM059 interest-profile artefact, it drops any record whose `subject`, `name`, `label` or `title` falls in a GDPR Art. 9(1) class. It uses the same list the Front Page uses. If that list cannot load, the route returns an empty list with `degraded: true` and a reason, so it fails closed. The profile itself is unchanged; only the read-out withholds.
- NEW `sensitive_topics.py`: GENERATED by `scripts/gen_assistant_api_sensitive_topics.py` from `vendor/cm059_editor/compiler/sensitive_topics.py`. It is a fixed header plus the source bytes, never a second hand-written list. It is needed because the Assistant API installs as its own directory (`install.sh` copies `assistant_api/.` into `services/ical-server`) and cannot import the Editor at run time. Declared in `vendor/VENDOR_ONLY.tsv`.
- Proof: `tests/test_api_preferences_never_returns_a_special_category_topic.py` (wired in `memory-assert-answers-under-load.yml`). It drives the real server as a subprocess over a synthetic profile, FAILS on origin/main and passes here. It also runs the generator's `--check`, so a stale copy is RED.
- Upstream owed: CM041 `assistant_api/ical-server.py` needs the same filter and the list. Retire this section when a re-pin brings both in.

## 2026-10-30, v1.0.121: one definition of a person for counting

Tree: cm041/assistant_api (vendor/cm041/assistant_api). Location and shape only.

| file | change |
|---|---|
| `people_rules.py` | new `is_countable_person(display_name, given, family, emails, phones, has_card, merged)`: named (SHARED RULE B then `_is_nameless_name`) and not merged away. The block above it is the definition, and names both consumers. |
| `ical-server.py` | imports it; `_wiki_people_count()` (the Doctor's contacts count in `api_hydration_status`) scrolls the Qdrant `people` collection and counts the points that pass it, instead of returning the raw `points_count`. Qdrant only; it never reads the graph. |

Why: the walk probe people_count_agreement counts the graph with the same
definition; the raw Qdrant number counted points for unnamed or nameless
records, a designed difference graded as a disagreement. The probe's cap is
unchanged.

Guarded by `tests/test_people_count_one_definition.py` (wired in
`.github/workflows/people-have-human-evidence.yml`).

UPSTREAM ROW (owed to CM041): canonical CM041 has no `assistant_api/people_rules.py`
(vendor-only extraction), so there is nothing to port it to alone.

## 2026-10-30 v1.0.121 second batch: the commitments reader drops L3 todos

Tree `cm041/assistant_api`. Pin HELD.

- `ical-server.py` `commitments_list`: in the row loop, a row whose `plevel` resolves to L3 (tagged L3, or tagged but unparseable, which fails closed) is skipped. A row with no privacyLevel (legacy) is kept at the default level, as before. The comment block above the query, which claimed ZERO todos carry a privacyLevel, is rewritten: the writer tags every todo at `vendor/cm048_pipeline/src/ingest.py` (privacyLevel line of the todo block) and skips L3 conversations at its guards.
- Why: the brief is emailed, and L3 safety rested on the CM048 writer alone.
- Proof: `tests/cm048_vendored_sweep/test_l3_todo_readers_defence.py` mutates the three writer guards off in a private copy of the vendored pipeline, so an L3 todo reaches a real pyoxigraph store, and asserts `commitments_list` and the brief reader return the L1 control and the untagged legacy todo and not the L3 one. It FAILS on the base commit.
- Upstream owed: canonical CM041 `origin/main` `commitments_list` (assistant_api/ical-server.py:6346) has the same loop and the stale comment. No canonical PR now. Retire this section when a re-pin brings the filter in.

## 2026-10-31, v1.0.121 batch-2: slow-request log line (instrumentation only)

Tree: cm041/assistant_api (vendor/cm041/assistant_api). Location and shape only.

| file | change |
|---|---|
| `ical-server.py` | new helpers above `class Handler` (`_instrumented`, `_store_urlopen`, `_route_template`, an in-flight counter); `do_GET`, `do_POST`, `do_OPTIONS` carry `@_instrumented`; `Handler.send_response` records the status; 14 Qdrant/Oxigraph/embed `urllib.request.urlopen(` call sites became `_store_urlopen(` (identical behaviour, plus per-request timing). |

Why: pwg_people hit its 15s timeout to ical-server on 5 of 10 chat openings on
the trial walk and the access log is suppressed, so the cause was not
instrumented. A request over `OSTLER_ICAL_SLOW_REQUEST_S` (default 2.0) writes one
line to stdout (launchd: ical-server.log): route template, duration, in-flight
count at start and end, qdrant/oxigraph/embed seconds. Fast requests write
nothing. No query string, body or identifier is logged.

Guarded by `vendor/cm041/assistant_api/tests/test_ical_slow_request_log.py`
(wired in `.github/workflows/ical-slow-request-log.yml`).

UPSTREAM ROW (owed to CM041): the same instrumentation belongs in CM041
`assistant_api/ical-server.py`. Retire this section when a re-pin brings it in.

## 2026-11-02, v1.0.122 candidate (walk 121): service-name vocabulary gains verification and order

Tree: cm041/assistant_api (vendor/cm041/assistant_api). Location and shape only.

| file | change |
|---|---|
| `people_rules.py` | `_SERVICE_NAME_SUFFIX_WORDS` gains `verification`, `verify`, `order`, `orders` (one comment line plus one set line). |

Why: walk 121 `hub_screens_customer_read` found two uncarded People rows
("<App> Verification", "order review") that `_is_automated_or_service_name`
kept because the vocabulary lacked those words.

Guarded by `tests/test_verification_and_order_senders_are_not_people.py`
(wired in `.github/workflows/hub-screens-and-106c.yml`).

UPSTREAM: CM041 PR https://github.com/andygmassey/CM041-People-Graph/pull/241
makes the same change in `assistant_api/ical-server.py`, where canonical CM041
keeps the set (people_rules.py is a CM051 extraction and does not exist
upstream). Retire this section when a re-pin brings #241 in.

## 2026-11-03, v1.0.122 fix wave: derived dislikes ride alongside the capped list

Tree: cm041/assistant_api. File: `vendor/cm041/assistant_api/derived_preferences.py` only (whole-file copy of the CM041 PR branch; no `ical-server.py` change).

| symbol | change |
|---|---|
| `NEGATIVES_LIMIT` (new) | 100 |
| `DerivedGraphReader.get_derived_preferences` | new `negative_only` flag: adds `FILTER(?strength < 0)` and orders by `ASC(?strength * ?confidence)`; same privacy filters and row guard |
| `DerivedGraphReader.get_negative_preferences` (new) | negatives above `min_confidence`, any tier, bounded at 100, `exclude` drops keys already served |
| `_view_key` (new), `build_derived_preferences_response` | appends the negatives after the capped list, not counted against `limit`, no duplicates |

Why: on the v1.0.121 Mini16 walk a seeded dislike ranked 186th of 312 derived nodes, and the route cuts to `limit` after the category round-robin, so a `limit=8` consumer never saw it (probes `derived_preferences_dislike`, `dislike_respected_in_brief`).

Guarded by `tests/test_vendored_derived_negatives_survive_cap.py` (wired in `.github/workflows/derived-preferences.yml`).

UPSTREAM: CM041 PR https://github.com/andygmassey/CM041-People-Graph/pull/242, MERGED as aa11cba1 (upstream landing). Retire this section when a re-pin brings it in.

## 2026-11-03 v1.0.122 (fix122_l3out): the outbound employer path withholds L3 career facts

Tree `cm041/assistant_api`. Pin HELD.

- `ical-server.py` `_query_operator_career_facts(outbound=False)`: selects each fact's `pwg:privacyLevel` and the operator node's; with `outbound=True` drops rows `pwg_privacy.is_l3` hides (most-restrictive; nothing parseable is hidden, as in the brief's `_get_person_facts`). `_select_current_employer` and `_current_employer_safe` pass `outbound` through.
- `GET /api/v1/employer` (read by context-refresh `generate_pwg_context.py:885`) passes `outbound=True`. The Memory tab (`api_memory_list`) and `person_context` / `person_enrichment` / people-card overlays keep the default `False`: on-box Hub screens still show every level.
- Timeline: see the next section (closed in the same wave).
- Proof: `tests/test_vendored_employer_outbound_l3.py` (mutant with the filter off: 5 fail, 2 pass).
- UPSTREAM: CM041 #244 MERGED as 5b535c73 (upstream landing; vendored differs, see hold_ack)

## 2026-11-03 v1.0.122 (fix122_timeline): `/api/v1/timeline?outbound=1` withholds L3

Tree `cm041/assistant_api`. Pin HELD.

- `ical-server.py` `_timeline_from_graph(outbound=False)`, `_timeline_conversations(outbound=False)`, `api_timeline(outbound=False)`: with `outbound=True` each meeting's own `pwg:privacyLevel` and EACH attendee's are read (one SPARQL row per meeting, levels GROUP_CONCATed; an attendee with no level is carried as "unknown", not skipped) and `pwg_privacy.is_l3` hides it (most-restrictive; a missing meeting level inherits the attendee's, never L1; unparseable or nothing parseable is hidden; one L3 attendee hides the meeting). Conversation rows are tested on their payload level (untagged hidden). The live-calendar strip is omitted outbound (no level exists to clear it by).
- Route: `GET /api/v1/timeline?outbound=1` (also `true`/`yes`) sets it. No param = the on-box hub timeline, unchanged (every level). The flag is opt-in, so an on-box client is unaffected and an outbound consumer must ask.
- Consumer: `context-refresh/bin/generate_pwg_context.py` `_meetings_section` now requests `?days=7&outbound=1` (CM051-native, no CM041 counterpart).
- NOT covered: the digest's second source `_meeting_rows` reads `pwg:Meeting` directly and uses the digest's own `_is_withheld` (explicit L3 only; an untagged meeting is KEPT, and the attendee level is not read). Not changed here. Any other client of `/api/v1/timeline` (oa, Companion) that forwards it off the box must pass `outbound=1`: not audited.
- Proof: `tests/test_vendored_timeline_outbound_l3.py`, `tests/test_digest_timeline_outbound_l3.py` (digest text, real generator, real SPARQL engine), `tests/test_every_outbound_graph_reader_filters_l3.py` (`_timeline_from_graph` now OUTBOUND, KNOWN_GAP empty).
- UPSTREAM: CM041 #244 MERGED as 5b535c73 (upstream landing; vendored differs, see hold_ack)

## 2026-11-04 v1.0.123 (walk122 customer_read): a bare digit run over 15 digits is nameless

Tree `cm041/assistant_api`. Pin HELD. Regeneration REFUSED, measured
2026-11-04: `bash scripts/regenerate_divergence_patch.sh cm041/assistant_api --write`
printed "could not verify cm041/assistant_api: source repo not found ()" and
"CANNOT RUN -- source repo for cm041/assistant_api is not available".

- `people_rules.py`: new `_E164_MAX_DIGITS = 15` and `_is_overlong_digit_id(s)`
  after `_is_provisional_phone_name`; `_is_provisional_phone_name` now requires
  7 <= digits <= 15; `_is_nameless_name` gains rule 5 (an overlong digit id is
  nameless), between the short-code rule and the sender-id-handle rule.
- Why: walk v1.0.122 diag on Mini16, 1 of 8553 People rows named by an
  18-digit iMessage handle. `ical-server.py` `_displayable_phone` already rules
  that over 15 digits is never a phone, so the phone column dropped it while the
  name kept the same digits.
- Same rule in CM044 `compiler/nameless.py` (CM044 #416) so the wiki and Hub
  counts stay equal; iOS PersonNameFilter is a tracked follow-up.
- Proof: `tests/test_people_rules_overlong_digit_id.py`,
  `tests/test_nameless_filter_applies_to_the_hub_people_count.py` (18-digit case).
- Upstream: CM041 `assistant_api/people_rules.py`. Retire this section when a
  re-pin brings it in.

## 2026-11-04 v1.0.123 (walk123 privacy) and #2565 (timeline source): RECORDED IN THE PATCH

Both grafts (#3315 the gws consent gate, CM041 d962b74 held by hold_ack; #3316
the timeline `source` / `title_verbatim` keys) are now recorded in
`cm041_assistant_api.patch`, regenerated by the tool and self-verified: source
at the pin plus the patch rebuilds the vendored tree byte for byte. Their
hand-written sections here were cleared because the patch is the record.

## 2026-11-04: SUPERSEDED BY A REGENERATED PATCH (rows 2206, 2212)

The divergence described above is now RECORDED in this tree's
`divergence_patch`, written by `scripts/regenerate_divergence_patch.sh --write`
and self-verified: source at the pin plus the patch rebuilds the vendored tree
byte for byte. The tool could not do this before because it refused on any
source commit past the pin, hold_ack or not. This file stays as history; the
patch is the record.


## 2026-11-14: pwg-convo default resolves the owner-side link first, ical-server.py

`vendor/cm041/assistant_api/ical-server.py`: `_default_pwg_convo_bin()` replaces the bare default `PWG_CONVO_BIN = os.environ.get("PWG_CONVO_BIN", "/usr/local/bin/pwg-convo")`. Order: `PWG_CONVO_BIN` env, then `${OSTLER_DIR}/bin/pwg-convo` if it exists, then `/usr/local/bin/pwg-convo`.

Why: the GUI installer cannot write `/usr/local/bin` on a stock Mac, so it links pwg-convo into the owner's `${OSTLER_DIR}/bin` (install.sh `_ostler_link_cli`). The launchd plist for `com.ostler.ical-server` sets no `PWG_CONVO_BIN` (install.sh, the ical-server plist EnvironmentVariables block), so this default is what runs.

Tests: `tests/test_pwg_convo_bin_owner_side_first.py`. RED on origin/main: `AttributeError: no _default_pwg_convo_bin`. Mutant (owner-side branch removed) fails arm 1.
## Graft 2026-11-14: a slug shared by two people refuses; forget accepts person_uri

Source: CM041 `fix/slug-ambiguity-409` (commit `cab9d5e`, on top of CM041 main
`e6b5bce`). Archie's ruling on the wrong-person forget. Grafted by hand, not by
`sync_vendor.sh`: the tree is ahead of CM041 main in the forget and timeline
code, so a 3-way merge of the upstream delta from the pinned sha raised 16
conflicts, and a regeneration would delete the grafts above.

What changed in `vendor/cm041/assistant_api/ical-server.py`:

- `SlugAmbiguous`, `_ambiguous_slug_response`, `_resolve_person_by_uri`.
  `_resolve_person_by_slug` raises `SlugAmbiguous` when the slug names more
  than one live person (distinct person URIs in the merge-aware rows).
- `api_people_forget(slug, person_uri=None)`: a URI resolves exactly that
  person (404 with no write when it names nobody); a shared slug is a 409
  before any write. The route parses an optional JSON body with `person_uri`.
- `person_enrichment`, `person_timeline`: 409 on a shared slug.
- `api_people_suppress_suggestions`: 409 on a shared slug, before any write.

NOT grafted here: the other upstream CM041 `ical-server.py` commits since the
pin (`e6b5bce` #249, `d962b74` #245, `5b535c7` #244, `fe3290d` #240). They touch
the same timeline and brief readers this tree has diverged in. Those are a
separate graft with its own review.

Proof: `vendor/cm041/assistant_api/tests/test_slug_ambiguity_guard.py`, wired
in `.github/workflows/forget-tombstone.yml` with a collected-count floor of 14.
RED against the pre-graft vendored file: 10 failed, 4 passed (the controls).
GREEN with the graft: 14 passed.

Also edited: vendor/cm041/assistant_api/tests/test_lane11_routes.py, the forget stub takes person_uri (the route now passes it).

## Graft 2026-11-14 (batch B): identity is the mergedInto link; CM041 #249 grafted

Supersedes the name-count predicate in the section above. In this tree the live
terminus (`_merge_aware_name_rows`) already is the identity: two unlinked nodes
with one display name are two termini and refuse with 409; nodes the resolver
linked by `pwg:mergedInto` collapse to one terminus and forget by slug erases
the whole cluster. Forget by `person_uri` erases only the named node, which may
be a merged-in fragment. The suppression writer uses the live termini too.

CM041 #249 (`e6b5bce7`, Unicode-aware org key): `_norm_org` and `_orgs_differ`
grafted into `ical-server.py`, with `tests/test_employer_org_nonlatin.py`
(14 pass; 12 fail on the pre-graft file). `tests/test_current_employer.py` is
NOT vendored: 3 of its tests fail on the pre-graft tree too (a pre-existing
divergence in the operator-override code), so vendoring it would turn CI red
for reasons this change did not cause.

## Graft 2026-11-14 (batch B): CM041 #251 Photos timeline rows

`_timeline_photos` added before `api_timeline`; `api_timeline` merges its rows
and tags `photos_error`; the entries serializer carries `photos` through, skips
`photos_error`, and says All day with the photo day's date. Provenance fields
(`source`, `title_verbatim`) stay on every entry in this tree, so the contract
test compares the customer fields only. Test: `tests/test_timeline_photos.py`
(11 pass; 10 fail on the pre-graft server), wired in timeline-dates-with-offset.yml.

## Graft 2026-11-16: 133 outbound privacy rule and #275 verdict, cm041/assistant_api

Tree: cm041/assistant_api, plus `vendor/cm041/pwg_privacy.py` (the same tree
manifest entry). Upstream: andygmassey/CM041-People-Graph#278, head f473c9f
(= #275 merged, plus the 133 commit). Archie's decision (2026-11-16): NO re-pin
for 133. The #275 verdict hunk is GRAFTED in, the way CM051 #3554 grafted CM041
#273. A re-pin of vendor/cm041 to upstream main is a 134 task, see the BACKLOG
row `vendor-cm041-repin-is-134-not-before-apple-health-gate`, and must not
happen while the Apple Health gate is open.

REGENERATION REFUSED, measured 2026-11-16:
`CM041=<CM041 checkout> scripts/regenerate_divergence_patch.sh cm041/assistant_api`
returned rc=1: source advanced past pin 688463bb, unshipped commits a1a1252 (#228)
and 5e205a8 (#273) touch this tree. So cm041_assistant_api.patch is NOT
regenerated. This record is the divergence of record.

## Byte-compare against upstream #278 (f473c9f), measured 2026-11-16

Method: for each function, take the upstream text and the vendored text, and
compare the +/- lines of a unified diff (n=0). Scratch script, not committed.

| function | differing +/- lines | what they are |
|---|---|---|
| `_new_withheld`, `_count_withheld`, `_withheld_view` | 0 | identical (#275 graft) |
| `_outbound_level_ok`, `_fact_outbound_ok` | 0 | identical (133) |
| `people_search` | 24 | the 133 lines are identical. The 24 are PIN TEXT outside the 133 hunks: `_store_urlopen` vs `urllib.request.urlopen`, the `_is_nameless_name` / SHARED RULE B block, and the surrounding comments. The pin predates both. |
| `commitments_list` | 4 | see the list below |
| `api_reply_debt` | 25 | the 133 gate is identical. The 25 are PIN TEXT: the failure-reason comments and the `reason = getattr(exc, "reason", None)` path, which the pin lacks. |
| `derived_preferences.py` (whole file) | 0 | identical to upstream #278 |
| `cm041/pwg_privacy` (`pwg_privacy.py`, whole file, its own manifest tree) | 0 | identical to upstream #278 (the #275 `provenance_verdict` graft). Its pin is f2ef7891, so this is a graft, recorded here via the tree's `unrecorded_divergence` pointer. |

`commitments_list`, the 4 differing lines, and why each one exists:

1. `- + _read_across_graphs(` (upstream) against `+ (` (vendored). PIN TEXT.
   The pin has no `read_across_graphs` import, so the named-graph UNION
   builder is not vendored. Not grafted here.
2. `+ # Same contract as /api/v1/suggestions above, and the same measurement:`
3. `+ # untagged means L3 means dropped, so this payload declares its level.`
   These two comment lines are PIN TEXT in the return block. They describe the
   pre-#275 contract, which no longer holds. Left in place, not grafted, and
   flagged as stale. Deleting them is a comment-only follow-up.

The #275 TODOS comment block (50 lines at the pin) was REPLACED by the upstream
3-line "Privacy:" comment. That replacement is part of the verdict hunk, so it
is NOT a difference.

Ordering: the 133 gate sits AFTER the #275 verdict in both files, and counts
its rows under `withheld["unknown"]` (the same as upstream #278).

Summary of the non-133 differences, so no reader has to guess: people_search
24 lines, api_reply_debt 25 lines, commitments_list 4 lines. All are pin text,
none are 133 lines, and none are in the #275 verdict hunk except the 2 stale
comment lines in item 2 and 3 above.

## Exact vendored hunks (git diff origin/main, 3 files, 318 lines)

```diff
diff --git a/vendor/cm041/assistant_api/derived_preferences.py b/vendor/cm041/assistant_api/derived_preferences.py
index 624eca70..ed3f524d 100644
--- a/vendor/cm041/assistant_api/derived_preferences.py
+++ b/vendor/cm041/assistant_api/derived_preferences.py
@@ -32,11 +32,14 @@ CONTRACT_VERSION = "derived-preferences.v1"
 # --- Namespaces + graph (mirrors CM019 derive/model.py, Chunk 1) ------------
 PWG_NS = "https://schema.ostler.ai/ontology#"
 ENRICH_NS = "https://schema.ostler.ai/enrichment/ontology#"
-# The levels a derived node may carry and still be served. L3 is never served and
-# neither is a level that is present but not one of these (pwg_privacy doctrine:
-# an unparseable level fails closed). A node with NO level is served: it is
-# behavioural evidence, or a graph written before CM019 #423.
-SERVED_PRIVACY_LEVELS = ("L0", "L1", "L2")
+# The levels a derived node may carry and still be served OUTBOUND (this route
+# feeds the assistant's channel replies and briefs). Under the 133 outbound
+# rule only L1 and L2 pass. L0 is owner-private on the PWG scale and is
+# withheld, as is L3, and so is a level that is present but not one of these
+# (pwg_privacy doctrine: an unparseable level fails closed). A node with NO
+# level is served: it is behavioural evidence, or a graph written before
+# CM019 #423.
+SERVED_PRIVACY_LEVELS = ("L1", "L2")
 # A stated dislike is rare and decisive ("never serve me coriander"), but the
 # round-robin cap ranks it by confidence among hundreds of likes. Negatives are
 # therefore read in their own pass, bounded here and NOT counted against `limit`.
diff --git a/vendor/cm041/assistant_api/ical-server.py b/vendor/cm041/assistant_api/ical-server.py
index ee99f833..1d5b3e11 100644
--- a/vendor/cm041/assistant_api/ical-server.py
+++ b/vendor/cm041/assistant_api/ical-server.py
@@ -2290,6 +2290,35 @@ def _filter_qdrant_facts(facts, owner_level=None):
     return pwg_privacy.filter_l3_facts(facts, owner_level)
 
 
+# 133 outbound rule (Archie, 2026-11-16): anything served to the assistant for
+# channel replies or briefs, or sent off the box, passes ONLY L1, L2 and
+# untagged. L0 (owner-private on the PWG scale), L3 and any value that does
+# not parse are withheld. Untagged passes, as these readers always did.
+_OUTBOUND_PRIVACY_LEVELS = ("L1", "L2")
+
+
+def _outbound_level_ok(raw):
+    """True when a raw privacy value may leave the box (see rule above)."""
+    if raw is None or str(raw).strip() == "":
+        return True
+    return pwg_privacy.parse_privacy_level(raw) in _OUTBOUND_PRIVACY_LEVELS
+
+
+def _fact_outbound_ok(fact):
+    """True when one fact's own level is outbound-safe (L1 or L2).
+
+    A fact with no parseable level is refused: _filter_qdrant_facts has
+    already dropped those, so this only sees L0, L1 and L2 in practice.
+    """
+    if not isinstance(fact, dict):
+        return False
+    for key in pwg_privacy.FACT_PRIVACY_KEYS:
+        level = pwg_privacy.parse_privacy_level(fact.get(key))
+        if level is not None:
+            return level in _OUTBOUND_PRIVACY_LEVELS
+    return False
+
+
 def people_search(query, limit=10, timeout=30):
     """Semantic search across the Qdrant people collection.
 
@@ -2365,13 +2394,12 @@ def people_search(query, limit=10, timeout=30):
         # sender id or bulk mailbox is not found by search either.
         if _is_non_human_person(p, dn):
             continue
-        # Person-level L3 (F5): an L3-classified person must not surface in
-        # search at all. Only an EXPLICIT L3 person-tag drops the person
-        # here -- an untagged person is still searchable (search coverage
-        # must not collapse for the many points that predate the
-        # privacy_level default), and their individual facts are still
-        # fail-closed filtered below. Default person tag today is L2.
-        if pwg_privacy.parse_privacy_level(p.get("privacy_level")) == "L3":
+        # Person-level outbound gate (133): a person tagged L0 or L3, or with
+        # an unparseable tag, must not surface in search. An untagged person
+        # is still searchable (search coverage must not collapse for the many
+        # points that predate the privacy_level default), and their individual
+        # facts are still fail-closed filtered below.
+        if not _outbound_level_ok(p.get("privacy_level")):
             continue
         entry = {
             "name": dn,
@@ -2392,6 +2420,10 @@ def people_search(query, limit=10, timeout=30):
         # verbatim into the response with no downstream privacy re-check.
         # Drop explicit-L3 facts, keep untagged. See _filter_qdrant_facts.
         facts = _filter_qdrant_facts(p.get("facts"))
+        # 133 outbound: an explicit L0 fact on a served person is owner-private
+        # and must not leave the box. _filter_qdrant_facts only drops L3 and
+        # untagged, so the outbound level is checked per fact here.
+        facts = [f for f in facts if _fact_outbound_ok(f)]
         if facts:
             entry["facts"] = facts
         results.append(entry)
@@ -7751,6 +7783,31 @@ def _decision_facts_from_conversations(about=None, query=None):
     return rows, None
 
 
+def _new_withheld():
+    """Fresh per-response privacy tally. ``l3`` and ``unknown`` are withheld
+    items. ``legacy_untagged`` is NOT withheld: those items are served and
+    counted so the response shows how many have no readable level yet."""
+    return {"l3": 0, "unknown": 0, "legacy_untagged": 0}
+
+
+def _count_withheld(withheld, verdict):
+    """Tally one item by its verdict. Returns True when the item is served."""
+    if verdict == "l3":
+        withheld["l3"] += 1
+        return False
+    if verdict == "unknown":
+        withheld["unknown"] += 1
+        return False
+    if verdict == "legacy_untagged":
+        withheld["legacy_untagged"] += 1
+    return True
+
+
+def _withheld_view(withheld):
+    """The withheld block of a response: the two withheld counts only."""
+    return {"l3": withheld["l3"], "unknown": withheld["unknown"]}
+
+
 def decisions_list(about=None, query=None, limit=_MOAT_DEFAULT_LIMIT):
     """Handle GET /api/v1/decisions?about=<slug>&q=<text>&limit=N.
 
@@ -8074,12 +8131,10 @@ def commitments_list(owner=None, due_before=None, status="open",
         ``deadline`` strictly before it (undated commitments are dropped
         when this filter is set, kept otherwise).
 
-    Each row carries ``privacy_level`` read from the todo's own
-    ``urn:ostler:privacyLevel`` (CM048 tags it from the source
-    conversation). Missing -> ``_COMMITMENT_DEFAULT_PRIVACY_LEVEL`` ("L2");
-    present but unparseable -> "L3" (fail closed, never visible). Rows are
-    still served ungated: the consumer (ostler-assistant promise filter)
-    applies the level.
+    Privacy (fail closed): each todo is served only when its own
+    ``urn:ostler:privacyLevel`` parses to L0/L1/L2. L3, missing and
+    unparseable levels are withheld and counted in ``withheld`` ({l3,
+    unknown}). Served rows carry ``privacy_level``.
 
     Newest first by deadline then created-at. Returns
     ``({"commitments": [{action, owner, due, status, source,
@@ -8093,56 +8148,9 @@ def commitments_list(owner=None, due_before=None, status="open",
         )
 
     try:
-        # TODOS CARRY privacyLevel NOW, AND THIS READER DROPS L3 ROWS.
-        #
-        # History: when this was first written, a box measurement found 93
-        # OutstandingTodo nodes and ZERO with a privacyLevel, so a
-        # fail-closed filter would have hidden all of them. That is no longer
-        # true: CM048's ingest tags every todo it writes
-        # (vendor/cm048_pipeline/src/ingest.py, the privacyLevel line of the
-        # todo block, ~:929) and skips L3 conversations at the writer
-        # (ingest.py ~:602, processor.py ~:395 and ~:2730).
-        #
-        # The writer guards are the primary control. The loop below is the
-        # second line of defence (belt and braces): an L3-tagged row is
-        # dropped here even if a writer guard regresses, because the brief
-        # built from the same store is EMAILED. A row with NO privacyLevel
-        # (legacy, written before todos were tagged) is NOT dropped and is
-        # served at the default level, exactly as before.
-        #
-        # urn:ostler:visibility is NOT a usable substitute, and this was
-        # checked rather than assumed: it is the literal "private" on every
-        # CM048 node (471 of 471 signals, 93 of 93 todos, 1462 of 1462
-        # facts INCLUDING the 1369 tagged L0). Nothing in this repo reads it.
-        #
-        # 🔴 THE DECISION ABOVE COVERS BOTH AXES, DELIBERATELY, BECAUSE THERE
-        # ARE TWO AND ONLY ONE IS ENFORCED.
-        #
-        # Every CM048 node carries urn:ostler:privacyLevel AND
-        # urn:ostler:visibility. privacyLevel is the ENFORCED axis: the readers
-        # above join it and the L3 filter acts on it. visibility is INERT. It
-        # is written by CM048's ingest and read by nothing in the shipped tree
-        # -- in this repo the only occurrence of the string is this comment,
-        # against 27 for ostler:privacyLevel as the control, so the search
-        # finds reads where reads exist and the zero is real.
-        #
-        # This is written down because the next person to open a node will see
-        # the literal "private" sitting on it and reasonably assume something
-        # enforces it. Nothing does, and the two assertions disagree in effect:
-        # a node reading privacyLevel L1 (which policy SERVES) also reads
-        # visibility "private" (which policy never consults).
-        #
-        # NOT CLAIMED: what visibility was intended to mean, whether it
-        # predates privacyLevel, or whether it is a CM048-internal marker that
-        # was never meant for the reader side. One constant value written in
-        # one upstream file is consistent with all three, and settling it
-        # belongs to whoever owns CM048, not to this PR. What IS settled is
-        # that a reader relying on it today would be relying on nothing.
-        #
-        # CM048 writes todos into the per-user NAMED graph. Measured 0 rows
-        # as shipped, 20 with the clause, against 76 todos on the box.
-        # DISTINCT is new and is load-bearing: without it a todo present in
-        # BOTH graphs would be listed twice by the UNION.
+        # Privacy: the todo's own urn:ostler:privacyLevel, read in the query
+        # below, is the only provenance a todo carries (no source-node link).
+        # Rows are gated per row in the loop, fail closed.
         rows = _sparql_select(
             'SELECT DISTINCT ?todo ?action ?owner ?deadline ?status ?source ?createdAt ?plevel WHERE {\n'
             + (
@@ -8170,26 +8178,33 @@ def commitments_list(owner=None, due_before=None, status="open",
     due_norm = (due_before or "").strip()
 
     commitments = []
+    withheld = _new_withheld()
     for r in rows:
         if owner_norm and (r.get("owner", "") or "").strip().lower() != owner_norm:
             continue
-        # Second line of defence behind the CM048 writer's L3 guards. Untagged
-        # legacy rows resolve to the default level and are kept; a tagged but
-        # unparseable level resolves to L3 (fail closed) and is dropped.
-        if _commitment_privacy_level(r.get("plevel")) == "L3":
-            continue
         deadline = r.get("deadline", "")
         if due_norm:
             # Undated commitments cannot satisfy a "due before" window.
             if not deadline or deadline >= due_norm:
                 continue
+        verdict = pwg_privacy.provenance_verdict(r.get("plevel"))
+        if not _count_withheld(withheld, verdict):
+            continue
+        # 133 outbound gate, applied to the rows the verdict serves. This
+        # list is read by the assistant's promise filter for channel replies
+        # and briefs, so only L1, L2 and untagged may leave. An L0 row is
+        # not outbound-safe. The withheld block has no L0 key, so it is
+        # counted under "unknown" (the outbound view cannot name it).
+        if not _outbound_level_ok(r.get("plevel")):
+            withheld["unknown"] += 1
+            continue
         commitments.append({
             "action": r.get("action", ""),
             "owner": r.get("owner", ""),
             "due": deadline,
             "status": r.get("status", ""),
             "source": r.get("source", ""),
-            "privacy_level": _commitment_privacy_level(r.get("plevel")),
+            "privacy_level": pwg_privacy.parse_privacy_level(r.get("plevel")),
             "_created": r.get("createdAt", ""),
         })
 
@@ -8202,7 +8217,8 @@ def commitments_list(owner=None, due_before=None, status="open",
     # Same contract as /api/v1/suggestions above, and the same measurement:
     # untagged means L3 means dropped, so this payload declares its level.
     return {"commitments": commitments, "count": len(commitments),
-            "privacy_level": "L2"}, 200
+            "withheld": _withheld_view(withheld),
+            "legacy_untagged": withheld["legacy_untagged"]}, 200
 
 
 # ── Reply debt (CM048 reply-debt detector, JTBD#1) ───────────────────
@@ -8332,6 +8348,12 @@ def api_reply_debt(threshold_hours=None, lookback_days=None,
 
     try:
         debts = service.compute_reply_debts(**kwargs)
+        # 133 outbound gate: the brief line and debts are sent to the
+        # assistant for channel replies. Withhold L0, L3 and unparseable
+        # threads before anything is counted or named.
+        debts = [d for d in debts if _outbound_level_ok(
+            d.get("privacy_level") if isinstance(d, dict)
+            else getattr(d, "privacy_level", None))]
         if limit is not None and limit >= 0:
             debts = debts[:limit]
         payload = service.reply_debt_payload(debts)
diff --git a/vendor/cm041/pwg_privacy.py b/vendor/cm041/pwg_privacy.py
index c21e3eeb..8e88ddad 100644
--- a/vendor/cm041/pwg_privacy.py
+++ b/vendor/cm041/pwg_privacy.py
@@ -107,3 +107,46 @@ def filter_l3_facts(facts, owner_level=None):
     if not isinstance(facts, list):
         return []
     return [f for f in facts if not is_l3(f, owner_level)]
+
+
+
+def _classify(raw):
+    """ABSENT (no value), a parsed level, or UNREADABLE (a value that is not
+    a level). ABSENT and UNREADABLE stay distinct: ABSENT keeps the item as
+    legacy, UNREADABLE withholds it."""
+    if raw is None or str(raw).strip() == "":
+        return "ABSENT"
+    return parse_privacy_level(raw) or "UNREADABLE"
+
+
+def provenance_verdict(own, sources=()):
+    """Visibility of one item, from its OWN level and its linked sources.
+
+    ``own``: the item's own privacyLevel (raw), or None if it has none.
+    ``sources``: the raw level of each linked source (source conversation,
+    source meeting, attendee), None where the link has no level.
+
+    Order (Archie, 133): the item's own level first, then the linked
+    sources; most-restrictive wins.
+
+      * "l3"             -- own or any source is L3: withhold, counted.
+      * "unknown"        -- own or any source is present but unreadable,
+                            or a link does not resolve: withhold, counted.
+      * "ok"             -- no L3, nothing unreadable, and at least one
+                            readable L0/L1/L2: serve.
+      * "legacy_untagged"-- no readable level anywhere: serve, and count it
+                            so it is visible. Not a withhold.
+    """
+    own_c = _classify(own)
+    if own_c == "L3":
+        return "l3"
+    if own_c == "UNREADABLE":
+        return "unknown"
+    classes = [_classify(s) for s in sources]
+    if "L3" in classes:
+        return "l3"
+    if "UNREADABLE" in classes:
+        return "unknown"
+    if own_c in ("L0", "L1", "L2") or any(c in ("L0", "L1", "L2") for c in classes):
+        return "ok"
+    return "legacy_untagged"
```

## What the graft does NOT contain (scope)

- #275's `decisions_list`, `topics_list` and `topic_mentions` hunks (its
  provenance reads for those readers), `api_preferences` hunks, and the
  `test_moat_endpoints` / `test_l3_withheld_moat_readers` / CM048 test changes
  are NOT grafted. They are not the commitments verdict and need their own
  graft decision.

## Residuals (behaviour, not text)

- reply-debt: the detector's dataclass default is L2, so an untagged thread
  cannot be told apart from an L2 thread at that seam.

## Tests

- `tests/test_133_outbound_levels.py`: 18 pass.
- `tests/test_provenance_verdict_states.py` (the #275 4-state tests, 8 cases,
  grafted with the verdict): pass.
- 26 pass in the graft run (`PYTHONPATH=vendor`, venv with pyoxigraph,
  sandboxed HOME). Full vendored suite result is recorded in the PR body.
- Wired by `.github/workflows/cm041-133-outbound-privacy.yml`.

## CI round 2026-11-16: commitments gate explicit, untagged label, contract and fixtures

Same file, same tree (cm041/assistant_api). Three edits to `commitments_list`, mirrored byte-for-byte in CM041 #278:

- The 133 gate is written explicitly at its call site: L0 and L3 are withheld, and so is a tagged value that does not parse. `_outbound_level_ok` keeps the same rule. The explicit form is needed because `tests/test_every_outbound_graph_reader_filters_l3.py` reads the function body for an L3 vocabulary (`"L3"`, `is_l3`, `filter_l3_facts`, `_effective_privacy_level`) and found none, so it went RED at `commitments_list` (run 43855072334, job 133257132684). The equivalence is checked by the same cases the 133 tests already pin.
- An untagged row keeps the default `"L2"` label, as before (`test_vendored_cm041_revendor_07a22b4c_routes.py::test_commitments_carry_a_per_row_privacy_level`). It is still counted under `legacy_untagged`, so it is not claimed as tagged.
- `hub_contract.yaml` regenerated from `ostler-ai/ostler-assistant @ hub-v0.5.42` (837650cf): the commitments top level drops `privacy_level` and gains `withheld` and `legacy_untagged`. The `contract-is-current` gate was STALE on this.
- `tests/fixtures/meeting_brief_real_hub/commitments.user.json` regenerated (the top level changes as above). `rich.timeline.json` also changes: a last-email-contact marker, which origin/main ALSO drifts on (control: `capture --check` on origin/main 35f485a8 reports `rich.timeline.json` drift), and the conversation event's `privacy_level` L1 from the timeline emit.

## Re-graft check: CM041 8a3b83249c71 (2026-11-16)

Source: andygmassey/CM041-People-Graph fix/133-outbound-l0-l3 @ 8a3b832 (merge of origin/main into the 133 branch; PR #278, accepted head).

sha256, first 16 hex, vendored vs source 8a3b832:
- pwg_privacy.py: ead5a597c229d79f on both. IDENTICAL.
- assistant_api/derived_preferences.py: b063172e7cd46871 on both. IDENTICAL.
- assistant_api/tests/test_133_outbound_levels.py: fadea7f0d893c306 on both. IDENTICAL.
- assistant_api/tests/test_provenance_verdict_states.py: ba0a8e605bff3cd6 on both. IDENTICAL.
- assistant_api/ical-server.py: vendored 270bfe4734cfdc14, source f3e9e7221e8337b8. NOT byte-identical.

Why ical-server cannot be byte-identical without a re-pin: `diff` of the two files is 6028 changed lines. The vendored tree sits at pin 688463bb, and 8a3b832 merges all of origin/main, so the difference is the whole upstream file since the pin, not 133 alone. Making it byte-identical means replacing the file with upstream, which is a re-pin (the 134 row). Not done here.

What IS in the vendored file, byte-for-byte with the 133 hunks of 8a3b832 (checked by grep, count 1 each on both sides):
- timeline emit: "Owner-local timeline EMITS the row's own level" and the conversation event's `privacy_level` from `pwg_privacy.parse_privacy_level(r.get("plevel"))`.
- untagged commitments label: `or "L2"`, with the explicit L0/L3/unparseable gate `plevel in ("L0", "L3") or`.
- pin-text lines still differing inside the 133 functions: commitments_list 4, _person_timeline_body 2 (the read_across_graphs import absent at the pin), people_search 24, api_reply_debt 25. None of them is a 133 line.

Contract: `gen_hub_contract.py --gateway-src <hub-v0.5.42 clone> --check` rc=0 ("hub_contract.yaml is current (281 routes)"). Pin kept at 0.5.42 per Archie.

## Function-level graft: CM041 8a3b832, measured by function (AST segment sha256, 12 chars)

Method: `ast.get_source_segment` of each function in CM041 8a3b832 (source), in the vendored file, and in CM051 origin/main. Scratch script, not committed.

function                 src 8a3b832  vendored     vs src   main         vs main
_outbound_level_ok       87c2c56c3616 87c2c56c3616 SAME     e3b0c44298fc CHANGED
_fact_outbound_ok        9b175a817d30 9b175a817d30 SAME     e3b0c44298fc CHANGED
_withheld_view           ce10600c06e0 ce10600c06e0 SAME     e3b0c44298fc CHANGED
_new_withheld            106bde74799d 106bde74799d SAME     e3b0c44298fc CHANGED
_count_withheld          3cb4567bb4ce 3cb4567bb4ce SAME     e3b0c44298fc CHANGED
decisions_list           d38de420bd05 d38de420bd05 SAME     df770f80a46f CHANGED
topics_list              6aa37546c1b7 6aa37546c1b7 SAME     b2767f07d1ec CHANGED
topic_mentions           2cb0a4cf8208 2cb0a4cf8208 SAME     80fcc56367de CHANGED
api_preferences          bebd98307799 bebd98307799 SAME     7ea3cbd0345c CHANGED
_person_timeline_body    9290b120e72a c8a5015a3271 DRIFT    be229bc50256 CHANGED
commitments_list         6fc8aeab40db 0e7641485ab4 DRIFT    7fc3929109c6 CHANGED
api_reply_debt           9c86f111b921 bc2b2123fa33 DRIFT    b715c6f20e64 CHANGED
people_search            f4a9a423736c 333b23f8e263 DRIFT    f4a806b6fbdd CHANGED
functions changed vs CM051 main: 13 ['_outbound_level_ok', '_fact_outbound_ok', '_withheld_view', '_new_withheld', '_count_withheld', 'decisions_list', 'topics_list', 'topic_mentions', 'api_preferences', '_person_timeline_body', 'commitments_list', 'api_reply_debt', 'people_search']

- Five helpers SAME as source: the 133 helpers, identical.
- Four graft functions (decisions_list, topics_list, topic_mentions, api_preferences) were MISSING THE L3 GATE; grafted byte-for-byte from 8a3b832 at function level, now SAME.
- Four DRIFT functions (_person_timeline_body, commitments_list, api_reply_debt, people_search) are pin-text drift, recorded here. Their 133 lines are in source and vendored. The remaining differences are pin text (the read_across_graphs import absent at the pin, older comments, and the older people_search and api_reply_debt bodies).
- Changed vs CM051 main: exactly the 13 functions above, plus one module-level constant `_OUTBOUND_PRIVACY_LEVELS = ("L1", "L2")`, which the 133 helpers read. No other module-level node differs from main.
- Test vendored: tests/test_l3_withheld_moat_readers.py (8 tests). Its harness needs the CM041 conftest that injects the service token, so tests/conftest.py is vendored too. RED on db1cb5a9 (7 failed, 1 passed), GREEN after the graft (8 passed). Control: 8 passed on CM041 8a3b832.
- hub_contract.yaml regenerated: route shapes of the grafted routes changed. Check against hub-v0.5.42: rc=0 (pin kept at 0.5.42).
- The vendored tests/test_l3_withheld_moat_readers.py differs from CM041 8a3b832 in three subject strings. Each is lowercased in the vendored copy (the first word of each was capitalised). The PII name guard reads capitalised word pairs as names. The test asserts the same behaviour on the same values.
- CI round (a8eed577 red): vendored tests/conftest.py no longer stubs ostler_security. The CM041 conftest stub omitted db_key, which the vendored ical-server imports, so collection of the whole tests dir failed. The vendored conftest now only sets OSTLER_SERVICE_TOKEN and OSTLER_TEST_AUTOAUTH and wraps the urllib opener, which the moat test needs. Control: test_browsing_enrich.py collects 30 with it, as origin/main does.
- Wiring: test_l3_withheld_moat_readers.py is named in .github/workflows/cm041-133-outbound-privacy.yml (run step and collected floor 37).

## Restoration of CM051-local behaviour (2026-11-16, PR #3565 head)

Function-level compare against CM041 8a3b832 (source) and CM051 origin/main
(35f485a8). Two grafted functions were taken from the source and dropped
CM051-local behaviour; both are now CM051 main plus the 133 gate, so they are
recorded divergences from the source, not byte-SAME.

- `api_preferences`: DIVERGENCE from the source, by design. CM051 main's GDPR
  Art. 9 `is_sensitive_topic` filter (board row 2471) is kept; the 133
  per-interest level gate is layered on top. A row is withheld if either
  applies and is counted once in `withheld` (an Art. 9 hit is tallied as `l3`).
  Upstream carries no Art. 9 filter: backlog row CM041-UPSTREAM-ART9-PREFS.
  Proof: `tests/test_api_preferences_never_returns_a_special_category_topic.py`
  green on head, and RED (16 fail) when the Art. 9 line is disabled (mutant,
  applied locally and reverted, never committed). Moat reader
  `TestPreferencesL3` RED on main (8 of 8 moat tests fail on main), GREEN on head.
- `decisions_list`: DIVERGENCE from the source. CM051 main's merge-aware
  about-lookup (`_resolve_person_by_slug`, `pwg:mergedInto*`), the
  conversation-store fallback on Oxigraph failure and the conversation merge
  (`_decision_facts_from_conversations`, which carries its own L3 withholding)
  are restored. The 133 per-decision provenance gate (source meeting and every
  attendee, fail closed) is layered on top. Proof: the decisions and
  person-merge suites are green on head (`test_decisions_one_source_of_truth.py`,
  `test_person_reads_follow_merges.py`).
- `topics_list` and `topic_mentions`: byte-SAME with the source, unchanged.
  Two deliberate departures from main, kept for privacy and recorded here:
  a topic with no mention rows is withheld and counted (main lists it with
  weight 0), and a topic label is taken only from a visible mention (main
  takes it from any row). Both follow the 133 rule that a label carried only
  by withheld content is not disclosed.
- `commitments_list`: no CM051-local code removed. The removed `continue` is
  the old L3 skip, replaced by the gate; an untagged row is still served as
  `legacy_untagged` with L2.
- `people_search`, `_person_timeline_body`, `api_reply_debt`: no CM051-local
  code removed versus main (checked by comment-stripped AST diff). Untagged
  people remain searchable.

Golden `tests/fixtures/pagination_golden_preferences.json`: the only changes
are two added top-level keys, `withheld` and `legacy_untagged`. No existing key
changed or was removed; `interests` (57 records) is identical.

## subscription_gate.py: grafted from CM052 (CM051 #3574), .patch hunks superseded

`vendor/cm041/assistant_api/subscription_gate.py` is now grafted from CM052
`src/cm052/subscription_gate.py` at merge `fd7bf5c02f58` (CM052 #21), byte-identical.
sha256: `563284aca03499bfa1c9400fa2b4027c0b2a50df88ffe4139e3b174fd225a91d`.

The hunks in `vendor/divergences/cm041_assistant_api.patch` that touch
`subscription_gate.py` (the `+++ b/subscription_gate.py` block, around line 16225)
record the OLD gate and are SUPERSEDED by this graft. A sync_vendor.sh run must not
reapply them. No patch regeneration in 133.

## decisions_list and api_preferences privacy gates: grafted from CM041 #278 (133 window)

Two gate fixes, the added lines byte-identical to CM041 `assistant_api/ical-server.py`
at `27bf1d1` (later `07ceb011`), function-compared, not hand-copied:

- `decisions_list`: the provenance query's meeting and attendee level patterns are
  `{ <pattern> } UNION { GRAPH ?g { <pattern> } }`. Levels are found in the default
  graph (the decision writer) and in the named user graphs. Attendee level is
  collected per `?p`, not per display name. Name-required and default-only forms
  are removed.
- `api_preferences`: new helper `_interest_privacy_verdict` (and constant
  `_INTEREST_PRIVACY_KEYS`) reads both `privacy_level` and `privacy` (the CM059
  compiler key); the strictest verdict wins. The CM051-local Art. 9 pre-check is
  kept above the gate and unchanged.

Tests: `tests/test_133_named_graph_and_privacy_key.py` (byte-identical to CM041)
runs against a real pyoxigraph store. `tests/test_l3_withheld_moat_readers.py`
fixture rows now carry the `p` binding the new SELECT returns. Both are wired into
`.github/workflows/cm041-133-outbound-privacy.yml`, floor 48.

## 133 regraft of CM041 #278 @2dbac8c (red-team CM041-01/02)

Grafted from CM041 `assistant_api/ical-server.py` at `2dbac8c`, applied as the
CM041 diff `e028d27..2dbac8c`, not hand-copied. Byte-identical to CM041 (function
compare): `_count_withheld`, `_withheld_view`, `_topic_mention_verdict`,
`_conversation_levels_for`, `_interest_privacy_verdict`, `_level_verdict`,
`_INTEREST_PRIVACY_KEYS`, `topics_list`, `topic_mentions`.

Effect: topic readers take the strictest level across mention, conversation node
and facts drawn from the conversation; an explicit L0 is withheld in topics and
in preferences (counted under `unknown`).

CM051-local, not in CM041:
- `_read_across_graphs(body)`: identity shim beside `_graph_scoped`. CM041's
  `_conversation_levels_for` calls upstream's `read_across_graphs`, which this tree
  does not import (see the note above `_graph_scoped`). `_sparql_select` already
  graph-scopes every query here, so the identity is equivalent at that call site.
  Without it topics and topic_mentions return 503 (NameError), measured.
- `decisions_list` (merge-aware and conversation-store, earlier local block) and
  the `api_preferences` Art. 9 pre-check are kept unchanged, as before.

Checked: `_conversation_levels_for` against a real Oxigraph store through
`_graph_scoped` (USER_ID set): default-graph L3 conversation -> L3, default L2 -> L2,
named-graph L3 -> L3. The CM051 133 tests: 48 passed.

Not grafted in this commit: CM041's new tests (`test_topic_conversation_level_134.py`,
`test_interest_l0_withheld_134.py`, `test_prop_outbound_privacy_gates.py`) and the
CI hypothesis dependency. They stay CM041-side.

## 133 follow-up: CM041 #278 @2dbac8c tests, vendored (separate PR)

Tests copied byte-identical from CM041 `assistant_api/tests/` at `2dbac8c`:
`test_topic_conversation_level_134.py`, `test_interest_l0_withheld_134.py`,
`test_prop_outbound_privacy_gates.py`. Run against the vendored ical-server.

CM051-local harness changes (test file only, not the server):
- `test_topic_conversation_level_134.py`: `_select` runs each query through
  `ICAL._graph_scoped`, as this tree's `_sparql_select` does, and the named-graph
  test sets `_USER_GRAPH_URIS`. Without it the named-graph fact is never seen.
- `test_prop_outbound_privacy_gates.py`: the person display name placeholder is
  lowercase (`placeholder display N`), not a name-shaped pair; the name guard blocks
  the CM041 form. No assertion reads that value.
- `test_prop_outbound_privacy_gates.py` needs `vendor/cm041` on `PYTHONPATH`
  (for `pwg_privacy`); the workflow sets it.

Wired into `.github/workflows/cm041-133-outbound-privacy.yml`; collected floor 70.
Two `strict` xfails in the property file are open CM041 bugs, not 133 checks.

## 2026-11-17 (absent-tier fix, the 133 Box finding): gate re-grafted, digest re-pinned

The verifier PASS path reports tier_state `absent` for every production licence (CM050 mintLicense emits no `tier`). The gate counted only known and unknown as signed, so no founding or ff buyer got an included window. Fixed at the source: CM052 PR #26, head `31153f67c`, merged as the same bytes. Both vendored copies are byte-identical to it.

- sha256 now: `563284aca03499bfa1c9400fa2b4027c0b2a50df88ffe4139e3b174fd225a91d`
- previous: `b3c42937c78562afa4da297155117e77131f9cccfa8f6150c89dd5b7d4d5f161` (CM052 `fd7bf5c02`)
- digest pin in `tests/test_g7_gate_copies_are_one.py` re-set to the new value.

Tree `cm041/assistant_api`: `vendor/cm041/assistant_api/subscription_gate.py` re-grafted byte-identical (vendor-only row in VENDOR_ONLY.tsv).

## 2026-11-17 (134 PII unblock, CM052 #28): gate copies re-synced to the comment-only upstream text, digest re-pinned

CM052 #28 (draft, pin 32122a69) names the owner by role in six comment/docstring lines of `src/cm052/subscription_gate.py`; no code change. Both vendored copies (`vendor/cm052_ai_conversations/src/cm052/subscription_gate.py` and `vendor/cm041/assistant_api/subscription_gate.py`) now equal that file byte for byte.

- sha256 now: `e80d2d908ce20411ea1fecb3c2c01448ed1dcc3d4bcdfa2529ee4356692935e2`
- previous: `563284aca03499bfa1c9400fa2b4027c0b2a50df88ffe4139e3b174fd225a91d`
- digest pin in `tests/test_g7_gate_copies_are_one.py` re-set to the new value.

## Graft: effective_level (CM051 #3582, 2026-11-17)

Tree: cm041/assistant_api. Source: CM041 eee9b72 (PR #295, stacked on #291).

Three hand edits in vendor/cm041/assistant_api/ical-server.py, each byte-identical to the CM041 function text (checked with an AST compare):

- `_outbound_level_ok(record)`: reads every spelling via `pwg_privacy.effective_level`. Was: one raw value.
- `_fact_outbound_ok(fact)`: reads every spelling via `pwg_privacy.effective_level`. Was: first parseable key wins.
- `people_search`: one line, `_outbound_level_ok(p)` in place of `_outbound_level_ok(p.get("privacy_level"))`.

Test edit: vendor/cm041/assistant_api/tests/test_prop_outbound_privacy_gates.py. Two `@pytest.mark.xfail(strict=True)` markers removed (the two multi-spelling leaks). `_truth_must_serve` now treats an unparseable present spelling as withholding (fail closed), per the UNREADABLE ordering in CM041 eee9b72.

Reverted-graft check: with the pre-graft ical-server and pwg_privacy, both flipped tests go red (2 failed).

Revision (CM041 1e1523f): `_outbound_level_ok` tests the `ABSENT` sentinel by identity (`pwg_privacy.ABSENT`), not the string. Function text is byte-identical to CM041 1e1523f.

Revision (CM041 be69c80): `_filter_qdrant_facts` calls `pwg_privacy.filter_outbound_facts` (serves no L0). The vendored `test_prop_outbound_privacy_gates.py` is the 88338dcc copy with the be69c80 hunks applied (mutant docstrings, the L0 filter layer, xfails flipped). It is not a byte copy of CM041. `_outbound_level_ok` and `_fact_outbound_ok` are byte-identical to CM041 be69c80.

Revision (CM041 866a7aa, canonical scale): `_outbound_level_ok`, `_fact_outbound_ok`, `_filter_qdrant_facts`, `_level_verdict` and `_count_withheld` are byte-identical to CM041 866a7aa. The retired `_OUTBOUND_PRIVACY_LEVELS` constant is removed. `people_search` has the one-line `_outbound_level_ok(p)` change and the comment change. `derived_preferences.py` is replaced by the CM041 866a7aa file, byte-identical: `SERVED_PRIVACY_LEVELS` is empty, so levelled nodes are not served on that route. `test_133_outbound_levels.py` is the CM041 866a7aa file, byte-identical. `test_prop_outbound_privacy_gates.py` is the vendored copy with the 866a7aa hunks applied; it is not a byte copy (CM041 carries a synthetic name the name guard blocks).

Tree: cm041/assistant_api (canonical re-graft, CM041 866a7aa).

Revision (CM041 531ac94, per-request destination). Tree: cm041/assistant_api. The Handler gains `_destination`, `_declare_destination` and the `do_GET`/`do_POST` calls (the text is byte-identical to CM041 531ac94). Every response carries `X-Ostler-Served-For` through the `end_headers` override, which is in this vendored copy. `_filter_qdrant_facts`, `_outbound_level_ok` and `_fact_outbound_ok` are byte-identical to CM041 531ac94. `people_search` and `api_preferences_derived` are surgical edits: the destination parameter and its call sites only. The vendored copy keeps its own name-rule drift. `test_prop_outbound_privacy_gates.py` takes the 866a7aa-to-531ac94 hunk. `derived_preferences.py` (pwg_privacy import) is byte-identical to CM041 531ac94.

Revision (CM041 cf443dc). Tree: cm041/assistant_api. No change to this tree in cf443dc; the helper it imports changed (owner_local exemption), see the pwg_privacy record.

Revision (CM041 #296 final head 6c5f709, re-graft for CM051 #3582). Tree: cm041/assistant_api.

- `derived_preferences.py`: byte-identical to CM041 6c5f709 (imports `pwg_privacy_readers`).
- `ical-server.py`: function-level three-way graft, base CM041 cf443dc (the previous graft), theirs CM041 6c5f709, ours the vendored file. The 26 functions #296 changed after cf443dc, plus the new `_is_loopback_client`, plus the module-level `import pwg_privacy_readers as _pr` and `_PRIVACY_ORDER` read from the shared table. Byte-identical to 6c5f709 where the vendored function equalled cf443dc: `_qdrant_fact_is_explicit_l3`, `_filter_qdrant_facts`, `_outbound_level_ok`, `_query_operator_career_facts`, `_select_current_employer`, `_current_employer_safe`, `_effective_privacy_level`, `person_timeline_by_uri`, `_conversation_levels_for`, `topics_list`, `topic_mentions`, `Handler._declare_destination`, `_is_loopback_client`. Merged, with the CM051 drift kept: `people_search` (name rules), `person_context` (LIMIT 50), `person_enrichment`, `person_timeline`, `_person_timeline_body`, `decisions_list`, `commitments_list`, `api_reply_debt`, `_timeline_from_graph` / `_timeline_conversations` / `api_timeline` (before/after window, #2565 source tags), `_timeline_photos` (window filter, photos_error as a status), `Handler.do_GET` (before/after).
- `commitments_list`: takes the 6c5f709 untagged rule (no level label, `label_for` per destination). The vendored "untagged keeps the L2 label" line is retired with it.
- CM051-only edits, not in CM041 6c5f709:
  - `api_meeting_upcoming` passes NO `destination` to `pre_meeting_brief`: the vendored `meeting_syncer/brief.py` (pin 42d73102) takes no such argument. The brief's own L3 gate is unchanged. Owed: re-graft the brief with destination when the meeting_syncer pin moves.
  - `_assert_resolve_and_write` calls `people_search(..., destination="owner_local")`. 6c5f709 passes none, so the identity lookup runs as `unknown` and cannot see an untagged person: an assert about a known person mints a duplicate. Caught by `tests/test_memory_assert_answers_inside_the_probe_timeout.py` (red before, green after). Owed upstream.
  - `_api_preferences_derived_core` takes and forwards `destination`. The previous head read an undefined name there (NameError on every /api/v1/preferences/derived request).
- Tests converted (destination declared, intent unchanged): `test_133_outbound_levels.py` and `test_l3_withheld_moat_readers.py` byte-identical to 6c5f709; `test_prop_outbound_privacy_gates.py`, `test_meeting_routes_privacy.py`, `test_person_context_meetings_privacy.py`, `test_person_timeline_by_uri.py`, `test_timeline_photos.py` take the 6c5f709 hunks onto the vendored copies; CM051-only `test_timeline_keeps_meeting_time.py`, `test_ical_server_wire_shape.py`, `test_filter_before_limit.py` declare `owner_local`.

Revision (CM041 8309e840, #308 people/context latency). Tree: cm041/assistant_api. NOT byte-identical: this vendored file carries CM051 drift (db key resolution, posture, recording endpoints, the `_forget_person_update` erasure fix above), which CM041 does not have. The #308 change is applied as a function-level port, not a copy:
- `_levels_for(subject_var, uris)`: new helper. One subject-scoped level query per call (chunks of 500).
- `person_context`: the name query no longer carries the level subquery. Its levels, the facts, meetings and signals levels, and the hygiene overlay are read in two-phase, subject-scoped queries. The signal SELECT carries `?signal`. The hygiene overlay loads once per request.
- `_query_operator_career_facts`: two-phase (fact levels and operator level read after the rows).
- `_hygiene_drop_retired(fact_rows, overlay=None)`.
- Hunks NOT ported because the vendored text has no such function: `_query_person_career_facts`. The vendored `person_context` name query is LIMIT 50 (CM051 drift); the change keeps LIMIT 50.
- The vendored `person_context` signal query is in the `+ (` form (not `_read_across_graphs(`); the port keeps that form.
- Tests: `vendor/cm041/assistant_api/tests/test_people_context_latency.py` (byte-identical to CM041 8309e840), run by `.github/workflows/cm041-136-people-context-latency.yml`. The 2x Oxigraph-server run is a builder measurement on the Studio, not in CI.
Pin: the file moves to CM041 8309e840 when the CM051 drift is re-grafted function by function.

Revision (CM041 PR2 head 0a86b7a, on top of 8309e840: person card and timeline). Tree: cm041/assistant_api. NOT byte-identical, as above. Function-level port:
- `_person_timeline_body`: the owner level, the meetings level, and the conversation level are two-phase and subject-scoped (the conversation rows carry `?fact`; levels come from `_levels_for("fact", ...)`). Hand-ported because the vendored conversation query is the `+ (` form.
- `person_enrichment`: the person row's level, the facts level, the meetings level, and the signal level are two-phase and subject-scoped. The person row survives an empty core row (`rows = [{}]`). Hand-ported because the vendored signal query is the `+ (` form.
- The CM051 drift stays: the vendored `person_enrichment` carries a two-scan slug resolution (merge-aware resolver plus candidate scan, about 0.2 s at 11,500 persons). The route bar for this tree is 0.4 s (`OSTLER_ROUTE_BAR_S`, set in `.github/workflows/cm041-136-people-context-latency.yml`).
- Test files: `test_people_context_latency.py` and `test_133_outbound_levels.py` byte-identical to CM041 PR2 head 0a86b7a; `test_person_timeline_by_uri.py` (CM051 drifted copy) takes the level-answering double by hand.

Revision (CM041 PR #316 head 9ca732f1, CB136 derived-preferences empty-answer message). Tree: cm041/assistant_api. `derived_preferences.py` is byte-identical to CM041 PR #316 head (sha256 prefix e083aa196504b6a1 in both trees). It adds `count_held_back_by_level` on `DerivedGraphReader` and the held-back wording in `build_derived_preferences_response`. New vendored test `tests/test_derived_withheld_message.py` (byte-identical to CM041), wired into the executed pytest list of `.github/workflows/cm041-133-outbound-privacy.yml`. The test's synthetic route fake is unchanged here. No other vendored file changes in this revision.

## CB137 (ORM, 2026-11-20): People list service gate, positive evidence only (graft of CM041 #314)

Where: vendor/cm041/assistant_api/ical-server.py. people_row_hidden_as_service (and its helper _named_row_has_service_evidence) sits next to people_list. The text is byte-identical to CM041 main's copy in CM041 #314.

Shape, in order: a business card is hidden. A person card always shows. A row with a given or family name and no person card is hidden only on positive service evidence: a role or no-reply mailbox (_SERVICE_MAILBOX_LOCAL_RE on an address), or a service phrase (_SERVICE_NAME_PHRASE_RE). Name shape alone never hides it. An unnamed row keeps the organisation and service-shape checks.

Why: Archie's final ruling 2026-11-20 (CB137). Name shape alone must not exclude a named person (F7 fixture: JANE DOE, Alex Doe - Plumber). The blanket exemption for named rows is removed; positive evidence is the only exclusion for them.

Not regenerated: this tree's notes say not to override a sync refusal here. The description is this entry.

Test: vendor/cm041/assistant_api/tests/test_people_row_service_gate.py (7 pass; a name-shape mutant goes red). F7: tests/test_people_have_human_evidence.py passes (21, including one new case: a named no-card row from a noreply address is excluded; the name-shape mutant turns 2 of them red).

## CB136 timeline (ORM, 2026-11-20): a failed source is a named degraded state; the cap is per source (graft of CM041 #315)

Where: vendor/cm041/assistant_api/ical-server.py. New module-level _TIMELINE_SENTINEL_SOURCE, _TIMELINE_DEGRADED_COPY and _cap_interleaved sit before api_timeline. In api_timeline: error sentinels stay in items with their source (CM051 #2565: every item names its source) and are exempt from the cap, so a failed source is never cut; the cap is _cap_interleaved(kept, limit, newest_first=not forward) (round-robin per source; a forward page keeps ascending order); and the response carries a separate degraded key, one {source, title} named state per failed source, beside the events.

Not byte-identical to CM041 #315: the vendored api_timeline takes before/after paging arguments that CM041 main does not, so the cap call carries newest_first=not forward. The three helper functions are identical text.

Why: the 135 walk showed an empty timeline when the meeting query timed out. Its error had no date and the cap dropped it; photo days also filled the cap. DEBT corrected: no notice entry is inserted; the test asserts the separate degraded key and that no `"type": "notice"` entry exists (a notice is not an event with a source). Test: vendor/cm041/assistant_api/tests/test_timeline_degraded_and_per_source_cap.py (6 pass; plain-slice mutant red).


## v1.0.137 Timeline meeting page (2026-12-03)

Tree: `cm041/assistant_api`. Pin HELD.

The Mini measurement found the meetings leg timed out at 30.008 seconds while photos took 3.825 seconds and conversations 0.107 seconds. The shipped client timed out at 8.017 seconds. Meetings were the dominant leg.

`_timeline_from_graph` now selects the limited, ordered meeting page in a subquery before joining attendees and meeting or attendee privacy levels. The outer `GROUP_CONCAT` work therefore covers only the selected meeting page. Privacy decisions, fail-closed handling, row shape, ordering, limits and exclusive date-window behaviour are unchanged. No timeout, retry, gateway, photos or conversations behaviour changes.

Proof: `tests/test_vendored_timeline_outbound_l3.py` adds real-rdflib paging regressions and a deterministic performance-shape control that requires the page subquery to contain the date filters, ordering and limit before attendee or privacy joins. The old unbounded query goes red on that control. The focused suites pass: 16 Timeline unit tests, 20 privacy/digest tests, six degraded-source tests, and the Timeline source-contract script.


## v1.0.137 Bursar browsing generation accounting (2026-12-10)

Tree: `cm041/assistant_api`. Pin HELD at the manifest's existing CM041 source SHA.

The v1.0.137 e13 walk's customer-read probe measured successful Ollama generation calls that produced no usage-journal rows. Static inspection found `browsing_enrich.ollama_generate` returning the model response without recording it.

The vendored producer now passes the actual Ollama response through `_vendor.ostler_usage_journal.usage_journal.tokens_from_ollama` and `record_usage`, using purpose `enriching`, the actual model, measured counts only and process-scoped session prefix `cm041-browse-`. Accounting is best-effort and cannot break browsing enrichment. Transport failures write nothing. No network route, credential, dependency or model behaviour changes.

Proof: `tests/test_bursar_generate_usage.py`, six synthetic tests wired into both Ubuntu and macOS jobs in `.github/workflows/usage-journal-producers.yml`. The unmodified producer assertion was red before the repair and all six pass after it. The divergence patch is regenerated by the repository tool at the exact existing source pin; this entry does not claim closure of the separately measured unrecorded embedding calls or live-caller attribution, which remains CANNOT-RUN because the relevant derive logs were overwritten.

Retire: port the writer hunk upstream and re-pin past it.

## v1.0.137 Timeline privacy subquery scoping (2026-12-10)

Tree: `cm041/assistant_api`. Pin HELD at CM041 `2016d527d72a337577410e6a3025fe2b0dc3f22a`.

The meeting-page subquery alone did not bound the privacy work: `_pr.optional_level` was still called without its `subjects=` argument, so each nested level read aggregated the whole store on every evaluation. On the Mini the selected page took 0.07 seconds, its attendee lookup 0.01 seconds, and the fully scoped 200-row detail aggregation 0.217 seconds, against the previous 30-second timeout.

`_timeline_from_graph` now performs three bounded reads: the limited ordered meeting page, attendee IDs for exactly that page, then details with the selected meeting and attendee IDs passed to both privacy subqueries. Privacy decisions, fail-closed handling, row shape, ordering, limits and exclusive date-window behaviour are unchanged. No timeout, retry, gateway or dependency change.

Proof: `tests/test_vendored_timeline_outbound_l3.py` is 17/17 on real rdflib plus deterministic three-read scoping controls. The new scoping control goes red with an AssertionError against the pre-repair query. The canned attendee-less fixture now names its page, attendee and detail reads explicitly; an empty page stops after one read.

Divergence record: regenerated with `scripts/regenerate_divergence_patch.sh cm041/assistant_api --write` against an isolated source checkout at the exact pin. The dry run and write both exited 0. The tool verified that source at the pin plus the new patch reconstructs every vendored byte; it changed no shipped bytes. This entry records why the new timeline divergence exists.


## v1.0.137 derived preferences disabled state (2026-12-14)

Tree: `cm041/assistant_api`. Upstream CM041 #317 is MERGED as `89fd5b3323acca24d75f863cd35fdbdb921aa727`, from reviewed head `ab3209a93e9de2f7ff34ea564aeacc7970f289a9`.

`api_preferences_derived` now returns before the producer when `OSTLER_DERIVED_PREFERENCES_ENABLED` is explicitly false: `items=[]`, `degraded=false`, `disabled=true`, a plain disabled reason, and no still-learning claim in the CM051 wrapper. The enabled path keeps the existing producer and still-learning behaviour. The CM051 installer sets the flag to 0 for this release.

This is a surgical sync of the upstream early-return hunk onto the CM051-divergent wrapper, not a wholesale copy of the upstream function. The existing destination forwarding and `_api_preferences_derived_core` split are preserved.

Tests: `vendor/cm041/assistant_api/tests/test_derived_disabled.py` proves disabled mode makes zero store reads and default mode uses the producer. The vendored test additionally asserts no still_learning key. Both pass locally. The graph suites requiring pyoxigraph are CANNOT-RUN locally because that dependency is absent, not claimed as passing.

Divergence patch: regeneration was attempted and REFUSED because it would fold unrelated upstream commits into the existing pin. No unrelated re-pin or patch hand edit was made. This entry is the divergence record, using the tree's existing unrecorded_divergence mechanism. Retire by re-grafting and re-pinning when the unrelated upstream changes are deliberately reviewed.
