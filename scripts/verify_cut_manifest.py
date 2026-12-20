#!/usr/bin/env python3
# scripts/verify_cut_manifest.py
# ============================================================================
# Cut manifest gate — fail-closed proof that every fix a cut declares is
# actually baked into the shipped artefact.
#
# Reads cut-manifests/permanent.yaml + cut-manifests/<version>.yaml, walks
# each entry, dispatches on proof.kind, prints a table, exits non-zero on any
# RED.
#
# Ships alongside the sibling gates in scripts/:
#   - verify_cut_freshness.sh   — vendored SHAs are fresh
#   - verify_cut_provenance.sh  — cut markers manifest
#   - provenance_gate.sh        — required_fixes.tsv content-provenance
#   - verify_cut_manifest.py    — THIS SCRIPT (11-primitive YAML gate)
#
# See cut-manifests/README.md for schema.
# ============================================================================

# 🔴 PEP 604 (`str | None`) IS BANNED IN THIS FILE. USE Optional[...].
#
# The shebang is `#!/usr/bin/env python3` and the wrapper `exec python3`, so THE
# INTERPRETER IS WHATEVER PATH SAYS. macOS ships 3.9.6 at /usr/bin/python3, and
# any caller with a tidied PATH selects it. On 3.9 a `str | None` in a def
# signature is EVALUATED at import and raises:
#
#     TypeError: unsupported operand type(s) for |: 'type' and 'NoneType'
#
# ...at the first such def, having examined NOTHING. The traceback exits 1, and
# gui/Makefile read exit 1 as "a required fix is missing from the built .app".
# The gate accused the PRODUCT of a defect that was entirely in the caller's
# shell, after a full build, sign and notarise cycle (2026-08-29).
#
# 🔴 AND `from __future__ import annotations` IS NOT THE FIX HERE. It was tried
# and it BROKE THE DATACLASS. That import stringifies every annotation, and
# `dataclasses._is_type` then tries to resolve the string `'str'` against the
# defining module -- which fails when the module was loaded via
# `importlib.util.module_from_spec` WITHOUT being registered in `sys.modules`,
# exactly how scripts/tests/test_verify_cut_manifest.py loads it. Measured on
# CI, python 3.11.16: 20+ tests failed at `@dataclass` on line 178, none of
# which had anything to do with the change. Optional[...] costs nothing and
# touches no other machinery.
#
#     /usr/bin/python3            3.9.6    <- what a tidied PATH selects
#     /opt/homebrew/bin/python3   3.14.4   <- what the build wants

import argparse
import datetime
import fnmatch
import hashlib
import json
import os
import plistlib
import re
import subprocess
import time
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Callable, Optional, Union

try:
    import yaml
except ImportError:
    print("ERROR: PyYAML not installed. Install with: pip3 install pyyaml", file=sys.stderr)
    sys.exit(2)

# ---------------------------------------------------------------------------
# Paths + target resolution
# ---------------------------------------------------------------------------

SCRIPT_DIR = Path(__file__).resolve().parent
CM051_DIR = SCRIPT_DIR.parent

# Default APP_PATH matches gui/Makefile's dist convention.
DEFAULT_APP_PATH = Path(f"/tmp/ostler-installer-dist-{os.environ.get('USER', 'nobody')}") / "OstlerInstaller.app"


def bundle_main_binary(bundle: Path) -> Path:
    """Path to a bundle's declared main executable.

    Read from CFBundleExecutable, never hardcoded. This path was pinned to
    "zeroclaw-desktop" -- a name retired in the ZeroClaw -> Ostler rename; the
    Hub binary is now "ostler-hub". A hardcoded executable name fails the cut
    against a bundle that is perfectly correct, and (worse) would happily pass
    a bundle whose real executable was missing so long as a stale-named file
    sat beside it. Ask the bundle what it actually execs.
    """
    try:
        with (bundle / "Contents" / "Info.plist").open("rb") as fh:
            exe = plistlib.load(fh).get("CFBundleExecutable")
    except Exception:
        exe = None
    # Fall back to the bundle's own name (the Apple default) so an unreadable
    # Info.plist surfaces as the caller's own missing-file error rather than
    # as an exception from here.
    return bundle / "Contents" / "MacOS" / (exe or bundle.stem)


def resolve_target(target: str, app_path: Path, cm051_dir: Path, extra_paths: dict[str, Path]) -> Path:
    """Resolve a semantic target name to a filesystem path."""
    daemon_app = app_path / "Contents" / "Resources" / "Ostler.app"
    m = {
        "installer": cm051_dir / "install.sh",           # file (grep target)
        "installer-tree": cm051_dir,                     # dir (plist/file-exists target)
        "installer-app": app_path,
        "daemon-app": daemon_app,
        "daemon-web-bundle": daemon_app / "Contents" / "Resources",
        # Tauri packs web/dist compressed inside the main binary; strings(1)
        # cannot grep those. For UI-string fixes, prefer grep_in_source_at_sha
        # on the ostler-assistant repo. `daemon-binary` still works for Rust-
        # literal strings the compiler emits verbatim (log messages, panic
        # strings, format literals).
        "daemon-binary": bundle_main_binary(daemon_app),
        "vendored-context-refresh": app_path / "Contents" / "Resources" / "context-refresh",
        "vendored-wiki-recompile": app_path / "Contents" / "Resources" / "wiki-recompile",
    }
    m.update(extra_paths)
    if target in m:
        return m[target]
    raise ValueError(f"unknown target: {target!r}. Known: {sorted(m.keys())}")


def resolve_source_repo(target: str, cm051_dir: Path) -> Path:
    """Resolve a source-at-sha target to the repo checkout path.

    Env-var overrides (match provenance_gate.sh convention):
      OSTLER_ASSISTANT_DIR  — override for ostler-assistant
      CM044_DIR             — override for CM044 personal wiki
      HR015_DIR             — override for HR015
    Fallback discovery: walk up parents from cm051_dir looking for the sibling.
    """
    if target in ("this-repo", "cm051"):
        # 🔴 RESOLVE TO THE CHECKOUT UNDER VERIFICATION, NEVER TO THE PRIMARY CLONE.
        #
        # This used to hop from a worktree to the primary checkout via
        # --git-common-dir. That reads whatever branch a developer happened to
        # leave the main clone on, NOT the ref being cut. On 2026-08-26 it graded
        # v1.0.47's three brick-fix rows against a stale local QA branch
        # (qa/walk-probes-from-v1045, HEAD 744a3197) which predates the fix, and
        # reported hits=0 for patterns that are present three times over on main.
        # Three FALSE REDs on the row that matters most.
        #
        # A linked worktree is a first-class checkout: `git -C <worktree> show
        # HEAD:path` resolves the worktree's own HEAD, which IS the version under
        # test. That is exactly what we want, so use cm051_dir as given.
        return cm051_dir

    env_key = {"ostler-assistant": "OSTLER_ASSISTANT_DIR", "cm044": "CM044_DIR", "hr015": "HR015_DIR"}.get(target)
    if env_key and os.environ.get(env_key):
        return Path(os.environ[env_key]).expanduser().resolve()

    basename = {
        "ostler-assistant": "ostler-assistant",
        "cm044": "CM044 - PWG Personal Wiki",
        "hr015": "HR015 - Gaming PC",
    }.get(target)
    if basename is None:
        raise ValueError(f"unknown source-at-sha target: {target!r}. Known: this-repo, cm051, ostler-assistant, cm044, hr015")

    # Walk up from cm051_dir looking for the sibling repo.
    probe = cm051_dir
    for _ in range(6):
        candidate = probe / basename
        if (candidate / ".git").exists():
            return candidate
        parent_candidate = probe.parent / basename
        if (parent_candidate / ".git").exists():
            return parent_candidate
        probe = probe.parent
        if probe == probe.parent:
            break
    # Return an intentionally-not-a-git path so caller reports SKIP with reason.
    return cm051_dir.parent / basename


# ---------------------------------------------------------------------------
# Result + output plumbing
# ---------------------------------------------------------------------------

GREEN, RED, YELLOW, DIM, RESET = "\033[32m", "\033[31m", "\033[33m", "\033[2m", "\033[0m"


@dataclass
class Result:
    id: str
    title: str
    kind: str
    status: str          # "PASS" | "FAIL" | "SKIP"
    detail: str = ""
    source_pr: str = ""
    seconds: float = 0.0   # wall time of this row's check; printed as a TIMING line


def _timing_line(r: "Result") -> str:
    m = re.search(r"probe=([A-Za-z0-9_]+)", r.detail or "")
    reused = "yes" if "reused the PASS" in (r.detail or "") else "no"
    return (f"  TIMING manifest_row id={r.id} probe={m.group(1) if m else '-'} "
            f"status={r.status} reused={reused} seconds={r.seconds:.1f}")


def _timing_summary(results: list) -> list:
    timed = [r for r in results if r.kind == "box_walk_probe"]
    tot = sum(r.seconds for r in results)
    out = [f"  TIMING manifest_total rows={len(results)} box_walk_rows={len(timed)} seconds={tot:.1f}"]
    for r in sorted(timed, key=lambda x: -x.seconds)[:15]:
        m = re.search(r"probe=([A-Za-z0-9_]+)", r.detail or "")
        out.append(f"  TIMING manifest_top15 probe={m.group(1) if m else r.id} seconds={r.seconds:.1f}")
    return out


def emit(res: Result, colour: bool) -> None:
    if colour:
        # .get(), NOT [], and CANNOT-RUN is in the table.
        #
        # This was a bare dict subscript over PASS/FAIL/SKIP. Adding the
        # CANNOT-RUN status made it a KeyError on the first row that used it --
        # i.e. the gate would CRASH rather than report, and only when colour was
        # on, so a piped/CI run would look fine and an operator's terminal would
        # not. Caught before it shipped by reading this function instead of
        # assuming a new status would flow through.
        #
        # The fallback keeps that class shut for good: any status added later
        # prints uncoloured instead of taking the process down.
        badge = {
            "PASS": f"{GREEN}PASS{RESET}",
            "FAIL": f"{RED}FAIL{RESET}",
            "SKIP": f"{YELLOW}SKIP{RESET}",
            "CANNOT-RUN": f"{YELLOW}CANNOT-RUN{RESET}",
        }.get(res.status, res.status)
    else:
        badge = res.status
    print(f"  {badge}  {res.id:<40} {res.title[:80]}")
    if res.detail and (res.status != "PASS"):
        print(f"        {DIM if colour else ''}{res.detail}{RESET if colour else ''}")


# ---------------------------------------------------------------------------
# Grep helpers
# ---------------------------------------------------------------------------

# Text files we grep; binaries go through `strings`.
_TEXT_EXTS = {".sh", ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml",
              ".toml", ".md", ".txt", ".html", ".css", ".xml", ".plist", ".rs",
              ".swift", ".conf", ".ini", ".env"}

# Compiled artefacts. A verbatim literal (a hostname, an email, an IP) baked
# into source survives compilation, and strings(1) reads it straight back out
# -- the same primitive already used for the large extensionless Mach-O case
# below. Before this set existed, none of these suffixes were in _TEXT_EXTS,
# none matched the extensionless branch, and _iter_dmg_tree_scan_files simply
# never yielded them: not scanned as text, not scanned as binary, not counted,
# not named. A leak compiled into a vendored .pyc read as CLEAN for the exact
# reason CouldNotMeasure exists to prevent -- a file nobody opened produced a
# zero that the must_match=False arm turned into a PASS.
#
# Extend this set before ever routing a new compiled/executable suffix out of
# _TEXT_EXTS: an omission here is silent, not loud.
_COMPILED_EXTS = {".pyc", ".dylib", ".so", ".a", ".o", ".node", ".wasm"}

# Containers whose contents are unreachable to both a text read and strings(1).
_ARCHIVE_EXTS = {".zip", ".jar", ".whl", ".tar", ".tgz", ".gz", ".bz2", ".xz"}
_MAX_ARCHIVE_DEPTH = 3
_ARCHIVE_TMPDIRS: list = []      # kept alive; cleaned at interpreter exit


def _expand_archive(path: Path, depth: int):
    """Expand `path` to a temp dir and return [root]; None if it cannot be read.

    None is the load-bearing return: it means the bytes are still unexamined,
    and the caller records that rather than treating an unopenable archive as
    an absence of findings. A corrupt zip and a clean zip must not look alike.
    """
    if depth >= _MAX_ARCHIVE_DEPTH:
        return None
    import tarfile
    import tempfile
    import zipfile
    try:
        d = tempfile.mkdtemp(prefix="ostler-pii-scan-")
        _ARCHIVE_TMPDIRS.append(d)
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z:
                z.extractall(d)
        elif tarfile.is_tarfile(path):
            with tarfile.open(path) as t:
                try:
                    t.extractall(d, filter="data")
                except TypeError:          # filter= is 3.12+
                    t.extractall(d)
        else:
            # 🔴 A BARE .gz IS NOT AN ARCHIVE, IT IS ONE COMPRESSED STREAM.
            # zipfile and tarfile both refuse it, so the first version of this
            # function returned None and the file went down as unread. Measured
            # on the v1.0.93 cut: after the enumerator fix took 660 unread
            # files to 1, that 1 was
            # python/lib/tcl9.0/cookiejar0.2/public_suffix_list.dat.gz, and it
            # alone held every operator-PII row at CANNOT-RUN. Decompress the
            # single stream to one file and let the caller scan that.
            opener = {".gz": "gzip", ".bz2": "bz2", ".xz": "lzma"}.get(
                path.suffix.lower())
            if opener is None:
                return None
            mod = __import__(opener)
            out = Path(d) / (path.stem or "decompressed")
            with mod.open(path, "rb") as fh, open(out, "wb") as w:
                while True:
                    chunk = fh.read(1 << 20)
                    if not chunk:
                        break
                    w.write(chunk)
    except Exception:
        return None
    return [Path(d)]


class CouldNotMeasure(Exception):
    """A scan that did not complete. NEVER convert this back into a count.

    🔴 WHY AN EXCEPTION AND NOT A SENTINEL. Every function below returns an int
    that feeds `ok = (hits > 0) if must_match else (hits == 0)`. In the
    must_match=False direction -- the PII and leak scans over the DMG tree --
    zero hits is a PASS. So any failure that returns 0 does not merely lose a
    measurement, it manufactures a CLEAN VERDICT for an artefact nobody
    finished looking at.

    A sentinel int would be worse than the bug: `total += -1` silently reduces
    a real count. An exception cannot be accumulated, cannot be compared, and
    cannot be ignored without a visible `except`.

    Callers that produce a Result MUST catch this and return CANNOT-RUN, which
    blocks exactly as hard as FAIL while not accusing the artefact of anything.
    """


def _pattern_hits_bytes(data: bytes, pattern: str) -> int:
    """Count regex matches, tolerating non-UTF8 bytes by decoding permissively."""
    try:
        text = data.decode("utf-8", errors="replace")
    except Exception as e:
        raise CouldNotMeasure(f"could not decode {len(data)} bytes to search them: {e}") from e
    return len(re.findall(pattern, text))


def _grep_file(path: Path, pattern: str) -> int:
    # A file that is NOT THERE is a legitimate zero during a tree walk: nothing
    # to search, and nothing was hidden from us. That stays 0.
    if not path.is_file():
        return 0
    try:
        return _pattern_hits_bytes(path.read_bytes(), pattern)
    except (PermissionError, OSError) as e:
        # 🔴 AN UNREADABLE FILE IS NOT AN EMPTY ONE, AND THIS IS THE MOST
        # REACHABLE MEMBER OF THE CLASS. One chmod 000, one file owned by
        # another user in a staged tree, one I/O error, and this returned 0.
        # Under must_match=False -- every PII and leak scan -- that zero is a
        # PASS, and the gate certifies an artefact clean of a leak it could not
        # read the file to look for.
        raise CouldNotMeasure(f"could not read {path}: {type(e).__name__}: {e}") from e


def _grep_tree(root: Path, pattern: str, only_path: Optional[str]) -> int:
    if only_path:
        return _grep_file(root / only_path, pattern)
    if root.is_file():
        return _grep_file(root, pattern)
    if not root.is_dir():
        return 0
    total = 0
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        suffix = p.suffix.lower()
        # Grep any file we recognise as text; the binary primitive handles Mach-O.
        if suffix in _TEXT_EXTS or (suffix == "" and p.stat().st_size < 500_000):
            total += _grep_file(p, pattern)
    return total


def _grep_binary_strings(binary: Path, pattern: str) -> int:
    if not binary.is_file():
        return 0
    try:
        result = subprocess.run(
            ["/usr/bin/strings", "-a", str(binary)],
            capture_output=True, check=False, timeout=60,
        )
    except subprocess.TimeoutExpired as e:
        # #1629. strings(1) ran and did not finish, so no count exists.
        # Measured on the real artefact before deciding severity: the shipped
        # daemon is 16,656,512 bytes and strings -a completes in 0.09s against
        # a 60s cap, 190 MB/s, so a binary would need to be about 11 GB to trip
        # this. Small reach, wrong shape, and the shape is what gets fixed here.
        raise CouldNotMeasure(
            f"strings(1) exceeded its 60s cap on {binary} and was killed: {e}") from e
    except FileNotFoundError as e:
        # /usr/bin/strings itself absent. The binary's own existence was checked
        # above, so this is the TOOL missing, not the subject: could not look.
        raise CouldNotMeasure(f"/usr/bin/strings is not available: {e}") from e
    return _pattern_hits_bytes(result.stdout, pattern)


def _is_gate_definition_file(p: Path) -> bool:
    """True for the gate's OWN files (manifests + verifiers).

    The operator-PII manifest entries literally contain the patterns they ban
    (e.g. `gamingrig`). A whole-tree scan must never flag the manifest that
    defines the pattern, so these are excluded. Belt-and-braces: the built
    OstlerInstaller.app doesn't bundle cut-manifests/ or the verifier anyway,
    but this keeps the scan safe if pointed at a repo checkout or a DMG root
    that carries repo files.
    """
    if "cut-manifests" in p.parts:
        return True
    if p.name.startswith("verify_cut_manifest"):
        return True
    return False


def _iter_dmg_tree_scan_files(root: Path, unscanned: Optional[list] = None,
                              depth: int = 0):
    """Yield (path, use_strings) for every file under `root` worth scanning for
    operator-PII, faithful to "anywhere in the shipped DMG".

    - Text-extension files and small (<500KB) extensionless files are read as
      text (`use_strings=False`).
    - Compiled-extension files (`_COMPILED_EXTS`: .pyc, .dylib, .so, .a, .o,
      .node, .wasm) and large (>=500KB) extensionless files are binary-shaped;
      they are scanned via strings(1) (`use_strings=True`) so a verbatim
      Rust/Swift/Python-literal carrying PII survives compilation and is still
      caught.
    - The gate's own pattern-definition files are skipped.

    Any OTHER suffix -- one this function does not recognise as text, as a
    known compiled type, or as extensionless -- is not yielded, exactly as
    before. The difference is that it is no longer INVISIBLE: if `unscanned`
    is given, the path is appended to it. 🔴 A suffix silently missing from
    both _TEXT_EXTS and _COMPILED_EXTS used to mean the file was never opened,
    never counted, and no line said so -- an unreadable-but-real file producing
    the exact same zero as a genuinely clean tree. The caller decides what a
    non-empty `unscanned` means for its verdict; this function's only job is to
    never let that count go unrecorded.

    NOTE (documented limitation): Tauri packs the daemon's web/dist COMPRESSED
    inside its main binary, so neither a text read nor strings(1) can reach
    operator-PII living in the compiled+compressed web bundle. That residual
    class is covered by grep_in_source_at_sha on ostler-assistant, not here.
    """
    if root.is_file():
        yield (root, False)
        return
    if not root.is_dir():
        return
    for p in root.rglob("*"):
        if p.is_symlink() or not p.is_file():
            continue
        if _is_gate_definition_file(p):
            continue
        suffix = p.suffix.lower()
        if suffix in _TEXT_EXTS:
            yield (p, False)
            continue
        if suffix in _COMPILED_EXTS:
            yield (p, True)
            continue
        if suffix == "":
            try:
                size = p.stat().st_size
            except OSError:
                continue
            yield (p, size >= 500_000)
            continue
        if suffix in _ARCHIVE_EXTS:
            # 🔴 strings(1) CANNOT SEE INSIDE A COMPRESSED ARCHIVE. Deflated
            # bytes carry no readable literal, so scanning a .zip as a binary
            # returns a confident zero about a file whose contents were never
            # examined. That is the exact false-zero shape this whole function
            # exists to refuse, so an archive is EXPANDED and its members are
            # scanned as files in their own right.
            members = _expand_archive(p, depth)
            if members is None:
                if unscanned is not None:
                    unscanned.append(p)      # could not expand: still honest
                continue
            for inner_root in members:
                yield from _iter_dmg_tree_scan_files(inner_root, unscanned,
                                                     depth=depth + 1)
            continue
        # ANY OTHER SUFFIX IS SCANNED, NOT SKIPPED. It used to be appended to
        # `unscanned`, which was honest but fatal: the shipped .app carries 660
        # files whose extensions are not on either list (.icns, .car, .svg,
        # .example among them), so the operator-PII rows could never reach a
        # verdict and the cut could never be built. An unknown extension is not
        # evidence that a file is unreadable -- it is only evidence that nobody
        # enumerated it. strings(1) reads any byte sequence, so the honest move
        # is to READ it rather than to record that we did not.
        #
        # `unscanned` is deliberately NOT emptied of meaning by this. It still
        # collects the files that genuinely cannot be read -- an archive that
        # will not expand, above -- and one of those still poisons the row.
        yield (p, True)


# ---------------------------------------------------------------------------
# Primitive implementations
# ---------------------------------------------------------------------------

def _min_hits_floor(proof: dict, must_match: bool):
    """Validate `min_hits` and return (floor, error_or_None).

    Shared by every grep-family checker. It lives here rather than inside one
    of them because a floor that exists on ONE kind is a footgun on the others:
    a row that writes `min_hits: 2` against a checker which does not read it is
    silently ignored and passes on a single hit. That is a FALSE GREEN created
    by the feature's absence, which is worse than not having the feature.
    """
    raw = proof.get("min_hits")
    if raw is None:
        return 1, None
    if not must_match:
        return None, ("min_hits with must_match: false is contradictory: a floor on "
                      "occurrences of a pattern that must not occur. Refusing to run a "
                      "check whose instructions disagree with themselves.")
    if not isinstance(raw, int) or isinstance(raw, bool) or raw < 1:
        return None, f"min_hits must be an integer >= 1, got {raw!r}"
    return raw, None


# `min_hits` raises the floor from "appears at all" to "appears at least N
# times". MEASURED 2026-09-05 across v1.0.71: all 38 rows are
# grep_in_source_at_sha, and 10 of them match a bare function or variable NAME
# in a code file. Three of those sit at exactly one definition plus one use, so
# deleting the single call leaves a DEAD DEFINITION that still satisfies
# `must_match: true`. That is the shape of the defect v1064-ae is named after:
# a guard that existed and was never called, while every audit starting from
# the guarded function came back clean.
#
# BE CLEAR ABOUT WHAT THIS DOES AND DOES NOT BUY. A count is still a presence
# check. `min_hits: 2` proves a definition is not alone in the file; it does
# NOT prove the second occurrence is reached at runtime. A behavioural claim
# still needs a test that drives it. This closes the cheapest regression, not
# the class.


