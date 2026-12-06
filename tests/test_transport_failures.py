"""Connection-failure handling (#87, DEF-TRANSPORT-RETRY-NESTING).

Run against this library's in-process ``Emulator`` with its fault modes (``silent``,
``close``, a delayed reply), and a closed local port for "refused". The fault modes model
a failing gateway. They are not observations of the aGate; the one hardware fact these
tests rely on, that the aGate echoes ``snno``, was measured on V12R02B65D00 on 2026-12-06
(see #87).
"""
from __future__ import annotations

import socket
import threading
import time

import pytest

from franklinwh_direct_connect_api import DirectConnectClient, TransportError, WriteUnconfirmed
from franklinwh_direct_connect_api.emulator import Emulator
from franklinwh_direct_connect_api.transport import DirectConnectTransport

T = 0.5          # per-wait timeout used throughout


def _closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def emus():
    made = []

    def make(**kw):
        e = Emulator("127.0.0.1", 0, seed=1, **kw).start()
        made.append(e)
        return e
    yield make
    for e in made:
        e.stop()


def _transport(port, retries=2, **kw):
    return DirectConnectTransport("127.0.0.1", port, timeout=T, retries=retries,
                                  retry_backoff=0.01, wire_log=None, **kw)


# -- L5: a late reply is never returned to the next request --------------------------
@pytest.mark.parametrize("retries", [0, 1])
def test_a_late_reply_is_not_returned_to_the_next_request(emus, retries):
    emu = emus(reply_delay=T * 1.6, delay_first=1 + retries)
    t = _transport(emu.port, retries=retries)
    with pytest.raises((TimeoutError, TransportError)):
        t.request(1301, "X", {"opt": 0})
    time.sleep(T * 1.5)                       # the late reply would have arrived by now
    fr = t.request(1301, "X", {"opt": 0})
    assert fr.snno == t._snno                 # its own reply, not the stale one
    t.close()


def test_a_stale_frame_on_the_socket_is_discarded_and_counted(emus):
    emu = emus()
    t = _transport(emu.port)
    t.connect()
    sent = t.send_frame(1301, "X", {"opt": 0})          # an answer nobody waits for
    time.sleep(0.2)
    fr = t.request(1301, "X", {"opt": 0})
    assert fr.snno != sent and fr.snno == t._snno
    assert t.stale_frames == 1
    t.close()


# -- L1 / L6: bounded, honestly counted attempts ---------------------------------------
def test_refused_request_makes_at_most_retries_plus_one_attempts():
    t = _transport(_closed_port(), retries=2)
    with pytest.raises(TransportError):
        t.request(1301, "X", {"opt": 0})
    assert t.connect_attempts == 3
    assert t.connects == 0                    # nothing was established


def test_silent_gateway_fails_within_one_deadline(emus):
    emu = emus(fault="silent")
    t = _transport(emu.port, retries=2)
    t0 = time.monotonic()
    with pytest.raises((TimeoutError, TransportError)):
        t.request(1301, "X", {"opt": 0})
    elapsed = time.monotonic() - t0
    assert elapsed < 3 * T + 1.0
    assert emu.accepts == 3 and emu.frames_received == 3
    assert t.connect_attempts == 3 and t.connects == 3 and t.timeouts == 3


def test_connect_timeout_is_separate(emus):
    t = _transport(_closed_port(), connect_timeout=0.2)
    assert t.connect_timeout == 0.2 and t.timeout == T
    assert _transport(_closed_port()).connect_timeout == T     # defaults to timeout


# -- L4 / L7: nothing is left open after a failure --------------------------------------
@pytest.mark.parametrize("fault", ["silent", "close"])
def test_no_socket_left_open_after_a_failed_read(emus, fault):
    emu = emus(fault=fault)
    t = _transport(emu.port, retries=1)
    with pytest.raises((OSError, TransportError)):      # a reset surfaces as OSError
        t.request(1301, "X", {"opt": 0})
    assert t._sock is None


def test_no_socket_left_open_after_a_failed_login(emus):
    emu = emus(fault="silent")
    c = DirectConnectClient("127.0.0.1", emu.port, timeout=T, retries=1)
    with pytest.raises((TimeoutError, TransportError)):
        c.login()
    assert not c.connected


def test_a_failed_read_does_not_cost_the_next_call_an_attempt(emus):
    emu = emus(reply_delay=T * 1.6, delay_first=1)
    t = _transport(emu.port, retries=0)
    with pytest.raises((TimeoutError, TransportError)):
        t.request(1301, "X", {"opt": 0})
    before = t.connect_attempts
    t.request(1301, "X", {"opt": 0})
    assert t.connect_attempts == before + 1   # one fresh connect, no send on a dead socket
    t.close()


# -- L3: close() from another thread ----------------------------------------------------
def test_close_from_another_thread_never_raises_attribute_error(emus):
    emu = emus(fault="silent")
    t = _transport(emu.port, retries=0)
    errors = []

    def worker():
        try:
            t.request(1301, "X", {"opt": 0})
        except Exception as e:              # noqa: BLE001 - recording the type is the test
            errors.append(e)
    for _ in range(5):
        th = threading.Thread(target=worker)
        th.start()
        time.sleep(0.05)
        t.close()
        th.join(5)
    assert errors and not any(isinstance(e, AttributeError) for e in errors)


# -- unchanged guarantees ----------------------------------------------------------------
def test_a_write_with_no_reply_is_still_sent_once(emus):
    seen = []
    emu = emus(extra={1727: lambda req: seen.append(req)})
    c = DirectConnectClient("127.0.0.1", emu.port, timeout=T, retries=2)
    c.login()
    with pytest.raises(WriteUnconfirmed):
        c.transport.request(1727, c.equip_no, {"opt": 3, "current_id": 1})
    assert len(seen) == 1
    assert c.power_flow()                     # the client is usable afterwards
    c.close()


