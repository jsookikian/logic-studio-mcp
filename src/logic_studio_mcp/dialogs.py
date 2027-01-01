"""Inspect blocking modal dialogs/sheets and guard against security-lowering prompts."""
from __future__ import annotations

import re
from typing import Any

from .logic_app import find_running_logic_app, is_logic_bundle_id

# Dialog text/title/button patterns indicating a prompt that asks to lower macOS / Logic security settings.
_SECURITY_TEXT_RE = re.compile(
    r"(lower(?:ing)?\s+(?:the\s+)?security|reduced\s+security|security\s+settings|"
    r"security\s+policy|unidentified\s+developer|cannot\s+be\s+verified|"
    r"malware|allow\s+anyway|open\s+anyway|system\s+extension\s+blocked|"
    r"lower\s+logic|audio\s+unit\s+security|enable\s+rosetta)",
    re.IGNORECASE,
)

_SECURITY_LOWERING_BUTTON_TITLES = frozenset({
    "lower security",
    "lower security settings",
    "reduce security",
    "allow",
    "allow anyway",
    "open anyway",
    "enable",
    "ok",
    "continue",
    "proceed",
    "change settings",
    "open system settings",
    "open security settings",
    "unlock",
    "trust",
})

_SAFE_CANCEL_BUTTON_TITLES = (
    "cancel",
    "don't allow",
    "do not allow",
    "deny",
    "close",
    "not now",
    "move to trash",
)

# System / AU helper processes that can present modal prompts over Logic Pro.
_SECURITY_AGENT_BUNDLES = (
    "com.apple.CoreServicesUIAgent",
    "com.apple.SecurityAgent",
    "com.apple.UserNotificationCenter",
    "com.apple.audio.AUHostingService",
    "com.apple.audio.AUHostingServiceXPC",
)


def is_security_downgrade_dialog(
    title: str | None,
    texts: list[str],
    buttons: list[str],
) -> bool:
    """Return True if a dialog asks to lower security settings or bypass macOS security checks."""
    combined = " ".join([title or "", *texts, *buttons])
    if _SECURITY_TEXT_RE.search(combined):
        return True
    low_btns = {b.strip().lower() for b in buttons if b}
    if low_btns & {"lower security", "lower security settings", "reduce security", "open anyway", "allow anyway"}:
        return True
    return False


def is_security_lowering_button(button_title: str, dialog_info: dict[str, Any] | None = None) -> bool:
    """Return True if pressing button_title could lower security settings."""
    low = (button_title or "").strip().lower()
    if not low:
        return False
    if low in ("lower security", "lower security settings", "reduce security", "open anyway", "allow anyway"):
        return True
    if dialog_info and dialog_info.get("security_downgrade"):
        return low in _SECURITY_LOWERING_BUTTON_TITLES or low not in _SAFE_CANCEL_BUTTON_TITLES
    return False


def _ax_attr(el: Any, name: str) -> Any:
    try:
        import ApplicationServices as AS
        err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
        return val if err == 0 else None
    except Exception:
        return None


def _ax_children(el: Any) -> list[Any]:
    kids = _ax_attr(el, "AXChildren")
    return list(kids) if kids else []


def inspect_dialog_element(
    el: Any,
    owner_app: str,
    owner_bundle_id: str,
    kind: str,
    parent_title: str = "",
    *,
    max_depth: int = 8,
    max_nodes: int = 250,
) -> dict[str, Any]:
    """Walk a modal dialog/sheet AX subtree and return structured metadata."""
    title = str(_ax_attr(el, "AXTitle") or _ax_attr(el, "AXDescription") or "").strip()
    texts: list[str] = []
    seen_texts: set[str] = set()
    buttons: list[str] = []
    button_els: list[tuple[str, Any]] = []

    stack: list[tuple[Any, int]] = [(el, 0)]
    visited = 0
    while stack and visited < max_nodes:
        node, depth = stack.pop()
        visited += 1
        role = str(_ax_attr(node, "AXRole") or "")
        if role == "AXStaticText":
            val = str(_ax_attr(node, "AXValue") or _ax_attr(node, "AXTitle") or _ax_attr(node, "AXDescription") or "").strip()
            if val and val not in seen_texts:
                seen_texts.add(val)
                texts.append(val)
        elif role == "AXButton":
            bt = str(_ax_attr(node, "AXTitle") or _ax_attr(node, "AXDescription") or "").strip()
            if bt:
                buttons.append(bt)
                button_els.append((bt, node))
        if depth < max_depth:
            for ch in reversed(_ax_children(node)):
                stack.append((ch, depth + 1))

    sec = is_security_downgrade_dialog(title, texts, buttons)
    return {
        "owner_app": owner_app,
        "owner_bundle_id": owner_bundle_id,
        "kind": kind,
        "title": title,
        "parent_title": parent_title,
        "text": texts,
        "buttons": buttons,
        "security_downgrade": sec,
        "_button_elements": button_els,
        "_element": el,
    }


