"""Recorded reply key sets per firmware and cmdType (``data/keysets.json``).

Key names, their kind (number / string / bool / list / object / null) and the
``opt``/``result``/``reason`` codes seen, from recordings of the reference aGate. No
values and no serials. Built by ``tools/build_keysets.py``; the file says, per firmware,
which recordings it came from and which catalogued cmdTypes have no recording.

A key set is what one site returned on one firmware, not a specification. Consumers
(the FranklinWH Gateway Emulator's drift test, for one) read it; they do not edit it.
"""
from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from typing import Any


@lru_cache(maxsize=1)
def load() -> dict[str, Any]:
    """The whole file, parsed."""
    text = resources.files(__package__).joinpath("data", "keysets.json").read_text("utf-8")
    return json.loads(text)


def firmwares() -> list[str]:
    """Firmware versions (``IBG_VER``) that have key sets."""
    return list(load()["firmware"])


def reply_keys(firmware: str, cmd: int, exchange: str = "read") -> dict[str, str] | None:
    """``{key: kind}`` recorded for ``cmd``'s reply on ``firmware``, or ``None`` if unrecorded."""
    entry = load()["firmware"].get(firmware, {}).get("cmds", {}).get(str(cmd), {}).get(exchange)
    return None if entry is None else dict(entry["keys"])


@lru_cache(maxsize=1)
def recorded_reads() -> frozenset[int]:
    """Request cmdTypes with a recorded **read** reply on any firmware (#1).

    Every such recording carries at least one key besides ``opt``/``result``/``reason``,
    which is what lets the transport treat an envelope-only reply to one of them as empty.
    """
    return frozenset(int(c) for fw in load()["firmware"].values()
                     for c, x in fw.get("cmds", {}).items() if "read" in x)
