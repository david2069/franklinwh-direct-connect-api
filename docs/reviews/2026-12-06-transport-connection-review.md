# Transport review: TCP connection handling, 2026-12-06

| | |
|---|---|
| Scope | `franklinwh_direct_connect_api/transport.py` and the session methods of `client.py` |
| Code | `main` `cadb7c5`. `transport.py` is unchanged since v0.10.0 (`43c4016`) |
| Inputs | An independent read-only review (relayed by the DC Bridge session, 2026-12-06, findings L1–L4), and this repo's own reading of the same code |
| Measured on | Local test sockets on `127.0.0.1` only: a closed port, a listener that never replies, one that closes at once, and one that replies late. **The aGate was not contacted.** No port 9000 |
| Issue | #87 (S2, `area:transport`) |
| Status | Findings only. No code has changed |

## Summary

**The library can hand back an old reply as a new one, and it can hit a gateway with many
connection attempts for a single read.**

| # | Finding | Kind | Severity | Evidence |
|---|---|---|---|---|
| L5 | After a timed-out read, a late reply is returned to the next request for the same command | Wrong data, silently | **High** | Measured |
| L1 | One read makes up to 15 connection attempts while the gateway refuses | Too much traffic | Medium | Measured |
| L6 | The `connects` counter undercounts attempts by up to 3× | Misleading metric | Medium | Measured |
| L4 | A failed login leaves its socket open | Resource leak | Low | Measured |
| L7 | A dead socket is kept after a failure and used once more before reconnecting | Wasted attempt | Low | Measured |
| L2 | Back-off is small and fixed: 0.5 s × attempt, no jitter, no cap | Retry policy | Low | Read from code |
| L3 | `connect()` and `close()` are not locked, while requests are | Thread safety | Low today | Read from code; the race was not hit in one run |

The review's L1–L4 are all correct. L1's count was low (it said 12; 15 was measured).
L5, L6 and L7 are new.

**No link to the aGate's drop-outs of 2026-12-05 is established.** These are defects in how
the library behaves when a connection fails. Nothing here shows the library caused a
failure.

## What was measured

Default settings were used (`retries=2`), with `timeout` cut to 1 s so each case runs in
seconds. With the default 20 s timeout, every timed-out step below takes 20 s instead of 1.

| Case | TCP attempts | `connects` reads | Time | Result | Socket left open |
|---|---|---|---|---|---|
| Gateway refuses, one read | **15** | 5 | 9.1 s | `TransportError` | no |
| Gateway accepts, never replies, one read | 3 (the read sent 3 times) | 3 | 4.5 s | `TimeoutError` | **yes** |
| Gateway accepts, never replies, login | 3 | 3 | 4.5 s | `TimeoutError` | **yes** |
| Gateway accepts, then closes at once | 3 | 3 | 1.5 s | `TransportError` | **yes** |
| Gateway refuses, `retries=0` | 1 | 1 | 0.0 s | `TransportError` | no |

**Late reply (L5).** `retries=0`, 1 s timeout. The listener answers the first `1301` after 1.5 s:

```
first  1301  -> TimeoutError
second 1301  -> returned the reply to the FIRST request (seq 1)
```

**Close from another thread (L3).** One `close()` from a second thread, 0.3 s into a
blocked read. The reading thread raised `TimeoutError`. The `AttributeError` the review
describes needs the close to land between two `recv` calls; one run did not hit that window.

The script is not in the repository; the cases are listed above so they can be rebuilt as
tests (see "Testing").

## Findings

### L5 — a late reply is returned to the next request (new)

**What happens.** `recv_frame` pairs a reply with its request by command type only
(`want_cmd`); `snno` is never compared. When a read times out on its final attempt, the
transport raises but keeps the socket and its frame buffer. If the reply then arrives, the
next request for the same command reads it as its own.

**When.**
- Always possible with `retries=0`.
- With retries, the reconnect between attempts clears the buffer, but the final attempt has
  no reconnect, so the same applies after the last one.

**Why it matters.** The caller gets a stale value with no error: an old power-flow
reading, or an old mode list after a mode change. This already happened once: on 2026-12-04
a late 1725 reply was read as the re-read in this repo's reserve test, and the script failed
on a missing key. A read with the same keys would have passed silently.

**Fix.**
1. After any failed request, close the socket and reset the frame buffer.
2. Also match `cmdType + snno`. **The aGate echoes `snno`** in every reply of two archived
   app captures from this site: 57 of 57 (2025-03-24) and 167 of 167 (2026-06-19). In the
   second, pairing by command order, as the library does today, mismatches 40 of 167 replies:
   171 requests got 167 replies, so the order slips. Pairing by `snno` matches all 167. The
   firmware of those captures is not recorded, so one read-only check on current firmware
   should confirm it before the library relies on `snno` alone.

