"""vector_sweep_core 測試：允許區域、路徑規劃、使用者上限、三軸同步掃場、歸零、失聯處理（用 SimAMI430）。"""
import math
import threading
import time

import pytest

import vector_sweep_core as core
from ami430_control import InstrumentError
from vector_sweep_core import (SimAMI430, allowed, check_vector, expand_path, great_circle_path, plan_transition,
                               ramp_vector, run_sweep, set_user_limits, sph2cart, spherical_path, step_time_s,
                               transition_ok, verify_config, zero_all)

NOLOG = (lambda *_: None)


def sim_mags(speed=6000.0):
    return {k: SimAMI430(k, speed=speed) for k in "xyz"}


def fields(mags):
    return tuple(mags[k].field() for k in "xyz")


def states(mags):
    return {k: m.state() for k, m in mags.items()}


def wait(pred, timeout=10.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


# ---------- 允許區域 ----------
def test_allowed_sphere_plus_zline():
    assert allowed(0.7, 0.7, 0.0)                    # |B| = 0.99
    assert not allowed(0.8, 0.8, 0.0)                # |B| = 1.13
    assert allowed(0.0, 0.0, 2.5)                    # 純 Z 軸到 3 T
    assert allowed(0.004, 0.0, 2.9)                  # 橫向在容差內
    assert not allowed(0.1, 0.0, 2.5)                # 離開 Z 軸且 |B| > 1
    assert not allowed(0.0, 0.0, 3.01)
    assert allowed(1.0, 0.0, 0.0) and not allowed(1.01, 0.0, 0.0)


def test_check_vector_messages():
    assert check_vector(0.3, 0.4, 0.0) == pytest.approx(0.5)
    with pytest.raises(ValueError, match="單軸上限"):
        check_vector(1.2, 0.0, 0.0)
    with pytest.raises(ValueError, match="不在允許區域"):
        check_vector(0.5, 0.0, 2.0)


def test_transition_ok_inward_and_outward():
    assert transition_ok((0.0, 0.0, 0.0), (0.5, 0.5, 0.5))
    assert not transition_ok((0.0, 0.0, 2.0), (0.5, 0.0, 0.5))           # 弦線離開 Z 軸且超出球
    start_slightly_outside = (0.1, 0.0, 1.0)                              # |B| = 1.005
    assert not allowed(*start_slightly_outside)
    assert transition_ok(start_slightly_outside, (0.0, 0.0, 0.5))        # 一路往內走：允許
    assert not transition_ok(start_slightly_outside, (0.2, 0.0, 1.0))    # 往外走：拒絕


def test_plan_transition_uses_z_waypoint():
    legs = plan_transition((0.0, 0.0, 3.0), (0.5, 0.0, 0.5))
    assert legs[-1] == (0.5, 0.0, 0.5)
    assert len(legs) >= 2 and legs[0][:2] == (0.0, 0.0) and abs(legs[0][2]) <= core.SPHERE_T + 1e-9
    prev = (0.0, 0.0, 3.0)
    for q in legs:
        assert allowed(*q) and transition_ok(prev, q)
        prev = q


def test_plan_transition_direct_and_unreachable():
    assert plan_transition((0.5, 0.0, 0.0), (0.0, 0.5, 0.0)) == [(0.0, 0.5, 0.0)]
    with pytest.raises(ValueError):
        plan_transition((0.0, 0.0, 0.0), (0.5, 0.0, 2.0))


def test_expand_path_marks_measure_points():
    out = expand_path((0.0, 0.0, 0.0), [(0.0, 0.0, 3.0), (0.5, 0.0, 0.5)])
    assert sum(1 for _, is_meas in out if is_meas) == 2
    assert out[-1] == ((0.5, 0.0, 0.5), True)
    assert len(out) >= 3                               # 中間至少插了一個 Z 軸中繼點


# ---------- 使用者上限 ----------
def test_set_user_limits_only_lowers():
    hl = core.HARD_LIMITS
    with pytest.raises(ValueError):
        set_user_limits(sphere_t=hl["sphere"] + 0.1)
    with pytest.raises(ValueError):
        set_user_limits(axis={"z": hl["axis"]["z"] + 0.5})
    with pytest.raises(ValueError):
        set_user_limits(rate_tmin=hl["rate"] * 2)
    with pytest.raises(ValueError, match="不能低於"):
        set_user_limits(sphere_t=0.8, zline_t=0.5)
    cur = set_user_limits(sphere_t=0.5, zline_t=2.0, rate_tmin=0.02, axis={"x": 0.3})
    assert cur == core.current_limits()
    assert core.SPHERE_T == 0.5 and core.ZLINE_T == 2.0 and core.USER_RATE_CAP == 0.02
    assert not allowed(0.4, 0.4, 0.0) and allowed(0.0, 0.0, 1.9) and not allowed(0.0, 0.0, 2.1)
    assert not allowed(0.35, 0.0, 0.0)                 # x 軸被調到 0.3
    set_user_limits()
    assert core.current_limits() == {"axis": hl["axis"], "sphere": hl["sphere"], "zline": hl["zline"], "rate": hl["rate"]}


# ---------- 路徑產生 ----------
def test_great_circle_path_is_slerp():
    pts = great_circle_path((1.0, 0.0, 0.0), (1.0, 90.0, 0.0), 10)
    assert pts[0] == pytest.approx((0.0, 0.0, 1.0), abs=1e-9)
    assert pts[-1] == pytest.approx((1.0, 0.0, 0.0), abs=1e-9)
    for p in pts:
        assert math.sqrt(sum(v * v for v in p)) == pytest.approx(1.0)
    for a, b in zip(pts, pts[1:]):
        assert math.degrees(math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(a, b)))))) == pytest.approx(10.0)
    anti = great_circle_path((0.5, 0.0, 0.0), (0.5, 180.0, 0.0), 7)
    assert anti[0] == pytest.approx((0.0, 0.0, 0.5), abs=1e-9) and anti[-1] == pytest.approx((0.0, 0.0, -0.5), abs=1e-9)
    for p in anti:
        assert math.sqrt(sum(v * v for v in p)) == pytest.approx(0.5)


