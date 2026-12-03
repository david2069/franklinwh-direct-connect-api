"""The lite Emulator must not share identities with the FranklinWH Gateway Emulator (#66).

The Gateway Emulator builds its serials with the unmarked ``SyntheticSite`` scheme
(``MOCK``/``MFHP`` + 4-digit seed + hex), so that scheme is pinned byte for byte here.
This library's lite ``Emulator`` inserts ``L``. Because the official serial's fifth
character is always a digit, the two can never be equal.
"""
import json

import pytest

from franklinwh_direct_connect_api.emulator import Emulator
from franklinwh_direct_connect_api.synthetic import SyntheticSite

# Pre-#66 output for these seeds; the Gateway Emulator mirrors it (its gateway.py mock_serial).
UNMARKED = {
    0: ("MOCK0000FC9FB6494384", "MFHP0000932AF3BDA6FE"),
    7: ("MOCK00073B1612DD272D", "MFHP00071371C17149D4"),
    1234: ("MOCK1234123B7000BFE4", "MFHP12342530F72E2218"),
}


@pytest.mark.parametrize("seed", sorted(UNMARKED))
def test_default_scheme_is_unchanged(seed):
    s = SyntheticSite(seed)
    assert (s.serial, s.fhp_serial) == UNMARKED[seed]


@pytest.mark.parametrize("seed", sorted(UNMARKED))
def test_marker_changes_only_the_serials(seed):
    plain, lite = SyntheticSite(seed), SyntheticSite(seed, marker="L")
    assert lite.serial.startswith("MOCKL") and lite.fhp_serial.startswith("MFHPL")
    assert len(lite.serial) == len(lite.fhp_serial) == 20
    assert lite.serial != plain.serial and lite.fhp_serial != plain.fhp_serial
    # Same RNG draws, so the modelled site is the same site.
    assert (lite.solar_peak_kw, lite.home_base_w, lite.tz_offset_hours) == \
           (plain.solar_peak_kw, plain.home_base_w, plain.tz_offset_hours)


def test_lite_serials_never_equal_unmarked_ones():
    official = {SyntheticSite(s).serial for s in range(300)}
    official |= {SyntheticSite(s).fhp_serial for s in range(300)}
    lite = {SyntheticSite(s, marker="L").serial for s in range(300)}
    lite |= {SyntheticSite(s, marker="L").fhp_serial for s in range(300)}
    assert not official & lite
    assert all(x[4].isdigit() for x in official) and all(x[4] == "L" for x in lite)


@pytest.mark.parametrize("bad", ["7", "L-", "LITE5", "ü"])
def test_bad_marker_is_refused(bad):
    with pytest.raises(ValueError):
        SyntheticSite(1, marker=bad)


def test_explicit_serial_still_wins():
    assert SyntheticSite(1, serial="CUSTOM123", marker="L").serial == "CUSTOM123"


def test_emulator_uses_the_lite_marker():
    emu = Emulator("127.0.0.1", 0, seed=7)
    assert emu.equip_no.startswith("MOCKL")
    assert emu.site.fhp_serial.startswith("MFHPL")
    assert emu.equip_no != UNMARKED[7][0]


def test_lite_identity_on_the_wire(capsys):
    """A client logging in to the lite emulator sees MOCKL/MFHPL serials."""
    from franklinwh_direct_connect_api import cli

    emu = Emulator("127.0.0.1", 0, seed=7, units=2).start()
    try:
        rc = cli.main(["--host", "127.0.0.1", "--port", str(emu.port), "firmware", "--json"])
        body = json.loads(capsys.readouterr().out)
    finally:
        emu.stop()
    assert rc == 0
    assert body["IBG_SN"].startswith("MOCKL")
    assert len(body["FHP_SN"]) == 2
    assert all(sn.startswith("MFHPL") for sn in body["FHP_SN"])
