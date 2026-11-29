"""Dynamic per-seed emulator / SyntheticSite tests (in-process, no hardware)."""

from __future__ import annotations

import pytest

from franklinwh_direct_connect_api.client import DirectConnectClient
from franklinwh_direct_connect_api.emulator import Emulator
from franklinwh_direct_connect_api.synthetic import MODE_IDS, SyntheticSite


def _ts_for_local_hour(site: SyntheticSite, hour: float, day: int = 20) -> float:
    """A unix ts whose *local* hour for ``site`` equals ``hour``."""
    base = day * 86400.0
    return base + hour * 3600.0 - site.tz_offset_hours * 3600.0


# -- SyntheticSite: identity -------------------------------------------------
def test_distinct_seeds_have_distinct_serials():
    a, b = SyntheticSite(1), SyntheticSite(2)
    assert a.serial != b.serial
    assert a.serial.startswith("MOCK") and b.serial.startswith("MOCK")
    assert len(a.serial) == 20 and len(b.serial) == 20


def test_serial_override_and_determinism():
    assert SyntheticSite(1).serial == SyntheticSite(1).serial      # deterministic
    assert SyntheticSite(5, serial="CUSTOM123").serial == "CUSTOM123"


# -- SyntheticSite: day/night divergence -------------------------------------
def test_noon_vs_midnight_snapshot():
    site = SyntheticSite(1)
    noon = site.snapshot(_ts_for_local_hour(site, 12.0))
    midnight = site.snapshot(_ts_for_local_hour(site, 0.0))

    # Noon: sun producing, Self-Consumption mode.
    assert noon["p_sun"] > 0
    assert noon["name"] == "Self-Consumption"
    assert noon["mode"] == MODE_IDS["Self-Consumption"]

    # Midnight: no sun, Emergency Backup mode.
    assert midnight["p_sun"] == pytest.approx(0.0, abs=1.0)
    assert midnight["name"] == "Emergency Backup"

    assert noon["soc"] != midnight["soc"]


def test_energy_balance_and_run_status():
    site = SyntheticSite(3)
    for hour in (0, 5, 8, 12, 15, 18, 21, 23):
        s = site.snapshot(_ts_for_local_hour(site, float(hour)))
        # Ranges.
        assert 5.0 <= s["soc"] <= 98.0
        assert s["p_load"] >= 0.0
        assert s["p_sun"] >= 0.0
        assert s["p_gen"] == 0.0
        # Exact energy balance: load = sun + grid + battery + gen.
        assert s["p_load"] == pytest.approx(
            s["p_sun"] + s["p_uti"] + s["p_fhp"] + s["p_gen"], abs=0.5
        )
        # run_status matches the sign of p_fhp (charging<0 / discharging>0).
        if s["run_status"] == 1:
            assert s["p_fhp"] < 0
        elif s["run_status"] == 2:
            assert s["p_fhp"] > 0


def test_mode_list_and_manifest_shape():
    site = SyntheticSite(1)
    ml = site.mode_list(_ts_for_local_hour(site, 12.0))
    assert ml["current_id"] == MODE_IDS["Self-Consumption"]
    names = {e["name"] for e in ml["list"]}
    assert names == {"Self-Consumption", "Time-of-Use", "Emergency Backup"}
    for e in ml["list"]:
        assert {"id", "name", "reserved_soc", "scheduling_type", "electricity_type"} <= set(e)

    manifest = site.login_manifest()
    assert manifest["IBG_SN"] == site.serial
    # One unit by default, and the serial is the SAME one device_check names for
    # unit 1 — the two cmdTypes used to disagree (DEF-EMULATOR-1102-FHPNUM-HARDCODED).
    assert manifest["FHP_NUM"] == 1
    assert manifest["FHP_SN"] == [site.apower_serial(1)]
    assert "protocolVer" in manifest


def test_login_manifest_scales_with_unit_count():
    """1102 FHP_NUM/FHP_SN follow the aPower count and agree with 1106's roster.

    The manifest hardcoded one unit, so a 3-aPower mock reported devNum=3 on 1106
    and FHP_NUM=1 here. Shape caveat: whether the REAL 1102 sends FHP_SN as a list
    is unverified (no 1102 capture exists here) — this pins mock self-consistency.
    """
    site = SyntheticSite(7)
    manifest = site.login_manifest(3)
    assert manifest["FHP_NUM"] == 3
    assert len(manifest["FHP_SN"]) == 3
    assert len(set(manifest["FHP_SN"])) == 3           # distinct units

    roster = [u["devSN"] for u in site.device_check(3)["devMap"]]
    assert manifest["FHP_SN"] == roster                # 1102 and 1106 name the same units

    # Degenerate inputs stay a one-unit site rather than producing an empty roster.
    for bad in (0, -1):
        assert site.login_manifest(bad)["FHP_NUM"] == 1
        assert len(site.login_manifest(bad)["FHP_SN"]) == 1


