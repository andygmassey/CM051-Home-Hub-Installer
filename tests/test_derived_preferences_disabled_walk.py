#!/usr/bin/env python3
import copy
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(ROOT, "scripts", "box_walk_probes", "lib")
sys.path.insert(0, LIB)

import derived_preferences_reach as reach
import smart_prefs as smart
import walk134_judges as themes

failures = []


def check(condition, label):
    print(("  PASS " if condition else "  FAIL ") + label)
    if not condition:
        failures.append(label)


def verdict(rows):
    return smart.report_quiet(rows)


def disabled_served():
    return {
        "scheduled": False,
        "status": {"present": True, "outcome": "disabled", "reason": "Derived preferences are disabled in this release."},
        "route": {"status": 200, "degraded": False, "items": 0, "disabled": True,
                  "disabled_reason": "Derived preferences are disabled in this release.", "still_learning": False},
    }


def disabled_reach():
    return {
        "route": {"status": 200, "degraded": False, "items": 0, "labels": 0, "disabled": True,
                  "disabled_reason": "Derived preferences are disabled in this release.", "still_learning": False},
        "derive": {"completed_pass": False, "outcome": "disabled"},
        "digest": {"present": True, "declares_disabled": True},
        "chat": {"answered": True, "says_disabled": True, "claims_preferences": False},
    }


runs = smart._good_runs()
runs["scheduled"] = False
runs["status"] = {"present": True, "outcome": "disabled", "reason": "Derived preferences are disabled in this release."}
check(verdict(smart.judge_runs(runs)) == smart.EX_PASS, "disabled scheduler and status are accepted")
mutant = copy.deepcopy(runs)
mutant["scheduled"] = True
check(verdict(smart.judge_runs(mutant)) == smart.EX_FAIL, "disabled release with a live schedule stays red")
mutant = copy.deepcopy(runs)
mutant["status"]["outcome"] = "written"
check(verdict(smart.judge_runs(mutant)) == smart.EX_FAIL, "disabled release claiming a derive pass stays red")

served = disabled_served()
for name in ("derived_preferences_breadth", "derived_preferences_dislike", "derived_preferences_not_others"):
    check(verdict(smart.JUDGES[name](copy.deepcopy(served))) == smart.EX_PASS, name + " proves the disabled state")
check(verdict(smart.judge_brief({"served": copy.deepcopy(served)})) == smart.EX_PASS,
      "the brief probe proves the disabled state without creating a job")
for label, mutate in (
    ("items served", lambda f: f["route"].update(items=1)),
    ("degraded", lambda f: f["route"].update(degraded=True)),
    ("still learning", lambda f: f["route"].update(still_learning=True)),
    ("schedule present", lambda f: f.update(scheduled=True)),
    ("status not disabled", lambda f: f["status"].update(outcome="written")),
    ("route flag absent", lambda f: f["route"].update(disabled=False)),
):
    mutant = copy.deepcopy(served)
    mutate(mutant)
    check(verdict(smart.judge_breadth(mutant)) == smart.EX_FAIL, "disabled route mutant stays red: " + label)

facts = disabled_reach()
check(reach.report(reach.judge(copy.deepcopy(facts))) == 0, "route, digest and chat all disclose disabled")
for label, mutate in (
    ("items served", lambda f: f["route"].update(items=1)),
    ("still learning", lambda f: f["route"].update(still_learning=True)),
    ("digest omits disabled", lambda f: f["digest"].update(declares_disabled=False)),
    ("chat omits disabled", lambda f: f["chat"].update(says_disabled=False)),
    ("chat claims preferences", lambda f: f["chat"].update(claims_preferences=True)),
    ("status not disabled", lambda f: f["derive"].update(outcome="written")),
):
    mutant = copy.deepcopy(facts)
    mutate(mutant)
    check(reach.report(reach.judge(mutant)) != 0, "disabled reach mutant stays red: " + label)
check(reach.report(reach.judge(reach._good())) == 0, "the enabled positive control still passes")
honest_absence = disabled_reach()
honest_absence["chat"].update(says_disabled=False, honest_absence=True)
check(reach.report(reach.judge(honest_absence)) == 0, "an honest no-evidence answer passes without a disabled claim")

raw = 'HTTP/1.1 200 OK\nContent-Type: application/json\n\n{"items": [], "degraded": false, "disabled": true, "disabled_reason": "Derived preferences are disabled in this release."}'
check(themes.judge_themes(raw)[0] == themes.PASS, "the derived route accepts explicit disabled")
check(themes.judge_themes(raw.replace('"items": []', '"items": [{"name": "x"}]'))[0] == themes.FAIL,
      "disabled route serving an item stays red")
check(themes.judge_themes(raw.replace('"disabled_reason": "Derived preferences are disabled in this release."',
                                      '"disabled_reason": "x", "still_learning": {"text": "Still learning"}'))[0] == themes.FAIL,
      "disabled route claiming still learning stays red")

print("%d failure(s)" % len(failures))
sys.exit(1 if failures else 0)