def test_spherical_path_and_sph2cart():
    assert sph2cart(1.0, 90.0, 0.0) == pytest.approx((1.0, 0.0, 0.0), abs=1e-12)
    pts = spherical_path((0.1, 0.0, 0.0), (0.2, 90.0, 90.0), 3)
    assert pts[0] == pytest.approx((0.0, 0.0, 0.1), abs=1e-12)
    assert pts[-1] == pytest.approx((0.0, 0.2, 0.0), abs=1e-12)
    assert spherical_path((0.1, 0.0, 0.0), (0.2, 90.0, 0.0), 1) == [pytest.approx((0.0, 0.0, 0.1), abs=1e-12)]


def test_step_time_and_watchdog_use_the_common_rate():
    assert step_time_s((0, 0, 0), (0.1, 0.02, 0.0), rate_tmin=0.05) == pytest.approx(120.0)
    slow = {"x": {"segments": [(0.01, 1.0)]}, "y": {"segments": [(0.05, 1.0)]}, "z": {"segments": [(0.05, 3.0)]}}
    assert core.common_rate_cap(slow) == pytest.approx(0.01)
    assert core.leg_timeout_s((0, 0, 0), (0.0, 0.3, 0.0), slow) == pytest.approx(3 * 0.3 / 0.01 * 60 + 60)
    set_user_limits(rate_tmin=0.01)
    assert step_time_s((0, 0, 0), (0.1, 0, 0)) == pytest.approx(600.0)


# ---------- verify_config ----------
def test_verify_config_sim_ok():
    presets = verify_config(sim_mags())
    assert set(presets) == {"x", "y", "z"}
    assert presets["z"]["segments"] == [(0.05, 3.0)] and presets["z"]["units"] == ("T", "min")


def test_verify_config_detects_units_change():
    mags = sim_mags()
    mags["z"].sim_units = ("kG", "min")
    with pytest.raises(RuntimeError, match="單位"):
        verify_config(mags)
    mags = sim_mags()
    mags["x"].sim_units = ("T", "s")
    with pytest.raises(RuntimeError, match="單位"):
        verify_config(mags)


def test_verify_config_detects_coil_and_rate_change():
    mags = sim_mags()
    mags["x"].cfg = dict(mags["x"].cfg, coil_constant_t_per_a=0.02)
    with pytest.raises(RuntimeError, match="coil constant"):
        verify_config(mags)
    mags = sim_mags()
    mags["y"].rate = 0.5                           # 面板把預載斜率調得比 config 上限還高
    with pytest.raises(RuntimeError, match="斜率"):
        verify_config(mags)


