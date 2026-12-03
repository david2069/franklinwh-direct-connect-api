#!/usr/bin/env python3
"""Build ``franklinwh_direct_connect_api/data/keysets.json`` from recordings.

The file records, per firmware and per cmdType, which keys a reply carries and of what
kind (number / string / bool / list / object / null), plus the ``opt``/``result``/``reason``
codes seen. It holds **no values and no serials**: only key names and protocol codes.

Sources, and how each firmware's sets are obtained:

* ``V12R02B30D06_260304`` -- decoded here from a packet capture of the official app
  driving the reference aGate (frames dated 2026-06-19). Pass its path with ``--b30``.
  Requests and replies are paired by ``snno``.
* ``V12R02B60D00_260924`` -- no capture exists. Its sets come from two read-only live
  reads of the reference aGate that compared every key against the B30D06 capture:
    - 2026-11-26: 13 cmdTypes; same keys, except the additions in ``B60_ADDITIONS``;
      1113 timed out once and is therefore *not* recorded.
    - 2026-10-31: the 1101 login reply, recorded key by key (``B60_LOGIN``).
  So B60D00 sets are *derived*: the B30D06 set plus the recorded additions.

The capture stays outside git (it holds serials). Run:

    python tools/build_keysets.py --b30 <path to the B30D06 capture>
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

from franklinwh_direct_connect_api import catalog, protocol

OUT = Path(__file__).resolve().parent.parent / "franklinwh_direct_connect_api" / "data" / "keysets.json"

B30 = "V12R02B30D06_260304"
B60 = "V12R02B60D00_260924"
B65 = "V12R02B65D00_261113"
B65_RECORDING = {
    "id": "b65d00-live-capture-2026-12-03",
    "kind": "read-only live capture of the reference aGate with this library (two runs, one sample each)",
    "date": "2026-12-03",
}
B65_EXCLUDED = {1109: "not sent: triggers a WiFi scan", 1721: "not sent: reboot",
                1501: "not sent: maintenance", 1503: "not sent: maintenance",
                1727: "not sent: opt 3 sets the mode", 1821: "not sent: never-write family",
                1823: "not sent: never-write family", 1825: "not sent: never-write family",
                1207: "not sent: unconfirmed", 1209: "not sent: unconfirmed"}

B30_RECORDING = {
    "id": "b30d06-app-capture-2026-06-19",
    "kind": "packet capture, official app driving the reference aGate",
    "date": "2026-06-19",
}
B60_RECORDINGS = [
    {"id": "b60d00-live-keymap-2026-11-26",
     "kind": "read-only live read of the reference aGate, compared key by key with the B30D06 capture",
     "date": "2026-11-26"},
    {"id": "b60d00-live-login-2026-10-31",
     "kind": "read-only live login (1101) of the reference aGate, every key recorded",
     "date": "2026-10-31"},
]

# 2026-11-26 live read: cmdTypes whose key set equalled B30D06's, and the keys added.
B60_SAME = [1111, 1117, 1119, 1409, 1411, 1723, 1725, 1829, 1903]
B60_ADDITIONS = {
    1301: ["v2lModeEnable", "v2lRunState"],
    1701: ["csipAuxFallbackExportLimit", "gridImportLimit"],
    1901: ["v2LCarRatedPower", "v2LModeCtrl", "v2LModeEnable", "v2LRunState",
           "v2LStartTimeout", "v2lAccessMethod", "v2lChargeEna", "v2lOutVoltLevel"],
}
B60_NOT_RECORDED = {1113: "timed out once on 2026-11-26; not retried"}

# 2026-10-31 live login: 13 lists, 14 scalars.
_LOGIN_LISTS = ["FHP_SN", "PE_SN", "BMS_SN", "FPGA_VER", "DCDC_VER", "INV_VER", "BMS_VER",
                "BL_VER", "TH_VER", "PE_HW_VER", "BMS_MAIN_HW_VER", "BMS_BL_HW_VER",
                "BMS_TH_HW_VER"]
_LOGIN_STRINGS = ["IBG_SN", "IBG_VER", "APP_VER", "AWS_VER", "SL_VER", "METER_VER", "protocolVer"]
_LOGIN_NUMBERS = ["FHP_NUM", "SyHdVersion", "deviceType", "threePhasePvPower",
                  "opt", "result", "reason"]
B60_LOGIN = {**{k: "list" for k in _LOGIN_LISTS}, **{k: "string" for k in _LOGIN_STRINGS},
             **{k: "number" for k in _LOGIN_NUMBERS}}


def kind_of(v) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "number"   # 0 serialises as an int where other reads give a float
    if isinstance(v, str):
        return "string"
    if isinstance(v, list):
        return "list"
    return "object"


def exchange_kind(cmd: int, req: dict) -> str:
    """'read' when the request is the library's read payload's opt, else 'write'."""
    want = catalog.read_payload(cmd).get("opt")
    return "read" if req.get("opt", want) == want else "write"


def summarise(samples: list[tuple[dict, dict]]) -> dict:
    req_keys: dict[str, str] = {}
    reply_types: dict[str, str] = {}     # insertion order = first-seen order on the wire
    items: dict[str, set] = defaultdict(set)
    present = defaultdict(int)
    codes: dict[str, set] = {"opt": set(), "result": set(), "reason": set()}
    for req, rep in samples:
        for k, v in req.items():
            req_keys.setdefault(k, kind_of(v))
        for k, v in rep.items():
            present[k] += 1
            t = kind_of(v)
            if reply_types.setdefault(k, t) != t:
                reply_types[k] = "mixed"
            if isinstance(v, list):
                items[k].update(kind_of(x) for x in v)
        for c in codes:
            if c in rep:
                codes[c].add(rep[c])
    n = len(samples)
    return {
        "request_keys": dict(sorted(req_keys.items())),
        "keys": reply_types,
        "key_order": "recorded",
        "list_items": {k: (sorted(v)[0] if len(v) == 1 else "mixed") for k, v in sorted(items.items()) if v},
        "keys_not_always_present": sorted(k for k, c in present.items() if c < n),
        "codes": {c: sorted(v) for c, v in codes.items() if v},
        "samples": n,
    }


def from_capture(path: str) -> dict:
    reqs: dict[tuple[int, int], dict] = {}
    groups: dict[tuple[int, str], list] = defaultdict(list)
    for f in protocol.iter_pcap_frames(path):
        if not isinstance(f.data_area, dict):
            continue
        if f.is_request:
            reqs[(f.cmd_type, f.snno)] = f.data_area
        else:
            req = reqs.get((f.cmd_type - 1, f.snno))
            if req is None:
                continue
            cmd = f.cmd_type - 1
            groups[(cmd, exchange_kind(cmd, req))].append((req, f.data_area))
    cmds: dict[str, dict] = {}
    for (cmd, kind), samples in sorted(groups.items()):
        entry = summarise(samples)
        entry["recording"] = B30_RECORDING["id"]
        cmds.setdefault(str(cmd), {})[kind] = entry
    return cmds


def derive_b60(b30: dict) -> dict:
    cmds: dict[str, dict] = {}
    for cmd in sorted(B60_SAME + list(B60_ADDITIONS)):
        src = b30[str(cmd)]["read"]
        keys = dict(src["keys"])
        for k in B60_ADDITIONS.get(cmd, []):
            keys[k] = "number"   # appended: where they sit on the wire was not recorded
        cmds[str(cmd)] = {"read": {
            "request_keys": src["request_keys"],
            "keys": keys,
            "key_order": "derived",
            "list_items": src["list_items"],
            "keys_not_always_present": src["keys_not_always_present"],
            "codes": None,   # the 2026-11-26 record compared keys, not codes
            "samples": 1,
            "recording": B60_RECORDINGS[0]["id"],
            "derived_from": B30,
        }}
    cmds["1101"] = {"read": {
        "request_keys": {"minProtocolVer": "string", "opt": "number"},
        "keys": dict(sorted(B60_LOGIN.items())),
        "key_order": "sorted",   # the 2026-10-31 record lists the keys by kind, not wire order
        "list_items": {},
        "keys_not_always_present": [],
        "codes": {"opt": [0], "result": [0], "reason": [0]},
        "samples": 1,
        "recording": B60_RECORDINGS[1]["id"],
    }}
    return dict(sorted(cmds.items(), key=lambda kv: int(kv[0])))


def from_live_runs(paths: list[str]) -> tuple[dict, dict]:
    """B65D00: JSON written by the 2026-12-03 capture script ({login, cmds:{cmd:{req, reply|error}}})."""
    cmds: dict[str, dict] = {}
    failed: dict[str, str] = {}
    for i, path in enumerate(paths):
        run = json.loads(Path(path).read_text())
        if i == 0 and isinstance(run.get("login"), dict):
            e = summarise([({"opt": 0, "minProtocolVer": "V1.00.00"}, run["login"])])
            e["recording"] = B65_RECORDING["id"]
            cmds["1101"] = {"read": e}
        for cmd, v in run["cmds"].items():
            if "reply" in v and isinstance(v["reply"], dict):
                e = summarise([(v["req"], v["reply"])])
                e["recording"] = B65_RECORDING["id"]
                cmds[cmd] = {"read": e}
                failed.pop(cmd, None)
            elif cmd not in cmds:
                err = v.get("error", "")
                failed[cmd] = ("timed out" if "imed out" in err else
                               "not answered: session already closed" if "Broken pipe" in err else err)
    return dict(sorted(cmds.items(), key=lambda kv: int(kv[0]))), failed


def build(b30_path: str, b65_paths: list[str] | None = None) -> dict:
    b30 = from_capture(b30_path)
    b60 = derive_b60(b30)
    catalogued = sorted(catalog.CATALOG)

    def uncaptured(cmds, extra=None):
        out = {str(c): "no recording" for c in catalogued if str(c) not in cmds}
        out.update({str(k): v for k, v in (extra or {}).items()})
        return dict(sorted(out.items(), key=lambda kv: int(kv[0])))

    out = {
        "schema": 1,
        "about": ("Reply key sets per firmware and cmdType, from recordings of the reference "
                  "aGate. Key names and protocol codes only: no values, no serials. A cmdType "
                  "absent from 'cmds' is listed in 'uncaptured' and has no recorded key set. "
                  "One site; a key set is what that site returned, not a specification."),
        "key_kinds": ["number", "string", "bool", "list", "object", "null", "mixed"],
        "key_order": ("'recorded': keys in the order first seen on the wire; 'derived': the "
                      "source firmware's order with recorded additions appended; 'sorted': "
                      "the wire order was not recorded."),
        "list_items": "kind of the elements of each list key, where the list held any.",
        "firmware": {
            B30: {"recordings": [B30_RECORDING], "cmds": b30, "uncaptured": uncaptured(b30)},
            B60: {"recordings": B60_RECORDINGS, "cmds": b60,
                  "uncaptured": uncaptured(b60, B60_NOT_RECORDED),
                  "note": ("Derived: the B30D06 key set plus the additions recorded by the "
                           "2026-11-26 live comparison; 1101 recorded directly on 2026-10-31. "
                           "Write exchanges are not recorded on this firmware.")},
        },
    }
    if b65_paths:
        b65, failed = from_live_runs(b65_paths)
        why = {**{str(k): v for k, v in B65_EXCLUDED.items()},
               **{k: f"no reply on 2026-12-03: {v}" for k, v in failed.items()}}
        out["firmware"][B65] = {
            "recordings": [B65_RECORDING], "cmds": b65, "uncaptured": uncaptured(b65, why),
            "note": ("One sample per cmdType, reads only. On 2026-12-03 the first run lost the "
                     "aGate after 1205 timed out (cause not established); 1205 and 1211-1277 "
                     "were then skipped."),
        }
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--b30", required=True, help="the B30D06 capture (kept outside git)")
    ap.add_argument("--b65", nargs="*", default=[],
                    help="the 2026-12-03 B65D00 capture runs (JSON, kept outside git)")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args(argv)
    data = build(a.b30, a.b65)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(data, indent=1, sort_keys=False) + "\n")
    fw = data["firmware"]
    for name, f in fw.items():
        print(f"{name}: {len(f['cmds'])} cmdTypes recorded, {len(f['uncaptured'])} uncaptured")
    return 0


if __name__ == "__main__":
    sys.exit(main())
