# gates/seed/ -- the behavioural-gate seed oracle

The behavioural gate asks the running assistant "What do you know about &lt;person&gt;?" and
asserts the reply CONTAINS a known fact. That is only a measurement if the box genuinely
knows the person. On a cold box the graph is empty, so without a seeded ground truth the
gate is the old HTTP-200 check wearing a behavioural costume.

- `seed_fixture.json` -- a SYNTHETIC, FICTIONAL known person plus deterministic facts. Carries
  the gate inputs `known_person`, `expect_fact`, `expect_alternatives`.
- `load_seed.py` -- seeds the person THROUGH THE PRODUCT'S OWN WRITE ROUTE and then PROVES it is
  readable on the route the daemon reads. Exit 0 only when the fact is in `facts[]`.

## How the seed reaches the daemon (measured on the v1.0.75 tree, 2026-09-08)

    POST /api/v1/memory/assert {subject, fact_text}      -> pwg:Person + pwg:PersonFact in Oxigraph
    GET  /api/v1/people/context?name=<person>            -> facts[] = every PersonFact's factText
    ostler-assistant pwg_people (b4118b45, hub-v0.4.75)  -> projects facts[] into the answer

Both calls carry `Authorization: Bearer <service_token>`; without it the API answers 401.
`/api/v1/people/search` is NOT used: it is Qdrant semantic search, and `memory/assert`
writes Oxigraph only, so a freshly minted person is invisible there until the next contact
sync (CM051 `people_seed_and_retrieval.sh` records the same and uses `/people/context`).

## What this replaced, and why it could never have worked

Until 2026-09-08 the loader wrote a markdown person-note into `~/.ostler/vault/people` and
waited for "the compiler tick" to lift it into the graph. Nothing on the product does that:
zero non-doc files at CM051 tag v1.0.75 reference that vault, and the only compiler shipped
(`ostler-wiki-compiler`) mounts the stores read-only and writes markdown OUT. The vault is
the compiler's output. `OSTLER_SEED_COMPILE_CMD` therefore had no working value and is gone.
Its verify poll hit `/people/search` unauthenticated and read the 401 as "not found", so it
went red after 180 s whether or not the person existed. "NOT queryable" was a CANNOT-RUN
reported as absence.

## Running it

ON THE BOX (the API binds loopback and rejects non-loopback Host headers):

    python3 gates/seed/load_seed.py                 # exit 0 = seeded and PROVEN readable
    OSTLER_GATE_KNOWN_PERSON="<known_person>" OSTLER_GATE_EXPECT_FACT="<expect_fact>" \
      bash gates/verify_behavioural_acceptance.sh    # the gate, with the fixture's inputs
    python3 gates/seed/load_seed.py --forget        # remove the synthetic person afterwards

Exit codes: `0` seeded and `expect_fact` present in `facts[]`; `1` seeded but the fact is
absent (a real absence); `2` CANNOT-RUN (no token, 401, transport failure, unparseable
response), never reported as absence. The token comes from `OSTLER_SERVICE_TOKEN` or
`OSTLER_SERVICE_TOKEN_PATH` (default `~/.ostler/secrets/service_token`) and is never printed.
Loopback requests never go through a proxy, whatever `http_proxy` says.

`python3 gates/seed/load_seed.py --self-test` runs the loader against an in-process stub
of the two routes with controls both ways (fact missing -> 1, 401 -> 2, refused -> 2,
no token -> 2, confabulation shape -> 2, `--forget` hits the slug). Wired in
`.github/workflows/gates.yml`.

## When you do NOT need this

A box that hydrated real data during install can key the gate off a genuinely present
contact via `OSTLER_GATE_KNOWN_PERSON`. The seed oracle is for the cold, reproducible walk
where there is no real data to lean on. Forget the person afterwards on any box that is
not a throwaway.

## The other write route: preferences

This file is about the PEOPLE route. `preferences/` holds the same discipline
for the PREFERENCE route: two synthetic export files, ingested through the
installer's own preference leg, proved by counting the rows back out of the
graph rather than by reading the ingest's exit code.

    python3 gates/seed/load_preference_seed.py             # seed and prove
    python3 gates/seed/load_preference_seed.py --forget     # remove both rows
    python3 gates/seed/load_preference_seed.py --self-test

Same three exit codes, same meaning. See `preferences/README.md` for the pair
(one row clears the interest-profile confidence floor, one is screened by it),
why the clearing margin is deliberately thin, and why the dates are tokens.
