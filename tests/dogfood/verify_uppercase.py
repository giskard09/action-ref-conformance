#!/usr/bin/env python3
"""Conformant implementation that emits the action_ref digest in uppercase hex.

The spec does not mandate lowercase output — case is a presentation detail, not
part of the canonical bytes being hashed. This dogfood exists to prove the grader's
comparison in src/run.py actually normalizes case (mutation M1-drop-lowercase-positive
in tests/mutation/run_mutation_tests.py found this was previously unexercised: a grader
that compared raw strings instead of lowercased ones would wrongly FAIL this
implementation even though it is byte-for-byte correct).
"""
import sys, json, re, hashlib

TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


def main() -> int:
    preimage = json.load(sys.stdin)
    ts = preimage.get("timestamp")
    if not isinstance(ts, str) or not TIMESTAMP_RE.match(ts):
        print(f"reject: timestamp is not RFC3339 UTC with 3 fractional digits: {ts!r}", file=sys.stderr)
        return 1
    canonical = json.dumps(preimage, separators=(",", ":"), sort_keys=True, ensure_ascii=False)
    print(hashlib.sha256(canonical.encode()).hexdigest().upper())
    return 0


if __name__ == "__main__":
    sys.exit(main())
