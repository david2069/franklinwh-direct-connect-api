# Emulator review: Direct Connect fidelity, baseline 2026-12-03

**What this is.** This library's assessment of how faithfully the
[FranklinWH Gateway Emulator](https://github.com/david2069/franklinwh-gateway-emulator)
answers the Direct Connect (TCP `sendMqtt`) API. It is a **dated baseline**. Later reviews
get their own dated file and are compared against this one. This file is not edited to track
fixes. *Presentation revised 2026-12-05: the weighted rubric (6.5 / 10) was replaced by the
plain counts under "Results in plain English". The findings are unchanged.*

**It is a consumer's view, not the Emulator's own scope statement.** The Emulator states
its scope in its own `CLAUDE.md`. Where the two disagree, that file is the Emulator's
claim, and this one is ours. The Emulator project makes its own findings from this review
and decides what to change.

| | |
|---|---|
| Emulator | `origin/main` `4986f39` (version `0.3.4.dev0`) |
| Library | `franklinwh-direct-connect-api` 0.7.0, from PyPI |
| Profiles | `V12R02B60D00` "candidate" (the default), and `V12R02B30D06` |
| Run | local processes on `127.0.0.1`, ports 19020–19021. Never on 9000 |
| Hardware | **none contacted**. Every observation below is of the Emulator |

There was no VM or container run. The Emulator documents neither, and none was needed to
exercise the wire.

## Summary

- **Coverage.** Each of the library's 69 catalogued read cmdTypes was sent once per profile:
  - **31** got a real reply;
  - **37** got `result:1, reason:4` ("does not exist");
  - **1** (1727, sent with `opt:0`) got no reply within the timeout. Its cause was not investigated.
- **The B30D06 profile is good.** The Emulator's own test pins 312 keys across 20 cmdTypes
  to a capture, and writes behave as the hardware records describe.
- **The default B60D00 profile is wrong wherever this library has measured that firmware.**
  It lacks the 1301 and 1901 V2L keys and 1701 `csipAuxFallbackExportLimit`. So the library's
  `accessories()` reports V2L as "not reported by this firmware", the opposite of the live read.
- **The Emulator's own suite passes:** `920 passed, 1 skipped, 44 warnings in 86.10s`.
- **Framing is shared with the library.** The Emulator imports this library's `protocol`
  module, so a framing bug would pass in both.

## Results in plain English

**What the words mean:**

- **Not implemented:** the Emulator replies "this command does not exist" (`result:1, reason:4`).
- **No response:** the command was sent and nothing came back before the timeout.
- **Wrong response:** it answers, but fields differ from a recorded read of the real aGate.
- **Matches:** it answers, and the fields have been checked against a capture of the real aGate.
- **Not checked:** it answers, but nobody has compared that reply with the real aGate.
- **Unknown on hardware:** the real aGate's behaviour has never been measured, so there is
  nothing to compare against. Not counted as a failure.

**Does it answer?** Each of the library's 69 read commands was sent once per profile.

| Result | Commands | Share |
|---|---|---|
| Answers | 31 | 45 % |
| Not implemented | 37 | 54 % |
| No response | 1 (1727 with `opt:0`) | 1 % |

Some of the 37 are commands the real aGate is recorded answering: Wi-Fi config 1111, network
1117 and the rest of the network bundle, and the compliance block 1251–1277 (gap 2).

**When it answers, is it right?**

| Profile | Matches | Wrong response | Not checked |
|---|---|---|---|
| B30D06 (older firmware) | 20 commands, 312 fields, pinned to a capture by the Emulator's own test | login 1101: 21 of the 23 fields recorded | the other answered commands |
| B60D00 (the default) | none shown | all 3 that this library has measured: power flow 1301 and generator/V2L 1901 lack the V2L fields; settings 1701 lacks `csipAuxFallbackExportLimit` | the other answered commands |

So on the default profile, every reply this library could check against hardware was wrong.

**Writes:** the generator block write reads back as written, mode, smart-circuit and
off-grid writes show in the related reads, and partial writes are refused with `-2`, as the
hardware records describe. See "What it gets right".

**Error handling:** refusal codes, closing on out-of-band codes and ignoring even codes match
this library's records. The 9999 error frame is never sent, and current firmware has not been
shown to send it either, so that is unknown on hardware.

**Unknown on hardware:** login enforcement, the `equipNo` check, the connection limit, and
fault modes. The Emulator accepts anything here; nobody has measured what the aGate does.

**Independence:** the Emulator uses this library's own framing code, so a framing bug would
pass in both. No test checks the Emulator against a real capture byte for byte (gap 9).

## Evidence (quoted from the run)

**Key counts served for the default profile.** No key containing `v2l` or `csipAux`
appears in any of these:

| cmdType | B60D00 keys | B30D06 keys |
|---|---|---|
| 1301 | 39 | 39 |
| 1901 | 34 | 34 |
| 1701 | 22 | 21 |

**cmdTypes answered `reason:4`, identically on both profiles:**

```
1103 1109 1111 1113 1115 1117 1121 1123 1203 1211 1213 1215 1217 1219 1221 1223
1225 1227 1229 1253 1255 1257 1259 1261 1263 1265 1267 1269 1271 1273 1275 1277
1401 1501 1503 1801 1827
```

**The library's CLI against the default profile:**

```
firmware   V12R02B60D00_260924  protocol V1.12.02  SyHdVersion 102
generator  not installed
v2l        not reported by this firmware (V12R02B60D00_260924)
generator writes are refused while it is not installed
```

**Write paths, B30D06 profile:**

```
1901 full write {'opt': 1, 'result': 0, 'reason': 0}   -> read back as written, then restored
1119 write      {'opt': 1, 'result': 0, 'reason': 0}
1721 partial    {'opt': 1, 'result': 1, 'reason': -2}
1821 partial    {'opt': 1, 'result': 1, 'reason': -2}
1823 write      {'opt': 1, 'result': 1, 'reason': 4}
```

**Protocol probes, default profile:**

| Probe | What the Emulator did |
|---|---|
| 1301 read before any login | replied (1302) |
| 1301 with a wrong `equipNo` | replied (1302) |
| `snno` 4242 | echoed |
| unknown in-band code (1413) | `reason:4`, socket kept open, a following 1301 answered |
| out-of-band code (1999) | closed the connection |
| an even code (1302) sent as a request | no reply, socket kept open |
| cloud code 203 | closed the connection |

## Gaps

| # | Kind | Gap | Tracked |
|---|---|---|---|
| 1 | WRONG, high | The B60 profile lacks the measured 1301/1901 V2L keys | Emulator #392 |
| 2 | MISSING, high | 37 cmdTypes answer `reason:4`, including some the aGate is recorded answering (1111, 1117, the network bundle, the compliance block 1251–1277) | Emulator #393 (filed as 36; this run counts 37 with 1103) |
| 3 | WRONG, medium | The B60 1701 block lacks `csipAuxFallbackExportLimit`. The Bridge writes the whole block back | Emulator #392 |
| 4 | CONFLICT | The Emulator returns `offgridState` 0 when grid-connected. This library documents 2 for grid-connected (`catalog.OFFGRID_STATE`: an app capture, V12R02B30D06, 16 request/reply pairs, one site, one cycle). The Emulator cites one live 1723 read on the same firmware (2026-10-15) returning 0 while grid-connected, and this library's own older pre-flight note (`BACKLOG.md`, 2026-10-03, unsourced) also says 0. A read-only 1723 later the same day (V12R02B65D00, steady on-grid) returned 0, so the Emulator's value holds and the library's mapping is the defect (library #65) | Emulator #394 |
| 5 | WRONG, low | The B30 login manifest has 21 keys against 23 measured | Emulator #395 |
| 6 | PROTOCOL | It never sends the 9999 error frame and closes the connection instead. Current firmware has not been shown to send 9999 either | — |
| 7 | MODEL | No session checks: no login enforcement, no `equipNo` check. The aGate's behaviour is unmeasured | — |
| 8 | MODEL | No connection limit. The aGate's limit is unmeasured | Emulator #150 |
| 9 | CERTIFIABILITY | Framing is shared with the client, and there is no independent test against a real capture | Emulator #396 |
| 10 | MODEL | Fault modes, `run_status` 8 and 9, and a 1405 `BBBackupSoc` write. The Emulator's docs label each as model-only | — |
| 11 | UI, low | At 390 px wide the gateway cards and the header controls are cut off on the right (screenshot below) | — |

"Unmeasured" means nobody has recorded the real aGate's behaviour. Those rows are not
defects in the Emulator until someone does.

## What it gets right

These match this library's records:

- **Error replies:**
  - `reason:4` for unsupported in-band codes, with the socket kept open;
  - out-of-band codes close the connection;
  - even codes get no reply;
  - `-1` when `id` or `date` is missing, and `-2` for partial writes of a full block.
- **Request handling:** the 1725/1727 `opt` rules, the `snno` echo, and split, pipelined and
  garbage-prefixed frames.
- **State that follows writes:**
  - a mode set shows in 1726, 1302, 1708 and 1404, and off-grid in 1302 and 1710;
  - smart circuits switch on and off, and schedule writes are discarded;
  - the generator full-block write reads back;
  - Debug Mode gates the 1701 write;
  - the delayed 1205 Modbus TCP server toggle, and a reboot taking both ports down and back.

## Validation and certification procedure (proposed)

This is offered to the Emulator project, which decides whether to adopt it.

1. **Every PR: a static key-set diff.** Compare each cmdType's keys, list or scalar types and
   `opt`/`result`/`reason` against per-firmware fixtures. The fixtures come from redacted,
   owner-approved, read-only captures. A cmdType with no fixture is "uncaptured" and cannot
   count as reproduced from observation.
2. **Wire conformance**, run with the released library against the Emulator on a non-9000
   port. Check that:
   - every request gets a `request+1` reply, with the measured refusal codes;
   - out-of-band codes close the connection and even codes get no reply;
   - the `opt` rules, the `snno` echo, and split or pipelined frames behave as measured;
   - **framing holds independently of the library:** decode a real capture and re-encode it
     byte for byte.
3. **A write matrix** over `catalog.WRITES` and `DISCARDED_WRITES`: write, read back, check
   the cross-reads, then restore. A write passes when its effect matches the hardware record
   for that firmware.
4. **A bucket per cmdType and profile:**
   - **reproduced from observation:** an exact fixture match, a wire pass, and, for writes,
     a hardware write record;
   - **model only:** anything served without all of that;
   - **not covered:** `reason:4` where the device is recorded answering.

   Publish the table in the Emulator's `CLAUDE.md`.
5. **New firmware:** a read-only capture, a new fixture and a new profile, with every cmdType
   starting as model only. A candidate profile does not become the default until its captured
   cmdTypes are reproduced from observation.
6. **Cadence:**
   - steps 1–3 on every PR, and nightly against the latest library release;
   - full re-certification on each library minor release, each Emulator release and each new
     firmware;
   - a hardware re-capture quarterly, or after an OTA.
7. **"Certified"** means:
   - every cmdType the Bridge calls is reproduced from observation;
   - no WRONG item is open;
   - wire conformance is 100 %;
   - the certificate names the Emulator commit, the profile, the library version, the
     fixture dates, and the model-only and not-covered lists.

## Screenshots

These show the Emulator UI running `examples/fleet.yaml`: 10 emulated gateways, 9 of them
on the B60D00 candidate profile. All addresses are loopback.

![Emulator UI, desktop](img/ui_overview.png)

![Emulator UI at 390 px wide](img/ui_mobile.png)
