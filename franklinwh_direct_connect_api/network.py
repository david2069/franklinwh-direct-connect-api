"""Network state, Wi-Fi scan, and putting the aGate back on Wi-Fi, over Direct Connect.

This mirrors the franklinwh-cloud ``network`` command (read at ``origin/main`` ``2d0f68a``:
``franklinwh_cloud/cli_commands/network.py``, ``mixins/network.py``, ``mixins/devices.py``)
so the two behave the same. Each cloud cmdType has a Direct Connect counterpart, with the
same field names wherever both are recorded:

=====================  ===========  ===============
                       cloud        Direct Connect
=====================  ===========  ===============
interfaces             317          1117
connectivity           339          1113
interface switches     341          1119
Wi-Fi scan             335          1109
Wi-Fi config (r/w)     337          1111
=====================  ===========  ===============

What is recorded on Direct Connect (reference aGate, V12R02B65D00, 2026-12-04, issue #78):

* 1109 ``{"wifi_ScanTime": 0}`` (the app's request in the 2026-06-19 capture) answered
  ``result 0`` with ``wifi_Info`` [{wifi_SSID, wifi_RSSI, wifi_Safety}] after 12.1 s and 15.1 s.
* 1111 ``{"opt": 1, wifi_SSID, wifi_Pw, ap_SSID, ap_Pw}`` with the stored values unchanged
  was accepted (``result 0``) and the link stayed up. This is the app's **Confirm** action
  (the owner, 2026-12-04). A write to a *different* SSID, and a switch from 4G back to
  Wi-Fi, have **not** been run over Direct Connect yet.
* Over the **cloud**, the same stored-credentials write (337, via franklinwh-cloud
  ``set-wifi --use-stored``, no password entered) moved this aGate from 4G (00:41 AEDT) to
  Wi-Fi (seen at 00:45 AEDT) on 2026-12-04 (the owner's run). The owner has also used the
  app's Confirm over Direct Connect to reconnect Wi-Fi without selecting a network.
* ``currentNetType`` 3 was read with Wi-Fi carrying traffic; 4 with 4G carrying it
  (owner's 1113 read, 2026-12-03). The labels for 1 and 2 (Ethernet) are franklinwh-cloud's.

Transports, per FranklinWH "4G Data Plan Operating Manual" Version 1.1.01, issued 2023-03-22
(aGate X Communications Methods; pages supplied by the owner, 2026-12-04): Ethernet is
Method 1 (recommended; the household cable goes to the EMS module's **Eth2** port), Wi-Fi
Method 2 (the manual says 2.4 GHz only; see BAND_WARNING for the conflict), 4G Method 3 ("recommended only as backup"; a SIM is factory-fitted
and needs a data plan). The owner, 2026-12-04: 4G is always the fallback unless it is the
only connection to the FranklinWH cloud. Which of the 1117 ``eth0``/``eth1`` keys is the
manual's Eth2 is not established.

Credentials: 1111 returns the stored Wi-Fi and AP passwords in plain text. Nothing here
prints or returns them; ``wirelog`` already redacts them on the wire log.
"""
from __future__ import annotations

import time
from typing import Any

#: currentNetType -> (key, label). 3 and 4 read on this aGate (see the module docstring);
#: 1 and 2 as franklinwh-cloud labels them.
NETWORK_TYPES: dict[int, tuple[str, str]] = {
    1: ("eth0", "Ethernet 0"),
    2: ("eth1", "Ethernet 1"),
    3: ("wifi", "WiFi"),
    4: ("4g", "4G Mobile"),
}
#: 1119 switch key per interface id (key names as read on V12R02B65D00, 2026-12-04).
SWITCH_KEYS = {1: "ethernet0NetSwitch", 2: "ethernet1NetSwitch", 3: "wifiNetSwitch",
               4: "4GNetSwitch"}
#: 1117 address key per interface id.
ADDRESS_KEYS = {1: "eth0StaticIP", 2: "eth1StaticIP", 3: "wifiStaticIP"}
#: 1113 link key per interface id. One Ethernet flag covers both ports.
LINK_KEYS = {1: "EthConnectRouterStatus", 2: "EthConnectRouterStatus",
             3: "wifiConnectRouterStatus", 4: "4GConnectBSStatus"}
