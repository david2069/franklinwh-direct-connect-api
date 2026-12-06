"""network.py and the ``network`` CLI (#78).

These run against this library's in-process ``Emulator``, with ``extra`` handlers serving
the reply shapes recorded on the reference aGate (V12R02B65D00, 2026-12-04): 1110
``wifi_Info``, 1112, 1114, 1118, 1120. They test this library's logic: ranking, the
preflight rule, refusals, verification, and keeping passwords out of all output. What
the handlers do after a write is a stand-in. It is not evidence of what the aGate does;
that is the G2 record on #78.
"""
from __future__ import annotations

import json

import pytest

from franklinwh_direct_connect_api import DirectConnectClient, cli, network as net
from franklinwh_direct_connect_api.emulator import Emulator

HOME, OTHER = "home_net", "other_net"
PW, AP_PW = "s3cret-home-pw", "AP-PASS-0000"


class Site:
    """Mutable state behind the handlers. Starts on 4G, as on 2026-12-03."""

    def __init__(self, net_type=4, wifi_ip="0.0.0.0", sw4g=1, rssi4g=20, switch_on_write=True):
        self.net_type, self.wifi_ip = net_type, wifi_ip
        self.sw4g, self.rssi4g, self.switch_on_write = sw4g, rssi4g, switch_on_write
        self.wifi = {"wifi_SSID": HOME, "wifi_Pw": PW, "ap_SSID": "AP_X", "ap_Pw": AP_PW,
                     "wifi_Safety": 1}
        self.writes: list[dict] = []
        self.scans = 0

    def handlers(self):
        env = {"opt": 0, "result": 0, "reason": 0}

        def h1109(req):
            self.scans += 1
            return {"result": 0, "reason": 0, "wifi_Info": [
                {"wifi_SSID": HOME, "wifi_RSSI": 64, "wifi_Safety": 1},
                {"wifi_SSID": "dup", "wifi_RSSI": 34, "wifi_Safety": 1},
                {"wifi_SSID": "dup", "wifi_RSSI": 46, "wifi_Safety": 1},
                {"wifi_SSID": OTHER, "wifi_RSSI": 57, "wifi_Safety": 1},
                {"wifi_SSID": "weak", "wifi_RSSI": 12, "wifi_Safety": 0}]}

        def h1111(req):
            if req.get("opt") == 1:
                self.writes.append(dict(req))
                self.wifi.update({k: req[k] for k in ("wifi_SSID", "wifi_Pw") if k in req})
                if self.switch_on_write:
                    self.net_type, self.wifi_ip = 3, "192.0.2.110"
                return {"opt": 1, "result": 0, "reason": 0, **self.wifi}
            return {**env, **self.wifi}

        def h1113(req):
            return {**env, "routerStatus": 0, "netStatus": 0, "awsStatus": 0,
                    "EthConnectRouterStatus": 0,
                    "wifiConnectRouterStatus": int(self.net_type == 3),
                    "4GConnectBSStatus": int(self.net_type == 4),
                    "WifiSignalStrength": 60, "4GSignalStrength": self.rssi4g,
                    "currentNetType": self.net_type}

        def h1117(req):
            return {**env, "currentNetType": self.net_type, "wifiDHCP": 1,
                    "wifiStaticIP": self.wifi_ip, "wifiDNS": "8.8.8.8", "wifiGateWay": "0.0.0.0",
                    "eth0StaticIP": "0.0.0.0", "eth1StaticIP": "0.0.0.0",
                    "operatorRSSI": self.rssi4g, "awsStatus": 1}

        def h1119(req):
            return {**env, "ethernet0NetSwitch": 1, "ethernet1NetSwitch": 1,
                    "wifiNetSwitch": 1, "4GNetSwitch": self.sw4g}
        return {1109: h1109, 1111: h1111, 1113: h1113, 1117: h1117, 1119: h1119}


@pytest.fixture
def site_emu():
    made = []

    def make(**kw):
        site = Site(**kw)
        emu = Emulator("127.0.0.1", 0, seed=1, extra=site.handlers()).start()
        made.append(emu)
        c = DirectConnectClient("127.0.0.1", emu.port, timeout=3.0, retries=0)
        c.login()
        return site, emu, c
    yield make
    for e in made:
        e.stop()


