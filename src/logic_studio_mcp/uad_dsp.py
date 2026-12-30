"""Apollo x8p UAD DSP inventory and native-swap advisor (pure Python, offline).

Data source: internal DSP budget notes for the Apollo x8p (6 SHARC cores);
UA DSP chart values = % of ONE SHARC core at 44.1 kHz. The x8p has 6 SHARC cores, i.e. 600 % of
single-core capacity in total (the Apollo also uses some DSP for its own mixer / UAD Console).

Default plugin rule: prefer Logic Pro stock plugins (and UADx Native when available) on individual
tracks; reserve UAD-2 DSP strictly for high-leverage slots such as UAD Ampex ATR-102 on Stereo Out.

This module never talks to Logic Pro; it consumes the output of list_track_plugins
({track_name: [{"slot", "name", "bypassed"}, ...]}).
"""
from __future__ import annotations

import os
import re
from typing import Any

APOLLO_X8P_SHARC_CORES = 6

# key -> entry. dsp_stereo / dsp_mono: % of one SHARC core (None = not in the audit chart).
# uadx_native: a UADx Native version exists (UA support article "Which UAD Plug-Ins Are Available Natively").
UAD_DSP_TABLE: dict[str, dict[str, Any]] = {
    "ampex_atr_102": {"display": "UAD Ampex ATR-102", "aliases": ["ampex atr-102", "ampex atr 102", "atr-102", "atr102"],
                      "dsp_stereo": 29.0, "dsp_mono": None, "uadx_native": True,
                      "logic_stock": "None equivalent (no Logic stock tape machine); UADx Native Ampex ATR-102 if owned",
                      "high_leverage": True, "high_leverage_note": "Mastering tape on Stereo Out: classic high-leverage DSP slot (nominal -12 dBFS)"},
    "studer_a800": {"display": "UAD Studer A800", "aliases": ["studer a800", "studer"],
                    "dsp_stereo": 15.4, "dsp_mono": None, "uadx_native": True,
                    "logic_stock": "ChromaGlow (tape style) on tracks; UADx Native Studer A800 if owned",
                    "high_leverage": False, "high_leverage_note": "Possible group-bus or foreground-track tape candidate (nominal -12 dBFS)"},
    "ssl_g_bus": {"display": "UAD SSL G Bus Compressor", "aliases": ["ssl g bus compressor", "ssl g bus", "ssl bus compressor"],
                  "dsp_stereo": 17.7, "dsp_mono": None, "uadx_native": True,
                  "logic_stock": "Compressor - Vintage VCA model", "high_leverage": False,
                  "high_leverage_note": "Mix-bus glue candidate, but Logic Vintage VCA covers it"},
    "api_2500": {"display": "UAD API 2500", "aliases": ["api 2500"],
                 "dsp_stereo": 22.9, "dsp_mono": None, "uadx_native": True,
                 "logic_stock": "Compressor - Studio VCA model", "high_leverage": False, "high_leverage_note": ""},
    "neve_1073": {"display": "UAD Neve 1073", "aliases": ["neve 1073", "1073"],
                  "dsp_stereo": 67.6, "dsp_mono": 40.1, "uadx_native": True,
                  "logic_stock": "Channel EQ + ChromaGlow (console drive)", "high_leverage": False, "high_leverage_note": ""},
    "ua_1176": {"display": "UAD UA 1176", "aliases": ["1176"],
                "dsp_stereo": 17.5, "dsp_mono": None, "uadx_native": True,
                "logic_stock": "Compressor - Studio FET model", "high_leverage": False, "high_leverage_note": ""},
    "la_2a": {"display": "UAD Teletronix LA-2A", "aliases": ["la-2a", "la2a", "la-2 ", "teletronix la-2"],
              "dsp_stereo": 21.1, "dsp_mono": None, "uadx_native": True,
              "logic_stock": "Compressor - Vintage Opto model", "high_leverage": False, "high_leverage_note": ""},
    "pultec_eqp_1a": {"display": "UAD Pultec EQP-1A", "aliases": ["pultec eqp-1a", "eqp-1a", "pultec"],
                      "dsp_stereo": 10.5, "dsp_mono": None, "uadx_native": True,
                      "logic_stock": "Vintage Tube EQ (or Channel EQ)", "high_leverage": False, "high_leverage_note": ""},
    "emt_140": {"display": "UAD EMT 140", "aliases": ["emt 140"],
                "dsp_stereo": 15.0, "dsp_mono": None, "uadx_native": True,
                "logic_stock": "ChromaVerb (plate) or Space Designer plate IR", "high_leverage": False, "high_leverage_note": ""},
    "lexicon_224": {"display": "UAD Lexicon 224", "aliases": ["lexicon 224"],
                    "dsp_stereo": 17.0, "dsp_mono": None, "uadx_native": True,
                    "logic_stock": "ChromaVerb or Space Designer", "high_leverage": False, "high_leverage_note": ""},
    "lexicon_480l": {"display": "UAD Lexicon 480L", "aliases": ["lexicon 480"],
                     "dsp_stereo": 60.3, "dsp_mono": None, "uadx_native": False,
                     "logic_stock": "ChromaVerb or Space Designer", "high_leverage": False, "high_leverage_note": ""},
    "capitol_chambers": {"display": "UAD Capitol Chambers", "aliases": ["capitol chambers"],
                         "dsp_stereo": 74.1, "dsp_mono": None, "uadx_native": True,
                         "logic_stock": "Space Designer (chamber IR) or ChromaVerb", "high_leverage": False, "high_leverage_note": ""},
}

