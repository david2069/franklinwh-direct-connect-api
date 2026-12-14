# FranklinWH aGate Local Broker Protocol

Reverse-engineered from packet captures of an aGate X (gateway serial
`<SERIAL>`). This documents the **Direct-Connection** channel on
**TCP/9000**, which is distinct from the cloud `sendMqtt` REST relay.

**Connection model.** The aGate broadcasts its own WiFi hotspot (SSID
`AP_<serial-suffix>`) and listens on TCP/9000 there. The
mobile app joins the hotspot and connects to the gateway's AP-side IP
(`10.100.1.1` in the capture) on 9000. In the capture the client `10.100.1.81`
is the **phone** and `10.100.1.1:9000` is the **aGate**; this library plays the
phone's (client) role.

## Two layers, don't confuse them

| | Cloud `sendMqtt` (franklinwh-cloud) | Local broker (this repo) |
|---|---|---|
| Transport | HTTPS `POST /hes-gateway/.../sendMqtt` | Raw TCP, single long-lived socket |
| Envelope | Plaintext JSON | JSON header + position-ciphered body |
| `cmdType` space | `203, 211, 311, 317, 327, 335, 337, 339, 341, 353` | `1101–1120, 1201/2, 1301/2, 1409/10, 1701/2, 1723–1728, 1829/30, 1903/4` |

