#!/usr/bin/env bash
# hub_screens_customer_read -- read every Hub screen and every wiki section the
# way a picky customer does, and fail on what they would see (#2534-#2558).
#
# The v1.0.106 QA pass (2026-10-01) found ISO dates, em dashes, internal ids,
# four different people counts, WhatsApp ids shown as phone numbers, a Governor
# that billed Ostler's own VM to "Other apps", three disagreeing copies of
# source status and half-width wiki tables, while hub_screens_render_for_a_customer
# read PASS. That probe asks whether the screens RENDER; this one asks whether
# what they SAY is true and customer-ready. The judge is lib/customer_read.py.
#
# READ-ONLY by construction: every non-GET from the page is aborted and recorded,
# never sent; the Front Page is reached through a shim that answers only
# get_front_page; the box is asked only GETs and file reads. Safe on a box a
# customer is using.
#
# Runs on the WALK DRIVER (Playwright WebKit), forwarding the box's gateway
# (:8000) and Doctor (:8089) over ssh.
set -u
. "$(dirname "$0")/../lib/probe.sh"

PROBE_NAME="hub_screens_customer_read"
PROBE_QUESTION="read as a customer, is every Hub screen and wiki page free of ISO dates, em dashes and internal values, do counts and source statuses agree across screens, are wiki boxes full width, and do the app's own reads succeed?"

_HERE="$(cd "$(dirname "$0")/.." && pwd)"
_PY="${OSTLER_SCREENS_PYTHON:-${HOME}/walkdriver/pwvenv/bin/python}"

self_test() {
    if python3 "${_HERE}/lib/customer_read.py" --self-test; then
        probe_examined 53 "mutated customer-read facts"
        probe_fail "negative control behaved: every known-bad fixture went red by its own assertion, an empty read is CANNOT-RUN, and a silent declared assertion FAILS"
    fi
    probe_examined 53 "mutated customer-read facts"
    probe_pass "SELF-TEST BROKEN: the customer-read judge let a known-bad fixture through (see above)"
}