# UAD plug-ins not in the audit chart: UADx Native availability + Logic stock equivalent only (load unknown).
UAD_EXTRA_TABLE: dict[str, dict[str, Any]] = {
    "distressor": {"aliases": ["distressor"], "uadx_native": True, "logic_stock": "Compressor - Studio FET/VCA model"},
    "fairchild": {"aliases": ["fairchild"], "uadx_native": True, "logic_stock": "Compressor - Vintage Opto model"},
    "la_3a": {"aliases": ["la-3a"], "uadx_native": True, "logic_stock": "Compressor - Vintage Opto model"},
    "dbx_160": {"aliases": ["dbx 160"], "uadx_native": True, "logic_stock": "Compressor - Studio VCA model"},
    "oxide": {"aliases": ["oxide"], "uadx_native": True, "logic_stock": "ChromaGlow (tape style)"},
    "fatso": {"aliases": ["fatso"], "uadx_native": True, "logic_stock": "ChromaGlow"},
    "emt_250": {"aliases": ["emt 250"], "uadx_native": True, "logic_stock": "ChromaVerb or Space Designer"},
    "pure_plate": {"aliases": ["pure plate"], "uadx_native": True, "logic_stock": "ChromaVerb (plate)"},
    "hitsville_chambers": {"aliases": ["hitsville reverb"], "uadx_native": True, "logic_stock": "Space Designer or ChromaVerb"},
    "neve_33609": {"aliases": ["33609"], "uadx_native": False, "logic_stock": "Compressor - Vintage VCA/Opto model"},
    "ssl_e_channel": {"aliases": ["ssl e channel"], "uadx_native": True, "logic_stock": "Channel EQ + Compressor"},
    "api_vision": {"aliases": ["api vision"], "uadx_native": True, "logic_stock": "Channel EQ + Compressor"},
    "precision": {"aliases": ["precision"], "uadx_native": False, "logic_stock": "Channel EQ / Compressor / Limiter / Tape Delay / Stereo Spread"},
}
UAD_EXTRA_TABLE["ocean_way"] = {"aliases": ["ocean way studios"], "uadx_native": False, "logic_stock": "Space Designer"}