### L1 — nested retries (review, corrected)

`_request_locked` makes `retries+1` passes. Each pass reconnects when the socket is gone, and
the failure handler reconnects again before the next pass. Each reconnect calls `connect()`,
which makes its own `retries+1` attempts. With the defaults that is 3 passes × 3 attempts,
plus 2 extra reconnects × 3 attempts: **15**.

- **Refused:** 15 attempts in about 9 s, nearly all of it back-off.
- **No answer at all:** each attempt can wait the full 20 s timeout, about 5 minutes for one
  read.

**Fix.** One connection attempt per pass, and one overall deadline per request.

### L6 — `connects` undercounts (new)

The counter goes up once per `connect()` call, not per TCP attempt: 15 attempts read as 5.
Its docstring says "real TCP connects", and the DC Bridge uses it to judge reconnect churn.
**Fix:** count attempts, or rename it and add a second counter.

### L4 — a failed login leaves its socket open (review, measured)

`_login_locked` closes the socket only between attempts, so the last one stays open after
the error. The client has no finaliser, so a caller that doesn't use `with` or `close()` holds
it until garbage collection. **Fix:** close on the way out of a failed login or request.

### L7 — a dead socket is kept (new)

After "connection closed by peer" or a final timeout, `_sock` stays set. The next call sends
on a dead connection, fails, and only then reconnects. It is one wasted attempt, and it is the
same root as L5. **Fix:** the same as L5.

### L2 — back-off (review)

The waits are 0.5 s, 1.0 s and so on, with no jitter and no limit across calls. Several
clients restarting together retry in step. Low on its own; L1 is what multiplies it.

### L3 — `connect()` / `close()` not locked (review)

Requests hold the lock; `connect()`, `close()` and `ensure_session()`'s connect do not. This is
safe with one thread per client, which is how the Bridge uses it today. It matters for a
shared, held session per gateway, which the Bridge plans
(david2069/franklinwh-direct-connect-bridge#1098). **Fix:** take the lock in both.

## What is right

- **Writes are not resent after a timeout** (#17). A write with no reply raises
  `WriteUnconfirmed` after one send. Covered by `tests/test_transport_writes.py`.
- **Requests on one client are serialised** by a lock, so two callers cannot interleave
  frames. Covered by `tests/test_session.py`.
- **A refused connect leaves no socket behind** (measured above).
- **The gateway's `9999` error frame raises** `GatewayRejected` instead of being returned as a
  reply (#1).

## Testing

**Yes, this needs tests.** None of the cases above is covered today: the existing tests prove
writes are not resent and that a held session reuses one connection, but nothing counts
connection attempts, times a failure, checks what a failed call leaves behind, or sends a
late reply.

The tests should use small local servers like the ones used here, not the hardware:
- These are failure paths, and making the aGate fail on purpose is not acceptable.
- A local server can be exact about timing (a reply 0.5 s after the timeout), and the aGate
  cannot.
- They run in seconds and need no Docker or VM.

**Proposed tests,** one per finding. Each is written to fail on today's code first (the
repo's rule that a test which passes without the fix proves nothing):

| Test | Server | Asserts |
|---|---|---|
| Late reply is never returned to the next call | replies 1.5 s late, timeout 1 s | the second call gets its own reply, or an error, never the first one's |
| Bounded attempts when refused | closed port | at most `retries+1` TCP attempts per request |
| Bounded time when silent | accepts, never replies | the request fails within one overall deadline |
| Counter is honest | closed port | `connects` equals the TCP attempts made |
| No socket left after failure | silent, and close-at-once | `connected` is false after the error, for both a read and a login |
| Close from another thread | silent | the reading thread gets a `TransportError`, never `AttributeError` (run many times to hit the window) |
| Writes still not resent | silent | one send, then `WriteUnconfirmed`; must still hold after the fix |

**What these tests prove, and what they don't.**
- They prove the library's own connection logic: counts, timing, and what it leaves behind.
- They say nothing about how the aGate reacts to repeated connections, or why it drops off
  Wi-Fi.
- One fact needs hardware: that current firmware still echoes `snno`, as the two older
  captures show. It is one read-only frame with a marked `snno`.

**Release.** L5 returns wrong data silently, so the fix should go out as its own release rather
than waiting for a large batch. The Bridge depends on this library, so it gets the upgrade
notes. Two behaviours will change for callers: fewer retries per request, and a closed socket
after a failure.

## Advice to the Bridge until the fix ships

- After any `TimeoutError`, call `close()` on the client before the next request. That clears
  L5 and L7.
- `retries=0` bounds L1 (1 attempt instead of 15), but makes L5 more likely, so it needs the
  rule above.
- Don't judge churn by `connects` until L6 is fixed.

These were sent to the Bridge session on 2026-12-06.
