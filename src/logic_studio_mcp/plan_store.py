"""Persistent plans and atomic JSON writes for audit, cleanup and export tools."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator


def state_dir() -> Path:
    custom = os.environ.get("LOGIC_MCP_STATE_DIR")
    p = Path(custom).expanduser() if custom else Path.home() / "Library" / "Application Support" / "logic-studio-mcp"
    return p


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:16]}"


def plan_path(plan_id: str, prefix: str) -> Path:
    if not isinstance(plan_id, str) or not re.fullmatch(re.escape(prefix) + r"-[0-9a-f]{16}", plan_id):
        raise ValueError(f"Invalid {prefix} plan id")
    return state_dir() / "plans" / f"{plan_id}.json"


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def save(plan_id: str, prefix: str, data: dict[str, Any]) -> None:
    write_json(plan_path(plan_id, prefix), data)


def load(plan_id: str, prefix: str) -> dict[str, Any]:
    p = plan_path(plan_id, prefix)
    if not p.is_file():
        raise FileNotFoundError(f"Unknown plan: {plan_id}")
    return json.loads(p.read_text(encoding="utf-8"))


_LOCK = threading.RLock()


@contextlib.contextmanager
def locked(plan_id: str, prefix: str) -> Iterator[None]:
    """Prevent concurrent runs of the same plan, across threads and processes."""
    p = plan_path(plan_id, prefix)
    p.parent.mkdir(parents=True, exist_ok=True)
    if not _LOCK.acquire(blocking=False):
        raise RuntimeError("Another cleanup or export operation is running")
    try:
        with open(p.with_suffix(".lock"), "a", encoding="utf-8") as f:
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError(f"Plan {plan_id} is already running") from exc
            try:
                yield
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    finally:
        _LOCK.release()


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def project_identity(info: dict[str, Any]) -> dict[str, Any]:
    if not info.get("open"):
        raise RuntimeError("No Logic Pro project is open")
    path = info.get("project_path")
    if path:
        return {"path": str(Path(path).expanduser().resolve()), "title": None}
    return {"path": None, "title": info.get("title")}


def require_same_project(expected: dict[str, Any], info: dict[str, Any]) -> None:
    if project_identity(info) != expected:
        raise RuntimeError("The open Logic project differs from the one this plan was made for; nothing was changed")


def unique_backup_dir(tag: str) -> Path:
    p = Path.home() / "logic-mcp-backups" / tag / f"{int(time.time())}-{uuid.uuid4().hex[:8]}"
    p.mkdir(parents=True, exist_ok=False)
    return p


def move_into(src: Path, dst: Path) -> None:
    """Move a file without replacing an existing destination."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() or dst.is_symlink():
        raise FileExistsError(f"Refusing to overwrite {dst}")
    try:
        os.link(src, dst)
    except FileExistsError:
        raise
    except OSError:
        tmp = dst.with_name(f".{dst.name}.{uuid.uuid4().hex}.partial")
        try:
            shutil.copy2(src, tmp)
            # Exclusive creation protects against a file appearing meanwhile.
            with open(dst, "xb") as out, open(tmp, "rb") as inp:
                shutil.copyfileobj(inp, out)
        finally:
            if tmp.exists():
                tmp.unlink()
    src.unlink()