# Installed UAD (DSP) plug-in component names as Logic shows them usually start with "UAD ".
_LOGIC_STOCK = [
    "channel eq", "linear phase eq", "match eq", "vintage eq", "vintage tube eq", "vintage console eq",
    "vintage graphic eq", "single band eq", "compressor", "multipressor", "adaptive limiter", "limiter",
    "chromaglow", "phat fx", "deesser", "deesser 2", "tape delay", "stereo delay", "delay designer",
    "echo", "sample delay", "chromaverb", "space designer", "silververb", "platinumverb", "enverb",
    "gain", "direction mixer", "stereo spread", "correlation meter", "multimeter", "loudness meter",
    "level meter", "tuner", "exciter", "subbass", "bass amp", "amp designer", "pedalboard",
    "auto filter", "ringshifter", "spectral gate", "noise gate", "enveloper", "clip distortion",
    "distortion", "overdrive", "bitcrusher", "chorus", "flanger", "phaser", "tremolo", "scanner vibrato",
    "rotor cabinet", "spreader", "microphaser", "ensemble", "pitch shifter", "vocal transformer",
    "test oscillator", "surround", "down mixer", "multi channel gain", "bpm counter",
]

_MASTER_NAMES = {"stereo out", "stereo output", "output 1-2", "master", "mix bus", "stereo out "}


def _norm(s: str) -> str:
    s = s.lower().replace("\u00ae", "").replace("(stereo)", "").replace("(mono)", "")
    return re.sub(r"\s+", " ", s).strip()


def _match_table(name: str) -> tuple[str | None, dict[str, Any] | None, bool]:
    n = _norm(name)
    n_stripped = re.sub(r"^(uadx|uad-2|uad)\s+", "", n)
    best: tuple[int, str, dict[str, Any], bool] | None = None
    for key, e in UAD_DSP_TABLE.items():
        for a in e["aliases"]:
            if a.strip() in n_stripped and (best is None or len(a) > best[0]):
                best = (len(a), key, e, True)
    if best:
        return best[1], best[2], True
    for key, e in UAD_EXTRA_TABLE.items():
        for a in e["aliases"]:
            if a.strip() in n_stripped and (best is None or len(a) > best[0]):
                best = (len(a), key, e, False)
    if best:
        return best[1], best[2], False
    return None, None, False


def classify_plugin(plugin_name: str, is_stereo: bool = True) -> dict[str, Any]:
    """Classify a plug-in as UAD-2 DSP / UADx Native / Logic Stock / Third-Party Native and estimate SHARC load."""
    raw = str(plugin_name or "").strip()
    n = _norm(raw)
    is_uadx = n.startswith("uadx") or " uadx " in f" {n} "
    is_uad_dsp = (not is_uadx) and (n.startswith("uad ") or n.startswith("uad-2") or n == "uad")
    key, entry, in_chart = _match_table(raw)

    if is_uadx:
        category = "UADx Native"
    elif is_uad_dsp:
        category = "UAD-2 DSP"
    elif key is not None and not n.startswith("uad"):
        # Logic sometimes shows UAD inserts without prefix? treat chart hits named like UAD titles as DSP only with prefix
        category = "Third-Party Native"
    else:
        base = n
        category = "Logic Stock" if any(base == s or base.startswith(s + " ") for s in _LOGIC_STOCK) else "Third-Party Native"

    load = None
    load_known = False
    load_note = ""
    if category == "UAD-2 DSP":
        if entry is not None and in_chart:
            if is_stereo:
                load = entry["dsp_stereo"]
                load_note = "UA DSP chart, stereo instance, % of one SHARC @ 44.1 kHz"
            elif entry.get("dsp_mono") is not None:
                load = entry["dsp_mono"]
                load_note = "UA DSP chart, mono instance, % of one SHARC @ 44.1 kHz"
            else:
                load = entry["dsp_stereo"]
                load_note = "mono figure not in audit chart; using stereo figure as conservative estimate"
            load_known = True
        else:
            load_note = "not in the audit DSP chart; load unknown (not counted in totals)"
    else:
        load = 0.0
        load_known = True
        load_note = "native CPU plug-in: no SHARC DSP used"

    return {
        "plugin_name": raw,
        "category": category,
        "uses_sharc_dsp": category == "UAD-2 DSP",
        "table_key": key,
        "matched_uad_plugin": (entry or {}).get("display", key) if entry else None,
        "estimated_sharc_percent_single_core": load,
        "load_known": load_known,
        "load_note": load_note,
        "is_stereo": bool(is_stereo),
        "uadx_native_available": bool(entry and entry.get("uadx_native")) if (is_uad_dsp or is_uadx) else None,
        "logic_stock_equivalent": entry.get("logic_stock") if entry else None,
        "high_leverage_uad_slot": bool(entry and entry.get("high_leverage")) if is_uad_dsp else False,
    }


