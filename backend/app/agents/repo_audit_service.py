"""Real deterministic repository-inspection worker and independent evaluator service.

Replaces hardcoded fixture text for live/reproducible v2 settlement experiments:
- The **worker** takes an actual filesystem path + relative file patterns, reads real
  bytes from disk, computes SHA-256 digests, byte sizes, line counts, and Cargo
  dependency facts (when `Cargo.toml` / `Cargo.lock` exist), and returns a canonical
  JSON deliverable plus its SHA-256 `evidence_hex` and task-bound `receipt_hex`.
- The **evaluator** receives ONLY the task specification and the worker's artifact,
  independently re-reads the target directory on disk, recomputes every digest and
  metric from scratch, and accepts ONLY if every single claim matches bit-for-bit.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re

CARGO_LOCK_PKG_RE = re.compile(r'^\[\[package\]\]$', re.MULTILINE)
UNSAFE_RUST_RE = re.compile(r'\bunsafe\b')


@dataclass(frozen=True)
class AuditTask:
    task_id: str
    target_dir: Path
    glob_patterns: tuple[str, ...] = ("*.rs",)
    max_unsafe_occurrences: int = 0


@dataclass(frozen=True)
class Deliverable:
    task_id: str
    canonical_json: str
    evidence_hex: str
    receipt_hex: str
    report: dict


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _discover_files(target_dir: Path, glob_patterns: tuple[str, ...]) -> list[Path]:
    root = target_dir.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"target directory does not exist: {root}")
    found: set[Path] = set()
    for pat in glob_patterns:
        for path in root.rglob(pat):
            if path.is_file() and "target" not in path.parts and ".git" not in path.parts:
                found.add(path)
    return sorted(found, key=lambda p: p.relative_to(root).as_posix())


def _inspect_directory(task: AuditTask) -> dict:
    root = task.target_dir.resolve()
    files = _discover_files(root, task.glob_patterns)
    file_entries = []
    total_lines = 0
    total_bytes = 0
    unsafe_hits = 0

    for path in files:
        raw = path.read_bytes()
        rel = path.relative_to(root).as_posix()
        text = raw.decode("utf-8", errors="replace")
        lines = text.count("\n") + (0 if not raw or raw.endswith(b"\n") else 1)
        u_count = len(UNSAFE_RUST_RE.findall(text)) if path.suffix == ".rs" else 0
        total_lines += lines
        total_bytes += len(raw)
        unsafe_hits += u_count
        file_entries.append(
            {
                "path": rel,
                "bytes": len(raw),
                "lines": lines,
                "sha256": _sha256_bytes(raw),
                "unsafe_hits": u_count,
            }
        )

    cargo_lock = root.parent / "Cargo.lock" if (root.parent / "Cargo.lock").is_file() else root / "Cargo.lock"
    locked_packages = None
    cargo_lock_sha256 = None
    if cargo_lock.is_file():
        lock_bytes = cargo_lock.read_bytes()
        cargo_lock_sha256 = _sha256_bytes(lock_bytes)
        locked_packages = len(CARGO_LOCK_PKG_RE.findall(lock_bytes.decode("utf-8", errors="replace")))

    return {
        "schema": "mandategraph.repo-audit.v1",
        "task_id": task.task_id,
        "glob_patterns": list(task.glob_patterns),
        "file_count": len(file_entries),
        "total_bytes": total_bytes,
        "total_lines": total_lines,
        "unsafe_hits": unsafe_hits,
        "locked_packages": locked_packages,
        "cargo_lock_sha256": cargo_lock_sha256,
        "files": file_entries,
    }


def execute_worker_task(task: AuditTask, *, mandate_id: int) -> Deliverable:
    """Run the commissioned worker task on actual filesystem input and return a hash-bound deliverable."""
    report = _inspect_directory(task)
    canonical = json.dumps(report, sort_keys=True, separators=(",", ":"))
    evidence_hex = _sha256_bytes(canonical.encode("utf-8"))
    receipt_hex = _sha256_bytes(f"mandate:{mandate_id}:{task.task_id}:{evidence_hex}".encode("utf-8"))
    return Deliverable(
        task_id=task.task_id,
        canonical_json=canonical,
        evidence_hex=evidence_hex,
        receipt_hex=receipt_hex,
        report=report,
    )


def evaluate_deliverable(
    task: AuditTask,
    *,
    mandate_id: int,
    canonical_json: str,
    claimed_evidence_hex: str,
    claimed_receipt_hex: str,
) -> tuple[bool, str]:
    """Independently re-inspect the target directory and verify every claimed hash and acceptance rule."""
    computed_evidence = _sha256_bytes(canonical_json.encode("utf-8"))
    if computed_evidence != claimed_evidence_hex.lower():
        return False, "evidence digest does not match canonical artifact JSON"

    expected_receipt = _sha256_bytes(
        f"mandate:{mandate_id}:{task.task_id}:{computed_evidence}".encode("utf-8")
    )
    if expected_receipt != claimed_receipt_hex.lower():
        return False, "receipt digest does not match mandate_id + task_id + evidence"

    try:
        claimed = json.loads(canonical_json)
    except json.JSONDecodeError as exc:
        return False, f"artifact is not valid JSON: {exc}"

    if claimed.get("schema") != "mandategraph.repo-audit.v1":
        return False, "unexpected artifact schema"
    if claimed.get("task_id") != task.task_id:
        return False, "artifact task_id mismatch"
    if claimed.get("file_count", 0) <= 0:
        return False, "artifact contains zero inspected files"

    independent = _inspect_directory(task)
    if claimed != independent:
        return False, "claimed file digests or repository metrics contradict independent disk inspection"

    if int(independent["unsafe_hits"]) > task.max_unsafe_occurrences:
        return False, (
            f"acceptance threshold failed: found {independent['unsafe_hits']} unsafe occurrences "
            f"(max allowed {task.max_unsafe_occurrences})"
        )

    return True, f"verified {independent['file_count']} files ({independent['total_lines']} lines, 0 unsafe hits)"
