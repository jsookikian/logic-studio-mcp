"""Central table of Logic Pro interface strings.

Each entry is keyed by the English string. Overrides contain localized spellings.
Accessibility readers convert known localized labels to the canonical English value,
so existing matching code works in every configured language. User-entered text in
text fields and channel-strip names is preserved.

Translations below come only from Apple's Logic Pro User Guide; see docs/LOCALIZATION.md.
Unlisted translations fall back to English.
"""
from __future__ import annotations

import copy
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any

# English key -> {locale: translated label}
STRINGS: dict[str, dict[str, str]] = {
    " - Tracks": {},
    "active": {},
    "Add": {},
    "All": {},
    "All Tracks as Audio Files": {"de": "Alle Spuren als Audiodateien", "fr": "Toutes les pistes en fichiers audio"},
    "All Tracks as Audio Files...": {},
    "Apple Loops": {},
    "Assign Track Color…": {},
    "Assign Track Icon…": {},
    "audio": {},
    "audio channel": {},
    "Audio File": {},
    "Audio File...": {},
    "audio plug-in": {},
    "audio track": {},
    "automation": {},
    "aux": {},
    "bar": {},
    "bounc": {},
    "Bounce": {},
    "Burn to CD / DVD": {},
    "bus": {},
    "Bus ": {},
    "bus ": {},
    "bypass": {},
    "Cancel": {},
    "chain": {},
    "change": {},
    "channel mode": {},
    "Choose": {},
    "clip": {},
    "clipped": {},
    "Close": {},
    "close": {},
    "Close Project": {},
    "Color": {},
    "Configure Track Header…": {},
    "Control Bar": {},
    "Controls": {},
    "Editor": {},
    "Copy Channel Strip Setting": {},
    "create": {},
    "Create Marker": {},
    "Create New Auxiliary Channel Strip": {},
    "Create Track Stack": {},
    "crossfade": {},
    "Curve": {},
    "Custom": {},
    "Cycle": {},
    "cycle": {},
    "default": {},
    "Delete": {},
    "delete": {},
    "delete anyway": {},
    "Delete Marker": {},
    "Delete Track": {},
    "Deselect All": {},
    "Destination": {},
    "disabled": {},
    "discard": {},
    "Display Mode": {},
    "do not save": {},
    "Don't Import": {},
    "don't save": {},
    "dont save": {},
    "drummer": {},
    "Edit": {},
    "eqp": {},
    "eqp equal power crossfade": {},
    "equal power": {},
    "equal power crossfade": {},
    "Export": {"de": "Exportieren", "fr": "Exporter"},
    "export": {},
    "external midi": {},
    "Fade In": {},
    "Fade Out": {},
    "fade out": {},
    "Fade Out Type": {},
    "Fade-In": {},
    "Fade-Out": {},
    "fadeout": {},
    "File": {"de": "Ablage", "fr": "Fichier"},
    "filename": {},
    "Flatten Stack": {},
    "folder": {},
    "folder stack": {},
    "Freeze": {},
    "freeze": {},
    "Gain": {},
    "Go To": {},
    "Go To Position": {},
    "group": {},
    "group, group": {},
    "hidden": {},
    "hide": {},
    "hide track": {},
    "hide view": {},
    "Import": {},
    "inactive": {},
    "Include Audio Tail": {},
    "input": {},
    "Input ": {},
    "input ": {},
    "input:": {},
    "Inspector": {},
    "instrument": {},
    "internal": {},
    "latch": {},
    "Library": {},
    "list": {},
    "M4A": {},
    "marker": {},
    "master": {},
    "master channel": {},
    "midi": {},
    "Mixer": {},
    "MP3": {},
    "Mute": {},
    "mute": {},
    "name": {},
    "Navigate": {},
    "New Audio Track": {},
    "No": {},
    "no": {},
    "no group": {},
    "No Input": {},
    "no input": {},
    "No Output": {},
    "no output": {},
    "no plug-in": {},
    "no plugin": {},
    "No Send": {},
    "noinput": {},
    "none": {},
    "nooutput": {},
    "off": {},
    "OK": {},
    "ok": {},
    "on": {},
    "On/Off": {},
    "on/off": {},
    "Open": {},
    "open": {},
    "open group settings…": {},
    "Open Marker List": {},
    "Options": {},
    "Other": {},
    "other": {},
    "out": {},
    "output": {},
    "Output ": {},
    "output ": {},
    "output 1-2": {},
    "output:": {},
    "overload": {},
    "Pan": {},
    "Paste Channel Strip Setting": {},
    "Play": {},
    "path": {},
    "peak": {},
    "Playhead Position": {},
    "Position": {},
    "power": {},
    "progress": {},
    "Project or Section": {},
    "red": {},
    "Regions at Playhead": {},
    "Redo": {},
    "Rename Track": {},
    "Replace": {},
    "s curved": {},
    "s curved crossfade": {},
    "Save": {"de": "Sichern", "fr": "Enregistrer"},
    "Save as Template": {},
    "Select": {},
    "Send": {},
    "send button": {},
    "send knob": {},
    "session player": {},
    "setting": {},
    "side": {},
    "side chain": {},
    "sidechain": {},
    "Slow Down": {},
    "Stop": {},
    "slow down": {},
    "slowdown": {},
    "software instrument": {},
    "solo": {},
    "Split": {},
    "Stereo": {},
    "stereo": {},
    "stereo out": {},
    "Stereo Output": {},
    "stereooutput": {},
    "stout": {},
    "summing stack": {},
    "surround": {},
    "Toggle Hide View": {},
    "touch": {},
    "Track": {},
    "track": {},
    "track on": {},
    "Tracks": {},
    "Tracks contents": {},
    "Tracks header": {},
    "Type": {},
    "Uncompressed": {},
    "undo": {},
    "Undo": {},
    "Undo History": {},
    "Undo History...": {},
    "Utility": {},
    "view": {},
    "volume fader level": {},
    "write": {},
    "x (crossfade)": {},
    "x crossfade": {},
    "x fade": {},
    "x s": {},
    "x s s curved crossfade": {},
    "xfade": {},
    "xs": {},
    "Yes": {},
    "yes": {},
    "Metronome Click": {},
    "Count In": {},
    "Count-in": {},
    "Locators or Punch Locators": {},
    "Customize Control Bar and Display…": {},
    "Customize Control Bar": {},
    "Create new Tempo Event": {},
    "Create Tempo Change": {},
    "Create new Time/Key Signature Change": {},
    "Create new Key/Time Signature Change": {},
    "Create Time Signature Change": {},
    "Create Key Signature Change": {},
    "Show/Hide Global Tracks": {},
    "Show All Global Tracks": {},
    "Hide All Global Tracks": {},
    "Number of Beats": {},
    "Arrangement Track": {},
    "Marker Track": {},
    "Chord Track": {},
    "Signature Track": {},
    "Tempo Track": {},
    "Beat Mapping Track": {},
    "Movie Track": {},
    "Transposition Track": {},
}

