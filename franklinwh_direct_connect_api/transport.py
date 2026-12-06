"""
TCP transport for the FranklinWH aGate local broker protocol.

This connects to a host speaking the TCP/9000 frame protocol, performs the
login handshake, and exchanges request/response frames.

Connecting (Direct / hotspot mode)
----------------------------------
The aGate listens on TCP/9000 on its **own WiFi hotspot** (the "Direct
Connection" AP it broadcasts, e.g. SSID ``AP_<serial-suffix>``). The FranklinWH
mobile app joins that hotspot and connects to the gateway's AP-side address
(``10.100.1.1`` in captured traffic) on port 9000.

``DirectConnectTransport`` plays the **mobile-app client** role: join the FranklinWH
hotspot, then point it at the hotspot gateway IP. (In the capture the client
``10.100.1.81`` is the phone and ``10.100.1.1:9000`` is the aGate.)
"""

from __future__ import annotations

import logging
import socket
import threading
import time
from typing import Any, Callable

from . import protocol
from .protocol import Frame

_log = logging.getLogger(__name__)

DEFAULT_PORT = 9000
DEFAULT_TIMEOUT = 20.0   # seconds; generous for slow/flaky local wifi
DEFAULT_RETRIES = 2      # transient reconnect-retries per connect/request
ERROR_CMD = 9999         # aGate's generic error/unsupported-cmdType response frame
LOGIN_EQUIP = "00000000"
#: The 1101 request body, and it is ACCEPTED as-is: measured on the reference aGate
#: 2026-10-31 (IBG_VER V12R02B60D00_260924, protocolVer V1.12.02), this request returns
#: ``result: 0, reason: 0`` with the full 27-key manifest.
#:
#: **Do not drop ``minProtocolVer``.** A 1101 of just ``{"opt": 0}`` has been recorded
#: answering ``result: 1, reason: -2`` (see ``_login_locked``). It is not established
#: whether the missing field or the repeat login caused that, so keep both keys.
#:
#: The reply is still NOT validated against ``result`` -- see ``_login_locked`` for why.
LOGIN_DATA_AREA = {"opt": 0, "minProtocolVer": "V1.00.00"}


#: Names passed to ``on_event``: a TCP connection established or a connect attempt that
#: failed, a socket actually closed (by ``close()`` or after a failure), a re-login after a
#: reconnect, a wait that timed out, and a stale reply discarded.
EVENTS = ("connect", "connect_failed", "close", "relogin", "timeout", "stale_frame")


class TransportError(RuntimeError):
    pass


class WriteUnconfirmed(TransportError):
    """A write was sent and no reply came back, so whether the aGate applied it is unknown.

    The transport does **not** send a write again after a timeout or a dropped connection
    (issue #17): a missing reply does not show the write was not applied, and a resend could
    apply it twice or race a slow first apply. It reconnects (so the next call works) and
    raises this instead. Read the value back to learn what happened, or pass
    ``resend=True`` to :meth:`DirectConnectTransport.request` to opt in to resending.
    """

    def __init__(self, cmd_type: int, cause: BaseException):
        self.cmd_type = cmd_type
        self.cause = cause
        super().__init__(
            f"write {cmd_type} sent, no reply ({cause}); not resent. "
            f"Whether it was applied is unknown: read it back.")


#: Reply cmdTypes whose ``snno`` must equal the request's (#87, #98). Only these: the aGate
#: echoed ``snno`` on them every time it was measured (V12R02B65D00, 2026-12-06: 1102 on
#: every login, 1302 on 10/10 reads plus earlier runs). On other replies it does not
#: reliably echo it: on the same day 1118 (2/10), 1114, 1726, 1410, 1834 and 1202 came
#: back carrying another request's ``snno``, some never sent on that connection, and the
#: request's own reply never arrived. Everything else is paired by cmdType alone, as in
#: 0.10.0; dropping the socket after any failure (0.10.1) keeps a late reply from reaching
#: a later request on the same connection.
SNNO_CHECKED = frozenset({1102, 1302})

#: The status fields every reply carries. A read reply with nothing else carries no data.
ENVELOPE_KEYS = frozenset({"opt", "result", "reason"})