Both share the same JSON envelope (`type/timeStamp/snno/len/crc/dataArea`) and the
same `equipNo`. The local codes are a different numbering scheme — the cloud
`sendMqtt` catalog (`203, 211, 311, …`) is documented in
[`franklinwh-cloud/docs/MQTT_CMD_CATALOG.md`](https://github.com/david2069/franklinwh-cloud/blob/main/docs/MQTT_CMD_CATALOG.md).

**Shared field vocabulary.** Although the `cmdType` spaces differ, the *payload
fields* align across both channels. The most useful one is `run_status` (below):
the local `1301` `run_status` and the cloud `runtimeData.run_status` carry the
**same integer enum**, so an integration can normalise to one status model
regardless of transport — with one caveat: being in the enum does not mean the local
channel ever emits that value. See the VPP warning under
[`run_status` vs `mode`](#power_flow-1301-run_status-vs-mode-dont-confuse-them).

## Frame format

A frame is one JSON object. The header is transmitted in cleartext; everything
from `"type"` onward is obfuscated:

```
{"cmdType":<N>,"equipNo":"<E>",   <- cleartext header
"type":<t>,"timeStamp":<ts>,"snno":<s>,"len":<L>,"crc":"<C>","dataArea":{...}}
\------------------------- ciphered region, i = 0 at first byte ----------------/
```

| Field | Meaning |
|-------|---------|
| `cmdType` | command code; odd = request, reply is `cmdType + 1` |
| `equipNo` | gateway serial; `"00000000"` in the pre-login `1101` |
| `type` | message type (0 in observed traffic) |
| `timeStamp` | Unix seconds |
| `snno` | monotonic per-session sequence number |
| `len` | byte length of the compact `dataArea` JSON string |
| `crc` | CRC32 (zlib) of the `dataArea` string, 8 uppercase hex digits |
| `dataArea` | command payload object |

## Cipher

Symmetric position-based additive cipher (no key):

```
encrypt: c[i] = (p[i] + seed + i) mod 256
decrypt: p[i] = (c[i] - seed - i) mod 256
```

**The seed is derived from the serial** in the `equipNo` header — it is not a constant
(`protocol.derive_seed`):

```
seed = (sum(utf8_bytes(equipNo)) + len(equipNo) + 29) mod 256
```

- `0xA5` is what that yields for the `1101` login's 8-character `"00000000"`.
- `0x3F` is what it yields for *one particular* 20-character gateway serial — the
  reference capture's. A serial that hashes differently has a different seed, so
  hardcoding `0x3F` mis-encodes every request **sent** to such a gateway; this library
  did that until it adopted the formula.

The formula is `voidstarr/franklinwh_local`'s finding (MIT), recovered from the
FranklinWH Android app's Dart AOT and confirmed here in that it reproduces both seeds
that had previously only been *observed* on the wire — verified offline:
`derive_seed("00000000") == 0xA5`.

The first plaintext byte is always `"` (`0x22`), so **decoding** never needs the formula
and is self-synchronizing: `seed = (firstCipherByte - 0x22) mod 256`. The library detects
the seed that way on decode, and derives it from `equipNo` on encode.

### Worked example

For a normal frame the ciphered region begins:

```
61 b4 ba b2 a8 66 7f 76 ...   ('a' = 0x61)
seed = 0x61 - 0x22 = 0x3F
p[0] = 0x61 - 0x3F - 0 = 0x22 = '"'
p[1] = 0xB4 - 0x3F - 1 = 0x74 = 't'   -> "type":...
```

## Command catalog

Odd code is the request; the reply is the next even code.

The table below is a **highlights subset**. The full catalog is **70 cmdTypes** and lives
in [`catalog.py`](https://github.com/david2069/franklinwh-direct-connect-api/blob/main/franklinwh_direct_connect_api/catalog.py);
print it, with per-command descriptions and cloud equivalents, with
`franklinwh-direct-connect catalog` (add `--json` for the machine-readable form). Omitted
here are the 25 `grid_*` compliance blocks, the per-device BMS reads and the energy
history — all of which are in that listing and in
[CLOUD_MAPPING.md](CLOUD_MAPPING.md).

| Request → Reply | Name | dataArea highlights |
|---|---|---|
| 1101 → 1102 | login | req `{opt, minProtocolVer}`; reply: a 27-key manifest — IBG_SN, FHP_SN, BMS_SN, PE_SN, all `*_VER`, the `*_HW_VER` lists (13 lists, 14 scalars on V12R02B60D00 — see below) |
| 1109 → 1110 | wifi_scan | nearby APs |
| 1111 → 1112 | wifi_config | wifi_SSID, **wifi_Pw**, ap_SSID, ap_Pw, wifi_Safety |
| 1113 → 1114 | connectivity | routerStatus, netStatus, awsStatus |
| 1117 → 1118 | network_interfaces | wifi/eth0 DHCP, MAC, IP, DNS, gateway |
| 1119 → 1120 | network_switches | eth0/eth1/wifi/4G on-off |
| 1201 → 1202 | time_location | time, timezone, DST, latitude, longitude, postcode |
| 1205 → 1206 | der_comms | installer "**Enable Modbus SunSpec**" (sunsMdEn, ip, port 502) + IEEE 2030.5/SEP2 (dcap2030_5, lfdi, sfdi, pin) — **write** with opt=1 (full-block RMW; delayed apply, see below) |
| 1301 → 1302 | power_flow | mode, run_status, p_uti, p_sun, p_gen, p_fhp, p_load, soc, t_amb, daily kWh |
| 1401 → 1402 | smart_circuit_schedule | per-switch schedule/timer: swXMode/AutoEn/Freq/TimeEn/TimeSet/Time (X=1..3) |
| 1409 → 1410 | smart_circuits | SwMerge, SwXName, SwXMode, SwXProLoad, SwXFreq, SwXTime (**write** with opt=1) |
| 1411 → 1412 | smart_circuit_meter | live SwXVolt/Curr, SWXExpPower/Energy, CarSW* (EV charger) |
| 1701 → 1702 | install_profile | electricSys, **electricSupply** (the supply/service amps), **airSwitchCur** (the air-switch rating — *not* the service amps), gridPhase*, solarInstallState, genRatePower, fhpRatePower, plus the grid power-plane limits |
| 1721 → 1722 | device_control | reboot, reset, update (maintenance; **destructive** if written) |
| 1723 → 1724 | offgrid | offgridSet (asked), offgridSoc, offgridState (actual — `1` off-grid, `2` grid-connected on V12R02B30D06; `0` was a write reply there, but a steady on-grid read on V12R02B65D00 — see `catalog.OFFGRID_STATE`) (**write** with opt=1) |
| 1725 → 1726 | mode_list | current_id, list[{id, name, reserved_soc, ...}] |
| 1727 → 1728 | mode_page | opt=3 + current_id **SETS the active mode**; else paging/keep-alive |
| 1829 → 1830 | event_block | num, data, level, startTime |
| 1901 → 1902 | generator | genEn/RatedPower/Start/CloseElec, genStat, chargeN windows |
| 1903 → 1904 | solar_pv | remoteSolarEn, PV1/PV2RatedPower, loadSolar* |

> **Probing note (2026-07):** a full read-only sweep of odd cmdTypes `1103–1909`
> confirmed the above. Reliable probing requires matching the reply as
> `response == request + 1` and treating the aGate's `9999` frame as a generic
> error/unsupported response — otherwise late frames on a flaky link get
> mis-paired (an earlier sweep mis-attributed fields to the wrong cmdTypes).
> `response_for()` now returns `request + 1` for un-catalogued odd requests so
> `call()` works while probing.
>
> **Unconfirmed cmdTypes** (respond `result:0` but with minimal/placeholder fields;
> purpose not yet confirmed against the installer app): `1207 {enable,mode}`,
> `1209 {enable}`, `1823 {powerOn,powerOff}`, `1825 {power}`. This matches
> `catalog.UNCONFIRMED` exactly. `1821 {enable}` was on this list until it was
> identified as **Debug Mode** and verified by write and read-back — see
> [Debug Mode (1821)](#debug-mode-1821-and-the-grid-power-plane-limits-1701) below.

#### The 1102 login manifest: which fields are lists

**Measured on the reference aGate, 2026-10-31** (`IBG_VER V12R02B60D00_260924`,
`protocolVer V1.12.02`, one read-only login; recorded in the 1101 entry of
[`catalog.py`](https://github.com/david2069/franklinwh-direct-connect-api/blob/main/franklinwh_direct_connect_api/catalog.py)).
The reply had 27 keys:

- **13 are lists:** `FHP_SN`, `PE_SN`, `BMS_SN`, `FPGA_VER`, `DCDC_VER`, `INV_VER`,
  `BMS_VER`, `BL_VER`, `TH_VER`, `PE_HW_VER`, `BMS_MAIN_HW_VER`, `BMS_BL_HW_VER`,
  `BMS_TH_HW_VER`.
- **14 are scalars:** `IBG_SN`, `IBG_VER`, `APP_VER`, `AWS_VER`, `SL_VER`, `METER_VER`,
  `protocolVer`, `FHP_NUM`, `SyHdVersion`, `deviceType`, `threePhasePvPower`, `opt`,
  `result`, `reason`.
- **There is no `SUNSPEC_FW` key.**

The key set is firmware-specific: the `V12R02B30D06_260304` capture had 23 keys, without
the four `*_HW_VER` lists ([FIRMWARE_MAP.md](FIRMWARE_MAP.md) §3).

**Still open: one entry per aPower.** That site has one aPower, and every list held one
element. That a list has one entry *per aPower* — and that entry *i* is the aPower that
`1833` addresses as `id` *i+1* — is not established; no multi-aPower site has been read.

`client.FIRMWARE_FIELDS` names the 24 fields `firmware()` passes through (everything above
except `opt`/`result`/`reason`), verbatim. **This library's emulator does not serve the
measured shape:** its manifest has 13 keys, serves `BMS_VER`, `INV_VER` and `DCDC_VER` as
strings rather than lists, and leaves out `SL_VER`, `FPGA_VER`, `BL_VER`, `TH_VER`,
`SyHdVersion`, `BMS_SN`, `PE_SN`, the four `*_HW_VER` lists, `deviceType` and
`threePhasePvPower` (checked against `SyntheticSite.login_manifest()` on `main` after
0.7.0). Test manifest parsing against the shapes above, not against the emulator.

### Writes (control) — the `opt` convention

Most config commands are **read with `opt:0`** and **written with `opt:1`** (the
same cmdType, with the setpoint fields filled in). Operating-mode selection is
the exception — it's an `opt:3` on the mode-page command. The aGate replies with
`opt/result/reason`. Confirmed by capturing the official app driving an aGate X
over TCP/9000 (2026-06-19); see `franklinwh_direct_connect_api.WRITES`.

| Action | Request | dataArea |
|---|---|---|
| **Set operating mode** | `1727` | `{opt:3, current_id:<id>}` — `id` from `mode_list` (e.g. `47522` Emergency Backup, `85232` Self-Consumption, `29287` TOU; **site-specific**) |
| **Go off-grid / reconnect** | `1723` | `{opt:1, offgridSet:1\|0, offgridSoc:<n>}` |
| **Smart circuit on/off** | `1409` | `{opt:1, Sw1Mode:1\|0, …}` |
| **DER comms (Modbus / 2030.5)** | `1205` | `{opt:1, sunsMdEn:1\|0, enable:1\|0, …full block}` — full-block RMW |
| **Reboot** | `1721` | `{opt:1, reboot:1, reset, update}` — full block; **destructive** |

### Write apply timing — some settings do NOT take effect immediately

A `result:0` reply means the write was *accepted*, **not that it has taken effect**.
Settings differ in *when* they apply, and this can be **firmware-dependent** — so always
verify at the interface/service level, polling over a short window, not once.

| Setting | cmdType | When it applies |
|---|---|---|
| Operating mode | `1727` | **Immediate** |
| Off-grid / reconnect | `1723` | **Immediate** |
| Smart circuit on/off | `1409` | **Immediate** |
| **SunSpec Modbus** (`sunsMdEn`) | `1205` | **Delayed (~seconds), firmware-dependent.** On FW `V12R02B30D06` it applies a few seconds after the write in *both* directions (no reboot); on older firmware OFF was immediate and **ON required a reboot** to bind `:502`. Verify by polling `:502`; use a reboot only if it doesn't converge. |
| IEEE 2030.5 enable | `1205` | On **registration** with a 2030.5/DERMS server (`status2030_5`/`lfdi`), not on the flag write. |
| Reserved SoC | `1405` | **No working local write found** — acknowledged and not persisted; research open. See below. |

> ⚠ **Some settings require a reboot to take effect** (historically the Modbus toggle on
> older firmware; possibly others not yet characterised). A reboot (`1721`) is
> **destructive** and can make the aGate **fail over to 4G and not auto-reconnect to
> WiFi** — never reboot unattended (it can strand the local API until someone is on-site).
> See `DEF-WIFI-RECONNECT` in [`BACKLOG.md`](https://github.com/david2069/franklinwh-direct-connect-api/blob/main/BACKLOG.md).

> **Reserved SoC `1405` is withheld** (not exposed as a command) — silently discarded
> locally (`result:0` but not persisted); set it via the cloud until a local path is found. See below and
> [`PROTOCOL_DESIGN_REQUIREMENTS.md`](https://github.com/david2069/franklinwh-direct-connect-api/blob/main/PROTOCOL_DESIGN_REQUIREMENTS.md).

> Not everything goes local: some settings (e.g. the smart-circuit **SoC cut-off**)
> returned "System Busy — try again later" over the broker, i.e. they still round-
> trip through the cloud. Mode / off-grid / circuit toggles complete locally.
>
> **Reserved SoC: no working local write found; research open (first recorded 2026-07-29).** The per-mode
> reserve appears only as a *read* field (`1726 reserved_soc`). Local writes tried
> (`1405`/`1725`/`1727`) ACK `result:0` but did not persist; the one dated full-block test
> with firmware recorded is `1405` on 2026-09-11, `V12R02B30D06`. Setting a
> reserve via the FranklinWH **cloud** API changed the **local** `1726` value within ~8 s
> (2026-07-29/30).
>
> **Retested on 2026-11-27, `V12R02B60D00_260924`, with Debug Mode off and on — negative.**
> A full 9-field `1405` block (`selfMinSoc` 0→12) and a full `1727` `opt:3` Self entry
> (`reserved_soc` 5→10) were each sent with Debug Mode (`1821`) off and then on. Every
> frame got `result:0` (the `1405` reply echoed 12), and nothing persisted: read back at
> +0, +5 and +15 s, `selfMinSoc` stayed 0 and `1726 reserved_soc` stayed 5. One run, one
> site, owner present; `1725` and the TOU reserve were not tried (BACKLOG
> `DEF-RESERVED-SOC-RESEARCH`, T-RESERVE-DEBUG result).
>
> **Set reserves via the cloud** (`franklinwh-cloud` `update_soc` /
> `POST hes-gateway/terminal/tou/updateSocV2`); read them locally with `mode --list`. (A SPAN PICS, revision not recorded, was cited as noting the
> reserve **resets on mode change**.)

#### Mode identity differs by channel — resolve by name

The broker's `1726` list gives each mode a **site-specific `id`** (used as
`current_id`) plus `name`, `reserved_soc`, `electricity_type`, and
`scheduling_type` — and **`scheduling_type` IS the cloud `workMode`** (TOU 1 /
Self 2 / Backup 3). What's *not* in the local reply is the modbus `oldIndex`,
which **disagrees with cloud** — register `15507` / `oldIndex` swaps TOU and
Backup:

| Mode | modbus `oldIndex` | cloud `workMode` |
|---|---|---|
| Emergency Backup | 1 | 3 |
| Self-Consumption | 2 | 2 |
| Time-of-Use | 3 | 1 |

So **resolve a mode by name, never by number** (`franklinwh_direct_connect_api.OPERATING_MODES`
holds this mapping; `set_mode` already matches by name/alias). A multi-channel
integration must map each channel separately — using the modbus number on the
cloud (or vice versa) silently selects the wrong mode.

For **display**, `franklinwh_direct_connect_api.mode_label(entry)` returns the canonical name
(via `scheduling_type`), overriding TOU's site-specific tariff name (e.g.
"Ausgrid EA11 TOU" → "Time-of-Use") the way the mobile app and FWHAI do.

Add new rows to `franklinwh_direct_connect_api/catalog.py` as more codes are observed.

### Debug Mode (1821), and the grid power-plane limits (1701)

**Debug Mode is `1821`.** It is the installer app's **Tools → Debug Mode**
(*Commissioning Guide AU & NZ, App v2.23.0, 2026-09-30, p.48*). `{"enable": 1}` is on,
`0` is off, and `opt: 1` writes it. Confirmed by write and read-back on **one** site
(aGate X-01-AU, IBG V12R02B60D00, 2026-10-23); it was `unknown_1821` until then.

!!! info "Whose measurement this is"

    The 2026-10-23 readings below are the **Direct Connect Bridge session's**, taken with
    the owner present and recorded on that repository's issue #311. This library did
    **not** verify them independently — it holds no capture of them and has run no 1821
    write of its own. The owner lifted a standing "never write 1821–1825" rule for
    **1821 only** for that test, as the same issue records; `1823` and `1825` remain
    never-write, and nothing here authorises writing them.

!!! danger "Turning Debug Mode on stops normal battery operation"

    Measured on that site at 22:57 AEDT: self-consumption discharge stopped (battery
    234 W → about −42 W), the house moved to the grid (about 245 W) and `1301`
    `run_status` went 2 → 0. Normal discharge resumed when it was turned off. Use
    `set_debug_mode()`, which verifies by reading `1821` back, and turn it off when you
    are finished.

!!! warning "`run_status` did not report Debug Mode — do not detect it that way"

    The table below labels `run_status` **8** "Debug Mode", which is the **cloud's**
    vocabulary, copied. The one local measurement contradicts it: with Debug Mode
    definitively on — `1821` `enable` read back `1`, and the owner confirmed the
    FranklinWH app showed Debug Mode — `run_status` read **0** ("Standby"), **not 8**.

    So anything deciding "is Debug Mode on" from `run_status == 8` would have missed this
    state entirely. Read `1821` `enable` instead (`client.debug_mode()`).

    **8 is not removed from the table.** One site on one firmware is not enough to call
    the cloud vocabulary wrong, and no reading has yet shown what *does* produce an 8.
    Both halves are recorded rather than quietly picking one.

#### Grid power-plane limits (1701)

`1701` carries `kwRatePower`, `gridSoftLimit`, `gridHardLimit` and — **on newer firmware
only** — `gridImportLimit` (−1 = unlimited).

!!! warning "The 1701 key set is firmware-dependent"
    `gridImportLimit` and `csipAuxFallbackExportLimit` are **absent** from all four `1702`
    replies captured on `V12R02B30D06_260304`, and **present** on `V12R02B60D00` (21 → 23
    keys, read 2026-11-26). Do not assume either key exists. What
    `csipAuxFallbackExportLimit` means is not established.

    `1102`, `1301` and `1901` changed their key sets over the same upgrade, on the same
    gateway with nothing swapped ([FIRMWARE_MAP.md](FIRMWARE_MAP.md) §3). **Treat a
    manifest or profile key set as firmware-specific, and record `IBG_VER` beside any key
    list you publish.** `franklinwh_direct_connect_api.keysets` publishes the recorded key
    sets per firmware.

Whether a write to the limits is **stored** depends on something that has not
yet been pinned down:

| condition | result | when |
| :--- | :--- | :--- |
| Debug Mode **on**, V12R02B60D00 | `opt:1` full block, `kwRatePower`/`gridSoftLimit` = 2000 → `result: 0`, **read back 2000/2000**; −1/−1 restored the same way | 2026-10-23 23:15 AEDT |
| Debug Mode **off**, earlier firmware | acknowledged, **not stored** (read back −1) | 2026-09-28 |
| Debug Mode **off**, V12R02B60D00 | **not tested** | — |

Three things follow, and they travel together or not at all:

1. **Debug Mode versus firmware is not separated.** Both changed between the two tests.
   Saying "Debug Mode makes 1701 writable" is one reading of two data points.
2. **Enforcement is untested.** Nobody has shown that a stored cap actually clamps a grid
   charge. Stored ≠ obeyed.
3. **Which field is enforced is unknown.** A raw read while `kwRatePower` and
   `gridSoftLimit` were stored at 2000 showed `gridImportLimit` still −1
   (2026-10-24 01:23 NZDT) — so the import limit is a *third* field, and which one the
   aGate honours cannot be inferred from the names.

One site, throughout. Reserve-SoC writes (`1405`, `1727`; `1726` is the reply that
*reads* the per-mode reserve) still do **not** apply, with Debug Mode on or off
(2026-11-27, V12R02B60D00; see the reserve note above).

#### What 1823 and 1825 might be

The guide's Debug Mode screen also offers an **aPower on/off** switch and a
**charge/discharge** control with a "Current power (kW)" value. `1823` returns
`{powerOn, powerOff}` and `1825` returns `{power}`, so the shapes line up — but that is a
**lead from a screenshot of a menu**, not a reading. Nobody has watched either value change
while the app was used. `1823` is additionally marked **do not write**: if it is the
software aPower switch, a successful write may shut the battery down.

### `power_flow` (1301): `run_status` vs `mode` — don't confuse them

The `1302` reply carries two easily-confused fields:

**`run_status`** — what the battery is *physically* doing. Same integer enum as
the cloud API's `runtimeData.run_status` (`franklinwh_cloud.const.RUN_STATUS`),
so the two channels agree. Available as `franklinwh_direct_connect_api.run_status_desc(code)`:

| `run_status` | Meaning |
|---|---|
| 0 | Standby (idle) |
| 1 | Charging |
| 2 | Discharging |
| 3, 4 | Reserved |
| 5 | Off-Grid Standby |
| 6 | Off-Grid Charging |
| 7 | Off-Grid Discharging |
| 8 | Debug Mode (Franklin remote-support session) — **but see the warning above: a measured Debug Mode read 0, not 8** |
| 9 | VPP mode — **defined in the enum, but not emitted by local `1301`; see below** |

!!! warning "Do not detect VPP from `run_status`"
    The table is the **cloud** enum (`franklinwh_cloud.const.RUN_STATUS`), reproduced in
    `catalog.RUN_STATUS` so both channels describe the same number the same way. That a
    value is in the enum is not evidence the local channel emits it.

    **Measured on the reference aGate, 2026-10-12, with a Modbus force-discharge active
    and the mobile app showing "VPP Mode":** `1301 run_status` stayed at `2`
    (Discharging), while `1707 ibgRunStatus` read `9` and the programme `name` went
    empty. So on the local channel the VPP test is `ibg_run_status.ibgRunStatus == 9`
    (with an empty `name`) — never `run_status == 9`. `run_status` keeps reporting the
    battery's direction, which under a force is still correct.

    Source: `docs/RUN_STATUS_AND_MODE.md` in the sibling
    [`franklinwh-direct-connect-bridge`](https://github.com/david2069/franklinwh-direct-connect-bridge)
    repository (formerly `franklinwh-local-bridge`) — **a claim relayed from that repository, not re-verified in this one.**
    One site, one firmware, one observation; and only a *Modbus*-originated force was
    tested. Whether a cloud/aggregator-originated VPP dispatch also sets `ibgRunStatus`
    to 9 is **unverified**. Values `3`, `4` and `8` likewise have no local sighting
    recorded here.

!!! note "Measured 2026-12-14: a local Modbus force reads as programme 9"
    Reference aGate, `V12R02B65D00`, one run each. The Direct Connect Bridge captured
    the replies and this repo read the capture files; the files are local, so the values
    are quoted here.

    | | Before | During the force | After Release |
    |---|---|---|---|
    | `1707` `ibgRunStatus` / `name` | `85232` / `"Self-Consumption"` | `9` / `""` | `85232` / `"Self-Consumption"` |
    | `1301` `mode` / `name` | `85232` / `"Self-Consumption"` | `9` / `""` | `85232` / `"Self-Consumption"` |
    | `1835` `ibgMainState` | `85232` | `9` | `85232` |

    - **Two force paths, same reading.** A force charge of 2000 W through the extension
      registers (16:14–16:17 AEDT; `17022` read `1` exactly while it ran) and a force
      discharge of 2000 W through SunSpec model 704 (18:31–18:33; `WSetEna` read `1`,
      `WSet` `2000`). Those Modbus values were read by the Bridge's Modbus client, not by
      this library. `1835` `ibgDspState`, `peState` and `bmsState` did not change during
      the force charge.
    - **The programme fields cannot tell a local force from a VPP.** Over Direct
      Connect, both forces look like programme 9. No cloud or aggregator VPP dispatch
      has been captured locally, so whether a real VPP reads any differently is
      **unknown**. To tell a local force apart, a Modbus client reads `17022` or
      `WSetEna`.
    - **`run_status` showed the battery's direction, not the force.** It read `1`
      throughout the force charge, but the battery was already charging from solar
      beforehand. In the force discharge it went `0` → `2`.
    - The battery and load figures after Release came from a load specific to the site
      (owner, 2026-12-14). They are not aGate behaviour and are not recorded here.

!!! note "Measured 2026-12-14: names in other modes, and during start-up"
    Same aGate and firmware; a mode test through Direct Connect (`1727`), 22:38–22:51 AEDT.

    - **Time-of-Use:** `1726` `current_id`, `1301` `mode` and `1707` `ibgRunStatus` read
      `29287`, and both names read `"Solar & Battery Plan"` (8 reads over 4 minutes). So
      the name is not left empty in TOU on this firmware.
    - **Emergency Backup did not hold.** `1727` to `47522` returned `result` 0. One printed
      confirmation read showed `47522`; a full read in the same second, and every read
      after it, showed `85232` / `"Self-Consumption"`. No raw reply shows `47522`. The
      cause is **unknown**.
    - **All-zero start-up readings keep the name.** After the drop-out that followed,
      `1301` `mode`, `1707` `ibgRunStatus` and `1835` `ibgMainState` read `0`, while
      both names still read `"Self-Consumption"`. Valid readings returned after about
      2.5 minutes. Do not take the mode from the name while the numbers are zero (see
      [aGate drop-outs](reviews/2026-12-12-agate-dropouts.md)).

**`mode`** — *not* a status enum. It is an arbitrary **programme / schedule ID**
(the cloud calls it `runtimeData.mode`): large numbers like `29287` for a named
TOU programme, or `85232` as observed on this aGate. VPP merely happens to use
programme id `9`. **Do not** index `RUN_STATUS` with `mode` — only `run_status`
maps to the table. The active programme's human label arrives separately (cloud
`runtimeData.name`); the operating-mode list itself is the `1725/1726` page.

This mirrors the franklinwh-cloud guidance
([`API_COOKBOOK.md` → RUN_STATUS](https://github.com/david2069/franklinwh-cloud/blob/main/docs/API_COOKBOOK.md));
the operating-mode availability rules (grid-tied / has-solar gating) are in its
[`OPERATING_MODES_GUIDE.md`](https://github.com/david2069/franklinwh-cloud/blob/main/docs/OPERATING_MODES_GUIDE.md).

## Session flow (observed)

1. `1101 → 1102` login; the app connects with `equipNo "00000000"`, and the
   aGate returns the real serial and firmware manifest.
2. One-time enumeration of config/status blocks (11xx, 1701, 1903, 1829, …).
3. Steady-state polling: `1301/2` power flow, `1409/10` smart circuits,
   `1201/2` status, with `1727/8` as a ~5–6 s keep-alive.

`snno` increments per message; requests and responses are correlated by
`cmdType` pairing (and `snno`/`current_id` for paged lists).