SUPPORTED_LOCALES = ("en", "de", "fr", "es", "ja", "ko", "zh-Hans", "zh-Hant")

_LOCK = threading.RLock()
_cache: dict[str, Any] = {"time": 0.0, "info": None, "env": None, "reverse": {}, "reverse_locale": None}


def normalize_locale(value: Any) -> str:
    s = str(value or "").strip().replace("_", "-")
    if not s:
        return "en"
    low = s.lower()
    if low in ("zh-hans", "zh-cn", "zh-sg", "zh-hans-cn") or low.startswith("zh-hans"):
        return "zh-Hans"
    if low in ("zh-hant", "zh-tw", "zh-hk", "zh-mo") or low.startswith("zh-hant"):
        return "zh-Hant"
    return low.split("-")[0]


def _load_user_overrides() -> dict[str, dict[str, str]]:
    p = Path.home() / ".config" / "logic-studio-mcp" / "locale.json"
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return {k: {normalize_locale(l): v for l, v in langs.items() if isinstance(v, str) and v}
                for k, langs in data.items() if isinstance(k, str) and isinstance(langs, dict)}
    except Exception:
        return {}


_USER_OVERRIDES = _load_user_overrides()
# Logic UI language does not change while it runs; re-detecting reads the menu bar,
# which stalls for about 2 s while Logic renders a bounce.
_CACHE_TTL_S = 600.0