def _scan_app_for_dialogs(ns_app: Any, *, require_logic_or_security: bool = False) -> list[dict[str, Any]]:
    import ApplicationServices as AS

    out: list[dict[str, Any]] = []
    pid = int(ns_app.processIdentifier())
    owner_app = str(ns_app.localizedName() or "Unknown")
    owner_bid = str(ns_app.bundleIdentifier() or "")
    ax_app = AS.AXUIElementCreateApplication(pid)
    AS.AXUIElementSetMessagingTimeout(ax_app, 1.5)
    err, wins = AS.AXUIElementCopyAttributeValue(ax_app, "AXWindows", None)
    if err != 0 or not wins:
        return out
    for w in wins:
        sub = str(_ax_attr(w, "AXSubrole") or "")
        modal = bool(_ax_attr(w, "AXModal"))
        wtitle = str(_ax_attr(w, "AXTitle") or "")
        if sub in ("AXDialog", "AXSystemDialog") and (modal or require_logic_or_security):
            info = inspect_dialog_element(w, owner_app, owner_bid, "dialog")
            if not require_logic_or_security or info["security_downgrade"] or _mentions_logic_or_plugin(info):
                out.append(info)
            continue
        for k in _ax_children(w):
            if str(_ax_attr(k, "AXRole") or "") == "AXSheet":
                info = inspect_dialog_element(k, owner_app, owner_bid, "sheet", parent_title=wtitle)
                if not require_logic_or_security or info["security_downgrade"] or _mentions_logic_or_plugin(info):
                    out.append(info)
    return out


def _mentions_logic_or_plugin(info: dict[str, Any]) -> bool:
    combined = " ".join([info.get("title", ""), *info.get("text", []), *info.get("buttons", [])]).lower()
    return any(tok in combined for tok in ("logic", "audio unit", "plug-in", "plugin", "security", "auval"))


def find_blocking_dialogs() -> list[dict[str, Any]]:
    """Find modal dialogs/sheets blocking Logic Pro (owned by Logic, frontmost app, or macOS security agents)."""
    dialogs: list[dict[str, Any]] = []
    try:
        import AppKit
    except Exception:
        return dialogs

    seen_pids: set[int] = set()
    logic_ns = find_running_logic_app()
    if logic_ns is not None:
        seen_pids.add(int(logic_ns.processIdentifier()))
        try:
            dialogs.extend(_scan_app_for_dialogs(logic_ns, require_logic_or_security=False))
        except Exception:
            pass

    # Check frontmost app if it is not Logic (e.g. Gatekeeper / Security / AU alert)
    try:
        front = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is not None:
            fpid = int(front.processIdentifier())
            if fpid not in seen_pids and not is_logic_bundle_id(front.bundleIdentifier()):
                seen_pids.add(fpid)
                dialogs.extend(_scan_app_for_dialogs(front, require_logic_or_security=True))
    except Exception:
        pass

    # Fast-path: only query AX on security/AU agent processes that actually have an on-screen window.
    onscreen_pids: set[int] = set()
    try:
        import Quartz
        wl = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []
        for w in wl:
            p = w.get("kCGWindowOwnerPID")
            if p is not None:
                onscreen_pids.add(int(p))
    except Exception:
        onscreen_pids = set()

    if onscreen_pids:
        for bid in _SECURITY_AGENT_BUNDLES:
            try:
                apps = AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(bid)
                for a in apps or []:
                    apid = int(a.processIdentifier())
                    if apid in seen_pids or apid not in onscreen_pids:
                        continue
                    seen_pids.add(apid)
                    dialogs.extend(_scan_app_for_dialogs(a, require_logic_or_security=True))
            except Exception:
                continue

    return dialogs


def cancel_security_dialog(info: dict[str, Any]) -> str | None:
    """Press a safe Cancel/Deny button on a security-lowering dialog. Never presses a lowering button."""
    import ApplicationServices as AS

    btn_els = info.get("_button_elements") or []
    for safe_title in _SAFE_CANCEL_BUTTON_TITLES:
        for bt, bel in btn_els:
            if bt.strip().lower() == safe_title and not is_security_lowering_button(bt, info):
                try:
                    AS.AXUIElementPerformAction(bel, "AXPress")
                    return bt
                except Exception:
                    pass
    return None


def public_dialog_info(info: dict[str, Any]) -> dict[str, Any]:
    """Strip private AX handles for JSON/API responses."""
    return {
        "owner_app": info.get("owner_app", ""),
        "owner_bundle_id": info.get("owner_bundle_id", ""),
        "kind": info.get("kind", "dialog"),
        "title": info.get("title", ""),
        "parent_title": info.get("parent_title", ""),
        "text": list(info.get("text") or []),
        "buttons": list(info.get("buttons") or []),
        "security_downgrade": bool(info.get("security_downgrade")),
    }


def format_blocking_dialog(info: dict[str, Any]) -> str:
    """Format a blocking dialog with owner app, title, text, and buttons."""
    owner = info.get("owner_app") or "Unknown app"
    kind = info.get("kind") or "dialog"
    title = info.get("title") or ""
    texts = info.get("text") or []
    buttons = info.get("buttons") or []
    parts = [f"{kind} owned by {owner!r}"]
    if title:
        parts.append(f"title={title!r}")
    if texts:
        joined = " | ".join(texts[:4])
        if len(joined) > 240:
            joined = joined[:237] + "..."
        parts.append(f"text={joined!r}")
    if buttons:
        parts.append(f"buttons={buttons}")
    return ", ".join(parts)

