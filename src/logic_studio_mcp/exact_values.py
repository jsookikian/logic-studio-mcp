"""Exact comparisons for plugin parameter values."""
from __future__ import annotations

import math
import re
import struct
from decimal import Decimal
from typing import Any


def parse(value: Any) -> tuple[float | None, str]:
    if value is None or isinstance(value, bool):
        return None, ""
    if isinstance(value, (int, float)):
        return float(value), ""
    s = str(value).strip().lower().replace("−", "-")
    if s in ("-∞", "-inf", "-infinity") or re.fullmatch(r"-(∞|inf|infinity)\s*db", s):
        return float("-inf"), "db" if s.endswith("db") else ""
    m = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(.*)", s)
    if not m:
        return None, ""
    n = Decimal(m.group(1))
    unit = re.sub(r"\s+", "", m.group(2))
    scales = {
        "khz": ("hz", Decimal(1000)),
        "hz": ("hz", Decimal(1)),
        "s": ("ms", Decimal(1000)),
        "sec": ("ms", Decimal(1000)),
        "secs": ("ms", Decimal(1000)),
        "ms": ("ms", Decimal(1)),
        "µs": ("ms", Decimal("0.001")),
        "μs": ("ms", Decimal("0.001")),
        ":1": ("ratio", Decimal(1)),
        "db/octave": ("db/oct", Decimal(1)),
    }
    if unit and not re.fullmatch(r"[a-z%µμ]+(?:/[a-z]+)?|:1", unit):
        return None, ""
    if unit in scales:
        unit, scale = scales[unit]
        n *= scale
    return float(n), unit


def _text(v: Any) -> str:
    return re.sub(r"\s+", "", str(v).strip().lower())


def _bool(v: Any) -> bool | None:
    if isinstance(v, bool):
        return v
    if v is None:
        return None
    t = str(v).strip().lower()
    if t in ("true", "on", "yes", "1", "1.0"):
        return True
    if t in ("false", "off", "no", "0", "0.0"):
        return False
    return None


def display_equal(want: Any, got: Any) -> bool:
    if want is None or got is None:
        return False
    if isinstance(want, bool) or isinstance(got, bool):
        b = _bool(want)
        return b is not None and b == _bool(got)
    wn, wu = parse(want)
    gn, gu = parse(got)
    if wn is not None and gn is not None:
        if math.isnan(wn) or math.isnan(gn):
            return False
        return wn == gn and (not wu or not gu or wu == gu)
    if _text(want) == _text(got):
        return True
    # Logic displays a fully attenuated level as -inf; "Off" is another name for it.
    for a, b, bn in ((want, got, gn), (got, want, wn)):
        if _text(a) == "off" and bn == float("-inf"):
            return True
    return False


def _f32(v: float) -> float:
    try:
        return struct.unpack("f", struct.pack("f", v))[0]
    except (OverflowError, struct.error):
        return v


def raw_equal(want: Any, got: Any, *, float32: bool = False) -> bool:
    if want is None or got is None:
        return False
    if isinstance(want, bool) or isinstance(got, bool):
        b = _bool(want)
        return b is not None and b == _bool(got)
    try:
        w, g = float(want), float(got)
    except (TypeError, ValueError):
        return display_equal(want, got)
    if math.isnan(w) or math.isnan(g):
        return False
    if w == g:
        return True
    return bool(float32 and _f32(w) == _f32(g))