def _needle_note(hits: int, must_match: bool, min_hits) -> str:
    """The sentence that separates a broken NEEDLE from an absent PROPERTY.

    MEASURED, cf5e3193: `downloads-watcher-defines-its-own-deadline` carried a
    pattern missing the double quotes the shipped line actually has. It scored
    0 and read as "the fix is not there". The fix WAS there, twice. The row was
    red for over an hour and merged in that state, because a reader cannot tell
    those two apart from a count alone.

    ZERO IS THE DISCRIMINATOR. A must_match row that scores 0 matched nothing
    ANYWHERE, which is far more often a wrong needle than a property that
    vanished without trace. Above zero, the property exists and the question is
    only whether it exists enough, which is what min_hits asks.
    """
    if not must_match:
        return ""
    if hits == 0:
        return (" (matched NOTHING anywhere in the file: check the NEEDLE before "
                "concluding the property is absent. A pattern that is subtly wrong "
                "and a property that is genuinely missing both score 0.)")
    if min_hits is not None and hits < min_hits:
        return (" (the pattern is PRESENT but below its floor). A definition with no "
                "remaining use satisfies a bare must_match; that is what this floor "
                "exists to catch.")
    return ""


def check_grep_in_installer(entry: dict, ctx: dict) -> Result:
    proof = entry["proof"]
    # The live v1.0.72 manifest uses this kind THREE times and
    # grep_in_source_at_sha once, so this is the checker most rows actually
    # meet. It had no key validation at all: an unrecognised proof key was
    # silently ignored, which is how `min_hits: 2` written here would have
    # passed on a single hit.
    unknown = sorted(set(proof) - _PROOF_KEYS)
    if unknown:
        return Result(entry["id"], entry["title"], "grep_in_installer", "FAIL",
                      f"unknown proof key(s) {unknown}: refusing to run a check whose "
                      f"instructions were not fully understood", entry.get("source_pr", ""))
    pattern = proof["pattern"]
    must_match = proof.get("must_match", True)
    floor, err = _min_hits_floor(proof, must_match)
    if err:
        return Result(entry["id"], entry["title"], "grep_in_installer", "FAIL", err,
                      entry.get("source_pr", ""))
    target = ctx["cm051_dir"] / "install.sh"
    if not target.is_file():
        return Result(entry["id"], entry["title"], "grep_in_installer", "SKIP",
                      f"install.sh not found at {target}", entry.get("source_pr", ""))
    try:
        hits = _grep_file(target, pattern)
    except CouldNotMeasure as e:
        return Result(entry["id"], entry["title"], "grep_in_installer", "CANNOT-RUN",
                      f"{e} -- NOTHING was measured, so this row is neither a pass "
                      f"nor a defect in the artefact.", entry.get("source_pr", ""))
    ok = (hits >= floor) if must_match else (hits == 0)
    status = "PASS" if ok else "FAIL"
    detail = f"pattern={pattern!r} must_match={must_match} hits={hits}"
    if proof.get("min_hits") is not None:
        detail += f" min_hits={proof['min_hits']}"
    if not ok:
        detail += _needle_note(hits, must_match, proof.get("min_hits"))
    return Result(entry["id"], entry["title"], "grep_in_installer", status, detail, entry.get("source_pr", ""))


def check_grep_in_artefact(entry: dict, ctx: dict) -> Result:
    proof = entry["proof"]
    target_name = proof.get("target", "installer-app")
    pattern = proof["pattern"]
    must_match = proof.get("must_match", True)
    path_hint = proof.get("path")
    try:
        target = resolve_target(target_name, ctx["app_path"], ctx["cm051_dir"], ctx.get("extra_paths", {}))
    except ValueError as e:
        return Result(entry["id"], entry["title"], "grep_in_artefact", "FAIL",
                      f"target-resolution: {e}", entry.get("source_pr", ""))
    if not target.exists():
        return Result(entry["id"], entry["title"], "grep_in_artefact", "SKIP",
                      f"target {target_name!r} not present at {target} (has DMG been built?)",
                      entry.get("source_pr", ""))
    # Special case: daemon-binary uses strings(1).
    try:
        if target_name == "daemon-binary":
            hits = _grep_binary_strings(target, pattern)
        else:
            hits = _grep_tree(target, pattern, path_hint)
    except CouldNotMeasure as e:
        return Result(entry["id"], entry["title"], "grep_in_artefact", "CANNOT-RUN",
                      f"target={target_name}: {e} -- NOTHING was measured.",
                      entry.get("source_pr", ""))
    ok = (hits > 0) if must_match else (hits == 0)
    status = "PASS" if ok else "FAIL"
    detail = f"target={target_name} pattern={pattern!r} must_match={must_match} hits={hits}"
    return Result(entry["id"], entry["title"], "grep_in_artefact", status, detail, entry.get("source_pr", ""))


def _matches_any_glob(path: Path, patterns: list[str]) -> bool:
    """True if path matches any glob in patterns.

    Mirrors the `[allow_paths].skip` semantics from `bin/operator-pii-scan.sh`:
    the pattern is matched against both the resolved absolute path and the
    plain string form, so callers can write either full-path globs or the
    conventional `**/basename` shorthand.
    """
    s_abs = str(path)
    s_res = str(path.resolve()) if path.exists() else s_abs
    for pat in patterns:
        if fnmatch.fnmatch(s_abs, pat) or fnmatch.fnmatch(s_res, pat):
            return True
        # `**` in fnmatch does not span directory separators the way a shell
        # glob does; add a name-only fallback so `**/basename` shorthand also
        # matches on the file's basename.
        if pat.startswith("**/") and fnmatch.fnmatch(path.name, pat[3:]):
            return True
    return False


def check_grep_in_dmg_tree(entry: dict, ctx: dict) -> Result:
    """Prove a pattern's presence/absence across the ENTIRE shipped DMG payload.

    The DMG's sole payload is OstlerInstaller.app, so scanning the built
    installer-app tree == scanning what the DMG ships. Every extractable file is
    covered: the bundled install.sh, every vendored .py/.md/.sh, the daemon
    Ostler.app (and any nested helper apps) and their text resources, plus a
    strings(1) pass over the Mach-O binaries. The source install.sh is also
    scanned so absence is still proven in a local no-build run.

    Built for the operator-PII backstop: `must_match: false` proves Andy's
    personal instance details never appear ANYWHERE in the cut, closing the hole
    where grep_in_installer only saw install.sh while PII rode in on a vendored
    tree. On a violation the detail names the offending files.

    Optional `exempt_paths: list[str]` filters legitimate references out of the
    hit set BEFORE the presence/absence decision. Mirrors the `[allow_paths].skip`
    pattern in `bin/operator-pii-scan.sh` so a `must_match: false` entry can
    ignore known-good references (for example the F6.1 "Marvin" name-suggestion
    pool that lives in `ViewCopy.json` + `install.sh.strings.en-GB.sh`, or the
    gate's own definition files inside `permanent.yaml`).
    """
    proof = entry["proof"]
    pattern = proof["pattern"]
    must_match = proof.get("must_match", True)
    exempt_paths = proof.get("exempt_paths") or []
    app_path = ctx["app_path"]
    cm051_dir = ctx["cm051_dir"]

    roots: list[Path] = []
    if app_path.exists():
        roots.append(app_path)                    # whole built OstlerInstaller.app == DMG payload
    src_install = cm051_dir / "install.sh"
    if src_install.is_file():
        roots.append(src_install)                 # source install.sh — proven even without a build

    if not roots:
        return Result(entry["id"], entry["title"], "grep_in_dmg_tree", "SKIP",
                      f"neither built app ({app_path}) nor source install.sh present",
                      entry.get("source_pr", ""))

    total = 0
    exempted = 0
    hit_paths: list[str] = []
    unscanned: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        for path, use_strings in _iter_dmg_tree_scan_files(root, unscanned):
            rp = path.resolve()
            if rp in seen:
                continue
            seen.add(rp)
            try:
                n = _grep_binary_strings(path, pattern) if use_strings else _grep_file(path, pattern)
            except CouldNotMeasure as e:
                # One unreadable file poisons the WHOLE row, deliberately. This
                # scan's must_match=False arm concludes "no leak anywhere", and
                # that conclusion is not available if any file went unread.
                return Result(entry["id"], entry["title"], "grep_in_dmg_tree", "CANNOT-RUN",
                              f"{e} -- the tree was NOT fully scanned, so "
                              f"'no matches' is not a finding about this artefact.",
                              entry.get("source_pr", ""))
            if not n:
                continue
            if exempt_paths and _matches_any_glob(path, exempt_paths):
                exempted += n
                continue
            total += n
            hit_paths.append(str(path))

    # A file with an unrecognised suffix was never opened. That is silent and
    # safe ONLY while it cannot change the verdict -- i.e. only while `total`
    # is already positive on the side that means "found it". The moment the
    # decision rests on total == 0, an unscanned file makes that a conclusion
    # about the files we looked at, not about the artefact: CANNOT-RUN, never
    # a manufactured PASS (must_match=False) or FAIL (must_match=True) either
    # way, because the missing evidence could have flipped it.
    if unscanned and total == 0:
        shown = [str(p) for p in unscanned[:8]]
        more = f" (+{len(unscanned) - len(shown)} more)" if len(unscanned) > len(shown) else ""
        return Result(
            entry["id"], entry["title"], "grep_in_dmg_tree", "CANNOT-RUN",
            f"{len(unscanned)} file(s) carry an extension this scan does not recognise "
            f"and were never opened: {', '.join(shown)}{more} -- hits=0 is not a finding "
            f"about this artefact while part of the tree went unlooked-at.",
            entry.get("source_pr", ""))

    ok = (total > 0) if must_match else (total == 0)
    status = "PASS" if ok else "FAIL"
    scanned = "app-tree+strings" if app_path.exists() else "source-install.sh-only (no build)"
    detail = f"scanned={scanned} pattern={pattern!r} must_match={must_match} hits={total}"
    if exempted:
        detail += f" ({exempted} exempted)"
    if hit_paths:
        shown = hit_paths[:8]
        detail += " in: " + ", ".join(shown)
        if len(hit_paths) > len(shown):
            detail += f" (+{len(hit_paths) - len(shown)} more)"
    return Result(entry["id"], entry["title"], "grep_in_dmg_tree", status, detail, entry.get("source_pr", ""))


# Surfaces that DESCRIBE the gates rather than implement them. A whole-tree
# grep must never be satisfied by one of these: the row's own `pattern:` is
# sitting in its own manifest, so `must_match: true` would be true the moment
# the row is written, with the fix entirely absent.
#
# 🔴 THIS IS HOW v1.0.46 SHIPPED BRICKED WITH A GREEN GATE.
# Row v1046-c-the-bricking-fix-is-in-the-pinned-source grepped for
# 'PYTHONPYCACHEPREFIX' with must_match: true. Its path_hint was silently
# dropped (see _PROOF_KEYS below), so it whole-tree grepped at the pinned sha
# d297cc59 and matched cut-manifests/v1.0.46.yaml FIVE TIMES, plus
# cut-deferrals.yaml, cuts/DEFECTS_ROLLFORWARD.md and cuts/v1.0.46/cut.env.
# The row asserting "the bricking fix is in the pinned source" was satisfied by
# the prose describing the row. It would have gone green with zero fix present.
_SELF_DESCRIBING_PREFIXES = ("cut-manifests/", "cuts/", "walks/")
_SELF_DESCRIBING_FILES = ("cut-deferrals.yaml",)


def _is_self_describing(path: str) -> bool:
    return path.startswith(_SELF_DESCRIBING_PREFIXES) or path in _SELF_DESCRIBING_FILES


# Every key this proof kind understands. Anything else is a typo, and a typo
# must be LOUD: `path_hint:` was accepted by the YAML and ignored by the reader
# for four rows, silently converting a targeted file check into a whole-tree
# one. A key we do not consume is a check we are not performing.
# `repo:` is a third spelling live rows already use for the same registry as
# `target:` (this-repo / cm051 / ostler-assistant / cm044 / hr015). All four
# rows carrying it say `repo: cm051`, which resolves the same as the
# `this-repo` default — so it was correct BY COINCIDENCE, not by construction.
# A row saying `repo: ostler-assistant` would have silently grepped CM051.
_PROOF_KEYS = {"kind", "target", "repo", "pattern", "must_match", "path", "path_hint",
               "min_hits"}


def check_grep_in_source_at_sha(entry: dict, ctx: dict) -> Result:
    proof = entry["proof"]
    unknown = sorted(set(proof) - _PROOF_KEYS)
    if unknown:
        return Result(entry["id"], entry["title"], "grep_in_source_at_sha", "FAIL",
                      f"unknown proof key(s) {unknown} — refusing to run a check whose "
                      f"instructions were not fully understood", entry.get("source_pr", ""))
    target_name = proof.get("target") or proof.get("repo") or "this-repo"
    pattern = proof["pattern"]
    must_match = proof.get("must_match", True)
    # `path_hint` is the spelling four live rows already use. Honour both rather
    # than silently ignoring one of them.
    path_hint = proof.get("path") or proof.get("path_hint")
    source_sha = entry.get("source_sha")
    try:
        repo = resolve_source_repo(target_name, ctx["cm051_dir"])
    except ValueError as e:
        return Result(entry["id"], entry["title"], "grep_in_source_at_sha", "FAIL",
                      f"source-resolution: {e}", entry.get("source_pr", ""))
    if not (repo / ".git").exists() and not (repo / ".git").is_file():
        return Result(entry["id"], entry["title"], "grep_in_source_at_sha", "SKIP",
                      f"repo not a git checkout: {repo}", entry.get("source_pr", ""))
    sha = source_sha or "HEAD"
    self_described = 0
    try:
        if path_hint:
            result = subprocess.run(
                ["git", "-C", str(repo), "show", f"{sha}:{path_hint}"],
                capture_output=True, check=False, timeout=GIT_SHOW_TIMEOUT_SECONDS,
            )
            if result.returncode != 0:
                return Result(entry["id"], entry["title"], "grep_in_source_at_sha", "FAIL",
                              f"git show failed: {result.stderr.decode('utf-8', 'replace').strip()[:200]}",
                              entry.get("source_pr", ""))
            try:
                hits = _pattern_hits_bytes(result.stdout, pattern)
            except CouldNotMeasure as e:
                return Result(entry["id"], entry["title"], "grep_in_source_at_sha",
                              "CANNOT-RUN", f"{e} -- NOTHING was measured.",
                              entry.get("source_pr", ""))
        else:
            # Grep the whole tree at that sha via git grep.
            result = subprocess.run(
                ["git", "-C", str(repo), "grep", "-c", "--extended-regexp", "-e", pattern, sha, "--"],
                capture_output=True, check=False, timeout=GIT_GREP_TIMEOUT_SECONDS,
            )
            # git grep exits 1 for "no match"; 0 for "found"; 2 for error.
            if result.returncode == 2:
                return Result(entry["id"], entry["title"], "grep_in_source_at_sha", "FAIL",
                              f"git grep error: {result.stderr.decode('utf-8', 'replace').strip()[:200]}",
                              entry.get("source_pr", ""))
            hits = 0
            hit_files = []
            for line in result.stdout.decode("utf-8", "replace").splitlines():
                # format: "<sha>:<path>:<count>"
                head, _, count = line.rpartition(":")
                # Drop the leading "<sha>:" to recover the repo-relative path.
                _, _, rel = head.partition(":")
                if _is_self_describing(rel):
                    # The manifest/ledger surfaces describe the check; they are
                    # not evidence that the code carries it.
                    self_described += 1
                    continue
                # 🔴 NAME THE SURVIVORS. `hits=17` cannot tell a reader that 16
                # of those 17 are inside the GATE THAT HUNTS THE PATTERN --
                # verify_launchagent_pycache_guard.py carries
                # PYTHONPYCACHEPREFIX 16 times as a PATTERN, not as an
                # implementation. A whole-tree row on a bare identifier can be
                # satisfied by the tooling that looks for it, and a bare count
                # is invisible to that. Filenames are not: a reader who knows
                # nothing about this row sees it in one glance.
                # ORM's finding on #1091; the path was already computed here
                # and discarded.
                if rel not in hit_files:
                    hit_files.append(rel)
                try:
                    hits += int(count)
                except ValueError:
                    pass
    except subprocess.TimeoutExpired:
        # THE SAME SPLIT #1626 MADE ONE FUNCTION DOWN, FOR THE SAME REASON.
        # git ran and did not finish. It measured NOTHING, so it is not evidence
        # of a defect in the source -- and calling it FAIL puts an instrument
        # error on the cut-blocker list beside real defects, where whoever reads
        # the report goes hunting a bug that was never detected.
        #
        # This one is the more reachable of the two: `git grep` over a whole tree
        # at a sha is a cold-object read, and a repo that has just been fetched
        # or lives on a network volume is slow for reasons that say nothing at
        # all about the code being searched.
        #
        # CANNOT-RUN blocks exactly as hard as FAIL (see main(): the exit code is
        # 1 unless BOTH fails and cannot_runs are zero), so this relabels the row
        # without softening the gate.
        return Result(entry["id"], entry["title"], "grep_in_source_at_sha", "CANNOT-RUN",
                      f"git exceeded its cap and was killed while searching "
                      f"{target_name} at {sha}. NOTHING was measured: this is an "
                      f"unrun proof, not a failing one. Re-run it uncapped for a "
                      f"verdict.", entry.get("source_pr", ""))
    except FileNotFoundError as e:
        # git NOT ON DISK stays a FAIL, and the distinction is the whole point of
        # the split: the row names a proof this machine cannot perform at all.
        return Result(entry["id"], entry["title"], "grep_in_source_at_sha", "FAIL",
                      f"git invocation failed: {e}", entry.get("source_pr", ""))
    min_hits = proof.get("min_hits")
    floor, err = _min_hits_floor(proof, must_match)
    if err:
        return Result(entry["id"], entry["title"], "grep_in_source_at_sha", "FAIL", err,
                      entry.get("source_pr", ""))
    ok = (hits >= floor) if must_match else (hits == 0)
    status = "PASS" if ok else "FAIL"
    scope = f"path={path_hint}" if path_hint else "whole-tree"
    detail = (f"target={target_name} repo={repo} sha={sha[:12]} {scope} "
              f"pattern={pattern!r} must_match={must_match} hits={hits}")
    if min_hits is not None:
        detail += f" min_hits={min_hits}"
    if not ok:
        detail += _needle_note(hits, must_match, min_hits)
    if self_described:
        detail += (f" ({self_described} match(es) DISCARDED in manifest/ledger surfaces — "
                   f"a row is not evidence of itself)")
    # Bounded at 8: enough to see WHICH compartment answered, short enough that
    # a wide row cannot flood a build log. The residue is counted, not hidden.
    if not path_hint and hit_files:
        shown = ", ".join(hit_files[:8])
        more = f" +{len(hit_files) - 8} more" if len(hit_files) > 8 else ""
        detail += f" in [{shown}{more}]"
    return Result(entry["id"], entry["title"], "grep_in_source_at_sha", status, detail, entry.get("source_pr", ""))


def check_file_exists_in_artefact(entry: dict, ctx: dict) -> Result:
    proof = entry["proof"]
    target_name = proof.get("target", "installer-app")
    path_hint = proof["path"]
    try:
        target = resolve_target(target_name, ctx["app_path"], ctx["cm051_dir"], ctx.get("extra_paths", {}))
    except ValueError as e:
        return Result(entry["id"], entry["title"], "file_exists_in_artefact", "FAIL",
                      f"target-resolution: {e}", entry.get("source_pr", ""))
    if not target.exists():
        return Result(entry["id"], entry["title"], "file_exists_in_artefact", "SKIP",
                      f"target {target_name!r} not present (has DMG been built?)",
                      entry.get("source_pr", ""))
    # Match by exact path first, else fall back to recursive basename lookup.
    exact = target / path_hint if target.is_dir() else None
    if exact and exact.exists():
        return Result(entry["id"], entry["title"], "file_exists_in_artefact", "PASS",
                      f"found: {exact}", entry.get("source_pr", ""))
    if target.is_dir():
        matches = list(target.rglob(path_hint))
        if matches:
            return Result(entry["id"], entry["title"], "file_exists_in_artefact", "PASS",
                          f"found via rglob: {matches[0]}", entry.get("source_pr", ""))
    return Result(entry["id"], entry["title"], "file_exists_in_artefact", "FAIL",
                  f"missing {path_hint!r} in {target_name}", entry.get("source_pr", ""))


def check_plist_key_equals(entry: dict, ctx: dict) -> Result:
    proof = entry["proof"]
    target_name = proof.get("target", "installer")
    path_hint = proof["path"]
    key = proof["key"]
    expected = proof["value"]
    try:
        target = resolve_target(target_name, ctx["app_path"], ctx["cm051_dir"], ctx.get("extra_paths", {}))
    except ValueError as e:
        return Result(entry["id"], entry["title"], "plist_key_equals", "FAIL",
                      f"target-resolution: {e}", entry.get("source_pr", ""))
    plist_path = target / path_hint if target.is_dir() else target
    if not plist_path.is_file():
        return Result(entry["id"], entry["title"], "plist_key_equals", "SKIP",
                      f"plist not found at {plist_path}", entry.get("source_pr", ""))
    actual_norm: str | None = None
    parse_note = ""
    try:
        with plist_path.open("rb") as f:
            data = plistlib.load(f)
        actual = data.get(key)
        if isinstance(actual, bool):
            actual_norm = "true" if actual else "false"
        elif actual is not None:
            actual_norm = str(actual).lower()
    except Exception as e:
        # Template-placeholder plists (unresolved {{ USER }} etc.) fail plistlib.
        # Fall back to a regex probe that tolerates any surrounding template
        # noise. Less exact but robust.
        parse_note = f" (plistlib fallback: {type(e).__name__})"
        try:
            raw = plist_path.read_text(encoding="utf-8", errors="replace")
            # Match <key>KEY</key> followed by the next scalar/bool tag.
            m = re.search(
                rf"<key>{re.escape(key)}</key>\s*(<(true|false)\s*/>|<(?:string|integer|real)>([^<]*)</(?:string|integer|real)>)",
                raw,
            )
            if m:
                if m.group(2):
                    actual_norm = m.group(2).lower()
                elif m.group(3) is not None:
                    actual_norm = m.group(3).lower()
        except Exception as e2:
            return Result(entry["id"], entry["title"], "plist_key_equals", "FAIL",
                          f"plist parse + regex fallback both failed: {e2}",
                          entry.get("source_pr", ""))
    if actual_norm is None:
        return Result(entry["id"], entry["title"], "plist_key_equals", "FAIL",
                      f"key {key!r} not found in {plist_path}{parse_note}",
                      entry.get("source_pr", ""))
    expected_norm = str(expected).lower()
    ok = actual_norm == expected_norm
    status = "PASS" if ok else "FAIL"
    detail = f"key={key} expected={expected_norm} actual={actual_norm}{parse_note}"
    return Result(entry["id"], entry["title"], "plist_key_equals", status, detail, entry.get("source_pr", ""))


