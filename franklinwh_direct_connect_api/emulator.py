"""
Emulator / fake broker for the FranklinWH aGate local protocol.

Listens on a TCP port and answers request frames with canned responses, so the
client, CLI, scanner, and your own code can be exercised without real hardware.

Responses are synthesised by a deterministic per-seed :class:`SyntheticSite`, so no
capture is bundled or required. A caller may still pass ``pcap=<path>`` to replay their
own capture instead.

Listener rule: **this emulator must never listen on TCP 9000.**

`9000` is where a *real* aGate listens, and it is reserved for the real device and for the
**FranklinWH Gateway Emulator**, which is the official emulator and is deliberately
transparent — something on 9000 is meant to be indistinguishable from a gateway. This
library's `emulate` mode is a development mock and must stay distinguishable, so it
**defaults to 19000 and refuses 9000 outright** rather than warning.

The reason is concrete, and it has already happened on the owner's machine: a mock left
running on 9000 was found by `scan 127.0.0.1` and reported as
``9000/sendMqtt CONFIRMED (IBG_SN=MOCK…)``. A discovery result that cannot be trusted to
mean "a gateway" is worse than no discovery at all, and the same confusion in a bug report
or a capture is unrecoverable after the fact.

The rule is the owner's (2026-10-31) and binds both emulators; the Gateway Emulator
documents its own side.

Run it::

    franklinwh-direct-connect emulate              # defaults to 19000
    # then, in another shell:
    franklinwh-direct-connect --host 127.0.0.1 --port 19000 power_flow
"""

from __future__ import annotations

import socket
import threading
import time
from pathlib import Path
from typing import Any

from . import catalog, protocol
from .protocol import Frame
from .synthetic import SyntheticSite

DEFAULT_EQUIP = "FAKEGATE90FJ09J6H4F2"

# Minimal fallback responses if no capture is available.
_FALLBACK: dict[int, dict[str, Any]] = {
    1102: {"opt": 0, "result": 0, "IBG_SN": DEFAULT_EQUIP, "protocolVer": "V1.11.01",
           "FHP_NUM": 1, "FHP_SN": ["FAKEAPOWERP6KMFY7ALA"]},
    1302: {"opt": 0, "result": 0, "mode": 85232, "name": "Self-Consumption",
           "p_uti": 19, "p_sun": -9, "p_gen": 0, "p_fhp": 509, "p_load": 519,
           "soc": 66.5, "t_amb": 22.9},
    1410: {"opt": 0, "result": 0, "SwMerge": 0, "Sw1Name": "Circuit 1", "Sw1Mode": 1},
    1202: {"opt": 0, "result": 0, "time": "2025-03-24 01:15:51", "timezone": 10,
           "postcode": "2069"},
}


_NEUTRAL = {"number": 0, "string": "", "list": []}


def _recorded_shape(req_cmd: int) -> dict[str, Any] | None:
    """A reply for a read this emulator does not model but the aGate is recorded
    answering: the recorded key set (newest firmware that has it) with neutral values (0,
    "", []), ``result`` 0. MODEL ONLY: the keys are observed, the values are not.

    Without it the emulator answered such reads with a bare ``{opt, result}`` envelope,
    which the transport treats as an empty read since 0.10.2 (#1). A code never recorded
    keeps the bare envelope, so a probe still reports it as accepted with no data.
    """
    from . import keysets
    for fw in reversed(keysets.firmwares()):
        keys = keysets.reply_keys(fw, req_cmd)
        if keys:
            body = {k: _NEUTRAL.get(kind) for k, kind in keys.items()}
            body.update({"opt": 0, "result": 0})
            if "reason" in keys:
                body["reason"] = 0
            return body
    return None


def _load_canned(pcap: str | None) -> dict[int, str]:
    """Map response cmdType -> exact dataArea JSON string, from a capture."""
    canned: dict[int, str] = {}
    if pcap and Path(pcap).exists():
        try:
            for fr in protocol.iter_pcap_frames(pcap):
                # Never serve the captured login (1102) — it carries the real IBG_SN/FHP_SN
                # from the reference capture. The mock reports its own (fake) serials via
                # _FALLBACK / the synthetic manifest instead.
                if fr.cmd_type == 1102:
                    continue
                if not fr.is_request and fr.cmd_type not in canned and fr.data_area_raw:
                    canned[fr.cmd_type] = fr.data_area_raw
        except Exception:
            pass
    return canned