def test_verify_config_checks_identity_limits_and_segments():
    mags = sim_mags()
    mags["x"].name = "SIM_SOMETHING_ELSE"
    with pytest.raises(RuntimeError, match="IPNAME"):
        verify_config(mags)
    mags = sim_mags()
    mags["y"].cfg = dict(mags["y"].cfg, serial="430-00-000")
    with pytest.raises(RuntimeError, match="序號"):
        verify_config(mags)
    mags = sim_mags()
    mags["z"].cfg = dict(mags["z"].cfg, current_limit_a=50.0)
    with pytest.raises(RuntimeError, match="current limit"):
        verify_config(mags)
    mags = sim_mags()
    mags["z"].upper = 2.5
    with pytest.raises(RuntimeError, match="斜率段上限"):
        verify_config(mags)


def test_verify_config_warns_about_a_lower_preset():
    mags = sim_mags()
    mags["x"].rate = 0.0207                        # 例如上次中斷沒恢復的縮放斜率
    warned = []
    presets = verify_config(mags, warn=warned.append)
    assert warned and "x" in warned[0] and "0.0207" in warned[0]
    assert core.common_rate_cap(presets) == pytest.approx(0.0207)


# ---------- 舊版 TempInterlock（read_temp 函式介面） ----------
def test_legacy_interlock_fail_safe_and_hysteresis():
    temps = [3.5]
    il = core.TempInterlock(lambda: temps[-1], t_pause=4.0, t_resume=3.8)
    assert il() is True
    temps.append(4.0)                                   # 等於暫停門檻 → 觸發
    assert il() is False and il.tripped
    temps.append(3.9)
    assert il() is False
    temps.append(3.8)                                   # 等於恢復門檻 → 解除
    assert il() is True and not il.tripped
    for bad in (float("nan"), float("inf")):
        temps.append(bad)
        assert il() is False and il.tripped             # NaN/inf 一律不安全
    temps.append(3.5)
    assert il() is True
    temps.append(0.02)                                  # 低於合理下限（節點設成 MXC？）
    assert il() is False

    def boom():
        raise ConnectionError("x")
    assert core.TempInterlock(boom)() is False
    with pytest.raises(ValueError):
        core.TempInterlock(lambda: 3.5, t_pause=4.0, t_resume=4.0)
    with pytest.raises(ValueError, match="4.2"):
        core.TempInterlock(lambda: 3.5, t_pause=42.0, t_resume=3.8)   # 打錯字：連鎖形同關閉


# ---------- SimAMI430 ----------
def test_sim_rejects_bad_parameters():
    m = SimAMI430("x")
    for bad in (0, -1, float("nan")):
        with pytest.raises(ValueError):
            m.set_ramp_rate(bad, 1.0)
    with pytest.raises(ValueError):
        m.set_target(float("inf"))
    with pytest.raises(ValueError):
        m.set_target(1.5)
    with pytest.raises(RuntimeError):
        m.sim_units = ("kG", "min")
        m.require_units()


def test_sim_behaves_like_the_manual():
    m = SimAMI430("x", speed=600.0)
    m.set_target(0.1)                                  # AT ZERO、沒有 PAUSE：改目標立刻開始走（p.149）
    assert m.state() == 1
    m.pause()
    m.set_target(0.2)
    assert m.state() == 3                              # PAUSED 中改目標不會動
    m.set_ramp_rate(0.02, 1.0)
    assert m.limits()["segments"] == [(0.02, 1.0)]     # limits() 回報目前的設定
    m.sim_quench()
    with pytest.raises(InstrumentError, match="Quench"):
        m.ramp()
    m.sim_link_down = True
    with pytest.raises(ConnectionError):
        m.state()


# ---------- ramp_vector ----------
def test_ramp_vector_reaches_target_with_synchronised_rates_then_restores():
    mags = sim_mags()
    seen = {}

    def on_poll(st, fl):
        if not seen:
            seen.update({k: m.rate for k, m in mags.items()})

    assert ramp_vector(mags, 0.1, 0.05, 0.2, poll=0.01, log=NOLOG, on_poll=on_poll) is True
    assert fields(mags) == pytest.approx((0.1, 0.05, 0.2), abs=1e-9)
    assert all(st == 2 for st in states(mags).values())
    assert seen["z"] == pytest.approx(0.05)            # 位移最大的軸用共同上限
    assert seen["x"] == pytest.approx(0.025)           # 其餘按位移比例縮小 → 三軸同時到達
    assert seen["y"] == pytest.approx(0.0125)
    assert all(m.rate == pytest.approx(0.05) for m in mags.values())    # 段末恢復預載斜率