def check_plist_env_key_present(entry: dict, ctx: dict) -> Result:
    """Assert a named env-var KEY is declared inside a plist's EnvironmentVariables
    dict, WITHOUT reading or validating the value.

    Used to prove that a fresh v1.0.12+ install ships an assistant plist that
    declares PWG_SERVICE_TOKEN as a launchd env key (per CM051 #464), without
    ever shipping the per-install secret value in the cut manifest. Existing
    v1.0.11 customers are covered by the file-fallback path in the daemon; this
    gate is the belt-and-braces backstop for the fresh-install path.

    `must_be_present: false` inverts to an absence proof.

    Follows the same template-fallback pattern as `check_plist_key_equals`: when
    plistlib cannot parse the file (unresolved template placeholders leave the
    XML ill-formed), a regex probe locates the EnvironmentVariables dict block
    and searches for `<key>KEY</key>` inside it.
    """
    proof = entry["proof"]
    target_name = proof.get("target", "installer-tree")
    path_hint = proof["path"]
    key = proof["key"]
    must_be_present = proof.get("must_be_present", True)
    try:
        target = resolve_target(target_name, ctx["app_path"], ctx["cm051_dir"], ctx.get("extra_paths", {}))
    except ValueError as e:
        return Result(entry["id"], entry["title"], "plist_env_key_present", "FAIL",
                      f"target-resolution: {e}", entry.get("source_pr", ""))
    plist_path = target / path_hint if target.is_dir() else target
    if not plist_path.is_file():
        return Result(entry["id"], entry["title"], "plist_env_key_present", "SKIP",
                      f"plist not found at {plist_path}", entry.get("source_pr", ""))
    parse_note = ""
    key_present: bool | None = None
    try:
        with plist_path.open("rb") as f:
            data = plistlib.load(f)
        env_vars = data.get("EnvironmentVariables")
        if env_vars is None:
            return Result(entry["id"], entry["title"], "plist_env_key_present", "FAIL",
                          f"plist has no EnvironmentVariables dict at {plist_path}",
                          entry.get("source_pr", ""))
        if not isinstance(env_vars, dict):
            return Result(entry["id"], entry["title"], "plist_env_key_present", "FAIL",
                          f"EnvironmentVariables is not a dict in {plist_path}",
                          entry.get("source_pr", ""))
        key_present = key in env_vars
    except Exception as e:
        parse_note = f" (plistlib fallback: {type(e).__name__})"
        try:
            raw = plist_path.read_text(encoding="utf-8", errors="replace")
            block = re.search(
                r"<key>EnvironmentVariables</key>\s*<dict>(.*?)</dict>",
                raw, re.DOTALL,
            )
            if block is None:
                return Result(entry["id"], entry["title"], "plist_env_key_present", "FAIL",
                              f"no EnvironmentVariables dict block found in {plist_path}{parse_note}",
                              entry.get("source_pr", ""))
            key_present = bool(re.search(rf"<key>{re.escape(key)}</key>", block.group(1)))
        except Exception as e2:
            return Result(entry["id"], entry["title"], "plist_env_key_present", "FAIL",
                          f"plist parse + regex fallback both failed: {e2}",
                          entry.get("source_pr", ""))
    ok = key_present == must_be_present
    status = "PASS" if ok else "FAIL"
    detail = f"key={key} must_be_present={must_be_present} present={key_present}{parse_note}"
    return Result(entry["id"], entry["title"], "plist_env_key_present", status, detail, entry.get("source_pr", ""))


# ---------------------------------------------------------------------------
# box_walk_probe — runtime gate. Invokes a named shell probe against a real
# box; captures the class of bug that static gates cannot see (the whole point
# of the token-gap tackling: seed-and-query round-trip proof).
#
# The registry maps `probe: <name>` to a file named `<name>.sh`, resolved by
# _box_walk_probe_search_dirs below -- `scripts/box_walk_probes/probes/` first,
# then the flat `scripts/box_walk_probes/`. This comment used to name only the
# flat directory, which is where the resolver used to look and where no probe
# lives any more.
# Each probe is a self-contained shell script; the primitive invokes it,
# captures exit code + stdout, and PASSes on exit 0. FAILs on any non-zero.
# SKIPs when OSTLER_BOX_HOST env var is not set (the box isn't reachable in
# the current environment — CI + local dev — and a runtime probe cannot run
# without a target).
#
# The actual probe bodies live with the Studio matrix runbook work; this
# primitive is what wires them into the cut gate.
# ---------------------------------------------------------------------------

# The two git caps in check_grep_in_source_at_sha. Named rather than left as
# literals for one reason: a cap you cannot squeeze is a branch you cannot test,
# and an untestable branch is how the box-walk timeout arm sat wrong for months.
GIT_SHOW_TIMEOUT_SECONDS = 30
GIT_GREP_TIMEOUT_SECONDS = 60

# 180 s was measured too small on 2026-09-10: assistant_answers_grounded asks
# four questions of a local model and PASSED 4 of 4 in phase 1, then was
# killed at 180 s in this replay and reported CANNOT-RUN twice on the v1.0.87
# record (walks/v1.0.87.tsv). A cap the passing probe cannot fit under turns a
# CLEAN record into PARTIAL by construction. The env override lets a walk on a
# slower box raise it without a code change; the default fits the measured
# probe with headroom.
BOX_WALK_PROBE_TIMEOUT_SECONDS = int(os.environ.get("OSTLER_BOX_WALK_PROBE_TIMEOUT_SECONDS", "600"))

# Post-tag measurement-path bound audit, 2026-12-12. Operational TIMING rows
# only: the primary runner has no outer per-probe cap; these are manifest-replay
# caps. The reviewed current maxima are people_count_agreement 8875s primary and
# a 9000.3s CANNOT-RUN at its 9000s ceiling; data_conservation 1803s against
# 2100s; derived_preferences_reach_digest_and_tool 2104s against 600s;
# settling_json_refreshes 1001s against 1120s; chat_latency_baseline 425s and
# hub_screens_customer_read 336s against 600s. None supports a cut: the people
# proof is already expiring, the derived-proof first-pass wait alone is 2100s.
# The 2200/4500/4841/8875 people durations are wait-dominated, not O(n) count
# slowdown: drain used a 4200s per-sighting window, reset when the awaiting set
# grew (356 to 494; again at elapsed 6930/6960s), polled 30s, and had an 8400s
# total cap. The stable pre-drain pair was discarded and re-read afterwards.
# The probe now answers a stable agreeing pair before drain, while mismatch
# disambiguation keeps the old drain path. The 9000s ceiling is unchanged.
# Data and settling must outlive their own 1800s and 1000s waits, chat has five
# 420s turn budgets, and customer read has 1800s crawl plus 720s diff budgets.
# assistant_answers_grounded likewise stays at its declaration-derived 1800s,
# not the smaller observed duration: four 420s turns plus 120s overhead fill it.
#
# Only the two outliers below have both a tight, multi-walk distribution and no
# internal work wait. Each performs only its transport check and marker/file
# reads. Primary plus non-reused manifest samples give care_rules n=12, max=2s
# and converge_kill n=17, max=2s. Their cap is exactly 20 x that maximum, not a
# claim that 600s was a measurement. An explicit global timeout env still wins.
# Expiry remains CANNOT-RUN, never PASS/FAIL.
BOX_WALK_MEASURED_TIMEOUT_SECONDS = {
    "care_rules_present_in_workspace_agents_md": 20 * 2,
    "converge_kill_is_recorded": 20 * 2,
}
BOX_WALK_MEASURED_TIMEOUT_FACTOR = 20

# ── people_count_agreement's CAP IS PER-PROBE, AND IT SCALES WITH THE BOOK ──
#
# MEASURED: the customer's address book is about 8700 people. The flat
# BOX_WALK_PROBE_TIMEOUT_SECONDS above was sized for the largest book ever
# walked, about 1800 people, and people_count_agreement was reported
# CANNOT-RUN -- "exceeded BOX_WALK_PROBE_TIMEOUT_SECONDS" -- against the real
# book. Same failure the 180s cap hit on assistant_answers_grounded above:
# an instrument error standing in for a diagnosis.
#
# THE PROBE'S OWN COST DRIVER, READ FROM scripts/box_walk_probes/probes/
# people_count_agreement.sh RATHER THAN GUESSED: the probe does two O(1) count
# queries (an Oxigraph SPARQL COUNT and a Doctor hydration-status GET), so its
# own arithmetic does not grow with the book. What DOES grow with the book is
# _await_converge(): when the install-time dedupe was killed at its own budget
# (install.sh, OSTLER_DEDUPE_INSTALL_BUDGET_S), this probe waits up to
# CONVERGE_WAIT_S (default 1800s) for the background ostler-dedupe-catchup
# LaunchAgent to write dedupe-converge.done before it will trust either count.
# That catch-up is the IDENTICAL identity-resolver convergence install.sh
# already measured, so this reuses install.sh's own K rather than inventing a
# second one: "THE BUDGET SCALES WITH THE ADDRESS BOOK, AND K IS MEASURED"
# measured 1822 persons converging in 919s (0.504 s/person) and applied a
# 1.5x margin to reach K = 0.7 s/person = 7/10, integer arithmetic only.
#
# install.sh caps the IN-BAND pass on purpose (#1927 raised that clamp from
# 1800s to 2700s -- still a flat ceiling, still saturated by a book big
# enough), so the customer is never held at the console; it hands anything
# left to the uncapped background catch-up. For a book past ~3500 people that
# in-band cap is already saturated (300 + (3500-100)*7/10 = 2680, near the
# 2700 clamp), so the catch-up this probe waits on is doing real work for a
# book like the customer's (8700), and this probe's own fixed
# CONVERGE_WAIT_S(1800)+STABILITY_WAIT_S(300s) budget cannot see it finish.
#
# So the floor below (2200s) is CONVERGE_WAIT_S(1800) + STABILITY_WAIT_S(300)
# + a 100s margin for the ingest-quiet wait and the two queries themselves --
# the probe's own worst case for ANY book at or under the baseline this cap
# was last known to fit (1800 people, per the walk history above). Past that
# baseline the SAME K extends the wait by the same formula shape install.sh
# uses (a baseline-relative clamp, never a bare multiply):
#
#     budget(persons) = clamp(2200 + max(0, persons - 1800) * 7/10, 2200, 9000)
#     persons=1800  -> 2200 (floor, matches the largest book ever walked)
#     persons=8700  -> 2200 + 6900*7/10 = 7030s (~117 min)
#
# The 9000s (2.5h) ceiling is a hard stop: a walk still running past that on
# any book size is itself the finding, not a bigger number to reach for.
#
# AN UNREADABLE COUNT TAKES THE FLOOR, never a guess in the generous
# direction -- same rule install.sh's own _ostler_dedupe_person_count follows
# (install.sh: "It NEVER prints 0 as a stand-in for 'could not ask'"): a count
# this gate could not read must not silently buy a longer timeout while
# looking like a measurement.
PEOPLE_COUNT_AGREEMENT_TIMEOUT_BASELINE_PERSONS = 1800
PEOPLE_COUNT_AGREEMENT_TIMEOUT_FLOOR_SECONDS = 2200
# THE ENV OVERRIDE STILL WINS, for the walk harness and for support -- same
# rule install.sh states for its own converge budget, same reason: a box that
# needs longer than the ceiling below must be raisable without a code change.
PEOPLE_COUNT_AGREEMENT_TIMEOUT_CEILING_SECONDS = int(
    os.environ.get("OSTLER_BOX_WALK_PEOPLE_COUNT_TIMEOUT_CEILING", "9000")
)
PEOPLE_COUNT_AGREEMENT_TIMEOUT_K_NUM = 7   # K = 7/10 = 0.7 s/person, install.sh's own measured K
PEOPLE_COUNT_AGREEMENT_TIMEOUT_K_DEN = 10

# The SPARQL predicate this reads is the SAME UNION the probe itself counts
# with (people_count_agreement.sh), so a disagreement between this budget
# input and the probe's own measurement means something rather than being two
# unrelated guesses at the same graph.
_PEOPLE_COUNT_QUERY = (
    "SELECT (COUNT(DISTINCT ?p) AS ?n) WHERE { "
    "{ ?p a <https://schema.ostler.ai/ontology#Person> } "
    "UNION { ?p a <http://xmlns.com/foaf/0.1/Person> } }"
)


def _people_count_agreement_timeout_seconds(persons: Optional[int]) -> int:
    """The per-probe timeout for people_count_agreement, scaled by population.

    A pure function on purpose: the self-test below drives the formula
    directly, with no ssh and no clock, the same way classify() in the shell
    probe is self-tested apart from its sensors.
    """
    _explicit = os.environ.get("OSTLER_BOX_WALK_PEOPLE_COUNT_TIMEOUT_SECONDS", "")
    if _explicit.strip().isdigit():
        return int(_explicit)
    baseline = PEOPLE_COUNT_AGREEMENT_TIMEOUT_BASELINE_PERSONS
    floor_s = PEOPLE_COUNT_AGREEMENT_TIMEOUT_FLOOR_SECONDS
    if persons is None or not isinstance(persons, int) or persons <= baseline:
        derived = floor_s
    else:
        derived = floor_s + (
            (persons - baseline)
            * PEOPLE_COUNT_AGREEMENT_TIMEOUT_K_NUM
            // PEOPLE_COUNT_AGREEMENT_TIMEOUT_K_DEN
        )
    return max(floor_s, min(derived, PEOPLE_COUNT_AGREEMENT_TIMEOUT_CEILING_SECONDS))


def _people_count_for_timeout(cm051_dir: Path) -> Optional[int]:
    """Best-effort person count, to SIZE the timeout above -- never a verdict.

    Reads the same store credential and asks the same question
    people_count_agreement.sh's own count_oxigraph() does, over the same
    transport probe.sh's box_run() uses (ssh when OSTLER_BOX_HOST is set,
    a local login shell otherwise). Any failure -- unreachable box, no
    credential, an unparseable reply -- returns None, and the caller takes
    the floor rather than guessing a population.
    """
    host = os.environ.get("OSTLER_BOX_HOST", "")
    ssh_timeout = os.environ.get("OSTLER_SSH_TIMEOUT", "8")
    store_conf = os.environ.get(
        "OSTLER_PROBE_STORE_CURL_CONF", "$HOME/.ostler/secrets/store-curl.conf"
    )
    remote_cmd = (
        "conf=\"{conf}\"; set --; "
        "[ -r \"$conf\" ] 2>/dev/null && set -- -K \"$conf\"; "
        "curl -sS --noproxy '*' -m 10 -G \"$@\" 'http://127.0.0.1:7878/query' "
        "--data-urlencode 'query={query}' -H 'Accept: application/sparql-results+json'"
    ).format(conf=store_conf, query=_PEOPLE_COUNT_QUERY)
    try:
        if host:
            proc = subprocess.run(
                ["ssh", "-o", f"ConnectTimeout={ssh_timeout}", "-o", "BatchMode=yes",
                 host, remote_cmd],
                capture_output=True, check=False, timeout=20,
            )
        else:
            proc = subprocess.run(
                ["/bin/bash", "-lc", remote_cmd],
                capture_output=True, check=False, timeout=20,
            )
        data = json.loads(proc.stdout.decode("utf-8", "replace"))
        n = data["results"]["bindings"][0]["n"]["value"]
        return int(n)
    except Exception:
        return None


# ── assistant_answers_grounded's CAP IS PER-PROBE, AND IT IS READ FROM THE
#    PROBE'S OWN DECLARATIONS ──
#
# #1601 was opened because this probe was reported FAIL on a timeout. The
# timeout arm below now returns CANNOT-RUN, which fixed the misreporting. It
# did NOT fix the cause: this probe still inherited the flat
# BOX_WALK_PROBE_TIMEOUT_SECONDS, and that cap CANNOT FIT IT. The
# contradiction is arithmetic and sits in the tree, provable with no box:
#
#   assistant_answers_grounded.sh declares a per-turn ceiling of 420s
#     (CHAT_TIMEOUT="${OSTLER_PROBE_CHAT_TIMEOUT:-420}"), raised to seven
#     minutes precisely because the file's own runtime note measured 2-5
#     MINUTES per turn on a Mac mini under first-run ingest load.
#   Its battery is three questions, plus a fourth seeded turn when the seed
#     oracle names a fact to expect.
#   Its own note states the consequence: "The default battery of 3 is
#     therefore up to ~15 minutes, far and away the slowest probe here."
#
# ~15 minutes is 900s. The flat cap is 600s. The probe's own documented worst
# case exceeded its cap by half again, so a walk that hit the slow end of the
# range this file itself measured was guaranteed to lose the probe. A
# CANNOT-RUN is honest; a CANNOT-RUN the configuration makes inevitable is
# still a probe that never reports.
#
# So the cap is DERIVED FROM THE PROBE'S OWN NUMBERS rather than raised by
# hand, the same rule people_count_agreement follows above (it reuses
# install.sh's measured K rather than inventing a second one). Nothing here is
# a new estimate: every input is read out of the probe file.
#
#     budget = (battery turns + seeded turn) * per-turn ceiling + overhead
#
# THE ENV OVERRIDE THE PROBE ITSELF READS MUST WIN. A walk that raises
# OSTLER_PROBE_CHAT_TIMEOUT lengthens every turn, so a cap that ignored it
# would re-create the same defect at the new value.
#
# AN UNREADABLE PROBE TAKES THE FLOOR, never a guess in the generous
# direction -- the same rule the people-count budget above states. The floor
# is not invented either: it is 900s, the probe's own "up to ~15 minutes".
ASSISTANT_GROUNDED_TIMEOUT_FLOOR_SECONDS = 900
ASSISTANT_GROUNDED_TIMEOUT_CEILING_SECONDS = int(
    os.environ.get("OSTLER_BOX_WALK_ASSISTANT_GROUNDED_TIMEOUT_CEILING", "5400")
)
# Setup and teardown the turns do not cover: staging the WebSocket client on
# the box, the token check, and the two mktemps. Deliberately small; it is not
# a slush fund for an unmeasured cost.
ASSISTANT_GROUNDED_TIMEOUT_OVERHEAD_SECONDS = 120
ASSISTANT_GROUNDED_DEFAULT_PER_TURN_SECONDS = 420
# The seeded question is appended when EXPECT_FACT is set, so the worst case is
# one turn more than the battery. Budget for it always: a cap that fits only
# the unseeded walk fails exactly on the walk that tests the most.
ASSISTANT_GROUNDED_SEEDED_TURNS = 1

# ⚠️ THE HEREDOC IS MATCHED WITH OR WITHOUT ITS QUOTES, and that is not
# tolerance for sloppiness. Since #1125 each battery row carries a TAB and the
# store set whose data could hold that question's answer, and the broad
# opener's set is `${_TOOL_REGISTRY}` -- so the heredoc is UNQUOTED, because a
# quoted one would ship the variable name to the box as a tool name.
#
# 🔴 THIS REGEX PINNED `<<'QEOF'` AND SILENTLY STOPPED MATCHING when that
# changed. It did not fail loudly: it returned None, the caller took the FLOOR
# (900s) exactly as designed, and the probe's real budget halved from 1800s to
# 900s on a BLOCKING probe whose own runtime note records 2-5 minutes per turn.
# A cap that silently shrinks is how #1601 happened -- a real diagnosis
# reported as a timed-out instrument. Caught by this file's own
# read-the-real-probe arm, which is why that arm reads the shipped file and not
# only a fixture.
#
# The count is of NON-EMPTY LINES, so a tab and a store set on each one change
# nothing about the number of turns.
_GROUNDED_BATTERY_RE = re.compile(
    r"_questions\(\)\s*\{\s*cat <<'?QEOF'?\n(.*?)\nQEOF", re.S
)
_GROUNDED_PER_TURN_RE = re.compile(
    r'CHAT_TIMEOUT="\$\{OSTLER_PROBE_CHAT_TIMEOUT:-(\d+)\}"'
)


def _assistant_grounded_declarations(cm051_dir: Path):
    """(battery_turns, per_turn_seconds) read from the probe file itself.

    Static, so this needs no box and no clock, and the self-test drives it
    directly. Either element is None when it could not be read, and the caller
    takes the floor rather than guessing in the generous direction.
    """
    probe = (cm051_dir / "scripts" / "box_walk_probes" / "probes"
             / "assistant_answers_grounded.sh")
    try:
        text = probe.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return (None, None)
    turns = None
    m = _GROUNDED_BATTERY_RE.search(text)
    if m:
        n = len([ln for ln in m.group(1).split("\n") if ln.strip()])
        turns = n if n > 0 else None
    per_turn = None
    m2 = _GROUNDED_PER_TURN_RE.search(text)
    if m2:
        per_turn = int(m2.group(1))
    return (turns, per_turn)


def _assistant_answers_grounded_timeout_seconds(turns, per_turn) -> int:
    """The per-probe timeout for assistant_answers_grounded.

    A pure function on purpose, the same way
    _people_count_agreement_timeout_seconds is, so the formula can be driven
    with no filesystem behind it.
    """
    explicit = os.environ.get(
        "OSTLER_BOX_WALK_ASSISTANT_GROUNDED_TIMEOUT_SECONDS", ""
    )
    if explicit.strip().isdigit():
        return int(explicit)
    # The probe reads this itself, so the cap must move with it.
    env_turn = os.environ.get("OSTLER_PROBE_CHAT_TIMEOUT", "")
    if env_turn.strip().isdigit():
        per_turn = int(env_turn)
    elif not isinstance(per_turn, int) or per_turn <= 0:
        per_turn = ASSISTANT_GROUNDED_DEFAULT_PER_TURN_SECONDS
    floor_s = ASSISTANT_GROUNDED_TIMEOUT_FLOOR_SECONDS
    if not isinstance(turns, int) or turns <= 0:
        derived = floor_s
    else:
        derived = ((turns + ASSISTANT_GROUNDED_SEEDED_TURNS) * per_turn
                   + ASSISTANT_GROUNDED_TIMEOUT_OVERHEAD_SECONDS)
    return max(floor_s, min(derived, ASSISTANT_GROUNDED_TIMEOUT_CEILING_SECONDS))


# ── data_conservation's CAP IS ITS OWN COLLECT BUDGET PLUS A MARGIN ──
#
# MEASURED: the probe's collect enforces its own wall-clock budget ON THE BOX
# (probes/data_conservation.sh, OSTLER_CONSERVATION_COLLECT_BUDGET_S, default
# 1800) and reports CANNOT-RUN-BUDGET with that reason when it hits it. Phase 2
# gave it the flat 600 s, so on v1.0.124 phase 2 killed it at the flat cap
# before its own budget could speak, and the row read "timed out" instead of
# the probe's reason. The cap here follows whatever budget the probe will read,
# plus a margin for staging, the perl TERM/KILL reap and the adjudication, so
# the probe's own budget always fires first. This does NOT make the collect
# finish: on the v1.0.125 book (512 MB of wiki markdown) it did not finish in
# 5400 s, because its SHOWN stage is O(items x corpus). That is the probe's
# scope, not this cap.
DATA_CONSERVATION_TIMEOUT_MARGIN_SECONDS = 300
DATA_CONSERVATION_TIMEOUT_CEILING_SECONDS = 14400
_DC_BUDGET_RE = re.compile(r'OSTLER_CONSERVATION_COLLECT_BUDGET_S:-([0-9]+)')


