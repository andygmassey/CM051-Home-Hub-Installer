#!/usr/bin/env python3
"""Every Hub browser activation must work when synthetic pointer input is refused.

The real helpers run in Chromium against synthetic links, buttons and the
GovernorWelcomeModal. Locator.click and ElementHandle.click are replaced with a
control that always raises, so only visible/topmost focused-Enter activation can
pass. The asked-person and Not me paths in hub_screens are exercised too.

Cases cover both welcome buttons, delayed appearance, absent and stuck modals,
full failure evidence, Data sources tab, asked-person links and the Not me
element handle. An AST control proves neither browser library retains a raw
pointer-click call site.

CUSTOMER_READ_SUBJECT and HUB_SCREENS_SUBJECT select pre-repair copies for the
fail-before control: raw pointer paths are refused and the AST check names them.

Exit: 0 holds | 1 broken | 2 CANNOT RUN
"""
import importlib.util
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SUBJ = os.environ.get("CUSTOMER_READ_SUBJECT") or os.path.join(HERE, "..", "scripts", "box_walk_probes", "lib", "customer_read.py")
try:
    from playwright.sync_api import ElementHandle, Locator, sync_playwright
except ImportError as exc:
    print("CANNOT RUN: no Playwright (%s)" % exc)
    sys.exit(2)

spec = importlib.util.spec_from_file_location("customer_read_subject", SUBJ)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

HUB_SUBJ = os.environ.get("HUB_SCREENS_SUBJECT") or os.path.join(HERE, "..", "scripts", "box_walk_probes", "lib", "hub_screens.py")
hub_spec = importlib.util.spec_from_file_location("hub_screens_subject", HUB_SUBJ)
hub_mod = importlib.util.module_from_spec(hub_spec)
hub_spec.loader.exec_module(hub_mod)

NAV = '<nav><a id="home" href="#went" onkeydown="window.__navKey=event.key" onclick="window.__went=true;window.__navClickDetail=event.detail">Home</a></nav>'
COVER = ('<div role="dialog" aria-modal="true" aria-labelledby="governor-welcome-title" '
         'style="position:fixed;left:0;top:0;width:100%;height:100%;z-index:1000;background:rgba(0,0,0,.35)">'
         '<div style="position:relative;margin:80px auto;width:400px;background:#fff;padding:20px">')
H1 = '<h1 id="governor-welcome-title">Synthetic welcome</h1>'
CLOSE_JS = "window.__closedBy=%s;this.closest('[role=dialog]').remove()"
X_BTN = '<button aria-label="Close welcome" onclick="' + CLOSE_JS % "'x'" + '">x</button>'
NOTNOW = '<button onclick="' + CLOSE_JS % "'notnow'" + '">Not now</button>'
OPEN_GOV = '<button onclick="window.__closedBy=\'open\'">Open Governor</button>'
END = "</div></div>"

PAGES = {
    "both": "<!doctype html><body>" + NAV + COVER + X_BTN + H1 + OPEN_GOV + NOTNOW + END,
    "x_only": "<!doctype html><body>" + NAV + COVER + X_BTN + H1 + END,
    "none": "<!doctype html><body>" + NAV,
    "unknown_button": "<!doctype html><body>" + NAV + COVER + H1 + '<button>Whatever</button>' + END,
    "stuck": "<!doctype html><body>" + NAV + COVER + H1 + '<button onclick="window.__closedBy=\'stuck\'">Not now</button>' + END,
    "delayed": "<!doctype html><body>" + NAV.replace('id="home"', 'id="home" style="visibility:hidden"') + '<script>setTimeout(() => { document.body.insertAdjacentHTML("beforeend", ' + repr(COVER + H1 + NOTNOW + END) + '); }, 200); setTimeout(() => { document.getElementById("home").style.visibility="visible"; }, 300);</script>',
    "covered": "<!doctype html><body>" + NAV + '<div style="position:fixed;inset:0;z-index:1000">Synthetic blocker</div>',
}

fail = 0


