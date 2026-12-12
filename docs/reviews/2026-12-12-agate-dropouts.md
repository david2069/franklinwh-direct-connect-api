# aGate drop-outs on V12R02B65D00: findings, analysis and closure

**Issue:** [#73](https://github.com/david2069/franklinwh-direct-connect-api/issues/73), closed "as is" on 2026-12-12.
**Firmware:** V12R02B65D00. **Sites:** one (the reference AU aGate). **Period:** 2026-12-03 to 2026-12-09.

## Summary

Every so often the aGate stops answering Direct Connect (TCP 9000) for about 4 minutes, then
answers with all-zero readings for about 2.5 minutes, then returns to normal. The cause has not
been established.

The issue is closed as **"as is"**. Direct Connect is an unofficial, unsanctioned use of the
aGate's local interface. The aGate gives no logs or status that would explain a drop-out, so
this project is in no position to diagnose one (owner, 2026-12-12). What was measured is kept
here so the next person starts from it.

## What a drop-out looks like (measured)

Every event where the detail is known has the same shape:

1. **:9000 stops answering for about 3.5–4.5 minutes.** Usually `Connection refused`; on
   2026-12-09 the first failures were timeouts. The aGate's LAN address usually still answers ping.
2. **Then 130–165 s of all-zero readings.** Connections and replies work, but the values are zero
   (for example `1301` mode 0).
3. **Then normal readings.**

On one occasion (2026-12-06, 18:41) the aGate closed the connection on a `1727` mode write before
replying. The write had applied: `1726` read the new mode once the aGate was back.

## Events

Times are AEDT. "Measured" is this library's own record (a 1-second TCP connect probe on :9000,
or a capture). "Relayed" came from the Direct Connect Bridge's logs, as reported by its session;
it was not re-checked here, and the Bridge polls every ~30 s, so its start times are ±30 s.

| Date | :9000 down | What came before | Source |
|---|---|---|---|
| 12-03 | 17:18 → ~17:21 | a `1205` read got no reply, during a multi-command capture; the aGate was on 4G | measured |
| 12-03 | 19:23, 19:44 | aGate on 4G | relayed |
| 12-04 | ~21:48 | a mode change to SED at 21:48:10, path unknown | relayed |
| 12-05 | 11:43 → 11:47 | a mode change to Emergency Backup at 11:41:20, path unknown | relayed |
| 12-05 | 13:32 | cloud switches by the owner's CLI (Emergency Backup, then SED) | relayed |
| 12-05 | 14:17, 15:14, 19:20 | **no command found** before any of them | relayed |
| 12-05 | 22:12 | a local switch to TOU, 50 s before | relayed |
| 12-05 | 22:31 | a local switch to Self, 69 s before | relayed |
| 12-06 | 15:36:14 → 15:40:48 | a local switch to Self, 46 s before | measured |
| 12-06 | 16:55:05 → 16:59:14 | a local switch to SED, 5 min 24 s before | measured |
| 12-06 | 18:42:02 → 18:45:50 | a local switch to Self; the aGate closed the connection at the write | measured |
| 12-07 | 21:45:40 → ~21:48 | a local switch to SED, about 5 min before | relayed |
| 12-07 | 21:57:14 → ~22:01 | a local switch to Self, about 9 min before | relayed |
| 12-09 | 20:13:21 → 20:17:42 | a **cloud** switch to SED, 11 min 36 s before | measured |
| 12-09 | 20:37:01 → 20:41:02 | a local switch to SED, 14 min 20 s before | measured |
| 12-09 | 21:14:25 → 21:14:56 | 31 s only; the Bridge sent a Wi-Fi switch 6 s after it began | relayed |

**No drop-out followed:**
- local switches on 12-04 at 22:13 and on 12-05 at 13:03 and 16:41;
- two same-mode re-selects on 12-05 at 01:01 and 01:02;
- four mode changes on 12-05 between 22:26 and 22:30;
- an off-grid period and back on 12-05;
- four automatic Wi-Fi reconnects on 12-05.

## Analysis

What the record supports:
- **Mode switches often come before a drop-out, but not always.** Every local switch from 12-06 to
  12-09 was followed by one, at 0 s to about 14 minutes. Earlier switches were not. Three drop-outs
  on 12-05 had no command before them that anyone found.
- **The path does not matter.** Drop-outs followed switches made through Direct Connect, through
  the cloud, and from the app or Home Assistant via the Bridge.
- **The aGate keeps running.** During the 11:43 drop-out on 12-05, the cloud switched modes four
  times and the aGate confirmed each one, while :9000 refused. On 12-09 a cloud switch during a
  drop-out was answered "queued for offline sync" and applied later.
- **Not a single `1205` read.** The Bridge reads `1205` on every poll, thousands of times, against
  a handful of drop-outs.
- **The shape is consistent:** about 4 minutes refused, then about 2.5 minutes of zeros.

## Speculation (unverified)

These are guesses. None has evidence that separates it from the others.
- **The aGate restarts its local service**, not the whole device, after some configuration
  changes. That fits the refused-then-zeros shape and the cloud still answering. Nothing visible
  over Direct Connect confirms it.
- **A network change on the aGate** (Wi-Fi to 4G or back). The Bridge reported the aGate on 4G
  around several events. Its 4G alerts have given false positives, and Direct Connect has kept
  answering on the LAN while on 4G.
- **Something internal on a timer**, given the drop-outs with no command found.

## For callers

- After a mode switch, expect local reads and writes to be unavailable for up to about
  7 minutes (4 down plus 2.5 of zeros).
- Treat all-zero readings straight after a reconnect as not yet valid.
- Read a mode write back once the aGate answers. A write cut off mid-reply (`WriteUnconfirmed`)
  may still have applied, so read before resending.
- This library already rides it out: retries, a fresh connection after a failure, `EmptyReply`
  for envelope-only replies, and the `on_event` hook and counters for logging. It does not
  filter zeros.
- Both behaviours are in the quirks record as `dropout_after_mode_switch` and
  `startup_all_zero_frames` ([Firmware quirks record](../FIRMWARE_QUIRKS.md)).

## Closure

Closed "as is" (owner, 2026-12-12). No library change is planned. Reopen if:
- FranklinWH documents the behaviour;
- another site or firmware shows it, or shows a firmware without it;
- a read appears that would explain it.

Related: david2069/franklinwh-direct-connect-bridge#981, #1015, #1144.
