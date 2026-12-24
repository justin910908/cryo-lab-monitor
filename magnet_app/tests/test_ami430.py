"""AMI430 驅動測試：對著 fake_ami430 的假 430 伺服器驗證協定、Hello、逾時與回覆錯位鎖死、
指令被拒偵測、讀回比對、參數驗證、ramp_to 的連鎖行為與執行緒安全。"""
import threading
import time

import pytest

from ami430_control import AMI430, STATE_NAMES, DONE_STATES, InstrumentError
from fake_ami430 import FakeAMI430Server, FakeMagnet


def wait_until(pred, timeout=2.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


@pytest.fixture
def srv():
    with FakeAMI430Server(FakeMagnet(speed=6000.0)) as s:
        yield s


def connect(srv, **kw):
    kw.setdefault("timeout", 2.0)
    kw.setdefault("hello", True)          # 假伺服器在隨機埠上，但行為同 7180（會送 Hello）
    return AMI430("127.0.0.1", srv.port, **kw)


# ---------- 連線與 Hello ----------
def test_connect_consumes_hello_and_reads_name(srv):
    with connect(srv, expect_name="X-AX") as m:
        assert m.name == "TEST_X-AX"
        assert "430-99-001" in m.idn()            # 若 Hello 沒被吃掉，這裡會拿到 Hello 文字
        assert m.state() == 8
        assert m.state_name() == "AT ZERO"
        assert m.units() == ("T", "min")
        assert m.require_units() == ("T", "min")
        assert m.field() == 0.0 and m.current() == 0.0 and m.target() == 0.0
        assert m.quenched() is False and m.quench_count() == 0
        assert m.persistent() is False and m.pswitch_installed() is False
        assert m.error_count() == 0
        assert m.errors() == []
        assert m.startup_errors == []
    assert m.broken


def test_unknown_port_detects_hello_automatically():
    with FakeAMI430Server(FakeMagnet()) as s:            # 隨機埠（像轉發）且有 Hello：自動偵測
        with AMI430("127.0.0.1", s.port, timeout=2.0) as m:
            assert m.name == "TEST_X-AX"
            assert "430-99-001" in m.idn()


def test_no_hello_port_behaviour():
    with FakeAMI430Server(FakeMagnet(), send_hello=False) as s:
        with AMI430("127.0.0.1", s.port, timeout=2.0) as m:   # 隨機埠、沒有 Hello：等 0.5 s 後照常使用（像 7185）
            assert m.name == "TEST_X-AX"


def test_wrong_hello_text_is_rejected():
    with FakeAMI430Server(FakeMagnet(), send_hello=b"SSH-2.0-OpenSSH_9.6\r\nwelcome\r\n") as s:
        with pytest.raises(ConnectionError, match="不是 Model 430 的 Hello"):
            AMI430("127.0.0.1", s.port, timeout=2.0, hello=True)
        assert wait_until(lambda: s.magnet.connections == 0)


def test_port_23_is_refused_before_connecting():
    with pytest.raises(ValueError, match="23"):
        AMI430("127.0.0.1", 23, timeout=0.5)


def test_expect_name_mismatch_closes_socket(srv):
    with pytest.raises(RuntimeError, match="不含預期"):
        connect(srv, expect_name="Z-AX")
    assert wait_until(lambda: srv.magnet.connections == 0), "初始化失敗後 socket 必須關閉"


def test_startup_errors_are_drained(srv):
    srv.magnet.errors.append('-101,"Unrecognized command"')     # 面板或其他程式留下的錯誤
    with connect(srv) as m:
        assert m.startup_errors == ['-101,"Unrecognized command"']
        m.pause()
        m.set_target(0.1)                                       # 舊錯誤不會被誤判成這個指令被拒
        assert srv.magnet.target == pytest.approx(0.1)


def test_limits_reads_presets(srv):
    with connect(srv) as m:
        lim = m.limits()
    assert lim["coil_const"] == pytest.approx(0.016)
    assert lim["current_limit"] == pytest.approx(65.0)
    assert lim["max_field"] == pytest.approx(0.016 * 65.0)
    assert lim["segments"] == [(0.05, 1.0)]
    assert lim["units"] == ("T", "min")


# ---------- 逾時與回覆錯位 → 連線鎖死 ----------
def test_timeout_marks_connection_broken(srv):
    m = connect(srv, timeout=0.3)
    srv.magnet.hang = True
    t0 = time.time()
    with pytest.raises(ConnectionError, match="沒有回覆"):
        m.state()
    assert 0.2 < time.time() - t0 < 1.5
    assert m.broken and "逾時" in m.broken_reason
    srv.magnet.hang = False
    t0 = time.time()
    with pytest.raises(ConnectionError, match="連線已失效"):     # 之後每個指令都立刻 raise，不會重用錯位的連線
        m.field()
    assert time.time() - t0 < 0.1


def test_unknown_query_times_out_like_real_device(srv):
    m = connect(srv, timeout=0.3)
    with pytest.raises(ConnectionError):
        m.query("BOGUS:QUERY?")
    assert m.broken
    with connect(srv) as m2:
        assert m2.startup_errors == ['-201,"Unrecognized query"']


def test_unsolicited_line_is_treated_as_desync(srv):
    with connect(srv) as m:
        srv.magnet.inject.append("MSG_DISP_UPDATE:: +0.25 T - Mode: Holding ::0::1::0::1::0::0")
        with pytest.raises(ConnectionError, match="錯位"):
            m.state()                                            # 讀到廣播行而不是狀態碼
        assert m.broken
        with pytest.raises(ConnectionError, match="連線已失效"):
            m.field()                                            # 不會把 STATE? 的回覆當成磁場


def test_out_of_range_units_reply_is_desync():
    with FakeAMI430Server(FakeMagnet(field_units=7)) as s:
        with AMI430("127.0.0.1", s.port, timeout=2.0, hello=True) as m:
            with pytest.raises(ConnectionError):
                m.require_units()                                # 以前會把 7 當成 "T" 而通過
            assert m.broken


def test_write_rejects_embedded_terminators(srv):
    with connect(srv) as m:
        with pytest.raises(ValueError):
            m.write("PAUSE;ZERO")
        with pytest.raises(ValueError):
            m.write("PAUSE\nZERO")
        assert m.state() == 8                     # 連線仍健康


def test_closed_connection_raises(srv):
    m = connect(srv)
    m.close()
    with pytest.raises(ConnectionError):
        m.state()
    assert wait_until(lambda: srv.magnet.connections == 0)


# ---------- 設定指令：握手、錯誤佇列、讀回 ----------
def test_set_ramp_rate_format_handshake_and_readback(srv):
    with connect(srv) as m:
        m.set_ramp_rate(0.025, 1.0)
        assert srv.magnet.segments[0] == (0.025, 1.0)
        cmds = srv.magnet.commands
        i = cmds.index("CONF:RAMP:RATE:FIELD 1,0.025000,1.0000")
        assert cmds[i + 1:i + 4] == ["*OPC?", "SYST:ERR?", "RAMP:RATE:FIELD:1?"]
        for bad in (0, -0.01, 1e-7, float("nan"), float("inf"), "abc"):
            with pytest.raises(ValueError):
                m.set_ramp_rate(bad, 1.0)
        with pytest.raises(ValueError):
            m.set_ramp_rate(0.01, 0)
        with pytest.raises(ValueError):
            m.set_ramp_rate(0.01, 1.0, segment=0)
        assert srv.magnet.segments[0] == (0.025, 1.0)      # 無效參數沒有送出去
        assert srv.magnet.errors == []


def test_rejected_ramp_rate_raises_and_keeps_old_setting(srv):
    with connect(srv) as m:
        with pytest.raises(InstrumentError, match="Out of range"):
            m.set_ramp_rate(0.01, 1.0, segment=2)          # 只有 1 段：430 拒絕
        assert srv.magnet.segments == [(0.05, 1.0)]
        assert m.error_count() == 0                        # 錯誤已被讀走
        m.set_ramp_rate(0.02, 1.0)                         # 連線仍健康
        assert srv.magnet.segments == [(0.02, 1.0)]


def test_set_target_limits(srv):
    with connect(srv) as m:
        m.pause()
        m.set_target(0.5)
        assert srv.magnet.target == pytest.approx(0.5)
        with pytest.raises(ValueError, match="超過單軸上限"):
            m.set_target(2.0)                               # > coil × I_lim
        with pytest.raises(ValueError, match="超過單軸上限"):
            m.set_target(0.5, max_field=0.1)
        with pytest.raises(ValueError):
            m.set_target(float("nan"))
        assert srv.magnet.target == pytest.approx(0.5)
        assert srv.magnet.errors == []


def test_target_rejected_by_430_raises_and_ramp_to_does_not_move():
    # 430 自己的上限（coil × I_lim ≈ 0.3 T）比呼叫端給的 max_field 低：430 拒絕並保留舊目標
    with FakeAMI430Server(FakeMagnet(ilim=0.3 / 0.016)) as s:
        with AMI430("127.0.0.1", s.port, timeout=2.0, hello=True) as m:
            m.pause()
            with pytest.raises(InstrumentError, match="Out of range"):
                m.set_target(0.8, max_field=1.0)
            assert s.magnet.target == 0.0
            with pytest.raises(InstrumentError):
                m.ramp_to(0.8, poll=0.01, max_field=1.0)    # 以前會回報「已到達」0.0 T
            assert s.magnet.state == 3 and s.magnet.b == 0.0


def test_require_units_rejects_kilogauss():
    with FakeAMI430Server(FakeMagnet(field_units=0)) as s:
        with AMI430("127.0.0.1", s.port, timeout=2.0, hello=True) as m:
            assert m.units() == ("kG", "min")
            with pytest.raises(RuntimeError, match="單位"):
                m.require_units()


def test_require_units_rejects_per_second():
    with FakeAMI430Server(FakeMagnet(rate_units=0)) as s:
        with AMI430("127.0.0.1", s.port, timeout=2.0, hello=True) as m:
            assert m.units() == ("T", "s")
            with pytest.raises(RuntimeError, match="單位"):
                m.require_units()


# ---------- ramp_to ----------
def test_ramp_to_reaches_target(srv):
    with connect(srv) as m:
        b = m.ramp_to(0.1, poll=0.01)
    assert b == pytest.approx(0.1, abs=1e-6)
    assert srv.magnet.state in DONE_STATES


def test_ramp_to_pauses_before_changing_target(srv):
    with connect(srv) as m:
        m.ramp_to(0.1, poll=0.01)
        n = len(srv.magnet.commands)
        m.ramp_to(0.2, poll=0.01)
        new = srv.magnet.commands[n:]
    # HOLDING 時改目標會立刻開始 ramp（p.149）：必須先 PAUSE 再改目標，最後才 RAMP
    assert new.index("PAUSE") < new.index("CONF:FIELD:TARG 0.200000") < new.index("RAMP")


def test_ramp_to_never_ramps_while_interlock_unsafe(srv):
    seen = []

    def interlock():
        seen.append((srv.magnet.state, srv.magnet.b))
        return len(seen) > 3                 # 前三次不安全

    with connect(srv) as m:
        n0 = len(srv.magnet.commands)
        b = m.ramp_to(0.1, poll=0.01, interlock=interlock)
    assert b == pytest.approx(0.1, abs=1e-6)
    assert seen[:3] == [(3, 0.0)] * 3        # 不安全期間一直 PAUSED，磁場完全沒動
    assert srv.magnet.commands[n0:].count("RAMP") == 1


def test_ramp_to_repauses_external_ramp_while_unsafe():
    with FakeAMI430Server(FakeMagnet(speed=60.0)) as s:
        seen = []

        def interlock():
            seen.append(s.magnet.state)
            if len(seen) == 2:
                s.magnet.handle("RAMP")      # 連鎖不安全時，有人從面板／其他程式按了 RAMP
            return len(seen) > 5

        with AMI430("127.0.0.1", s.port, timeout=2.0, hello=True) as m:
            m.ramp_to(0.01, poll=0.01, interlock=interlock)
        assert seen[2] == 1 and seen[3] == 3  # 下一圈就看到在動，立刻再 PAUSE


def test_ramp_to_quench_raises(srv):
    def interlock():
        srv.magnet.quench()
        return True

    with connect(srv) as m:
        with pytest.raises(RuntimeError, match="(?i)quench"):
            m.ramp_to(0.5, poll=0.01, interlock=interlock)
        assert m.quenched()
        m.clear_quench()
        assert m.state() == 3 and not m.quenched()
        assert m.quench_count() == 1


def test_ramp_to_stop_event(srv):
    ev = threading.Event()

    def interlock():
        ev.set()                            # 第一次輪詢後要求停止
        return True

    with connect(srv) as m:
        r = m.ramp_to(0.5, poll=0.01, interlock=interlock, stop_event=ev)
    assert r is None
    assert srv.magnet.state == 3            # PAUSE，磁場保持


def test_ramp_to_exception_in_interlock_still_pauses():
    with FakeAMI430Server(FakeMagnet(speed=60.0)) as s:
        calls = []

        def interlock():
            calls.append(1)
            if len(calls) == 3:
                raise OSError("模擬：溫度來源出錯")
            return True

        with AMI430("127.0.0.1", s.port, timeout=2.0, hello=True) as m:
            with pytest.raises(OSError):
                m.ramp_to(0.5, poll=0.01, interlock=interlock)
        assert s.magnet.state == 3          # 不會留下一台在 RAMP 卻沒人管的 430


def test_ramp_to_timeout_pauses():
    with FakeAMI430Server(FakeMagnet(speed=1.0)) as s:       # 真實時間：0.05 T/min，0.1 T 要 2 分鐘
        with AMI430("127.0.0.1", s.port, timeout=2.0, hello=True) as m:
            with pytest.raises(TimeoutError, match="已 PAUSE"):
                m.ramp_to(0.1, poll=0.01, timeout_s=0.05)
            assert m.state() == 3
            assert 0 < m.field() < 0.1


def test_zero_and_pause_commands(srv):
    with connect(srv) as m:
        m.ramp_to(0.1, poll=0.01)
        m.zero()
        assert wait_until(lambda: srv.magnet.handle("STATE?") == "8")
        assert m.field() == 0.0
        m.pause()
        assert m.state() == 3


def test_emergency_pause_uses_a_new_connection(srv):
    m = connect(srv)
    m.pause()
    m.set_target(0.5)
    m.ramp()
    assert srv.magnet.state == 1
    m.close()                                # 原連線失效
    assert m.emergency_pause() is True
    assert srv.magnet.state == 3


def test_benign_rejections_at_rest_are_tolerated():
    with FakeAMI430Server(FakeMagnet(speed=6000.0)) as s:
        s.magnet.reject_at_rest = True                # 較嚴格的韌體：AT ZERO/HOLDING 時拒絕「多餘」的指令
        with AMI430("127.0.0.1", s.port, timeout=2.0, hello=True) as m:
            assert m.state() == 8
            assert m.pause() is False                 # 被拒，但本來就沒在動：視為完成
            assert m.zero() is False
            assert m.error_count() == 0               # 錯誤已被讀走，不會算到下一個指令頭上
            assert m.ramp_to(0.1, poll=0.01) == pytest.approx(0.1, abs=1e-6)
            assert m.pause() is False                 # HOLDING 時被拒
            assert m.ramp_to(0.2, poll=0.01) == pytest.approx(0.2, abs=1e-6)
            m.zero()
            assert wait_until(lambda: s.magnet.handle("STATE?") == "8")
            assert m._tolerated == {"PAUSE", "ZERO"}  # 每種指令只提示一次


def test_deferred_target_waits_for_the_interlock():
    with FakeAMI430Server(FakeMagnet(speed=6000.0)) as s:
        s.magnet.reject_at_rest = True
        seen = []

        def interlock():
            seen.append((s.magnet.state, s.magnet.target))
            return len(seen) > 3

        with AMI430("127.0.0.1", s.port, timeout=2.0, hello=True) as m:
            assert m.ramp_to(0.1, poll=0.01, interlock=interlock) == pytest.approx(0.1, abs=1e-6)
        assert seen[:3] == [(8, 0.0)] * 3             # PAUSE 被拒：目標延到連鎖安全才設，不會提前出發


def test_pause_rejected_while_moving_raises():
    with FakeAMI430Server(FakeMagnet(speed=1.0)) as s:
        with AMI430("127.0.0.1", s.port, timeout=2.0, hello=True) as m:
            m.pause()
            m.set_target(0.5)
            m.ramp()
            s.magnet.reject["PAUSE"] = '-109,"N/A in present mode"'
            with pytest.raises(InstrumentError):
                m.pause()                             # 還在 RAMPING：被拒不能當成功
            m.pause()
            assert m.state() == 3


def test_rejected_ramp_at_zero_with_a_pending_target_raises():
    with FakeAMI430Server(FakeMagnet(speed=6000.0)) as s:
        with AMI430("127.0.0.1", s.port, timeout=2.0, hello=True) as m:
            m.pause()
            m.set_target(0.3)
            s.magnet.state = 8                        # 假設 430 仍回報 AT ZERO
            s.magnet.reject["RAMP"] = '-109,"N/A in present mode"'
            with pytest.raises(InstrumentError):
                m.ramp()                              # 目標還沒到：被拒就是失敗


# ---------- 執行緒安全 ----------
def test_concurrent_queries_do_not_interleave(srv):
    errors = []

    def worker(fn, check, n=150):
        try:
            for _ in range(n):
                check(fn())
        except Exception as ex:          # noqa: BLE001
            errors.append(ex)

    with connect(srv) as m:
        ts = [
            threading.Thread(target=worker, args=(m.state, lambda v: STATE_NAMES[v])),
            threading.Thread(target=worker, args=(m.field, lambda v: isinstance(v, float))),
            threading.Thread(target=worker, args=(m.idn, lambda v: v.startswith("AMERICAN MAGNETICS"))),
            threading.Thread(target=worker, args=(m.units, lambda v: v == ("T", "min"))),
        ]
        for t in ts:
            t.start()
        for t in ts:
            t.join(20)
        assert not m.broken
    assert errors == []