def test_unequal_presets_still_follow_the_chord():
    mags = sim_mags(speed=600.0)
    assert ramp_vector(mags, 0.707, 0.707, 0.0, poll=0.005, log=NOLOG)
    mags["y"].rate = 0.04                              # 面板把 Y 調慢：verify_config 接受（只警告）
    presets = verify_config(mags, warn=NOLOG)
    worst = []

    def on_poll(st, fl):
        worst.append(core.excess(fl["x"], fl["y"], fl["z"]))

    assert ramp_vector(mags, 1.0, 0.0, 0.0, poll=0.005, on_poll=on_poll, presets=presets, log=NOLOG)
    assert len(worst) > 10
    assert max(worst) < 2e-3                           # 以前各軸用自己的上限：中途凸出球外約 0.01 T


def test_ramp_vector_zero_displacement_is_immediate():
    mags = sim_mags()
    assert ramp_vector(mags, 0.0, 0.0, 0.0, poll=0.01, log=NOLOG) is True
    assert all(st in core.DONE_STATES for st in states(mags).values())


def test_unsafe_interlock_at_entry_never_moves_the_magnet():
    mags = sim_mags()
    seen, logs = [], []

    def interlock():
        seen.append(fields(mags))
        return len(seen) > 3
    interlock.reason, interlock.last = "測試", 4.5

    assert ramp_vector(mags, 0.2, 0.0, 0.0, poll=0.01, interlock=interlock, log=logs.append) is True
    assert seen[:3] == [(0.0, 0.0, 0.0)] * 3          # 以前：先設目標、送 RAMP 才檢查連鎖，磁場已經在動
    assert any("尚未送 RAMP" in s for s in logs) and any("開始 RAMP" in s for s in logs)


def test_ramp_vector_interlock_trip_mid_ramp_pauses_and_resumes():
    mags = sim_mags(speed=600.0)
    calls, paused_states, logs = [], [], []

    def interlock():
        calls.append(1)
        if len(calls) == 3:
            paused_states.append(states(mags))
        return not (2 <= len(calls) <= 4)
    interlock.reason, interlock.last = "測試連鎖", 4.2

    assert ramp_vector(mags, 0.3, 0.0, 0.0, poll=0.01, interlock=interlock, log=logs.append) is True
    assert paused_states and all(st == 3 for st in paused_states[0].values())
    assert any("連鎖觸發" in s for s in logs) and any("連鎖解除" in s for s in logs)
    assert fields(mags) == pytest.approx((0.3, 0.0, 0.0), abs=1e-9)


def test_external_ramp_during_interlock_pause_is_paused_again():
    mags = sim_mags(speed=60.0)
    calls = []

    def interlock():
        calls.append(states(mags))
        if len(calls) == 2:
            mags["x"].ramp()                          # 連鎖不安全時有人按了 X 的 RAMP
        return len(calls) > 5

    assert ramp_vector(mags, 0.01, 0.0, 0.0, poll=0.01, interlock=interlock, log=NOLOG)
    assert calls[2]["x"] == 1 and calls[3]["x"] == 3  # 下一圈看到在動，立刻再 PAUSE


def test_external_pause_mid_ramp_stops_all_axes():
    mags = sim_mags(speed=600.0)

    def on_poll(st, fl):
        if st["y"] == 1:
            mags["y"].pause()                         # 有人在面板按了 Y 的 PAUSE

    with pytest.raises(core.ExternalPauseError, match="Y"):
        ramp_vector(mags, 0.3, 0.3, 0.0, poll=0.01, on_poll=on_poll, log=NOLOG)
    assert all(st == 3 for st in states(mags).values())


def test_ramp_vector_stop_event_pauses_all():
    mags = sim_mags(speed=600.0)
    ev = threading.Event()
    assert ramp_vector(mags, 0.1, 0.0, 0.0, stop_event=ev, poll=0.05, log=NOLOG) is True
    ev.set()
    assert ramp_vector(mags, 0.2, 0.0, 0.0, stop_event=ev, log=NOLOG) is False      # 送目標前就被擋
    assert fields(mags) == pytest.approx((0.1, 0.0, 0.0), abs=1e-9)
    ev.clear()
    logs = []

    def on_poll(st, fl):
        ev.set()
    assert ramp_vector(mags, 0.5, 0.0, 0.0, poll=0.01, stop_event=ev, on_poll=on_poll, log=logs.append) is False
    assert all(st == 3 for st in states(mags).values())
    assert 0.1 <= fields(mags)[0] < 0.5
    assert any("stop_event" in s for s in logs)
    assert all(m.rate == pytest.approx(0.05) for m in mags.values())


