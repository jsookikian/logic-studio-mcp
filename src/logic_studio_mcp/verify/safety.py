"""Scratch-project safety guard for live verification.

Rules enforced here:
- Live runs only ever happen in the dedicated scratch project
  ~/Music/Logic/_lsm_verify_scratch.logicx.
- If any other project is open, the run refuses to start and changes nothing.
- User projects are never saved, closed or reverted.
- At the end only the scratch project is closed, and only without saving.
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any, Callable

SCRATCH_STEM = "_lsm_verify_scratch"
DEFAULT_SCRATCH = Path("~/Music/Logic") / f"{SCRATCH_STEM}.logicx"
FACTORY_TEMPLATES = Path("/Applications/Logic Pro.app/Contents/Resources/Project Templates/NewProject")


class SafetyError(RuntimeError):
    pass


def scratch_path(path: str | Path | None = None) -> Path:
    return Path(path).expanduser() if path else DEFAULT_SCRATCH.expanduser()


def is_scratch(state: dict[str, Any], scratch: Path) -> bool:
    """True when the open-project state refers to the scratch project."""
    if not state.get("open"):
        return False
    p = state.get("project_path")
    if p:
        try:
            if Path(p).expanduser().resolve() == scratch.resolve():
                return True
        except Exception:
            pass
        if Path(p).stem == SCRATCH_STEM:
            return True
    title = str(state.get("title") or "").replace("/", ":").lower()
    return SCRATCH_STEM in title


def find_generic_template() -> Path | None:
    """Smallest factory 'New Project' template, used only to seed a missing scratch project."""
    if not FACTORY_TEMPLATES.is_dir():
        return None
    cands = [p for p in FACTORY_TEMPLATES.glob("*.logicx") if p.is_dir()]
    if not cands:
        return None
    pref = [p for p in cands if "songwriter" in p.name.lower()]
    return pref[0] if pref else sorted(cands, key=lambda p: p.name)[0]


def ensure_scratch_file(scratch: Path, template: str | Path | None = None) -> dict[str, Any]:
    if scratch.exists():
        return {"created": False, "path": str(scratch)}
    src = Path(template).expanduser() if template else find_generic_template()
    if src is None or not src.exists():
        raise SafetyError(
            f"Scratch project {scratch} is missing and no generic Logic template was found to create it from."
        )
    scratch.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, scratch, symlinks=True)
    return {"created": True, "path": str(scratch), "from_template": str(src)}


class ScratchGuard:
    """Prepare, police and tear down the scratch project."""

    def __init__(self, scratch: str | Path | None = None, template: str | Path | None = None,
                 get_state: Callable[[], dict[str, Any]] | None = None,
                 open_project: Callable[..., dict[str, Any]] | None = None,
                 close_without_saving: Callable[..., dict[str, Any]] | None = None) -> None:
        self.scratch = scratch_path(scratch)
        self.template = template
        self._get_state = get_state
        self._open = open_project
        self._close = close_without_saving
        self.opened_by_us = False
        self.log: list[dict[str, Any]] = []

    def state(self) -> dict[str, Any]:
        if self._get_state is not None:
            return self._get_state()
        from ..save import get_open_project
        return get_open_project(timeout_s=3.0)

    def _open_project(self, path: Path) -> dict[str, Any]:
        if self._open is not None:
            return self._open(str(path))
        from ..save import open_project
        return open_project(str(path), close_current_without_saving=False, timeout_s=40.0)

    def _close_project(self) -> dict[str, Any]:
        if self._close is not None:
            return self._close()
        from ..save import close_project_without_saving
        return close_project_without_saving(timeout_s=15.0)

    def check_front(self) -> dict[str, Any]:
        """Raise unless the front project is the scratch project (or nothing is open)."""
        st = self.state()
        if st.get("running") is False:
            raise SafetyError("Logic Pro is not running.")
        if st.get("open") and not is_scratch(st, self.scratch):
            raise SafetyError(
                f"Refusing to run: the open Logic project is {st.get('title')!r} "
                f"({st.get('project_path')}), not the scratch project {self.scratch}. "
                "Close it yourself (or leave Logic with no project open) and retry. Nothing was changed."
            )
        return st

    def prepare(self) -> dict[str, Any]:
        st = self.check_front()
        info = ensure_scratch_file(self.scratch, self.template)
        self.log.append({"step": "ensure_scratch_file", **info})
        if st.get("open") and is_scratch(st, self.scratch):
            self.opened_by_us = False
            return {"scratch": str(self.scratch), "already_open": True, **info}
        res = self._open_project(self.scratch)
        self.log.append({"step": "open_scratch", "ok": res.get("ok")})
        if not res.get("ok"):
            raise SafetyError(f"Could not open scratch project: {res.get('error')}")
        self.opened_by_us = True
        time.sleep(1.0)
        st2 = self.state()
        if not is_scratch(st2, self.scratch):
            raise SafetyError(f"Scratch project did not become frontmost: {st2}")
        return {"scratch": str(self.scratch), "already_open": False, **info}

    def assert_scratch_front(self) -> None:
        st = self.state()
        if not is_scratch(st, self.scratch):
            raise SafetyError(
                f"The front Logic project is no longer the scratch project: {st.get('title')!r} "
                f"({st.get('project_path')}). Stopping."
            )

    def reopen_scratch_if_closed(self) -> None:
        st = self.state()
        if st.get("open"):
            if not is_scratch(st, self.scratch):
                raise SafetyError(f"A non-scratch project is open: {st.get('title')!r}. Stopping.")
            return
        res = self._open_project(self.scratch)
        if not res.get("ok"):
            raise SafetyError(f"Could not reopen scratch project: {res.get('error')}")

    def teardown(self) -> dict[str, Any]:
        """Close the scratch project without saving. Never closes anything else."""
        st = self.state()
        if not st.get("open"):
            return {"closed": False, "reason": "no project open"}
        if not is_scratch(st, self.scratch):
            return {"closed": False, "reason": f"front project {st.get('title')!r} is not the scratch; left untouched"}
        res = self._close_project()
        after = self.state()
        return {"closed": bool(res.get("ok")) and not after.get("open"), "result_ok": res.get("ok")}