UNASSIGNED_IPS = (None, "", "0.0.0.0")
#: As franklinwh-cloud: an Ethernet port not carrying traffic is not proven to reach the
#: cloud, because one aGate port is reserved for FranklinWH-internal use.
UNVERIFIED_FALLBACK_KEYS = ("eth0", "eth1")
#: franklinwh-cloud's default target-signal floor (DEFAULT_MIN_RSSI).
DEFAULT_MIN_RSSI = 30
#: Wi-Fi band: FranklinWH's own documents CONFLICT, and nothing has been measured here.
#: * 2.4 GHz only: "4G Data Plan Operating Manual" Version 1.1.01, issued 2023-03-22, Method 2
#:   ("aGate X supports only 2.4Ghz Wifi connectivity"); the AU support FAQ "What if the app's
#:   main page shows no grid connection?" ("the aGate X does not support 5GHz
#:   communications"); the System Installation Guide p.59, as cited by franklinwh-cloud.
#: * 2.4 GHz and 5 GHz: AU support "Connecting your FranklinWH system to the internet",
#:   Wifi Connection, "Supported Standards: 2.4GHz, 5GHz"; "Not Supported: Captive portals,
#:   Enterprise security" (no revision shown; supplied by the owner, 2026-12-04, who reports
#:   it is FranklinWH's latest website update, i.e. newer than the 2023 manual). The AU FAQ
#:   above, on the same site, still says no 5 GHz.
#: No join to a 5 GHz network has been recorded on this aGate.
BAND_WARNING = ("FranklinWH documents conflict on 5 GHz: the 4G Data Plan Operating Manual "
                "v1.1.01 (2023-03-22) says 2.4 GHz only; the newer support page 'Connecting "
                "your FranklinWH system to the internet' lists 2.4 GHz and 5 GHz. The scan reports "
                "no band. Captive portals and enterprise security are not supported (same "
                "support page).")


def redact(ssid: str | None) -> str:
    """An SSID for a log or error, not in full (franklinwh-cloud ``_redact``)."""
    if not ssid:
        return "<empty>"
    return f"{ssid[:2]}***" if len(ssid) > 2 else "***"


# -- state ---------------------------------------------------------------------
def network_state(client) -> dict[str, Any]:
    """What the aGate is connected on, from 1113, 1117 and 1119. No credentials are read.

    ``available_transports`` is what *could* carry traffic, judged as franklinwh-cloud
    judges it: 4G needs its switch on and a signal reading (``operatorRSSI``; the cloud
    also checks SIM status, which Direct Connect does not expose to this library); Wi-Fi and
    Ethernet need their switch on, a link flag, and an address. ``linked_transports`` is
    what is linked now. The aGate's own AWS/internet flags are passed through as raw
    self-report and are not used to decide anything: on 2026-12-03 its two ``awsStatus``
    values (1113 and 1117) disagreed on this aGate.
    """
    conn = client.connectivity()
    ifs = client.network_interfaces()
    sw = client.network_switches()
    active_id = conn.get("currentNetType", ifs.get("currentNetType"))

    interfaces = []
    for iid, (key, label) in NETWORK_TYPES.items():
        ip = ifs.get(ADDRESS_KEYS[iid]) if iid in ADDRESS_KEYS else None
        has_addr = ip not in UNASSIGNED_IPS
        link = conn.get(LINK_KEYS[iid]) == 1
        enabled = sw.get(SWITCH_KEYS[iid]) == 1
        entry: dict[str, Any] = {
            "id": iid, "key": key, "label": label, "enabled": enabled, "link": link,
            "ip": ip if has_addr else None, "is_active": iid == active_id,
        }
        if iid in (1, 2):
            entry["link_shared"] = True
        if iid == 3:
            entry["signal_pct"] = conn.get("WifiSignalStrength")
            entry["dhcp"] = ifs.get("wifiDHCP")
        if iid == 4:
            entry["signal_raw"] = ifs.get("operatorRSSI", conn.get("4GSignalStrength"))
            capable = bool(entry["signal_raw"])
        else:
            capable = link and has_addr
        entry["available"] = enabled and capable
        interfaces.append(entry)

    by_id = {i["id"]: i for i in interfaces}
    active = by_id.get(active_id)
    key, label = NETWORK_TYPES.get(active_id, (None, f"Unknown ({active_id})"))
    return {
        "active": {
            "id": active_id, "key": key, "label": label,
            "ip": active["ip"] if active else None,
            "gateway": ifs.get("wifiGateWay") if key == "wifi" else
                       ifs.get(f"{key}GateWay") if key in ("eth0", "eth1") else None,
            "dns": ifs.get("wifiDNS") if key == "wifi" else
                   ifs.get(f"{key}DNS") if key in ("eth0", "eth1") else None,
            "selection": "device-managed",
        },
        "interfaces": interfaces,
        "self_report": {
            "aws_status_1113_raw": conn.get("awsStatus"),
            "aws_status_1117_raw": ifs.get("awsStatus"),
            "net_status_raw": conn.get("netStatus"),
            "router_status_raw": conn.get("routerStatus"),
            "trusted": False,
        },
        "linked_transports": [i["key"] for i in interfaces if i["enabled"] and i["link"]],
        "available_transports": [i["key"] for i in interfaces if i["available"]],
        "source": {"cmds": [1113, 1117, 1119]},
    }


