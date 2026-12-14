#!/usr/bin/env python3
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "box_walk_probes", "lib"))
import hub_screens as screens


class Frame:
    url = "http://127.0.0.1:8000/wiki"


class Element:
    def content_frame(self):
        return Frame()


class Page:
    def __init__(self, found):
        self.found = found
        self.selectors = []

    def query_selector(self, selector):
        self.selectors.append(selector)
        return Element() if self.found else None


failures = []
page = Page(True)
element, frame = screens.signed_wiki_frame(page)
if element is None or frame is None or frame.url != "http://127.0.0.1:8000/wiki":
    failures.append("the final /wiki frame URL must be accepted")
if page.selectors != [screens.SIGNED_WIKI_IFRAME]:
    failures.append("the collector must select the signed iframe directly")
if screens.signed_wiki_frame(Page(False)) != (None, None):
    failures.append("a sessionless frame must not be accepted")
for failure in failures:
    print("FAIL", failure)
print("%d failure(s)" % len(failures))
sys.exit(1 if failures else 0)
