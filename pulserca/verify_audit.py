"""Verify SHA-256 hash-chain integrity of an append-only PulseRCA audit log."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any


def verify_audit_chain(audit_path: Path) -> tuple[bool, int, str]:
    """Verify hash chain, read-only flags, and absence of tampering/removal/reordering.

    Returns (ok, entry_count, message).
    """
    if not audit_path.exists():
        return False, 0, f"Audit file not found: {audit_path}"

    lines = [ln.strip() for ln in audit_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not lines:
        return True, 0, "Audit log is empty (0 entries)."

    expected_prev = "GENESIS"
    for idx, raw in enumerate(lines, start=1):
        try:
            entry: dict[str, Any] = json.loads(raw)
        except json.JSONDecodeError as exc:
            return False, idx - 1, f"Line {idx}: invalid JSON ({exc})"

        if "entry_hash" not in entry or "prev_hash" not in entry:
            return False, idx - 1, f"Line {idx}: missing hash-chain fields ('prev_hash'/'entry_hash')."

        if entry["prev_hash"] != expected_prev:
            return (
                False,
                idx - 1,
                f"Line {idx}: hash-chain broken (expected prev_hash={expected_prev}, got {entry['prev_hash']}).",
            )

        recorded_hash = entry["entry_hash"]
        body = {k: v for k, v in entry.items() if k != "entry_hash"}
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
        computed_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        if recorded_hash != computed_hash:
            return (
                False,
                idx - 1,
                f"Line {idx}: entry_hash mismatch (tampered entry: expected {computed_hash}, got {recorded_hash}).",
            )

        if entry.get("read_only") is not True or int(entry.get("writes_performed", 1)) != 0:
            return False, idx - 1, f"Line {idx}: read-only policy violation recorded."

        expected_prev = recorded_hash

    return True, len(lines), f"Verified {len(lines)} hash-chained audit entries (0 writes)."


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify PulseRCA audit log hash-chain integrity.")
    parser.add_argument("audit_file", type=Path, help="Path to audit JSONL file")
    args = parser.parse_args()

    ok, _, msg = verify_audit_chain(args.audit_file)
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