def _data_conservation_declared_budget(cm051_dir: Path):
    """The collect budget default the probe file declares, or None if unreadable."""
    probe = (cm051_dir / "scripts" / "box_walk_probes" / "probes"
             / "data_conservation.sh")
    try:
        m = _DC_BUDGET_RE.search(probe.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    return int(m.group(1)) if m else None


def _data_conservation_timeout_seconds(declared) -> int:
    """Per-probe timeout for data_conservation. Pure, so the formula is driven
    with no filesystem behind it. The env the probe itself reads moves the cap
    with it; an unreadable declaration takes the flat cap, never a guess."""
    explicit = os.environ.get("OSTLER_BOX_WALK_DATA_CONSERVATION_TIMEOUT_SECONDS", "")
    if explicit.strip().isdigit():
        return int(explicit)
    env_budget = os.environ.get("OSTLER_CONSERVATION_COLLECT_BUDGET_S", "")
    budget = int(env_budget) if env_budget.strip().isdigit() else declared
    if not isinstance(budget, int) or budget <= 0:
        return BOX_WALK_PROBE_TIMEOUT_SECONDS
    return max(BOX_WALK_PROBE_TIMEOUT_SECONDS,
               min(budget + DATA_CONSERVATION_TIMEOUT_MARGIN_SECONDS,
                   DATA_CONSERVATION_TIMEOUT_CEILING_SECONDS))


SETTLING_JSON_TIMEOUT_MARGIN_SECONDS = 120
SETTLING_JSON_TIMEOUT_CEILING_SECONDS = 2400
_SETTLING_WAIT_RE = re.compile(r'OSTLER_SETTLING_REFRESH_WAIT_S:-([0-9]+)')


def _settling_json_declared_wait(cm051_dir: Path):
    probe = (cm051_dir / "scripts" / "box_walk_probes" / "probes"
             / "settling_json_refreshes.sh")
    try:
        match = _SETTLING_WAIT_RE.search(probe.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    return int(match.group(1)) if match else None


def _settling_json_timeout_seconds(declared) -> int:
    """Fit the declared two-read wait, without moving the global probe cap."""
    explicit = os.environ.get("OSTLER_BOX_WALK_SETTLING_JSON_TIMEOUT_SECONDS", "")
    if explicit.strip().isdigit():
        return int(explicit)
    env_wait = os.environ.get("OSTLER_SETTLING_REFRESH_WAIT_S", "")
    wait = int(env_wait) if env_wait.strip().isdigit() else declared
    if not isinstance(wait, int) or wait <= 0:
        return BOX_WALK_PROBE_TIMEOUT_SECONDS
    return max(BOX_WALK_PROBE_TIMEOUT_SECONDS,
               min(wait + SETTLING_JSON_TIMEOUT_MARGIN_SECONDS,
                   SETTLING_JSON_TIMEOUT_CEILING_SECONDS))


# The box-walk probes' CANNOT-RUN exit code. This is NOT a number invented here:
# scripts/box_walk_probes/run_box_walk.sh:44 declares `EX_CANNOT_RUN=78` and 13
# of the 17 registered probes exit with it when a prerequisite is unreadable.
# It is 78 because that is sysexits.h EX_CONFIG, the same code launchd uses for
# "the job is configured to run something that is not there".
#
# Kept as a named constant rather than a literal so the next reader can see it
# is a shared protocol with the shell side, not a magic number.
EX_CANNOT_RUN = 78


def _box_walk_probe_search_dirs(cm051_dir: Path) -> list:
    """Every directory a probe may be registered in, in resolution order.

    #778. This used to return ONE directory, `scripts/box_walk_probes`, and
    resolve `<name>.sh` directly inside it. At the time the repo had TWO
    populations:

        scripts/box_walk_probes/probes/*.sh    probes with a --self-test
                                               negative control
        scripts/box_walk_probes/*.sh           1 probe, people_seed_and_retrieval,
                                               735 lines, NO negative control

    That split looked deliberate and was documented as such: the runner
    (`run_box_walk.sh`) globs `probes/` ONLY, because phase 1 demands a
    `--self-test` from everything it finds and the flat probe could not supply
    one.

    What was NOT deliberate is that this gate looked only in the flat directory
    while the runner looked only in the subdirectory. The two instruments had
    ZERO probes in common. The gate could resolve exactly one probe -- the one
    the runner never executes -- and the ones the runner does execute were
    unresolvable here, so no manifest could name them.

    Every probe now lives in `probes/`, people_seed_and_retrieval included: it
    gained a `--self-test` and moved, so the runner collects it. Both
    directories are still searched. A flat probe is no longer expected, but a
    resolver that stops finding a file the moment somebody puts it back where
    it used to be is a trap, and the coverage tests below assert over whatever
    is actually on disk rather than over an assumed layout.

    Searching both, subdirectory first, means a probe is visible to the gate
    wherever it is registered, and the coverage test in
    scripts/tests/test_verify_cut_manifest.py asserts every probe on disk is
    declared by at least one manifest row so a new one cannot go dark again.
    """
    root = cm051_dir / "scripts" / "box_walk_probes"
    return [root / "probes", root]


def _resolve_box_walk_probe(cm051_dir: Path, probe: str):
    """Return the path of `probe`, or None. Never guesses outside the registry."""
    for d in _box_walk_probe_search_dirs(cm051_dir):
        candidate = d / f"{probe}.sh"
        if candidate.is_file():
            return candidate
    return None


# Probe rows that took their verdict from phase 1 in this run, by probe name,
# and the number of box_walk_probe rows that reached a box at all. Printed
# beside the summary so a log reader can see which rows were NOT re-run, AND
# whether the phase 1 file was wired: with the take scoped to three probes,
# silence is the normal outcome for the other 23, so the absence of a "taken"
# line carries no information, and an env var that quietly stops being passed
# restores the exact re-run that failed v1.0.89 with the record looking the
# same either way. So when any box row ran, the summary always says what the
# file was: unset, unreadable (with the path), or read (with its row counts).
_PHASE1_TAKEN: list = []
_BOX_WALK_ROWS_SEEN: list = []


def _phase1_summary_line() -> str:
    """One line on the state of OSTLER_PHASE1_VERDICTS, printed whenever a
    box_walk_probe row reached a box. Never silent."""
    path = os.environ.get("OSTLER_PHASE1_VERDICTS")
    if not path:
        return ("  box_walk_probe rows: OSTLER_PHASE1_VERDICTS is UNSET, so every probe row "
                "was measured here, the seed-dependent ones included, after "
                "run_box_walk.sh's forgets; the replay is not taking phase 1 verdicts")
    try:
        with open(path, encoding="utf-8") as fh:
            rows = [ln.rstrip("\n").split("\t") for ln in fh
                    if ln.strip() and not ln.startswith("#")]
    except OSError as e:
        return (f"  box_walk_probe rows: OSTLER_PHASE1_VERDICTS={path} is UNREADABLE "
                f"({e.__class__.__name__}: {e}), so every probe row was measured here, "
                f"the seed-dependent ones included, after run_box_walk.sh's forgets")
    seeded = sum(1 for r in rows if len(r) > 4 and r[4].strip() == "seed-fixture")
    taken = ", ".join(sorted(_PHASE1_TAKEN)) if _PHASE1_TAKEN else "none"
    return (f"  box_walk_probe rows: OSTLER_PHASE1_VERDICTS={path} read, {len(rows)} row(s), "
            f"{seeded} marked seed-fixture; {len(_PHASE1_TAKEN)} row(s) took the phase 1 "
            f"verdict (fixture present then, forgotten since) and were not re-run: {taken}; "
            f"every other probe row was measured again"
            + f"; live-state rows not on the reuse allowlist (measured again): {len(_LIVE_NOT_ALLOWLISTED)}"
            + f"; allowlisted rows reused from this walk: {len(_LIVE_REUSE_SOURCES)}"
            + (" (" + ", ".join(sorted(_LIVE_REUSE_SOURCES)) + ")" if _LIVE_REUSE_SOURCES else "")
            + ("; live-state rows NOT reused: " + "; ".join(_LIVE_REUSE_REFUSED)
               if _LIVE_REUSE_REFUSED else ""))


def _phase1_verdict(probe: str):
    """The verdict run_box_walk.sh recorded for this probe in THIS QA run, or None.

    OSTLER_PHASE1_VERDICTS names a TSV that run_box_walk.sh appends to as it
    goes: <probe>\t<PASS|FAIL|CANNOT-RUN|BROKEN>\t<utc>\t<reason>\t<fixture>.
    Phase 1 runs every probe against the seed fixture with its negative control
    first. Until 2026-09-10 phase 2 ran the same script AGAIN, after
    run_box_walk.sh had forgotten the seeds, so a fixture-dependent probe asked
    its questions of stores that had been deliberately emptied (v1.0.89:
    assistant_answers_grounded read 2 of 3 tool_found_nothing right after
    SEED-FORGET OK, having read 4 of 4 grounded in phase 1). Directive item 5
    says the grounded probe runs against the seed fixture; the only run that
    does is phase 1, so the row takes that verdict and says so.

    ONLY rows whose fixture column reads seed-fixture are taken (run_box_walk.sh
    writes it from its own SEED_DEPENDENT_PROBES list). A probe that reads live
    state is run here again, as before, because that second reading is an
    independent measurement: on v1.0.89 it is what caught the graph and the
    vector store diverging by 44 mid-tick while phase 1 had read them equal.
    Taking every row would have turned 26 of that manifest's 30 rows into an
    echo of phase 1.

    Unset, unreadable, no row for this probe, or a row not marked seed-fixture
    -> None -> the probe is run here exactly as before. BROKEN (the probe's own
    negative control did not fire) is a defect and reads FAIL, never PASS:
    re-running a broken probe used to let it pass here.
    """
    path = os.environ.get("OSTLER_PHASE1_VERDICTS")
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            rows = [ln.rstrip("\n").split("\t") for ln in fh
                    if ln.strip() and not ln.startswith("#")]
    except OSError:
        return None
    hit = None
    for r in rows:
        if len(r) >= 2 and r[0] == probe:
            hit = r          # last row wins: the latest verdict phase 1 reached
    if hit is None:
        return None
    fixture = hit[4].strip() if len(hit) > 4 else ""
    if fixture != "seed-fixture":
        # A live-state probe. It used to be measured again unconditionally. It
        # is now taken ONLY when this walk's own identity matches the file's
        # (see _live_reuse) and the recorded verdict is a PASS.
        return _live_reuse(probe, path, hit)
    status = hit[1].strip()
    when = hit[2].strip() if len(hit) > 2 else "?"
    why = hit[3].strip() if len(hit) > 3 else ""
    if status == "BROKEN":
        return ("FAIL", when,
                "phase 1 marked the probe BROKEN (its negative control did not fire): "
                + why, "seed")
    if status not in ("PASS", "FAIL", "CANNOT-RUN"):
        return None          # a word this reader does not know: measure, do not trust
    return (status, when, why, "seed")


# A live-state probe row may be reused from phase 1 ONLY when it is on manifest_reuse_allowlist.tsv AND all of these hold.
# Each is read from the SAME verdicts file header and compared with a value the
# caller measured independently for THIS manifest run, so a file left over from
# another walk, another box or another build can never satisfy it:
#   walk_id            the walk log this run belongs to (post_walk_qa.sh PROBE_LOG)
#   box_fp             sha256(box host)[0:16]
#   installed_version  the version read off the box, re-read at manifest time
# Any missing header, missing expected value or mismatch -> re-run, with the
# reason kept in _LIVE_REUSE_REFUSED and printed in the summary. Only PASS is
# ever reused for a live row: FAIL, CANNOT-RUN, BROKEN, ADVISORY or an unknown
# word is measured again, so nothing here can turn a non-pass into a pass.
# OSTLER_MANIFEST_REUSE_LIVE=0 switches the whole thing off.
_LIVE_REUSE_REFUSED: list = []
_LIVE_REUSE_SOURCES: list = []
_LIVE_NOT_ALLOWLISTED: list = []


def _verdict_file_headers(path: str) -> dict:
    out: dict = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for ln in fh:
                m = re.match(r"^#\s+(walk_id|box_fp|installed_version)\s+(\S.*?)\s*$", ln)
                if m:
                    out[m.group(1)] = m.group(2)
    except OSError:
        pass
    return out


def _expected_walk_identity() -> dict:
    box = os.environ.get("OSTLER_BOX_HOST", "")
    box_fp = os.environ.get("OSTLER_WALK_BOX_FP", "")
    if not box_fp and box:
        box_fp = hashlib.sha256(box.encode()).hexdigest()[:16]
    return {
        "walk_id": os.environ.get("OSTLER_WALK_ID", ""),
        "box_fp": box_fp,
        "installed_version": os.environ.get("OSTLER_WALK_INSTALLED_VERSION", ""),
    }


def _reuse_allowlist() -> dict:
    """probe -> one-line reason, from scripts/box_walk_probes/manifest_reuse_allowlist.tsv
    (OSTLER_MANIFEST_REUSE_ALLOWLIST overrides the path; an unreadable file is an EMPTY allowlist = reuse nothing)."""
    path = os.environ.get("OSTLER_MANIFEST_REUSE_ALLOWLIST") or str(
        Path(__file__).resolve().parent / "box_walk_probes" / "manifest_reuse_allowlist.tsv")
    out: dict = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for ln in fh:
                if not ln.strip() or ln.startswith("#"):
                    continue
                cols = ln.rstrip("\n").split("\t")
                if len(cols) >= 2 and cols[0].strip() and cols[1].strip():
                    out[cols[0].strip()] = cols[1].strip()
    except OSError:
        pass
    return out


def _live_reuse(probe: str, path: str, row: list):
    if os.environ.get("OSTLER_MANIFEST_REUSE_LIVE", "1") == "0":
        return None
    def refuse(why):
        _LIVE_REUSE_REFUSED.append(f"{probe}: {why}")
        return None
    if probe not in _reuse_allowlist():
        _LIVE_NOT_ALLOWLISTED.append(probe)
        return None
    status = row[1].strip() if len(row) > 1 else ""
    if status != "PASS":
        return refuse(f"phase 1 verdict was {status or 'empty'}, not PASS; measured again")
    expected = _expected_walk_identity()
    recorded = _verdict_file_headers(path)
    for key in ("walk_id", "box_fp", "installed_version"):
        if not expected[key]:
            return refuse(f"this run has no {key}; measured again")
        if key not in recorded:
            return refuse(f"verdicts file has no {key} header; measured again")
        if key == "installed_version":
            same = recorded[key].lstrip("v") == expected[key].lstrip("v")
        else:
            same = recorded[key] == expected[key]
        if not same:
            return refuse(f"{key} mismatch (file {recorded[key]!r}, this run {expected[key]!r}); measured again")
    when = row[2].strip() if len(row) > 2 else "?"
    return ("PASS", when, "", "live")


def _box_walk_evidence_dir() -> Path:
    """Where a non-PASS probe's FULL output survives this run, for a person to
    read afterwards.

    WHY THIS EXISTS. This function used to keep only the last line of a
    probe's stdout, truncated to 200 characters -- enough for the probe's own
    closing VERDICT sentence and nothing above it. no_unexpected_egress prints
    the offending process and remote address on the lines BEFORE that verdict
    (probe_note, in scripts/box_walk_probes/probes/no_unexpected_egress.sh),
    so on a real failure that identifying detail was destroyed before anyone
    could read it. Measured: two consecutive cuts with a red
    no_unexpected_egress and no recoverable holder or address in either --
    the defect could not be attributed, bisected, or fixed.

    NEVER under a path this repo tracks. A box-walk probe runs against a live
    customer machine and its output can carry paths, process names and remote
    addresses -- the exact reason walks/*.tsv (public, committed) has only
    ever carried probe NAMES, never probe OUTPUT (see the "NAMES ONLY, never a
    probe's output" note in scripts/post_walk_qa.sh). ~/.ostler/ is already
    the operator-local, untracked home for this kind of detail --
    scripts/post_walk_qa.sh's own PROBE_LOG lives under ~/.ostler/walks/.

    OSTLER_BOX_WALK_EVIDENCE_DIR lets a caller that already keeps a per-run
    directory point this at THAT run instead of a fresh directory on every
    invocation.
    """
    override = os.environ.get("OSTLER_BOX_WALK_EVIDENCE_DIR")
    if override:
        return Path(override)
    return Path.home() / ".ostler" / "walks" / "evidence"


def _write_box_walk_evidence(probe: str, status: str, exit_code: Optional[int],
                              stdout: Optional[bytes], stderr: Optional[bytes]) -> str:
    """Persist a non-PASS probe's full stdout+stderr and return where.

    Returns a path on success, or a string starting "UNWRITEABLE:" naming why
    not -- this NEVER raises and never silently drops the attempt. A detail
    line that says the write itself failed is still more actionable than one
    that is silent about it.
    """
    try:
        evdir = _box_walk_evidence_dir()
        evdir.mkdir(parents=True, exist_ok=True)
        now = datetime.datetime.now(datetime.timezone.utc)
        ts = now.strftime("%Y%m%dT%H%M%S.%fZ")
        evidence_file = evdir / f"{probe}.{status}.{ts}.{os.getpid()}.log"
        with open(evidence_file, "w", encoding="utf-8") as fh:
            fh.write(f"# probe    {probe}\n")
            fh.write(f"# status   {status}\n")
            fh.write(f"# exit     {exit_code}\n")
            fh.write(f"# recorded {ts}\n")
            fh.write("#\n# Operator-local and untracked ON PURPOSE: this can name paths,\n")
            fh.write("# process names and remote addresses. Never move it under a tracked path.\n")
            fh.write("\n=== stdout ===\n")
            fh.write((stdout or b"").decode("utf-8", "replace"))
            fh.write("\n=== stderr ===\n")
            fh.write((stderr or b"").decode("utf-8", "replace"))
        return str(evidence_file)
    except OSError as e:
        return f"UNWRITEABLE: {e.__class__.__name__}: {e}"


def check_box_walk_probe(entry: dict, ctx: dict) -> Result:
    """Invoke a named box-walk probe shell script and return its result.

    Runtime probes require the box to be reachable; when OSTLER_BOX_HOST is
    not set the primitive returns SKIP so CI + local dev pass cleanly. When
    the env var IS set the probe MUST exit 0 to PASS.
    """
    proof = entry["proof"]
    probe = proof["probe"]
    cm051_dir = ctx["cm051_dir"]

    if not os.environ.get("OSTLER_BOX_HOST"):
        # 🔴 #713. This SKIP is correct in CI and on a dev box -- there is no
        # machine to probe -- but it is NOT correct during a cut, and until
        # 2026-08-17 nothing distinguished the two.
        #
        # Measured before the fix: OSTLER_BOX_HOST is set NOWHERE. Zero hits
        # across OS003, which is the canonical cut mechanism, and in CM051 only
        # inside scripts/tests/. Two manifests declare box_walk_probe rows
        # (cut-manifests/permanent.yaml and v1.0.12.yaml), so those rows have
        # returned SKIP on every cut that has ever run, main() exits 0 while
        # fails == 0, and the summary printed a skip COUNT with no names.
        #
        # This primitive exists precisely to catch what static gates cannot --
        # the seed-and-query round trip on a real box. It is the machinery
        # behind "acceptance is the box walk, not the cut log". It had never
        # executed, and nothing said so.
        #
        # --require-runtime-proofs makes the distinction explicit rather than
        # implicit: a declared runtime proof that COULD NOT RUN is a failure,
        # because "not known to have failed" is not evidence.
        if ctx.get("require_runtime_proofs"):
            return Result(entry["id"], entry["title"], "box_walk_probe", "FAIL",
                          "OSTLER_BOX_HOST not set and --require-runtime-proofs is on: "
                          "this row declares a RUNTIME proof and no runtime proof happened",
                          entry.get("source_pr", ""))
        return Result(entry["id"], entry["title"], "box_walk_probe", "SKIP",
                      "OSTLER_BOX_HOST not set (runtime probe requires a reachable box)",
                      entry.get("source_pr", ""))

    _BOX_WALK_ROWS_SEEN.append(probe)
    script = _resolve_box_walk_probe(cm051_dir, probe)
    if script is None:
        searched = ", ".join(
            str(d / f"{probe}.sh") for d in _box_walk_probe_search_dirs(cm051_dir)
        )
        # `probe={probe}` (not `probe {probe!r}`) ON PURPOSE, matching every
        # other box_walk_probe detail below: a caller reconstructing WHICH
        # probe a phase-2 FAIL/CANNOT-RUN row names (scripts/post_walk_qa.sh
        # extends the walk record's failed_probe/not_measured_probe rows to
        # cover this phase) parses this exact prefix, and a probe that could
        # not even be found is as attributable as one that ran and failed.
        return Result(entry["id"], entry["title"], "box_walk_probe", "FAIL",
                      f"probe={probe} not registered. Searched: {searched}",
                      entry.get("source_pr", ""))
    phase1 = _phase1_verdict(probe)
    if phase1 is not None:
        status, when, why, kind = phase1
        if kind == "live":
            _LIVE_REUSE_SOURCES.append(probe)
            src = os.environ.get("OSTLER_PHASE1_VERDICTS", "?")
            walk_log = os.environ.get("OSTLER_WALK_ID", "?")
            print(f"  REUSED probe={probe} PASS from this walk's full pass (recorded {when}); "
                  f"source evidence={src} walk_log={walk_log}; same walk id, box and "
                  f"installed version; not re-run",
                  file=(sys.stderr if "--json" in sys.argv else sys.stdout), flush=True)
            detail = (f"probe={probe} reused the PASS recorded by this walk's full pass at "
                      f"{when} (same walk id, box and installed version; source={src}); not re-run")
            return Result(entry["id"], entry["title"], "box_walk_probe", status, detail,
                          entry.get("source_pr", ""))
        _PHASE1_TAKEN.append(probe)
        detail = (f"probe={probe} took the phase 1 verdict {status} (run_box_walk.sh at "
                  f"{when}, seed fixture present, negative control first); not re-run "
                  f"after the forgets")
        if why:
            detail += f" reason={why[:200]!r}"
        return Result(entry["id"], entry["title"], "box_walk_probe", status, detail,
                      entry.get("source_pr", ""))
    # THE CAP IS PER-PROBE FOR people_count_agreement, AND IT SCALES WITH THE
    # BOOK. Every other probe still takes the flat BOX_WALK_PROBE_TIMEOUT_SECONDS
    # above -- "until the cap is per-probe" is no longer true for this one, and
    # it is the one it was measured false against: 8700 real people, timed out
    # at the flat 600s cap sized for the largest book ever walked (~1800).
    _timeout_s = BOX_WALK_PROBE_TIMEOUT_SECONDS
    _timeout_persons: Optional[int] = None
    _grounded_turns = None
    _grounded_per_turn = None
    _settling_wait = None
    if probe == "people_count_agreement":
        _timeout_persons = _people_count_for_timeout(cm051_dir)
        _timeout_s = _people_count_agreement_timeout_seconds(_timeout_persons)
    elif probe == "assistant_answers_grounded":
        # #1601. Read from the probe's OWN declarations, never guessed. The
        # flat cap is 600s and this probe's own note documents up to ~15
        # minutes for the default battery, so inheriting the flat cap
        # guaranteed a CANNOT-RUN on a slow-but-normal walk.
        _grounded_turns, _grounded_per_turn = _assistant_grounded_declarations(cm051_dir)
        _timeout_s = _assistant_answers_grounded_timeout_seconds(
            _grounded_turns, _grounded_per_turn
        )
    elif probe == "settling_json_refreshes":
        _settling_wait = _settling_json_declared_wait(cm051_dir)
        _timeout_s = _settling_json_timeout_seconds(_settling_wait)
    elif probe == "data_conservation":
        _timeout_s = _data_conservation_timeout_seconds(
            _data_conservation_declared_budget(cm051_dir)
        )
    elif "OSTLER_BOX_WALK_PROBE_TIMEOUT_SECONDS" not in os.environ:
        _timeout_s = BOX_WALK_MEASURED_TIMEOUT_SECONDS.get(probe, _timeout_s)
    try:
        result = subprocess.run(
            ["/bin/bash", str(script)],
            capture_output=True, check=False,
            timeout=_timeout_s,
        )
    except subprocess.TimeoutExpired as e:
        # A TIMEOUT IS CANNOT-RUN, NOT A FAILURE, AND THE DIFFERENCE IS NOT
        # PEDANTIC. MEASURED 2026-09-06 on the first live-box run of this
        # manifest: assistant_answers_grounded was 1 of 12 FAILs, reported as
        # "probe invocation failed: ... timed out". Re-run with no cap it
        # COMPLETES and returns a precise verdict -- 2 of 3 questions answered
        # without reaching the customer's own data. The cap had replaced a
        # diagnosis with an instrument error, and the row was counted beside
        # genuine defects in the summary.
        #
        # A probe that drives a real conversation over a websocket against a
        # local model is legitimately slow. The cap is right for a probe that
        # greps a file and wrong for that one. people_count_agreement is the
        # other shape: not slow because it talks to a model, slow because it
        # waits on a convergence whose cost is measured in install.sh, so its
        # cap is derived above rather than raised by hand.
        #
        # CANNOT-RUN is already a first-class status here: it is rendered,
        # counted separately, and excluded from the "ran" denominator. This arm
        # simply never used it.
        #
        # WHATEVER THE PROBE MANAGED TO PRINT BEFORE THE KILL IS STILL
        # EVIDENCE. subprocess.TimeoutExpired carries .stdout/.stderr with
        # whatever capture_output had buffered at the moment it was killed --
        # dropping that on the same reasoning as a genuine FAIL would repeat
        # the exact defect this file exists to fix. Computed ONCE, above the
        # people_count_agreement branch below, so both CANNOT-RUN messages
        # carry the same pointer.
        evidence_path = _write_box_walk_evidence(probe, "CANNOT-RUN", None,
                                                  e.stdout, e.stderr)
        if probe == "people_count_agreement":
            # `probe={probe}`, not `probe {probe!r}`: matches the convention
            # every other box_walk_probe detail uses so a caller (scripts/
            # post_walk_qa.sh's phase-2 name extraction) can recover which
            # probe this CANNOT-RUN names.
            return Result(entry["id"], entry["title"], "box_walk_probe", "CANNOT-RUN",
                          f"probe={probe} exceeded its population-scaled timeout of "
                          f"{_timeout_s}s (persons="
                          f"{_timeout_persons if _timeout_persons is not None else 'unreadable, floor applied'}"
                          f") and was killed. NOTHING was measured: this is not a failing "
                          f"probe, it is an unrun one. Re-run it directly with no cap, or "
                          f"raise OSTLER_BOX_WALK_PEOPLE_COUNT_TIMEOUT_CEILING, to get its "
                          f"verdict. full_output={evidence_path}",
                          entry.get("source_pr", ""))
        if probe == "assistant_answers_grounded":
            # Its cap is derived from its own declarations, so the row says
            # which numbers produced it rather than naming a constant that is
            # not the one that applied. A reader who sees "4 turns x 420s"
            # can check both against the probe file.
            return Result(entry["id"], entry["title"], "box_walk_probe", "CANNOT-RUN",
                          f"probe={probe} exceeded its declaration-derived timeout of "
                          f"{_timeout_s}s (battery="
                          f"{_grounded_turns if _grounded_turns is not None else 'unreadable, floor applied'}"
                          f" + {ASSISTANT_GROUNDED_SEEDED_TURNS} seeded turn, per-turn "
                          f"ceiling="
                          f"{_grounded_per_turn if _grounded_per_turn is not None else 'unreadable'}"
                          f"s) and was killed. NOTHING was measured: this is not a failing "
                          f"probe, it is an unrun one. Re-run it directly with no cap, or "
                          f"raise OSTLER_BOX_WALK_ASSISTANT_GROUNDED_TIMEOUT_SECONDS, to "
                          f"get its verdict. full_output={evidence_path}",
                          entry.get("source_pr", ""))
        if probe == "settling_json_refreshes":
            return Result(entry["id"], entry["title"], "box_walk_probe", "CANNOT-RUN",
                          f"probe={probe} exceeded its declaration-derived timeout of "
                          f"{_timeout_s}s (declared wait="
                          f"{_settling_wait if _settling_wait is not None else 'unreadable, floor applied'}"
                          f"s) and was killed. NOTHING was measured: this is not a failing "
                          f"probe, it is an unrun one. Re-run it directly with no cap, or "
                          f"raise OSTLER_BOX_WALK_SETTLING_JSON_TIMEOUT_SECONDS, to get its "
                          f"verdict. full_output={evidence_path}",
                          entry.get("source_pr", ""))
        if (probe in BOX_WALK_MEASURED_TIMEOUT_SECONDS
                and "OSTLER_BOX_WALK_PROBE_TIMEOUT_SECONDS" not in os.environ):
            observed_max = _timeout_s // BOX_WALK_MEASURED_TIMEOUT_FACTOR
            return Result(entry["id"], entry["title"], "box_walk_probe", "CANNOT-RUN",
                          f"probe={probe} exceeded its measured-duration timeout of "
                          f"{_timeout_s}s ({BOX_WALK_MEASURED_TIMEOUT_FACTOR}x the observed "
                          f"maximum of {observed_max}s) and was killed. NOTHING was measured: "
                          f"this is not a failing probe, it is an unrun one. Re-run it directly "
                          f"with no cap to get its verdict. full_output={evidence_path}",
                          entry.get("source_pr", ""))
        return Result(entry["id"], entry["title"], "box_walk_probe", "CANNOT-RUN",
                      f"probe={probe} exceeded BOX_WALK_PROBE_TIMEOUT_SECONDS="
                      f"{BOX_WALK_PROBE_TIMEOUT_SECONDS}s and was killed. NOTHING was "
                      f"measured: this is not a failing probe, it is an unrun one. "
                      f"Re-run it directly with no cap to get its verdict. "
                      f"full_output={evidence_path}",
                      entry.get("source_pr", ""))
    except FileNotFoundError as e:
        # A probe that is not on disk IS a defect, and stays a FAIL: the row
        # names a runtime proof that does not exist. Nothing ran, so there is
        # no process output to preserve -- unlike the branches below, this one
        # never writes an evidence file.
        return Result(entry["id"], entry["title"], "box_walk_probe", "FAIL",
                      f"probe={probe} invocation failed: {e}", entry.get("source_pr", ""))
    exit_code = result.returncode
    stdout_snippet = result.stdout.decode("utf-8", "replace").strip().splitlines()[-1:] or [""]
    stderr_snippet = result.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or [""]

    # THREE STATES, BECAUSE THE PROBES SPEAK THREE.
    #
    # This was `ok = (exit_code == 0); status = "PASS" if ok else "FAIL"` -- a
    # two-state predicate over a three-state protocol.
    #
    # scripts/box_walk_probes/run_box_walk.sh:44 declares `EX_CANNOT_RUN=78` and
    # 13 of the 17 registered probes honour it. This function had never heard of
    # it, so a probe that could not MEASURE was reported as a defect in the
    # ARTEFACT.
    #
    # MEASURED on the 2026-08-26T14:17:14Z walk of the v1.0.47 box:
    #   pair_state_agreement exit=78
    #   "VERDICT: CANNOT-RUN -- only 1 of 3 pairing signals were readable --
    #    one signal cannot contradict itself, so this would pass forever."
    # and the row was recorded FAIL. It went onto the cut-blocker list as a real
    # pairing defect. It was not one. That is a false accusation, and it sends
    # whoever reads the report hunting a bug that was never detected while the
    # actual fault -- a signal nobody could read -- goes unsaid.
    #
    # WHY THE ORIGINAL AUTHOR PICKED FAIL, AND WHY "JUST USE SKIP" IS WRONG.
    # This file's vocabulary was PASS / FAIL / SKIP, and main() ends with
    # `return 0 if fails == 0 else 1` -- SKIP does not block. Faced with two
    # options the author took the one that stops a cut, which was the right
    # instinct. Mapping 78 to SKIP would fix the label by turning a blocking
    # gate into a non-blocking one, and a cut would sail through on unmeasured
    # pairing, egress and signing. That is a worse defect than the one being
    # fixed.
    #
    # So CANNOT-RUN is a FOURTH status that still counts toward the exit code
    # (see main(): cannot_runs are added to the blocking total) but reports as
    # what it is. Blocking is preserved; only the label is repaired.
    if exit_code == 0:
        status = "PASS"
    elif exit_code == EX_CANNOT_RUN:
        status = "CANNOT-RUN"
    else:
        status = "FAIL"
    detail = f"probe={probe} exit={exit_code} stdout={stdout_snippet[0][:200]!r}"
    if status != "PASS" and stderr_snippet[0]:
        detail += f" stderr={stderr_snippet[0][:200]!r}"
    # 🔴 THE LAST LINE ALONE IS THE VERDICT SENTENCE, NOT THE EVIDENCE.
    #
    # stdout_snippet/stderr_snippet above are each ONE line -- the probe's own
    # closing "VERDICT: ..." -- because lib/probe.sh's probe_fail() prints that
    # sentence last and exits immediately after. Everything a probe prints
    # BEFORE its verdict (probe_note, probe_examined) is the actual finding:
    # no_unexpected_egress names the offending process and remote address on
    # exactly those lines. Truncating to the last 200 characters of the last
    # line discards them, which is why two consecutive real failures of that
    # probe could not be attributed to a holder or an address by anyone
    # reading only this detail string.
    #
    # So a non-PASS status ALSO gets its full, untruncated stdout+stderr
    # written to an evidence file (see _write_box_walk_evidence) and the path
    # is appended here. The short verdict line above stays as the thing a
    # human reads first; the path is where the rest of it survives.
    if status != "PASS":
        evidence_path = _write_box_walk_evidence(probe, status, exit_code,
                                                  result.stdout, result.stderr)
        detail += f" full_output={evidence_path}"
    return Result(entry["id"], entry["title"], "box_walk_probe", status, detail, entry.get("source_pr", ""))


# ---------------------------------------------------------------------------
# payload_version_matches_daemon_version — cut-time integrity check that the
# (B-lite) embedded payload version matches the actual bundled daemon binary's
# --version output. Catches "VERSION file right, wrong binary bundled" and the
# reverse. Normalises three formats to a common semver core:
#   `hub-vX.Y.Z`    -> `X.Y.Z`
#   `zeroclaw X.Y.Z` -> `X.Y.Z`
#   `X.Y.Z`         -> `X.Y.Z`
# Anything else is a parse error and FAILs the gate.
# ---------------------------------------------------------------------------

_SEMVER_CORE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def _normalise_version(raw: str) -> str:
    """Normalise a version string to its semver core, or raise ValueError.

    Accepts `hub-vX.Y.Z`, `zeroclaw X.Y.Z`, and bare `X.Y.Z`. Anything else is
    a parse error. Matches the parser TNM uses in `upgrade_reconcile::SemVer::parse`
    (oa #238) so cut-time and runtime speak the same version dialect.
    """
    s = raw.strip()
    # Strip known prefixes.
    if s.startswith("hub-v"):
        s = s[len("hub-v"):]
    elif s.startswith("zeroclaw "):
        s = s[len("zeroclaw "):]
    # If there is trailing content past the semver core (e.g. `X.Y.Z@sha`),
    # trim to the leading semver segment only.
    m = re.match(r"(\d+)\.(\d+)\.(\d+)", s)
    if m is None:
        raise ValueError(f"unparseable version: {raw!r}")
    core = f"{m.group(1)}.{m.group(2)}.{m.group(3)}"
    if not _SEMVER_CORE.match(core):
        raise ValueError(f"unparseable version core: {raw!r}")
    return core


def check_payload_version_matches_daemon_version(entry: dict, ctx: dict) -> Result:
    """Assert `ostler-payload/VERSION` matches the cut's DAEMON_VERSION release pin.

    The bundled daemon binary reports the FROZEN Cargo workspace version
    (0.4.1) by design (releases go by git tag +1; see
    reference_ostler_assistant_version_field_frozen), so `--version` structurally
    cannot equal the release version. Instead this compares the payload VERSION
    against the authoritative release pin: env `DAEMON_VERSION` (exported by
    `make ship`), falling back to the gui/Makefile `DAEMON_VERSION ?=` default.
    Both values are normalised to the semver core via `_normalise_version` before
    comparison. The daemon binary is still checked for *presence*. SKIPs when the
    built app is not present (local dev, pre-build CI). FAILs on any read error,
    a missing/unresolvable pin, or an unparseable version. A binary-IDENTITY
    check (bundled SHA vs DAEMON_SHA256) is a separate follow-up.
    """
    app_path = ctx["app_path"]
    if not app_path.exists():
        return Result(entry["id"], entry["title"], "payload_version_matches_daemon_version",
                      "SKIP", f"built app not present at {app_path} (has DMG been built?)",
                      entry.get("source_pr", ""))
    payload_root = app_path / "Contents" / "Resources" / "ostler-payload"
    if not payload_root.is_dir():
        # The (B-lite) payload is embedded inside the Hub Ostler.app, which the
        # OstlerInstaller.app bundles under Contents/Resources/. When app_path is
        # the outer OstlerInstaller (the DMG-cut case), the payload lives one
        # bundle deeper -- descend into the nested Hub. (Sibling checks
        # file_exists_in_artefact resolve this via resolve_target; mirror it here.)
        _nested = sorted(app_path.glob("Contents/Resources/*.app/Contents/Resources/ostler-payload"))
        if _nested:
            payload_root = _nested[0]
    version_file = payload_root / "VERSION"

    # The payload daemon is an .app BUNDLE, not a bare binary.
    #
    # gui/Makefile:1142 dittos ../assistant-agent/OstlerAssistant.app into the
    # payload, :1143 chmods its inner binary, :1148 hard-fails if that inner
    # binary is absent, and :1163 codesign-verifies the bundle against the
    # V95N2B8X7A team pin. Since #890 (7bff33d, 2026-08-20) :1154 ALSO hard-fails
    # if the legacy bare-binary path exists at all -- install.sh upgrade-mode
    # resolves _UPG_PAYLOAD_APP first and refuses a bare binary with exit 20, so
    # shipping both shapes invites the wrong one.
    #
    # This predicate was left pointing at the legacy path when #890 moved the
    # shape. v1.0.37 was cut BEFORE #890 (03:46Z; #890 merged 09:14Z) and passed
    # honestly. v1.0.38 is the first cut after it -- and the row demanded exactly
    # the state `make ship` now refuses to build, so it could not have passed at
    # any point after #890 merged.
    #
    # Keep this path identical to the one gui/Makefile:1148 enforces. If the
    # payload shape moves again, BOTH must move together.
    daemon_app = payload_root / "assistant-agent" / "OstlerAssistant.app"
    daemon_bin = daemon_app / "Contents" / "MacOS" / "ostler-assistant"
    legacy_bin = payload_root / "assistant-agent" / "bin" / "ostler-assistant"

    if not version_file.is_file():
        return Result(entry["id"], entry["title"], "payload_version_matches_daemon_version",
                      "FAIL", f"payload VERSION file missing at {version_file}",
                      entry.get("source_pr", ""))
    if not daemon_bin.is_file():
        # Name the shape drift explicitly rather than reporting a bare "missing".
        # On 2026-08-21 the undifferentiated message cost hours: it could not
        # distinguish "the daemon is absent" from "the daemon is present under a
        # path this predicate stopped tracking", and the two need opposite fixes.
        if legacy_bin.is_file():
            return Result(entry["id"], entry["title"], "payload_version_matches_daemon_version",
                          "FAIL",
                          f"payload carries the LEGACY bare-binary daemon at {legacy_bin} "
                          f"instead of the .app bundle at {daemon_bin} -- install.sh "
                          f"upgrade-mode refuses the bare shape with exit 20, and "
                          f"gui/Makefile:1154 refuses to build it",
                          entry.get("source_pr", ""))
        return Result(entry["id"], entry["title"], "payload_version_matches_daemon_version",
                      "FAIL", f"payload daemon binary missing at {daemon_bin}",
                      entry.get("source_pr", ""))

    try:
        payload_raw = version_file.read_text(encoding="utf-8", errors="replace").strip()
    except (PermissionError, OSError) as e:
        return Result(entry["id"], entry["title"], "payload_version_matches_daemon_version",
                      "FAIL", f"reading VERSION failed: {e}", entry.get("source_pr", ""))
    # The daemon binary's `--version` reports the FROZEN Cargo workspace version
    # (0.4.1; releases go by git tag +1, Cargo is intentionally NOT bumped -- see
    # reference_ostler_assistant_version_field_frozen), so it structurally cannot
    # equal the release version and this gate could never pass for any release
    # != 0.4.1. Compare the payload VERSION against the cut's DAEMON_VERSION pin
    # (the authoritative release version) instead: env DAEMON_VERSION (exported
    # through `make ship`), falling back to the gui/Makefile `DAEMON_VERSION ?=`
    # default. A proper binary-IDENTITY gate (bundled-binary SHA vs DAEMON_SHA256)
    # is the real "did we ship the right daemon" check and is a separate follow-up
    # that --version structurally cannot provide.
    expected_raw = os.environ.get("DAEMON_VERSION", "").strip()
    if not expected_raw:
        mk = ctx["cm051_dir"] / "gui" / "Makefile"
        try:
            for line in mk.read_text(encoding="utf-8", errors="replace").splitlines():
                s = line.strip()
                if s.startswith("DAEMON_VERSION") and "?=" in s:
                    expected_raw = s.split("?=", 1)[1].strip()
                    break
        except OSError:
            pass
    if not expected_raw:
        return Result(entry["id"], entry["title"], "payload_version_matches_daemon_version",
                      "FAIL", "could not resolve DAEMON_VERSION (env or gui/Makefile pin)",
                      entry.get("source_pr", ""))

    try:
        payload_norm = _normalise_version(payload_raw)
    except ValueError as e:
        return Result(entry["id"], entry["title"], "payload_version_matches_daemon_version",
                      "FAIL", f"payload VERSION unparseable: {e}",
                      entry.get("source_pr", ""))
    try:
        expected_norm = _normalise_version(expected_raw)
    except ValueError as e:
        return Result(entry["id"], entry["title"], "payload_version_matches_daemon_version",
                      "FAIL", f"DAEMON_VERSION pin unparseable: {e}",
                      entry.get("source_pr", ""))

    ok = payload_norm == expected_norm
    status = "PASS" if ok else "FAIL"
    detail = (f"payload_raw={payload_raw!r} pinned_DAEMON_VERSION={expected_raw!r} "
              f"payload_norm={payload_norm} pin_norm={expected_norm} "
              f"(binary --version is the frozen Cargo version by design; compared vs release pin)")
    return Result(entry["id"], entry["title"], "payload_version_matches_daemon_version",
                  status, detail, entry.get("source_pr", ""))


# ---------------------------------------------------------------------------
# pinned_artefact_freshness -- close the class of failure where CM051 downloads
# a pre-built tarball at cut time and merged-to-main fixes in the source repo
# silently miss the DMG because the tarball was tagged BEFORE the fix merged.
#
# The v1.0.13 near-miss (2026-07-30): DAEMON_VERSION pin was hub-v0.4.39, tagged
# from oa/main at 16687ed6. By cut time oa/main had advanced 5 commits including
# task #148 (has_ever_paid sticky bit) + #149 (hub-vX.Y.Z tag-push wiring), both
# in crates/*. The pinned tarball structurally could not contain them. TNM
# caught it by inspection. This primitive catches it by mechanism.
#
# Contract:
#   1. Read pinned version from `pinned_version_source.file` using its regex
#      (capture group 1 is the version).
#   2. Format to a source-repo tag via `tag_format` (e.g. `hub-v{version}`).
#   3. `gh api repos/{source_repo}/git/refs/tags/{tag}` -> tag SHA. For
#      annotated tags (`object.type == "tag"`), follow one hop through
#      `git/tags/{sha}` to reach the commit. For lightweight tags
#      (`object.type == "commit"`), the SHA is already the commit.
#   4. `gh api repos/{source_repo}` -> `default_branch`.
#      `gh api repos/{source_repo}/branches/{default_branch}` -> HEAD SHA.
#   5. `gh api repos/{source_repo}/compare/{pin_sha}...{head_sha}` -> commits +
#      files touched between the pin and HEAD.
#   6. Ignore commits whose first-line message matches any `ignore_commits_matching`
#      regex (docs/chore-only cleanups don't affect the shipped artefact).
#   7. For every non-ignored commit, check the commit's files against
#      `source_paths` fnmatch globs. Any hit -> FAIL, with the diverging
#      commits enumerated in the detail.
#
# Fail-closed philosophy: network errors, missing tokens, missing tags, and
# malformed responses all FAIL. A transient outage that hides real divergence
# is a worse outcome than a build that has to be re-run.
# ---------------------------------------------------------------------------

GH_API_TIMEOUT_SECONDS = 30


def _repo_owner(source_repo: str) -> str:
    """Return the owner slug from `owner/repo`."""
    return source_repo.split("/", 1)[0]


def _gh_token_for(owner: str) -> Optional[str]:
    """Resolve a gh token for `owner`, from the environment or `gh auth`.

    ENVIRONMENT FIRST, AND THAT ORDER IS THE FIX. `gh auth token --user X`
    resolves only where a human has logged three accounts in, which is the
    operator's Mac and never a hosted runner. Measured on the v1.0.26 cut: both
    freshness rows reported

        FAIL  pinned daemon tarball must contain all merged crates/* changes
              could not resolve gh token for owner 'ostler-ai'

    which is not a finding about the daemon at all -- it is the checker saying
    it could not authenticate, rendered as though it had looked and found the
    artefact stale. The gate has never once run in CI, and its verdict there
    was worse than useless because it was confidently wrong.

    OSTLER_RELEASES_TOKEN is the cross-org credential the cut already carries
    for exactly this owner, so the check can genuinely run. The generic
    OSTLER_GH_TOKEN_<OWNER> form is there so a second owner does not need a
    code change.

    Returns None only when nothing resolves. Callers must treat that as
    CANNOT-RUN, never as a defect in the artefact.
    """
    env_names = [
        "OSTLER_GH_TOKEN_" + owner.upper().replace("-", "_"),
    ]
    if owner == "ostler-ai":
        env_names.append("OSTLER_RELEASES_TOKEN")
    for name in env_names:
        tok = os.environ.get(name, "").strip()
        if tok:
            return tok
    try:
        r = subprocess.run(
            ["gh", "auth", "token", "--user", owner],
            capture_output=True, check=False, timeout=10,
        )
    except subprocess.TimeoutExpired as e:
        # 🔴 A TIMEOUT IS NOT "NO CREDENTIAL", AND THE DIFFERENCE REACHES THE
        # OPERATOR AS WRONG ADVICE. Both call sites below render a None as
        # "no gh token for owner X. Set OSTLER_RELEASES_TOKEN (CI) or
        # `gh auth login --user X` (operator)." That instruction is correct for
        # an unconfigured box and actively misleading when the truth is that
        # `gh auth token` hung: the operator already has the credential and is
        # sent to re-issue it.
        #
        # None keeps its existing, honest meaning -- no credential resolved --
        # and this raises instead, so the two states cannot be confused.
        raise CouldNotMeasure(
            f"`gh auth token --user {owner}` exceeded its 10s cap and was killed. "
            f"This says NOTHING about whether a credential exists.") from e
    except FileNotFoundError:
        # gh not installed. That IS "no credential available on this machine",
        # which is what None already means, so it stays None.
        return None
    if r.returncode != 0:
        return None
    tok = r.stdout.decode("utf-8", "replace").strip()
    return tok or None


def _gh_api_json(path: str, token: Optional[str]) -> tuple[Optional[Union[dict, list]], str]:
    """Invoke `gh api {path}` and return (parsed_json, error_string).

    On any failure returns (None, "why"). Fail-closed by design.
    """
    env = dict(os.environ)
    if token:
        env["GH_TOKEN"] = token
    try:
        r = subprocess.run(
            ["gh", "api", path],
            capture_output=True, check=False,
            timeout=GH_API_TIMEOUT_SECONDS, env=env,
        )
    except FileNotFoundError as e:
        # #1629. A TIMEOUT AND AN ABSENT TOOL ARE NOT ANSWERS, AND RETURNING
        # THEM AS `err` MADE THEM INTO ONE. Every caller below does
        #     if err or not isinstance(x, dict): return Result(..., "FAIL", ...)
        # so "gh is not installed" and "gh hung" both rendered as a FAILED
        # freshness check -- a gate asserting the pin is stale when the truth
        # is that it never asked. Measured: 7 call sites, all in
        # check_pinned_artefact_freshness() and check_pr_branch_not_stale_vs_main(),
        # and BOTH already catch CouldNotMeasure, so raising is caught and
        # rendered CANNOT-RUN rather than crashing the gate. Verified by
        # walking every propagation chain to its terminating check_ function
        # before changing this.
        #
        # A non-zero exit and malformed JSON are NOT raised: gh answered, and
        # its answer is a fact about the repo. Only "could not ask" is here.
        raise CouldNotMeasure("gh CLI not installed, so no API call was made") from e
    except subprocess.TimeoutExpired as e:
        raise CouldNotMeasure(
            f"gh api {path} exceeded its {GH_API_TIMEOUT_SECONDS}s cap and was killed") from e
    if r.returncode != 0:
        stderr = r.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or [""]
        return None, f"gh api {path} exit={r.returncode}: {stderr[0][:200]}"
    try:
        return json.loads(r.stdout.decode("utf-8", "replace")), ""
    except json.JSONDecodeError as e:
        return None, f"gh api {path} returned invalid JSON: {e}"


def _matches_source_path(filename: str, patterns: list[str]) -> Optional[str]:
    """Return the first glob in `patterns` that matches `filename`, else None.

    Uses fnmatch semantics extended so `**` spans directory separators (which
    plain fnmatch does not do). Callers write `crates/**` and expect
    `crates/subscription/src/lib.rs` to match, matching the intuitive shell
    glob.
    """
    for pat in patterns:
        if "**" in pat:
            regex = "^" + re.escape(pat).replace(r"\*\*", ".*").replace(r"\*", "[^/]*") + "$"
            if re.match(regex, filename):
                return pat
        elif fnmatch.fnmatch(filename, pat):
            return pat
    return None


def _hotfix_of(cm051_dir: Path, version: str) -> tuple[bool, str]:
    """(is_hotfix, base_tag) from cuts/<version>/cut.env.

    A hotfix cut (CUT_KIND=hotfix, HOTFIX_BASE_TAG=<tag>) is the base tag plus
    one product change, so its pinned artefacts must EQUAL the base tag's, not
    track upstream (Archie, 2026-10-26, v1.0.118). scripts/verify_cut_freshness.sh
    reads the same two keys; one mechanism, two gates.
    """
    v = version if version.startswith("v") else "v" + version
    env = cm051_dir / "cuts" / v / "cut.env"
    if not env.is_file():
        return False, ""
    kind, base = "", ""
    for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("CUT_KIND="):
            kind = line.split("=", 1)[1].strip().strip("\"'")
        elif line.startswith("HOTFIX_BASE_TAG="):
            base = line.split("=", 1)[1].strip().strip("\"'")
    return kind == "hotfix", base


def _extract_pinned_version(cm051_dir: Path, source: dict) -> tuple[Optional[str], str]:
    """Extract the pinned version from `pinned_version_source`.

    Returns (version_or_None, error). Supports one shape today:
      { file: str, pattern: str-with-one-capture-group }
    """
    file_rel = source.get("file")
    pattern = source.get("pattern")
    if not file_rel or not pattern:
        return None, "pinned_version_source needs file + pattern"
    p = cm051_dir / file_rel
    if not p.is_file():
        return None, f"pin source file not found: {p}"
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except (PermissionError, OSError) as e:
        return None, f"reading {p}: {e}"
    m = re.search(pattern, text)
    if m is None:
        return None, f"pattern {pattern!r} did not match in {p}"
    if not m.groups():
        return None, f"pattern {pattern!r} has no capture group"
    return m.group(1), ""


def _repo_is_readable(source_repo: str, token: Optional[str]) -> tuple[bool, str]:
    """Can this token READ `source_repo` at all?

    The GitHub API answers 404 for a private repository the caller cannot
    see, and 404 for a repository or tag that does not exist. Byte-identical
    responses, opposite meanings. Without separating them, the freshness row
    reported

        FAIL  permanent-remotecapture-freshness
              resolving tag 'remote-capture-v0.1.3' ... HTTP 404

    -- a headline asserting the pinned RemoteCapture is STALE, from evidence
    that says only "I cannot read that repo". Measured 2026-08-13: under the
    cut token that tag 404s; with the ostler-ai account the repo resolves
    (PRIVATE) and the tag resolves to 5f9ddf32. Same URL, two answers,
    differing only in scope.

    This is the same shape as the missing-token SKIP above it, one level in:
    there the credential was absent, here it is present but insufficient.

    Deliberately NOT "map 404 to SKIP". That would swallow a genuinely
    missing tag -- a real staleness defect quietly reclassified as
    not-checked, which is the warn-bucket-is-not-a-safe-bucket move. Probing
    the repo first keeps BOTH verdicts reachable:

        repo unreadable        -> CANNOT-RUN, SKIP
        repo readable, tag 404 -> genuine FAIL, the tag really is absent

    Returns (readable, why_not).
    """
    data, err = _gh_api_json(f"repos/{source_repo}", token)
    if err:
        # NARROW ON PURPOSE. Only the permissions/absence shape (404/403) is
        # treated as unreadable. A connection reset, a timeout or malformed
        # JSON is a DIFFERENT cannot-run, and this repo already fails those
        # closed -- see test_freshness_fail_when_source_repo_unreachable_is_
        # not_silent_pass. Widening this to "any error" would quietly move
        # transient failures into the not-checked bucket, which is the same
        # warn-bucket-is-not-a-safe-bucket move this fix exists to avoid.
        # Two cannot-run causes, deliberately not merged.
        if "HTTP 404" in err or "HTTP 403" in err:
            return False, err
        return True, ""   # a different failure; let the caller fail closed
    if not isinstance(data, dict):
        return True, ""   # shape problem, not a permissions problem
    return True, ""


def _resolve_pin_commit(source_repo: str, tag: str, token: Optional[str]) -> tuple[Optional[str], str]:
    """Resolve a tag to a commit SHA in `source_repo`.

    Handles both annotated tags (object.type == "tag" -> one hop through
    git/tags/{sha} to reach the commit) and lightweight tags
    (object.type == "commit" -> already there).
    """
    ref, err = _gh_api_json(f"repos/{source_repo}/git/refs/tags/{tag}", token)
    if err:
        return None, err
    if not isinstance(ref, dict):
        return None, f"unexpected ref response shape: {type(ref).__name__}"
    obj = ref.get("object") or {}
    obj_sha = obj.get("sha")
    obj_type = obj.get("type")
    if not obj_sha:
        return None, f"ref response missing object.sha: {ref}"
    if obj_type == "commit":
        return obj_sha, ""
    if obj_type == "tag":
        tag_obj, err = _gh_api_json(f"repos/{source_repo}/git/tags/{obj_sha}", token)
        if err:
            return None, err
        if not isinstance(tag_obj, dict):
            return None, f"unexpected tag-object response shape: {type(tag_obj).__name__}"
        target = (tag_obj.get("object") or {}).get("sha")
        if not target:
            return None, f"tag object missing target sha: {tag_obj}"
        return target, ""
    return None, f"unexpected tag object type: {obj_type!r}"


# ---------------------------------------------------------------------------
# Build-info sidecar plumbing (v1.0.14, pairs with oa #259 Stream 1)
#
# Per BUILD_INFO_SIDECAR_SPEC_v1.0.14.md, every daemon release from hub-v0.4.44
# forward ships a `.build-info.json` sidecar sibling to the .tar.gz. The sidecar
# carries a schema-versioned record of the build: commit_sha + commit_date +
# tag_name + dirty_worktree + signed_by.tarball_sha256 (see spec §2).
#
# Two consumers here (see spec §5):
#   A. `verify_build_info_sidecar_present`  — defensive backstop primitive
#      that FAILs closed if a pinned artefact has no sidecar at all.
#   B. `pinned_artefact_freshness`          — the freshness gate can opt in
#      via `consume_build_info_sidecar: true` to cross-check the sidecar's
#      commit_sha / dirty_worktree / signed_by.tarball_sha256 against the pin.
#
# Both consumers fetch the sidecar through a common helper `_fetch_build_info_
# sidecar` which tries local disk first (for the four hub-v0.4.40-43 backfill
# sidecars authored by hand, per Stream 3), then falls back to the GitHub
# release asset. Reconstructed sidecars (`reconstructed: true` in the JSON) are
# accepted only when the entry opts in via `allow_reconstructed: true`, and
# they pass as "verified-with-caveat" rather than "verified".
# ---------------------------------------------------------------------------

# Downloading a full tarball for SHA verification can take longer than a plain
# JSON API call; keep the API timeout for the sidecar itself, use a wider one
# for the tarball.
GH_ASSET_DOWNLOAD_TIMEOUT_SECONDS = 300
UNKNOWN_MARKER_PREFIX = "<UNKNOWN"


def _fetch_asset_content(source_repo: str, asset_id: int, token: Optional[str],
                         timeout: int = GH_API_TIMEOUT_SECONDS) -> tuple[bytes, str]:
    """Fetch a release asset's raw bytes via `gh api` with the octet-stream Accept
    header. Returns (bytes, error_string). On any failure returns (b"", "why")."""
    env = dict(os.environ)
    if token:
        env["GH_TOKEN"] = token
    try:
        r = subprocess.run(
            ["gh", "api",
             f"repos/{source_repo}/releases/assets/{asset_id}",
             "-H", "Accept: application/octet-stream"],
            capture_output=True, check=False, timeout=timeout, env=env,
        )
    except FileNotFoundError as e:
        # #1629, same shape as _gh_api_json above. An empty b"" plus an err
        # string is indistinguishable, at every call site, from an asset that
        # downloaded to nothing.
        raise CouldNotMeasure("gh CLI not installed, so no asset was fetched") from e
    except subprocess.TimeoutExpired as e:
        raise CouldNotMeasure(
            f"asset {asset_id} exceeded its {timeout}s download cap and was killed") from e
    if r.returncode != 0:
        stderr = r.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or [""]
        return b"", f"gh api asset {asset_id} exit={r.returncode}: {stderr[0][:200]}"
    return r.stdout, ""


def _resolve_local_sidecar_dir(cm051_dir: Path, raw: str) -> Path:
    """Expand env vars then resolve a raw path spec to an absolute Path.

    Accepts absolute paths, CM051-relative paths, and paths with `${VAR}` env
    substitution. The env-substitution form lets a cut manifest name an
    out-of-tree sidecar directory (e.g. `${HR015_DIR}/launch/backfill-sidecars`)
    without hardcoding a per-operator absolute path.
    """
    expanded = os.path.expandvars(raw)
    p = Path(expanded).expanduser()
    if p.is_absolute():
        return p
    return cm051_dir / expanded


def _fetch_build_info_sidecar(source_repo: str, tag: str, ctx: dict,
                              local_sidecar_dir: Optional[str],
                              token: Optional[str],
                              ) -> tuple[Optional[dict], str, str]:
    """Locate + parse a build-info sidecar for `tag`.

    Search order:
      1. Local disk under `local_sidecar_dir/<tag>.build-info.json` (when
         `local_sidecar_dir` is configured; for the four hub-v0.4.40-43
         backfill sidecars in HR015 launch/backfill-sidecars/).
      2. GitHub release asset ending in `.build-info.json` on the tag's
         release.

    Returns (parsed_json | None, source_description, error_string). Fail-closed:
    a missing sidecar returns an error, never a silent pass.
    """
    # 1. Local fallback (backfill sidecars).
    if local_sidecar_dir:
        try:
            local_dir = _resolve_local_sidecar_dir(ctx["cm051_dir"], local_sidecar_dir)
        except Exception as e:
            return None, "", f"resolving local_sidecar_dir {local_sidecar_dir!r}: {e}"
        local_file = local_dir / f"{tag}.build-info.json"
        if local_file.is_file():
            try:
                data = json.loads(local_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as e:
                return None, "", f"local sidecar {local_file} malformed: {e}"
            if not isinstance(data, dict):
                return None, "", f"local sidecar {local_file} is not a JSON object"
            return data, f"local:{local_file}", ""

    # 2. GitHub release asset.
    release, err = _gh_api_json(f"repos/{source_repo}/releases/tags/{tag}", token)
    if err:
        return None, "", f"fetching release {tag}: {err}"
    if not isinstance(release, dict):
        return None, "", f"unexpected release response shape: {type(release).__name__}"
    assets = release.get("assets") or []
    sidecar_asset = None
    for a in assets:
        name = a.get("name", "") if isinstance(a, dict) else ""
        if name.endswith(".build-info.json"):
            sidecar_asset = a
            break
    if not sidecar_asset:
        available = [a.get("name", "?") for a in assets if isinstance(a, dict)]
        return None, "", (f"no .build-info.json asset in release {tag}; "
                          f"assets present: {available}")
    asset_id = sidecar_asset.get("id")
    if asset_id is None:
        return None, "", f"sidecar asset in release {tag} has no id: {sidecar_asset}"
    content, err = _fetch_asset_content(source_repo, asset_id, token)
    if err:
        return None, "", f"downloading sidecar asset {asset_id}: {err}"
    try:
        data = json.loads(content.decode("utf-8", "replace"))
    except json.JSONDecodeError as e:
        return None, "", f"sidecar asset {asset_id} malformed JSON: {e}"
    if not isinstance(data, dict):
        return None, "", f"sidecar asset {asset_id} is not a JSON object"
    return data, f"release:{sidecar_asset.get('name')}", ""


def _find_tarball_asset(source_repo: str, tag: str, token: Optional[str],
                        ) -> tuple[Optional[dict], str]:
    """Locate the `.tar.gz` release asset for `tag` (excluding sidecars)."""
    release, err = _gh_api_json(f"repos/{source_repo}/releases/tags/{tag}", token)
    if err:
        return None, err
    if not isinstance(release, dict):
        return None, f"unexpected release response shape: {type(release).__name__}"
    for a in (release.get("assets") or []):
        if not isinstance(a, dict):
            continue
        name = a.get("name", "")
        if name.endswith(".tar.gz") and not name.endswith(".build-info.json"):
            return a, ""
    return None, f"no .tar.gz asset in release {tag}"


def _compute_release_tarball_sha256(source_repo: str, tag: str,
                                    token: Optional[str]) -> tuple[Optional[str], str]:
    """Download the tarball asset for `tag` and return its SHA-256 hex digest."""
    tarball, err = _find_tarball_asset(source_repo, tag, token)
    if err:
        return None, err
    asset_id = tarball.get("id")
    if asset_id is None:
        return None, f"tarball asset in release {tag} has no id"
    content, err = _fetch_asset_content(source_repo, asset_id, token,
                                        timeout=GH_ASSET_DOWNLOAD_TIMEOUT_SECONDS)
    if err:
        return None, err
    return hashlib.sha256(content).hexdigest(), ""


@dataclass
class _SidecarCheck:
    """Outcome of a sidecar cross-check applied inside pinned_artefact_freshness."""
    ok: bool
    note: str          # human-readable note appended to freshness result on PASS
    err: str = ""      # populated on FAIL; caller returns FAIL with this


def _verify_sidecar_matches_pin(source_repo: str, tag: str, pin_sha: str,
                                proof: dict, ctx: dict, token: Optional[str],
                                ) -> _SidecarCheck:
    """Perform the sidecar cross-check inside a `pinned_artefact_freshness` entry.

    Runs when the entry sets `consume_build_info_sidecar: true`. Cross-checks:
      - sidecar.commit_sha == pin_sha (tag resolution + sidecar independently agree)
      - sidecar.dirty_worktree is not True (backfills may have "<UNKNOWN...>" which
        is tolerated when reconstructed:true)
      - sidecar.signed_by.tarball_sha256 == actual tarball SHA-256 (only when
        `verify_tarball_sha: true` is set on the entry; downloads the tarball asset)

    `reconstructed: true` sidecars are tolerated only if `allow_reconstructed: true`;
    the note reads "verified-with-caveat" in that case, "verified" otherwise.
    """
    allow_reconstructed = bool(proof.get("allow_reconstructed", False))
    local_sidecar_dir = proof.get("local_sidecar_dir")
    verify_tarball_sha = bool(proof.get("verify_tarball_sha", False))

    sidecar, src, err = _fetch_build_info_sidecar(
        source_repo, tag, ctx, local_sidecar_dir, token,
    )
    if err:
        return _SidecarCheck(ok=False, note="",
                             err=f"sidecar cross-check for {tag}: {err}")

    reconstructed = bool(sidecar.get("reconstructed", False))
    if reconstructed and not allow_reconstructed:
        return _SidecarCheck(ok=False, note="", err=(
            f"sidecar for {tag} is reconstructed:true but "
            f"allow_reconstructed:true is not set on this entry "
            f"(source={src})"))

    # commit_sha cross-check: cheap, catches wrong-tag-pointing-at-wrong-commit.
    sidecar_sha = str(sidecar.get("commit_sha") or "")
    if sidecar_sha != pin_sha:
        return _SidecarCheck(ok=False, note="", err=(
            f"sidecar.commit_sha {sidecar_sha[:12] or '<empty>'} != tag {tag} "
            f"commit {pin_sha[:12]} (source={src})"))

    # dirty_worktree cross-check. Real emits: false; reconstructed backfills may
    # carry a literal "<UNKNOWN - ...>" string when the fact was not captured at
    # build time. Only a hard True fails; anything else (False or unknown-marker)
    # is tolerated. This is deliberately conservative: a released binary is never
    # dirty, so a strict-False rule catches a tampered sidecar without penalising
    # honest reconstructions.
    dirty = sidecar.get("dirty_worktree")
    if dirty is True:
        return _SidecarCheck(ok=False, note="", err=(
            f"sidecar for {tag} declares dirty_worktree:true; released binaries "
            f"must be built from a clean tree (source={src})"))

    # Optional tarball SHA-256 cross-check (tamper detection). Skipped when the
    # sidecar's expected value is a backfill unknown-marker string.
    if verify_tarball_sha:
        signed_by = sidecar.get("signed_by") or {}
        expected = str(signed_by.get("tarball_sha256") or "")
        if not expected:
            return _SidecarCheck(ok=False, note="", err=(
                f"sidecar for {tag} has no signed_by.tarball_sha256 "
                f"(source={src})"))
        if expected.startswith(UNKNOWN_MARKER_PREFIX):
            if not reconstructed:
                return _SidecarCheck(ok=False, note="", err=(
                    f"sidecar for {tag} has unknown-marker tarball_sha256 "
                    f"but is not marked reconstructed:true (source={src})"))
            # Reconstructed backfill with no known tarball SHA -- skip verify.
        else:
            actual, terr = _compute_release_tarball_sha256(source_repo, tag, token)
            if terr:
                return _SidecarCheck(ok=False, note="", err=(
                    f"downloading tarball for SHA verify of {tag}: {terr}"))
            if actual != expected:
                return _SidecarCheck(ok=False, note="", err=(
                    f"TAMPER DETECTED: tarball SHA-256 for {tag} is {actual[:12]} "
                    f"but sidecar declares {expected[:12]} (source={src})"))

    caveat = "verified-with-caveat: reconstructed backfill" if reconstructed else "verified"
    return _SidecarCheck(ok=True,
                         note=f"sidecar {caveat} (source={src})")


def check_verify_build_info_sidecar_present(entry: dict, ctx: dict) -> Result:
    """Defensive backstop primitive: FAIL if a pinned binary artefact has no
    matching `.build-info.json` sidecar. Catches the case where a pre-v1.0.14
    binary (no sidecar) is pinned by mistake, or where a rogue release was
    published without the sidecar being emitted.

    Sidecar is located via `_fetch_build_info_sidecar` (local fallback then
    GitHub release asset). Sidecars marked `reconstructed: true` (the four
    hub-v0.4.40-43 backfills) pass only when the entry sets
    `allow_reconstructed: true`; those hits report "verified-with-caveat"
    while still returning a PASS.

    Contract mirrors `pinned_artefact_freshness`: same `pinned_version_source` +
    `tag_format` + `source_repo` shape, plus:
      - `allow_reconstructed: bool` (default false)
      - `local_sidecar_dir: str` (optional; env-var expansion supported)
    """
    proof = entry["proof"]
    pin_source = proof.get("pinned_version_source") or {}
    tag_format = proof.get("tag_format")
    source_repo = proof.get("source_repo")
    allow_reconstructed = bool(proof.get("allow_reconstructed", False))
    local_sidecar_dir = proof.get("local_sidecar_dir")

    if not source_repo or "/" not in source_repo:
        return Result(entry["id"], entry["title"], "verify_build_info_sidecar_present",
                      "FAIL", f"source_repo missing or malformed: {source_repo!r}",
                      entry.get("source_pr", ""))
    if not tag_format or "{version}" not in tag_format:
        return Result(entry["id"], entry["title"], "verify_build_info_sidecar_present",
                      "FAIL", f"tag_format must contain '{{version}}': {tag_format!r}",
                      entry.get("source_pr", ""))

    version, verr = _extract_pinned_version(ctx["cm051_dir"], pin_source)
    if verr:
        return Result(entry["id"], entry["title"], "verify_build_info_sidecar_present",
                      "FAIL", f"resolving pinned version: {verr}",
                      entry.get("source_pr", ""))
    tag = tag_format.replace("{version}", version)
    owner = _repo_owner(source_repo)
    try:
        token = _gh_token_for(owner)
    except CouldNotMeasure as e:
        # The credential lookup itself did not complete. Distinct from "no
        # credential", which is the None branch below, and the remedy is
        # different: retry, do not go and re-issue a token you already have.
        return Result(entry["id"], entry["title"], "verify_build_info_sidecar_present", "CANNOT-RUN",
                      f"{e} This row was not evaluated either way.",
                      entry.get("source_pr", ""))
    if token is None:
        # CANNOT-RUN, NOT A DEFECT. Saying FAIL here claims the artefact is
        # stale when all that happened is that no credential resolved.
        return Result(entry["id"], entry["title"], "verify_build_info_sidecar_present", "SKIP",
                      f"NOT CHECKED: no gh token for owner {owner!r}. "
                      f"Set OSTLER_RELEASES_TOKEN (CI) or "
                      f"`gh auth login --user {owner}` (operator). "
                      f"This row was not evaluated either way.",
                      entry.get("source_pr", ""))

    sidecar, src, err = _fetch_build_info_sidecar(
        source_repo, tag, ctx, local_sidecar_dir, token,
    )
    if err:
        return Result(entry["id"], entry["title"], "verify_build_info_sidecar_present",
                      "FAIL", f"sidecar absent for {tag}: {err}",
                      entry.get("source_pr", ""))

    reconstructed = bool(sidecar.get("reconstructed", False))
    if reconstructed and not allow_reconstructed:
        return Result(entry["id"], entry["title"], "verify_build_info_sidecar_present",
                      "FAIL",
                      f"sidecar for {tag} is reconstructed:true; set "
                      f"allow_reconstructed:true on this entry if the backfill "
                      f"is intentional (source={src})",
                      entry.get("source_pr", ""))

    # Belt-and-braces: sidecar's own tag_name (when populated + not marker) must
    # match the tag we resolved to. Missing tag_name is tolerated (older
    # backfills may set it, real emits do).
    sidecar_tag = sidecar.get("tag_name")
    if isinstance(sidecar_tag, str) and sidecar_tag and not sidecar_tag.startswith(UNKNOWN_MARKER_PREFIX):
        if sidecar_tag != tag:
            return Result(entry["id"], entry["title"], "verify_build_info_sidecar_present",
                          "FAIL",
                          f"sidecar declares tag_name {sidecar_tag!r} but pin resolves "
                          f"to {tag!r} (source={src})",
                          entry.get("source_pr", ""))

    if reconstructed:
        return Result(entry["id"], entry["title"], "verify_build_info_sidecar_present",
                      "PASS",
                      f"sidecar present for {tag} (verified-with-caveat: "
                      f"reconstructed backfill; source={src})",
                      entry.get("source_pr", ""))
    return Result(entry["id"], entry["title"], "verify_build_info_sidecar_present",
                  "PASS",
                  f"sidecar present + fully-verified for {tag} (source={src})",
                  entry.get("source_pr", ""))


def check_pinned_artefact_freshness(entry: dict, ctx: dict) -> Result:
    """Prove that the pinned pre-built artefact (daemon tarball, RemoteCapture,
    ...) contains every merged-to-source change in the artefact's compilation
    sub-tree. Fails closed when the source repo has moved past the pin on any
    non-ignored commit that touches `source_paths`.

    Optional v1.0.14 extension (`consume_build_info_sidecar: true`): after
    resolving the pin commit, cross-check the release's `.build-info.json`
    sidecar (see BUILD_INFO_SIDECAR_SPEC_v1.0.14.md + oa #259 Stream 1). Adds
    `sidecar.commit_sha == pin_sha`, `dirty_worktree != true`, and optional
    tarball SHA-256 tamper detection. Backward-compat preserved when omitted.

    Optional hotfix exemption (`hold_ack`, #238): a cut may intentionally pin an
    artefact behind source HEAD (a hotfix graft-forward, or a deliberate hold).
    `hold_ack: {shas: [...], reason: "..."}` lets the pin sit behind HEAD ONLY
    when every diverging commit's SHA is listed AND a written reason is given;
    any un-acknowledged diverging commit is still fail-closed. Mirrors
    verify_cut_freshness.sh's hold_ack so the manifest gate and the freshness
    shell gate speak the same exemption dialect. Omit for the default
    fail-on-any-drift behaviour.
    """
    proof = entry["proof"]
    artefact = proof.get("artefact", "?")
    pin_source = proof.get("pinned_version_source") or {}
    tag_format = proof.get("tag_format")
    source_repo = proof.get("source_repo")
    source_paths = proof.get("source_paths") or []
    ignore_patterns = proof.get("ignore_commits_matching") or []

    if not source_repo or "/" not in source_repo:
        return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "FAIL",
                      f"source_repo missing or malformed: {source_repo!r}",
                      entry.get("source_pr", ""))
    if not tag_format or "{version}" not in tag_format:
        return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "FAIL",
                      f"tag_format must contain '{{version}}': {tag_format!r}",
                      entry.get("source_pr", ""))
    if not source_paths:
        return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "FAIL",
                      "source_paths must not be empty (which files compile into this artefact?)",
                      entry.get("source_pr", ""))

    version, verr = _extract_pinned_version(ctx["cm051_dir"], pin_source)
    if verr:
        return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "FAIL",
                      f"resolving pinned version: {verr}", entry.get("source_pr", ""))
    # HOTFIX MODE: the question is "is the pin the base tag's pin", CHECKED
    # against the base tag's own file, never "is it at upstream HEAD".
    is_hotfix, hotfix_base = ctx.get("hotfix", (False, ""))
    if is_hotfix:
        if not hotfix_base:
            return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "FAIL",
                          "cut.env says CUT_KIND=hotfix but names no HOTFIX_BASE_TAG",
                          entry.get("source_pr", ""))
        try:
            shown = subprocess.run(
                ["git", "-C", str(ctx["cm051_dir"]), "show", f"{hotfix_base}:{pin_source.get('file')}"],
                capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as e:
            return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "CANNOT-RUN",
                          f"hotfix of {hotfix_base}: could not read the base pin: {e}",
                          entry.get("source_pr", ""))
        if shown.returncode != 0:
            return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "CANNOT-RUN",
                          f"hotfix of {hotfix_base}: git show rc={shown.returncode}: {shown.stderr.strip()[:200]}",
                          entry.get("source_pr", ""))
        m = re.search(pin_source.get("pattern") or "", shown.stdout)
        base_version = m.group(1) if (m and m.groups()) else None
        if base_version is None:
            return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "CANNOT-RUN",
                          f"hotfix of {hotfix_base}: pin pattern did not match in the base tag's "
                          f"{pin_source.get('file')}", entry.get("source_pr", ""))
        if base_version != version:
            return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "FAIL",
                          f"hotfix of {hotfix_base}, but the pinned {artefact} moved: "
                          f"base v{base_version} -> this cut v{version}",
                          entry.get("source_pr", ""))
        return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "PASS",
                      f"HOTFIX of {hotfix_base}: pinned {artefact} v{version} is the base tag's pin "
                      f"(checked against {hotfix_base}:{pin_source.get('file')}); upstream recency is "
                      f"not this cut's question", entry.get("source_pr", ""))
    tag = tag_format.replace("{version}", version)
    owner = _repo_owner(source_repo)
    try:
        token = _gh_token_for(owner)
    except CouldNotMeasure as e:
        # The credential lookup itself did not complete. Distinct from "no
        # credential", which is the None branch below, and the remedy is
        # different: retry, do not go and re-issue a token you already have.
        return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "CANNOT-RUN",
                      f"{e} This row was not evaluated either way.",
                      entry.get("source_pr", ""))
    if token is None:
        # CANNOT-RUN, NOT A DEFECT. Saying FAIL here claims the artefact is
        # stale when all that happened is that no credential resolved.
        return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "SKIP",
                      f"NOT CHECKED: no gh token for owner {owner!r}. "
                      f"Set OSTLER_RELEASES_TOKEN (CI) or "
                      f"`gh auth login --user {owner}` (operator). "
                      f"This row was not evaluated either way.",
                      entry.get("source_pr", ""))

    # Probe the REPO before the TAG. A 404 on a private repo is
    # indistinguishable from a 404 on a missing tag, so establishing
    # readability first is what gives the NEXT 404 its meaning.
    readable, why = _repo_is_readable(source_repo, token)
    if not readable:
        return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "SKIP",
                      f"NOT CHECKED: cannot read {source_repo} with the {owner!r} "
                      f"token ({why}). The repo is private or the token lacks "
                      f"scope for it. This row was not evaluated either way -- it "
                      f"says nothing about whether the pin is fresh.",
                      entry.get("source_pr", ""))

    pin_sha, err = _resolve_pin_commit(source_repo, tag, token)
    if err:
        # Reachable only once the repo above READ successfully, so a 404 here
        # is a genuinely absent tag rather than a permissions artefact.
        return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "FAIL",
                      f"resolving tag {tag!r} in {source_repo}: {err} "
                      f"(repo IS readable, so the tag is genuinely absent)",
                      entry.get("source_pr", ""))

    # v1.0.14 opt-in: sidecar cross-check runs immediately after pin_sha is
    # resolved so a mismatch is reported before the (potentially heavy)
    # compare-commit walk. When omitted, freshness behaves exactly as before.
    sidecar_note = ""
    if proof.get("consume_build_info_sidecar"):
        check = _verify_sidecar_matches_pin(source_repo, tag, pin_sha, proof, ctx, token)
        if not check.ok:
            return Result(entry["id"], entry["title"], "pinned_artefact_freshness",
                          "FAIL", check.err, entry.get("source_pr", ""))
        sidecar_note = check.note

    repo, err = _gh_api_json(f"repos/{source_repo}", token)
    if err or not isinstance(repo, dict):
        return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "FAIL",
                      f"fetching repo metadata for {source_repo}: {err or 'unexpected shape'}",
                      entry.get("source_pr", ""))
    default_branch = repo.get("default_branch") or "main"
    branch, err = _gh_api_json(f"repos/{source_repo}/branches/{default_branch}", token)
    if err or not isinstance(branch, dict):
        return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "FAIL",
                      f"fetching {default_branch} HEAD for {source_repo}: {err or 'unexpected shape'}",
                      entry.get("source_pr", ""))
    head_sha = (branch.get("commit") or {}).get("sha")
    if not head_sha:
        return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "FAIL",
                      f"branch response missing commit.sha: {branch}",
                      entry.get("source_pr", ""))

    if pin_sha == head_sha:
        detail = (f"pinned {artefact} v{version} (@{pin_sha[:8]}) == {default_branch} HEAD "
                  f"({head_sha[:8]})")
        if sidecar_note:
            detail += f"; {sidecar_note}"
        return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "PASS",
                      detail, entry.get("source_pr", ""))

    compare, err = _gh_api_json(f"repos/{source_repo}/compare/{pin_sha}...{head_sha}", token)
    if err or not isinstance(compare, dict):
        return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "FAIL",
                      f"comparing {pin_sha[:8]}...{head_sha[:8]}: {err or 'unexpected shape'}",
                      entry.get("source_pr", ""))
    status = compare.get("status")
    # `behind` means the pin is AHEAD of default (a customer-hosted branch cut)
    # -- treat as pass, defer to the maintainer.
    if status == "behind" or status == "identical":
        detail = (f"pinned {artefact} v{version} (@{pin_sha[:8]}) is at or ahead of "
                  f"{default_branch} HEAD ({head_sha[:8]}) on {source_paths}")
        if sidecar_note:
            detail += f"; {sidecar_note}"
        return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "PASS",
                      detail, entry.get("source_pr", ""))

    commits = compare.get("commits") or []
    # Per-commit divergence check: files come out of the compare response's
    # top-level `files` list (aggregated across the whole range), but to
    # attribute a hit to a specific commit + apply ignore_commits_matching, we
    # need per-commit file lists. Fetch per-commit files for any commit not
    # explicitly ignored.
    diverging: list[tuple[str, str, str]] = []  # (short_sha, first_line, matched_pattern)
    for c in commits:
        sha = c.get("sha", "")
        msg = ((c.get("commit") or {}).get("message") or "").strip()
        first_line = msg.splitlines()[0] if msg else ""
        if any(re.search(pat, first_line) for pat in ignore_patterns):
            continue
        commit_detail, cerr = _gh_api_json(f"repos/{source_repo}/commits/{sha}", token)
        if cerr or not isinstance(commit_detail, dict):
            return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "FAIL",
                          f"fetching per-commit files for {sha[:8]}: {cerr or 'unexpected shape'}",
                          entry.get("source_pr", ""))
        for f in (commit_detail.get("files") or []):
            fname = f.get("filename") or ""
            matched = _matches_source_path(fname, source_paths)
            if matched:
                diverging.append((sha[:8], first_line[:120], matched))
                break

    if not diverging:
        detail = (f"pinned {artefact} v{version} (@{pin_sha[:8]}) is at or ahead of "
                  f"{default_branch} HEAD ({head_sha[:8]}) on {source_paths} "
                  f"(all {len(commits)} intervening commits are ignored or off-tree)")
        if sidecar_note:
            detail += f"; {sidecar_note}"
        return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "PASS",
                      detail, entry.get("source_pr", ""))

    # Hotfix / intentional-hold exemption (#238). A cut may DELIBERATELY pin an
    # artefact behind source HEAD -- e.g. a hotfix whose daemon is a graft-forward
    # that does not track main, or a hold while a risky main commit is triaged.
    # Without an escape hatch the manifest gate would block a legitimate hotfix
    # (exactly what forced ORM to bypass the gate on the v1.0.13.1 cut). Mirrors
    # verify_cut_freshness.sh's hold_ack contract: the pin may sit behind HEAD
    # ONLY if EVERY diverging commit is explicitly acknowledged by SHA and a
    # written reason is given. Any un-acknowledged diverging commit stays
    # fail-closed -- a hold_ack that does not cover the full delta does NOT pass,
    # it just narrows the failure to the commits nobody vouched for.
    hold = proof.get("hold_ack") or {}
    ack_shas_raw = hold.get("shas") or []
    ack_reason = (hold.get("reason") or "").strip()
    if ack_shas_raw:
        if not ack_reason:
            return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "FAIL",
                          "hold_ack.shas present but hold_ack.reason is empty -- an intentional "
                          "hold MUST carry a written reason (why is the pin allowed behind HEAD?)",
                          entry.get("source_pr", ""))
        # Accept full or abbreviated SHAs on either side: a diverging short sha
        # matches an ack entry when one is a prefix of the other (case-folded).
        ack_norm = [s.strip().lower() for s in ack_shas_raw if s and s.strip()]
        def _is_acked(short_sha: str) -> bool:
            s = short_sha.lower()
            return any(a.startswith(s) or s.startswith(a) for a in ack_norm)
        unacked = [(short, subj, pat) for (short, subj, pat) in diverging if not _is_acked(short)]
        if not unacked:
            held = ", ".join(short for short, _, _ in diverging)
            detail = (f"pinned {artefact} v{version} (@{pin_sha[:8]}) is behind {default_branch} "
                      f"HEAD ({head_sha[:8]}) but all {len(diverging)} diverging commit(s) "
                      f"[{held}] are hold_ack'd -- reason: {ack_reason}")
            if sidecar_note:
                detail += f"; {sidecar_note}"
            return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "PASS",
                          detail, entry.get("source_pr", ""))
        # Partial ack: report only the commits nobody acknowledged.
        diverging = unacked

    lines = [f"pinned {artefact} v{version} (@{pin_sha[:8]}) is stale vs {default_branch} HEAD "
             f"({head_sha[:8]}); {len(diverging)} diverging commit(s) touch {source_paths}:"]
    for short, subj, pat in diverging[:10]:
        lines.append(f"    {short} {subj}  [{pat}]")
    if len(diverging) > 10:
        lines.append(f"    ... (+{len(diverging) - 10} more)")
    lines.append("Recovery: cut a new release from source HEAD; bump the pin in "
                 f"{pin_source.get('file')}; rebuild. OR, for an intentional hold "
                 "(hotfix graft-forward), add a hold_ack {shas:[...], reason:'...'} "
                 "block to this entry covering exactly the commit(s) above.")
    return Result(entry["id"], entry["title"], "pinned_artefact_freshness", "FAIL",
                  " ".join(lines) if len(lines) == 1 else "\n        ".join(lines),
                  entry.get("source_pr", ""))


