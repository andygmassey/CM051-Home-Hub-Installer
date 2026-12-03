#!/usr/bin/env bash
# tests/test_rollforward_registry_pin.sh
# ============================================================================
# The vendored rollforward gate and defect registry must be byte-identical to
# the OS003 commit cuts/REGISTRY_PIN names.
#
# WHY. CM051 #540 vendored bin/rollforward_gate.sh out of OS003 with nothing
# holding the copy to its source, and it drifted 239 diff lines behind: no
# outbound redactor, no claim-coverage pass, and a parse bug OS003 had already
# fixed. It also arrived without cuts/DEFECTS_ROLLFORWARD.md, the file the
# runner reads, so cut.yml's pre-signing gate could not have passed on any tag.
#
# A vendored copy with no pin is a fork nobody declared. This makes the fork
# fail loudly, at PR time, in the repo that holds the copy.
#
# WHAT THIS PROVES, AND WHAT IT CANNOT
#   PROVES:  the four vendored files match the hashes recorded in REGISTRY_PIN,
#            and the pin names a specific OS003 commit.
#   CANNOT:  that the named commit is still OS003's HEAD. CM051's GITHUB_TOKEN
#            cannot read OS003 and there is no cross-repo token, so freshness
#            is an OPERATOR check -- run scripts/sync_rollforward_registry.sh
#            --check before tagging. Stated here rather than left implied,
#            because a gate that is quiet about its blind spot gets read as
#            covering it.
# ============================================================================
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PIN="$HERE/cuts/REGISTRY_PIN"
fails=0
pass() { printf '  \033[0;32mPASS\033[0m  %s\n' "$1"; }
fail() { printf '  \033[0;31mFAIL\033[0m  %s\n' "$1"; fails=$((fails + 1)); }

echo "vendored rollforward gate: pinned to OS003"

if [ ! -f "$PIN" ]; then
	fail "cuts/REGISTRY_PIN is missing -- the vendored copy has no declared source"
	echo "Run scripts/sync_rollforward_registry.sh to create it."
	exit 1
fi

os003_sha="$(awk -F'\t' '$1 == "os003_sha" {print $2}' "$PIN")"
if [ -n "$os003_sha" ] && [ "${#os003_sha}" -eq 40 ]; then
	pass "pin names an OS003 commit (${os003_sha:0:8})"
else
	fail "pin has no usable os003_sha -- provenance is not recorded"
fi

# Every file the pin lists must exist and hash to the recorded value.
listed=0
while IFS=$'\t' read -r path want; do
	case "$path" in ''|\#*|os003_*) continue ;; esac
	listed=$((listed + 1))
	if [ ! -f "$HERE/$path" ]; then
		fail "$path is pinned but ABSENT from this repo"
		continue
	fi
	got="$(shasum -a 256 "$HERE/$path" | awk '{print $1}')"
	if [ "$got" = "$want" ]; then
		pass "$path matches the pin"
	else
		# DO NOT NAME A DIRECTION THIS CHECK CANNOT KNOW.
		#
		# This used to read "fix it in OS003 and re-sync, do not edit the copy",
		# which assumes the vendored copy is the stale side. It is not always.
		# Measured 2026-08-15: the vendored registry was 10,381 words AHEAD of
		# the OS003 original and held gate `v1018-D008`, which OS003 did not have
		# at all. Following that advice would have deleted both.
		#
		# The mirror case is real too, and is why the advice was written: the
		# header of cuts/REGISTRY_PIN records CM051 once running "a rollforward
		# gate 239 diff lines behind the original". Both directions have
		# happened, and a hash comparison cannot tell them apart -- it only knows
		# the two differ.
		#
		# So report the fact and hand the reader the command that establishes the
		# direction, rather than asserting one.
		fail "$path DIFFERS from the pin"
		echo "        pinned ${want:0:16}...  actual ${got:0:16}..."
		echo ""
		echo "        This says the two DIFFER. It does NOT say which is right,"
		echo "        and this check cannot know. Establish that before acting:"
		echo ""
		echo "          diff \"\${OS003_DIR:-\$HOME/Developer/OS003-Ostler-Release}/$path\" \"$HERE/$path\""
		echo ""
		echo "        If OS003 is ahead, re-sync and re-pin."
		echo "        If the vendored copy is ahead, port those changes UP to"
		echo "        OS003 first -- a re-sync would delete them. scripts/"
		echo "        sync_rollforward_registry.sh now refuses in that case."
		echo "        If the copy was edited in place and the change is correct,"
		echo "        land it in OS003 and re-pin so the two agree again."
	fi
done < "$PIN"

# A pin listing nothing would pass every check above while asserting nothing --
# the vacuous-green shape. Require the full set.
if [ "$listed" -eq 4 ]; then
	pass "pin covers all 4 vendored files"
