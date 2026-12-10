"""Firmware and model quirks record (#18)."""
from __future__ import annotations

import re
from pathlib import Path

from franklinwh_direct_connect_api import quirks

ROOT = Path(__file__).resolve().parents[1]
FW = re.compile(r"^V\d{2}R\d{2}B\d{2}D\d{2}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
PUBLIC_ISSUE = re.compile(r"^david2069/[\w.-]+#\d+$")


def _all_obs():
    for bid, b in quirks.load_firmware_quirks()["behaviours"].items():
        for o in b["observations"]:
            yield bid, o


# -- the file obeys its own rules -------------------------------------------------------
def test_every_behaviour_has_the_modbus_fields():
    values = quirks.load_firmware_quirks()["values"]
    for bid, b in quirks.load_firmware_quirks()["behaviours"].items():
        assert re.fullmatch(r"[a-z0-9_]+", bid), bid
        for key in ("point", "description", "our_assessment", "vendor_position",
                    "observations", "library_handling"):
            assert key in b, (bid, key)
        assert b["our_assessment"]["value"] in values["our_assessment"], bid
        assert b["our_assessment"]["basis"], bid
        assert b["observations"], bid
        assert "franklinwh-direct-connect-api" in b["library_handling"], bid


def test_every_observation_is_keyed_and_sourced():
    values = quirks.load_firmware_quirks()["values"]
    for bid, o in _all_obs():
        assert FW.match(o["firmware"]), (bid, o["firmware"])
        assert "agate_model" in o and "apower_model" in o, bid
        assert o["status"] in values["status"], bid
        assert isinstance(o["site_count"], int) and o["site_count"] >= 1, bid
        assert o["value"], bid
        if "date" in o:
            assert DATE.match(o["date"]), bid
        assert o["refs"], bid


def test_every_ref_is_public():
    """A public issue, or a file in this repo; never tests/results or a private path."""
    for bid, o in _all_obs():
        for ref in o["refs"]:
            if PUBLIC_ISSUE.match(ref):
                continue
            path = ref.split(" ", 1)[0]
            assert not path.startswith(("tests/results", "private")), (bid, ref)
            assert (ROOT / path).is_file(), (bid, ref)


# -- quirks_for ---------------------------------------------------------------------------
def test_known_firmware_returns_its_observations():
    q = quirks.quirks_for("V12R02B65D00")
    assert q["reply_snno_echo"][0]["status"] == "measured"
    assert "circuit_schedule_write_discarded" not in q          # a B30D06 observation


def test_an_ibg_ver_with_its_date_suffix_is_accepted():
    assert quirks.quirks_for("V12R02B65D00_261113") == quirks.quirks_for("V12R02B65D00")


def test_unknown_firmware_is_none_not_empty():
    assert quirks.quirks_for("V99R00B00D00") is None
    assert quirks.quirks_for("") is None
    assert quirks.quirks_for(None) is None


def test_an_unseen_agate_model_is_unknown():
    assert quirks.quirks_for("V12R02B65D00", agate_model="SyHdVersion 102")
    assert quirks.quirks_for("V12R02B65D00", agate_model="SyHdVersion 999") is None


def test_agate_model_key_from_a_login_reading():
    assert quirks.agate_model_key(102) == "SyHdVersion 102"
    assert quirks.agate_model_key(None) is None


def test_actionable_only_drops_unconfirmed_observations(monkeypatch):
    rec = {"behaviours": {
        "a": {"observations": [{"firmware": "V12R02B65D00", "status": "measured"}]},
        "b": {"observations": [{"firmware": "V12R02B65D00", "status": "reported"}]},
    }}
    monkeypatch.setattr(quirks, "_cache", rec)
    assert set(quirks.quirks_for("V12R02B65D00")) == {"a", "b"}
    assert set(quirks.quirks_for("V12R02B65D00", actionable_only=True)) == {"a"}


def test_only_reported_observations_still_mean_known_firmware(monkeypatch):
    rec = {"behaviours": {"b": {"observations": [{"firmware": "V12R02B65D00", "status": "reported"}]}}}
    monkeypatch.setattr(quirks, "_cache", rec)
    assert quirks.quirks_for("V12R02B65D00", actionable_only=True) == {}