# ---------------------------------------------------------------------------
# pr_branch_not_stale_vs_main -- catch the class of failure where a PR is
# labelled `mergeable: MERGEABLE` by the GitHub API but its base is many
# commits behind main; merging as-is silently REVERTS a critical recent
# commit. Filed as `feedback_mergeable_api_state_isnt_semantic_safety`
# 2026-07-31, sibling to `feedback_pr_state_via_api_not_assertion`.
#
# The v1.0.13 near-miss shape (PR #484): branch predated the daemon pin bump
# PR #492; merging it AS-IS would have reverted 0.4.43 -> 0.4.41. TNM caught
# it before merging by manually rebasing; this primitive turns that into a
# mechanical gate.
#
# Contract:
#   1. Read the PR number from env `PR_NUMBER` (populated by GHA
#      `github.event.pull_request.number`); skip cleanly if absent (local
#      dev / non-PR CI).
#
#      THE ROW SPENT ITS WHOLE LIFE ON THAT SKIP. `grep -rn PR_NUMBER
#      .github/workflows/` returned NOTHING when this was measured on
#      2026-08-19, while the same grep for `pull_request` matched 12 files, so
#      the absence was real and not a broken predicate. No caller ever set the
#      variable, so the primitive returned SKIP every single time, and SKIP and
#      PASS both leave main()'s exit code at 0. A row that always skips reports
#      identically to a row that always passes.
#
#      The wiring now lives in .github/workflows/pr-branch-staleness.yml, which
#      sets PR_NUMBER and passes `--require-kind pr_branch_not_stale_vs_main`.
#      With that flag an all-SKIP outcome exits 3 (CANNOT-RUN), so the row can
#      never again be green by being unreachable.
#   2. `gh api repos/{this_repo}/pulls/{n}` -> head.sha, base.ref.
#   3. `gh api repos/{this_repo}/compare/{head.sha}...{main_tip}` where
#      main_tip is the CURRENT HEAD of base.ref (fetched live via
#      repos/{this_repo}/branches/{base.ref}, never cached). Count commits
#      main has that the PR branch's CURRENT head does not.
#   4. If count > max_commits_behind (default 10) -> FAIL, list the
#      diverging commits + merge-recovery instructions (merge, never
#      rebase: a rebase rewrites shas so `git merge-base --is-ancestor`
#      can no longer prove the work landed).
#
# 🔴 NOT `base.sha`. `pulls/{n}.base.sha` is the commit this branch forked
# FROM, frozen the moment the PR was opened; it never moves again no matter
# how many times `main` is merged INTO the branch afterwards. A long-lived PR
# that keeps itself current by periodically merging main in therefore read as
# "N commits behind" forever, where N only ever grows -- comparing a frozen
# fork point against today's main measures how far main has travelled since
# the PR opened, not whether the branch has kept up. `pulls/{n}.head.sha` is
# the branch's ACTUAL current tip, which moves on every push including a
# "merge main into branch" push, so comparing THAT against main's tip is the
# only version of this question with a live answer. Found 2026-10-01 running
# this primitive against CM051 #2569, which merges main in routinely and
# still read stale.
#
# Fail-closed on any API error. Skips when PR_NUMBER unset OR when
# GITHUB_REPOSITORY unset -- both required for the primitive to apply -- and
# when the PR is no longer open, because head.sha stops moving at that moment
# and the comparison stops meaning anything (see the block inside the
# function).
# ---------------------------------------------------------------------------

