#!/usr/bin/env python3
"""Mutation testing for src/run.py — the shared grading logic every downstream CI
(ours and third parties') trusts to tell conformant from non-conformant.

Not line coverage. Each mutant flips one real domain failure the spec affirms
(case-sensitivity of hex digests, positive vs negative vector logic, exit-code
handling) into the grader itself, then runs the exact suite tests.yml runs — all
7 jobs (own/agentoracle/uppercase-hex implementations, broken-implementation and
crash-after-print must-fail, vendored-fixtures good and drifted-must-fail).

KILLED  = some job in the suite now fails/behaves differently -> mutant caught.
SURVIVED = suite stays green -> the suite has a blind spot at that line.

Curated first set — no blind sweep, no arbitrary text swaps. Each mutant is a
plausible off-by-one an implementer of this checker could actually make.
"""
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SRC = os.path.join(REPO, "src", "run.py")
VECTORS = os.path.join(REPO, "vectors", "action-ref-v1-jcs-sha256.json")
DOGFOOD = os.path.join(REPO, "tests", "dogfood")

MUTANTS = [
    {
        "id": "M1-drop-lowercase-positive",
        "desc": "positive-vector compare stops lowercasing before ==, so a conformant "
                "impl that emits uppercase hex (spec doesn't forbid it) would wrongly FAIL.",
        "find": 'got.lower() == expected.lower()',
        "replace": 'got == expected',
    },
    {
        "id": "M2-invert-positive-passed",
        "desc": "positive-vector pass condition inverted (== -> !=): a correct impl "
                "would be graded non-conformant and a wrong one conformant.",
        "find": 'passed = (code == 0) and (got.lower() == expected.lower())',
        "replace": 'passed = (code == 0) and (got.lower() != expected.lower())',
    },
    {
        "id": "M3-drop-exitcode-check-positive",
        "desc": "positive-vector pass condition drops the exit-code gate: an impl that "
                "crashes but happens to print the right digest to stdout before crashing "
                "would still be graded conformant.",
        "find": 'passed = (code == 0) and (got.lower() == expected.lower())',
        "replace": 'passed = (got.lower() == expected.lower())',
    },
    {
        "id": "M4-invert-negative-reject-gate",
        "desc": "negative-vector auto-pass-on-reject condition inverted: an impl that "
                "correctly rejects a malformed/forgeable input (non-zero exit) is now "
                "graded as failing that vector.",
        "find": 'if code != 0 or not got:',
        "replace": 'if code == 0 or not got:',
    },
    {
        "id": "M5-invert-negative-forbidden-check",
        "desc": "negative-vector forbidden-hash comparison inverted (!= -> ==): an impl "
                "that silently reproduces the forbidden/forgeable hash (the exact bug "
                "this vector exists to catch) would be graded conformant.",
        "find": 'passed = got.lower() != forbidden.lower()',
        "replace": 'passed = got.lower() == forbidden.lower()',
    },
    {
        "id": "M6-drop-lowercase-vendored",
        "desc": "verify-vendored compare stops lowercasing before ==, same class as M1 "
                "but on the vendored-fixture path (not exercised by tests.yml at all).",
        "find": '"passed": got.lower() == expected.lower()}',
        "replace": '"passed": got == expected}',
    },
]


def apply_mutant(mutant, dest_path):
    with open(SRC) as f:
        src = f.read()
    if mutant["find"] not in src:
        return False, f"anchor text not found in src/run.py: {mutant['find']!r}"
    mutated = src.replace(mutant["find"], mutant["replace"], 1)
    with open(dest_path, "w") as f:
        f.write(mutated)
    return True, None


def mutant_is_broken(dest_path):
    """Phase-1 check: does the mutated file even parse/compile?

    A mutant that fails here (SyntaxError from a careless find/replace,
    e.g. one that injects an unescaped control char into a string
    literal) never reaches the property it was supposed to violate.
    Every downstream subprocess call would then die with a
    SyntaxError/IndentationError traceback and a non-zero exit code
    indistinguishable, at the outcome-dict level, from a real reject —
    counting it as KILLED would credit the mutant for exercising a
    property it never touched. Returns (broken: bool, reason: str|None).
    """
    try:
        py_compile.compile(dest_path, doraise=True, quiet=2)
    except py_compile.PyCompileError as e:
        return True, str(e.exc_value)
    return False, None