# -- scan ----------------------------------------------------------------------
def scan_wifi(client, *, scan_time: int = 0, min_rssi: int = 0, dedupe: bool = True,
              usable_rssi: int = DEFAULT_MIN_RSSI) -> dict[str, Any]:
    """One 1109 scan, ranked by signal, repeated SSIDs collapsed to the strongest.

    ``scan_time`` 0 is what the app sent over Direct Connect (2026-06-19 capture).
    ``wifi_RSSI`` is a percentage, not dBm (franklinwh-cloud, 169 samples). The scan
    takes 12-15 s on this aGate; give the client a timeout above that.
    """
    t0 = time.monotonic()
    reply = client.call(1109, {"wifi_ScanTime": int(scan_time)})
    elapsed = round(time.monotonic() - t0, 1)
    warnings = [BAND_WARNING]
    raw = reply.get("wifi_Info") if isinstance(reply.get("wifi_Info"), list) else []
    if reply.get("result") != 0:
        warnings.insert(0, f"Scan reply was result={reply.get('result')} "
                           f"reason={reply.get('reason')}, not a completed scan.")
    best: dict[str, dict] = {}
    rows: list[dict] = []
    for e in raw:
        if not isinstance(e, dict) or e.get("wifi_SSID") is None:
            continue
        ssid, pct = e["wifi_SSID"], int(e.get("wifi_RSSI") or 0)
        row = {"ssid": ssid, "signal_pct": pct, "secured": e.get("wifi_Safety") == 1,
               "seen_count": 1}
        if not dedupe:
            rows.append(row)
            continue
        if ssid in best:
            best[ssid]["seen_count"] += 1
            if pct > best[ssid]["signal_pct"]:
                best[ssid].update(signal_pct=pct, secured=row["secured"])
        else:
            best[ssid] = row
    nets = rows if not dedupe else list(best.values())
    dupes = sum(n["seen_count"] - 1 for n in nets)
    if dupes:
        warnings.append(f"{dupes} duplicate SSID entr{'y' if dupes == 1 else 'ies'} collapsed")
    nets = [dict(n, usable=n["signal_pct"] >= usable_rssi) for n in nets
            if n["signal_pct"] >= min_rssi]
    nets.sort(key=lambda n: -n["signal_pct"])
    return {"scan_seconds": elapsed, "networks": nets, "warnings": warnings,
            "result": reply.get("result"), "reason": reply.get("reason")}