def test_status_on_4g(site_emu):
    site, _, c = site_emu()
    st = net.network_state(c)
    assert st["active"]["label"] == "4G Mobile" and st["active"]["key"] == "4g"
    assert st["available_transports"] == ["4g"]          # wifi has no address
    assert st["self_report"]["trusted"] is False
    assert st["self_report"]["aws_status_1113_raw"] == 0
    assert st["self_report"]["aws_status_1117_raw"] == 1


def test_status_on_wifi_has_both(site_emu):
    _, _, c = site_emu(net_type=3, wifi_ip="192.0.2.110")
    st = net.network_state(c)
    assert st["active"]["key"] == "wifi" and st["active"]["ip"] == "192.0.2.110"
    assert st["available_transports"] == ["wifi", "4g"]


def test_scan_ranks_and_collapses(site_emu):
    site, _, c = site_emu()
    r = net.scan_wifi(c)
    assert [n["ssid"] for n in r["networks"]] == [HOME, OTHER, "dup", "weak"]
    dup = next(n for n in r["networks"] if n["ssid"] == "dup")
    assert dup["signal_pct"] == 46 and dup["seen_count"] == 2
    assert not next(n for n in r["networks"] if n["ssid"] == "weak")["usable"]
    assert any("duplicate" in w for w in r["warnings"])
    assert any("conflict on 5 GHz" in w for w in r["warnings"])
    assert [n["ssid"] for n in net.scan_wifi(c, min_rssi=40)["networks"]] == [HOME, OTHER, "dup"]


@pytest.mark.parametrize("state,target,kw,passed,fallback", [
    ({"available_transports": ["4g"], "active": {"key": "4g"}}, "wifi", {}, True, "4g"),
    ({"available_transports": ["wifi"], "active": {"key": "wifi"}}, "wifi", {}, False, None),
    ({"available_transports": ["wifi"], "active": {"key": "wifi"}}, "wifi",
     {"allow_no_fallback": True}, True, None),
    ({"available_transports": ["wifi", "eth0"], "active": {"key": "wifi"}}, "wifi", {}, False, None),
    ({"available_transports": ["wifi", "eth0"], "active": {"key": "wifi"}}, "wifi",
     {"trust_ethernet": True}, True, "eth0"),
])
def test_preflight_rule(state, target, kw, passed, fallback):
    p = net.network_write_preflight(state, target, **kw)
    assert p["passed"] is passed and p["fallback"] == fallback


def test_preflight_signal_gate():
    st = {"available_transports": ["4g"], "active": {"key": "4g"}}
    scan = {"networks": [{"ssid": "weak", "signal_pct": 12}]}
    assert not net.network_write_preflight(st, "wifi", ssid="weak", scan=scan)["passed"]
    assert not net.network_write_preflight(st, "wifi", ssid="hidden", scan=scan)["passed"]
    assert net.network_write_preflight(st, "wifi", ssid="weak", scan=scan,
                                       allow_weak_signal=True)["passed"]


def test_use_stored_switches_from_4g_and_echoes_ap(site_emu):
    site, _, c = site_emu()
    r = net.switch_to_wifi(c, HOME, use_stored=True, poll_s=0.05, timeout_s=5)
    assert r["requested"]["password_source"] == "the aGate (stored)"
    assert r["write_ack"] == {"opt": 1, "result": 0, "reason": 0}
    assert r["verification"]["state"] == "connected"
    w = site.writes[0]
    assert set(w) == {"opt", "wifi_SSID", "wifi_Pw", "ap_SSID", "ap_Pw"}
    assert (w["wifi_SSID"], w["wifi_Pw"], w["ap_SSID"], w["ap_Pw"]) == (HOME, PW, "AP_X", AP_PW)
    assert PW not in json.dumps(r) and AP_PW not in json.dumps(r)


def test_use_stored_refuses_another_ssid(site_emu):
    site, _, c = site_emu()
    with pytest.raises(ValueError, match="only to the SSID"):
        net.switch_to_wifi(c, OTHER, use_stored=True)
    assert site.writes == []


def test_configure_needs_a_password(site_emu):
    site, _, c = site_emu()
    with pytest.raises(ValueError):
        net.switch_to_wifi(c, OTHER)
    assert site.writes == []


