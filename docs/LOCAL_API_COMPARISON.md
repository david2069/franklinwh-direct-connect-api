# FranklinWH Local (Direct Connect) API — the two Python implementations

There are two independent, open Python libraries for the FranklinWH aGate's
**local** protocol — the cloudless TCP service the official app uses for
installation and its "Direct Connect" menu. This document compares them by what
matters functionally: **what you can actually do with the aGate** through each,
how far each covers the device's capabilities, and how their documentation
differs. They are **not** forks of each other.

| | **`franklinwh-direct-connect`** (this repo) | **`voidstarr/franklinwh_local`** |
| --- | --- | --- |
| Repo | `david2069/franklinwh-direct-connect-api` | `github.com/voidstarr/franklinwh_local` |
| PyPI | `franklinwh-direct-connect-api`: 17 versions since 2026-10-03, latest 0.10.5 | none of its own: the README installs from source (`pip install -e .`), and its issue #1 "Distribute on pypi?" (2026-04-27) is open with no reply. A fork of it is on PyPI as `franklinwh-local` (see below) |
| License | MIT | MIT |
| GitHub (2026-12-07) | 95 commits on `main`, 81 merged PRs, 11 closed issues; 1 star, 1 fork | 1 commit, 0 PRs, 1 open issue; 2 stars, 1 fork |
| Maintenance | **14 GitHub releases** in 37 days (v0.5.1, 2026-10-31 → v0.10.5, 2026-12-06), each checked from PyPI; 17 version tags since v0.3.0 (2026-10-03) | one commit (`43d8e26`, 2026-04-24); no releases; unchanged since |
| Focus | full data layer + control + tooling + emulator | transport + command table |
| Client methods | 58 public methods | 14 public methods (8 queries, 1 setter, plus transport calls) |
| Device capabilities covered | 70 cmdTypes catalogued, most with hardware-verified semantics (4 are marked UNCONFIRMED: 1207, 1209, 1823, 1825) | 44-command table (names/opcodes) |
| Reads (battery cells, PE, energy, TOU, generator…) | ✅ deep | ⚠️ a few high-level queries |
| Writes / control (mode, circuits, generator, off-grid, DER, Debug Mode, Wi-Fi) | ✅ 8 writes, most self-verifying (see the caveat below) | ⚠️ SunSpec-Modbus enable only |
| Connection handling | ✅ bounded retries, drop on failure, stale-reply guard, counters and event hook (0.10.1–0.10.5) | basic connect/request |
| Emulator / mock aGate | ✅ dynamic, multi-aPower, with failure modes | ❌ |
| LAN discovery / scan | ✅ | ❌ |
| CLI | ✅ 90 subcommands: 87 commands (21 purpose-built + 66 generated per cmdType) plus the aliases `bms`, `mode_page` and `net` | ❌ |
| Docstrings & worked examples | ✅ rich (66 docstring blocks in `client.py` alone) | ✅ README example |
| Documentation | layered (usage/API/mapping) + verified catalog | one excellent protocol README |

