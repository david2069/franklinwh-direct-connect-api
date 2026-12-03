"""``network`` CLI: status, scan, set-wifi. Mirrors the franklinwh-cloud ``network`` command
(``cli_commands/network.py`` at ``2d0f68a``), over Direct Connect. See ``network.py``.

Exit codes, as the cloud CLI: 0 success · 2 preflight refused or no connection ·
3 verify timeout.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys

from . import network as net
from .client import DirectConnectClient
from .transport import TransportError

EXIT_OK, EXIT_REFUSED, EXIT_VERIFY_TIMEOUT = 0, 2, 3
SCAN_TIMEOUT = 45.0     # scans took 12-15 s on the reference aGate (2026-12-04)


def _bars(pct) -> str:
    if pct is None:
        return "     —"
    return "▁▂▄▆█"[min(4, max(0, (int(pct) + 24) // 25))] + f" {int(pct):3d}%"


def _kv(k: str, v) -> None:
    print(f"  {k:>22}: {v}")


def _header(title: str) -> None:
    print("=" * 60 + f"\n  {title}\n" + "=" * 60)


class _Session:
    """A client that has logged in (the equipNo comes from the login)."""

    def __init__(self, args, timeout=None):
        self.c = DirectConnectClient(args.host, args.port, timeout=timeout or args.timeout,
                                     retries=args.retries, equip_no=args.equip)

    def __enter__(self) -> DirectConnectClient:
        self.c.__enter__()
        self.c.ensure_session()
        return self.c

    def __exit__(self, *exc):
        return self.c.__exit__(*exc)


def _client(args, timeout=None) -> _Session:
    return _Session(args, timeout)


def render_status(state: dict) -> None:
    a = state["active"]
    _header("aGate Network (Direct Connect)")
    print("\nActive connection")
    _kv("Transport", f"{a['label']}  (selected by the gateway, not configured)")
    if a.get("ip"):
        _kv("Address", f"{a['ip']}   gw {a.get('gateway') or '—'}   dns {a.get('dns') or '—'}")
    _kv("Local", "answering on :9000   (this reading arrived through it)")
    sr = state["self_report"]
    _kv("Gateway self-report", f"awsStatus 1113={sr['aws_status_1113_raw']} "
                               f"1117={sr['aws_status_1117_raw']}   netStatus={sr['net_status_raw']}"
                               f"   routerStatus={sr['router_status_raw']} (raw)")
    print("  ⚠ Self-report flags have disagreed with each other on this aGate "
          "(2026-12-03). Do not act on them.")
    print("\nInterfaces")
    for i in state["interfaces"]:
        sig = (_bars(i["signal_pct"]) if i.get("signal_pct") is not None else
               f"  raw {i['signal_raw']}" if i.get("signal_raw") is not None else "")
        flags = (["← active"] if i["is_active"] else []) + (["available"] if i["available"] else [])
        if i.get("link_shared"):
            flags.append("link flag shared with the other Eth port")
        _kv(i["key"], f"{'enabled ' if i['enabled'] else 'disabled'} "
                      f"{'link up  ' if i['link'] else 'link down'} "
                      f"{(i.get('ip') or '—'):<16}{sig}  {'  '.join(flags)}")
    # Judged for the write this tool offers (Wi-Fi), as set-wifi's preflight judges it, not
    # against the transport in use. On 4G a Wi-Fi write leaves 4G carrying traffic.
    pre = net.network_write_preflight(state, "wifi")
    print("\nWrite safety")
    if pre["passed"]:
        print(f"  ✓ Wi-Fi write: {', '.join(pre['fallbacks'])} carries traffic if it fails")
    else:
        print("  ⚠ Wi-Fi write: no other transport could carry traffic if it fails. "
              "A Wi-Fi write could strand this gateway.")


def cmd_status(args) -> int:
    with _client(args) as c:
        state = net.network_state(c)
    if args.json:
        json.dump(state, sys.stdout, indent=2); print()
    else:
        render_status(state)
    return EXIT_OK


def cmd_scan(args) -> int:
    with _client(args, timeout=max(args.timeout, SCAN_TIMEOUT)) as c:
        res = net.scan_wifi(c, scan_time=args.scan_time,
                            min_rssi=0 if args.all else args.min_rssi)
    if args.json:
        json.dump(res, sys.stdout, indent=2); print()
        return EXIT_OK
    _header("WiFi scan")
    for n in res["networks"]:
        weak = "" if n["usable"] else "  (too weak to rely on)"
        _kv(n["ssid"], f"{_bars(n['signal_pct'])}  {'🔒' if n['secured'] else '🔓'}{weak}")
    for w in res["warnings"]:
        print(f"  ⚠ {w}")
    if not res["networks"]:
        print("  ⚠ No networks returned.")
    return EXIT_OK


def _password(args) -> str | None:
    if args.use_stored:
        return None
    if args.password:
        print("  ⚠ --password is visible in shell history and the process list. Prefer "
              "--use-stored, FWH_WIFI_PASSWORD, or the prompt.", file=sys.stderr)
        return args.password
    return os.environ.get("FWH_WIFI_PASSWORD") or getpass.getpass(f"Password for {args.ssid}: ")


def render_switch(r: dict) -> None:
    pre = r["preflight"]
    _header("Switch to WiFi")
    _kv("SSID", r["requested"]["ssid"])
    _kv("Password", f"from {r['requested']['password_source']}")
    print("\nPreflight")
    if not pre["passed"]:
        for reason in pre["reasons"]:
            print(f"  ✘ {reason}")
        print("  ⚠ No write was sent.")
        return
    print(f"  ✓ Fallback if this fails: {pre['fallback']}")
    for o in pre["overrides"]:
        print(f"  ⚠ OVERRIDDEN: {o}")
    ack = r.get("write_ack") or {}
    print("\nWrite")
    if "unconfirmed" in ack:
        _kv("cmdType 1111", f"no reply ({ack['unconfirmed']}); not resent")
    else:
        _kv("cmdType 1111", f"result={ack.get('result')} reason={ack.get('reason')}")
    print("  ⚠ Accepted by the aGate. That is not the same as connected.")
    v = r["verification"]
    print("\nVerification")
    if v["state"] == "connected":
        print(f"  ✓ Connected in {v['elapsed_s']}s over {v['polls']} polls "
              f"({v['unreachable_polls']} unreachable): {v['after']['ip']}")
    elif v["state"] == "skipped":
        print(f"  ⚠ Skipped ({v.get('reason')}). The link is unconfirmed.")
    else:
        print(f"  ✘ Not confirmed after {v['elapsed_s']}s. Last seen: {v.get('last_known')}")
        print(f"  ⚠ {v.get('recovery_hint', '')}")


def cmd_set_wifi(args) -> int:
    password = _password(args)
    with _client(args) as c:
        if not args.yes:
            state = net.network_state(c)
            pre = net.network_write_preflight(state, "wifi",
                                              allow_no_fallback=args.allow_no_fallback,
                                              trust_ethernet=args.trust_ethernet)
            _header("Preflight")
            _kv("Target", f"WiFi, SSID {args.ssid}")
            _kv("Active now", state["active"]["label"])
            _kv("Would survive", ", ".join(pre["fallbacks"]) or "nothing")
            for reason in pre["reasons"]:
                print(f"  ✘ {reason}")
            print("  ⚠ This rewrites the gateway's WiFi configuration. An accepted write is "
                  "not a working link.")
            if input("Proceed? [y/N] ").strip().lower() != "y":
                print("Aborted.")
                return EXIT_REFUSED
        scan = None
        if not args.use_stored and not args.allow_weak_signal:
            c.transport.timeout = max(c.transport.timeout, SCAN_TIMEOUT)
            scan = net.scan_wifi(c)
        try:
            r = net.switch_to_wifi(c, args.ssid, password, use_stored=args.use_stored,
                                   verify=not args.no_verify, timeout_s=args.timeout_verify,
                                   min_rssi=args.min_rssi, scan=scan,
                                   allow_no_fallback=args.allow_no_fallback,
                                   allow_weak_signal=args.allow_weak_signal,
                                   trust_ethernet=args.trust_ethernet)
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return EXIT_REFUSED
    if args.json:
        json.dump(r, sys.stdout, indent=2); print()
    else:
        render_switch(r)
    if not r["preflight"]["passed"]:
        return EXIT_REFUSED
    return EXIT_VERIFY_TIMEOUT if r["verification"]["state"] == "timeout" else EXIT_OK


def run(args: argparse.Namespace) -> int:
    if not args.host:
        print("error: --host/-i is required for live commands", file=sys.stderr)
        return 2
    action = args.network_action or "status"
    try:
        return {"status": cmd_status, "scan": cmd_scan, "set-wifi": cmd_set_wifi}[action](args)
    except (OSError, TransportError, TimeoutError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


def register(sub) -> None:
    p = sub.add_parser("network", aliases=["net"],
                       help="live: what the aGate is connected on; Wi-Fi scan; put it back on Wi-Fi")
    p.set_defaults(func=run, network_action=None, json=False)
    acts = p.add_subparsers(dest="network_action")

    st = acts.add_parser("status", help="What is the aGate connected on?")
    st.add_argument("--json", action="store_true")

    sc = acts.add_parser("scan", help="List visible WiFi networks by signal (takes ~15 s)")
    sc.add_argument("--min-rssi", type=int, default=0, metavar="PCT",
                    help="hide networks below this signal percentage")
    sc.add_argument("--scan-time", type=int, default=0, metavar="N",
                    help="wifi_ScanTime value (default 0, as the app sends over Direct Connect)")
    sc.add_argument("--all", action="store_true", help="include everything, however weak")
    sc.add_argument("--json", action="store_true")

    sw = acts.add_parser("set-wifi",
                         help="Join a WiFi network, or re-assert the one the aGate stores "
                              "(the app's Confirm)")
    sw.add_argument("--ssid", required=True, help="network to join")
    pw = sw.add_mutually_exclusive_group()
    pw.add_argument("--password", help="passphrase (visible in shell history)")
    pw.add_argument("--use-stored", action="store_true",
                    help="reuse the password the aGate already stores; only for the SSID it "
                         "stores. This is the app's Confirm.")
    sw.add_argument("--yes", "-y", action="store_true", help="skip the confirmation")
    sw.add_argument("--no-verify", action="store_true",
                    help="do not poll to confirm the link came up")
    sw.add_argument("--verify-timeout", dest="timeout_verify", type=int, default=180,
                    metavar="SECS", help="verification deadline (default 180)")
    sw.add_argument("--min-rssi", type=int, default=net.DEFAULT_MIN_RSSI, metavar="PCT",
                    help=f"refuse a target weaker than this (default {net.DEFAULT_MIN_RSSI})")
    sw.add_argument("--allow-no-fallback", action="store_true",
                    help="DANGEROUS: write even when nothing else could take over")
    sw.add_argument("--allow-weak-signal", action="store_true",
                    help="write even if the target is weak or not in the scan")
    sw.add_argument("--trust-ethernet", action="store_true",
                    help="count an idle Ethernet port as a fallback (off by default)")
    sw.add_argument("--json", action="store_true")