class Emulator:
    """A threaded fake broker. Use as a context manager or call serve_forever()."""

    #: Default listen port. NOT 9000 -- see the listener rule in the module docstring.
    DEFAULT_PORT = 19000

    #: Reserved for a real aGate and for the official FranklinWH Gateway Emulator.
    RESERVED_PORT = 9000
    #: Inserted into generated serials so they cannot collide with the official emulator.
    LITE_MARKER = "L"

    def __init__(self, host: str = "127.0.0.1", port: int = DEFAULT_PORT, *,
                 equip_no: str = DEFAULT_EQUIP, pcap: str | None = None,
                 seed: int | None = None, serial: str | None = None,
                 dynamic: bool = True, units: int = 1,
                 tz_offset_hours: float | None = None,
                 extra: dict[int, Any] | None = None,
                 fault: str | None = None, reply_delay: float = 0.0,
                 delay_first: int = 0, stale_snno: dict[int, int] | None = None):
        """Fault modes, for testing a client's failure handling (#87). They model a
        failing gateway; they are not observations of the aGate.

        ``fault="silent"`` accepts and reads, and never replies. ``fault="close"`` closes
        each connection as soon as it is accepted. ``reply_delay`` holds back the replies
        to the first ``delay_first`` requests (counted across connections) by that many
        seconds, so a client can time out and receive the reply late. ``accepts`` and
        ``frames_received`` count what arrived. ``stale_snno`` maps a request cmdType to
        an ``snno`` its replies carry instead of the request's, as the aGate did for some
        1725 reads on V12R02B65D00 (2026-12-06, #98).
        """
        if fault not in (None, "silent", "close"):
            raise ValueError(f"unknown fault {fault!r}")
        if port == self.RESERVED_PORT:
            raise ValueError(
                f"TCP {self.RESERVED_PORT} is a reserved port and not available for use. "
                "It belongs to a real aGate and to the FranklinWH Gateway Emulator, which "
                "is the official, deliberately transparent emulator; this library's mock "
                "must stay distinguishable from a gateway. Use the default "
                f"{self.DEFAULT_PORT}, or any other free port."
            )
        self.host = host
        self.port = port
        self.equip_no = equip_no
        self.units = max(1, int(units))
        self.canned = _load_canned(pcap)   # {} unless the caller supplies their own capture
        # A dynamic (per-seed) synthetic site drives the live-read cmdTypes at request
        # time. Build it when a seed is given, or when dynamic is on and there is no pcap
        # to answer from. ``--static`` (dynamic=False, no seed) keeps the canned/pcap path.
        self.site: SyntheticSite | None = None
        if dynamic and (seed is not None or not self.canned):
            # marker "L": this lite mock's serials (MOCKL…/MFHPL…) never equal the
            # FranklinWH Gateway Emulator's, which share the unmarked scheme (#66).
            self.site = SyntheticSite(seed or 0, serial, tz_offset_hours=tz_offset_hours,
                                      marker=self.LITE_MARKER)
            self.equip_no = self.site.serial
        elif serial is not None:
            self.equip_no = serial
        # Request-cmdType -> callable(request dataArea) -> reply dataArea | None.
        # Returning None sends no reply at all, which is how a real aGate behaves
        # for a cmdType it does not implement (or for the wrong payload shape).
        # Used to exercise payload-sensitive reads; see franklinwh_direct_connect_api.probe.
        self.extra = dict(extra or {})
        self.fault = fault
        self.reply_delay = float(reply_delay)
        self.delay_first = int(delay_first)
        self.stale_snno = dict(stale_snno or {})
        self.accepts = 0
        self.frames_received = 0
        self._count_lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # -- response construction ----------------------------------------------
    def _dynamic_data(self, resp_cmd: int, req: dict | None = None) -> Any | None:
        """Payload built live from the synthetic site, or None to fall through.

        ``req`` is the request dataArea — the per-device reads take their aPower
        ``id`` from it so a multi-aPower emulator answers each unit distinctly.
        """
        site = self.site
        if site is None:
            return None
        now = time.time()
        dev_id = 1
        if isinstance(req, dict) and isinstance(req.get("id"), int):
            dev_id = req["id"]
        if resp_cmd == 1302:
            return site.snapshot(now)
        if resp_cmd == 1726:
            return site.mode_list(now)
        if resp_cmd == 1724:                # 1723 off-grid: read (opt 0) or write (opt 1)
            if isinstance(req, dict) and req.get("opt") == 1:
                return site.set_offgrid(req)
            return site.offgrid()
        if resp_cmd == 1102:
            return site.login_manifest(self.units)
        if resp_cmd == 1404:
            return site.mode_config(now)
        if resp_cmd == 1708:
            return site.ibg_run_status(now)
        if resp_cmd == 1904:                # 1903 solar PV config — so an install
            return site.solar_pv()          # profile derived from a mock sees solar
        if resp_cmd == 1202:                # 1201 time/location — a LIVE clock, not a
            return site.time_location(now)  # fixed capture date (see time_location)
        if resp_cmd == 1702:                # 1701 install profile — synthetic, so a
            return site.install_profile()   # grid/inverter view has something to read
        # -- multi-aPower battery reads --
        if resp_cmd in (1106, 1832):        # device_check / battery_modules
            return site.device_check(self.units)
        if resp_cmd == 1706:                # per-cell telemetry
            return site.battery_cells(dev_id, now)
        if resp_cmd == 1704:                # inverter & DC-bus
            return site.power_electronics(dev_id, now)
        if resp_cmd == 1836:               # states
            return site.device_states(dev_id, now)
        if resp_cmd == 1834:               # firmware
            return site.device_firmware(dev_id)
        # -- energy history / smart circuits / mode-set (incl. write round-trip) --
        if resp_cmd == 1304:                # 1303 daily energy history (needs date)
            return site.energy_history(req.get("date"), now)
        if resp_cmd == 1410:                # 1409 smart circuits: read, or persist a write
            if req.get("opt") == 1:
                return site.apply_smart_circuit_write(req)
            return site.smart_circuits()
        if resp_cmd == 1728:                # 1727 opt:3 set-mode -> persist
            return site.set_mode_write(req)
        return None

    def _reply_to(self, fr: Frame) -> bytes | None:
        handler = self.extra.get(fr.cmd_type)
        if handler is not None:
            reply = handler(dict(fr.data_area or {}))
            if reply is None:
                return None
            return protocol.encode_frame(fr.cmd_type + 1, self.equip_no, reply,
                                         snno=self.stale_snno.get(fr.cmd_type, fr.snno))
        resp_cmd = catalog.response_for(fr.cmd_type)
        if resp_cmd is None:
            return None
        dyn = self._dynamic_data(resp_cmd, dict(fr.data_area or {}))
        if dyn is not None:
            data: Any = dyn
        else:
            raw = self.canned.get(resp_cmd)
            if raw is not None:
                data = raw  # exact captured dataArea string
            elif resp_cmd in _FALLBACK:
                data = _FALLBACK[resp_cmd]
            else:
                data = _recorded_shape(fr.cmd_type) or {"opt": 0, "result": 0}
        return protocol.encode_frame(resp_cmd, self.equip_no, data,
                                     snno=self.stale_snno.get(fr.cmd_type, fr.snno))

    # -- serving -------------------------------------------------------------
    def _send_later(self, conn: socket.socket, reply: bytes, delay: float) -> None:
        def go():
            time.sleep(delay)
            try:
                conn.sendall(reply)
            except OSError:
                pass
        threading.Thread(target=go, daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        with self._count_lock:
            self.accepts += 1
        if self.fault == "close":
            conn.close()
            return
        stream = protocol.FrameStream()
        with conn:
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(8192)
                except OSError:
                    return
                if not chunk:
                    return
                for fr in stream.feed(chunk):
                    with self._count_lock:
                        self.frames_received += 1
                        n = self.frames_received
                    if self.fault == "silent":
                        continue
                    reply = self._reply_to(fr)
                    if not reply:
                        continue
                    if self.reply_delay and n <= self.delay_first:
                        self._send_later(conn, reply, self.reply_delay)
                        continue
                    try:
                        conn.sendall(reply)
                    except OSError:
                        return

    def start(self) -> "Emulator":
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        self._sock.listen(5)
        self.port = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()
        return self

    def _accept_loop(self) -> None:
        assert self._sock is not None
        self._sock.settimeout(0.5)
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None

    def serve_forever(self) -> None:
        self.start()
        try:
            while True:
                self._stop.wait(1.0)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()

    def __enter__(self) -> "Emulator":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()


def run(host: str = "127.0.0.1", port: int = 9000, equip_no: str = DEFAULT_EQUIP, *,
        seed: int | None = None, serial: str | None = None, dynamic: bool = True,
        units: int = 1, tz_offset_hours: float | None = None) -> int:
    emu = Emulator(host, port, equip_no=equip_no, seed=seed, serial=serial,
                   dynamic=dynamic, units=units, tz_offset_hours=tz_offset_hours)
    # flush=True so the "listening" line appears immediately in container logs
    # (Python block-buffers stdout when it is a pipe rather than a TTY).
    if emu.site is not None:
        print(f"FranklinWH emulator listening on {host}:{emu.port} "
              f"(dynamic seed={seed if seed is not None else 0} serial={emu.equip_no})",
              flush=True)
        print(f"  live cmdTypes 1302/1726/1102/1404/1708/1202/1702 generated per-request; "
              f"other reads canned ({len(emu.canned)} captured)", flush=True)
    else:
        print(f"FranklinWH emulator listening on {host}:{emu.port} "
              f"(static equipNo {emu.equip_no})", flush=True)
        print(f"  canned responses for cmdTypes: {sorted(emu.canned) or 'fallback only'}",
              flush=True)
    emu.serve_forever()
    return 0