class EmptyReply(TransportError):
    """A read was answered ``result: 0`` with only the status envelope, and no data (#1).

    Seen once on hardware: a 1725 mode-list read under 16 concurrent exchanges answered
    ``{"opt": 1, "result": 0, "reason": 0}`` (V12R02B30D06, 2026-09-12), where a normal
    reply carries ``current_id`` and ``list``. It is raised only for commands whose
    recorded read replies all carry data (:func:`keysets.recorded_reads`), and a read is
    retried before it is raised, as after a timeout.
    """

    def __init__(self, cmd_type: int, data_area: Any):
        self.cmd_type = cmd_type
        self.data_area = data_area
        super().__init__(f"request {cmd_type} answered with no data: {data_area!r}")


class GatewayRejected(TransportError):
    """The aGate answered a request with its generic ``9999`` error frame (issue #1).

    Before this change that frame was returned to the caller as if it were the reply.
    ``data_area`` holds the error frame's body as received.
    """

    def __init__(self, cmd_type: int, data_area: Any):
        self.cmd_type = cmd_type
        self.data_area = data_area
        super().__init__(f"request {cmd_type} answered with error frame {ERROR_CMD}: {data_area!r}")


#: Requests with a non-zero ``opt`` that are recorded as reads, so are safe to resend.
#: 1725 ``opt:1`` is the mode-list read (``DirectConnectClient.mode_list``).
_READS_WITH_NONZERO_OPT = frozenset({(1725, 1)})


def is_resendable(cmd_type: int, data_area: Any) -> bool:
    """True if a request may be sent again after a timeout: a read, by its ``opt``.

    Anything else is treated as a write, including a dataArea with no ``opt`` and any
    unrecognised non-zero ``opt``. That errs towards not resending.
    """
    if not isinstance(data_area, dict) or "opt" not in data_area:
        return False
    opt = data_area["opt"]
    return opt == 0 or (int(cmd_type), opt) in _READS_WITH_NONZERO_OPT