def check(label, ok, detail=""):
    global fail
    print("  %s  %s%s" % ("ok  " if ok else "FAIL", label, "" if ok else "  [" + detail[-300:].replace("\n", " | ") + "]"))
    fail += 0 if ok else 1


def run(page, out, key):
    page.set_content(PAGES[key])
    page.wait_for_timeout(150)
    try:
        mod.click_target(page, "a#home", out, key, [], timeout_ms=2500)
        return ""
    except Exception as exc:
        return str(exc)


def run_hub(page, out, key):
    page.set_content(PAGES[key])
    page.wait_for_timeout(150)
    try:
        console = ["error: /wiki/s/synthetic-session/?token=synthetic-token",
                   "pageerror: /People/synthetic-person/"]
        hub_mod.click_navigation(page, "a#home", out, key, console, timeout_ms=2500)
        return ""
    except Exception as exc:
        return str(exc)


scrubbed = getattr(mod, "click_error_text", str)(RuntimeError(
    '/wiki/s/synthetic-session/ and /People/synthetic-person/?token=synthetic-token'))
check("full click errors redact sessions, person slugs and URL tokens",
      "synthetic-session" not in scrubbed and "synthetic-person" not in scrubbed
      and "synthetic-token" not in scrubbed and "/wiki/s/<redacted>/" in scrubbed,
      scrubbed)


original_locator_click = Locator.click
original_element_click = ElementHandle.click


def refuse_pointer_input(*args, **kwargs):
    raise RuntimeError("synthetic pointer input refused; keyboard activation is required")


Locator.click = refuse_pointer_input
ElementHandle.click = refuse_pointer_input

