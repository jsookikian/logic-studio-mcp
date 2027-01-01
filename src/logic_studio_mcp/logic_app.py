"""Single resolver for Logic Pro app identity (Logic 11 and Logic 13 Creator Studio).

Resolution order:
1. Running Logic Pro application (com.apple.logic10 or com.apple.mobilelogic, or configured bundle ID).
2. Installed Logic Pro application in /Applications or ~/Applications.
3. Local config override (~/.config/logic-studio-mcp/config.toml or config.json, or env vars).
4. Default fallback (com.apple.logic10 / Logic Pro).
"""
from __future__ import annotations

import json
import os
import plistlib
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

KNOWN_EDITIONS: tuple[tuple[str, str, str], ...] = (
    ("com.apple.logic10", "Logic Pro", "Logic Pro.app"),
    ("com.apple.mobilelogic", "Logic Pro Creator Studio", "Logic Pro Creator Studio.app"),
)

DEFAULT_APP_MENU_TITLE = "Logic Pro"


@dataclass(frozen=True)
class LogicAppInfo:
    bundle_id: str
    process_name: str
    app_menu_title: str = DEFAULT_APP_MENU_TITLE
    version: str | None = None
    edition: str = "Logic Pro"
    app_path: Path | None = None
    pid: int | None = None
    running: bool = False
    source: str = "default"

    @property
    def major_version(self) -> int | None:
        if not self.version:
            return None
        try:
            return int(str(self.version).split(".", 1)[0])
        except ValueError:
            return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "bundle_id": self.bundle_id,
            "process_name": self.process_name,
            "app_menu_title": self.app_menu_title,
            "version": self.version,
            "edition": self.edition,
            "app_path": str(self.app_path) if self.app_path is not None else None,
            "pid": self.pid,
            "running": self.running,
            "source": self.source,
        }


def _load_local_config() -> dict[str, Any]:
    """Read optional [logic] overrides from ~/.config/logic-studio-mcp/config.{toml,json} or env."""
    out: dict[str, Any] = {}
    cfg_dir = Path.home() / ".config" / "logic-studio-mcp"
    for name, loader in (("config.toml", lambda b: tomllib.loads(b.decode("utf-8"))),
                         ("config.json", lambda b: json.loads(b.decode("utf-8")))):
        p = cfg_dir / name
        if p.is_file():
            try:
                data = loader(p.read_bytes())
                if isinstance(data, dict):
                    sec = data.get("logic")
                    if isinstance(sec, dict):
                        out.update(sec)
                    for k in ("logic_bundle_id", "logic_process_name", "logic_app_path", "logic_app_menu_title"):
                        if k in data and data[k]:
                            out[k.removeprefix("logic_")] = data[k]
                break
            except Exception:
                pass
    if os.environ.get("LOGIC_MCP_BUNDLE_ID"):
        out["bundle_id"] = os.environ["LOGIC_MCP_BUNDLE_ID"].strip()
    if os.environ.get("LOGIC_MCP_APP_NAME"):
        out["process_name"] = os.environ["LOGIC_MCP_APP_NAME"].strip()
    if os.environ.get("LOGIC_MCP_APP_PATH"):
        out["app_path"] = os.environ["LOGIC_MCP_APP_PATH"].strip()
    return out


def _read_bundle_plist(app_path: Path | None) -> dict[str, Any]:
    if app_path is None:
        return {}
    plist_path = app_path / "Contents" / "Info.plist"
    if not plist_path.is_file():
        return {}
    try:
        data = plistlib.loads(plist_path.read_bytes())
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def known_bundle_ids() -> tuple[str, ...]:
    cfg = _load_local_config()
    ids = [b for b, _, _ in KNOWN_EDITIONS]
    cb = str(cfg.get("bundle_id") or "").strip()
    if cb and cb not in ids:
        ids.append(cb)
    return tuple(ids)


def known_process_names() -> tuple[str, ...]:
    cfg = _load_local_config()
    names = [n for _, n, _ in KNOWN_EDITIONS]
    cn = str(cfg.get("process_name") or "").strip()
    if cn and cn not in names:
        names.append(cn)
    return tuple(names)


def is_logic_bundle_id(bundle_id: str | None) -> bool:
    if not bundle_id:
        return False
    return str(bundle_id).strip() in known_bundle_ids()


def is_logic_process_name(name: str | None) -> bool:
    if not name:
        return False
    s = str(name).strip()
    return s in known_process_names()


def find_running_logic_app() -> Any | None:
    """Return the running NSRunningApplication for any supported Logic Pro edition, or None."""
    try:
        import AppKit
    except Exception:
        return None
    for bid in known_bundle_ids():
        try:
            apps = AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(bid)
            if apps:
                return apps[0]
        except Exception as exc:
            # Never swallow the offline-test guard: callers must see the blocked access.
            if type(exc).__name__ == "OfflineAccessError":
                raise
            continue
    return None