Neither library has a Home Assistant integration, a REST API or a web UI. Those live in a
**separate** project, the [Direct Connect
Bridge](https://github.com/david2069/franklinwh-direct-connect-bridge), which is built *on*
this library. An earlier plan put all of it in one package; that was never built, and the
rows claiming it here were a leftover of that plan rather than a description of this code.

### A note on similar PyPI names

Four distributions on PyPI have confusingly similar names. **Only one is this project.**

| PyPI name | Whose | What |
| --- | --- | --- |
| `franklinwh-direct-connect-api` | **this project** | the only name this library has ever been published under |
| `franklinwh-local` | not ours: almost certainly `fr0lnx`'s fork of voidstarr's library | `0.1.0a0` only, uploaded 2026-06-12. Its PyPI description is word-for-word the README of [`fr0lnx/franklinwh_local`](https://github.com/fr0lnx/franklinwh_local) ("A fork of franklinwh_local by voidstarr to simplify the code and to release on pypi"), whose `pyproject.toml` declares `franklinwh-local` `0.1.0a0` and whose last commit was 21 minutes before the upload. PyPI lists no author, so this is a strong match, not a confirmation (checked 2026-12-07) |
| `franklinwh-local-api` | `hAr1x` | an async **Modbus TCP** client, a different protocol entirely |
| `franklinwh` | third party | a general FranklinWH wrapper |

Checked 2026-10-09 against the PyPI project scopes this account can publish to, which
are exactly `franklinwh-cloud`, `franklinwh-direct-connect-api` and `franklinwh-modbus`.

This matters because the obvious assumption is wrong. This project was called
`franklinwh-local` in its own local installs before the rename, but it was never published
under that name, so the rename left **no** abandoned distribution of ours behind. There is
nothing on PyPI to deprecate, yank or point elsewhere. A plan to publish a "renamed →"
pointer release for `franklinwh-local` was written and then abandoned for exactly this
reason: it is someone else's project. Do not retry it.

**TL;DR** — this library is a complete functional stack for *operating* the aGate;
voidstarr's is a compact, well-documented transport core. The protocol itself is
solved by both and is not a differentiator (see the footnote).

---

## 1. What you can do with the aGate

This is the part that matters — the protocol is just the pipe; the functionality is
what reaches through it.

### Reads
| Capability | This library | voidstarr |
| --- | --- | --- |
| Live power flow / SoC / mode | ✅ | ✅ (`query_mode`, device info) |
| Login/firmware manifest | ✅ | ✅ |
| Solar / EMS | ✅ | ✅ |
| **Per-cell BMS** (voltages, temps, pack health) | ✅ | ❌ |
| **Power electronics / DC bus, device states** | ✅ | ❌ |
| **Multi-aPower rosters** (per-unit) | ✅ | ❌ |
| **Energy history** (96 quarter-hour points + kWh totals + TOU tiers) | ✅ | ❌ |
| **Energy rollups** (week/month/year/total, computed locally) | ✅ | ❌ |
| **TOU tariff schedule** as readable blocks | ✅ | ❌ |
| **Generator** status/config | ✅ | ❌ |
| **Grid-compliance profile** (fans out ~25 cmdTypes) | ✅ | ❌ |
| SunSpec-Modbus / IEEE-2030.5 settings | ✅ | ✅ (read) |

### Writes / control (this is where the gap is widest)
| Control | This library | voidstarr |
| --- | --- | --- |
| Set operating mode (Self-Consumption / TOU / Backup) | ✅ | ❌ |
| Smart-circuit on/off | ✅ (RMW + read-back verify) | ❌ |
| Off-grid on/off + hold SoC | ✅ | ❌ |
| Generator settings (windows / exercise / SoC thresholds) | ✅ | ❌ |
| DER comms (enable SunSpec Modbus / 2030.5) | ✅ | ✅ (SunSpec enable) |
| Reboot | ✅ | ❌ |
| **Debug Mode** on/off (the installer app's Tools → Debug Mode) | ✅ (verified read-back) | ❌ |

Writes are full-block **read-modify-write** — the aGate rejects partial frames, and a
`result:0` ack does not prove the change applied. **How far each write is verified
differs, and the docs say so per write:** `set_smart_circuit` and the `set_generator*`
family re-read every field they touched and report `ok` only on a matching read-back;
`set_der_comms` explicitly does *not* self-verify (confirm `:502` instead); `set_offgrid`
returns the ack only; and `set_circuit_schedule` is a known no-op the gateway ACKs and
discards. See [the table in USAGE](USAGE.md#writes-from-the-library).

### Tooling around the API
* **Emulator** — a deterministic per-seed synthetic aGate + N aPowers, wire-faithful
  for any serial, serving live telemetry, energy history, smart circuits, and
  **persisting writes** (toggle a mock circuit or set the mode and it sticks — checked
  offline 2026-10-15). No hardware needed to develop against. It is a development aid,
  not evidence of device behaviour.
  * **Failure modes** (0.10.1, 0.10.4): `fault="silent"` (accepts, never replies),
    `fault="close"` (closes on accept), `reply_delay`/`delay_first` (late replies), and
    `stale_snno` (replies stamped with another request's `snno`, as the aGate does). These
    let a client's failure handling be tested without the hardware. The modes model a
    failing gateway; they are not observations of one.
  * **Recorded shapes** (0.10.5): a read the emulator does not model, but the aGate is
    recorded answering, gets the recorded key set with neutral values (0, "", []), not an
    empty envelope. The keys are observed; the values are not.
* **Discovery** — LAN scan for gateways on TCP 9000 with a real login handshake.
* **Proxy / pcap decode / analyze** — a transparent decoding relay and offline capture
  tooling.
* **CLI** — 21 purpose-built subcommands (`battery`, `mode`, `tou`, `energy_rollup`,
  `grid_profile`, `der_comms`, `debug_mode`, `accessories`, `network`, `scan`, `health`,
  `emulate`, `probe`, `call`, …) plus 66 generated, one per remaining catalogued cmdType —
  87 commands on 0.10.5, 90 subcommand names with the aliases `bms`, `mode_page` and `net`.

Not in this library, and listed here only because people look for it: Home Assistant
entities, MQTT discovery, a REST API and a web UI are the
[Direct Connect Bridge](https://github.com/david2069/franklinwh-direct-connect-bridge)'s,
a separate application built on this library.

voidstarr provides `LocalClient` with 8 query helpers plus `set_sunspec_modbus`, and
raw `request()` for anything else — a solid base to build on, but the functional
surface stops at the transport plus a handful of reads.

### Connection handling (0.10.1–0.10.5)

What the library does when the gateway or the network misbehaves. Each point was found
and fixed in December 2026, and is covered by `tests/test_transport_failures.py`:

* **Bounded retries.** One request makes at most `retries + 1` TCP attempts. Before
  0.10.1 retries were nested, and one read could make 15 attempts while the gateway
  refused (measured on a local test socket).
* **Drop on failure.** After any timeout, reset or failed login, the socket and its buffer
  are discarded, so a late reply can never be returned to a later request.
* **Stale-reply guard.** Login (1102) and power-flow (1302) replies must carry their
  request's `snno`. Other replies are paired by command, because the aGate does not
  reliably echo `snno` on them (V12R02B65D00, measured 2026-12-06; #98).
* **No silent empty reads.** A read answered `result: 0` with no data is retried, then
  raises `EmptyReply` (0.10.2).
* **Writes are never resent** after a timeout: `WriteUnconfirmed` says to read back.
* **Visibility.** `client.counters` (connect attempts, connections, timeouts, stale
  replies, re-logins) and an optional `on_event(name, transport)` hook for each socket
  opened or closed. `connect_timeout` is separate from the read timeout.
* **Refusing what cannot work.** `switch_to_wifi()` refuses a password outside the WPA
  passphrase rules before writing (0.10.3). `set_mode()` returns the `requested_id` it
  wrote, so a caller can confirm by read-back (0.10.3).

The full record is the [transport review](reviews/2026-12-06-transport-connection-review.md).

voidstarr's client opens a socket and sends requests. It has no retry policy, failure
counters or stale-reply handling to compare.

---

## 2. Command coverage

This library documents **70 cmdTypes** with prose semantics — often the date and
method each was hardware-verified, and explicit "what is NOT established" caveats. Its
value is knowing *what each command means and whether it is safe to write.*

voidstarr documents the **44-entry `CommunicationCmd` enum** exactly as the app names
it (`index / name / req_code / resp_id`), lifted from the app binary. Its value is
**canonical naming and opcodes** — a useful cross-check against this library's
capture-derived catalog. (Tracked as a cross-reference in `BACKLOG.md`.)

One correction this comparison settled: voidstarr's table carries an `optType` field
per command, but that is an **internal app field, not a wire key** — captures never
send it; the real requests use plain `opt`. This library correctly omits it.

---

## 3. Documentation

**This repo** ships layered docs — `README.md`, `docs/USAGE.md` (how-to),
`docs/API.md` (reference), `docs/CLOUD_MAPPING.md` (local↔cloud command mapping) — plus
a large `BACKLOG.md` of open questions and hardware-verification results, and the
catalog itself, which doubles as per-command documentation.

**voidstarr** ships a single, unusually good `README.md`: a precise protocol spec with
an envelope field table and a per-item "verified against the capture" ledger. For its
scope it is excellent; it is a *protocol* document more than an *API* one.

---

## 4. Developer experience & the reference application

For a library, the code you read is as important as the code that runs. This is where
the difference is largest, and it is what most developers actually feel.

**Docstrings.** Every public method here carries a real docstring — what it reads or
writes, the cmdType, the payload shape, the sign conventions, and the caveats (`client.py`
alone has 66 docstring blocks). Writes document their read-modify-write recipe and how
success is verified. voidstarr's code is clean and typed with a solid README example, but
the per-call documentation is lighter.

**Examples.** A quick-start in the README, a how-to in `docs/USAGE.md`, and — uniquely —
a **CLI of 87 commands** that is itself a set of worked examples: every command is a
call into the library you can read, run offline against the emulator, or point at real
hardware.

**The reference application — the Direct Connect Bridge, real-world example writ large.**
The companion **[`franklinwh-direct-connect-bridge`](https://github.com/david2069/franklinwh-direct-connect-bridge)**
(formerly `franklinwh-local-bridge`) is not a toy demo; it is a complete
application built on this library, and the best documentation of what the library can do:

* A **FastAPI service** — a REST API over this library, a per-gateway polling
  supervisor, an in-process mock-aGate manager, and a metrics store.
* **Publishes to Home Assistant over MQTT** (discovery + state), so the aGate shows up as
  native HA entities — with the synthetic/mock path gated off by default.
* A **rich optional web UI** (Alpine.js + Chart.js) with live charts, a Sankey energy
  flow, a real-time watch-live mode, per-cell battery views and a Gateways manager.
* Runs as a Docker container or a Home-Assistant add-on.

(Sizes and endpoint counts are that repository's to state, not this one's — a copy of
them here went stale. Read it directly.)

The Bridge is also the working example of the connection counters and the `on_event`
hook: its Health → Connection monitor is built on them (Bridge PRs #1123, #1126, #1127).
The Bridge reports, measured on the reference aGate in a read-only 2.5-minute browse,
timeouts falling from 8 to 0 between library 0.10.4 and 0.10.5. Its one-session-per-aGate
lock took concurrent sessions from 7 to 1. These are the Bridge's measurements, not
re-checked here.

So a developer evaluating this library doesn't have to imagine what it enables — they can
run a production-grade app that exercises nearly the entire surface (reads, verified
writes, MQTT, REST, and a web UI) against real hardware **or** the built-in emulator.

voidstarr's library ships no application, UI, MQTT, or REST layer — it is a transport
core to build those things *on*, not an example *of* them.

---

## 5. When to use which

* **Building an integration, dashboard, automation, or HA setup** → this library: it
  has the reads, the verified control surface, the emulator, discovery, and the bridge.
* **You want a tiny, dependency-free base to build your own client on** → voidstarr's.
* **Both** → this library already took voidstarr's seed formula; its canonical command
  enum remains a handy naming cross-check.

---

## Footnote — the protocol is not a differentiator

Both libraries implement the same obfuscated framing (a per-byte additive cipher over
the payload, a CRC-32 envelope, `response = request + 1`, one frame per segment). It is
technically interesting, but functionally it is **solved, fixed plumbing** — FranklinWH
is not going to change it, and once decoded it never needs thinking about again. The
one wire-level detail with any functional consequence was the **seed**, which is derived
from the serial: this library previously hardcoded it (correct only for its own gateway)
and adopted voidstarr's per-serial formula so it can talk to *any* gateway. Beyond that,
the framing is invisible to everything above it.

---

*Credit: the per-serial seed formula and the `CommunicationCmd` enum are the work of
`voidstarr/franklinwh_local` (MIT). Written 2026-09-19; this library's counts re-measured
against 0.4.0 on 2026-10-15, the CLI and UNCONFIRMED counts again against 0.7.0 on
2026-12-03, and the CLI counts against 0.10.5 on 2026-12-07. The counts in the table are
asserted against the code by `tests/test_comparison_claims.py`. voidstarr's repository was
re-checked on 2026-12-07: still one commit (`43d8e26`, 2026-04-24), a 44-entry command
table, 14 public client methods, and MIT declared in `pyproject.toml` (the repository has no
LICENSE file).*