run_probe() {
    [ -n "${OSTLER_BOX_HOST:-}" ] || probe_cannot_run "OSTLER_BOX_HOST is unset: this probe runs on the walk driver against a box"
    [ -x "${_PY}" ] || probe_cannot_run "no Playwright python at ${_PY} (set OSTLER_SCREENS_PYTHON)"

    local out tokfile feed boxf selff fresh owner_src port dport fwd_pid rc n
    out="$(walk_screens_dir)/customer-read"
    mkdir -p "${out}" || probe_cannot_run "cannot create ${out}"
    tokfile="$(mktemp)"; feed="$(mktemp)"; boxf="$(mktemp)"; selff="$(mktemp)"; fresh="$(mktemp)"
    trap 'rm -f "${tokfile}" "${feed}" "${boxf}" "${selff}" "${fresh}"; [ -n "${fwd_pid:-}" ] && kill "${fwd_pid}" 2>/dev/null' EXIT

    box_run "cat \$HOME/.ostler/secrets/zeroclaw_admin_token" > "${tokfile}" 2>/dev/null
    [ -s "${tokfile}" ] || probe_cannot_run "could not read the box's Hub token over ssh"
    box_run "cat \$HOME/.ostler/editor/front_page.json" > "${feed}" 2>/dev/null
    [ -s "${feed}" ] || probe_note "no front_page.json on the box: the Front Page arms will be CANNOT-RUN"
    # Epoch seconds, read-only: the feed's mtime, the compiled wiki front page's
    # mtime (inside the wiki container) and the box clock. Lets "Needs you now"
    # tolerate the one legitimate lag: a feed refreshed after the wiki compiled,
    # inside the #2633 recompile window.
    box_run "export PATH=/opt/homebrew/bin:/usr/local/bin:\$PATH; printf 'feed %s\\nwiki %s\\nnow %s\\n' \"\$(stat -f %m \$HOME/.ostler/editor/front_page.json 2>/dev/null)\" \"\$(docker exec ostler-wiki-site stat -c %Y /docs/docs/index.md 2>/dev/null)\" \"\$(date +%s)\"" > "${fresh}" 2>/dev/null
    # Ollama's logged model calls vs the Bursar's journal rows over the last hour.
    box_run "/usr/bin/python3 - <<'PY'
import json,re,os,datetime as dt
now=dt.datetime.now(dt.timezone.utc); start=now-dt.timedelta(minutes=60)
off=dt.datetime.now().astimezone().utcoffset(); n=0; j=0
try:
    for l in open(os.path.expanduser('~/.ostler/logs/ollama.log'),errors='replace'):
        m=re.match(r'\[GIN\] (\d{4}/\d\d/\d\d - \d\d:\d\d:\d\d) \| *\d+ \|.*POST +\"/(api/(embed|embeddings|generate|chat)|v1/(embeddings|chat/completions|completions))\"',l)
        if m and dt.datetime.strptime(m.group(1),'%Y/%m/%d - %H:%M:%S').replace(tzinfo=dt.timezone(off))>=start: n+=1
except FileNotFoundError: n=None
for p in [os.path.expanduser('~/.ostler/assistant-config/workspace/state/costs.jsonl')]:
    try:
        for l in open(p):
            try:
                row=json.loads(l); u=row['usage']; ts=u['timestamp']
            except Exception: continue
            if dt.datetime.fromisoformat(ts.replace('Z','+00:00'))>=start:
                # SUM calls, not rows (#2603 follow-up): a rollup row
                # carries usage.calls = the real number of Ollama calls it
                # folded in. An old row with no calls field is one call,
                # the same default the Rust reader uses.
                j+=int(u.get('calls',1) or 1)
    except FileNotFoundError: j=None
print(json.dumps({'ollama_calls':n,'journal_calls':j,'window_min':60}))
PY" > "${boxf}" 2>/dev/null
    [ -s "${boxf}" ] || probe_note "could not count Ollama calls on the box: the Bursar arm will be CANNOT-RUN"
    # The owner's own handles, as install.sh recorded them for the assistant. Read
    # read-only, passed to the judge as a file, hashed there, never written out.
    # THE CONFIGURED OWNER: the identity the install was GIVEN, never a guess.
    # The name install.sh wrote to config/.env (USER_NAME) and to the wiki's
    # operator line, the operator emails, and the assistant's self-handles.
    # Read read-only, passed as a file, hashed by the judge, never written out.
    box_run "sed -n 's/^USER_NAME=//p' \$HOME/.ostler/config/.env; sed -n 's/^WIKI_OPERATOR_NAME=//p; s/^WIKI_OPERATOR_EMAILS=//p' \$HOME/.ostler/.env; /usr/libexec/PlistBuddy -c 'Print :EnvironmentVariables:OSTLER_IMESSAGE_SELF_HANDLES' \$HOME/Library/LaunchAgents/com.creativemachines.ostler.assistant.plist" 2>/dev/null | tr -d '\"' > "${selff}"
    # On a walk box, which owner the walk gave the installer (walk_drive.py
    # writes it): "synthetic" means the owner is the cast name, so the
    # owner-in-People arm cannot measure the product and reads CANNOT-RUN.
    # A walk box from before this marker existed cannot say which owner it was
    # given, so it is treated as unknown (CANNOT-RUN), never as configured.
    owner_src="$(box_run "if [ -s \$HOME/.walk-owner-source ]; then cat \$HOME/.walk-owner-source; elif [ -e \$HOME/.walk-log ]; then echo unknown-walk; fi" | tr -d '[:space:]')"
    [ -s "${selff}" ] || probe_note "could not read the owner's own handles on the box: the owner-in-People arm will be CANNOT-RUN"

    # The box-clock time the contact-cards seed finished (contact_cards_seed.sh).
    # The collector waits for a /api/v1/contacts/diff report built after it.
    seedf="${out}/seed_ts.txt"
    # Three outcomes, not two: ABSENT (rc 4, an older walk box: refreshing-only),
    # READ (rc 0), and COULD NOT LOOK (ssh failure, read error: the duplicate arm
    # is CANNOT-RUN). An empty or unparseable file is judged by customer_read.py.
    seed_unreadable=""
    box_run "if [ -e \$HOME/.walk-contact-cards-seed-ts ]; then cat \$HOME/.walk-contact-cards-seed-ts || exit 3; else exit 4; fi" > "${seedf}"
    seed_rc=$?
    case "${seed_rc}" in
        0)  ;;
        4)  probe_note "no contact-cards seed time on the box: the duplicate-review report is checked for refreshing only, not for staleness" ;;
        *)  seed_unreadable="seed ts unreadable (box command rc=${seed_rc})"
            probe_note "${seed_unreadable}: the duplicate-review arm will be CANNOT-RUN" ;;
    esac

    port="$(( 20000 + RANDOM % 20000 ))"; dport="$(( port + 1 ))"
    ssh -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 \
        -N -L "${port}:127.0.0.1:8000" -L "${dport}:127.0.0.1:8089" "${OSTLER_BOX_HOST}" &
    fwd_pid=$!
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        /usr/bin/curl -s -o /dev/null --noproxy '*' --max-time 2 "http://127.0.0.1:${port}/" && break
        sleep 1
    done

    set -- collect --base "http://127.0.0.1:${port}" --doctor-base "http://127.0.0.1:${dport}" \
        --token-file "${tokfile}" --out "${out}"
    [ -s "${feed}" ] && set -- "$@" --front-page-json "${feed}"
    [ -s "${boxf}" ] && set -- "$@" --box-facts "${boxf}"
    [ -s "${selff}" ] && set -- "$@" --self-handles-file "${selff}"
    [ -s "${fresh}" ] && set -- "$@" --freshness-file "${fresh}"
    [ "${seed_rc}" -eq 0 ] && set -- "$@" --seed-ts-file "${seedf}"
    [ -n "${seed_unreadable}" ] && set -- "$@" --seed-ts-unreadable "${seed_unreadable}"
    [ -n "${owner_src}" ] && set -- "$@" --owner-source "${owner_src}"
    "${_PY}" "${_HERE}/lib/customer_read.py" "$@" | tee "${out}/verdict.txt"
    rc=${PIPESTATUS[0]}
    # A run that printed no assertion row is a FAIL, never a quiet pass.
    # grep -c prints the count (0 included) and exits 1 on zero matches, so an
    # echo-zero fallback printed a SECOND zero ("0\n0"), which made the
    # `[ -gt ]` below a malformed test (v1.0.120 walk). Take the one integer
    # grep printed; exit 1 only means "zero matches". Exit >= 2 is a read error:
    # that is CANNOT-RUN, never a count.
    n="$(/usr/bin/grep -cE '^  (ok|FAIL|CANNOT|N/A|DEFERRED) ' "${out}/verdict.txt")"; grc=$?
    if [ "${grc}" -ge 2 ]; then
        probe_examined 0 "customer-read assertions"
        probe_cannot_run "could not read the customer-read verdict (grep rc=${grc})"
    fi
    probe_examined "${n}" "customer-read assertions"
    [ "${n}" -gt 0 ] || probe_fail "the customer read printed no assertion at all (rc=${rc}); a silent probe is not a pass"
    probe_note "screens and facts: ${out}"
    case "${rc}" in
        0)  if grep -q '^  DEFERRED ' "${out}/verdict.txt"; then
                probe_pass "every non-deferred assertion held and every registered deferred defect occurred exactly as disclosed"
            else
                probe_pass "every screen reads as customer-ready and every cross-screen fact agrees"
            fi ;;
        78) probe_cannot_run "a customer-read assertion could not be measured (see CANNOT lines above)" ;;
        *)  probe_fail "a customer would see something wrong (see FAIL lines above; screenshots in ${out})" ;;
    esac
}

probe_main "$@"
