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
PRISTINE_SCRATCH = Path("~/lsm-verify-runs/_pristine") / f"{SCRATCH_STEM}.logicx"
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


def ensure_pristine_scratch(template: str | Path | None = None, pristine: Path | None = None) -> Path:
    """Ensure a pristine, unwritable-by-tests copy of the scratch project exists outside /tmp."""
    dst = (pristine or PRISTINE_SCRATCH).expanduser()
    if dst.exists():
        return dst
    src = Path(template).expanduser() if template else find_generic_template()
    if src is None or not src.exists():
        raise SafetyError(
            f"Pristine scratch {dst} is missing and no generic Logic template was found to seed it from."
        )
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst, symlinks=True)
    return dst


def ensure_scratch_file(scratch: Path, template: str | Path | None = None, *,
                        refresh: bool = False, pristine: Path | None = None) -> dict[str, Any]:
    src = Path(template).expanduser() if template else ensure_pristine_scratch(pristine=pristine)
    if not src.exists():
        raise SafetyError(f"Scratch template source {src} does not exist.")
    if scratch.exists() and not refresh:
        return {"created": False, "refreshed": False, "path": str(scratch), "from_template": str(src)}
    existed = scratch.exists()
    if existed:
        if scratch.stem != SCRATCH_STEM:
            raise SafetyError(f"Refusing to refresh non-scratch path: {scratch}")
        shutil.rmtree(scratch)
    scratch.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, scratch, symlinks=True)
    return {"created": not existed, "refreshed": existed, "path": str(scratch), "from_template": str(src)}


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
        already = bool(st.get("open") and is_scratch(st, self.scratch))
        info = ensure_scratch_file(self.scratch, self.template, refresh=not already)
        self.log.append({"step": "ensure_scratch_file", **info})
        if already:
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


def _window_texts(win: Any) -> list[str]:
    import ApplicationServices as AS
    out: list[str] = []
    stack = [win]
    seen = 0
    while stack and seen < 200:
        el = stack.pop()
        seen += 1
        _, r = AS.AXUIElementCopyAttributeValue(el, "AXRole", None)
        if r == "AXStaticText":
            _, v = AS.AXUIElementCopyAttributeValue(el, "AXValue", None)
            if v:
                out.append(str(v))
        _, ch = AS.AXUIElementCopyAttributeValue(el, "AXChildren", None)
        if ch:
            stack.extend(ch)
    return out


def only_scratch_open(app: Any) -> bool:
    """True iff every open .logicx project window in Logic Pro belongs to _lsm_verify_scratch."""
    import ApplicationServices as AS
    _, wins = AS.AXUIElementCopyAttributeValue(app, "AXWindows", None)
    found_scratch = False
    for w in (wins or []):
        _, t = AS.AXUIElementCopyAttributeValue(w, "AXTitle", None)
        ts = str(t or "")
        if ".logicx" in ts:
            if SCRATCH_STEM not in ts:
                return False
            found_scratch = True
    return found_scratch


def handle_scratch_dialogs(app: Any, *, allow_dont_save: bool = False) -> list[dict[str, Any]]:
    """Detect top-level AXDialog / untitled AXWindow alerts & child sheets (incl. Standby Recording).

    Logs dialog text and ONLY dismisses dialogs when _lsm_verify_scratch is confirmed to be the only
    open project. Raises SafetyError if a user project is open.
    """
    import ApplicationServices as AS
    from .. import log as _log
    _, wins = AS.AXUIElementCopyAttributeValue(app, "AXWindows", None)
    wins = list(wins or [])
    # Abort immediately if any non-scratch project window exists
    for w in wins:
        _, t = AS.AXUIElementCopyAttributeValue(w, "AXTitle", None)
        ts = str(t or "")
        if ".logicx" in ts and SCRATCH_STEM not in ts:
            raise SafetyError(f"Non-scratch project open ({ts!r}); refusing to handle dialogs")
    handled: list[dict[str, Any]] = []
    dismiss_titles = ("Cancel", "No", "Close", "OK", "Continue", "Saved")
    if allow_dont_save:
        dismiss_titles = ("Don’t Save", "Don't Save", "Close Without Saving", "Cancel", "No", "Close", "OK", "Continue")

    def _try_dismiss(container: Any, kind: str) -> None:
        texts = _window_texts(container)
        joined = " | ".join(texts)[:300]
        is_standby = "standby recording" in joined.lower()
        buttons: list[tuple[str, Any]] = []
        stack = [container]
        seen = 0
        while stack and seen < 200:
            el = stack.pop()
            seen += 1
            _, r = AS.AXUIElementCopyAttributeValue(el, "AXRole", None)
            if r == "AXButton":
                _, bt = AS.AXUIElementCopyAttributeValue(el, "AXTitle", None)
                _, bd = AS.AXUIElementCopyAttributeValue(el, "AXDescription", None)
                lbl = str(bt or "").strip() or str(bd or "").strip()
                if lbl:
                    lbl_low = lbl.lower()
                    for want in dismiss_titles:
                        if lbl_low == want.lower():
                            buttons.append((want, el))
                            break
            _, ch = AS.AXUIElementCopyAttributeValue(el, "AXChildren", None)
            if ch:
                stack.extend(ch)
        for want in dismiss_titles:
            for bt, el in buttons:
                if bt == want:
                    AS.AXUIElementPerformAction(el, "AXPress")
                    _log.decision("verify.dialog_dismissed", f"Dismissed {kind} ({bt!r}): {joined}", route="ax", observed=joined)
                    handled.append({"kind": kind, "button": bt, "standby_warning": is_standby, "text": joined})
                    return

    for w in wins:
        _, kids = AS.AXUIElementCopyAttributeValue(w, "AXChildren", None)
        sheet_handled = False
        for c in (kids or []):
            _, cr = AS.AXUIElementCopyAttributeValue(c, "AXRole", None)
            if cr in ("AXSheet", "AXDialog"):
                _try_dismiss(c, str(cr))
                sheet_handled = True
        _, sub = AS.AXUIElementCopyAttributeValue(w, "AXSubrole", None)
        _, wt = AS.AXUIElementCopyAttributeValue(w, "AXTitle", None)
        if sub in ("AXDialog", "AXSystemDialog") or (not wt and str(sub or "") == ""):
            if sheet_handled:
                time.sleep(0.25)
            _try_dismiss(w, "top_level_dialog")
    return handled