# -- preflight -----------------------------------------------------------------
def network_write_preflight(state: dict, target: str, *, ssid: str | None = None,
                            scan: dict | None = None, min_rssi: int = DEFAULT_MIN_RSSI,
                            allow_no_fallback: bool = False, allow_weak_signal: bool = False,
                            trust_ethernet: bool = False) -> dict[str, Any]:
    """Is a network write safe to send? A pure function, ported from franklinwh-cloud
    ``network_write_preflight`` with the same rule and defaults.

    The rule: a transport other than the one being written must be available to take
    over. The set is relative to the write *target*, not the active transport, and keyed
    on ``available_transports``.
    """
    reasons: list[str] = []
    overrides: list[str] = []
    available = set(state.get("available_transports") or [])
    fallbacks = sorted(available - {target})
    active_key = (state.get("active") or {}).get("key")
    unverified = sorted(k for k in fallbacks
                        if k in UNVERIFIED_FALLBACK_KEYS and k != active_key)
    if unverified and not trust_ethernet:
        fallbacks = [k for k in fallbacks if k not in unverified]
    elif unverified:
        overrides.append(f"trust_ethernet: counting {', '.join(unverified)} as a fallback "
                         f"without proof it reaches the cloud")
    if not fallbacks:
        msg = (f"no transport other than {target!r} could carry traffic if this write "
               f"fails (available={sorted(available) or 'none'})")
        if unverified and not trust_ethernet:
            msg += (f"; {', '.join(unverified)} holds an address but is not the active "
                    f"transport, so it is not proven to reach the cloud")
        (overrides if allow_no_fallback else reasons).append(
            f"allow_no_fallback: {msg}" if allow_no_fallback else msg)

    target_signal_pct = None
    if target == "wifi" and scan is not None and ssid is not None:
        match = next((n for n in scan.get("networks") or [] if n.get("ssid") == ssid), None)
        if match is None:
            msg = (f"SSID {redact(ssid)} was not seen in the scan; hidden networks never "
                   f"appear in one and joining blind is untested")
        else:
            target_signal_pct = match.get("signal_pct")
            msg = (None if (target_signal_pct or 0) >= min_rssi else
                   f"target signal {target_signal_pct}% is below the {min_rssi}% floor")
        if msg:
            (overrides if allow_weak_signal else reasons).append(
                f"allow_weak_signal: {msg}" if allow_weak_signal else msg)

    return {"passed": not reasons, "target": target,
            "fallback": fallbacks[0] if fallbacks else None, "fallbacks": fallbacks,
            "unverified_fallbacks": unverified, "target_signal_pct": target_signal_pct,
            "reasons": reasons, "overrides": overrides}


# -- switch --------------------------------------------------------------------
_HEX = frozenset("0123456789abcdefABCDEF")


def check_wifi_password(password: str, *, ssid: str | None = None,
                        scan: dict | None = None) -> None:
    """Refuse a password that can never join a WPA/WPA2-Personal network, before anything
    is sent (#78).

    A WPA/WPA2-Personal passphrase is 8 to 63 ASCII characters, or a raw key of exactly 64
    hex digits (IEEE Std 802.11-2020, the passphrase-to-PSK mapping). An empty password
    is accepted only when the scan shows the network open; without a scan entry it is
    refused, because the network's security is unknown. A password inside the rules can
    still be wrong: only the verification shows that. The password is never echoed.
    """
    entry = None
    if scan and ssid is not None:
        entry = next((n for n in scan.get("networks", []) if n.get("ssid") == ssid), None)
    if password == "":
        if entry is not None and entry.get("secured") is False:
            return
        raise ValueError("an empty password can only join an open network, and the scan "
                         "does not show this one as open")
    if len(password) == 64:
        if set(password) <= _HEX:
            return
        raise ValueError("a 64-character password must be a hex key (0-9, a-f); "
                         "a passphrase is 8 to 63 characters")
    if not 8 <= len(password) <= 63:
        raise ValueError(f"a WPA/WPA2 passphrase is 8 to 63 characters; this one has "
                         f"{len(password)}, so it cannot join. Nothing was sent")
    if not password.isascii():
        raise ValueError("a WPA/WPA2 passphrase is ASCII characters only")


