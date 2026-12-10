#!/usr/bin/env python3
import json
import os
import sys
import tempfile
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(os.path.dirname(HERE), "scripts", "box_walk_probes", "lib")
EXPECTED = os.path.join(os.path.dirname(HERE), "scripts", "box_walk_probes", "fixtures",
                        "data_conservation", "expected.json")
sys.path.insert(0, LIB)
import data_conservation as dc

fails = []


def check(label, ok):
    print(("  ok    " if ok else "  FAIL  ") + label)
    if not ok:
        fails.append(label)


def people_counts_doc():
    return {
        "schema": 1,
        "loaded": 95,
        "rendered": 90,
        "skipped": {"empty_profile": 3, "org_as_person": 2, "junk_single_token": 0},
        "merged": {"fold_people": 5, "graph_merged_into": 3, "graph_merged_into_non_person": 8},
    }


with tempfile.TemporaryDirectory() as tmp:
    people_dir = os.path.join(tmp, "People")
    os.makedirs(people_dir)
    with open(os.path.join(people_dir, "_people_counts.json"), "w") as fh:
        json.dump(people_counts_doc(), fh)
    facts = {}
    with patch.object(dc, "WIKI_DIR", tmp):
        dc.collect_people_counts(facts, {})
    check("collector imports the declared non-Person merge count",
          facts.get("cnt.merged.graph_merged_into_non_person") == 8)

    facts = {"g.person.identities": 100}
    with patch.object(dc, "WIKI_DIR", tmp), patch.object(dc, "PEOPLE_COUNTS_LAG_WAIT_S", 0):
        dc.collect_people_counts(facts, {})
        dc.collect_people_identities(facts, {}, {})
    check("identity counts are admitted when graph = loaded + folded",
          facts.get("cnt.identities.loaded") == 95)

    with open(os.path.join(people_dir, "_people_counts.json"), "w") as fh:
        json.dump(dict(people_counts_doc(), loaded=90), fh)
    facts = {"g.person.identities": 100}
    with patch.object(dc, "WIKI_DIR", tmp), patch.object(dc, "PEOPLE_COUNTS_LAG_WAIT_S", 0):
        dc.collect_people_counts(facts, {})
        dc.collect_people_identities(facts, {}, {})
    check("a stale identity snapshot is NOT-MEASURED, never LOST or PASS",
          "cnt.identities.loaded" not in facts and facts.get("cnt.loaded") == 90)

rows = json.load(open(EXPECTED))["profiles"]["chain"]["rows"]
vector_row = next(r for r in rows if r.get("id") == "people/vectors")
identity_row = next(r for r in rows if r.get("id") == "people/identities")
check("identity row reads the converged snapshot fact",
      identity_row["facts"]["stored"] == "cnt.identities.loaded")
check("vector row reads writer-eligible totals, not all named graph people",
      vector_row["facts"]["in"] == "people_index.total")
check("vector backlog is an explicit measured exclusion",
      any(x.get("fact") == "people_index.backlog" for x in vector_row.get("exclusions", [])))

state = {"phase": "done", "total": 11376, "backlog": 0}
facts = {}
with patch.object(dc, "_read_people_index", return_value=state), \
     patch.object(dc, "_qdrant_points", return_value=11376), \
     patch.object(dc, "PEOPLE_LAG_WAIT_S", 0):
    dc.collect_people_vectors(facts, {}, {})
check("writer-eligible service exclusions do not manufacture vector loss",
      facts.get("q.people.total") == 11376 and facts.get("people_index.total") == 11376)
check("the real service-exclusion shape adjudicates CONSERVED",
      dc.adjudicate_row(vector_row, facts)["verdict"] == "CONSERVED")

state = {"phase": "done", "total": 105, "backlog": 5}
facts = {}
with patch.object(dc, "_read_people_index", return_value=state), \
     patch.object(dc, "_qdrant_points", return_value=100), \
     patch.object(dc, "PEOPLE_LAG_WAIT_S", 0):
    dc.collect_people_vectors(facts, {}, {})
check("writer-reported backlog is carried into adjudication",
      dc.adjudicate_row(vector_row, facts)["verdict"] == "EXPLAINED")

facts = {}
with patch.object(dc, "_read_people_index", return_value=state), \
     patch.object(dc, "_qdrant_points", return_value=101), \
     patch.object(dc, "PEOPLE_LAG_WAIT_S", 0):
    dc.collect_people_vectors(facts, {}, {})
check("a moving or surplus vector snapshot is withheld at the bound",
      "q.people.total" not in facts and "people_index.total" not in facts)

facts = {}
with patch.object(dc, "_read_people_index", return_value={}), \
     patch.object(dc, "_qdrant_points", return_value=100), \
     patch.object(dc, "PEOPLE_LAG_WAIT_S", 0):
    dc.collect_people_vectors(facts, {}, {})
check("missing writer state cannot produce a vector PASS",
      "q.people.total" not in facts)

preference_doc = {
    "schema": 1,
    "complete": True,
    "total": 4,
    "groups": {
        "source=apple|category=music": {
            "stored": 3, "denied": 1, "reasons": {"subject_is_an_email_reply_forward": 1},
        },
        "source=csv|category=food": {
            "stored": 1, "denied": 1, "reasons": {"generic_csv_fallback_parser": 1},
        },
    },
}
with tempfile.TemporaryDirectory() as tmp:
    pref_dir = os.path.join(tmp, "Preferences")
    os.makedirs(pref_dir)
    with open(os.path.join(pref_dir, "_preference_counts.json"), "w") as fh:
        json.dump(preference_doc, fh)
    facts = {
        "q.preferences.total": 4,
        "q.preferences.source=apple|category=music": 3,
        "q.preferences.source=csv|category=food": 1,
    }
    with patch.object(dc, "WIKI_DIR", tmp):
        dc.collect_preference_counts(facts, {})
    check("converged product census supplies measured preference exclusions",
          facts.get("w.denied.preferences.source=apple|category=music") == 1
          and facts.get("w.denied_reason.preferences.subject_is_an_email_reply_forward|source=apple|category=music") == 1)

    facts = {
        "q.preferences.total": 4,
        "q.preferences.source=apple|category=music": 2,
        "q.preferences.source=csv|category=food": 1,
    }
    with patch.object(dc, "WIKI_DIR", tmp):
        dc.collect_preference_counts(facts, {})
    check("stale product census cannot supply an exclusion",
          not any(k.startswith("w.denied") for k in facts))

    with open(os.path.join(pref_dir, "_preference_counts.json"), "w") as fh:
        json.dump(dict(preference_doc, complete=False), fh)
    facts = {
        "q.preferences.total": 4,
        "q.preferences.source=apple|category=music": 3,
        "q.preferences.source=csv|category=food": 1,
    }
    with patch.object(dc, "WIKI_DIR", tmp):
        dc.collect_preference_counts(facts, {})
    check("incomplete product census stays unmeasured",
          not any(k.startswith("w.denied") for k in facts))

print("FAIL: " + "; ".join(fails) if fails else "PASS")
sys.exit(1 if fails else 0)