def check_pr_branch_not_stale_vs_main(entry: dict, ctx: dict) -> Result:
    """Assert the current PR branch's base is not stale vs the target branch."""
    proof = entry["proof"]
    max_behind = int(proof.get("max_commits_behind", 10))
    ignore_patterns = proof.get("ignore_commits_matching") or []

    pr_number = os.environ.get("PR_NUMBER", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not pr_number or not repo:
        missing = [name for name, val in (("PR_NUMBER", pr_number),
                                          ("GITHUB_REPOSITORY", repo)) if not val]
        return Result(entry["id"], entry["title"], "pr_branch_not_stale_vs_main", "SKIP",
                      f"not a PR context: unset {' + '.join(missing)} "
                      f"(set: {', '.join(n for n in ('PR_NUMBER', 'GITHUB_REPOSITORY') if n not in missing) or 'none'}). "
                      "The PR-context runner is the `pr-staleness` job in "
                      ".github/workflows/pr-branch-staleness.yml, which passes "
                      "--require-kind pr_branch_not_stale_vs_main so this SKIP "
                      "becomes CANNOT-RUN (exit 3) rather than a silent pass.",
                      entry.get("source_pr", ""))

    owner = _repo_owner(repo)
    try:
        token = _gh_token_for(owner) or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    except CouldNotMeasure as e:
        return Result(entry["id"], entry["title"], "pr_branch_not_stale_vs_main",
                      "CANNOT-RUN", f"{e}", entry.get("source_pr", ""))
    if not token:
        # 🔴 THIS SAID FAIL WHILE ITS TWO SIBLINGS SAID "NOT EVALUATED EITHER
        # WAY" FOR THE IDENTICAL CONDITION. A missing credential is not
        # evidence that the branch is stale; it is evidence that nobody looked.
        # CANNOT-RUN blocks exactly as hard, so nothing is softened -- the row
        # simply stops accusing the branch of something it never measured.
        return Result(entry["id"], entry["title"], "pr_branch_not_stale_vs_main",
                      "CANNOT-RUN",
                      f"could not resolve a gh token for owner {owner!r}, and "
                      f"neither GH_TOKEN nor GITHUB_TOKEN is set. NOTHING was "
                      f"measured about this branch.",
                      entry.get("source_pr", ""))

    pr, err = _gh_api_json(f"repos/{repo}/pulls/{pr_number}", token)
    if err or not isinstance(pr, dict):
        return Result(entry["id"], entry["title"], "pr_branch_not_stale_vs_main", "FAIL",
                      f"fetching PR #{pr_number} on {repo}: {err or 'unexpected shape'}",
                      entry.get("source_pr", ""))

    # A MERGED OR CLOSED PR HAS NO ANSWER TO THIS QUESTION, and asking anyway
    # produces a confident wrong one. `pulls/{n}.head.sha` stops moving once a
    # PR leaves the open state, so the compare below measures a branch nobody
    # is pushing to any more and can report a stale-looking count for work
    # that has already landed.
    #
    # Found by running this primitive by hand on #1124 and #1118 on 2026-08-27:
    # both reported "22 commits behind, over the threshold of 10" and I
    # published that. Both had MERGED ~85 minutes earlier (3e510b54, dcbf2832),
    # and both merge commits were already ancestors of the main I measured
    # against. The number was real; the question was void.
    #
    # CI cannot hit this -- `on: pull_request` only fires for open PRs -- so it
    # is not a defect in the wiring. It is a defect in the primitive, and the
    # primitive is what a human invokes at 3am. SKIP, not PASS and not FAIL:
    # under --require-kind that surfaces as CANNOT-RUN (exit 3), which is the
    # honest answer. "Could not be measured" is not "measured and fine".
    pr_state = str(pr.get("state") or "").lower()
    if pr_state and pr_state != "open":
        merged = pr.get("merged_at") or pr.get("mergedAt")
        return Result(entry["id"], entry["title"], "pr_branch_not_stale_vs_main", "SKIP",
                      f"PR #{pr_number} on {repo} is {pr_state}"
                      + (f" (merged {merged})" if merged else "")
                      + ". Staleness is a question about a branch someone still "
                      "intends to merge; head.sha stops moving once a PR closes, "
                      "so comparing it would report a behind-count for work "
                      "that has already landed. Not measured.",
                      entry.get("source_pr", ""))

    base = pr.get("base") or {}
    base_ref = base.get("ref", "")
    # 🔴 NOT base.sha. See the module-level comment above this function: it
    # freezes at PR creation and never moves when main is merged into the
    # branch, which is routine on long-lived PRs in this repo. head.sha is
    # the branch's ACTUAL current tip and moves on every push.
    pr_head = pr.get("head") or {}
    pr_head_sha = pr_head.get("sha", "")
    if not pr_head_sha or not base_ref:
        return Result(entry["id"], entry["title"], "pr_branch_not_stale_vs_main", "FAIL",
                      f"PR #{pr_number} missing head.sha or base.ref",
                      entry.get("source_pr", ""))

    # Fetch current HEAD of the target branch. LIVE, never cached: this is
    # the second half of the comparison and it is exactly as time-sensitive
    # as pr_head_sha.
    branch, err = _gh_api_json(f"repos/{repo}/branches/{base_ref}", token)
    if err or not isinstance(branch, dict):
        return Result(entry["id"], entry["title"], "pr_branch_not_stale_vs_main", "FAIL",
                      f"fetching {base_ref} HEAD for {repo}: {err or 'unexpected shape'}",
                      entry.get("source_pr", ""))
    main_tip_sha = (branch.get("commit") or {}).get("sha", "")
    if not main_tip_sha:
        return Result(entry["id"], entry["title"], "pr_branch_not_stale_vs_main", "FAIL",
                      f"branch response missing commit.sha: {branch}",
                      entry.get("source_pr", ""))

    if pr_head_sha == main_tip_sha:
        return Result(entry["id"], entry["title"], "pr_branch_not_stale_vs_main", "PASS",
                      f"PR #{pr_number} branch is up to date with {base_ref} ({main_tip_sha[:8]})",
                      entry.get("source_pr", ""))

    compare, err = _gh_api_json(f"repos/{repo}/compare/{pr_head_sha}...{main_tip_sha}", token)
    if err or not isinstance(compare, dict):
        return Result(entry["id"], entry["title"], "pr_branch_not_stale_vs_main", "FAIL",
                      f"comparing {pr_head_sha[:8]}...{main_tip_sha[:8]}: {err or 'unexpected shape'}",
                      entry.get("source_pr", ""))

    ahead_by = int(compare.get("ahead_by") or 0)
    commits = compare.get("commits") or []

    # THE COMMITS ARRAY IS CAPPED. GitHub's compare endpoint returns at most 250
    # entries in `.commits` while `.ahead_by` reports the true total, with no
    # error and no flag. Measured 2026-08-19 against PR #509: ahead_by=393,
    # len(commits)=250. Filtering ignore_commits_matching over the capped page
    # and reporting the survivor count as "commits behind" understates the gap,
    # and in the worst case FALSELY PASSES: if every one of the 250 fetched
    # commits matched an ignore pattern, `surviving` would be 0 while 143
    # un-inspected commits sat unexamined. An unexamined commit is not an
    # ignorable one -- count the remainder as non-ignored and say so.
    uninspected = max(0, ahead_by - len(commits))

    surviving = []
    ignored = 0
    for c in commits:
        msg = ((c.get("commit") or {}).get("message") or "").strip()
        first_line = msg.splitlines()[0] if msg else ""
        if any(re.search(pat, first_line) for pat in ignore_patterns):
            ignored += 1
            continue
        surviving.append((c.get("sha", "")[:8], first_line[:120]))

    non_ignored_total = len(surviving) + uninspected
    denom = (f"compare {pr_head_sha[:8]}...{main_tip_sha[:8]}: ahead_by={ahead_by}, "
             f"{len(commits)} commit message(s) inspected, {ignored} matched "
             f"ignore_commits_matching={ignore_patterns or '[]'}, "
             f"{uninspected} NOT inspected (GitHub caps .commits at 250) and counted "
             f"as non-ignored")

    if non_ignored_total <= max_behind:
        return Result(entry["id"], entry["title"], "pr_branch_not_stale_vs_main", "PASS",
                      f"PR #{pr_number} branch ({pr_head_sha[:8]}) is {ahead_by} commit(s) behind "
                      f"{base_ref} HEAD ({main_tip_sha[:8]}); {non_ignored_total} non-ignored, "
                      f"within max_commits_behind={max_behind}. {denom}",
                      entry.get("source_pr", ""))

    lines = [f"PR #{pr_number} branch ({pr_head_sha[:8]}) is {non_ignored_total} non-ignored "
             f"commit(s) behind {base_ref} HEAD ({main_tip_sha[:8]}); "
             f"max_commits_behind={max_behind} exceeded.",
             f"measured: {denom}",
             f"expected: at most {max_behind} non-ignored commit(s) between the PR branch head "
             f"and {base_ref} HEAD on {repo}",
             "the commits this branch would merge WITHOUT:"]
    for short, subj in surviving[:10]:
        lines.append(f"    {short} {subj}")
    if len(surviving) > 10:
        lines.append(f"    ... (+{len(surviving) - 10} more listed)")
    if uninspected:
        lines.append(f"    ... (+{uninspected} beyond the 250-commit compare cap, not listed)")
    lines.append(f"Recovery: merge {base_ref} into the branch + push. See "
                 "feedback_mergeable_api_state_isnt_semantic_safety.")
    return Result(entry["id"], entry["title"], "pr_branch_not_stale_vs_main", "FAIL",
                  "\n        ".join(lines), entry.get("source_pr", ""))


DISPATCH: dict[str, Callable[[dict, dict], Result]] = {
    "grep_in_installer": check_grep_in_installer,
    "grep_in_artefact": check_grep_in_artefact,
    "grep_in_dmg_tree": check_grep_in_dmg_tree,
    "grep_in_source_at_sha": check_grep_in_source_at_sha,
    "file_exists_in_artefact": check_file_exists_in_artefact,
    "plist_key_equals": check_plist_key_equals,
    "plist_env_key_present": check_plist_env_key_present,
    "box_walk_probe": check_box_walk_probe,
    "payload_version_matches_daemon_version": check_payload_version_matches_daemon_version,
    "pinned_artefact_freshness": check_pinned_artefact_freshness,
    "verify_build_info_sidecar_present": check_verify_build_info_sidecar_present,
    "pr_branch_not_stale_vs_main": check_pr_branch_not_stale_vs_main,
}


# ---------------------------------------------------------------------------
# Manifest loading + orchestration
# ---------------------------------------------------------------------------

def load_manifest(path: Path) -> dict:
    if not path.is_file():
        raise FileNotFoundError(f"manifest not found: {path}")
    with path.open("r", encoding="utf-8") as f:
        doc = yaml.safe_load(f)
    if not isinstance(doc, dict) or "entries" not in doc:
        raise ValueError(f"manifest {path} missing 'entries' key")
    return doc


def check_entry(entry: dict, ctx: dict) -> Result:
    proof = entry.get("proof", {})
    kind = proof.get("kind")
    if kind not in DISPATCH:
        return Result(entry.get("id", "?"), entry.get("title", "?"), str(kind), "FAIL",
                      f"unknown proof.kind: {kind!r}. Known: {sorted(DISPATCH.keys())}",
                      entry.get("source_pr", ""))
    try:
        return DISPATCH[kind](entry, ctx)
    except CouldNotMeasure as e:
        # #1629. THE ONE PLACE THAT DECIDES, SO EVERY CHECK GETS IT.
        #
        # CouldNotMeasure means a probe could not be taken -- gh absent, a
        # subprocess killed at its cap, a file unreadable. It is NOT a fact
        # about the subject, and the broad `except Exception` below would have
        # rendered it "internal error: ..." with status FAIL, which asserts the
        # pin is stale when the truth is that nothing was measured.
        #
        # THIS HANDLER MUST PRECEDE THE BROAD ONE. Python takes the first
        # matching clause, and CouldNotMeasure IS an Exception, so moving it
        # below `except Exception` makes it unreachable.
        #
        # CORRECTED 2026-09-06, BY EXECUTION. This comment used to end "and
        # every arm of the test would still pass on the exception TYPE while
        # the STATUS reverted to FAIL". That is FALSE, and it mattered: it told
        # the next editor the reorder was unguarded, which invites either a
        # redundant guard or trust in a green run after a refactor.
        #
        # Measured by moving this block below `except Exception` on origin/main
        # and re-running tests/test_a_timeout_is_not_a_stale_pin.sh:
        #
        #   unmutated            4 pass / 0 fail          rc 0
        #   handler unreachable  2 pass / 2 fail          rc 1
        #
        # It fires because the arms switch on the STATUS the Result carries
        # (test:123-127), not on the exception type. Both controls held under
        # the mutation -- the non-zero-gh SKIP arm and the pre-fix negative
        # control -- so exactly one class of arm flipped, which is what makes
        # the red discriminating rather than incidental.
        #
        # Placed here rather than in each check_ function because there are
        # nine of them and I checked what the existing handlers actually cover:
        # check_pinned_artefact_freshness has a CouldNotMeasure handler whose
        # try block is TWO LINES long and wraps only the token lookup. A
        # handler existing inside a function is not a handler covering the call
        # you care about, and an AST census that asks the first question
        # answers the second one wrongly. That mistake is why this is at the
        # dispatch site.
        return Result(entry.get("id", "?"), entry.get("title", "?"), kind, "CANNOT-RUN",
                      f"{e} -- NOTHING was measured, so this is not a verdict about the subject.",
                      entry.get("source_pr", ""))
    except KeyError as e:
        return Result(entry.get("id", "?"), entry.get("title", "?"), kind, "FAIL",
                      f"malformed entry, missing field: {e}", entry.get("source_pr", ""))
    except Exception as e:
        return Result(entry.get("id", "?"), entry.get("title", "?"), kind, "FAIL",
                      f"internal error: {e}", entry.get("source_pr", ""))


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Verify a cut manifest against the built artefact.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--version", default=None,
                    help="Cut version to verify (e.g. v1.0.11). Auto-discovered if omitted.")
    ap.add_argument("--app-path", default=str(DEFAULT_APP_PATH),
                    help=f"Path to built OstlerInstaller.app (default: {DEFAULT_APP_PATH})")
    ap.add_argument("--cm051-dir", default=str(CM051_DIR),
                    help="Path to CM051 repo root (default: parent of scripts/)")
    ap.add_argument("--manifest-dir", default=None,
                    help="Path to cut-manifests/ dir (default: <cm051-dir>/cut-manifests)")
    ap.add_argument("--skip-source-at-sha", action="store_true",
                    help="Skip grep_in_source_at_sha checks (useful when sibling repos aren't checked out)")
    ap.add_argument("--json", action="store_true", help="Emit machine-readable JSON on stdout")
    ap.add_argument("--verbose", action="store_true", help="Print every check's detail line")
    ap.add_argument("--require-runtime-proofs", action="store_true",
                    help="A declared RUNTIME proof that could not run is a FAILURE, not a skip. "
                         "Use for a real cut: a box_walk_probe with no OSTLER_BOX_HOST proves "
                         "nothing, and without this flag it exits 0.")
    ap.add_argument("--only-kind", action="append", default=[], metavar="KIND",
                    help="Run ONLY entries whose proof.kind matches. Repeatable. "
                         "Lets a CI job exercise one primitive without a built .app.")
    ap.add_argument("--require-kind", action="append", default=[], metavar="KIND",
                    help="Demand that this proof.kind actually RAN. If every entry of "
                         "that kind ended SKIP -- or the manifests contain none at all -- "
                         "exit 3 (CANNOT-RUN). Repeatable. This is the anti-silent-skip "
                         "lever: a row that always skips reports identically to a row "
                         "that always passes unless something demands it ran.")
    args = ap.parse_args()

    app_path = Path(args.app_path).expanduser().resolve()
    cm051_dir = Path(args.cm051_dir).expanduser().resolve()
    manifest_dir = Path(args.manifest_dir).expanduser().resolve() if args.manifest_dir else (cm051_dir / "cut-manifests")

    if not manifest_dir.is_dir():
        print(f"ERROR: manifest dir not found: {manifest_dir}", file=sys.stderr)
        return 2

    permanent = manifest_dir / "permanent.yaml"
    if args.version:
        per_cut = manifest_dir / f"{args.version}.yaml"
    else:
        candidates = sorted(manifest_dir.glob("v*.yaml"))
        if not candidates:
            print(f"ERROR: no v*.yaml in {manifest_dir}. Pass --version or add a file.", file=sys.stderr)
            return 2
        per_cut = candidates[-1]  # newest lexicographically (v1.0.11 > v1.0.10)

    colour = sys.stdout.isatty() and not args.json

    # THE PERMANENT MANIFEST IS NOT OPTIONAL. IT USED TO BE A WARN.
    #
    # permanent.yaml carries the never-regress backstop -- the operator
    # personal-data and leak checks, and every box-walk probe row that is not
    # specific to one cut. Before this check it was loaded "if present": an
    # absent file, a wrong --manifest-dir, or a rename printed one WARN line to
    # stderr and the run continued on the per-cut manifest alone. Nothing
    # incremented fails or cannot_runs for the rows that were never read, so a
    # run that examined a fraction of the estate still exited 0 and read GREEN.
    #
    # A missing required input is CANNOT-RUN, not a footnote: this gate has not
    # found the artefact clean, it has failed to look at most of what "clean"
    # is supposed to mean. Exit 2 is this repo's established CANNOT-RUN code
    # (see the crash handler at the bottom of this file).
    if not permanent.is_file():
        print(f"ERROR: {permanent} not present -- refusing to run without the", file=sys.stderr)
        print("       permanent never-regress backstop (operator PII, leak checks,", file=sys.stderr)
        print("       every box-walk probe row not specific to one cut). Running", file=sys.stderr)
        print("       on the per-cut manifest alone would silently drop the largest", file=sys.stderr)
        print("       part of what this gate is supposed to examine.", file=sys.stderr)
        print("       CANNOT-RUN, not a pass. Pass --manifest-dir correctly, or", file=sys.stderr)
        print("       restore cut-manifests/permanent.yaml.", file=sys.stderr)
        return 2

    manifests = [("permanent", load_manifest(permanent))]
    manifests.append((per_cut.stem, load_manifest(per_cut)))

    ctx = {
        "app_path": app_path,
        "cm051_dir": cm051_dir,
        "extra_paths": {},
        "require_runtime_proofs": bool(args.require_runtime_proofs),
        "hotfix": _hotfix_of(cm051_dir, per_cut.stem),
    }

    results: list[Result] = []
    if not args.json:
        print("=== Cut manifest gate ===")
        print(f"  app_path       = {app_path}")
        print(f"  cm051_dir      = {cm051_dir}")
        print(f"  manifests      = {[p.name for _, m in manifests for p in [Path(str(m.get('version','?'))+'.yaml')]]}")
        print()

    only_kinds = set(args.only_kind)
    require_kinds = list(dict.fromkeys(args.require_kind))
    entries_seen = 0
    entries_filtered_out = 0

    for label, doc in manifests:
        if not args.json:
            print(f"--- {label} ({len(doc.get('entries', []))} entries) ---")
        for entry in doc.get("entries", []):
            entries_seen += 1
            if only_kinds and entry.get("proof", {}).get("kind") not in only_kinds:
                entries_filtered_out += 1
                continue
            if args.skip_source_at_sha and entry.get("proof", {}).get("kind") == "grep_in_source_at_sha":
                results.append(Result(entry["id"], entry["title"], "grep_in_source_at_sha", "SKIP",
                                      "skipped by --skip-source-at-sha", entry.get("source_pr", "")))
                emit(results[-1], colour) if not args.json else None
                continue
            _t0 = time.monotonic()
            r = check_entry(entry, ctx)
            r.seconds = round(time.monotonic() - _t0, 3)
            results.append(r)
            if r.kind == "box_walk_probe":
                print(_timing_line(r), file=(sys.stderr if args.json else sys.stdout), flush=True)
            if not args.json:
                emit(r, colour)
                if args.verbose and r.status == "PASS" and r.detail:
                    print(f"        {DIM if colour else ''}{r.detail}{RESET if colour else ''}")

    # -----------------------------------------------------------------------
    # --require-kind: the anti-silent-skip lever.
    #
    # permanent-pr-branch-not-stale-vs-main shipped as a permanent SKIP. It
    # reads PR_NUMBER, no workflow ever set PR_NUMBER, so it returned SKIP on
    # every invocation from the day it was written -- and SKIP and PASS both
    # leave the exit code at 0. The row looked like coverage and asserted
    # nothing. Naming a kind here says "this MUST have executed"; if it did not,
    # the run ends CANNOT-RUN (3), never 0.
    #
    # This is a THIRD exit state, deliberately distinct from both 0 and 1:
    # "could not run" is neither a pass nor a defect in the artefact, and a
    # caller that collapses it into either one has thrown away the finding.
    # -----------------------------------------------------------------------
    cannot_run: list[str] = []
    for kind in require_kinds:
        of_kind = [r for r in results if r.kind == kind]
        ran = [r for r in of_kind if r.status not in ("SKIP", "CANNOT-RUN")]
        if not of_kind:
            cannot_run.append(
                f"--require-kind {kind}: 0 entries of that kind exist across "
                f"{[Path(str(m.get('version', '?'))).name for _, m in manifests]} "
                f"({entries_seen} entries read). Nothing was measured, so nothing was proven.")
        elif not ran:
            reasons = "; ".join(f"{r.id}: {r.detail}" for r in of_kind) or "no detail recorded"
            cannot_run.append(
                f"--require-kind {kind}: {len(of_kind)} entr(y/ies) of that kind, "
                f"{len(ran)} RAN, {len(of_kind) - len(ran)} SKIPPED. {reasons}")

    for _l in _timing_summary(results):
        print(_l, file=(sys.stderr if args.json else sys.stdout), flush=True)

    passes = sum(1 for r in results if r.status == "PASS")
    fails = sum(1 for r in results if r.status == "FAIL")
    skips = sum(1 for r in results if r.status == "SKIP")
    # CANNOT-RUN is counted SEPARATELY from FAIL and reported separately, but it
    # BLOCKS exactly as hard. See _check_box_walk_probe: a probe that could not
    # measure is not evidence the artefact is sound, so it must not let a cut
    # through -- and it must not be printed as a defect in the artefact either.
    cannot_runs = sum(1 for r in results if r.status == "CANNOT-RUN")

    if args.json:
        print(json.dumps({
            "app_path": str(app_path),
            "phase1_verdicts": (_phase1_summary_line().strip() if _BOX_WALK_ROWS_SEEN else None),
            "results": [asdict(r) for r in results],
            "summary": {"pass": passes, "fail": fails, "skip": skips,
                        "cannot_run": cannot_runs, "total": len(results),
                        "entries_read": entries_seen,
                        "entries_filtered_out_by_only_kind": entries_filtered_out,
                        "require_kind_failures": cannot_run},        }, indent=2))
    else:
        print()
        # 🔴 #713: NAME the skipped rows. A bare skip COUNT is a silent cap --
        # it reads as "nothing to report" when it means "these specific proofs
        # did not happen". The box_walk_probe rows skipped on every cut for
        # months behind a number in this line.
        if skips:
            print("  Rows that did NOT prove anything (SKIP):")
            for r in results:
                if r.status == "SKIP":
                    print(f"    - {r.id}  [{r.kind}]  {r.detail}")
            print()
        # 🔴 A STATUS WITH NO COUNT IS INVISIBLE ON THE ONE LINE PEOPLE READ.
        # #713 gave SKIP a named block because a bare skip COUNT reads as
        # "nothing to report". CANNOT-RUN had no count at all, which is a rung
        # BELOW that: measured on this gate, two rows -- one CANNOT-RUN, one
        # PASS -- printed
        #     === Summary: 1 PASS  0 FAIL  0 SKIP  (2 total) ===
        # 1 + 0 + 0 = 1 and the total says 2. The arithmetic did not close and
        # the unmeasured row was absent from the only line a CI log tail keeps.
        # The row blocked the cut correctly and still looked like a clean run.
        if cannot_runs:
            print("  Rows that COULD NOT MEASURE (CANNOT-RUN) -- these are NOT defects "
                  "in the artefact, and they are NOT passes:")
            for r in results:
                if r.status == "CANNOT-RUN":
                    print(f"    - {r.id}  [{r.kind}]  {r.detail}")
            print()
        if _BOX_WALK_ROWS_SEEN:
            print(_phase1_summary_line())
        print(f"=== Summary: {passes} PASS  {fails} FAIL  {skips} SKIP  "
              f"{cannot_runs} CANNOT-RUN  ({len(results)} total"
              + (f", {entries_filtered_out} filtered out by --only-kind" if only_kinds else "")
              + ") ===")
        for kind in require_kinds:
            of_kind = [r for r in results if r.kind == kind]
            ran = [r for r in of_kind if r.status not in ("SKIP", "CANNOT-RUN")]
            print(f"    required kind {kind}: {len(of_kind)} entr(y/ies), {len(ran)} RAN, "
                  f"{len(of_kind) - len(ran)} did not")
        if cannot_run:
            print()
            for line in cannot_run:
                print(f"  CANNOT-RUN  {line}", file=sys.stderr)
        if skips and not args.require_runtime_proofs:
            print("  (re-run with --require-runtime-proofs to make a declared RUNTIME "
                  "proof that could not run a FAILURE rather than a skip)")

    # ⚠️ TWO ADJACENT CONCEPTS, TWO EXIT CODES -- BOTH KEPT DELIBERATELY, AND
    # THIS SEAM IS DISCLOSED RATHER THAN QUIETLY PICKED.
    #
    #   cannot_run  (list, --require-kind)  a required KIND never ran at all
    #                                       -> 3, the CANNOT-RUN code the
    #                                          pr-branch-staleness workflow
    #                                          demands (`-ne 3` is its control)
    #   cannot_runs (int, from main)        individual RESULTS reported
    #                                       status CANNOT-RUN -> 1
    #
    # Checked in that order because the first is the stronger statement: the
    # measurement never happened, which a count of results cannot see. I have
    # NOT changed main's choice of 1 for its case -- silently re-coding another
    # author's exit contract during a conflict resolution is how intent gets
    # reverted. Filed for someone to unify on purpose.
    if cannot_run:
        return 3
    return 0 if (fails == 0 and cannot_runs == 0) else 1