else
	fail "pin lists $listed file(s), expected 4 -- an under-populated pin passes vacuously"
fi

# ---------------------------------------------------------------------------
# THE NEWEST CUT MANIFEST MUST PAIR WITH A RESOLVABLE cut.env -- READ FROM THE
# TAG OBJECT, NEVER FROM MAIN'S WORKING TREE.
#
# THE DEFECT THIS SECTION CAUGHT ON 2026-08-13: cut.yml demands two files of a
# tag and they lived in different repos, so 'rollforward_gate.sh --cut <TAG>'
# could not resolve for ANY tag. The v1.0.24 tag push died on it, the cut job
# was SKIPPED, and nothing was signed.
#
# THE SECOND DEFECT, measured 2026-12-03 on origin/main 22ed2d51c: this
# section used to require cuts/<newest>/cut.env IN MAIN'S WORKING TREE. But a
# cut record lives on its cut branch until the tag exists: cut-manifests/
# v1.0.136.yaml is on main while v1.0.136 is an OPEN, HELD cut whose cut.env
# exists only on cut/v1.0.136 (#3645, DO NOT MERGE), so every unrelated PR
# went red on a state that is correct by design. A held, untagged cut is not
# a broken tagged release.
#
# SO THE PREDICATE IS NOW SCOPED TO TAGGED CUTS, and it reads the tag OBJECT:
#
#   * The newest manifest with no tag ref is OPEN/UNTAGGED: reported as such,
#     never required to have cut.env on main, and NEVER a failure by itself.
#   * The newest manifest that HAS a tag ref is validated: its cut.env must
#     exist IN THE TAG OBJECT ('git show <tag>:cuts/<version>/cut.env') and
#     both pins (DAEMON_COMMIT, CM051) must be present and non-empty. This is
#     the same pairing the tag-time gate enforces, so the check still means
#     something on every PR.
#   * A TAGGED manifest with no cut.env in its tag object is a FAIL. A cut.env
#     with an empty pin is a FAIL. No tagged manifest at all, or tag evidence
#     that cannot be read, is CANNOT-RUN with a NONZERO exit -- never PASS,
#     and there is no blanket skip and no CANNOT-RUN with exit 0.
#
# The controls below prove every one of those arms before the real check runs.
_pair_newest_cut() {
	local root="$1"
	local manifests newest tagged="" v env k val tmp
	manifests="$(ls "$root"/cut-manifests/v*.yaml 2>/dev/null | xargs -n1 basename 2>/dev/null | sed 's/\.yaml$//' | sort -V)"
	if [ -z "$manifests" ]; then
		printf 'CANNOT-RUN  no cut-manifests/v*.yaml found -- the pairing check examined nothing, which is not the same as finding nothing wrong\n'
		return 2
	fi
	newest="$(printf '%s\n' "$manifests" | tail -1)"
	while IFS= read -r v; do
		[ -n "$v" ] || continue
		if git -C "$root" rev-parse --verify --quiet "refs/tags/$v" >/dev/null 2>&1; then
			tagged="$v"
		fi
	done <<< "$manifests"
	if [ -z "$tagged" ]; then
		printf 'CANNOT-RUN  no TAGGED cut manifest found (newest is %s) -- there is no tag object to validate, which is not the same as nothing being wrong\n' "$newest"
		return 2
	fi
	if [ "$tagged" != "$newest" ]; then
		printf 'OPEN  %s is an OPEN UNTAGGED cut: its cut.env lives on the held cut branch by design, so it is not required on main and is not a tagged-cut failure. Validating the newest TAGGED cut %s from its tag object instead.\n' "$newest" "$tagged"
	fi
	if ! env="$(git -C "$root" show "$tagged:cuts/$tagged/cut.env" 2>/dev/null)"; then
		printf 'FAIL  %s is a TAGGED cut but its tag object carries no cuts/%s/cut.env -- the tag-time pairing is genuinely broken\n' "$tagged" "$tagged"
		return 1
	fi
	tmp="$(mktemp)" || return 2
	printf '%s\n' "$env" > "$tmp"
	for k in DAEMON_COMMIT CM051; do
		val="$( set +u; . "$tmp" >/dev/null 2>&1; eval "printf '%s' \"\${$k:-}\"" )"
		if [ -n "$val" ]; then
			printf 'PASS  %s binds %s (read from the tag object)\n' "$tagged" "$k"
		else
			printf 'FAIL  the tag object cut.env for %s sets no %s -- the gate binds an empty pin and every gate needing it goes CANNOT-RUN, while the cut still reads as pinned\n' "$tagged" "$k"
			rm -f "$tmp"
			return 1
		fi
	done
	rm -f "$tmp"
	return 0
}