with sync_playwright() as pw, tempfile.TemporaryDirectory() as out:
    try:
        browser = pw.chromium.launch(headless=True)
    except Exception as exc:
        print("CANNOT RUN: chromium would not launch (%s)" % str(exc)[:160])
        sys.exit(2)
    page = browser.new_page(viewport={"width": 800, "height": 600})

    err = run(page, out, "both")
    check("modal present: keyboard navigation succeeds", err == "", err)
    check("modal present: closed by a focused-Enter activation on its own 'Not now' button",
          page.evaluate("window.__closedBy") == "notnow", str(page.evaluate("window.__closedBy")))
    check("modal present: the dialog is gone and navigation landed",
          page.locator('[role="dialog"]').count() == 0 and page.evaluate("window.__went === true"))
    check("link activation is focused Enter, not synthetic pointer input",
          page.evaluate("window.__navKey") == "Enter" and page.evaluate("window.__navClickDetail") == 0)

    err = run(page, out, "x_only")
    check("only the corner X present: keyboard navigation succeeds", err == "", err)
    check("only the corner X present: dismissed through 'Close welcome'", page.evaluate("window.__closedBy") == "x")

    err = run(page, out, "delayed")
    check("delayed modal: keyboard navigation succeeds", err == "", err)
    check("delayed modal: dismissed through focused Enter on 'Not now' and nav landed",
          page.evaluate("window.__closedBy") == "notnow" and page.evaluate("window.__went === true"))

    err = run(page, out, "none")
    check("control, no modal: keyboard navigation succeeds", err == "", err)
    check("control, no modal: focused Enter landed without pointer input",
          page.evaluate("window.__went === true") and page.evaluate("window.__navKey") == "Enter"
          and page.evaluate("window.__navClickDetail") == 0)
    if hasattr(mod, "dismiss_welcome_modal"):
        check("control, no modal: reports 'absent'", mod.dismiss_welcome_modal(page) == "absent")

    err = run(page, out, "unknown_button")
    check("modal with no known button fails loud, naming it", "no button named" in err, err)

    err = run(page, out, "stuck")
    check("modal that does not close fails loud ('still open')", "still open" in err, err)

    err = run_hub(page, out, "none")
    check("navigation diagnostics preserve the no-modal click", err == "", err)
    err = run_hub(page, out, "covered")
    error_path = os.path.join(out, "covered-error.txt")
    shot_path = os.path.join(out, "cr-click-timeout-covered.png")
    console_path = os.path.join(out, "cr-click-timeout-covered-console.txt")
    check("covered navigation names the full error file", error_path in err, err)
    check("covered navigation writes full error, screenshot and console evidence",
          all(os.path.isfile(p) for p in (error_path, shot_path, console_path)))
    if os.path.isfile(error_path):
        full_error = open(error_path, encoding="utf-8").read()
        check("full navigation error keeps the pre-activation assertion and covering element",
              "not visible, enabled, in viewport and topmost" in full_error and "covered_by=div" in full_error,
              full_error)
    if os.path.isfile(console_path):
        console_evidence = open(console_path, encoding="utf-8").read()
        check("console and pageerror evidence redact sessions, tokens and person slugs",
              "synthetic-session" not in console_evidence
              and "synthetic-token" not in console_evidence
              and "synthetic-person" not in console_evidence
              and "/wiki/s/<redacted>/" in console_evidence
              and "/People/<redacted>/" in console_evidence,
              console_evidence)

    page.set_content('''<button id="sources" onkeydown="window.__buttonKey=event.key" onclick="window.__buttonClicks=(window.__buttonClicks||0)+1;window.__buttonDetail=event.detail">Data sources</button>''')
    button_error = ""
    try:
        target = page.locator("#sources")
        if hasattr(mod, "activate_element_with_keyboard"):
            mod.activate_element_with_keyboard(target, "Data sources tab", timeout_ms=2500)
        else:
            target.click(timeout=2500)
    except Exception as exc:
        button_error = str(exc)
    check("Data sources tab activates while every pointer click is refused", button_error == "", button_error)
    check("Data sources tab uses focused Enter with keyboard-generated click detail zero",
          page.evaluate("window.__buttonKey") == "Enter" and page.evaluate("window.__buttonClicks") == 1
          and page.evaluate("window.__buttonDetail") == 0)

    page.set_content('''<main><a href="/People/jane-doe/" onkeydown="window.__personKey=event.key" onclick="event.preventDefault();window.__personOpened=true;window.__personDetail=event.detail">Jane Doe</a></main>''')
    person_error = ""
    try:
        person_opened = hub_mod.click_own_person_link(page, "Jane Doe")
    except Exception as exc:
        person_opened, person_error = False, str(exc)
    check("asked-person link activates while every pointer click is refused",
          person_opened and person_error == "" and page.evaluate("window.__personOpened === true"), person_error)
    check("asked-person link uses focused Enter with keyboard-generated click detail zero",
          page.evaluate("window.__personKey") == "Enter" and page.evaluate("window.__personDetail") == 0)

    page.set_content('''<button id="notme" onkeydown="window.__notMeKey=event.key" onclick="window.__notMeDetail=event.detail">Not me</button>''')
    notme_error = ""
    try:
        target = page.wait_for_selector("#notme", timeout=2500)
        if hasattr(mod, "activate_element_with_keyboard"):
            mod.activate_element_with_keyboard(target, "Not me button", timeout_ms=2500)
        else:
            target.click(timeout=2500)
    except Exception as exc:
        notme_error = str(exc)
    check("Not me element handle activates while every pointer click is refused", notme_error == "", notme_error)
    check("Not me uses focused Enter with keyboard-generated click detail zero",
          page.evaluate("window.__notMeKey") == "Enter" and page.evaluate("window.__notMeDetail") == 0)
    browser.close()

Locator.click = original_locator_click
ElementHandle.click = original_element_click

import ast
for source_path in (SUBJ, HUB_SUBJ):
    tree = ast.parse(open(source_path, encoding="utf-8").read(), filename=source_path)
    raw_clicks = [node.lineno for node in ast.walk(tree)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "click"]
    check("no raw pointer activation remains in %s" % os.path.basename(source_path), not raw_clicks, str(raw_clicks))

hub_source = open(HUB_SUBJ, encoding="utf-8").read()
nav_source = hub_source.split("def nav(", 1)[1].split("# -- wiki", 1)[0]
check("hub screen navigation uses the diagnostic wrapper",
      "click_navigation(page," in nav_source)

print("%s" % ("FAIL" if fail else "all hold"))
sys.exit(1 if fail else 0)
