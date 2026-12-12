"""
High-level client for the FranklinWH aGate local broker protocol.

Wraps :class:`~franklinwh_direct_connect_api.transport.DirectConnectTransport` with friendly,
named methods that return the decoded ``dataArea`` dict of each response.
"""

from __future__ import annotations

from typing import Any

from .catalog import CATALOG, Cmd
from .transport import DEFAULT_RETRIES, DEFAULT_TIMEOUT, DirectConnectTransport

# Short mode aliases shared with the sibling CLIs (franklinwh-modbus / -cloud).
# Each alias key maps to a canonical needle (used for substring fallback) AND to a
# scheduling_type integer (= cloud workMode: TOU=1 / Self=2 / Backup=3). The
# scheduling_type is the preferred resolution path because it is a stable integer
# present on every mode_list entry, independent of site-specific tariff names
# (e.g. 'Ausgrid EA11 TOU' vs 'ActewAGL Residential TOU').
_MODE_ALIASES = {
    "tou": "tou", "time_of_use": "tou", "timeofuse": "tou",
    "self": "self", "self_consumption": "self", "selfconsumption": "self", "sc": "self",
    "backup": "backup", "emergency": "backup", "emergency_backup": "backup",
}

# Needle → scheduling_type (cloud workMode). Mirrors catalog.OPERATING_MODES["cloud"].
# scheduling_type is present in every 1726 list entry and is site-agnostic.
_NEEDLE_SCHEDULING_TYPE: dict[str, int] = {
    "tou": 1,
    "self": 2,
    "backup": 3,
}


def _validate_hhmm(value: str) -> str:
    """Validate a firmware ``HH:MM`` time-of-day string."""
    try:
        hh, mm = str(value).strip().split(":")
        h, m = int(hh), int(mm)
    except (ValueError, AttributeError):
        raise ValueError(f"time must be HH:MM, got {value!r}") from None
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"time out of range: {value!r}")
    return f"{h:02d}:{m:02d}"


class AccessoryNotInstalled(RuntimeError):
    """A write to an accessory whose installed flag does not read 1 was refused.

    Raised before anything is sent. ``accessory`` names it (``"generator"``);
    ``flag`` is the flag's key and ``value`` what it read (``None`` when this
    firmware does not report the flag at all).
    """

    def __init__(self, accessory: str, flag: str, value: Any) -> None:
        self.accessory, self.flag, self.value = accessory, flag, value
        state = "is not reported by this firmware" if value is None else f"reads {value!r}"
        super().__init__(
            f"{accessory} is not installed on this aGate ({flag} {state}); "
            f"writes to an accessory that is not installed are refused")


#: App-mapped labels for 1901 setting keys. One site, V12R02B60D00_260924, 2026-11-26:
#: the owner changed one app setting at a time and 1901 was read after each change
#: (docs/FIRMWARE_MAP.md section 6). Values outside these maps are returned raw only.
GENERATOR_MODE_LABELS = {1: "auto", 2: "manual"}                       # 3 observations
GENERATOR_START_CONTROL_LABELS = {1: "voltage_sense", 2: "ats", 3: "dry_contact"}  # 4

#: Accessory measurement keys. No generator or vehicle was fitted when these were read,
#: so no meaning is established for any of them; they are returned raw and unlabelled.
GENERATOR_METRIC_KEYS_1901 = ("genStat", "power", "curr", "volt", "freq", "genpowerGen")
GENERATOR_METRIC_KEYS_1301 = ("genStat", "p_gen", "kwh_gen")
METRICS_NOTE = "raw; meaning not established (no generator or vehicle fitted when mapped)"


def _flag(block: dict[str, Any], key: str) -> bool | None:
    """1 -> True, 0 -> False, absent -> None ("not reported"), anything else -> None."""
    if key not in block:
        return None
    v = block[key]
    return True if v == 1 else False if v == 0 else None


