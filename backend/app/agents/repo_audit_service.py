"""Repository-inspection worker and an independent Git-object evaluator.

The commissioned task is pinned to one Git commit. The worker reads blobs with
`git show`. The evaluator does not call the worker: it reads the same commit
with `git cat-file` and hashes the bytes itself. Neither path reads the
mutable working tree. A matching digest shows that the delivered file bytes
are the bytes at that commit. It is not a software security audit.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import subprocess

CARGO_LOCK_PKG_RE = re.compile(r"^\[\[package\]\]$", re.MULTILINE)
UNSAFE_RUST_RE = re.compile(r"\bunsafe\b")
_HEX40 = re.compile(r"^[0-9a-f]{40}$")


@dataclass(frozen=True)
class AuditTask:
    task_id: str
    target_dir: Path
    glob_patterns: tuple[str, ...] = ("*.rs",)
    max_unsafe_occurrences: int = 0
    commit: str | None = None


@dataclass(frozen=True)
class Deliverable:
    task_id: str
    canonical_json: str
    evidence_hex: str
    receipt_hex: str
    report: dict


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _reject_relpath(path: str) -> str:
    if not path or path.startswith("/") or "\\" in path:
        raise ValueError(f"path escapes the commissioned repository: {path!r}")
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"path escapes the commissioned repository: {path!r}")
    return path


def _run_git(repo: Path, args: list[str], *, text: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        capture_output=True,
        text=text,
    )


def _repo_root(start: Path) -> Path:
    completed = _run_git(start, ["rev-parse", "--show-toplevel"], text=True)
    if completed.returncode != 0:
        raise FileNotFoundError(f"not a git repository: {start}")
    return Path(completed.stdout.strip())


def _resolve_commit(repo: Path, commit: str | None) -> str:
    rev = commit or "HEAD"
    completed = _run_git(repo, ["rev-parse", "--verify", f"{rev}^{{commit}}"], text=True)
    if completed.returncode != 0:
        raise ValueError(f"unknown git commit: {rev}")
    resolved = completed.stdout.strip().lower()
    if not _HEX40.fullmatch(resolved):
        raise ValueError(f"git commit is not a 40-hex object id: {resolved!r}")
    return resolved


def _prefix(repo: Path, target: Path) -> str:
    relative = target.resolve().relative_to(repo.resolve()).as_posix()
    return "" if relative == "." else _reject_relpath(relative)


def _matches(rel: str, patterns: tuple[str, ...]) -> bool:
    import fnmatch

    name = rel.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(name, pattern) for pattern in patterns)


def _list_commit_files(repo: Path, commit: str) -> list[str]:
    completed = _run_git(repo, ["ls-tree", "-r", "--name-only", commit], text=True)
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or "git ls-tree failed")
    paths = []
    for line in completed.stdout.splitlines():
        if line:
            paths.append(_reject_relpath(line))
    return paths


def _select(paths: list[str], prefix: str, patterns: tuple[str, ...]) -> list[str]:
    selected = []
    for path in paths:
        if prefix and path != prefix and not path.startswith(prefix + "/"):
            continue
        if _matches(path, patterns):
            selected.append(path)
    return sorted(selected)


def _line_count(raw: bytes) -> int:
    if not raw:
        return 0
    text = raw.decode("utf-8", errors="replace")
    return text.count("\n") + (0 if raw.endswith(b"\n") else 1)


def _cargo_lock_path(prefix: str) -> str | None:
    if not prefix:
        return "Cargo.lock"
    parent, _, _name = prefix.rpartition("/")
    return f"{parent}/Cargo.lock" if parent else "Cargo.lock"


def _blob_exists(repo: Path, commit: str, path: str) -> bool:
    completed = _run_git(repo, ["cat-file", "-e", f"{commit}:{path}"])
    return completed.returncode == 0


def _show_blob(repo: Path, commit: str, path: str) -> bytes:
    _reject_relpath(path)
    completed = _run_git(repo, ["show", f"{commit}:{path}"])
    if completed.returncode != 0:
        raise FileNotFoundError(path)
    return completed.stdout


def _cat_blob(repo: Path, commit: str, path: str) -> bytes:
    """Independent blob read used only by the evaluator."""
    _reject_relpath(path)
    completed = _run_git(repo, ["cat-file", "blob", f"{commit}:{path}"])
    if completed.returncode != 0:
        raise FileNotFoundError(path)
    return completed.stdout


def _entry_from_bytes(path: str, raw: bytes) -> dict:
    text = raw.decode("utf-8", errors="replace")
    unsafe_hits = len(UNSAFE_RUST_RE.findall(text)) if path.endswith(".rs") else 0
    return {
        "path": path,
        "bytes": len(raw),
        "lines": _line_count(raw),
        "sha256": _sha256_bytes(raw),
        "unsafe_hits": unsafe_hits,
    }


def _report_from_worker(repo: Path, commit: str, task: AuditTask, prefix: str) -> dict:
    files = _select(_list_commit_files(repo, commit), prefix, task.glob_patterns)
    entries = [_entry_from_bytes(path, _show_blob(repo, commit, path)) for path in files]
    return _assemble(task, commit, prefix, entries, repo, reader=_show_blob)


def _report_from_oracle(repo: Path, commit: str, task: AuditTask, prefix: str) -> dict:
    files = _select(_list_commit_files(repo, commit), prefix, task.glob_patterns)
    entries = [_entry_from_bytes(path, _cat_blob(repo, commit, path)) for path in files]
    return _assemble(task, commit, prefix, entries, repo, reader=_cat_blob)


def _assemble(task: AuditTask, commit: str, prefix: str, entries: list[dict], repo: Path, *, reader) -> dict:
    lock_path = _cargo_lock_path(prefix)
    locked_packages = None
    cargo_lock_sha256 = None
    if lock_path and _blob_exists(repo, commit, lock_path):
        raw = reader(repo, commit, lock_path)
        cargo_lock_sha256 = _sha256_bytes(raw)
        locked_packages = len(CARGO_LOCK_PKG_RE.findall(raw.decode("utf-8", errors="replace")))
    return {
        "schema": "mandategraph.repo-audit.v2",
        "task_id": task.task_id,
        "commit": commit,
        "source": "git",
        "prefix": prefix,
        "glob_patterns": list(task.glob_patterns),
        "file_count": len(entries),
        "total_bytes": sum(item["bytes"] for item in entries),
        "total_lines": sum(item["lines"] for item in entries),
        "unsafe_hits": sum(item["unsafe_hits"] for item in entries),
        "locked_packages": locked_packages,
        "cargo_lock_sha256": cargo_lock_sha256,
        "cargo_lock_path": lock_path if cargo_lock_sha256 else None,
        "files": entries,
    }


def _deliverable(task: AuditTask, report: dict, *, mandate_id: int) -> Deliverable:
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


def execute_worker_task(task: AuditTask, *, mandate_id: int) -> Deliverable:
    """Build the deliverable from Git objects at the commissioned commit."""
    repo = _repo_root(task.target_dir)
    commit = _resolve_commit(repo, task.commit)
    prefix = _prefix(repo, task.target_dir)
    report = _report_from_worker(repo, commit, task, prefix)
    if report["file_count"] <= 0:
        raise ValueError("commissioned commit contains no files for the selection rule")
    return _deliverable(task, report, mandate_id=mandate_id)


def evaluate_deliverable(
    task: AuditTask,
    *,
    mandate_id: int,
    canonical_json: str,
    claimed_evidence_hex: str,
    claimed_receipt_hex: str,
) -> tuple[bool, str]:
    """Re-read the pinned commit with git cat-file and reject any substituted artifact."""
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
    if claimed.get("schema") != "mandategraph.repo-audit.v2":
        return False, "unexpected artifact schema"
    if claimed.get("source") != "git":
        return False, "artifact was not produced from git objects"
    if claimed.get("task_id") != task.task_id:
        return False, "artifact task_id mismatch"
    commit = str(claimed.get("commit") or "")
    if not _HEX40.fullmatch(commit):
        return False, "artifact commit is not a 40-hex git object id"
    try:
        repo = _repo_root(task.target_dir)
        pinned = _resolve_commit(repo, task.commit)
        if commit != pinned:
            return False, "artifact commit does not match the commissioned commit"
        prefix = _prefix(repo, task.target_dir)
        if claimed.get("prefix") != prefix:
            return False, "artifact prefix does not match the commissioned directory"
        for pattern in task.glob_patterns:
            if ".." in pattern or pattern.startswith("/"):
                return False, "selection rule escapes the commissioned repository"
        independent = _report_from_oracle(repo, commit, task, prefix)
    except (FileNotFoundError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        return False, f"independent git verification failed: {exc}"
    if claimed != independent:
        return False, "claimed file digests contradict git objects at the commissioned commit"
    if int(independent["unsafe_hits"]) > task.max_unsafe_occurrences:
        return False, (
            f"acceptance threshold failed: found {independent['unsafe_hits']} unsafe occurrences "
            f"(max allowed {task.max_unsafe_occurrences})"
        )
    return True, (
        f"verified {independent['file_count']} git blobs at {commit[:12]} "
        f"({independent['total_lines']} lines)"
    )