# -- Emulator wired to a SyntheticSite ---------------------------------------
@pytest.fixture
def dyn_emulator():
    emu = Emulator("127.0.0.1", 0, seed=1).start()
    yield emu
    emu.stop()


def test_emulator_dynamic_serves_client(dyn_emulator):
    assert dyn_emulator.site is not None
    with DirectConnectClient("127.0.0.1", dyn_emulator.port, timeout=3.0) as c:
        manifest = c.login()
        assert manifest["IBG_SN"] == dyn_emulator.site.serial
        flow = c.power_flow()
        for k in ("soc", "p_sun", "p_fhp", "p_uti", "p_load", "run_status", "mode", "name"):
            assert k in flow
        ml = c.mode_list()
        assert "current_id" in ml
        assert len(ml["list"]) == 3


def test_static_emulator_keeps_canned_path():
    # No seed + dynamic default: a bundled pcap is present, so the canned path is used
    # and the default serial is preserved (regression guard for existing tests).
    from franklinwh_direct_connect_api.emulator import DEFAULT_EQUIP
    emu = Emulator("127.0.0.1", 0)
    if emu.canned:                      # only meaningful when the fixture pcap exists
        assert emu.site is None
        assert emu.equip_no == DEFAULT_EQUIP


def test_emulator_multi_apower():
    """`--units N` presents N distinct aPowers: device_check reports devNum=N with
    N serials, and each unit's cells/states differ (SoC stepped, DCDC follows state)."""
    import time
    from franklinwh_direct_connect_api import emulator
    from franklinwh_direct_connect_api.client import DirectConnectClient
    emu = emulator.Emulator("127.0.0.1", 19071, seed=7, units=3).start()
    try:
        with DirectConnectClient("127.0.0.1", 19071) as c:
            c.login()
            dc = c.device_check()
            assert dc["devNum"] == 3
            serials = [u["devSN"] for u in dc["devMap"]]
            assert len(set(serials)) == 3                 # distinct serials
            # The login manifest agrees with the roster over the wire, not just
            # in-process: FHP_NUM is the unit count and FHP_SN names the same units.
            manifest = c.login()
            assert manifest["FHP_NUM"] == 3
            assert manifest["FHP_SN"] == serials
            socs = [c.battery_cells(i)["batSoc"] for i in (1, 2, 3)]
            assert socs[0] > socs[1] > socs[2]            # perturbed per unit
            # DCDCStatus is a valid decoded state (our verified 4/6/7 map)
            assert c.power_electronics(1)["DCDCStatus"] in (4, 6, 7)
    finally:
        emu.stop()


# -- NEW: energy history (1303/1304) -----------------------------------------
def test_energy_history_shape_totals_and_tiers():
    from franklinwh_direct_connect_api import catalog
    site = SyntheticSite(3)
    now = 20 * 86400.0
    import datetime
    day = datetime.date.fromtimestamp(now).isoformat()
    eh = site.energy_history(day, now=now)

    assert eh["sno"] > 0 and eh["pointId"] == 96 and eh["pointMax"] == 96
    for key in ("rec_time", "p_uti", "p_gen", "p_fhp", "p_load"):
        assert len(eh[key]) == 96, key
    assert eh["rec_time"][0] == "00:15" and eh["rec_time"][-1] == "24:00"
    assert eh["kwh_sun"] > 0 and eh["kwh_load"] > 0
    # each channel's four tier values sum to its daily total (allow rounding)
    for ci, ch in enumerate(catalog.ENERGY_CHANNELS):
        tier_sum = sum(eh[t][ci] for t in catalog.TIERS)
        assert abs(tier_sum - eh[ch]) < 0.05, ch
    assert all(v == 0 for v in eh["sharp"])          # sharp is deprecated -> zero


def test_energy_history_outside_retention_is_empty():
    site = SyntheticSite(1)
    now = 200 * 86400.0
    assert site.energy_history("1970-01-01", now=now)["sno"] == 0     # too old
    import datetime
    future = (datetime.date.fromtimestamp(now) + datetime.timedelta(days=3)).isoformat()
    assert site.energy_history(future, now=now)["sno"] == 0            # future
    assert site.energy_history("not-a-date", now=now)["rec_time"] == []