def test_ramp_vector_quench_pauses_other_axes():
    mags = sim_mags(speed=600.0)

    def on_poll(st, fl):
        if mags["x"].state() != 7:
            mags["x"].sim_quench()

    with pytest.raises(RuntimeError, match="QUENCH"):
        ramp_vector(mags, 0.5, 0.5, 0.5, poll=0.01, on_poll=on_poll, log=NOLOG)
    st = states(mags)
    assert st["x"] == 7 and st["y"] == 3 and st["z"] == 3
    assert mags["x"].quench_count() == 1
    mags["x"].clear_quench()
    assert mags["x"].state() == 3


def test_ramp_vector_watchdog_timeout():
    mags = sim_mags(speed=1.0)                          # 真實時間：0.1 T 要 2 分鐘
    with pytest.raises(TimeoutError, match="已 PAUSE"):
        ramp_vector(mags, 0.1, 0.0, 0.0, poll=0.01, timeout_s=0.05, log=NOLOG)
    assert all(st == 3 for st in states(mags).values())
    assert all(m.rate == pytest.approx(0.05) for m in mags.values())


def test_ramp_vector_rejects_unsafe_direct_transition():
    mags = sim_mags()
    assert ramp_vector(mags, 0.0, 0.0, 2.0, poll=0.01, log=NOLOG) is True
    with pytest.raises(ValueError, match="plan_transition"):
        ramp_vector(mags, 0.5, 0.0, 0.5, poll=0.01, log=NOLOG)
    assert fields(mags) == pytest.approx((0.0, 0.0, 2.0), abs=1e-9)       # 沒有動
    with pytest.raises(ValueError, match="不在允許區域"):
        ramp_vector(mags, 0.5, 0.0, 2.0, poll=0.01, log=NOLOG)


def test_ramp_vector_refuses_wrong_units_in_presets():
    mags = sim_mags()
    presets = verify_config(mags)
    presets["y"] = dict(presets["y"], units=("T", "s"))
    with pytest.raises(RuntimeError, match="單位"):
        ramp_vector(mags, 0.1, 0.0, 0.0, poll=0.01, presets=presets, log=NOLOG)
    assert fields(mags) == (0.0, 0.0, 0.0)


def test_ramp_vector_respects_user_rate_cap():
    set_user_limits(rate_tmin=0.01)
    mags = sim_mags()
    seen = {}

    def on_poll(st, fl):
        if not seen:
            seen.update({k: m.rate for k, m in mags.items()})
    assert ramp_vector(mags, 0.1, 0.0, 0.0, poll=0.01, on_poll=on_poll, log=NOLOG) is True
    assert seen["x"] == pytest.approx(0.01)
    assert all(m.rate == pytest.approx(0.05) for m in mags.values())


def test_arrival_is_checked_against_the_measured_field():
    class Offset(SimAMI430):                           # 430 回報 HOLDING，量測場卻不在目標
        def field(self):
            return super().field() + 0.01
    mags = {k: Offset(k, speed=6000.0) for k in "xyz"}
    with pytest.raises(InstrumentError, match="不符"):
        ramp_vector(mags, 0.1, 0.0, 0.0, poll=0.01, log=NOLOG)
    assert all(st == 3 for st in states(mags).values())


def test_firmware_that_rejects_pause_at_rest():
    mags = sim_mags()
    for m in mags.values():
        m.sim_reject_at_rest = True
    seen = []

    def interlock():
        seen.append(fields(mags))
        return len(seen) > 3

    assert ramp_vector(mags, 0.1, 0.0, 0.2, poll=0.01, interlock=interlock, log=NOLOG) is True
    assert seen[:3] == [(0.0, 0.0, 0.0)] * 3          # 目標延後設定：連鎖不安全時沒有出發
    assert fields(mags) == pytest.approx((0.1, 0.0, 0.2), abs=1e-9)
    assert ramp_vector(mags, 0.3, 0.0, 0.2, poll=0.01, log=NOLOG) is True     # 從 HOLDING 出發（PAUSE 被拒）
    assert fields(mags) == pytest.approx((0.3, 0.0, 0.2), abs=1e-9)
    zero_all(mags, poll=0.01)
    assert fields(mags) == (0.0, 0.0, 0.0) and all(st == 8 for st in states(mags).values())
    zero_all(mags, poll=0.01)                          # 全部已在 AT ZERO：不會因 ZERO 被拒而失敗