# SELF-TEST CONTROLS. Every arm of the predicate is driven against a synthetic
# git repo in a temp dir and the outcome asserted. A control that cannot fail
# proves nothing, so each asserts BOTH the exit code and the arm keyword.
_pair_control() {
	local name="$1" want_rc="$2" want_word="$3" out rc
	out="$(_pair_newest_cut "$4" 2>&1)"; rc=$?
	if [ "$rc" -eq "$want_rc" ] && grep -q "$want_word" <<< "$out"; then
		pass "control: $name (rc $rc, '$want_word' present)"
	else
		fail "control: $name -- wanted rc $want_rc with '$want_word', got rc $rc: $(printf '%s' "$out" | head -1)"
	fi
}

_pair_selftest() {
	local t
	# Arm 1: an OPEN UNTAGGED newest manifest is reported OPEN and the newest
	# TAGGED pair is validated from the tag object (rc 0, 'OPEN' present).
	t="$(mktemp -d)"; git -C "$t" init -q
	mkdir -p "$t/cut-manifests" "$t/cuts/v1.0.135"
	printf 'v\n' > "$t/cut-manifests/v1.0.135.yaml"
	printf 'v\n' > "$t/cut-manifests/v1.0.136.yaml"
	printf 'DAEMON_COMMIT=aaa\nCM051=bbb\n' > "$t/cuts/v1.0.135/cut.env"
	git -C "$t" add -A >/dev/null 2>&1
	git -C "$t" -c user.email=fixture@example.com -c user.name=fixture commit -qm fixture
	git -C "$t" tag v1.0.135
	_pair_control "open untagged newest is OPEN, tagged pair validated" 0 "OPEN" "$t"
	rm -rf "$t"

	# Arm 2: a TAGGED manifest with no cut.env in its tag object FAILS (rc 1).
	t="$(mktemp -d)"; git -C "$t" init -q
	mkdir -p "$t/cut-manifests"
	printf 'v\n' > "$t/cut-manifests/v1.0.135.yaml"
	git -C "$t" add -A >/dev/null 2>&1
	git -C "$t" -c user.email=fixture@example.com -c user.name=fixture commit -qm fixture
	git -C "$t" tag v1.0.135
	_pair_control "tagged cut with no cut.env in the tag object FAILS" 1 "FAIL" "$t"
	rm -rf "$t"

	# Arm 3: a cut.env with an empty pin FAILS (rc 1).
	t="$(mktemp -d)"; git -C "$t" init -q
	mkdir -p "$t/cut-manifests" "$t/cuts/v1.0.135"
	printf 'v\n' > "$t/cut-manifests/v1.0.135.yaml"
	printf 'DAEMON_COMMIT=aaa\nCM051=\n' > "$t/cuts/v1.0.135/cut.env"
	git -C "$t" add -A >/dev/null 2>&1
	git -C "$t" -c user.email=fixture@example.com -c user.name=fixture commit -qm fixture
	git -C "$t" tag v1.0.135
	_pair_control "cut.env with an empty pin FAILS" 1 "FAIL" "$t"
	rm -rf "$t"

	# Arm 4: no tagged manifest at all is CANNOT-RUN, nonzero, never PASS (rc 2).
	t="$(mktemp -d)"; git -C "$t" init -q
	mkdir -p "$t/cut-manifests"
	printf 'v\n' > "$t/cut-manifests/v1.0.136.yaml"
	git -C "$t" add -A >/dev/null 2>&1
	git -C "$t" -c user.email=fixture@example.com -c user.name=fixture commit -qm fixture
	_pair_control "no tagged manifest is CANNOT-RUN nonzero" 2 "CANNOT-RUN" "$t"
	rm -rf "$t"
}

echo "pairing controls:"
_pair_selftest

_pair_newest_cut "$HERE"
pair_rc=$?
if [ "$pair_rc" -eq 1 ]; then
	fails=$((fails + 1))
elif [ "$pair_rc" -eq 2 ]; then
	# CANNOT-RUN is never a pass and never a quiet exit 0: it ends the test
	# nonzero with the reason printed by the predicate.
	echo ""
	printf '\033[0;31mrollforward pin: CANNOT-RUN (tag evidence unavailable)\033[0m\n'
	exit 2
fi

# The runner must be able to FIND the registry at its default path, which is
# the exact defect that killed the v1.0.19 cut. Assert the default, not a path
# this test supplies, or the test proves something the cut does not use.
if [ -f "$HERE/cuts/DEFECTS_ROLLFORWARD.md" ]; then
	pass "registry is at the runner's default path (cuts/DEFECTS_ROLLFORWARD.md)"
else
	fail "registry absent at the default path -- this is the v1.0.19 cut failure exactly"
fi

echo ""
if [ "$fails" -gt 0 ]; then
	printf '\033[0;31mrollforward pin: %d FAILED\033[0m\n' "$fails"
	exit 1
fi
printf '\033[0;32mrollforward pin: vendored copy matches OS003 %s\033[0m\n' "${os003_sha:0:8}"