def uadx_native_installed() -> bool | None:
    """Best-effort check whether any UADx Native AU components are installed (macOS paths)."""
    dirs = ["/Library/Audio/Plug-Ins/Components", os.path.expanduser("~/Library/Audio/Plug-Ins/Components")]
    seen = False
    for d in dirs:
        try:
            names = os.listdir(d)
        except OSError:
            continue
        seen = True
        if any(x.lower().startswith("uadx") for x in names):
            return True
    return False if seen else None


def _is_master(track_name: str, master_tracks: list[str] | None) -> bool:
    t = _norm(track_name)
    if master_tracks:
        return t in {_norm(m) for m in master_tracks}
    return t in _MASTER_NAMES or t.startswith("stereo out")


def suggest_native_swap(
    plugin_name: str,
    track_name: str | None = None,
    is_master_bus: bool = False,
    is_stereo: bool | None = None,
) -> dict[str, Any]:
    """Suggest whether a UAD-2 DSP plug-in should move to UADx Native or Logic stock.

    Rule: on individual tracks prefer Logic Pro stock / UADx Native; keep UAD DSP only for
    high-leverage slots such as UAD Ampex ATR-102 on Stereo Out.
    """
    if is_stereo is None:
        is_stereo = bool(is_master_bus)
    c = classify_plugin(plugin_name, is_stereo=is_stereo)
    master = bool(is_master_bus) or (track_name is not None and _is_master(track_name, None))
    where = track_name or ("Stereo Out" if master else "individual track")
    uadx_ok = c["uadx_native_available"]
    stock = c["logic_stock_equivalent"]
    installed = uadx_native_installed()

    if c["category"] != "UAD-2 DSP":
        return {
            "plugin_name": plugin_name, "track_name": track_name, "category": c["category"],
            "action": "keep", "swap_recommended": False,
            "reason": f"{c['category']} plug-in uses no SHARC DSP; nothing to free.",
            "estimated_sharc_percent_saved": 0.0,
        }

    if master and c["high_leverage_uad_slot"]:
        return {
            "plugin_name": plugin_name, "track_name": track_name, "category": c["category"],
            "action": "keep_uad_dsp", "swap_recommended": False, "high_leverage": True,
            "reason": (f"{c['matched_uad_plugin']} on {where} is a high-leverage UAD DSP slot "
                       f"(~{c['estimated_sharc_percent_single_core']}% of one SHARC): keep it on DSP. "
                       "Its latency is harmless on Stereo Out because Logic PDC delays everything equally."),
            "estimated_sharc_percent_saved": 0.0,
        }

    options = []
    if stock and not stock.startswith("None"):
        options.append(f"Logic stock: {stock}")
    if uadx_ok:
        options.append("UADx Native twin (sounds identical to DSP per UA; settings copy across)"
                       + (" - NOTE: no UADx components found installed on this Mac" if installed is False else ""))
    if master:
        reason = (f"{c['matched_uad_plugin'] or plugin_name} on {where} is not a designated high-leverage DSP slot; "
                  "move it to Logic stock/UADx Native unless it is the one hero bus processor.")
        action = "swap_to_native_unless_hero_bus"
    else:
        reason = (f"{c['matched_uad_plugin'] or plugin_name} on {where} burns SHARC DSP on an individual track; "
                  "per the DSP rule, use Logic stock or UADx Native there and keep DSP for Stereo Out / hero slots.")
        action = "swap_to_native"
    return {
        "plugin_name": plugin_name,
        "track_name": track_name,
        "category": c["category"],
        "action": action,
        "swap_recommended": True,
        "high_leverage": False,
        "replacement_options": options,
        "logic_stock_equivalent": stock,
        "uadx_native_available": uadx_ok,
        "uadx_native_installed": installed,
        "estimated_sharc_percent_saved": c["estimated_sharc_percent_single_core"],
        "reason": reason,
    }