def test_ext_rampdown_mid_ramp_stops_the_op():
    mags = sim_mags(speed=600.0)

    def on_poll(st, fl):
        if st["z"] == 1:
            mags["z"]._state = 11                      # 外部降場啟動

    with pytest.raises(core.ExternalPauseError, match="EXT RAMPDOWN"):
        ramp_vector(mags, 0.0, 0.0, 0.5, poll=0.01, on_poll=on_poll, log=NOLOG)


# ---------- 某軸失聯 ----------
def test_link_loss_finishes_the_chord_when_holding_would_leave_the_envelope(caplog):
    mags = sim_mags(speed=600.0)
    assert ramp_vector(mags, 0.707, 0.707, 0.0, poll=0.01, log=NOLOG)
    logs = []

    def on_poll(st, fl):
        mags["x"].sim_link_down = True                 # X 在 RAMP 之後立刻失聯（還會繼續走到 1.0）

    with caplog.at_level("ERROR", logger="vector_sweep_core"):
        with pytest.raises(ConnectionError):
            ramp_vector(mags, 1.0, 0.0, 0.0, poll=0.01, on_poll=on_poll, log=logs.append)
    assert any("走完這段" in s for s in logs)
    assert "斜率未能恢復" in caplog.text               # 失聯軸的斜率沒恢復：有記錄
    mags["x"].sim_link_down = False
    assert wait(lambda: mags["x"].state() in core.DONE_STATES)
    final = fields(mags)
    assert final == pytest.approx((1.0, 0.0, 0.0), abs=1e-6)
    assert allowed(*final)                             # 以前：Y、Z 停在原地 → (1.0, 0.68, 0) = 1.21 T


def test_link_loss_holds_the_other_axes_when_the_end_point_is_safe():
    mags = sim_mags(speed=600.0)
    logs = []

    def on_poll(st, fl):
        if fl["x"] > 0.02:
            mags["y"].sim_link_down = True

    with pytest.raises(ConnectionError):
        ramp_vector(mags, 0.3, 0.3, 0.0, poll=0.01, on_poll=on_poll, log=logs.append)
    assert any("在允許區域內" in s for s in logs)
    assert mags["x"].state() == 3 and mags["z"].state() == 3


def _lose_x_at_ramp(mags):
    """X 的 RAMP 已經執行，但回覆前連線斷了（之後所有指令與新連線都失敗）。"""
    real_ramp = mags["x"].ramp

    def ramp_then_drop():
        real_ramp()
        mags["x"].sim_link_down = True
        raise ConnectionError("回覆前連線中斷")
    mags["x"].ramp = ramp_then_drop


def test_link_lost_inside_the_ramp_batch_still_protects_the_envelope():
    mags = sim_mags(speed=600.0)
    assert ramp_vector(mags, 0.707, 0.707, 0.0, poll=0.01, log=NOLOG)
    _lose_x_at_ramp(mags)
    logs = []
    with pytest.raises(ConnectionError):
        ramp_vector(mags, 1.0, 0.0, 0.0, poll=0.01, log=logs.append)
    assert any("走完這段" in s for s in logs), logs     # 以前：判定「當時沒有在 ramp」，Y 停在 0.707 → 1.22 T
    mags["x"].sim_link_down = False
    assert wait(lambda: mags["x"].state() in core.DONE_STATES)
    assert allowed(*fields(mags))


def test_link_loss_does_not_ramp_others_while_the_interlock_is_unsafe():
    mags = sim_mags(speed=600.0)
    assert ramp_vector(mags, 0.707, 0.707, 0.0, poll=0.01, log=NOLOG)
    hot = {"on": False}

    def interlock():
        return not hot["on"]
    interlock.reason = "測試：過熱"

    def on_poll(st, fl):
        hot["on"] = True                               # 磁鐵變熱的同時 X 失聯
        mags["x"].sim_link_down = True

    logs = []
    with pytest.raises(ConnectionError):
        ramp_vector(mags, 1.0, 0.0, 0.0, poll=0.01, interlock=interlock, on_poll=on_poll, log=logs.append)
    assert any("維持 PAUSE" in s for s in logs), logs
    assert mags["y"].state() == 3 and mags["z"].state() == 3


