"""Per-firmware and per-model record of aGate behaviour over Direct Connect (#18).

Reads the packaged ``data/firmware_quirks.json``, which uses the same layout as
``franklinwh-modbus`` ``firmware_quirks.json`` (david2069/franklinwh-modbus#91) with two
extra fields on each observation: ``agate_model`` (the raw ``1102`` ``SyHdVersion`` code,
e.g. ``"SyHdVersion 102"``) and ``apower_model`` (``None`` where it was not recorded).

Read-only: nothing here changes how the client talks to the aGate.
"""
from __future__ import annotations

import json
from importlib import resources
from typing import Any

#: Only these statuses may change behaviour; the rest are a record.
ACTIONABLE = ("documented", "measured")

_cache: dict[str, Any] | None = None


def load_firmware_quirks() -> dict[str, Any]:
    """Return the whole record (``schema_version``, ``values``, ``behaviours``)."""
    global _cache
    if _cache is None:
        text = resources.files(__package__).joinpath("data/firmware_quirks.json").read_text(encoding="utf-8")
        _cache = json.loads(text)
    return _cache


def normalise_firmware(firmware: str | None) -> str:
    """``"V12R02B65D00_261113"`` (an ``IBG_VER``) -> ``"V12R02B65D00"``."""
    return (firmware or "").strip().split("_", 1)[0]


def agate_model_key(syhd_version: Any) -> str | None:
    """The ``agate_model`` value for a ``1102`` ``SyHdVersion`` reading, e.g. 102 -> ``"SyHdVersion 102"``."""
    if syhd_version is None or syhd_version == "":
        return None
    return f"SyHdVersion {syhd_version}"


def quirks_for(firmware: str | None, *, agate_model: str | None = None,
               actionable_only: bool = False) -> dict[str, list[dict[str, Any]]] | None:
    """Observations for one firmware (and optionally one aGate model), keyed by behaviour id.

    ``firmware`` may be a bare ``V..R..B..D..`` or a full ``IBG_VER`` with its date suffix.
    Each value lists every matching observation in file order.

    Returns ``None`` when the firmware, or the firmware with that ``agate_model``, has
    never been observed: unknown is not "no quirks", and callers keep today's behaviour.
    With ``actionable_only``, only ``documented`` and ``measured`` observations.
    """
    vr = normalise_firmware(firmware)
    if not vr:
        return None
    seen = False
    out: dict[str, list[dict[str, Any]]] = {}
    for bid, b in load_firmware_quirks()["behaviours"].items():
        for o in b["observations"]:
            if o["firmware"] != vr:
                continue
            if agate_model is not None and o.get("agate_model") != agate_model:
                continue
            seen = True
            if not actionable_only or o["status"] in ACTIONABLE:
                out.setdefault(bid, []).append(o)
    return out if seen else None