def run_dogfood_job(run_py, command):
    """Mirrors one own-implementation / agentoracle-v1-implementation job in tests.yml."""
    with tempfile.TemporaryDirectory() as td:
        report = os.path.join(td, "report.json")
        proc = subprocess.run(
            [sys.executable, run_py, "--mode", "verify-impl",
             "--command", command, "--vectors", VECTORS, "--report", report],
            capture_output=True, text=True,
        )
        return proc.returncode


def run_broken_job(run_py):
    """Mirrors broken-implementation-must-fail: asserts the Action step FAILS."""
    code = run_dogfood_job(run_py, f"python3 {os.path.join(DOGFOOD, 'verify_broken.py')}")
    return code != 0  # True = job assertion holds (broken correctly caught)


def run_vendored_job(run_py, fixtures_dir, expect_pass):
    """Mirrors vendored-fixtures / vendored-fixtures-broken-must-fail in tests.yml."""
    with tempfile.TemporaryDirectory() as td:
        report = os.path.join(td, "report.json")
        proc = subprocess.run(
            [sys.executable, run_py, "--mode", "verify-vendored",
             "--fixtures-path", fixtures_dir, "--vectors", VECTORS, "--report", report],
            capture_output=True, text=True,
        )
        ok = (proc.returncode == 0) if expect_pass else (proc.returncode != 0)
        return ok


def suite_result(run_py):
    own_code = run_dogfood_job(run_py, f"python3 {os.path.join(DOGFOOD, 'verify_own.py')}")
    oracle_code = run_dogfood_job(run_py, f"python3 {os.path.join(DOGFOOD, 'verify_agentoracle.py')}")
    uppercase_code = run_dogfood_job(run_py, f"python3 {os.path.join(DOGFOOD, 'verify_uppercase.py')}")
    broken_ok = run_broken_job(run_py)
    crash_code = run_dogfood_job(run_py, f"python3 {os.path.join(DOGFOOD, 'verify_crash_after_print.py')}")
    vendored_good_ok = run_vendored_job(
        run_py, os.path.join(DOGFOOD, "vendored-fixtures-good"), expect_pass=True)
    vendored_broken_ok = run_vendored_job(
        run_py, os.path.join(DOGFOOD, "vendored-fixtures-broken"), expect_pass=False)
    return {
        "own_conformant": own_code == 0,
        "agentoracle_conformant": oracle_code == 0,
        "uppercase_conformant": uppercase_code == 0,
        "broken_correctly_rejected": broken_ok,
        "crash_after_print_correctly_rejected": crash_code != 0,
        "vendored_good_passes": vendored_good_ok,
        "vendored_broken_correctly_rejected": vendored_broken_ok,
    }


def main():
    baseline = suite_result(SRC)
    print("Baseline (unmutated src/run.py):")
    print(json.dumps(baseline, indent=2))
    if not all(baseline.values()):
        print("::error::baseline suite is not green on unmutated code — fix before mutation testing")
        sys.exit(2)

    results = []
    with tempfile.TemporaryDirectory() as td:
        for m in MUTANTS:
            dest = os.path.join(td, f"{m['id']}.py")
            ok, err = apply_mutant(m, dest)
            if not ok:
                results.append({**m, "status": "SKIPPED", "reason": err})
                continue
            broken, reason = mutant_is_broken(dest)
            if broken:
                results.append({**m, "status": "BROKEN_MUTANT", "reason": reason})
                continue
            mutated = suite_result(dest)
            killed = mutated != baseline
            results.append({**m, "status": "KILLED" if killed else "SURVIVED", "outcome": mutated})

    print("\n=== Mutation results ===")
    for r in results:
        print(f"{r['status']:9s} {r['id']:35s} {r['desc'][:70]}")

    killed = sum(1 for r in results if r["status"] == "KILLED")
    survived = [r for r in results if r["status"] == "SURVIVED"]
    broken = [r for r in results if r["status"] == "BROKEN_MUTANT"]
    total = sum(1 for r in results if r["status"] not in ("SKIPPED", "BROKEN_MUTANT"))
    print(f"\n{killed}/{total} mutants killed by the current CI suite (tests.yml).")
    if broken:
        print(f"{len(broken)} BROKEN_MUTANT — never reached the property, excluded from the ratio:")
        for r in broken:
            print(f"  - {r['id']}: {r['reason']}")
    if survived:
        print(f"{len(survived)} SURVIVED — real blind spot(s):")
        for r in survived:
            print(f"  - {r['id']}: {r['desc']}")

    report_path = os.path.join(HERE, "mutation-report.json")
    with open(report_path, "w") as f:
        json.dump({"baseline": baseline, "mutants": results}, f, indent=2)
    print(f"\nFull report: {report_path}")


if __name__ == "__main__":
    main()
