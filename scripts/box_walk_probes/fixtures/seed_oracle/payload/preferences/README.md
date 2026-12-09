# gates/seed/preferences/ -- the preference seed

`../seed_fixture.json` proves the PEOPLE write route: assert a person, read the
fact back on `/people/context`. Nothing proved the PREFERENCE write route. On a
cold box an empty preference wiki and an empty interest profile were
indistinguishable from an absent fixture, so every preference probe was really
asking "did anyone put data on this box", not "does the route work".

## What is in here

| file | what it is |
|---|---|
| `exports/StreamingHistory0.json` | a Spotify standard-format streaming history: one track, eight plays |
| `exports/personalization.js` | a Twitter export: one ML-inferred interest |
| `preference_fixture.json` | the subjects, the expected categories and sources, the expected counts, and the arithmetic |
| `../load_preference_seed.py` | the loader: materialise, ingest, read the graph back |

## The pair, and why it is a pair

One row must CLEAR the interest-profile confidence floor and one must be SCREENED
BY it, or the probe cannot tell a working screen from an absent one.

| subject | category | source | confidence | floor 0.28 |
|---|---|---|---|---|
| `Ostler Seed Ensemble - Loopback Nocturne` | `music` | spotify | 0.2991 | clears |
| `Loopback Cartography` | `interest` | twitter | 0.1732 | screened |

Both numbers were measured on 2026-09-09 by driving CM051's own vendored code:
`vendor/cm019_preferences` parsers plus `PreferenceFilter`, then
`vendor/cm059_editor/compiler/interest_profile.py`.

`confidence = category_trust x source_trust x evidence_factor x recency`.
For the music row that is `0.95 x 0.45 x 0.70 x ~1.0`. Neither source appears in
`SOURCE_TRUST`, so both take `DEFAULT_SOURCE_TRUST` 0.45.

### The clearing margin is +0.0191 and no fixture can widen it

Confidence never reads the stored strength. More plays raise the strength
(0.1666 at one play, 0.2897 at eight) and leave the confidence exactly where it
was. So if a trust constant moves upstream, this seed stops clearing the floor
and the gate goes red. That is the gate doing its job. Read the printed
confidence and the printed floor before calling it a walk failure.

## Why the dates are tokens

`recency_confidence` decays. A committed date would pass today and rot on a
schedule nobody is watching -- measured: a single play at 365 days old falls
under the floor. The exports carry `__ENDTIME_0__` .. `__ENDTIME_7__` and the
loader substitutes real timestamps into a temporary copy at run time. Nothing
under `exports/` is ever ingested directly.

## Why eight plays and not one

Eight plays and one interest parse to NINE rows and aggregate to TWO. The
loader asserts the post-count is exactly two, so the assertion also proves the
installer took the two-phase aggregation path (`ingest_directory` ->
`_ingest_directory_with_aggregation`) rather than the per-file path. A
post-count of nine means the aggregation did not run.

## Why the verdict is a graph count and never the ingest exit code

`services/ingest/src/loaders/oxigraph_loader.py` returns `False` when the SPARQL
INSERT is refused, and the caller neither raises nor propagates. A lost write
and a clean run exit identically. So the loader prints the rc for the record
and decides on `SELECT (COUNT(DISTINCT ?s) ...)` over the compiler's own
required pattern -- a row the count cannot see is a row the profile cannot see.

## Synthetic and impersonal

Three invented strings, and they are the entire content of `exports/`
(1155 and 233 bytes; read them). None of them names or describes a person, an
organisation, a place, a handle or a message. `--forget` removes them from both
the graph and the vector store; run it on any box that is not a throwaway.

## The staged tree has to be the tree the cut delivered

`install.sh` re-stages cm019 only when its interpreter is ABSENT:

    if [[ ! -x "$CM019_PY" ]]; then rm -rf "$CM019_DIR"; cp -R ...

That is the SAME predicate the loader would use to decide it can run, so the
seed's precondition would be satisfied precisely when the staleness bug is
present, and the run would report a clean result about code the cut never
delivered. Measured on the 2026-09-09 box: the staged tree was from 09-08.

A presence test cannot see this, and neither can an mtime: the venv is rebuilt,
so its timestamp is honest and useless. Only content answers. The caller passes
the digest of the cm019 bundle INSIDE THE MOUNTED ARTEFACT the box installed
from, and the loader compares it to the same digest over the staged tree:

    D=$(python3 gates/seed/load_preference_seed.py --digest \
          /Volumes/Ostler/OstlerInstaller.app/Contents/Resources/cm019_preferences)
    OSTLER_PREF_SEED_CM019_DIGEST="$D" \
    OSTLER_PREF_SEED_CM019_DIGEST_SOURCE="the mounted DMG" \
      python3 gates/seed/load_preference_seed.py

NOT a repo checkout: a checkout can agree with the DMG while the box lags, and
it can move past the cut and refuse a good box. The artefact the box installed
from is the only thing that IS the cut.

The digest covers every `.py` under the tree, dot-directories skipped, which is
what keeps `.venv` out of it. A digest over a README or a version stamp can be
identical across two different trees, which would make the check a control that
cannot fail. Measured: an identical copy digests the same, one byte in
`spotify.py` changes it, and adding a `.venv` full of site-packages does not.

On a mismatch the loader prints TWO NUMBERS AND THEIR SOURCES, never a boolean,
and exits 2 naming PREF-SEED. Missing the expected digest is also exit 2: a
result about the wrong code is worse than no result.

## Running it

ON THE BOX. Both stores bind loopback and answer 401 without a credential.

    python3 gates/seed/load_preference_seed.py            # seed and prove
    python3 gates/seed/load_preference_seed.py --forget   # remove both rows
    python3 gates/seed/load_preference_seed.py --self-test

Exit codes: `0` both rows written and read back with the right category and
source; `1` the ingest ran and the rows are absent or wrong (a real absence);
`2` CANNOT-RUN -- no credential, 401, transport failure, a non-zero pre-count,
an excluded source, a missing cm019 venv. CANNOT-RUN is never a pass.

The credential is resolved exactly as `lib/ostler_store_auth.py` resolves it
(`OXIGRAPH_TOKEN` / `QDRANT_API_KEY`, else the 0600 file in
`$OSTLER_SECRETS_DIR`), because a bare `python3` is outside every venv carrying
the `.pth` shim and gets no injected header. It is never printed.

## What this does NOT do, and what it does NOT clear

It does not run the interest-profile compiler and does not assert the 0.28
floor. That compiler ships in CM051 and its assertions belong in the CM051
harness step beside this one, which asserts `interests >= 1` and
`suppressed_low_confidence >= 1`. This loader owns the write side.

**A passing probe here does not clear CM051 #1872.** It proves the preference
route carries a row from an export file into the graph. It says nothing about
whether a real install ever runs an ingest over the exports a customer has.