class DirectConnectTransport:
    """
    Synchronous framed TCP client.

    Example
    -------
    >>> with DirectConnectTransport("10.100.1.1") as t:
    ...     manifest = t.login()                       # 1101 -> 1102
    ...     equip = manifest.data_area["IBG_SN"]
    ...     flow = t.request(1301, equip, {"opt": 0})  # -> 1302
    """

    def __init__(self, host: str, port: int = DEFAULT_PORT, *,
                 timeout: float = DEFAULT_TIMEOUT, retries: int = DEFAULT_RETRIES,
                 retry_backoff: float = 0.5, wire_log: Any | None = None,
                 connect_timeout: float | None = None,
                 on_event: Callable[[str, "DirectConnectTransport"], None] | None = None):
        #: Optional ``WireLog``. Hooked at the frame level rather than at ``request``
        #: so it captures the 1101/1102 login too -- which is the one exchange a caller
        #: never makes explicitly and the one most often needed in a bug report.
        if wire_log is None:
            from . import wirelog as _wirelog
            wire_log = _wirelog.get_default()
        self.wire_log = wire_log
        self.host = host
        self.port = port
        self.timeout = timeout
        #: Seconds to wait for a TCP connect. Defaults to ``timeout`` (#87).
        self.connect_timeout = timeout if connect_timeout is None else connect_timeout
        self.retries = retries
        self.retry_backoff = retry_backoff
        self._sock: socket.socket | None = None
        self._stream = protocol.FrameStream()
        self._pending: list[Frame] = []
        self._snno = 0
        self.equip_no: str | None = None
        self._logged_in = False   # re-login after a transient reconnect
        self._login_data_area: Any | None = None
        #: Serialises a whole request (send AND the matching receive) so a transport
        #: can be HELD and shared. The hazard is interleaving, not either half alone:
        #: two concurrent callers on one socket would mis-pair responses through the
        #: shared frame stream, `_pending` and `_snno`. Re-entrant because `request`
        #: re-enters via `_ensure_connected` -> `_do_login`.
        #:
        #: Serialising is correct rather than a limitation: the device is the scarce
        #: resource, so queueing two callers on one socket is the right answer and
        #: opening a second socket to avoid queueing is the failure mode.
        self._lock = threading.RLock()
        #: TCP connections established. Without it, "the session is being reused" is
        #: unverifiable. Before #87 this counted ``connect()`` calls, which undercounted
        #: when a call retried.
        self.connects = 0
        #: TCP connect attempts, successful or not (#87).
        self.connect_attempts = 0
        #: Waits for a reply that ran out of time.
        self.timeouts = 0
        #: Replies discarded because their ``snno`` was not the request's: late answers
        #: to an earlier request on the same socket.
        self.stale_frames = 0
        #: Automatic re-logins after a reconnect.
        self.relogins = 0
        #: The snno of the request now awaiting a reply, or None.
        self._want_snno: int | None = None
        #: Optional ``on_event(name, transport)`` callback (#87), so a caller can attribute
        #: each socket to whoever asked for it. ``name`` is one of :data:`EVENTS`. It is
        #: called on the requesting thread with the transport's lock held, so keep it
        #: quick. An exception from it is logged and swallowed.
        self.on_event = on_event

    # -- connection lifecycle ------------------------------------------------
    def _emit(self, name: str) -> None:
        cb = self.on_event
        if cb is None:
            return
        try:
            cb(name, self)
        except Exception:                       # noqa: BLE001 - a hook must not break I/O
            _log.exception("on_event(%r) raised; ignored", name)

    def _connect_once(self) -> None:
        """One TCP connect attempt. No retries: callers own the retry policy (#87)."""
        self.connect_attempts += 1
        try:
            sock = socket.create_connection((self.host, self.port), self.connect_timeout)
        except OSError as e:
            self._emit("connect_failed")
            raise TransportError(f"could not connect to {self.host}:{self.port}: {e}") from e
        sock.settimeout(self.timeout)
        self._sock = sock
        self.connects += 1
        self._emit("connect")

    def connect(self) -> None:
        """Open the socket if it is not open, with up to ``retries`` further attempts.

        Requests and logins do not call this: they make one attempt per pass, so retries
        never nest (#87).
        """
        with self._lock:
            if self._sock is not None:
                return
            last: Exception | None = None
            for attempt in range(self.retries + 1):
                try:
                    self._connect_once()
                    return
                except TransportError as e:
                    last = e
                    if attempt < self.retries:
                        _log.warning("connect to %s:%s failed (%s); retry %d/%d",
                                     self.host, self.port, e.__cause__, attempt + 1,
                                     self.retries)
                        time.sleep(self.retry_backoff * (attempt + 1))
            raise TransportError(
                f"could not connect to {self.host}:{self.port} after "
                f"{self.retries + 1} attempt(s): {last.__cause__ if last else None}"
            ) from last

    def _drop(self) -> None:
        """Close the socket and forget everything buffered on it.

        Called after any failure, the last attempt included, so a reply that arrives late
        can never be read as the answer to a later request, and a dead socket is never
        used again (#87).
        """
        with self._lock:
            sock, self._sock = self._sock, None
            self._stream = protocol.FrameStream()
            self._pending = []
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
                self._emit("close")

    def _ensure_connected(self) -> None:
        """One connect attempt if the socket is closed, then re-login if the session had
        one."""
        if self._sock is None:
            self._connect_once()
            if self._logged_in:
                self.relogins += 1
                self._emit("relogin")
                self._do_login()

    def close(self) -> None:
        self._drop()

    def __enter__(self) -> "DirectConnectTransport":
        self.connect()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- framing -------------------------------------------------------------
    def _next_snno(self) -> int:
        self._snno += 1
        return self._snno

    def send_frame(
        self,
        cmd_type: int,
        equip_no: str,
        data_area: Any,
        *,
        time_stamp: int | None = None,
        snno: int | None = None,
        seed: int | None = None,
    ) -> int:
        """Encode and send a frame. Returns the snno used."""
        if self._sock is None:
            raise TransportError("not connected")
        s = self._next_snno() if snno is None else snno
        ts = int(time.time()) if time_stamp is None else time_stamp
        wire = protocol.encode_frame(
            cmd_type, equip_no, data_area, time_stamp=ts, snno=s, seed=seed
        )
        self._sock.sendall(wire)
        if self.wire_log is not None:
            self.wire_log.log("req", cmd_type, data_area, equip_no=equip_no)
        self._t_sent = time.monotonic()
        return s

    #: Monotonic clock at the last send, for the round-trip time in the wire log.
    _t_sent: float | None = None

    def _log_rx(self, fr: Frame) -> Frame:
        """Record a received frame, with the round-trip time when one is known."""
        if self.wire_log is not None:
            elapsed = None
            if self._t_sent is not None:
                elapsed = (time.monotonic() - self._t_sent) * 1000.0
            self.wire_log.log("resp", fr.cmd_type, fr.data_area,
                              equip_no=fr.equip_no, elapsed_ms=elapsed)
        return fr

    def _matches(self, fr: Frame, want_cmd: int | None) -> bool:
        """A frame satisfies a wait if it is the wanted response, any frame (when
        ``want_cmd`` is None), or the aGate's generic ``9999`` error response (which
        terminates the wait for an unsupported/rejected cmdType).

        For the replies in :data:`SNNO_CHECKED` the wanted response must also carry the
        waiting request's ``snno``; one with another ``snno`` is counted and dropped, never
        returned. Other replies are paired by cmdType alone, because the aGate does not
        reliably echo ``snno`` on them (#98). ``9999`` is never checked."""
        if want_cmd is None or fr.cmd_type == ERROR_CMD:
            return True
        if fr.cmd_type != want_cmd:
            return False
        if (self._want_snno is not None and fr.snno != self._want_snno
                and fr.cmd_type in SNNO_CHECKED):
            self.stale_frames += 1
            self._emit("stale_frame")
            _log.warning("discarded a stale %s reply (snno %s, awaiting %s)",
                         fr.cmd_type, fr.snno, self._want_snno)
            return False
        return True

    def recv_frame(self, *, want_cmd: int | None = None) -> Frame:
        """
        Read the next frame (optionally the next matching ``want_cmd``).
        Buffers any non-matching frames for later reads.
        """
        sock = self._sock
        if sock is None:
            raise TransportError("not connected")
        # serve from buffer first; stale replies are dropped from it, not kept
        keep: list[Frame] = []
        found: Frame | None = None
        for fr in self._pending:
            if found is None and self._matches(fr, want_cmd):
                found = fr
            elif want_cmd is None or fr.cmd_type != want_cmd:
                keep.append(fr)
        self._pending = keep
        if found is not None:
            return self._log_rx(found)
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            sock.settimeout(remaining)
            try:
                chunk = sock.recv(8192)
            except (socket.timeout, TimeoutError):
                break
            if not chunk:
                raise TransportError("connection closed by peer")
            for fr in self._stream.feed(chunk):
                if self._matches(fr, want_cmd):
                    return self._log_rx(fr)
                if want_cmd is None or fr.cmd_type != want_cmd:
                    self._pending.append(fr)
        self.timeouts += 1
        self._emit("timeout")
        if self.wire_log is not None:
            # A timeout is the single most useful thing a wire log can record: the
            # request is already in the file, so the gap is visible rather than implied.
            self.wire_log.log("resp", want_cmd or 0, None,
                              error=f"timeout after {self.timeout}s")
        raise TimeoutError(f"no frame{f' {want_cmd}' if want_cmd else ''} within {self.timeout}s")

    # -- request/response ----------------------------------------------------
    #: The most recent ``{"cmdType", "dataArea"}`` actually put on the wire.
    last_request: dict | None = None

    def request(self, cmd_type: int, equip_no: str, data_area: Any | None = None, *,
                resend: bool | None = None) -> Frame:
        """Send a request and return its paired response frame.

        On a transient failure (timeout, connection reset) the transport reconnects
        (re-logging in if a login was performed). A **read** (``opt`` 0, see
        :func:`is_resendable`) is then sent again, up to ``self.retries`` times.

        A **write is not sent again** once it has gone out: the transport reconnects and
        raises :class:`WriteUnconfirmed`, because a missing reply does not show the write
        was not applied (#17). Pass ``resend=True`` to opt in to resending it.

        If the aGate answers with its generic ``9999`` error frame, this raises
        :class:`GatewayRejected` rather than returning that frame as the reply (#1).
        """
        # Record the frame we are about to send, so callers can SHOW what was sent
        # rather than asking anyone to trust a reconstruction. Overwritten per call.
        self.last_request = {"cmdType": int(cmd_type), "dataArea": data_area}

        from . import catalog
        if data_area is None:
            data_area = {"opt": 0}
        want = catalog.response_for(cmd_type)
        if resend is None:
            resend = is_resendable(cmd_type, data_area)
        with self._lock:
            fr = self._request_locked(cmd_type, equip_no, data_area, want, resend)
        if fr.cmd_type == ERROR_CMD and want != ERROR_CMD:
            raise GatewayRejected(cmd_type, fr.data_area)
        return fr

    @staticmethod
    def _check_not_empty(cmd_type: int, data_area: Any, want: int | None, fr: Frame) -> None:
        """Raise :class:`EmptyReply` for a read of a recorded command answered with only
        the status envelope and ``result: 0`` (#1). Writes are never checked: their acks
        are envelope-only by design."""
        if want is None or fr.cmd_type != want or not is_resendable(cmd_type, data_area):
            return
        body = fr.data_area
        if not isinstance(body, dict) or body.get("result") != 0:
            return
        if set(body) <= ENVELOPE_KEYS:
            from . import keysets
            if int(cmd_type) in keysets.recorded_reads():
                raise EmptyReply(cmd_type, body)

    def _await(self, want: int | None, snno: int) -> Frame:
        """Wait for the reply to the request sent with ``snno``."""
        self._want_snno = snno if want is not None else None
        try:
            return self.recv_frame(want_cmd=want)
        finally:
            self._want_snno = None

    def _request_locked(self, cmd_type: int, equip_no: str, data_area: Any,
                        want: int | None, resend: bool = True) -> Frame:
        """Up to ``retries + 1`` passes, each with at most one TCP connect attempt (#87).

        Any failure drops the socket and its buffer before the next pass or the raise, so
        a late reply cannot reach a later request and a dead socket is not reused.
        """
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            sent = False
            try:
                self._ensure_connected()
                sent = True     # from here on, part or all of the frame may be on the wire
                snno = self.send_frame(cmd_type, equip_no, data_area)
                fr = self._await(want, snno)
                self._check_not_empty(cmd_type, data_area, want, fr)
                return fr
            except (TransportError, TimeoutError, OSError) as e:
                last = e
                self._drop()
                if sent and not resend:
                    _log.warning("write %s sent, no reply (%s); NOT resending", cmd_type, e)
                    raise WriteUnconfirmed(cmd_type, e) from e
                if attempt < self.retries:
                    _log.warning("request %s failed (%s); retrying (attempt %d/%d)",
                                 cmd_type, e, attempt + 1, self.retries)
                    time.sleep(self.retry_backoff * (attempt + 1))
        raise last if last is not None else TransportError("request failed")

    def login(self, *, data_area: Any | None = None) -> Frame:
        """
        Perform the 1101 handshake and return the 1102 manifest frame.
        Also records ``equip_no`` (IBG_SN) for subsequent requests, and marks the
        session so a transient reconnect re-logs-in automatically.

        Retries the handshake on transient failures (login is the entry point for
        every command, so it must be as resilient as ``request``).
        """
        with self._lock:
            return self._login_locked(data_area)

    def _login_locked(self, data_area: Any | None) -> Frame:
        """Send 1101 and accept the 1102 reply WITHOUT checking ``result``.

        Deliberate, and the evidence is specific about when ``result`` is non-zero.

        A **full** login -- ``{opt: 0, minProtocolVer: ...}``, first on the connection --
        answers ``result: 0, reason: 0`` (measured on the reference aGate 2026-10-31,
        IBG_VER V12R02B60D00_260924).

        A **1101 of just** ``{"opt": 0}``, with ``minProtocolVer`` omitted and sent as a
        second login on an already-authenticated connection, answers
        ``result: 1, reason: -2`` -- and still returns a 1102 manifest. That is the
        Direct Connect Bridge's stored record of 2026-10-20T20:10:50Z, reported to this
        session via the Emulator session and NOT reproduced here. Which of the two
        differences causes it -- the missing ``minProtocolVer``, or the repeat login on
        one session -- is **not established**.

        So a ``result == 0`` gate would not break the normal path, and the reason to stay
        permissive is the pattern across cmdTypes: on this protocol ``result=1`` with a
        negative ``reason`` means "the request was not the shape I expected", and the
        device **serves the payload anyway**. The catalogue records it for 1103 (request
        omitting ``devNum``) and 1123 (returns the aGate serial regardless). Login is the
        exchange every other call depends on, so rejecting a reply that carries a perfectly
        good manifest would turn a request-shape quirk into a total outage.

        If login should become stricter, gate on the manifest being USABLE -- ``IBG_SN``
        present -- rather than on ``result``.
        """
        self._login_data_area = data_area
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                if self._sock is None:
                    self._connect_once()
                resp = self._do_login()
                self._logged_in = True
                return resp
            except (TransportError, TimeoutError, OSError) as e:
                last = e
                self._drop()            # the last attempt too: no socket left open (#87)
                if attempt < self.retries:
                    _log.warning("login failed (%s); reconnecting (attempt %d/%d)",
                                 e, attempt + 1, self.retries)
                    time.sleep(self.retry_backoff * (attempt + 1))
        raise last if last is not None else TransportError("login failed")

    def _do_login(self) -> Frame:
        sent = self.send_frame(
            1101, LOGIN_EQUIP,
            LOGIN_DATA_AREA if self._login_data_area is None else self._login_data_area,
            seed=protocol.SEED_LOGIN,
        )
        resp = self._await(1102, sent)
        if isinstance(resp.data_area, dict):
            self.equip_no = resp.data_area.get("IBG_SN") or resp.equip_no
        return resp

