# API Reference

Auto-generated from the source docstrings. Everything below is importable from
the top-level package, e.g. `from franklinwh_direct_connect_api import DirectConnectClient`,
except where a section says to import a submodule (`keysets`, `synthetic`).

---

## High-level client

The friendliest entry point: connect, log in, call named reads.

::: franklinwh_direct_connect_api.client.DirectConnectClient

::: franklinwh_direct_connect_api.client.AccessoryNotInstalled

---

## Transport

Lower-level framed TCP client (login + request/response, full `Frame` objects).

::: franklinwh_direct_connect_api.transport.DirectConnectTransport

::: franklinwh_direct_connect_api.transport.TransportError

---

## Protocol

Cipher, frame encode/decode, the streaming reader, and the pcap reader.

::: franklinwh_direct_connect_api.protocol.Frame

::: franklinwh_direct_connect_api.protocol.encode_frame

::: franklinwh_direct_connect_api.protocol.decode_frame

::: franklinwh_direct_connect_api.protocol.derive_seed

::: franklinwh_direct_connect_api.protocol.detect_seed

::: franklinwh_direct_connect_api.protocol.FrameStream

::: franklinwh_direct_connect_api.protocol.iter_pcap_frames

---

## Command catalog

::: franklinwh_direct_connect_api.catalog.Cmd

::: franklinwh_direct_connect_api.catalog.CmdInfo

::: franklinwh_direct_connect_api.catalog.describe

::: franklinwh_direct_connect_api.catalog.response_for

::: franklinwh_direct_connect_api.catalog.run_status_desc

::: franklinwh_direct_connect_api.catalog.mode_label

Also exported from the top level, as plain data rather than functions:
`WRITES` (the write table — cmdType, `opt`, fields and how each was confirmed),
`RUN_STATUS` (see the caveat in [PROTOCOL.md](PROTOCOL.md#power_flow-1301-run_status-vs-mode-dont-confuse-them)),
`OPERATING_MODES`, `WORK_MODE_NAMES` and `CATALOG` itself. `__version__` is the
installed distribution's version, read from its metadata.

---

## Energy history, rollups and TOU

Stateless helpers over `1303` / `1407` payload dicts — sampling and persistence stay with
the caller. See [Energy history and rollups](USAGE.md#energy-history-and-rollups).

::: franklinwh_direct_connect_api.energy.has_data

::: franklinwh_direct_connect_api.energy.period_range

::: franklinwh_direct_connect_api.energy.Rollup

::: franklinwh_direct_connect_api.energy.aggregate

::: franklinwh_direct_connect_api.energy.rollup

::: franklinwh_direct_connect_api.energy.TouBlock

::: franklinwh_direct_connect_api.energy.decode_tou

::: franklinwh_direct_connect_api.energy.active_tier

::: franklinwh_direct_connect_api.energy.tier_transitions

---

## Probing for undocumented cmdTypes

Read-only sweep machinery behind `franklinwh-direct-connect probe` — see
[Probing](USAGE.md#probing-for-undocumented-cmdtypes).

::: franklinwh_direct_connect_api.probe.ProbeResult

::: franklinwh_direct_connect_api.probe.default_payloads

::: franklinwh_direct_connect_api.probe.expand_payloads

::: franklinwh_direct_connect_api.probe.discover_serials

::: franklinwh_direct_connect_api.probe.gap_codes

::: franklinwh_direct_connect_api.probe.probe_codes

::: franklinwh_direct_connect_api.probe.find_cell_series

---

## Discovery (LAN scan)

::: franklinwh_direct_connect_api.discover.scan

::: franklinwh_direct_connect_api.discover.HostResult

::: franklinwh_direct_connect_api.discover.expand_targets

`scan_ports()` scans any Direct Connect port list and returns one `PortResult` per host
**and** port (the CLI's `scan --ports`); `expand_ports()` parses the port spec.

::: franklinwh_direct_connect_api.discover.scan_ports

::: franklinwh_direct_connect_api.discover.PortResult

::: franklinwh_direct_connect_api.discover.expand_ports

::: franklinwh_direct_connect_api.discover.default_gateway

::: franklinwh_direct_connect_api.discover.probe_sendmqtt

::: franklinwh_direct_connect_api.discover.probe_modbus

---

## Emulator

::: franklinwh_direct_connect_api.emulator.Emulator

The emulator synthesises responses from a deterministic site model; it is a development
and test aid, **not** evidence of real device behaviour. See
[Test without hardware](USAGE.md#test-without-hardware-emulator).

**Serials.** On `main` since #67 (after 0.7.0), the emulator reports `MOCKL…` (aGate) and
`MFHPL…` (aPower) serials; 0.7.0 reported `MOCK…` and `MFHP…`. It is a lite mock, and its
identities must not be the same as the FranklinWH Gateway Emulator's, which keeps the
unmarked scheme. The serials still start with `MOCK`, still have 20 characters and still
depend only on the seed. Passing an explicit `serial` is unaffected.

The site model is `SyntheticSite`, imported from its module
(`from franklinwh_direct_connect_api.synthetic import SyntheticSite`). Its keyword-only
`marker` argument (on `main` since #67) is up to four letters or digits, starting with a
letter, inserted after the `MOCK`/`MFHP` prefix of the generated serials; the default
`""` keeps the unmarked output exactly, and the lite `Emulator` passes `"L"`.

::: franklinwh_direct_connect_api.synthetic.SyntheticSite
    options:
      members: false

---

## Recorded reply key sets

`franklinwh_direct_connect_api.keysets` (on `main` since #69, after 0.7.0) reads
`franklinwh_direct_connect_api/data/keysets.json`: for each firmware and cmdType, the
reply's key names, each key's kind (number, string, list, and so on) and the
`opt`/`result`/`reason` codes seen. No values and no serials. It covers
`V12R02B30D06_260304` (an app capture: 16 cmdTypes, reads and writes) and
`V12R02B60D00_260924` (derived from live reads: 13 cmdTypes, reads only); every other
catalogued cmdType is listed as uncaptured. A key set is what one site returned on one
firmware, not a specification. Import the module itself:

```python
from franklinwh_direct_connect_api import keysets

keysets.firmwares()                               # ['V12R02B30D06_260304', 'V12R02B60D00_260924']
keysets.reply_keys("V12R02B60D00_260924", 1701)   # {key: kind}, or None if unrecorded
keysets.load()                                    # the whole file, parsed
```

See [FIRMWARE_MAP.md](FIRMWARE_MAP.md) for what the differences between the two mean.

::: franklinwh_direct_connect_api.keysets.load

::: franklinwh_direct_connect_api.keysets.firmwares

::: franklinwh_direct_connect_api.keysets.reply_keys

---

## Decoding proxy

Exported at the top level as `proxy_serve` and `log_frame`.

::: franklinwh_direct_connect_api.proxy.serve

::: franklinwh_direct_connect_api.proxy.log_frame

---

## Wire logging

Exported at the top level as `WireLog`, `redact` and `SENSITIVE_FIELDS` (the field names
`redact` masks). The CLI's `--wire-log`, `--wire-log-redact`, `--wire-log-max-bytes` and
`--wire-log-backups` drive the same class.

::: franklinwh_direct_connect_api.wirelog.WireLog

::: franklinwh_direct_connect_api.wirelog.redact