# -- NEW: smart circuits (1409/1410) + write round-trip ----------------------
def test_smart_circuits_read_and_write_roundtrip():
    site = SyntheticSite(1)
    sc = site.smart_circuits()
    assert sc["Sw1Name"] and "Sw1Mode" in sc and "SwMerge" in sc
    assert sc["Sw1Mode"] == 1                                          # default on
    site.apply_smart_circuit_write({"opt": 1, "Sw1Mode": 0, "Sw1ProLoad": 1})
    assert site.smart_circuits()["Sw1Mode"] == 0                       # persisted


# -- NEW: mode set (1727) overrides the time-of-day schedule -----------------
def test_mode_write_overrides_schedule():
    site = SyntheticSite(1)
    site.set_mode_write({"opt": 3, "current_id": MODE_IDS["Emergency Backup"]})
    snap = site.snapshot(_ts_for_local_hour(site, 12.0))              # noon -> normally SC
    assert snap["name"] == "Emergency Backup"
    assert site.mode_config(0.0)["name"] == "Emergency Backup"


# -- NEW: full end-to-end write round-trip through the client ----------------
def test_emulator_write_roundtrip_e2e():
    emu = Emulator(host="127.0.0.1", port=0, seed=7)
    emu.start()
    try:
        with DirectConnectClient("127.0.0.1", emu.port, timeout=3.0) as c:
            c.login()
            assert len(c.smart_circuits()) and c.smart_circuits()["Sw2Name"]
            # toggle a circuit off — set_smart_circuit self-verifies via read-back
            res = c.set_smart_circuit(2, on=False)
            assert res["ok"] is True and res["confirmed"] is True
            assert c.smart_circuits()["Sw2Mode"] == 0
            # energy history for today returns a populated day
            eh = c.energy_history()
            assert len(eh["rec_time"]) == 96 and eh["kwh_load"] > 0
    finally:
        emu.stop()


# -- NEW: the site clock (1201/1202) -----------------------------------------
def test_time_location_is_a_live_clock_not_a_fixed_date():
    """A consumer derives the site's UTC offset from `time` minus UTC now.

    The canned fallback answered with the capture's date, which makes that subtraction
    hundreds of days — not an offset. This must track real time.
    """
    import datetime as dt

    site = SyntheticSite(1, tz_offset_hours=10)
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    tl = site.time_location(now)
    local = dt.datetime.strptime(tl["time"], "%Y-%m-%d %H:%M:%S")
    utc_now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    derived_minutes = round((local - utc_now).total_seconds() / 60)
    assert abs(derived_minutes - 600) <= 1          # UTC+10, to the minute
    assert tl["timezone"] == 10
    assert tl["timezoneStr"] == ""                  # hardware reports an offset, not a name


def test_time_location_follows_the_requested_timezone():
    import datetime as dt

    now = dt.datetime.now(dt.timezone.utc).timestamp()
    a = SyntheticSite(1, tz_offset_hours=-5).time_location(now)["time"]
    b = SyntheticSite(1, tz_offset_hours=10).time_location(now)["time"]
    ta = dt.datetime.strptime(a, "%Y-%m-%d %H:%M:%S")
    tb = dt.datetime.strptime(b, "%Y-%m-%d %H:%M:%S")
    assert round((tb - ta).total_seconds() / 3600) == 15


# -- NEW: one site, one timezone ---------------------------------------------
def test_explicit_timezone_overrides_the_seeded_one():
    # Several mocks modelling ONE site must agree on the hour; the seeded offset is
    # per-seed and would scatter them across the globe.
    sites = [SyntheticSite(s, tz_offset_hours=10) for s in (1, 2, 3)]
    assert {s.tz_offset_hours for s in sites} == {10}
    assert len({s.serial for s in sites}) == 3        # still distinct devices
    # Without it they diverge — that is the behaviour being overridden, not a coincidence.
    assert len({SyntheticSite(s).tz_offset_hours for s in (1, 2, 3)}) > 1


# -- NEW: install profile (1701/1702) ----------------------------------------
def test_install_profile_shape_and_honest_zero_fields():
    p = SyntheticSite(1).install_profile()
    assert p["result"] == 0
    for k in ("electricSupply", "airSwitchCur", "gridExportEnable", "isPcsDischgEn",
              "isThreePhaseInstall", "gridSoftLimit", "gridHardLimit", "kwRatePower"):
        assert k in p
    # -1 is the device's "unlimited"; inventing a number here would read as a real limit.
    assert p["gridSoftLimit"] == -1 and p["gridHardLimit"] == -1 and p["kwRatePower"] == -1
    # Mirrors the reference aGate: these read 0 on real firmware (catalog 1701), so the
    # mock must not teach a consumer to trust them.
    assert p["fhpRatePower"] == 0 and p["genRatePower"] == 0