def test_finishing_the_chord_stops_on_esc_and_on_an_interlock_trip():
    for trigger in ("stop", "interlock"):
        mags = sim_mags(speed=600.0)
        assert ramp_vector(mags, 0.707, 0.707, 0.0, poll=0.01, log=NOLOG)
        for m in mags.values():
            m.speed = 60.0                             # 走完這段要好幾秒，才來得及在途中觸發
        ev = threading.Event()
        state = {"calls": 0, "hot": False}

        def interlock():
            return not state["hot"]
        interlock.reason = "測試"

        def on_poll(st, fl):
            state["calls"] += 1
            if state["calls"] == 1:
                mags["x"].sim_link_down = True         # 第一次輪詢後 X 失聯 → 進入「走完這段」
            elif state["calls"] >= 3:
                if trigger == "stop":
                    ev.set()
                else:
                    state["hot"] = True

        logs = []
        t0 = time.time()
        with pytest.raises(ConnectionError):
            ramp_vector(mags, 1.0, 0.0, 0.0, poll=0.02, interlock=interlock, stop_event=ev,
                        on_poll=on_poll, log=logs.append)
        assert time.time() - t0 < 10, trigger              # 以前：不看停止鍵與連鎖，等到走完或逾時
        assert any("中止" in s for s in logs), (trigger, logs)
        assert mags["y"].state() == 3 and mags["z"].state() == 3, trigger
        assert mags["y"].field() > 0.3, trigger            # Y 沒有走到 0（中途就停了）


def test_sync_rates_false_is_refused_and_nan_limits_are_rejected():
    mags = sim_mags()
    with pytest.raises(ValueError, match="sync_rates"):
        ramp_vector(mags, 0.1, 0.0, 0.0, poll=0.01, sync_rates=False, log=NOLOG)
    assert fields(mags) == (0.0, 0.0, 0.0)
    for kw in ({"sphere_t": float("nan")}, {"zline_t": float("inf")}, {"rate_tmin": float("nan")},
               {"axis": {"x": float("nan")}}):
        with pytest.raises(ValueError):
            set_user_limits(**kw)
    assert core.current_limits()["rate"] == core.HARD_LIMITS["rate"]


def test_emergency_pause_on_a_new_connection_is_tried_first():
    mags = sim_mags(speed=600.0)

    def flaky_pause():
        raise ConnectionError("原連線逾時")            # 原連線壞了，但 430 本身還連得上

    def on_poll(st, fl):
        mags["x"].pause = flaky_pause                  # ramp 開始後原連線才壞
        raise OSError("模擬：顯示回呼出錯")

    logs = []
    with pytest.raises(OSError):
        ramp_vector(mags, 0.3, 0.0, 0.0, poll=0.01, on_poll=on_poll, log=logs.append)
    assert any("新連線" in s for s in logs)
    assert mags["x"].state() == 3                      # 靠新連線送出的 PAUSE 停下


# ---------- run_sweep / zero_all ----------
def test_run_sweep_visits_every_point():
    mags = sim_mags()
    path = [(0.1, 0.0, 0.0), (0.0, 0.1, 0.0), (0.0, 0.0, 0.1)]
    steps = []
    assert run_sweep(mags, path, on_step=lambda i, t, a: steps.append((i, t, a)), log=NOLOG, poll=0.01) is True
    assert [s[0] for s in steps] == [0, 1, 2]
    for (i, tgt, act) in steps:
        assert act == pytest.approx(tgt, abs=1e-9)
    assert fields(mags) == pytest.approx((0.0, 0.0, 0.1), abs=1e-9)


def test_run_sweep_stop_zeroes_when_requested():
    mags = sim_mags()
    ev = threading.Event()
    path = [(0.1, 0.0, 0.0), (0.0, 0.1, 0.0)]

    def on_step(i, t, a):
        ev.set()
    assert run_sweep(mags, path, stop_event=ev, on_step=on_step, log=NOLOG, zero_on_stop=True, poll=0.01) is False
    assert fields(mags) == pytest.approx((0.0, 0.0, 0.0), abs=1e-9)
    assert all(st == 8 for st in states(mags).values())


def test_run_sweep_stop_zero_waits_for_the_interlock():
    mags = sim_mags()
    ev = threading.Event()
    box = {"unsafe": 0, "seen": []}

    def interlock():
        if box["unsafe"] > 0:
            box["unsafe"] -= 1
            box["seen"].append(fields(mags))
            return False
        return True

    def on_step(i, t, a):
        ev.set()
        box["unsafe"] = 3                              # 使用者按停止時磁鐵剛好太熱

    assert run_sweep(mags, [(0.1, 0.0, 0.0), (0.0, 0.1, 0.0)], interlock=interlock, stop_event=ev,
                     on_step=on_step, log=NOLOG, poll=0.01) is False
    assert box["seen"] == [pytest.approx((0.1, 0.0, 0.0))] * 3     # 以前：不管溫度直接 ZERO
    assert fields(mags) == pytest.approx((0.0, 0.0, 0.0), abs=1e-9)