def entries() -> dict[str, dict[str, str]]:
    if not _USER_OVERRIDES:
        return STRINGS
    out = copy.copy(STRINGS)
    for k, v in _USER_OVERRIDES.items():
        out[k] = {**out.get(k, {}), **v}
    return out


def _key(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s).replace("…", "...").strip()).casefold()


def _raw(el: Any, name: str) -> Any:
    import ApplicationServices as AS
    err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
    return val if err == 0 else None


def _detect_from_menu_bar() -> str | None:
    import AppKit
    import ApplicationServices as AS
    from .logic_app import find_running_logic_app
    _a = find_running_logic_app()
    apps = [_a] if _a is not None else []
    if not apps:
        return None
    app = AS.AXUIElementCreateApplication(apps[0].processIdentifier())
    try:
        AS.AXUIElementSetMessagingTimeout(app, 2.5)
    except Exception:
        pass
    mb = _raw(app, "AXMenuBar")
    if mb is None:
        return None
    titles = {_key(_raw(m, "AXTitle") or "") for m in list(_raw(mb, "AXChildren") or [])}
    scores: dict[str, int] = {}
    menu_keys = ("File", "Edit", "Track", "Navigate", "Export")
    if sum(1 for k in menu_keys if _key(k) in titles) >= 2:
        scores["en"] = sum(1 for k in menu_keys if _key(k) in titles)
    table = entries()
    for loc in set(SUPPORTED_LOCALES) | {l for v in table.values() for l in v}:
        if loc == "en":
            continue
        score = sum(1 for k in menu_keys if table.get(k, {}).get(loc) and _key(table[k][loc]) in titles)
        file_title = table.get("File", {}).get(loc)
        # The translated File menu alone identifies the language.
        if score >= 2 or (file_title and _key(file_title) != _key("File") and _key(file_title) in titles):
            scores[loc] = score
    if not scores:
        return None
    return max(scores, key=lambda k: scores[k])


def _preferred_languages() -> list[str]:
    import Foundation
    from .logic_app import resolve_logic_app
    app_prefs = Foundation.CFPreferencesCopyAppValue("AppleLanguages", resolve_logic_app().bundle_id)
    # CFPreferencesCopyAppValue falls back to global preferences when the app has no override.
    prefs = [str(x) for x in list(app_prefs or [])]
    if not prefs:
        prefs = [str(x) for x in list(Foundation.NSLocale.preferredLanguages() or [])]
    if not prefs:
        return []
    available = list(SUPPORTED_LOCALES)
    matched = Foundation.NSBundle.preferredLocalizationsFromArray_forPreferences_(
        ["en", "de", "fr", "es", "ja", "ko", "zh_CN", "zh_TW"], prefs)
    return [normalize_locale(x) for x in list(matched or [])] or [normalize_locale(prefs[0])]


def detect(refresh: bool = False) -> dict[str, Any]:
    env = os.environ.get("LOGIC_MCP_LOCALE", "").strip()
    now = time.monotonic()
    with _LOCK:
        if (not refresh and _cache["info"] is not None and _cache["env"] == env
                and now - _cache["time"] < _CACHE_TTL_S):
            return dict(_cache["info"])
        info = {"locale": "en", "source": "default"}
        if env:
            info = {"locale": normalize_locale(env), "source": "LOGIC_MCP_LOCALE"}
        elif sys.platform == "darwin":
            found = None
            try:
                found = _detect_from_menu_bar()
            except Exception:
                found = None
            if found:
                info = {"locale": found, "source": "Logic Pro menu bar"}
            else:
                try:
                    prefs = _preferred_languages()
                    if prefs:
                        info = {"locale": prefs[0], "source": "macOS language preferences"}
                except Exception:
                    pass
        _cache.update({"time": now, "info": info, "env": env})
        return dict(info)