def test_happy_path_is_one_connection_one_login(emus):
    emu = emus()
    c = DirectConnectClient("127.0.0.1", emu.port, timeout=T, retries=2)
    c.ensure_session()
    for _ in range(5):
        c.power_flow()
    assert c.connects == 1 and c.transport.connect_attempts == 1
    assert c.counters == {"connect_attempts": 1, "connects": 1, "timeouts": 0,
                          "stale_frames": 0, "relogins": 0}
    assert emu.accepts == 1
    c.close()


# -- on_event hook: every socket opened is reported closed ------------------------------
def test_on_event_pairs_every_connect_with_a_close_through_failures(emus):
    events = []
    emu = emus(reply_delay=T * 1.6, delay_first=0)     # nothing delayed yet
    c = DirectConnectClient("127.0.0.1", emu.port, timeout=T, retries=1,
                            on_event=lambda name, t: events.append(name))
    c.ensure_session()          # login is answered at once
    emu.delay_first = emu.frames_received + 1        # delay the next request's reply
    c.power_flow()              # first pass times out, the retry reconnects and re-logs in
    c.close()
    assert events.count("connect") == events.count("close") == c.connects == 2
    assert "timeout" in events and "relogin" in events


def test_on_event_reports_failed_connects_and_survives_a_raising_hook():
    seen = []

    def hook(name, t):
        seen.append(name)
        raise RuntimeError("hook bug")
    t = _transport(_closed_port(), retries=1, on_event=hook)
    with pytest.raises(TransportError):
        t.request(1301, "X", {"opt": 0})
    assert seen == ["connect_failed", "connect_failed"]


# -- #1 part 2: an envelope-only result:0 reply to a read is not data -------------------
ENVELOPE = {"opt": 1, "result": 0, "reason": 0}     # the reply recorded on 2026-09-12


def _mode_list_emu(emus, empties):
    calls = {"n": 0}

    def h1725(req):
        calls["n"] += 1
        if calls["n"] <= empties:
            return dict(ENVELOPE)
        return {"current_id": 85232, "result": 0, "opt": 1,
                "list": [{"id": 85232, "name": "Self-Consumption"}]}
    return emus(extra={1725: h1725}), calls


def test_an_empty_read_reply_is_retried(emus):
    emu, calls = _mode_list_emu(emus, empties=1)
    t = _transport(emu.port, retries=1)
    fr = t.request(1725, "X", {"opt": 1})
    assert fr.data_area["current_id"] == 85232 and calls["n"] == 2
    t.close()


def test_an_empty_read_reply_raises_once_retries_are_spent(emus):
    from franklinwh_direct_connect_api import EmptyReply
    emu, calls = _mode_list_emu(emus, empties=5)
    t = _transport(emu.port, retries=1)
    with pytest.raises(EmptyReply) as ei:
        t.request(1725, "X", {"opt": 1})
    assert ei.value.data_area == ENVELOPE and calls["n"] == 2


def test_an_envelope_only_write_ack_is_still_data(emus):
    emu = emus(extra={1727: lambda req: {"opt": 3, "result": 0, "reason": 0}})
    t = _transport(emu.port)
    assert t.request(1727, "X", {"opt": 3, "current_id": 1}).data_area["result"] == 0
    t.close()


def test_an_unrecorded_command_is_not_judged(emus):
    from franklinwh_direct_connect_api import keysets
    cmd = 1211                                   # catalogued, but no reply ever recorded
    assert cmd not in keysets.recorded_reads()
    emu = emus(extra={cmd: lambda req: {"opt": 0, "result": 0, "reason": 0}})
    t = _transport(emu.port)
    assert t.request(cmd, "X", {"opt": 0}).data_area == {"opt": 0, "result": 0, "reason": 0}
    t.close()


# -- #98: the aGate's 1726 does not always echo snno ---------------------------------------
def test_mode_list_accepts_a_1726_with_another_snno(emus):
    emu = emus(stale_snno={1725: 999})            # every 1726 carries a foreign snno
    c = DirectConnectClient("127.0.0.1", emu.port, timeout=T, retries=0)
    c.ensure_session()
    assert c.mode_list()["current_id"]            # paired by cmdType, as before 0.10.1
    assert c.transport.stale_frames == 0
    c.close()


def test_other_replies_still_need_their_own_snno(emus):
    emu = emus(stale_snno={1301: 999})
    t = _transport(emu.port, retries=0)
    with pytest.raises((TimeoutError, TransportError)):
        t.request(1301, "X", {"opt": 0})
    assert t.stale_frames == 1


def test_only_login_and_power_flow_replies_are_snno_checked(emus):
    from franklinwh_direct_connect_api.transport import SNNO_CHECKED
    assert SNNO_CHECKED == {1102, 1302}
    emu = emus(stale_snno={1117: 999, 1409: 999})   # as the aGate did on 2026-12-06
    t = _transport(emu.port, retries=0)
    assert t.request(1117, "X", {"opt": 0}).cmd_type == 1118
    assert t.request(1409, "X", {"opt": 0}).cmd_type == 1410
    assert t.stale_frames == 0
    t.close()


def test_emulator_serves_the_recorded_shape_for_an_unmodelled_read(emus):
    emu = emus()
    c = DirectConnectClient("127.0.0.1", emu.port, timeout=T, retries=0)
    c.ensure_session()
    gen = c.transport.request(1901, c.equip_no, {"opt": 0}).data_area
    assert "genEn" in gen and gen["result"] == 0            # not an empty envelope
    c.close()