def analyze_uad_dsp_inventory(
    tracks_plugins: dict[str, Any],
    sharc_cores: int = APOLLO_X8P_SHARC_CORES,
    master_tracks: list[str] | None = None,
    stereo_tracks: list[str] | None = None,
) -> dict[str, Any]:
    """Sum UAD-2 DSP load across a session and rank DSP savers.

    tracks_plugins: {track_name: [{"name": str, "bypassed": bool, "slot": int}, ...]}
      (also accepts {track_name: {"plugins": [...]}} as returned by list_track_plugins).
    Individual (non-master) tracks are assumed mono instances unless listed in stereo_tracks;
    master tracks are assumed stereo. Mono load is only known for Neve 1073; otherwise the
    stereo chart figure is used as a conservative estimate.
    """
    capacity = 100.0 * sharc_cores
    per_track: list[dict[str, Any]] = []
    instances: list[dict[str, Any]] = []
    active_total = 0.0
    bypassed_total = 0.0
    unknown: list[str] = []
    counts = {"UAD-2 DSP": 0, "UADx Native": 0, "Logic Stock": 0, "Third-Party Native": 0}

    for track, plist in tracks_plugins.items():
        if isinstance(plist, dict):
            plist = plist.get("plugins", [])
        master = _is_master(track, master_tracks)
        is_stereo = master or (stereo_tracks is not None and _norm(track) in {_norm(s) for s in stereo_tracks})
        t_active = 0.0
        t_byp = 0.0
        t_plugins = []
        for p in plist or []:
            name = p.get("name", "") if isinstance(p, dict) else str(p)
            byp = bool(p.get("bypassed", False)) if isinstance(p, dict) else False
            slot = p.get("slot") if isinstance(p, dict) else None
            c = classify_plugin(name, is_stereo=is_stereo)
            counts[c["category"]] = counts.get(c["category"], 0) + 1
            load = c["estimated_sharc_percent_single_core"] or 0.0
            if c["category"] == "UAD-2 DSP":
                if not c["load_known"]:
                    unknown.append(f"{track} slot {slot}: {name}")
                if byp:
                    t_byp += load
                else:
                    t_active += load
                sw = suggest_native_swap(name, track_name=track, is_master_bus=master, is_stereo=is_stereo)
                instances.append({
                    "track": track, "slot": slot, "plugin": name, "bypassed": byp,
                    "is_master_bus": master, "estimated_sharc_percent": round(load, 2),
                    "load_known": c["load_known"], "swap": sw,
                })
            t_plugins.append({"slot": slot, "name": name, "bypassed": byp, "category": c["category"],
                              "estimated_sharc_percent": c["estimated_sharc_percent_single_core"]})
        active_total += t_active
        bypassed_total += t_byp
        per_track.append({
            "track": track, "is_master_bus": master, "assumed_stereo_instance": is_stereo,
            "uad_dsp_active_percent": round(t_active, 2),
            "uad_dsp_bypassed_percent": round(t_byp, 2),
            "plugins": t_plugins,
        })

    loaded_total = active_total + bypassed_total

    # individual-track DSP burners
    burners = [i for i in instances if not i["is_master_bus"] and i["swap"]["swap_recommended"]]
    master_optional = [i for i in instances if i["is_master_bus"] and i["swap"]["swap_recommended"]]
    kept = [i for i in instances if not i["swap"]["swap_recommended"]]

    savers: list[dict[str, Any]] = []
    byp_recover = sum(i["estimated_sharc_percent"] for i in instances if i["bypassed"])
    if byp_recover > 0:
        savers.append({"action": "Remove bypassed UAD DSP plug-ins (bypass may not unload DSP; remove or power off the track)",
                       "sharc_percent_saved": round(byp_recover, 2),
                       "instances": [f"{i['track']} slot {i['slot']}: {i['plugin']}" for i in instances if i["bypassed"]]})
    swap_sorted = sorted([i for i in burners if not i["bypassed"]], key=lambda i: -i["estimated_sharc_percent"])
    for i in swap_sorted:
        savers.append({
            "action": f"Swap {i['plugin']} on {i['track']} to " + " or ".join(i["swap"].get("replacement_options", []) or ["a native equivalent"]),
            "sharc_percent_saved": i["estimated_sharc_percent"],
            "instances": [f"{i['track']} slot {i['slot']}: {i['plugin']}"],
        })
    reverbs = [i for i in instances if not i["bypassed"] and any(k in _norm(i["plugin"]) for k in ("emt", "lexicon", "chambers", "verb", "plate", "ocean way"))]
    rev_tracks = {i["track"] for i in reverbs}
    if len(reverbs) >= 2 and len(rev_tracks) >= 2:
        save = sum(i["estimated_sharc_percent"] for i in reverbs) - max(i["estimated_sharc_percent"] for i in reverbs)
        savers.append({"action": "Consolidate per-track UAD reverbs onto one shared aux send",
                       "sharc_percent_saved": round(save, 2),
                       "instances": [f"{i['track']} slot {i['slot']}: {i['plugin']}" for i in reverbs]})

    swap_total = sum(i["estimated_sharc_percent"] for i in swap_sorted)
    pct = lambda v: round(100.0 * v / capacity, 2)
    warnings = []
    if pct(loaded_total) >= 80:
        warnings.append(f"UAD DSP load is {pct(loaded_total):.0f}% of the {sharc_cores}-core Apollo x8p - DSP is running hot; swap DSP inserts for native twins.")
    if burners:
        warnings.append(f"{len(burners)} UAD DSP instance(s) on individual tracks could move to Logic stock/UADx Native, freeing ~{swap_total:.1f}% of one SHARC.")
    if unknown:
        warnings.append("Some UAD DSP plug-ins are not in the audit DSP chart; their load is not counted: " + "; ".join(unknown))

    return {
        "interface": "Universal Audio Apollo x8p",
        "sharc_cores": sharc_cores,
        "total_capacity_percent_single_core": capacity,
        "plugin_counts_by_category": counts,
        "uad_dsp_active_percent_single_core": round(active_total, 2),
        "uad_dsp_bypassed_percent_single_core": round(bypassed_total, 2),
        "uad_dsp_loaded_percent_single_core": round(loaded_total, 2),
        "percent_of_apollo_capacity_active": pct(active_total),
        "percent_of_apollo_capacity_loaded": pct(loaded_total),
        "headroom_percent_single_core": round(capacity - loaded_total, 2),
        "note": "Estimate from UA's DSP chart at 44.1 kHz; the Apollo also uses some DSP for its own mixer, and load rises at higher sample rates.",
        "per_track": per_track,
        "uad_dsp_instances": instances,
        "individual_track_dsp_burners": [
            {"track": i["track"], "slot": i["slot"], "plugin": i["plugin"], "bypassed": i["bypassed"],
             "estimated_sharc_percent": i["estimated_sharc_percent"], "suggestion": i["swap"]["reason"],
             "replacement_options": i["swap"].get("replacement_options", [])}
            for i in burners
        ],
        "kept_high_leverage_or_native": [
            {"track": i["track"], "slot": i["slot"], "plugin": i["plugin"], "reason": i["swap"]["reason"]} for i in kept
        ],
        "master_bus_optional_native_swaps": [
            {"track": i["track"], "slot": i["slot"], "plugin": i["plugin"], "estimated_sharc_percent": i["estimated_sharc_percent"],
             "suggestion": i["swap"]["reason"], "replacement_options": i["swap"].get("replacement_options", [])}
            for i in master_optional
        ],
        "sharc_percent_recoverable_by_swapping_individual_tracks": round(swap_total, 2),
        "top_dsp_savers": savers,
        "unknown_load_plugins": unknown,
        "warnings": warnings,
    }
