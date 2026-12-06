"""A write that gets no reply is not sent again (#17); a 9999 error frame is not data (#1).

Run against this library's in-process ``Emulator`` (an approved emulator), with an
``extra`` handler that counts what arrives and stays silent, as the aGate did for 1727
on 2026-10-23 (Bridge G2 test, issue #17). The emulator only models the missing reply.
Whether the real aGate applies a write it never answers is not established.
"""
from __future__ import annotations

import pytest

from franklinwh_direct_connect_api import (DirectConnectClient, GatewayRejected,
                                           TransportError, WriteUnconfirmed, protocol)
from franklinwh_direct_connect_api.emulator import Emulator
from franklinwh_direct_connect_api.transport import (ERROR_CMD, DirectConnectTransport,
                                                     is_resendable)


def _silent_emulator(cmd: int, seen: list):
    def handler(req):
        seen.append(req)
        return None                    # no reply: the client times out
    return Emulator("127.0.0.1", 0, seed=1, extra={cmd: handler}).start()


def _client(emu, retries=2):
    c = DirectConnectClient("127.0.0.1", emu.port, timeout=0.5, retries=retries)
    c.login()
    return c


def test_a_timed_out_write_is_sent_once_and_raises():
    seen: list = []
    emu = _silent_emulator(1723, seen)
    try:
        with _client(emu) as c:
            c.transport.retry_backoff = 0
            with pytest.raises(WriteUnconfirmed) as ei:
                c.call(1723, {"opt": 1, "offgridSet": 0, "offgridSoc": 20})
            assert ei.value.cmd_type == 1723
            assert isinstance(ei.value, TransportError)       # old except clauses still catch it
            assert len(seen) == 1, f"write sent {len(seen)} times"
            # The session was re-established: the next call works.
            assert c.power_flow()["result"] == 0
    finally:
        emu.stop()


def test_a_timed_out_read_is_still_retried():
    seen: list = []
    emu = _silent_emulator(1723, seen)
    try:
        with _client(emu, retries=2) as c:
            c.transport.retry_backoff = 0
            with pytest.raises(TimeoutError):
                c.call(1723, {"opt": 0})
            assert len(seen) == 3                              # 1 + 2 retries, as before
    finally:
        emu.stop()


def test_resend_is_opt_in_per_call():
    seen: list = []
    emu = _silent_emulator(1723, seen)
    try:
        with _client(emu, retries=1) as c:
            c.transport.retry_backoff = 0
            with pytest.raises(TimeoutError):
                c.call(1723, {"opt": 1, "offgridSet": 0, "offgridSoc": 20}, resend=True)
            assert len(seen) == 2
    finally:
        emu.stop()


def test_named_write_methods_do_not_resend():
    seen: list = []
    emu = _silent_emulator(1727, seen)
    try:
        with _client(emu) as c:
            c.transport.retry_backoff = 0
            with pytest.raises(WriteUnconfirmed):
                c.call(1727, {"opt": 3, "current_id": 85232})
            assert len(seen) == 1
    finally:
        emu.stop()


@pytest.mark.parametrize("cmd,data,ok", [
    (1301, {"opt": 0}, True),
    (1725, {"opt": 1}, True),            # mode_list: a read with opt 1
    (1727, {"opt": 0}, True),
    (1727, {"opt": 3, "current_id": 1}, False),
    (1723, {"opt": 1}, False),
    (1205, {"opt": 1}, False),
    (1301, {}, False),                   # no opt: treated as a write
    (1301, None, False),
    (1301, [1, 2], False),
])
def test_is_resendable(cmd, data, ok):
    assert is_resendable(cmd, data) is ok


def test_failure_before_sending_still_retries_a_write():
    # Nothing reached the wire, so retrying cannot double-apply.
    t = DirectConnectTransport("host", retries=1, retry_backoff=0)
    attempts = {"reconnect": 0, "send": 0}

    class _Sock:
        def close(self):
            pass

    def reconnect():
        attempts["reconnect"] += 1
        if attempts["reconnect"] == 1:
            raise TransportError("refused")
        t._sock = _Sock()

    def send(*a, **k):
        attempts["send"] += 1
    t._connect_once = reconnect
    t.send_frame = send
    reply = protocol.Frame(1724, "E", {"opt": 1, "result": 0})
    t.recv_frame = lambda **k: reply
    assert t.request(1723, "E", {"opt": 1}) is reply
    assert attempts["send"] == 1


def test_error_frame_9999_raises_instead_of_returning():
    emu = Emulator("127.0.0.1", 0, seed=1).start()
    try:
        with _client(emu) as c:
            # Make the emulator answer 1301 with the generic error frame.
            emu._reply_to_orig = emu._reply_to
            emu._reply_to = lambda fr: (protocol.encode_frame(
                ERROR_CMD, emu.equip_no, {"result": 1, "reason": 4}, snno=fr.snno)
                if fr.cmd_type == 1301 else emu._reply_to_orig(fr))
            with pytest.raises(GatewayRejected) as ei:
                c.power_flow()
            assert ei.value.cmd_type == 1301
            assert ei.value.data_area == {"result": 1, "reason": 4}
            assert c.mode_list()["result"] == 0       # other replies are unaffected
    finally:
        emu.stop()