def switch_to_wifi(client, ssid: str, password: str | None = None, *, use_stored: bool = False,
                   verify: bool = True, timeout_s: float = 180, poll_s: float = 5,
                   min_rssi: int = DEFAULT_MIN_RSSI, scan: dict | None = None,
                   allow_no_fallback: bool = False, allow_weak_signal: bool = False,
                   trust_ethernet: bool = False) -> dict[str, Any]:
    """Write the aGate's Wi-Fi (1111 ``opt:1``), then confirm it is on that network.

    ``use_stored=True`` is the app's **Confirm**: it re-sends the SSID and password the
    aGate already holds, and is refused unless ``ssid`` is that SSID. Otherwise this is
    **Configure**, and ``password`` is required. ``ap_SSID``/``ap_Pw`` are echoed from the
    1111 read, as the recorded write does.

    A preflight runs first and refuses the write without a fallback transport (see
    :func:`network_write_preflight`). An accepted write is not a working link, so
    ``verify`` polls until ``currentNetType`` is 3, Wi-Fi holds an address, and 1111 names
    the requested SSID, or until ``timeout_s``. If this client reaches the aGate over the
    Wi-Fi being changed, polls can fail while it moves; they are counted, not fatal.
    """
    from .transport import WriteUnconfirmed

    stored = client.wifi_config()
    if use_stored:
        if password is not None:
            raise ValueError("use_stored and password are exclusive")
        if stored.get("wifi_SSID") != ssid:
            raise ValueError(f"--use-stored applies only to the SSID the aGate stores "
                             f"({redact(stored.get('wifi_SSID'))}), not {redact(ssid)}")
        password, source = stored.get("wifi_Pw"), "the aGate (stored)"
    else:
        if password is None:
            raise ValueError("a password is required unless use_stored=True")
        check_wifi_password(password, ssid=ssid, scan=scan)
        source = "the caller"

    state = network_state(client)
    pre = network_write_preflight(state, "wifi", ssid=ssid, scan=scan, min_rssi=min_rssi,
                                  allow_no_fallback=allow_no_fallback,
                                  allow_weak_signal=allow_weak_signal,
                                  trust_ethernet=trust_ethernet)
    result: dict[str, Any] = {
        "requested": {"ssid": ssid, "password_source": source},
        "before": {"active": state["active"]["label"]},
        "preflight": pre, "write_ack": None,
        "verification": {"state": "skipped", "reason": "preflight refused"},
    }
    if not pre["passed"]:
        return result

    body = {"opt": 1, "wifi_SSID": ssid, "wifi_Pw": password,
            "ap_SSID": stored.get("ap_SSID"), "ap_Pw": stored.get("ap_Pw")}
    try:
        reply = client.call(1111, body)
        result["write_ack"] = {k: reply.get(k) for k in ("opt", "result", "reason")}
    except WriteUnconfirmed as e:
        result["write_ack"] = {"unconfirmed": str(e.cause)}

    if not verify:
        result["verification"] = {"state": "skipped", "reason": "verify disabled"}
        return result

    t0, polls, unreachable, last = time.monotonic(), 0, 0, None
    while True:
        polls += 1
        try:
            conn, ifs = client.connectivity(), client.network_interfaces()
            now_ssid = client.wifi_config().get("wifi_SSID")
            ip = ifs.get("wifiStaticIP")
            last = {"type_id": conn.get("currentNetType"),
                    "ip": None if ip in UNASSIGNED_IPS else ip,
                    "ssid_matches": now_ssid == ssid}
            if last["type_id"] == 3 and last["ip"] and last["ssid_matches"]:
                result["verification"] = {
                    "state": "connected", "elapsed_s": round(time.monotonic() - t0, 1),
                    "polls": polls, "unreachable_polls": unreachable, "after": last}
                return result
        except (OSError, TimeoutError, RuntimeError):
            unreachable += 1
        if time.monotonic() - t0 >= timeout_s:
            result["verification"] = {
                "state": "timeout", "elapsed_s": round(time.monotonic() - t0, 1),
                "polls": polls, "unreachable_polls": unreachable, "last_known": last,
                "recovery_hint": "Not confirmed within the timeout. Run `network status`."}
            return result
        time.sleep(poll_s)