def test_no_fallback_refuses_and_sends_nothing(site_emu):
    site, _, c = site_emu(net_type=3, wifi_ip="192.0.2.110", sw4g=0)
    r = net.switch_to_wifi(c, HOME, use_stored=True)
    assert not r["preflight"]["passed"] and r["write_ack"] is None
    assert site.writes == []


def test_verify_times_out_when_nothing_changes(site_emu):
    site, _, c = site_emu(switch_on_write=False)
    r = net.switch_to_wifi(c, HOME, use_stored=True, poll_s=0.05, timeout_s=0.3)
    assert r["verification"]["state"] == "timeout"
    assert r["verification"]["last_known"]["type_id"] == 4
    assert len(site.writes) == 1                      # written once, not repeated


def test_cli_scan_status_and_set_wifi(site_emu, capsys, monkeypatch):
    site, emu, _ = site_emu()
    base = ["--host", "127.0.0.1", "--port", str(emu.port), "--retries", "0"]
    assert cli.main(base + ["network", "scan"]) == 0
    out = capsys.readouterr().out
    assert HOME in out and "conflict on 5 GHz" in out
    assert cli.main(base + ["network", "status"]) == 0
    out = capsys.readouterr().out
    assert "4G Mobile" in out
    assert "Wi-Fi write: 4g carries traffic if it fails" in out   # on 4G a Wi-Fi write is safe
    rc = cli.main(base + ["network", "set-wifi", "--ssid", HOME, "--use-stored", "--yes",
                          "--verify-timeout", "5"])
    out = capsys.readouterr()
    assert rc == 0 and "Connected" in out.out
    for secret in (PW, AP_PW):
        assert secret not in out.out and secret not in out.err


def test_cli_status_json_has_no_credentials(site_emu, capsys):
    site, emu, _ = site_emu()
    assert cli.main(["--host", "127.0.0.1", "--port", str(emu.port), "network", "status",
                     "--json"]) == 0
    body = capsys.readouterr().out
    assert json.loads(body)["active"]["key"] == "4g"
    assert PW not in body and AP_PW not in body and site.writes == []


def test_status_warns_only_when_nothing_but_wifi(site_emu, capsys):
    site, emu, _ = site_emu(net_type=3, wifi_ip="192.0.2.110", sw4g=0)
    assert cli.main(["--host", "127.0.0.1", "--port", str(emu.port), "network", "status"]) == 0
    out = capsys.readouterr().out
    assert "A Wi-Fi write could strand this gateway" in out


# -- a password that can never join is refused before anything is sent (#78) -----------
@pytest.mark.parametrize("pw", ["abcd", "1234567", "x" * 65, "g" * 64, "pässwörd1"])
def test_impossible_password_is_refused_and_nothing_sent(site_emu, pw):
    site, _, c = site_emu()
    with pytest.raises(ValueError):
        net.switch_to_wifi(c, OTHER, pw, poll_s=0.05, timeout_s=0.3)
    assert site.writes == []


@pytest.mark.parametrize("pw", ["12345678", "x" * 63, "a1" * 32])
def test_valid_length_password_is_sent(site_emu, pw):
    site, _, c = site_emu()
    net.switch_to_wifi(c, OTHER, pw, poll_s=0.05, timeout_s=0.3)
    assert len(site.writes) == 1


def test_empty_password_only_for_an_open_network():
    open_scan = {"networks": [{"ssid": "weak", "secured": False}]}
    net.check_wifi_password("", ssid="weak", scan=open_scan)          # open: allowed
    with pytest.raises(ValueError):
        net.check_wifi_password("", ssid=HOME, scan={"networks": [{"ssid": HOME,
                                                                    "secured": True}]})
    with pytest.raises(ValueError):
        net.check_wifi_password("", ssid=HOME)                         # unknown: refused


def test_cli_refuses_a_short_password_with_exit_2(site_emu, capsys, monkeypatch):
    site, emu, _ = site_emu()
    monkeypatch.setenv("FWH_WIFI_PASSWORD", "abcd")
    rc = cli.main(["--host", "127.0.0.1", "--port", str(emu.port), "--retries", "0",
                   "network", "set-wifi", "--ssid", OTHER, "--yes"])
    err = capsys.readouterr().err
    assert rc == 2 and "8 to 63" in err and "abcd" not in err
    assert site.writes == []