def test_run_sweep_exception_pauses_all():
    mags = sim_mags()

    def on_step(i, t, a):
        raise RuntimeError("量測失敗")
    with pytest.raises(RuntimeError, match="量測失敗"):
        run_sweep(mags, [(0.1, 0.0, 0.0)], on_step=on_step, log=NOLOG, poll=0.01)
    assert all(st == 3 for st in states(mags).values())


def test_run_sweep_refuses_when_units_changed():
    mags = sim_mags()
    mags["x"].sim_units = ("kG", "min")
    with pytest.raises(RuntimeError, match="單位"):
        run_sweep(mags, [(0.1, 0.0, 0.0)], log=NOLOG)
    assert fields(mags) == (0.0, 0.0, 0.0)


def test_zero_all_and_timeout():
    mags = sim_mags()
    assert ramp_vector(mags, 0.1, 0.1, 0.1, poll=0.01, log=NOLOG) is True
    zero_all(mags, poll=0.01)
    assert fields(mags) == (0.0, 0.0, 0.0) and all(st == 8 for st in states(mags).values())

    slow = sim_mags(speed=1.0)
    slow["x"]._b, slow["x"]._state = 0.5, 2
    with pytest.raises(TimeoutError, match="歸零"):
        zero_all(slow, poll=0.01, timeout_s=0.05)
    assert slow["x"].state() == 3 and 0 < slow["x"].field() <= 0.5


def test_zero_all_resumes_after_an_interlock_trip():
    mags = sim_mags(speed=600.0)
    assert ramp_vector(mags, 0.2, 0.1, 0.3, poll=0.01, log=NOLOG)
    calls, logs = [], []

    def interlock():
        calls.append(1)
        return not (3 <= len(calls) <= 5)              # 歸零途中跳一次、再恢復
    interlock.reason = "測試"

    assert zero_all(mags, poll=0.01, interlock=interlock, log=logs.append) is True   # 以前會誤判「外部 PAUSE」而中止
    assert fields(mags) == (0.0, 0.0, 0.0) and all(st == 8 for st in states(mags).values())
    assert any("連鎖觸發" in s for s in logs) and any("繼續歸零" in s for s in logs)


def test_zero_all_waits_for_the_interlock_before_sending_zero():
    mags = sim_mags(speed=600.0)
    assert ramp_vector(mags, 0.1, 0.0, 0.0, poll=0.01, log=NOLOG)
    seen = []

    def interlock():
        seen.append(mags["x"].field())
        return len(seen) > 3

    assert zero_all(mags, poll=0.01, interlock=interlock, log=NOLOG) is True
    assert seen[:3] == [pytest.approx(0.1)] * 3


def test_zero_all_respects_the_user_rate_cap_and_restores_presets():
    set_user_limits(rate_tmin=0.01)
    mags = sim_mags(speed=600.0)
    assert ramp_vector(mags, 0.0, 0.0, 0.05, poll=0.01, log=NOLOG)
    seen = []
    assert zero_all(mags, poll=0.01, on_poll=lambda st, fl: seen.append(mags["z"].rate)) is True
    assert seen and max(seen) == pytest.approx(0.01)   # 以前：ZERO 用 430 預載的 0.05 T/min
    assert all(m.rate == pytest.approx(0.05) for m in mags.values())


def test_zero_all_external_pause_and_stop_event_hold_the_field():
    mags = sim_mags(speed=600.0)
    assert ramp_vector(mags, 0.2, 0.0, 0.0, poll=0.01, log=NOLOG)
    logs = []

    def on_poll(st, fl):
        if st["x"] == 6:
            mags["x"].pause()                          # 面板按了 PAUSE
    assert zero_all(mags, poll=0.01, on_poll=on_poll, log=logs.append) is False
    assert all(st == 3 for st in states(mags).values()) and fields(mags)[0] > 0
    assert any("外部 PAUSE" in s for s in logs)

    ev = threading.Event()
    assert zero_all(mags, poll=0.01, stop_event=ev, on_poll=lambda st, fl: ev.set(), log=NOLOG) is False
    assert all(st == 3 for st in states(mags).values()) and fields(mags)[0] > 0