class DirectConnectClient:
    """
    Connect to an aGate broker and issue named commands.

    >>> with DirectConnectClient("10.100.1.1") as c:
    ...     c.login()
    ...     print(c.power_flow()["soc"])
    """

    def __init__(self, host: str, port: int = 9000, *, timeout: float = DEFAULT_TIMEOUT,
                 retries: int = DEFAULT_RETRIES, equip_no: str | None = None,
                 wire_log: Any | None = None,
                 on_event: Any | None = None):
        """``wire_log``: an optional :class:`~franklinwh_direct_connect_api.WireLog`.

        Every frame this client sends or receives is appended to it, the 1101/1102 login
        included. Redacted, truncated and size-capped by default -- see that class.

        ``on_event``: an optional ``callback(name, transport)`` for each socket opened or
        closed, failed connect, re-login, timeout and stale reply (see
        ``transport.EVENTS``). Called with the transport's lock held; keep it quick.
        """
        self.transport = DirectConnectTransport(host, port, timeout=timeout,
                                                retries=retries, wire_log=wire_log,
                                                on_event=on_event)
        self._equip = equip_no

    # -- lifecycle -----------------------------------------------------------
    #
    # Two usages, both supported:
    #
    #   with DirectConnectClient(host) as c:      # short-lived; closes on exit
    #       c.login(); c.power_flow()
    #
    #   c = DirectConnectClient(host)             # HELD session; reused across calls
    #   c.ensure_session()                        # connect + login, idempotent
    #   ...                                       # many calls, one socket, one login
    #   c.close()                                 # when you are done with it
    #
    # The transport has always supported the second — `connect()` is idempotent, and
    # a transient failure reconnects and re-logs-in inside `request()`. What was
    # missing was a way to say "open it and keep it" without `with` closing it, and a
    # lock making a held client safe to share. Both are now present.
    def __enter__(self) -> "DirectConnectClient":
        self.transport.connect()
        return self

    def __exit__(self, *exc) -> None:
        self.transport.close()

    def connect(self) -> None:
        """Open the socket if it is not already open. Idempotent."""
        self.transport.connect()

    def close(self) -> None:
        """Close the socket. Idempotent; the client stays usable and will reconnect."""
        self.transport.close()

    @property
    def connected(self) -> bool:
        return self.transport._sock is not None

    def ensure_session(self) -> None:
        """Connect and log in if needed. Idempotent, and safe to call before every
        request on a held client — it costs nothing once the session is up.

        Logging in is what makes a session a session: `equip_no` comes from the 1101
        manifest, and the transport remembers the login so a reconnect restores it.
        """
        self.transport.connect()
        if not self.transport._logged_in:
            self.login()

    @property
    def connects(self) -> int:
        """TCP connections this client has established (failed attempts are in
        ``counters["connect_attempts"]``). 1 after a healthy held session has
        run for hours; climbing means the session is not being reused, which is the
        thing persistence exists to prevent and the only way to notice it."""
        return self.transport.connects

    @property
    def counters(self) -> dict[str, int]:
        """Connection health since this client was made (#87): ``connect_attempts`` (TCP
        attempts), ``connects`` (connections established), ``timeouts``, ``stale_frames``
        (late replies discarded) and ``relogins``. On a healthy held session
        ``connects`` stays at 1; a climbing ``connect_attempts`` or ``stale_frames`` is
        the gateway, or the network, failing."""
        t = self.transport
        return {"connect_attempts": t.connect_attempts, "connects": t.connects,
                "timeouts": t.timeouts, "stale_frames": t.stale_frames,
                "relogins": t.relogins}

    @property
    def equip_no(self) -> str:
        eq = self._equip or self.transport.equip_no
        if not eq:
            raise RuntimeError("equipNo unknown — call login() first or pass equip_no=")
        return eq

    def login(self) -> dict[str, Any]:
        """Handshake; returns the firmware/version manifest and caches equipNo."""
        return dict(self.transport.login().data_area)

    # The version/serial fields carried in the login (1102) manifest.
    #: Keys lifted from the 1102 login manifest by :meth:`firmware`.
    #:
    #: Measured against the reference aGate 2026-10-31 (IBG_VER V12R02B60D00_260924,
    #: protocolVer V1.12.02, ONE aPower), the reply carries 27 keys, and these fields
    #: arrive as **lists** -- one entry each on that site::
    #:
    #:     FHP_SN  PE_SN  BMS_SN  FPGA_VER  DCDC_VER  INV_VER  BMS_VER  BL_VER
    #:     TH_VER  PE_HW_VER  BMS_MAIN_HW_VER  BMS_BL_HW_VER  BMS_TH_HW_VER
    #:
    #: while these are **scalars**::
    #:
    #:     IBG_SN  IBG_VER  APP_VER  AWS_VER  SL_VER  METER_VER  protocolVer
    #:     FHP_NUM  SyHdVersion  deviceType  threePhasePvPower
    #:
    #: **A one-element list is NOT proof of one entry per aPower.** The site read had
    #: ``FHP_NUM`` 1, so "per unit" and "always a list" are indistinguishable from it.
    #: The multi-aPower manifest is unobserved -- do not assume N entries for N units.
    #:
    #: ``SUNSPEC_FW`` is **not** a key in this reply; it was invented elsewhere and
    #: withdrawn. ``firmware()`` passes values through verbatim, so this tuple is a key
    #: filter and asserts no shape -- a flat tuple is not a claim that these are scalars.
    FIRMWARE_FIELDS = (
        "protocolVer", "IBG_VER", "APP_VER", "AWS_VER", "SL_VER", "FPGA_VER",
        "DCDC_VER", "INV_VER", "BMS_VER", "BL_VER", "TH_VER", "SyHdVersion", "METER_VER",
        "IBG_SN", "FHP_SN", "BMS_SN", "PE_SN",
        # Present in the reply but previously dropped by this filter (measured 2026-10-31):
        # the per-aPower hardware revisions, the device type, and the three-phase PV flag.
        "PE_HW_VER", "BMS_MAIN_HW_VER", "BMS_BL_HW_VER", "BMS_TH_HW_VER",
        "deviceType", "threePhasePvPower",
        # FHP_NUM is the aPower count -- the field that tells a caller how to READ the
        # list lengths above. It was dropped by this filter, so firmware() returned the
        # per-unit lists with nothing to interpret them against.
        "FHP_NUM",
    )

    def firmware(self) -> dict[str, Any]:
        """Firmware/version block from the login manifest (a read; no separate cmdType).

        Returns the version and serial fields the aGate reports at login. Behaviours can
        be firmware-gated, so record this alongside any hardware-verification result.
        """
        manifest = self.login()
        return {k: manifest[k] for k in self.FIRMWARE_FIELDS if k in manifest}

    # -- generic -------------------------------------------------------------
    def call(self, cmd: int, data_area: dict | None = None, *,
             resend: bool | None = None) -> dict[str, Any]:
        """Issue any request cmdType and return the response dataArea.

        A write that gets no reply is not sent again; it raises ``WriteUnconfirmed``
        (``resend=True`` opts in to resending). A ``9999`` error frame raises
        ``GatewayRejected``. See ``DirectConnectTransport.request``.
        """
        if resend is None:      # keep the 3-argument call, which callers' test doubles mock
            return dict(self.transport.request(cmd, self.equip_no, data_area).data_area)
        return dict(self.transport.request(cmd, self.equip_no, data_area,
                                           resend=resend).data_area)

    # -- named reads ---------------------------------------------------------
    def power_flow(self) -> dict[str, Any]:
        """Live power flow / mode / SoC (cmd 1301 -> 1302)."""
        return self.call(Cmd.POWER_FLOW)

    def smart_circuits(self) -> dict[str, Any]:
        """Smart-circuit configuration (cmd 1409 -> 1410)."""
        return self.call(Cmd.SMART_CIRCUITS)

    def network_interfaces(self) -> dict[str, Any]:
        """WiFi/Ethernet interface details (cmd 1117 -> 1118)."""
        return self.call(Cmd.NETWORK_INTERFACES)

    def network_switches(self) -> dict[str, Any]:
        """Interface on/off switches (cmd 1119 -> 1120)."""
        return self.call(Cmd.NETWORK_SWITCHES)

    def wifi_config(self) -> dict[str, Any]:
        """WiFi/AP configuration (cmd 1111 -> 1112). Contains credentials."""
        return self.call(Cmd.WIFI_CONFIG)

    def connectivity(self) -> dict[str, Any]:
        """Router/internet/AWS connectivity (cmd 1113 -> 1114)."""
        return self.call(Cmd.CONNECTIVITY)

    def time_location(self) -> dict[str, Any]:
        """Time, timezone and site location (cmd 1201 -> 1202)."""
        return self.call(Cmd.TIME_LOCATION)

    def install_profile(self) -> dict[str, Any]:
        """Electrical / install profile (cmd 1701 -> 1702)."""
        return self.call(Cmd.INSTALL_PROFILE)

    def offgrid(self) -> dict[str, Any]:
        """Off-grid settings (cmd 1723 -> 1724)."""
        return self.call(Cmd.OFFGRID)

    def solar_pv(self) -> dict[str, Any]:
        """Solar / PV configuration (cmd 1903 -> 1904)."""
        return self.call(Cmd.SOLAR_PV)

    def mode_list(self) -> dict[str, Any]:
        """Operating-mode list (cmd 1725 -> 1726)."""
        return self.transport.request(Cmd.MODE_LIST, self.equip_no, {"opt": 1}).data_area

    def wifi_scan(self) -> dict[str, Any]:
        """Scan for nearby WiFi access points (cmd 1109 -> 1110)."""
        return self.call(Cmd.WIFI_SCAN)

    def device_info(self) -> dict[str, Any]:
        """Installer/user device config: usrName, distributor, installerId (cmd 1115 -> 1116).
        Cloud equivalent: get_device_info()"""
        return self.call(Cmd.DEVICE_INFO)

    def cloud_config(self) -> dict[str, Any]:
        """Cloud server config: AWS IoT endpoint, region (cmd 1121 -> 1122)."""
        return self.call(Cmd.CLOUD_CONFIG)

    def grid_policy(self) -> dict[str, Any]:
        """Grid compliance policy overview: policy, gridPowerUP/Down (cmd 1203 -> 1204).
        Cloud equivalent: get_grid_profile_info(requestType=1)"""
        return self.call(Cmd.GRID_POLICY)

    def grid_profile(self) -> dict[str, Any]:
        """Full grid-compliance profile — fans out across all local compliance sections.

        Calls grid_policy() (1203) for the overview, the 10 summary sections (1211..1229),
        and the 14 detailed sections (1251..1277). Values reflect whatever grid profile
        the site has loaded. Sections that time out are silently omitted.
        Cloud equivalent: get_grid_profile_info(requestType=2).
        """
        result: dict[str, Any] = {}
        result["grid_policy"] = self.call(Cmd.GRID_POLICY)
        compliance: dict[str, Any] = {}
        for cmd in (
            list(range(1211, 1230, 2))   # summary sections: OV/OF trip, PF, QV, PV, Pf, reconnect, DC, ride-through, batt-access
            + list(range(1251, 1278, 2))  # detailed compliance sections
        ):
            info = CATALOG.get(cmd)
            key = info.name if info else f"cmd_{cmd}"
            try:
                compliance[key] = self.call(cmd)
            except TimeoutError:
                pass
        result["compliance_sections"] = compliance
        return result

    def mode_config(self) -> dict[str, Any]:
        """Active mode config: runingMode, modeChoose, name (cmd 1403 -> 1404).
        Cloud equivalent: get_mode()"""
        return self.call(Cmd.MODE_CONFIG)

    def mode_soc(self) -> dict[str, Any]:
        """Reserved SoC % per mode: selfMinSoc, selfMaxSoc, touMinSoc, touMaxSoc (cmd 1405 -> 1406).
        Cloud equivalent: get_all_mode_soc()"""
        return self.call(Cmd.MODE_SOC)

    def tou_schedule(self) -> dict[str, Any]:
        """TOU schedule: touStrategy, workday/weekend flags (cmd 1407 -> 1408).
        Cloud equivalent: get_gateway_tou_list()"""
        return self.call(Cmd.TOU_SCHEDULE)

    def der_comms(self) -> dict[str, Any]:
        """DER communication config (cmd 1205 -> 1206).

        ``sunsMdEn`` = SunSpec Modbus interface toggle (Modbus TCP on ``ip``/``port``,
        default 502). ``enable``/``status2030_5``/``uri``/``lfdi``/``sfdi``/``pin`` =
        IEEE 2030.5 (SEP2) client config.
        """
        return self.call(Cmd.DER_COMMS)

    def debug_mode(self) -> dict[str, Any]:
        """Read Debug Mode (cmd 1821 -> 1822). ``{"enable": 1}`` when on, ``0`` when off.

        This is the installer app's **Tools -> Debug Mode** (Commissioning Guide AU & NZ,
        App v2.23.0, 2026-09-30, p.48), confirmed by write and read-back on one site
        (aGate X-01-AU, IBG V12R02B60D00, 2026-10-23).
        """
        return self.call(Cmd.DEBUG_MODE, {"opt": 0})

    def set_debug_mode(self, on: bool) -> dict[str, Any]:
        """Turn Debug Mode on or off (cmd 1821 opt:1) and VERIFY by reading it back.

        .. danger::

           **Turning Debug Mode ON stops normal battery operation.** Measured on the
           reference site (aGate X-01-AU, IBG V12R02B60D00) at 22:57 AEDT on 2026-10-23:
           self-consumption discharge stopped (battery 234 W to about -42 W), the house
           moved to the grid (about 245 W), and ``1301`` ``run_status`` went 2 -> 0.
           Normal discharge resumed when it was turned off again. Do not leave a site in
           Debug Mode.

        What Debug Mode unlocks is only partly established. A ``1701`` grid-cap write
        STORED with it on, where the same write with it off on earlier firmware did not —
        but whether that is Debug Mode or the newer firmware has not been separated, and
        whether a stored cap is ENFORCED is untested. Reserve-SoC writes (1726/1405/1727)
        do not apply either way.

        Returns the reply plus ``verified`` (the read-back matched) and ``enable``. A
        write that is acknowledged but does not read back returns ``verified: False``
        rather than raising — on this protocol ``result: 0`` is not proof.
        """
        from .transport import TransportError
        want = 1 if on else 0
        reply = self.call(Cmd.DEBUG_MODE, {"opt": 1, "enable": want})
        if reply.get("result") not in (0, None):
            raise TransportError(
                f"aGate rejected debug_mode write: result={reply.get('result')} "
                f"reason={reply.get('reason')} (sent enable={want})"
            )
        after = self.debug_mode()
        got = after.get("enable")
        return {**reply, "enable": got, "requested": want,
                "verified": got == want, "read_back": after}

    def set_der_comms(self, *, sunspec_modbus: bool | None = None,
                      sep2: bool | None = None) -> dict[str, Any]:
        """Write DER comms config (cmd 1205 opt:1) via full-block read-modify-write.

        ``sunspec_modbus`` toggles ``sunsMdEn``; ``sep2`` toggles the 2030.5 ``enable``
        field. ``None`` leaves a field unchanged. Reads the full block and writes it all
        back (the aGate rejects partial frames). Returns the reply plus ``prior_der_comms``
        (for revert).

        **This does NOT self-verify.** The write is asymmetric and cloud-independent, so
        correctness must be confirmed at the *interface* level by the caller — the actual
        `:502` service for Modbus, or ``status2030_5``/``lfdi`` for 2030.5 — NOT by reading
        the config field back (a `result:0` reply and a changed flag are not proof).
        """
        from .transport import TransportError
        prior = self.der_comms()
        prior_block = {k: v for k, v in prior.items()
                       if k not in ("opt", "result", "reason")}
        block = dict(prior_block)
        if sunspec_modbus is not None:
            block["sunsMdEn"] = 1 if sunspec_modbus else 0
        if sep2 is not None:
            block["enable"] = 1 if sep2 else 0
        reply = self.call(Cmd.DER_COMMS, {"opt": 1, **block})
        if reply.get("result") not in (0, None):
            raise TransportError(
                f"aGate rejected der_comms write: result={reply.get('result')} "
                f"reason={reply.get('reason')} (sent {block})"
            )
        return {"prior_der_comms": prior_block, **reply}

    def smart_circuit_meter(self) -> dict[str, Any]:
        """Smart-circuit live metering: V/I/P/energy per circuit (cmd 1411 -> 1412)."""
        return self.call(Cmd.SMART_CIRCUIT_METER)

    def ibg_run_status(self) -> dict[str, Any]:
        """IBG run status: ibgRunStatus, name, energyMode (cmd 1707 -> 1708).
        Cloud equivalent: get_runtime_data()"""
        return self.call(Cmd.IBG_RUN_STATUS)

    def relay_status(self) -> dict[str, Any]:
        """Relay adhesion/open status (cmd 1709 -> 1710).
        Cloud equivalent: get_power_info()"""
        return self.call(Cmd.RELAY_STATUS)

    def battery_inhibit(self) -> dict[str, Any]:
        """Battery charge-inhibit SoC thresholds: inhSocNormal, inhSocCold (cmd 1801 -> 1802)."""
        return self.call(Cmd.BATTERY_INHIBIT)

    def ibg_state(self) -> dict[str, Any]:
        """IBG DSP/main state, firmware, uptime (cmd 1827 -> 1828)."""
        return self.call(Cmd.IBG_STATE)

    def event_block(self) -> dict[str, Any]:
        """Indexed event/data block (cmd 1829 -> 1830)."""
        return self.call(Cmd.EVENT_BLOCK)

    def battery_modules(self) -> dict[str, Any]:
        """Battery module list: devNum, devMap[{id, devSN}] (cmd 1831 -> 1832)."""
        return self.call(Cmd.BATTERY_MODULES)

    # -- per-device reads (require an `id` selector) -------------------------
    # `id` comes from device_check (1105) / battery_modules (1831) devMap[].id.
    # Without it the aGate replies result=1 reason=-1 with empty arrays — which
    # reads as "no data here" but actually means "you didn't say which device".

    def device_check(self) -> dict[str, Any]:
        """Device list + check state (cmd 1105 -> 1106): devMap[{id, devSN, checkResult}]."""
        return self.call(Cmd.DEVICE_CHECK)

    def agate_serial(self) -> dict[str, Any]:
        """aGate serial (cmd 1123 -> 1124)."""
        return self.call(Cmd.AGATE_SERIAL)

    def device_ids(self) -> list[int]:
        """Selector ids for the per-device reads, from device_check/battery_modules."""
        ids: list[int] = []
        for source in (self.device_check, self.battery_modules):
            try:
                entries = source().get("devMap") or []
            except (TransportError, OSError, TimeoutError, ValueError):
                continue
            for entry in entries:
                if isinstance(entry, dict) and isinstance(entry.get("id"), int):
                    if entry["id"] not in ids:
                        ids.append(entry["id"])
            if ids:
                break
        return ids or [1]

    def energy_history(self, date: str | None = None) -> dict[str, Any]:
        """One day of quarter-hour energy history (cmd 1303 -> 1304).

        ``date`` must be ``YYYY-MM-DD`` (defaults to today). The data lives **on
        the aGate**, not the cloud — a rolling window of roughly 105 days. Older
        dates come back with ``sno: 0`` and empty arrays rather than an error.

        The reply carries 96 quarter-hour points, seven ``kwh_*`` daily totals,
        and per-tariff splits: for each channel in ``catalog.ENERGY_CHANNELS``,
        ``sharp + peak + flat + valley`` sums to that channel's total.
        """
        if date is None:
            import datetime as _dt
            date = _dt.date.today().isoformat()
        return self.call(Cmd.ENERGY_HISTORY, {"opt": 0, "date": date})

    def tou_blocks(self, day_type: str = "workday") -> list:
        """TOU schedule (1407) decoded into ordered tariff blocks."""
        from . import energy as _energy
        return _energy.decode_tou(self.tou_schedule(), day_type)

    def energy_rollup(self, period: str = "month", date: "str | None" = None,
                      **kwargs):
        """Aggregate daily history (1303) into a week/month/year/total rollup.

        The aGate serves one day per request and has no rollup call of its own,
        so this fetches the days in the period and sums them. Retention is a
        rolling ~105 days, so longer periods come back partial — the result
        carries its own coverage rather than presenting a short sum as complete.
        """
        import datetime as _dt

        from . import energy as _energy

        target = (_dt.date.fromisoformat(date) if date else _dt.date.today())
        return _energy.rollup(lambda d: self.energy_history(d), period, target,
                              **kwargs)

    def battery_cells(self, dev_id: int = 1) -> dict[str, Any]:
        """Per-cell BMS telemetry for one battery (cmd 1705 -> 1706).

        The local equivalent of the cloud's ``get_bms_info()``: ``batVolt`` is a
        per-cell voltage array (mV) and ``batTemp`` a per-cell temperature array
        (degC), alongside pack totals, SoC/SoH and ``alarmLevel``.
        """
        return self.call(Cmd.BATTERY_CELLS, {"opt": 0, "id": dev_id})

    def power_electronics(self, dev_id: int = 1) -> dict[str, Any]:
        """Per-device inverter / DC-bus electrical detail (cmd 1703 -> 1704)."""
        return self.call(Cmd.POWER_ELECTRONICS, {"opt": 0, "id": dev_id})

    def device_firmware(self, dev_id: int = 1) -> dict[str, Any]:
        """Per-device serials + firmware versions (cmd 1833 -> 1834)."""
        return self.call(Cmd.DEVICE_FIRMWARE, {"opt": 0, "id": dev_id})

    def device_states(self, dev_id: int = 1) -> dict[str, Any]:
        """Per-device DSP/main/PE/BMS state block (cmd 1835 -> 1836)."""
        return self.call(Cmd.DEVICE_STATES, {"opt": 0, "id": dev_id})

    def generator(self) -> dict[str, Any]:
        """Generator + scheduled grid-charge configuration (cmd 1901 -> 1902)."""
        return self.call(Cmd.GENERATOR)

    def accessories(self) -> dict[str, Any]:
        """Generator and V2L state as this firmware reports it. Read-only.

        Detects from the keys the aGate returns, not from a firmware table:

        - ``installed`` is ``True``/``False`` from the flag, or ``None`` when this
          firmware does not report it ("not reported" is not "not installed").
        - Labels (``mode``, ``start_control``) come from app-driven mapping on one site
          (V12R02B60D00, 2026-11-26); values outside it are ``None`` with the raw value
          beside them.
        - Measurement fields are returned raw under ``metrics_raw``: no meaning is
          established for them.

        This library does not say which accessory hardware is fitted, nor how to
        install one; the flags are the app's settings as read.
        """
        fw = self.firmware()
        gen = self.generator()
        pf = self.power_flow()

        g_inst = _flag(gen, "genEn")
        windows = {
            n: {"enabled": _flag(gen, f"charge{n}En"),
                "start": gen.get(f"charge{n}StartTime"),
                "end": gen.get(f"charge{n}EndTime")}
            for n in (1, 2, 3) if f"charge{n}En" in gen
        }
        generator = {
            "installed": g_inst,
            "mode": GENERATOR_MODE_LABELS.get(gen.get("mode")),
            "mode_raw": gen.get("mode"),
            "start_control": GENERATOR_START_CONTROL_LABELS.get(gen.get("gridVoltCheck")),
            "start_control_raw": gen.get("gridVoltCheck"),
            "soc_start_below": gen.get("genStartElec"),
            "soc_stop_above": gen.get("genCloseElec"),
            "start_delay": gen.get("startDelTime"),
            "windows": windows,
            "exercise": {k: gen.get(k) for k in
                         ("oilmanoEn", "manoFre", "manoDate", "manoStartTime", "manoTime")
                         if k in gen},
            "model": gen.get("genModel"),
            "rated_power": gen.get("genRatedPower"),
            "metrics_raw": {
                "1901": {k: gen[k] for k in GENERATOR_METRIC_KEYS_1901 if k in gen},
                "1301": {k: pf[k] for k in GENERATOR_METRIC_KEYS_1301 if k in pf},
                "note": METRICS_NOTE,
            },
        }

        v2l_1901 = {k: v for k, v in gen.items() if k.lower().startswith("v2l")}
        v2l_1301 = {k: v for k, v in pf.items() if k.lower().startswith("v2l")}
        reported = bool(v2l_1901 or v2l_1301)
        v2l_flag = (_flag(gen, "v2LModeEnable") if "v2LModeEnable" in gen
                    else _flag(pf, "v2lModeEnable"))
        v2l = {
            "reported": reported,
            "installed": v2l_flag if reported else None,
            "raw": {"1901": v2l_1901, "1301": v2l_1301},
            "note": "values other than the installed flag: " + METRICS_NOTE,
        }
        return {
            "generator": generator,
            "v2l": v2l,
            "source": {"IBG_VER": fw.get("IBG_VER"), "protocolVer": fw.get("protocolVer"),
                       "SyHdVersion": fw.get("SyHdVersion"),
                       "generator": "1901", "v2l": "1901+1301", "metrics": "1901+1301"},
        }

    # -- writes (control) ----------------------------------------------------
    # Verified on aGate X over LAN TCP/9000 (2026-06-19). See catalog.WRITES.

    def resolve_mode_id(self, mode: int | str) -> int:
        """Accept a programme id (int / digit-string), a full mode name, or a
        short alias and return the id :meth:`set_mode` would write (#16).

        Public so a caller can know the target id before writing, for example to poll
        ``mode_list()["current_id"]`` until it matches. A name or alias costs one 1725
        read; a digit string costs nothing.

        Resolution order:

        1. Raw integer / digit string → used directly as the programme id.
        2. Exact mode name match (case-insensitive).
        3. ``scheduling_type`` lookup — the preferred alias path. On the reference
           aGate it reads TOU=1 / Self=2 / Backup=3, the same numbers as the cloud's
           ``workMode`` for those three, and is independent of site-specific tariff
           names like ``'Ausgrid EA11 TOU'``. It is **not** ``workMode`` in general:
           Smart Energy Dispatch reads ``scheduling_type`` 5 locally and ``workMode`` 7
           in the cloud (measured 2026-12-03/04, V12R02B65D00, #77). Selecting it
           locally is not supported: SED is orchestrated by the cloud (owner,
           2026-12-12, #77), which supplies its dispatch plan and reserve.
        4. Substring fallback (legacy) — for callers who pass a raw tariff name such as
           ``'Ausgrid EA11 TOU'`` that contains the alias as a substring.

        Aliases (shared with franklinwh-modbus / -cloud)::

            tou / time_of_use / timeofuse  →  scheduling_type 1
            self / self_consumption / sc   →  scheduling_type 2
            backup / emergency / emergency_backup  →  scheduling_type 3
        """
        s = str(mode).strip()
        if s.isdigit():
            return int(s)
        key = s.lower().replace("-", "_").replace(" ", "_")
        needle = _MODE_ALIASES.get(key, s).lower()
        modes = self.mode_list().get("list", [])

        # 1. Exact name match.
        for m in modes:
            if str(m.get("name", "")).lower() == s.lower():
                return int(m["id"])

        # 2. scheduling_type match — site-agnostic, preferred over substring.
        stype = _NEEDLE_SCHEDULING_TYPE.get(needle)
        if stype is not None:
            for m in modes:
                if m.get("scheduling_type") == stype:
                    return int(m["id"])

        # 3. Substring fallback — handles raw tariff names (e.g. 'Ausgrid EA11 TOU').
        for m in modes:
            if needle in str(m.get("name", "")).lower():
                return int(m["id"])

        raise ValueError(
            f"unknown mode {mode!r}; "
            f"available: {[m.get('name') for m in modes]}"
        )

    def set_mode(self, mode: int | str) -> dict[str, Any]:
        """Set the active operating mode (1727 opt:3).

        ``mode`` accepts, in order of preference:

        - A canonical alias: ``tou``, ``self`` / ``sc``, ``backup`` / ``emergency``.
          Resolved via ``scheduling_type`` — works on any site regardless of the
          local tariff name.
        - An exact mode name: ``"Self-Consumption"``, ``"Ausgrid EA11 TOU"``, etc.
        - A site-specific programme id (int or digit string): ``85232``, ``29287``.

        Returns the 1728 reply plus ``requested_id``, the programme id that was written
        (#16). The switch is confirmed when ``mode_list()["current_id"]`` equals it; that
        also holds when the mode was already active, where "current_id changed" would not.
        An accepted write is not a confirmed switch.
        """
        target = self.resolve_mode_id(mode)
        reply = dict(self.call(Cmd.MODE_PAGE, {"opt": 3, "current_id": target}))
        reply["requested_id"] = target
        return reply

    #: Kept for callers of the old private name; use :meth:`resolve_mode_id`.
    _resolve_mode_id = resolve_mode_id

    def set_offgrid(self, on: bool, soc: int = 5) -> dict[str, Any]:
        """Go off-grid (``on=True``) or reconnect (``on=False``); ``soc`` = floor
        SoC % to hold while islanded (1723 opt:1)."""
        return self.call(Cmd.OFFGRID,
                         {"opt": 1, "offgridSet": 1 if on else 0, "offgridSoc": int(soc)})

    # -- generator (1901) ----------------------------------------------------
    # HARDWARE-VERIFIED 2026-09-14: operating windows, the exercise schedule and the
    # generator SoC thresholds all apply and read back. This is in deliberate
    # contrast to the smart-circuit SCHEDULE (see set_circuit_schedule), which the
    # same gateway accepts and discards — do not generalise from one to the other.
    GENERATOR_WRITABLE = (
        "genEn", "manuSw", "genRatedPower", "genModel", "genOptiPPoint",
        "startDelTime", "genStartElec", "genCloseElec", "gridVoltCheck",
        "oilmanoEn", "manoFre", "manoDate", "manoStartTime", "manoTime", "manoManExit",
        "charge1En", "charge1StartTime", "charge1EndTime",
        "charge2En", "charge2StartTime", "charge2EndTime",
        "charge3En", "charge3StartTime", "charge3EndTime",
    )

    #: The keys :meth:`set_generator` writes back: the 1902 block as it was on
    #: V12R02B30D06, where this write path was hardware-verified (2026-09-14), less the
    #: reply envelope. Anything else the firmware adds is read but NOT written back --
    #: V12R02B60D00 added eight V2L keys (v2LModeEnable, v2LModeCtrl, v2LRunState, ...),
    #: and writing those back has never been tested (BACKLOG DEF-SETGEN-ECHOES-V2L).
    GENERATOR_BLOCK_KEYS = (
        "genEn", "gridVoltCheck", "mode", "genModel", "genRatedPower", "genOptiPPoint",
        "startDelTime", "genStartElec", "genCloseElec", "genStat", "manuSw", "power",
        "curr", "volt", "freq", "genpowerGen",
        "charge1En", "charge1StartTime", "charge1EndTime",
        "charge2En", "charge2StartTime", "charge2EndTime",
        "charge3En", "charge3StartTime", "charge3EndTime",
        "oilmanoEn", "manoFre", "manoDate", "manoStartTime", "manoTime", "manoManExit",
    )

    def set_generator(self, **changes: Any) -> dict[str, Any]:
        """Change generator settings (1901 opt:1) by full-block read-modify-write.

        The aGate rejects partial frames on some commands, so the whole block is read,
        patched and written back — which also preserves the operating windows when you
        are only touching a threshold, and vice versa.

        Self-verifying: re-reads 1901 and reports ``ok`` only when every requested field
        reads back as asked. ``result:0`` alone is NOT treated as success — on this
        firmware some commands accept a frame and silently ignore it.

        Only :attr:`GENERATOR_BLOCK_KEYS` are written back. Keys a newer firmware adds
        (the V2L block on V12R02B60D00) are left out of the write and listed in
        ``withheld``, so changing a generator setting never rewrites them.

        Raises :class:`AccessoryNotInstalled`, before anything is sent, when ``genEn``
        does not read 1 -- unless the change is to ``genEn`` itself.

        Returns ``{ok, result, requested, before, after, confirmed, mismatched, withheld}``.
        """
        unknown = set(changes) - set(self.GENERATOR_WRITABLE)
        if unknown:
            raise ValueError(f"not writable on 1901: {sorted(unknown)}")

        prior = self.generator()
        # Owner's rule (2026-11-27): no writes to an accessory that is not installed.
        # genEn itself is exempt -- it is the flag, and gating it would make it unsettable.
        if "genEn" not in changes and prior.get("genEn") != 1:
            raise AccessoryNotInstalled("generator", "genEn", prior.get("genEn"))
        block = {k: prior[k] for k in self.GENERATOR_BLOCK_KEYS if k in prior}
        withheld = sorted(k for k in prior
                          if k not in block and k not in ("opt", "result", "reason"))
        before = {k: prior.get(k) for k in changes}
        block.update(changes)
        block["opt"] = 1
        reply = self.call(Cmd.GENERATOR, block)

        post = self.generator()
        after = {k: post.get(k) for k in changes}
        mismatched = {k: {"requested": v, "actual": after.get(k)}
                      for k, v in changes.items() if after.get(k) != v}
        return {
            "ok": bool(reply.get("result") == 0 and not mismatched),
            "result": reply.get("result"),
            "requested": dict(changes),
            "before": before,
            "after": after,
            "confirmed": not mismatched,
            "mismatched": mismatched,
            "withheld": withheld,
        }

    def set_generator_window(self, window: int, enabled: bool,
                             start: str | None = None,
                             end: str | None = None) -> dict[str, Any]:
        """Set one of the generator's three operating windows (``HH:MM``).

        FranklinWH documents up to 3 non-overlapping periods with at least a 1-minute
        gap; overlap is NOT enforced here because the caller may be editing them one at
        a time, so validate across windows before calling if that matters.
        """
        if window not in (1, 2, 3):
            raise ValueError(f"window must be 1, 2 or 3 (got {window!r})")
        changes: dict[str, Any] = {f"charge{window}En": 1 if enabled else 0}
        if start is not None:
            changes[f"charge{window}StartTime"] = _validate_hhmm(start)
        if end is not None:
            changes[f"charge{window}EndTime"] = _validate_hhmm(end)
        return self.set_generator(**changes)

    def set_generator_exercise(self, enabled: bool | None = None,
                               every_days: int | None = None,
                               day: int | None = None,
                               start: str | None = None,
                               minutes: int | None = None) -> dict[str, Any]:
        """Set the generator maintenance/exercise run (``oilmanoEn``/``mano*``)."""
        changes: dict[str, Any] = {}
        if enabled is not None:
            changes["oilmanoEn"] = 1 if enabled else 0
        if every_days is not None:
            changes["manoFre"] = int(every_days)
        if day is not None:
            changes["manoDate"] = int(day)
        if start is not None:
            changes["manoStartTime"] = _validate_hhmm(start)
        if minutes is not None:
            changes["manoTime"] = int(minutes)
        if not changes:
            raise ValueError("nothing to change")
        return self.set_generator(**changes)

    def set_generator_soc(self, start_below: int, stop_above: int) -> dict[str, Any]:
        """Generator auto start/stop SoC thresholds (``genStartElec``/``genCloseElec``)."""
        start_below, stop_above = int(start_below), int(stop_above)
        if not 0 <= start_below <= 100 or not 0 <= stop_above <= 100:
            raise ValueError("SoC thresholds must be 0..100")
        if stop_above <= start_below:
            raise ValueError(
                f"stop_above ({stop_above}) must exceed start_below ({start_below})")
        return self.set_generator(genStartElec=start_below, genCloseElec=stop_above)

    def set_circuit_schedule(self, circuit: int, slots: list[str],
                             enabled: list[int]) -> dict[str, Any]:
        """Attempt to write a smart-circuit schedule (1409 opt:1). **Usually a no-op.**

        HARDWARE-TESTED 2026-09-14 on a live aGate (FW V12R02B30D06): this does NOT
        work. Five payload shapes were tried on circuit 2 — full block; with the
        ``SwXMsgType`` target selector; with ``SwXAtuoEn=1``; with ``SwXFreq=1``; and a
        partial frame carrying only the schedule fields. All returned ``result:0`` and
        changed nothing. Writing the schedule through 1401 (the command actually *named*
        ``smart_circuit_schedule``) is refused outright with ``result:1 reason:-2``.

        The control rules out the transport: an on/off write via :meth:`set_smart_circuit`
        on the same command and circuit applied and read back correctly moments later.
        So the schedule fields specifically are ignored — the signature of a cloud-owned
        setting, as with 1405 ``mode_soc``. Note this is NOT true of the generator
        schedule: 1901 windows write fine (:meth:`set_generator_window`).

        Kept because it is harmless and self-verifying, and may behave differently on
        other firmware. ``discarded`` is True for the accepted-but-ignored case so
        ``result:0`` can never be mistaken for success.
        """
        if circuit not in (1, 2, 3):
            raise ValueError(f"circuit must be 1, 2 or 3 (got {circuit!r})")
        if len(slots) != 4 or len(enabled) != 4:
            raise ValueError("slots and enabled must each have 4 entries")

        prior = self.smart_circuits()
        block = {k: v for k, v in prior.items()
                 if k not in ("opt", "result", "reason")}
        before = {"time": prior.get(f"Sw{circuit}Time"),
                  "enabled": prior.get(f"Sw{circuit}TimeEn")}

        for i in (1, 2, 3):
            if f"Sw{i}MsgType" in block:
                block[f"Sw{i}MsgType"] = 0
        block[f"Sw{circuit}MsgType"] = 1
        block[f"Sw{circuit}Time"] = list(slots)
        block[f"Sw{circuit}TimeEn"] = list(enabled)
        block[f"Sw{circuit}TimeSet"] = [1, 0, 1, 0]
        block["opt"] = 1
        reply = self.call(Cmd.SMART_CIRCUITS, block)

        post = self.smart_circuits()
        after = {"time": post.get(f"Sw{circuit}Time"),
                 "enabled": post.get(f"Sw{circuit}TimeEn")}
        confirmed = after["time"] == list(slots) and after["enabled"] == list(enabled)
        accepted = reply.get("result") == 0
        return {
            "ok": bool(accepted and confirmed),
            "result": reply.get("result"),
            "circuit": circuit,
            "before": before,
            "after": after,
            "confirmed": confirmed,
            "discarded": bool(accepted and after == before and not confirmed),
            "note": ("schedule writes are silently discarded on FW V12R02B30D06; "
                     "read the schedule locally, change it in the app"),
        }

    def set_smart_circuit(self, circuit: int, on: bool) -> dict[str, Any]:
        """Turn a smart circuit on/off (cmd 1409 opt:1) via full-block read-modify-write.

        Mirrors the cloud ``set_smart_circuit_state`` recipe, translated to the local
        1409 block: read the current smart-circuit config, set every ``Sw{i}MsgType`` to
        0 then flag only ``Sw{circuit}MsgType=1`` (target this circuit), set
        ``Sw{circuit}Mode = 1|0`` and ``Sw{circuit}ProLoad = Mode ^ 1``, and write the
        whole block back (the aGate rejects partial frames).

        Self-verifying: re-reads 1409 and only reports ``ok`` when the read-back
        ``Sw{circuit}Mode`` confirms the request. A ``result:0`` reply is NOT taken as
        proof — if the read-back does not match, ``ok`` is False and ``note`` flags that a
        delayed apply is possible. Raises on transport error.

        Returns ``{ok, result, circuit, requested, before, after, confirmed[, note]}``.
        """
        if circuit not in (1, 2, 3):
            raise ValueError(f"circuit must be 1, 2 or 3 (got {circuit!r})")
        requested = 1 if on else 0

        prior = self.smart_circuits()
        block = {k: v for k, v in prior.items()
                 if k not in ("opt", "result", "reason")}
        before = block.get(f"Sw{circuit}Mode")

        for i in (1, 2, 3):
            if f"Sw{i}MsgType" in block:
                block[f"Sw{i}MsgType"] = 0
        block[f"Sw{circuit}MsgType"] = 1
        block[f"Sw{circuit}Mode"] = requested
        block[f"Sw{circuit}ProLoad"] = requested ^ 1

        block["opt"] = 1
        reply = self.call(Cmd.SMART_CIRCUITS, block)

        after = self.smart_circuits().get(f"Sw{circuit}Mode")
        confirmed = after == requested
        out: dict[str, Any] = {
            "ok": bool(reply.get("result") == 0 and confirmed),
            "result": reply.get("result"),
            "circuit": circuit,
            "requested": requested,
            "before": before,
            "after": after,
            "confirmed": confirmed,
        }
        if reply.get("result") == 0 and not confirmed:
            out["note"] = ("device acked (result:0) but read-back Sw%dMode=%r != "
                           "requested %d — NOT confirmed; a delayed apply is possible, "
                           "re-read before trusting." % (circuit, after, requested))
        return out

    def reboot(self) -> dict[str, Any]:
        """Reboot the aGate (cmd 1721 opt:1, ``reboot`` in the full block).

        DESTRUCTIVE. Reads the full device-control block first and writes it back with
        ``reboot=1`` (the aGate rejects partial frames with ``result:1``). The gateway
        drops the connection while it restarts, so a missing reply / dropped socket here
        is *expected* and returns ``{"dropped": True}`` rather than raising. On boot the
        aGate reloads saved config (e.g. re-binds Modbus :502 if ``sunsMdEn=1`` —
        verified live 2026-07-25).
        """
        from .transport import TransportError
        try:
            prior = self.call(Cmd.DEVICE_CONTROL)          # {reboot, reset, update}
            block = {k: v for k, v in prior.items()
                     if k not in ("opt", "result", "reason")}
            block["reboot"] = 1
            reply = self.call(Cmd.DEVICE_CONTROL, {"opt": 1, **block})
            return {"dropped": False, **reply}
        except (TransportError, TimeoutError, OSError) as e:
            return {"dropped": True, "detail": str(e)}

