# Changelog

All notable changes to `franklinwh-direct-connect-api` are documented here.
Format loosely follows [Keep a Changelog](https://keepachangelog.com/); this project
uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.11.1] — 2026-12-12

### Changed

- **Smart Energy Dispatch is documented as cloud-only** (#77). SED is orchestrated by the
  cloud, which supplies its dispatch plan and reserve. The `set_mode` docstring and the
  quirks record's `sed_local_select` entry now say that a local select is not supported.
  `set_mode(1088)` still sends the select; nothing on the wire changes.
- **The quirks record's drop-out entry is corrected** (#73). Drop-outs often follow a mode
  switch, but not always: some came with no command before them. The entry now cites the new
  findings page, *aGate drop-outs* (`docs/reviews/2026-12-12-agate-dropouts.md`).

## [0.11.0] — 2026-12-10

### Added

- **A firmware and model quirks record** (#18): `franklinwh_direct_connect_api.quirks`,
  reading the packaged `data/firmware_quirks.json`. It records how each aGate firmware
  behaves over Direct Connect: which writes are discarded or refused, the `snno` echo,
  key-set changes, answering on 4G, drop-outs after mode switches, and selecting Smart
  Energy Dispatch locally. Each entry gives its firmware, its aGate model (the raw login
  `SyHdVersion`), its status (documented, measured, reported, inferred or speculation)
  and public sources. It uses the same layout as `franklinwh-modbus`'s record.
  `quirks_for("V12R02B65D00_261113")` returns that firmware's observations, and returns
  `None` for a firmware or model never observed: unknown, not "no quirks". The library
  does not act on the record yet; nothing on the wire changes.

## [0.10.5] — 2026-12-07

### Fixed

- **Requests no longer time out because the aGate stamps a reply with another request's
  sequence number** (#98). Since 0.10.1 every reply had to carry its request's `snno`. On
  V12R02B65D00 the aGate does not reliably echo it on many replies: 1118, 1114, 1726, 1410,
  1834 and 1202 were all seen carrying another request's number, while the request's own
  reply never came. Each cost a 20-second wait and a reconnect. Now only the login (1102)
  and power-flow (1302) replies are checked, the two that echoed `snno` every time they
  were measured. All other replies are paired by command, as in 0.10.0. This replaces
  0.10.4's exemption for 1726 alone (`transport.SNNO_UNCHECKED` is now `SNNO_CHECKED`).
- **The emulator no longer answers recorded reads it doesn't model with an empty
  envelope.** Since 0.10.2 such a reply raised `EmptyReply`, so `generator()` failed against
  the emulator. It now serves the recorded key set with neutral values (zeros, empty
  strings and lists). The keys are observed; the values are a model. Codes that have never
  been recorded still get the bare envelope.

## [0.10.4] — 2026-12-06

### Fixed

- **`mode_list()` no longer times out when the aGate answers with an old sequence number**
  (#98, a regression in 0.10.1). On V12R02B65D00 the aGate sometimes answers a 1725 read
  with a 1726 that carries an *earlier* request's `snno`, and the matching reply never
  comes. Since 0.10.1 that reply was discarded, so `mode_list()`, and `set_mode()` with a
  name, could raise `TimeoutError`. 1726 replies are paired by command alone again, as in
  0.10.0. Every other reply still has to carry its request's `snno`.

## [0.10.3] — 2026-12-06

### Added

- **`set_mode()` returns the programme id it wrote** as `requested_id`, and the resolution
  is public as **`resolve_mode_id(mode)`** (#16). A caller can confirm a switch by polling
  `mode_list()["current_id"]` until it equals `requested_id`. That works even when the mode
  was already active, where "current_id changed" never fires. `mode --set --json` now
  includes `requested_id` and `confirmed`.

### Changed

- **The mode-resolution docstring no longer says `scheduling_type` equals the cloud's
  `workMode`.** It matches for TOU, Self-Consumption and Emergency Backup (1/2/3), but
  Smart Energy Dispatch reads 5 locally and 7 in the cloud (#77).

### Fixed

- **`set-wifi` and `switch_to_wifi()` refuse a password that can never join, before
  sending anything** (#78). A WPA/WPA2 passphrase is 8 to 63 ASCII characters, or a 64-digit
  hex key. A 4-character password used to be written, then waited out for the full 3
  minutes (seen on hardware, 2026-12-06). An empty password is accepted only for a network
  the scan shows as open. A password within the rules can still be wrong; the verification
  still decides that.

## [0.10.2] — 2026-12-06

### Fixed

- **A read answered with no data is no longer returned as if it were data** (#1, part 2).
  A read of a recorded command answered `result: 0` with only `opt`/`result`/`reason` is
  retried like a timeout, then raises the new `EmptyReply`. This was seen once on hardware,
  a 1725 mode-list read under heavy concurrent load. Writes and commands with no recorded
  reply are not affected.

## [0.10.1] — 2026-12-06

### Upgrade notes

- **`connects` now counts connections established**, as its docstring said. It used to
  count `connect()` calls, which hid failed attempts. Failed attempts are in the new
  `counters["connect_attempts"]`. On a healthy session both read 1.
- **A failed request or login now closes the socket.** The next call reconnects. Code
  that checked `connected` after an error will now see `False`.
- **Fewer connection attempts per request.** One request makes at most `retries + 1` TCP
  attempts; it used to make up to 15 with the default `retries=2`. A request against an
  unreachable gateway now fails sooner.

### Fixed

- **A late reply is no longer returned as the answer to a later request** (#87). After a
  read timed out, its reply could arrive late and be handed to the next request for the
  same command, with no error. Replies are now matched by command and sequence number
  (`snno`, which the aGate echoes: measured on V12R02B65D00), stale ones are discarded and
  counted, and the socket is closed after any failure.
- **One request no longer makes up to 15 connection attempts** when the gateway refuses
  (#87). Retries were nested inside retries; it is now at most `retries + 1`.
- **No socket is left open after a failed read or login** (#87).
- **`connect()` and `close()` are now safe to call from another thread** while a request is
  in progress (#87).

### Added

- **`DirectConnectClient.counters`**: connect attempts, connections, timeouts, stale replies
  discarded, and re-logins (#87).
- **`connect_timeout`** on `DirectConnectTransport`, defaulting to `timeout` (#87).
- **`on_event`**, an optional callback on the client and transport, called as
  `on_event(name, transport)` for each socket opened (`connect`) and actually closed
  (`close`), and for `connect_failed`, `relogin`, `timeout` and `stale_frame`. It lets a
  caller attribute each socket to the part that asked for it, including the reconnects and
  drops that happen inside a request (#87; asked for by the DC Bridge's connection
  monitor).
- **Emulator fault modes** for testing failure handling: `fault="silent"`, `fault="close"`,
  and a delayed reply (`reply_delay`, `delay_first`), with `accepts` and `frames_received`
  counters (#87).

### Changed

- **`network status` now judges "Write safety" for a Wi-Fi write**, as `set-wifi` does,
  instead of against the transport in use. On 4G it used to warn "No fallback", although a
  Wi-Fi write leaves 4G carrying traffic. It now reads "Wi-Fi write: 4g carries traffic if it
  fails", and warns only when nothing but Wi-Fi is available. - **The scan's band warning now states that FranklinWH's documents conflict.** The 4G Data
  Plan Operating Manual v1.1.01 (2023-03-22) says 2.4 GHz only. The newer support page
  "Connecting your FranklinWH system to the internet" lists 2.4 GHz and 5 GHz. The warning used to state
  2.4 GHz only as fact.

## [0.10.0] — 2026-12-04

### Added

- **`network` command and `network` module: what the aGate is connected on, a Wi-Fi scan,
  and putting it back on Wi-Fi** (#78). These mirror the franklinwh-cloud `network`
  command over Direct Connect.
  - `network status`: the active transport, each interface, and whether a fallback exists.
    The aGate's own AWS and internet flags are shown raw and not acted on.
  - `network scan`: visible networks by signal, with repeated names collapsed to the
    strongest. It takes about 15 s.
  - `network set-wifi --ssid X --use-stored`: the app's **Confirm**, which re-sends the
    network and password the aGate already stores. `--ssid X` alone is the app's
    **Configure**, and prompts for the password.
    - Every write runs a preflight first, and is refused unless another transport could
      take over.
    - After the write, it polls until the aGate is on that network.
    - Passwords are never printed or returned.
  - Recorded so far over Direct Connect: re-sending the stored network was accepted with the
    link unchanged (2026-12-04, V12R02B65D00). Joining a different network, and a switch
    from 4G back to Wi-Fi, have not yet been run over Direct Connect.
- `WRITES["set_wifi"]` (1111 `opt:1`).

## [0.9.0] — 2026-12-03

### Upgrade notes

- **A write that gets no reply is no longer sent again** (#17). Before, any request that
  timed out or lost its connection was resent up to `retries` times, writes included, so one
  `set_mode()` could reach the aGate three times. Now a write is sent once. If no reply comes,
  the client reconnects and raises **`WriteUnconfirmed`**, which names the cmdType. Whether
  the aGate applied the write is unknown, so read the value back. Reads still retry as before.
  - `WriteUnconfirmed` is a `TransportError`, so `except TransportError` still catches it.
    Code that caught **`TimeoutError`** around a write will no longer catch it.
  - A request counts as a read when its `opt` is 0, or for the mode list (1725 `opt:1`).
    Anything else, including a dataArea with no `opt`, is treated as a write.
  - To resend anyway, pass `resend=True` to `call()` or `transport.request()`.
  - A `retries=0` client used as a workaround for writes is no longer needed.
- **The aGate's generic `9999` error frame now raises `GatewayRejected`** (#1). Before, it
  was returned as if it were the reply, so a caller could read an error body as data.
  `GatewayRejected` is a `TransportError` and carries `cmd_type` and the frame's `data_area`.
  Current firmware has not been recorded sending 9999.

### Fixed

- `reboot()` no longer risks sending the reboot write up to three times when the connection
  drops (#17).

## [0.8.0] — 2026-12-03

### Upgrade notes

- **The built-in `Emulator` now reports `MOCKL…` and `MFHPL…` serials** (previously
  `MOCK…` and `MFHP…`). It is a lite mock, and its identities must not be the same as the
  FranklinWH Gateway Emulator's, which keeps the unmarked scheme. The serials still start
  with `MOCK`, still have 20 characters and still depend only on the seed. A test or
  fixture that pinned an exact serial from this emulator needs the new value. Passing an
  explicit `serial` is unaffected. (#66)

- **`catalog.OFFGRID_STATE[0]` no longer reads "Transitioning".** It reads "Grid-connected
  or transitioning (firmware-dependent)". The old label came from one app capture on
  V12R02B30D06, where a 0 appeared only on a write reply. On V12R02B65D00 a steady,
  grid-connected aGate reads 0 (live read, 2026-12-03). Anything that showed
  "Transitioning" for a 0 was mislabelling a normal on-grid gateway on that firmware.
  The records behind the labels are in the new `catalog.OFFGRID_STATE_OBSERVATIONS`. (#65)

### Added

- `catalog.OFFGRID_STATE_OBSERVATIONS`: the firmware, date, source, condition, value and
  count of each hardware record of `offgridState`. (#65)
- `SyntheticSite(..., marker=...)`: up to four letters or digits inserted after the
  `MOCK`/`MFHP` prefix of the generated serials. The default (`""`) keeps the existing
  output exactly. (#66)
- **Recorded reply key sets** in `franklinwh_direct_connect_api/data/keysets.json`, read
  with `franklinwh_direct_connect_api.keysets`. For each firmware and cmdType the file
  holds the reply's key names, each key's kind (number, string, list, and so on) and the
  `opt`/`result`/`reason` codes seen. It holds no values and no serials.
  - It covers `V12R02B30D06_260304`, from an app capture: 16 cmdTypes, both reads and writes.
  - It covers `V12R02B60D00_260924`, derived from live reads: 13 cmdTypes, reads only.
  - It covers `V12R02B65D00_261113`, from a read-only live capture on 2026-12-03: 34
    cmdTypes, reads only, one sample each. 1205, 1211–1277 and 1303 got no reply and are
    listed with that reason.
  - Every other catalogued cmdType is listed as uncaptured.

  The FranklinWH Gateway Emulator checks its replies against this file
  (david2069/franklinwh-gateway-emulator#402). (#68)

## [0.7.0] — 2026-12-03

### Upgrade notes

- **Generator writes now raise `AccessoryNotInstalled` while the generator is not
  installed.** `set_generator()`, `set_generator_soc()`, `set_generator_window()` and
  `set_generator_exercise()` used to write while `1901 genEn` read 0. They now refuse
  before anything is sent. `set_generator(genEn=...)` itself is exempt, so the flag stays
  settable. Catch `AccessoryNotInstalled`, or check `accessories()` first.
  (FEAT-FW-CAPABILITIES)
- **The pre-0.4.0 names are removed, as announced since 0.4.0.** The removal was dated
  0.5.0, then 0.6.0, then 0.7.0; this release keeps the third date. Code that still uses
  them fails on upgrade:

  | Removed | Use |
  | --- | --- |
  | `import franklinwh_local` (and its submodules) | `import franklinwh_direct_connect_api` |
  | `franklinwh-local` command | `franklinwh-direct-connect` |
  | `LocalClient` | `DirectConnectClient` |
  | `LocalTransport` | `DirectConnectTransport` |

  Each was an alias of the same object, so the change is a rename and nothing else. To
  find remaining uses, run on 0.6.x with `PYTHONWARNINGS=error::DeprecationWarning`
  (this catches the import package only, not the class names or the command).

### Removed

- The `franklinwh_local` import package, the `franklinwh-local` console script, and the
  `LocalClient`/`LocalTransport` aliases (see Upgrade notes).

### Added

- **`client.accessories()` and the `accessories` CLI command** show generator and V2L
  state as the firmware reports it.
  - Each accessory reads installed, not installed, or not reported. On firmware without
    the V2L keys, V2L reads "not reported", not "off".
  - Generator mode (`auto`/`manual`) and start control (`voltage_sense`/`ats`/`dry_contact`)
    are labelled from app-driven mapping on one site (V12R02B60D00). Other values are
    returned raw with no label.
  - Schedules and SoC thresholds are returned as read.
  - Measurement fields are returned raw, marked "meaning not established".
  - Each result names the firmware, protocol version and `SyHdVersion` it came from.


## [0.6.2] — 2026-11-27

### Security

- **A redacted wire log no longer contains the gateway's MAC addresses and LAN IPs.**
  `--wire-log-redact` matched short field names like `mac` and `ip` only when separated
  by `_`, but the network-interfaces reply (1117) names them in camelCase (`eth0MAC`,
  `wifiStaticIP`, `eth0GateWay`, `operatorDNS`, …). Those 14 fields were written in clear
  to a log documented as safe to share. They are now redacted; no other field changes.
  If you have shared a redacted log that includes a 1117 reply, it carried those
  addresses. (DEF-WIRELOG-CAMELCASE-NETWORK)

### Fixed

- **Changing a generator setting no longer rewrites the aGate's V2L settings.**
  `set_generator()` and its helpers (`set_generator_window`, `set_generator_exercise`,
  `set_generator_soc`) read the whole 1901 block and wrote all of it back. Firmware
  V12R02B60D00 added eight V2L keys to that block (`v2LModeEnable`, `v2LModeCtrl`,
  `v2LRunState`, …), so on that firmware every generator change also wrote the V2L
  settings back — a write nobody had tested. Only the keys of the block as it was when
  the write path was hardware-verified (V12R02B30D06, 2026-09-14) are now written; keys
  a newer firmware adds are read but left alone. The result gains a `withheld` list
  naming what was left out. On the older firmware the write is unchanged.
  (DEF-SETGEN-ECHOES-V2L)

## [0.6.1] — 2026-11-26

### Fixed

- **The deprecation warning told 0.6.0 users the alias would be removed in 0.6.0.** It is
  still present — deliberately, since removing it would have delayed a release two sessions
  were blocked on — but the warning text, the shim docstring, `pyproject.toml`, the README
  and the `LocalClient`/`LocalTransport` comments all still named 0.6.0. A user on 0.6.0
  importing `franklinwh_local` was told it would go in the version they were already
  running.

  Now **0.7.0**, in all nine places, each recording that the date has slipped **twice**
  (0.5.0, then 0.6.0) rather than presenting a fresh number with no history.

## [0.6.0] — 2026-11-03

### Upgrade notes

- **New API, nothing removed.** `scan_ports()`, `expand_ports()`, `PortResult` and
  `catalog.OFFGRID_STATE` are additions; `scan()`, `HostResult` and `expand_targets` are
  untouched, so no caller changes on upgrade.
- **The `franklinwh_local` alias is still here.** Its docstring has said "removal in
  0.6.0" since the date was corrected; it is **not** removed in this release. Consumers
  still import it, and breaking them to honour a version number would be the wrong trade.
  It will go in its own release once those are clear — the date moves again, and says so.
- **If you detect off-grid state**, note that `offgridState` reads `0` on the reply to the
  write itself, in **both** directions. Read it from the *next* read, not the write
  response.

### Added

- **`offgridState` is decoded: `0` transitioning, `1` off-grid, `2` grid-connected**
  (`catalog.OFFGRID_STATE`). The field was named in the catalogue and the docs but never
  decoded. Measured from a capture of the official app driving the reference aGate — 16
  request/reply pairs covering a full cycle each way.

  The useful detail is the transition: **the write reply itself carries `offgridState` 0**
  whichever direction the change goes, and only the *following* read settles to `1` or
  `2`. `offgridSet` is what the gateway was *asked* to do; `offgridState` is what it is
  doing.

### Fixed

- **The mock aGate now answers a `1723` off-grid read properly.** It returned a bare
  `{'opt': 0, 'result': 0}` with no `offgridSet`, `offgridSoc` or `offgridState`, so a
  client reading off-grid status against a mock saw nothing and an off-grid write could
  not be observed to take effect. The mock now holds the state, sets it on an `opt:1`
  write, and reproduces the measured transition — including reporting `0` on the write
  reply rather than settling immediately, which is what lets a client see the transition
  at all.

### Added

- **`scan_ports()` finds a gateway on any port, and reports one result per host *and*
  port.** With `expand_ports("9000,9020-9030")` beside the existing `expand_targets`, and
  `--ports` on the `scan` command.

  `scan()`'s `ports` argument was never a list of ports to scan — it is a **filter over two
  hardcoded constants**. Pass anything else and neither branch fires, nothing is probed,
  and the host is reported as not a candidate, with **no error and no warning**. A live
  listener on 9020 returned nothing at all, which a caller cannot distinguish from "no
  gateway here".

  `HostResult` also keys by host and carries booleans, so two listeners on one address
  could never both be reported and the port was recorded nowhere.

  **Additive on purpose:** `scan`, `HostResult` and `expand_targets` are untouched, so no
  caller changes on upgrade. New `PortResult` carries `host`, `port`, `open`, `confirmed`,
  `manifest` and a `serial` convenience. `confirmed` means a real `1101` handshake
  answered — which is what separates a gateway from anything else listening. Modbus
  probing is unchanged and stays with `scan`.

### Fixed

- **`gridImportLimit` is not always present in the `1701` install profile.** The catalogue
  listed it unconditionally; it is **absent** on `V12R02B30D06` and present on
  `V12R02B60D00`. A caller reading it directly would `KeyError` against an older gateway.

  This is the **second** command whose key set changes with firmware — `1102` gained the
  four `*_HW_VER` lists over the same upgrade, on the same gateway with nothing swapped.
  `docs/PROTOCOL.md` now states the general rule: treat a manifest or profile key set as
  firmware-specific, and record `IBG_VER` beside any published key list.

## [0.5.2] — 2026-11-01

### Upgrade notes

- **`debug_mode` on the command line never worked and was broken in 0.5.1.** Every
  invocation raised `NameError` before opening a socket. If you tried it and concluded
  your gateway was unreachable, it was this. The library methods
  `client.debug_mode()` / `set_debug_mode()` were unaffected.

### Fixed

- **`franklinwh-direct-connect debug_mode` could never run.** It called a helper
  `_client(args)` that exists nowhere in the module, so every invocation — read and
  `--set` alike — raised `NameError` before opening a socket. It shipped that way in
  0.5.1. The library methods `client.debug_mode()` / `set_debug_mode()` were unaffected
  and were the workaround.

  Nothing caught it because the library methods were tested directly and the CLI tests
  only checked the subcommand was *registered*, never that its handler could run. Two
  guards now: the command is exercised end to end against the emulator, and a static
  check asserts every name `cli.py` calls is actually defined or imported — which would
  have caught this before release, with no emulator and no network.

## [0.5.1] — 2026-10-31

### Upgrade notes

Read these five before upgrading; the rest of this release is additive or internal.

1. **Re-check anything you concluded by decoding a real packet capture.** The decoder
   silently stopped at the first gap — 12 frames recovered out of 335 on one real
   capture, with no error. "That cmdType never appears" was exactly the kind of wrong
   answer it produced. Loss is now counted and logged.
2. **A redacted wire log previously leaked the site's latitude.** The aGate spells the
   field `laitude` and redaction matched names exactly, so latitude went out in the clear
   while longitude and postcode were masked — and the record still said
   `"redacted": true`. **If you shared a redacted log containing a `1201`/`1202` read, it
   carried your latitude.**
3. **`emulate --port 9000` now fails.** TCP 9000 is reserved for a real aGate and the
   FranklinWH Gateway Emulator. The default is **19000**; drop the flag or pick another
   port. `proxy` is unaffected and still listens on `0.0.0.0:9000`.
4. **`mode_page` previously drove `1723` (off-grid), not `1727`.** It is an argparse alias
   and argparse reports the alias, so the dispatch fell through to the off-grid branch. If
   you scripted `mode_page`, it was not doing what its name says.
5. **`tou` now exits non-zero** when the gateway returns a non-zero `1407` result, instead
   of printing an empty schedule and exiting 0. A script testing the exit code will see
   this change.

### Fixed

- **The pcap decoder silently discarded most of a real capture.** `iter_pcap_frames`
  decoded **12 frames out of 335** from a 1508-packet site capture and reported no error.
  Anything concluded from decoding a real capture with this library may be wrong —
  including "that cmdType never appears".

  `FrameStream._try_one` returned `(None, 0)` for both "need more bytes" and "skipped
  unparseable bytes", and `feed` stopped on either. So one damaged or gapped frame
  silently threw away the rest of the stream. Those cases are now distinguished, and
  `feed` resynchronises to the next frame header and continues.

  A capture also needs a second thing a socket does not: `feed` must *wait* on an
  incomplete frame, because on a live socket the rest is still in flight — but in a file
  it will never arrive. New `FrameStream.flush()` says "no more bytes are coming" and
  steps over the stuck frame; `iter_pcap_frames` now calls it.

  **Loss is no longer silent:** `FrameStream.skipped_bytes` counts every discarded byte,
  and `iter_pcap_frames` logs a warning naming the file and the byte count.

### Fixed

- **`probe` now finds the aPower serials instead of silently dropping them.** Serial
  discovery accepted only string values, while `FHP_SN` is a **list** of aPower serials
  (one per unit) — so every aPower serial was skipped with no error, leaving only the
  `BMS_SN`. Measured: a manifest of `{"FHP_SN": ["SN-A", "SN-B"], "BMS_SN": "BMS-1"}`
  returned just `["BMS-1"]`. Both shapes are now handled, because which one the real
  gateway sends is **unverified** (see below). Workaround until now was `--serial SN`.

- **The mock aGate no longer contradicts itself about how many aPowers it has.** The
  emulator's login manifest hardcoded `FHP_NUM: 1` and one serial, so a mock started with
  `--units 3` reported three units on `device_check` and one on login. `FHP_NUM` and
  `FHP_SN` now follow the unit count and name the same serials `device_check` does.

### Changed

- **Documented what the login manifest does *not* establish.** Whether the per-aPower
  manifest fields (`FPGA_VER`, `DCDC_VER`, `INV_VER`, `BMS_VER`, `BL_VER`, `TH_VER`,
  `BMS_SN`, `PE_SN`) are lists or scalars is **unverified**: there is no `1102` capture in
  this repository, so the emulator's shape is synthesis, not evidence, and
  `FIRMWARE_FIELDS` being a flat tuple is not a claim either way. `docs/PROTOCOL.md` now
  says so rather than implying the shape is known.

- `docs/PROTOCOL.md` no longer lists `1821` among the unconfirmed cmdTypes — it is Debug
  Mode, documented in the same file, and the list now matches `catalog.UNCONFIRMED`.

### Security

- **`--wire-log-redact` wrote the site's latitude in the clear.** The aGate spells the
  field **`laitude`**, and redaction matched field names exactly — so latitude passed
  through while longitude and postcode were masked, and the record was still stamped
  `"redacted": true`. The one mode whose purpose is to be safe to share was leaking, and
  looking trustworthy while doing it.

  Matching is now by exact name, `*_SN` suffix, **substring pattern** (`itude`, `postcode`,
  `passw`, `pwd`, `_pw`, `ssid`, `serial`, `lfdi`, `sfdi`) and **whole token** (`mac`, `ip`,
  `dns`, `gateway`, `pin`) — deliberately generous, because over-redaction is harmless in a
  redacted log and under-redaction is a disclosure. A vendor typo can no longer defeat it.
  Tested against 20 plausible spellings, and against ordinary fields (`machine`, `clipping`)
  that must *not* be masked.

  **If you shared a redacted wire log that included a `1201`/`1202` `time_location` read,
  it contained your latitude.** Logs of other cmdTypes are unaffected.

### Fixed

- **`mode_page` was driving the off-grid command (`1723`), not the mode page (`1727`).**
  It is an argparse alias of `mode`, and argparse reports the alias in `args.command`, so
  a `== "mode"` test was False and execution fell through to the off-grid branch —
  `mode_page` read off-grid state, and `--set` reached `set_offgrid` (an unhandled
  `TypeError` was the only thing stopping it). Both commands now route on an explicit
  marker, and the off-grid branch refuses any command that was not asked for instead of
  being reached by fall-through.

- **`tou` reported "no answer" as an empty schedule.** A non-zero `1407` result printed
  `touStrategy: None` and exited 0 — a wrong answer presented as fact. It now reports the
  `result`/`reason` and exits non-zero, and says that some gateways do not serve `1407`
  at all.

### Changed

- **The emulator no longer listens on TCP 9000, and refuses to.** It now defaults to
  **19000**, and both `Emulator(port=9000)` and `emulate --port 9000` fail with
  "TCP 9000 is a reserved port and not available for use". That port belongs to a real
  aGate and to the **FranklinWH Gateway Emulator** — the official emulator, which is
  deliberately *transparent*, so something answering on 9000 is meant to be
  indistinguishable from a gateway. This library's mock must stay distinguishable from one.

  **Why a hard error rather than a warning:** a mock left running on 9000 was found by
  `scan 127.0.0.1` and reported as `9000/sendMqtt CONFIRMED (IBG_SN=MOCK…)`. A discovery
  result, capture or bug report that names a mock as a real gateway cannot be corrected
  after the fact.

  **`proxy` is unaffected and still listens on `0.0.0.0:9000`.** The rule is about what
  is behind the socket, not the number: the proxy relays every byte to a real aGate and
  never answers on its own behalf, so sitting on `:9000` between the app and the device is
  what the tool is for.

  **If you scripted `emulate --port 9000`, it will now fail** — drop the flag to get
  19000, or pick any other free port. The documentation told you to use 9000 in five
  places; all of them are corrected.

### Added

- **Debug Mode is no longer an unknown command.** `1821` is the installer app's
  **Tools → Debug Mode**, confirmed by write and read-back on one site (aGate X-01-AU,
  IBG V12R02B60D00, 2026-10-23) — **the Direct Connect Bridge session's measurement**
  with the owner present, recorded on that repository's issue #311, and **not verified
  independently by this library**. New `client.debug_mode()` and
  `client.set_debug_mode(on)` — the write **verifies by reading `1821` back** and reports
  `verified: False` rather than raising when the gateway acknowledges a write it did not
  apply, because `result: 0` is not proof on this protocol. New CLI command
  `debug_mode [--set on|off]`, which confirms before turning it on.

  **Turning Debug Mode on stops normal battery operation** — measured on that site:
  discharge stopped, the house moved to the grid, `run_status` went 2 → 0. The catalogue
  entry, the write note, the CLI and the docs all say so.

### Changed

- **`run_status` 8 ("Debug Mode") now carries the conflict that contradicts it.** The
  label comes from the cloud's vocabulary; the one local measurement of Debug Mode read
  `run_status` **0**, not 8, while Debug Mode was definitively on. Anything detecting
  Debug Mode from `run_status == 8` would have missed that state — read `1821` `enable`
  instead. `8` is kept in the map, because one site on one firmware is not grounds to
  call the cloud vocabulary wrong and nothing has yet shown what does produce an 8.


- **`1701`'s grid power-plane limits: what is known, by condition.** A `kwRatePower` /
  `gridSoftLimit` write **stored and read back** with Debug Mode on (V12R02B60D00), where
  the same write with it off on earlier firmware was acknowledged and discarded. Debug
  Mode versus firmware is **not separated**, **enforcement is untested**, and a third
  field (`gridImportLimit`) exists — so which one the aGate honours cannot be inferred.
  Full table in `docs/PROTOCOL.md`.

- **`1823` and `1825` stay UNCONFIRMED**, now with the reason they are suspected: the
  guide's Debug Mode screen has an aPower on/off switch and a charge/discharge kW value,
  which matches their shapes. A lead from a menu layout, not a reading — and `1823`
  remains **do not write**.

- **The `1102` login manifest's field shapes are now measured, not assumed.** Read from the
  reference aGate on 2026-10-31 (`IBG_VER V12R02B60D00_260924`, `protocolVer V1.12.02`,
  one aPower). Thirteen fields arrive as **lists** — `FHP_SN`, `PE_SN`, `BMS_SN`,
  `FPGA_VER`, `DCDC_VER`, `INV_VER`, `BMS_VER`, `BL_VER`, `TH_VER`, `PE_HW_VER`,
  `BMS_MAIN_HW_VER`, `BMS_BL_HW_VER`, `BMS_TH_HW_VER` — and fourteen as scalars. **A
  one-element list is not proof of one entry per aPower:** that site has one unit, so "per
  unit" and "always a list" remain indistinguishable, and the multi-aPower manifest is
  still unobserved.

- **`firmware()` no longer drops seven fields the gateway actually sends.** `FHP_NUM` —
  the aPower count, which is what tells you how to read those list lengths — plus
  `PE_HW_VER`, `BMS_MAIN_HW_VER`, `BMS_BL_HW_VER`, `BMS_TH_HW_VER`, `deviceType` and
  `threePhasePvPower`. The filter matches by known key, so these were omitted silently
  rather than failing; a test now re-derives the list from the measured reply.

### Fixed

- **`1833 device_firmware` no longer claims to be "richer than the 1101 login manifest".**
  The 2026-10-31 read shows `1102` already carries `PE_SN`, `BMS_SN` and `BMS_VER` as
  per-unit lists, so the stated differentiator was wrong. What `1833` actually adds is
  `ibg_iot`, `ibg_local` and `pe_ver`, and it returns one unit's block addressed by `id`
  rather than parallel lists — which makes it the cross-check for whether a `1102` list
  index maps to a device `id`. Untested: no multi-aPower site has been read.

- **`SUNSPEC_FW` is not a login-manifest key.** It appears in no reply; it had been
  invented elsewhere, and has since been withdrawn there too.

- **Keep `minProtocolVer` in the login request.** A `1101` of bare `{"opt": 0}`, sent as a
  second login on one connection, has been recorded answering `result: 1, reason: -2` while
  still returning a manifest — matching the same pattern on `1103` (request omitting
  `devNum`) and `1123`. The full request this library sends returns `result: 0, reason: 0`.
  `login()` still does not reject on `result`, and now documents why: on this protocol a
  non-zero `result` does not reliably mean "no payload", and failing the one exchange every
  other call depends on would turn a request-shape quirk into a total outage.

- **A request/response wire log you can safely leave switched on.** `--wire-log PATH`
  appends every frame this library sends or receives to a JSON-lines file, the
  `1101`/`1102` login included, with the catalogue name, the round-trip time in
  milliseconds, and timeouts recorded as their own entry so a missing reply is visible
  rather than implied. In code: `DirectConnectClient(host, wire_log=WireLog("wire.jsonl"))`.

  **It logs the payload exactly as it went over the wire.** Nothing is masked unless you
  ask — a debug log that quietly alters what it records is worse than none, because the
  field you are chasing is the one that gets starred out. The log therefore holds device
  serials and any credentials the gateway returns: a local diagnostic file, not one to
  attach to an issue. `*.jsonl` is gitignored so it cannot be committed by accident.

  - **`--wire-log-redact` masks secrets when the log is going to leave the machine** —
    WiFi passwords, serials, MACs, latitude/longitude become `<redacted:N>`, keeping each
    value's length and **its container shape**, so a list of one is still visibly a list
    rather than a one-character string. Any field ending `_SN` is treated as a serial even
    if unknown. Redacted records are marked `"redacted": true`, so an *unmarked* file is
    the one you must assume holds real values.
  - **It truncates.** Long arrays (per-cell reads) and long strings are clipped with a
    marker saying how much was dropped, so a clipped payload cannot be mistaken for a
    short one.
  - **It cannot fill a disk.** `--wire-log-max-bytes` × (`--wire-log-backups` + 1) is a
    hard ceiling — 4 MiB by default. Rotation happens *before* a write that would exceed
    the cap, and the oldest file is deleted rather than accumulated.

  A logging failure never propagates: a broken log must not cost a device call.

### Fixed

- **`electricSupply` is the supply/service amperage, and `airSwitchCur` is the air-switch
  rating — the catalogue had it backwards.** It described `electricSupply` as an undecoded
  capability bitfield (`63 = 0b111111`) and treated `airSwitchCur` as the service amps. The
  owner confirmed on 2026-09-27 that his site is a **63 A supply**, reading
  `electricSupply=63` with `airSwitchCur=100`: 63 is simply 63 amps. The two differ
  whenever the supply is smaller than the air switch can carry, so substituting one for the
  other misreports the service rating. `docs/PROTOCOL.md` now names both fields in the
  `1701` row instead of listing only `airSwitchCur`.

### Fixed

- **`__version__` no longer reports a release behind the one you installed.** It was a
  hand-maintained literal reading `0.4.0` while the published distribution was `0.5.0`,
  so anything logging the library version — a bridge recording its dependency, a bug
  report, `health` output — named the wrong release. `pyproject.toml` is now the single
  source and the package reads it back from its installed distribution metadata, with a
  test that fails if the two ever diverge again.

- **The deprecation notices no longer promise a removal that already passed.** The
  `franklinwh_local` import shim, the `franklinwh-local` command and the `LocalClient`/
  `LocalTransport` class aliases were all documented as "removed in 0.5.0" — but 0.5.0
  shipped with every one of them still in place, and two README lines stated the removal
  as a past event. The date is now **0.6.0** in all **nine** places that carried it (the
  shim's docstring, its runtime `DeprecationWarning`, two `pyproject.toml` comments, the
  test module, three README lines, and the `LocalClient`/`LocalTransport` alias comments
  in `client.py` and `transport.py` — the last two found only by grepping for the stale
  string after believing the job was done), and each says the date moved rather than letting
  the earlier promise disappear. **Nothing was removed** — the aliases still work and
  still return the same objects.
### Documentation

- **The comparison document no longer claims the bridge's features as this library's.**
  Two rows credited this package with a Home Assistant integration and a "reference
  application" — both belong to the separate Direct Connect Bridge, and were a leftover of
  an abandoned plan to ship everything in one package. The table also had the PyPI-names
  note spliced into the middle of it, splitting it in two. Every number left in it (54
  client methods, 70 cmdTypes, 87 CLI subcommands, 59 docstring blocks, 6 writes) is now
  checked against the code by a test.

- **The disclaimer, warnings and licence terms now match the Direct Connect Bridge's.**
  `LICENSE` gains Additional Terms (unofficial / no affiliation, compliance &
  anti-circumvention, intent & risk, notice), scoped to the Direct Connect protocol on
  TCP/9000. The README gains a full **Disclaimer** section — folding in the note about the
  "Direct Connect" name — a stronger warning on **Control (live writes)** pointing at the
  compliance terms and telling people to confirm every change in the official app, and a
  redaction warning on the **Security note**: captures, `.pcap` files and `--raw` / `proxy`
  / `probe` output carry WiFi credentials, serials and location in clear.

## [0.5.0] — 2026-10-15

The emulator gained a live site clock, an install profile and an explicit timezone. Cut as
a release because a consumer installing this library from PyPI could not use any of it —
the Direct Connect Bridge's add-on hit `TypeError: unexpected keyword argument
'tz_offset_hours'` against 0.4.0 and failed to create a mock gateway.

> Entries below start on 2026-10-13, when this section was first kept current. Earlier
> releases are recorded under their own headings; nothing before that point is
> reconstructed here.

### Added

- **The emulator answers the site clock, the install profile and the grid measurements.**
  1201/1202 `time_location` now returns the site's real wall-clock instead of falling
  through to the capture's date — a consumer deriving the site's UTC offset from it used to
  get hundreds of days, which is not a timezone. 1701/1702 `install_profile` is synthesised
  (with `fhpRatePower`/`genRatePower` left at 0, as the real firmware reports them), and
  1708 now carries `gridVol1`/`gridVol2`/`gridLineVol`/`gridFreq`.

- **One site, one timezone.** `SyntheticSite(..., tz_offset_hours=)`,
  `Emulator(tz_offset_hours=)` and `franklinwh-direct-connect emulate --tz-offset` set the
  site's UTC offset explicitly (fractional for the half-hour zones). Omitted, the per-seed
  random offset is unchanged — pass it when several mocks model ONE site, which otherwise
  disagree about what hour it is.

- **Held sessions.** `connect()`, `close()`, `connected`, `ensure_session()` and a `connects`
  counter on `DirectConnectClient`. Every call used to open a TCP connection *and* perform a
  login before closing it again; a caller can now hold one session across many commands.
  Existing `with`-block usage is unchanged. (#6)

### Changed

- **Requests are serialised.** The transport takes an `RLock` around a request and around
  login, so two threads sharing a client can no longer interleave frames on one socket.
  Measured on a 5-thread run: 1 connection with the lock, 5 without. (#6)

## [0.4.0] — 2026-10-08

Renamed the import package and CLI to match the distribution name, so the project has
**one** name instead of three. Nothing is removed in this release — the old spellings keep
working and warn.

### Changed
- Import package `franklinwh_local` → **`franklinwh_direct_connect_api`**.
- CLI `franklinwh-local` → **`franklinwh-direct-connect`**.
- `LocalClient` / `LocalTransport` → **`DirectConnectClient`** / **`DirectConnectTransport`**.
- `--version` and usage text now take the program name from `argv[0]`, so they read
  correctly under either entry point.
- `[project.urls]` pointed at the pre-rename repo, which is what PyPI renders; repointed,
  with Documentation now going to the published site rather than a blob link.

### Deprecated
Removal in **0.5.0**:
- importing `franklinwh_local` (any submodule) — emits `DeprecationWarning`;
- the `franklinwh-local` console script;
- the `LocalClient` / `LocalTransport` names.

### Migration
```python
from franklinwh_local import LocalClient                        # before
from franklinwh_direct_connect_api import DirectConnectClient    # after
```
The alias re-exports the **same module objects**, not copies — `franklinwh_local.CATALOG is
franklinwh_direct_connect_api.CATALOG`, and `isinstance` holds across both spellings — so
you can migrate a file at a time. `PYTHONWARNINGS=error::DeprecationWarning` locates what
is left.

### Why
"Direct Connect" is FranklinWH's own term for this protocol, and the distribution was
renamed to match in 0.3.0 — but the import package and CLI kept the older `local`
spelling. Three names for one library meant the README had to carry a paragraph
explaining which was which. A distribution name differing from its import name is normal
Python (`pillow`/`PIL`, `beautifulsoup4`/`bs4`); carrying a *superseded brand* in the
import name is not the same thing, and is what this fixes.

## [0.3.0] — 2026-09-13

### Added
- **`battery` (alias `bms`)** — Battery Management view: per-cell voltages and
  temperatures, pack SoC/SoH, grid/DC-bus rails and hardware states, from `1705` +
  `1703` + `1835` + `1833` in one session. Local only; works on the Direct-Connect
  hotspot.
  - `--watch [SECONDS]` · `--for 90|30s|5m|2h` · `--count N` to monitor continuously,
    Ctrl-C to stop. Repaints in place on a terminal, appends when piped.
  - `--id N` for multi-aPower, `--json` per sample, `--no-colour`; colour auto-disables
    off-TTY and honours `NO_COLOR`.
  - Cell extremes (`↓`/`↑`/`*`) are derived from the arrays, so nothing is lost against
    the cloud's `minVolPos`/`maxVolPos`.
- `franklinwh_local.bms` — pure render helpers (`render`, `cell_grid`, `cell_stats`,
  `parse_duration`), testable without hardware.

### Notes
- Rows the local channel cannot fill — thermal sensors, cell balancing, MOS/fan/heater
  state — are **omitted rather than blanked**, so the view is not presented as a degraded
  copy of the cloud's. They remain cloud-only (`docs/CLOUD_MAPPING.md` §3e).

## [0.2.0] — 2026-09-12

Protocol discovery release. An exhaustive read sweep of the 1101–1909 band (every odd
code, multiple payload shapes) grew the catalog **60 → 70 cmdTypes** and closed several
open questions. Backwards compatible: no command or method was removed.

### Added — cmdTypes
- **`1705 battery_cells`** — per-cell BMS telemetry: `batVolt[]` (mV/cell), `batTemp[]`
  (°C/cell), pack totals, SoC/SoH, `alarmLevel`. The local equivalent of the cloud's
  `get_bms_info()`, previously believed absent.
- **`1703 power_electronics`** — per-device inverter and DC-bus detail.
- **`1833 device_firmware`** / **`1835 device_states`** — per-device serials/versions and
  DSP/PE/BMS states.
- **`1303 energy_history`** — one day of 96 quarter-hour points plus seven `kwh_*` totals
  and per-tariff splits. Stored on the gateway, rolling ~105-day window.
- **`1105 device_check`**, **`1103 device_scan`**, **`1123 agate_serial`**,
  **`1501 firmware_deliver`**, **`1503 firmware_upgrade`** (OTA status — read-only).

### Added — API
- `LocalClient`: `battery_cells()`, `power_electronics()`, `device_firmware()`,
  `device_states()`, `device_check()`, `device_ids()`, `energy_history()`,
  `energy_rollup()`, `tou_blocks()`, `agate_serial()`.
- `franklinwh_local.energy` — week/month/year/total rollups over daily history (the
  gateway has no rollup call), TOU schedule decoding, and stateless tier-accumulator
  helpers (`active_tier`, `tier_transitions`).
- `franklinwh_local.probe` — payload-matrix cmdType prober with a cell-telemetry detector.
- `catalog`: `CmdInfo.cloud_api` (53/70 mapped), `NEEDS_ID`, `NEEDS_DATE`, `UNCONFIRMED`,
  `MAINTENANCE`, `TIERS`, `DEPRECATED_TIERS`, `ENERGY_CHANNELS`, `WAVE_TYPES`, `family()`,
  `writes_for()`.

### Added — CLI
- `probe`, `tou`, `energy_rollup`, and one subcommand per catalog entry.
- `--id` on the four per-device reads; `--date` on `energy_history`.
- `catalog` regrouped with `--json` and `--grep`; grouped `--help`; unknown commands now
  suggest near matches and point at `call <code>`.

### Fixed
- **Command surface is now derived from the catalog.** `LIVE_COMMANDS` was hand-maintained
  and had drifted 32 names behind, so `catalog` advertised commands that could not be run.
- Offline commands warn instead of silently ignoring `--host`.

### Documentation — corrections
Several descriptions were wrong and are corrected; if you rely on them, re-read:
- **`1405 mode_soc`** reads all zeros except `BBBackupSoc` — it is **not** a usable reserve
  read (use `1726 reserved_soc`), and writes are accepted, echoed back, and discarded.
  Reserve is cloud-owned; re-confirmed by a mutating hardware test.
- **`1801 battery_inhibit`** reads back the sequential integers 0–14 — field position, not
  data. Treat as unpopulated.
- **`1701` / `1903`** carry the grid power plane (`kwRatePower`, `gridSoftLimit`,
  `gridHardLimit`, `gridExportEnable`, `isPcsDischgEn`, `grid_feed_max`) — never previously
  documented.
- **`1727`** implements only `opt=3`; the claimed `opt=1` keep-alive draws no reply.
- **`1725`** `id` is a per-gateway GUID bound to `scheduling_type`; ids are not portable.
- `docs/CLOUD_MAPPING.md` gains a full two-direction reconciliation (§0) and sections on
  per-device `id` gating, energy reporting, TOU, and the 211 fan-out.

### Known limits
- `1303`'s `p_load` series is a byte-identical copy of `p_fhp`, and there is no `p_sun`
  series — so per-interval load and solar history are unavailable locally. Poll `1301`
  instead (storage belongs in the bridge).
- Reserve SoC, per-block TOU dispatch, and BMS "Layer 2" (thermal sensors, `balanState`)
  remain cloud-only.


### Packaging
- Distribution renamed to **`franklinwh-direct-connect-api`** for PyPI (import path stays
  `franklinwh_local`; CLI command stays `franklinwh-local`).
- Rounded out project metadata/URLs; added a build-and-validate release workflow
  (publishing is held while the repository is private).

### Notes
- The library is intentionally **thin and stdlib-only** — a faithful client for the local
  sendMqtt protocol, not a cloud-shaped abstraction. Cross-channel unification belongs in a
  separate bridge (see `PLAN_docker.md`); cloud equivalence is documented in
  `docs/CLOUD_MAPPING.md`.

## [0.1.0]

Initial library + CLI for the FranklinWH aGate local broker protocol (TCP/9000 sendMqtt
`cmdType` frames):

- `LocalClient` / `LocalTransport` — login, request/response, reconnect-retry for flaky wifi.
- Command **catalog** with cloud-API annotations; pcap decode/analyze; discovery `scan`;
  in-process emulator for hardware-free tests.
- CLI: reads (`power_flow`, `mode`, `der_comms`, `firmware`, `health`, `grid_profile`, …),
  verified writes (`mode --set`, `offgrid --set`), and `reboot` (with 4G warning + verify).
- Documented findings: reserved SoC is cloud-owned (read-only locally); write apply-timing
  is firmware-dependent; interface-level verification for writes.
