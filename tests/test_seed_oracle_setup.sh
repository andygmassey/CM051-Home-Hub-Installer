#!/usr/bin/env bash
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
SETUP="$REPO/scripts/box_walk_probes/seed_oracle_setup.py"
BUNDLE="$REPO/scripts/box_walk_probes/fixtures/seed_oracle"
TTY="$REPO/scripts/ttywalk.sh"
RUNNER="$REPO/scripts/box_walk_probes/run_box_walk.sh"
T="$(mktemp -d)" || exit 2
trap 'rm -rf "$T"' EXIT
PASS=0; FAIL=0
ok() { printf 'PASS: %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf 'FAIL: %s\n' "$1"; FAIL=$((FAIL+1)); }
check_rc() {
  local want="$1" label="$2"; shift 2
  "$@" >"$T/out" 2>"$T/err"; local got=$?
  if [ "$got" -eq "$want" ]; then ok "$label"; else bad "$label (rc=$got want=$want): $(tail -2 "$T/err")"; fi
}

SRC="$T/source"
cp -R "$BUNDLE/payload" "$SRC" || exit 2
DEST="$T/scratch/seed-oracle"
check_rc 0 "valid pinned source stages" python3 "$SETUP" stage --source "$SRC" --destination "$DEST" --scratch-root "$T/scratch"
check_rc 0 "published copy re-verifies" python3 "$SETUP" verify --source "$DEST"

printf x >> "$DEST/load_seed.py"
check_rc 2 "negative control: a corrupted published file is refused" python3 "$SETUP" verify --source "$DEST"
check_rc 0 "setup repairs a corrupted destination from verified source" python3 "$SETUP" stage --source "$SRC" --destination "$DEST" --scratch-root "$T/scratch"
check_rc 0 "repaired destination verifies" python3 "$SETUP" verify --source "$DEST"

before="$(shasum -a 256 "$DEST/load_seed.py" | awk '{print $1}')"
printf x >> "$SRC/load_seed.py"
check_rc 2 "negative control: a corrupted source cannot replace a good destination" python3 "$SETUP" stage --source "$SRC" --destination "$DEST" --scratch-root "$T/scratch"
after="$(shasum -a 256 "$DEST/load_seed.py" | awk '{print $1}')"
if [ "$before" = "$after" ]; then ok "failed setup leaves the last good destination byte-identical"; else bad "failed setup changed the last good destination"; fi
cp "$BUNDLE/payload/load_seed.py" "$SRC/load_seed.py"
rm "$SRC/seed_fixture.json"
check_rc 2 "negative control: a missing source file is refused" python3 "$SETUP" stage --source "$SRC" --destination "$DEST" --scratch-root "$T/scratch"
cp "$BUNDLE/payload/seed_fixture.json" "$SRC/seed_fixture.json"
printf '{}\n' > "$SRC/unexpected.json"
check_rc 2 "negative control: an extra source file is refused" python3 "$SETUP" stage --source "$SRC" --destination "$DEST" --scratch-root "$T/scratch"
rm "$SRC/unexpected.json"
ln -s /etc/passwd "$SRC/escape"
check_rc 2 "negative control: a source symlink is refused" python3 "$SETUP" stage --source "$SRC" --destination "$DEST" --scratch-root "$T/scratch"
rm "$SRC/escape"
check_rc 2 "destination cannot escape the scratch root" python3 "$SETUP" stage --source "$SRC" --destination "$T/outside" --scratch-root "$T/scratch"
mv "$DEST" "$T/scratch/seed-real"
ln -s "$T/scratch/seed-real" "$DEST"
check_rc 2 "negative control: a destination symlink is refused" python3 "$SETUP" stage --source "$SRC" --destination "$DEST" --scratch-root "$T/scratch"
rm "$DEST"
mv "$T/scratch/seed-real" "$DEST"
check_rc 0 "refused destination symlink leaves the real oracle intact" python3 "$SETUP" verify --source "$DEST"

if grep -q 'seed_oracle_setup.py.*stage' "$TTY" && grep -q 'export OSTLER_SEED_DIR' "$TTY"; then ok "ttywalk stages and exports the oracle"; else bad "ttywalk is not wired to stage and export the oracle"; fi
stage_line="$(grep -n 'seed_oracle_setup.py.*stage' "$TTY" | head -1 | cut -d: -f1)"
ssh_line="$(grep -n '^SSH=' "$TTY" | head -1 | cut -d: -f1)"
if [ -n "$stage_line" ] && [ -n "$ssh_line" ] && [ "$stage_line" -lt "$ssh_line" ]; then ok "oracle setup precedes every ssh and destructive walk step"; else bad "oracle setup is not before SSH (stage=$stage_line ssh=$ssh_line)"; fi
if grep -qF 'if [[ "$REPORT_ONLY" -eq 0 ]]; then' "$TTY"; then ok "no-record live probes still stage the oracle before SSH"; else bad "no-record mode can bypass oracle setup"; fi
if grep -q 'seed_oracle_setup.py' "$RUNNER"; then ok "probe runner re-verifies the oracle"; else bad "probe runner does not re-verify the oracle"; fi

source_commit="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["source_commit"])' "$BUNDLE/manifest.json")"
check_rc 0 "scripted regeneration reproduces fixtures, expectations and pins" \
  python3 "$REPO/scripts/box_walk_probes/regenerate_seed_oracle.py" \
  --source "$BUNDLE/payload" --source-commit "$source_commit" --output "$BUNDLE" --check

python3 - "$BUNDLE" <<'PY'
import json,sys
from pathlib import Path
root=Path(sys.argv[1]); d=json.loads((root/'manifest.json').read_text())
assert d['byte_identical_to_source'] is False
assert d['provenance'] == 'schema and generator derived from OS003; bytes synthetic and scanner-clean; pinned by SHA-256 in CM051'
assert len(d['files']) == 6
assert all(len(v) == 64 for v in d['files'].values())
payload=root/'payload'
stream=json.loads((payload/'preferences/exports/StreamingHistory0.json').read_text())
pref=json.loads((payload/'preferences/preference_fixture.json').read_text())
rows={r['parser']:r for r in pref['expect_rows']}
assert rows['SpotifyParser']['subject'] == stream[0]['artistName']+' - '+stream[0]['trackName']
personal=(payload/'preferences/exports/personalization.js').read_text()
prefix='window.YTD.personalization.part0 = '
interest=json.loads(personal[len(prefix):])[0]['p13nData']['interests']['interests'][0]['name']
assert rows['TwitterParser']['subject'] == interest
assert pref['plays'] == len(stream)
assert pref['graph_readback']['post_count'] == len(pref['expect_rows'])
person=json.loads((payload/'seed_fixture.json').read_text())
assert person['gate']['known_person'] == person['person']['display_name']
assert any(person['gate']['expect_fact'] in f.get('sentence','') for f in person['person']['facts'])
PY
if [ $? -eq 0 ]; then ok "manifest provenance and all generated probe expectations agree with the new bytes"; else bad "manifest or generated probe expectations are invalid"; fi

printf '%s passed, %s failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