def _info_from_running_app(ns_app: Any) -> LogicAppInfo:
    bid = str(ns_app.bundleIdentifier() or "com.apple.logic10")
    pname = str(ns_app.localizedName() or "Logic Pro")
    pid = int(ns_app.processIdentifier())
    app_path: Path | None = None
    try:
        burl = ns_app.bundleURL()
        if burl is not None:
            p = burl.path()
            if p:
                app_path = Path(str(p))
    except Exception:
        app_path = None
    plist = _read_bundle_plist(app_path)
    ver = str(plist.get("CFBundleShortVersionString") or "") or None
    edition = str(plist.get("CFBundleDisplayName") or plist.get("CFBundleName") or pname)
    return LogicAppInfo(
        bundle_id=bid,
        process_name=pname,
        app_menu_title=DEFAULT_APP_MENU_TITLE,
        version=ver,
        edition=edition,
        app_path=app_path,
        pid=pid,
        running=True,
        source="running",
    )


def _find_installed_logic_app(cfg: dict[str, Any]) -> LogicAppInfo | None:
    candidates: list[tuple[Path, str, str]] = []
    if cfg.get("app_path"):
        candidates.append((Path(str(cfg["app_path"])).expanduser(), "", ""))
    for base in (Path("/Applications"), Path.home() / "Applications"):
        for bid, pname, bundle_name in KNOWN_EDITIONS:
            candidates.append((base / bundle_name, bid, pname))
    for path, default_bid, default_name in candidates:
        if path.is_dir():
            plist = _read_bundle_plist(path)
            bid = str(plist.get("CFBundleIdentifier") or default_bid or "com.apple.logic10")
            pname = str(plist.get("CFBundleDisplayName") or plist.get("CFBundleName") or default_name or path.stem)
            ver = str(plist.get("CFBundleShortVersionString") or "") or None
            return LogicAppInfo(
                bundle_id=bid,
                process_name=pname,
                app_menu_title=str(cfg.get("app_menu_title") or DEFAULT_APP_MENU_TITLE),
                version=ver,
                edition=pname,
                app_path=path,
                pid=None,
                running=False,
                source="installed",
            )
    return None


def resolve_logic_app() -> LogicAppInfo:
    """Resolve Logic Pro identity: running app -> installed app -> local config -> default."""
    ns_app = find_running_logic_app()
    if ns_app is not None:
        return _info_from_running_app(ns_app)

    cfg = _load_local_config()
    installed = _find_installed_logic_app(cfg)
    if installed is not None:
        return installed

    if cfg.get("bundle_id") or cfg.get("process_name"):
        bid = str(cfg.get("bundle_id") or "com.apple.logic10")
        pname = str(cfg.get("process_name") or ("Logic Pro Creator Studio" if bid == "com.apple.mobilelogic" else "Logic Pro"))
        return LogicAppInfo(
            bundle_id=bid,
            process_name=pname,
            app_menu_title=str(cfg.get("app_menu_title") or DEFAULT_APP_MENU_TITLE),
            version=None,
            edition=pname,
            app_path=Path(str(cfg["app_path"])).expanduser() if cfg.get("app_path") else None,
            pid=None,
            running=False,
            source="config",
        )

    return LogicAppInfo(
        bundle_id="com.apple.logic10",
        process_name="Logic Pro",
        app_menu_title=DEFAULT_APP_MENU_TITLE,
        version=None,
        edition="Logic Pro",
        app_path=None,
        pid=None,
        running=False,
        source="default",
    )


def is_logic_running() -> bool:
    return find_running_logic_app() is not None


def is_logic_frontmost() -> bool:
    try:
        import AppKit

        front = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is None:
            return False
        return is_logic_bundle_id(front.bundleIdentifier()) or is_logic_process_name(front.localizedName())
    except Exception:
        return False


def open_logic_command(target: str | Path | None = None) -> list[str]:
    """Return an open argv list for launching Logic or opening a project."""
    info = resolve_logic_app()
    if info.app_path is not None and info.app_path.is_dir():
        cmd = ["open", "-a", str(info.app_path)]
    else:
        cmd = ["open", "-b", info.bundle_id]
    if target is not None:
        cmd.append(str(target))
    return cmd


def is_point_owned_by_logic(x: float, y: float) -> bool:
    """Confirm Logic Pro is frontmost AND owns the UI element under screen point (x, y)."""
    if not is_logic_frontmost():
        return False
    ns_app = find_running_logic_app()
    if ns_app is None:
        return False
    logic_pid = int(ns_app.processIdentifier())
    try:
        import ApplicationServices as AS

        sys_wide = AS.AXUIElementCreateSystemWide()
        err, el = AS.AXUIElementCopyElementAtPosition(sys_wide, float(x), float(y), None)
        if err != 0 or el is None:
            return False
        err_p, pid = AS.AXUIElementGetPid(el, None)
        if err_p != 0:
            return False
        return int(pid) == logic_pid
    except Exception:
        return False