detection_info = detect


def current_locale() -> str:
    return detect()["locale"]


def set_locale(locale: str | None) -> None:
    """Force a locale for this process, or clear the override with None."""
    if locale is None:
        os.environ.pop("LOGIC_MCP_LOCALE", None)
    else:
        os.environ["LOGIC_MCP_LOCALE"] = normalize_locale(locale)
    with _LOCK:
        _cache["info"] = None


def ui(english: str) -> str:
    """Look up a canonical English interface string from the central table."""
    if english not in STRINGS:
        raise KeyError(f"Logic interface string is missing from locale_strings.py: {english!r}")
    return english


def localized(english: str, locale: str | None = None) -> str:
    loc = normalize_locale(locale) if locale else current_locale()
    return entries().get(english, {}).get(loc, english)


def variants(english: str, locale: str | None = None) -> tuple[str, ...]:
    tr = localized(english, locale)
    return (english,) if tr == english else (tr, english)


def _reverse(locale: str) -> dict[str, str]:
    with _LOCK:
        if _cache["reverse_locale"] != locale:
            rev: dict[str, str] = {}
            # Prefer capitalized labels when several English spellings share a translation.
            table = entries()
            for english in sorted(table, key=lambda s: (not s[:1].isupper(), s)):
                tr = table[english].get(locale)
                if tr:
                    rev.setdefault(_key(tr), english)
            _cache["reverse"] = rev
            _cache["reverse_locale"] = locale
        return _cache["reverse"]


def canonical(value: Any, locale: str | None = None) -> Any:
    if not isinstance(value, str) or not value:
        return value
    loc = normalize_locale(locale) if locale else current_locale()
    if loc == "en":
        return value
    rev = _reverse(loc)
    if not rev:
        return value
    k = _key(value)
    if k in rev:
        return rev[k]
    stripped = k[:-3] if k.endswith("...") else k
    if stripped != k and stripped in rev:
        return rev[stripped] + "..."
    return value


def matches(actual: Any, expected: Any, *, prefix: bool = False) -> bool:
    """Compare interface labels in either English or the current Logic language."""
    a, e = _key(canonical(str(actual or ""))), _key(canonical(str(expected or "")))
    return a.startswith(e) if prefix else a == e


def exact(actual: Any, expected: Any) -> bool:
    """Preserve exact matching, and also accept translations of the expected label."""
    if actual == expected:
        return True
    if not isinstance(actual, str) or not isinstance(expected, str):
        return False
    if current_locale() == "en":
        return False
    return str(canonical(actual)) == str(canonical(expected))


def read_ax(el: Any, name: str, value: Any, api: Any) -> Any:
    """Canonicalize a value returned by an Accessibility read."""
    if name not in ("AXTitle", "AXDescription", "AXValue", "AXValueDescription"):
        return value
    if not isinstance(value, str) or not value:
        return value
    loc = current_locale()
    if loc == "en":
        return value
    converted = canonical(str(value), loc)
    if converted == value:
        return value
    try:
        err, role = api.AXUIElementCopyAttributeValue(el, "AXRole", None)
    except Exception:
        return converted
    if err != 0:
        return value
    # Channel strips and regions carry user-defined names.
    if role == "AXLayoutItem":
        return value
    if name == "AXValue" and role not in ("AXPopUpButton", "AXCheckBox", "AXRadioButton",
                                         "AXMenuButton", "AXStaticText", "AXMenuItem"):
        return value
    if role in ("AXTextField", "AXTextArea", "AXComboBox") and name != "AXDescription":
        return value
    return converted