def test_emulator_serves_time_and_install_profile_over_the_wire():
    emu = Emulator(host="127.0.0.1", port=0, seed=11, tz_offset_hours=10)
    emu.start()
    try:
        with DirectConnectClient("127.0.0.1", emu.port, timeout=3.0) as c:
            c.login()
            tl = c.time_location()
            assert tl.get("time") and tl.get("timezone") == 10
            prof = c.install_profile()
            assert prof.get("airSwitchCur") and prof.get("gridSoftLimit") == -1
    finally:
        emu.stop()


def test_half_hour_zone_is_expressible():
    """Australia/Adelaide is UTC+9:30. The device's integer `timezone` field cannot say
    that, so the exact offset must survive in `time` — the field consumers derive from."""
    import datetime as dt

    site = SyntheticSite(1, tz_offset_hours=9.5)
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    tl = site.time_location(now)
    local = dt.datetime.strptime(tl["time"], "%Y-%m-%d %H:%M:%S")
    utc_now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    assert abs(round((local - utc_now).total_seconds() / 60) - 570) <= 1
    assert tl["timezone"] == 10            # rounded, as the integer field forces


def test_ibg_run_status_carries_the_grid_measurements():
    """A consumer's grid view reads voltage/frequency from 1708 — 1701's rated* fields are
    region enum codes, not volts and hertz."""
    site = SyntheticSite(1, tz_offset_hours=10)
    r = site.ibg_run_status(_ts_for_local_hour(site, 12.0))
    # Mixed units, as on the device: the line voltage is in TENTHS, the legs are not.
    assert r["gridLineVol"] == pytest.approx((r["gridVol1"] + r["gridVol2"]) * 10, abs=1)
    assert 2300 <= r["gridLineVol"] <= 2500                        # ~230–250 V service
    assert 59 <= r["gridFreq"] <= 61                               # hertz, not hundredths
    assert r["dspSettingFreq"] == 60                               # configured nominal


# -- the reserved-port rule --------------------------------------------------
def test_emulator_refuses_the_reserved_port():
    """TCP 9000 is a reserved port and not available to this emulator.

    Owner's rule, 2026-10-31: 9000 belongs to a real aGate and to the FranklinWH
    Gateway Emulator, which is the official and deliberately TRANSPARENT emulator.
    This library's mock must stay distinguishable from a gateway. A mock left on
    9000 was found by `scan 127.0.0.1` and reported `9000/sendMqtt CONFIRMED
    (IBG_SN=MOCK...)`, which makes every discovery result untrustworthy.

    A hard refusal, not a warning: a warning is missed, and the damage (a capture
    or a bug report naming a mock as a gateway) is unrecoverable afterwards.
    """
    from franklinwh_direct_connect_api.emulator import Emulator

    with pytest.raises(ValueError, match="reserved port"):
        Emulator("127.0.0.1", 9000)


def test_emulator_default_port_is_not_the_reserved_one():
    from franklinwh_direct_connect_api.emulator import Emulator

    assert Emulator.RESERVED_PORT == 9000
    assert Emulator.DEFAULT_PORT != Emulator.RESERVED_PORT
    assert Emulator().port == Emulator.DEFAULT_PORT     # constructed, not started


def test_ephemeral_and_other_ports_still_work():
    """Only 9000 is refused. Port 0 (ephemeral) is what the whole suite uses."""
    from franklinwh_direct_connect_api.emulator import Emulator

    for port in (0, 9001, 19000, 65000):
        assert Emulator("127.0.0.1", port).port == port


def test_the_cli_rejects_the_reserved_port_at_parse_time(capsys):
    """A user who typed --port 9000 needs the reason, and no socket must be bound.

    Deliberately asserted at PARSE time rather than by calling through to the
    server. An earlier version of this test invoked the emulate command directly:
    with the refusal removed it did not fail, it HUNG -- the command started a real
    listener on 9000 and blocked the whole suite. A regression must fail fast, not
    hang, and it must never reach the point of binding the reserved port.
    """
    from franklinwh_direct_connect_api import cli

    with pytest.raises(SystemExit) as exc:
        cli.build_parser().parse_args(["emulate", "--port", "9000"])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "reserved port" in err and "9000" in err
    assert "Traceback" not in err


def test_the_cli_still_accepts_other_ports():
    from franklinwh_direct_connect_api import cli

    args = cli.build_parser().parse_args(["emulate", "--port", "19001"])
    assert args.port == 19001
