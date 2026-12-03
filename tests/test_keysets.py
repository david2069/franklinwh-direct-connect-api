"""The published key-set file (data/keysets.json): well-formed, value-free, and true to its records."""
import json
import re
from pathlib import Path

import pytest

from franklinwh_direct_connect_api import catalog, keysets

DATA = keysets.load()
FW = DATA["firmware"]
B30, B60, B65 = "V12R02B30D06_260304", "V12R02B60D00_260924", "V12R02B65D00_261113"
RAW = (Path(keysets.__file__).parent / "data" / "keysets.json").read_text()


def entries():
    for fw, f in FW.items():
        for cmd, ex in f["cmds"].items():
            for kind, e in ex.items():
                yield fw, int(cmd), kind, e


def test_firmwares_and_schema():
    assert DATA["schema"] == 1
    assert set(keysets.firmwares()) == {B30, B60, B65}
    for f in FW.values():
        ids = {r["id"] for r in f["recordings"]}
        assert ids and all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", r["date"]) for r in f["recordings"])
        for e in (x for ex in f["cmds"].values() for x in ex.values()):
            assert e["recording"] in ids


@pytest.mark.parametrize("fw,cmd,kind,e", list(entries()))
def test_every_entry_is_value_free(fw, cmd, kind, e):
    assert cmd in catalog.CATALOG
    assert kind in ("read", "write")
    assert set(e["keys"].values()) <= set(DATA["key_kinds"])
    assert set(e["request_keys"].values()) <= set(DATA["key_kinds"])
    assert set(e["keys_not_always_present"]) <= set(e["keys"])
    if e["codes"] is not None:
        assert set(e["codes"]) <= {"opt", "result", "reason"}
        assert all(isinstance(v, int) for vs in e["codes"].values() for v in vs)


def test_recorded_and_uncaptured_cover_the_catalogue_once():
    for f in FW.values():
        recorded, missing = set(f["cmds"]), set(f["uncaptured"])
        assert not recorded & missing
        assert {str(c) for c in catalog.CATALOG} <= recorded | missing


def test_no_serials_addresses_or_values():
    assert not re.search(r"\b\d{8}[A-Z]\d{2}[A-Z]\d{8}\b", RAW)          # aGate serial shape
    assert not re.search(r"MOCK|MFHP|\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b", RAW)
    assert not re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", RAW)            # IPv4
    assert not re.search(r"V1[0-9]R\d\dB\d\dD\d\d_(?!260304|260924|261113)", RAW)  # only the two firmwares


# Counts stated in the live-read records the B60D00 sets are derived from.
@pytest.mark.parametrize("cmd,n", [(1301, 41), (1701, 23), (1901, 42), (1101, 27),
                                   (1111, 8), (1117, 23), (1409, 39), (1411, 21), (1829, 4)])
def test_b60_counts_match_the_records(cmd, n):
    assert len(keysets.reply_keys(B60, cmd)) == n


@pytest.mark.parametrize("cmd,n", [(1301, 39), (1701, 21), (1901, 34), (1101, 23)])
def test_b30_counts_match_the_capture(cmd, n):
    assert len(keysets.reply_keys(B30, cmd)) == n


def test_b60_v2l_keys_are_recorded():
    assert {"v2lModeEnable", "v2lRunState"} <= set(keysets.reply_keys(B60, 1301))
    assert "csipAuxFallbackExportLimit" in keysets.reply_keys(B60, 1701)
    assert "v2LModeEnable" in keysets.reply_keys(B60, 1901)
    assert "v2lModeEnable" not in keysets.reply_keys(B30, 1301)


def test_unrecorded_is_none_and_says_why():
    assert keysets.reply_keys(B60, 1113) is None
    assert "timed out" in FW[B60]["uncaptured"]["1113"]
    assert keysets.reply_keys("V99", 1301) is None


def test_derived_b60_entries_do_not_claim_codes():
    for cmd, ex in FW[B60]["cmds"].items():
        if ex["read"].get("derived_from"):
            assert ex["read"]["codes"] is None


def test_login_lists_and_scalars_b60():
    k = keysets.reply_keys(B60, 1101)
    assert sum(v == "list" for v in k.values()) == 13
    assert sum(v != "list" for v in k.values()) == 14


def test_file_is_stable_json():
    assert json.loads(RAW) == DATA


@pytest.mark.parametrize("fw,cmd,kind,e", list(entries()))
def test_order_and_list_items_are_declared(fw, cmd, kind, e):
    assert e["key_order"] in ("recorded", "derived", "sorted")
    assert set(e["list_items"]) <= {k for k, v in e["keys"].items() if v == "list"}
    assert set(e["list_items"].values()) <= set(DATA["key_kinds"])


def test_recorded_order_is_the_wire_order():
    # The capture's 1102 begins opt, result, reason, IBG_SN (first-seen order, not sorted).
    assert list(keysets.reply_keys(B30, 1101))[:4] == ["opt", "result", "reason", "IBG_SN"]
    assert FW[B30]["cmds"]["1101"]["read"]["list_items"]["FHP_SN"] == "string"


# B65D00: live capture 2026-12-03, one sample each, reads only.
@pytest.mark.parametrize("cmd,n", [(1301, 41), (1701, 23), (1901, 42), (1101, 27), (1723, 6)])
def test_b65_counts_match_the_capture(cmd, n):
    assert len(keysets.reply_keys(B65, cmd)) == n


def test_b65_records_what_failed_and_what_was_not_sent():
    unc = FW[B65]["uncaptured"]
    assert unc["1205"].startswith("no reply") and unc["1303"].startswith("no reply")
    assert unc["1721"] == "not sent: reboot" and unc["1727"].startswith("not sent")
    assert keysets.reply_keys(B65, 1205) is None
    assert all(e["read"]["key_order"] == "recorded" for e in FW[B65]["cmds"].values())
    assert "write" not in {k for e in FW[B65]["cmds"].values() for k in e}