if __name__ == "__main__":
    # 🔴 A CRASH IS "COULD NOT LOOK". IT IS NOT "I LOOKED AND FOUND A DEFECT".
    #
    # An unhandled exception exits 1. gui/Makefile keys its accusation --
    # "a required fix is missing from the built .app" -- on any non-zero that
    # is not 2. So before this handler existed, ANY crash in this gate was
    # reported to the operator as a product defect, complete with an
    # instruction to go re-pin the daemon and re-cut.
    #
    # That is not hypothetical. On 2026-08-29 a caller's PATH selected python
    # 3.9, the module died at import on a PEP 604 annotation, and the operator
    # was told a fix was missing from the .app. There were no RED rows. There
    # were no rows at all.
    #
    # Exit 2 is this repo's established CANNOT-RUN code -- the same one the
    # wrapper already uses for "python3 absent" and "PyYAML uninstallable", and
    # the one gui/Makefile already routes to "COULD NOT RUN ... It has NOT
    # found a fix missing -- it failed to look."
    #
    # SystemExit is re-raised untouched: main()'s own 0/1/3 contract is not
    # this handler's business to reinterpret.
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:
        import traceback
        print("", file=sys.stderr)
        print("CANNOT-RUN: the cut-manifest gate crashed before it finished.",
              file=sys.stderr)
        print("            It has NOT found a fix missing from the artefact --", file=sys.stderr)
        print("            it failed to look. Nothing below is a statement", file=sys.stderr)
        print("            about the .app.", file=sys.stderr)
        print(f"            interpreter: {sys.executable}", file=sys.stderr)
        print(f"            version    : {sys.version.split()[0]}", file=sys.stderr)
        print("", file=sys.stderr)
        traceback.print_exc()
        sys.exit(2)
