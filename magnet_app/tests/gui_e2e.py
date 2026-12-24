"""
端到端 GUI 測試：MagnetApp 在「實機」模式下，連到三台假的 AMI 430（TCP，照 rev14 協定）與一台
假的 Bluefors API（HTTPS + 自簽憑證），把所有按鈕的流程實際跑一遍。

安全：socket.connect 被包住，只允許 127.x；AMI430 的 IP 被轉到本機假儀器；設定檔、紀錄都寫在這個資料夾。
用法（在 magnet_app 資料夾）：python tests/gui_e2e.py [--reject-at-rest] [--lang=zh|en]
  會開一個程式視窗約 2 分鐘，不要操作它；結束時印出每一項檢查與事件處理時間。紀錄寫在暫存資料夾。
  需要 openssl（Git for Windows 內建）來產生假 Bluefors 的自簽憑證。
  --reject-at-rest：假 430 模擬「在 HOLDING / AT ZERO 時拒絕 PAUSE、在 AT ZERO 時拒絕 ZERO/RAMP」的韌體。
  --lang=zh|en：介面語言（預設 zh）。同一套流程在兩種語言下都要通過；比對的介面文字用 T(中文, 英文) 成對寫。
"""
import csv
import glob
import tempfile
import os
import socket
import ssl
import subprocess
import sys
import time
import traceback
import hashlib

HERE = os.path.dirname(os.path.abspath(__file__))
_args = [a for a in sys.argv[1:] if not a.startswith("--")]
APP = _args[0] if _args else os.path.dirname(HERE)
REJECT_AT_REST = "--reject-at-rest" in sys.argv
RUN = tempfile.mkdtemp(prefix="magnet_e2e_reject_" if REJECT_AT_REST else "magnet_e2e_")
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
LANG = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--lang=")), "zh")
if LANG not in ("zh", "en"):
    sys.exit("--lang must be zh or en")
os.environ["MAGNET_APP_LANG"] = LANG      # 這個測試比對介面文字：語言由 --lang 決定（預設中文），不隨這台電腦的語系改變


def T(zh, en):
    """比對用的介面文字片段：依 --lang 取中文或英文（英文必須和 locale/en/*.json 的用字一致）。"""
    return en if LANG == "en" else zh


# ---------- 網路防護：只准連 127.x ----------
_orig_connect, _orig_connect_ex = socket.socket.connect, socket.socket.connect_ex


def _check(addr):
    host = addr[0] if isinstance(addr, tuple) else str(addr)
    if not (str(host).startswith("127.") or host in ("localhost", "::1")):
        raise AssertionError(f"E2E guard: refused connection to {addr}")


def _guard(self, addr):
    _check(addr)
    return _orig_connect(self, addr)


def _guard_ex(self, addr):
    _check(addr)
    return _orig_connect_ex(self, addr)


socket.socket.connect, socket.socket.connect_ex = _guard, _guard_ex

# 用測試自己的磁鐵設定，不讀使用者本機的 magnet_config.json（要在 import vector_sweep_core 之前設定）
os.environ["MAGNET_CONFIG_FILE"] = os.path.join(HERE, "magnet_config_for_tests.json")

import magnet_app as ma                      # noqa: E402
import vector_sweep_core as core             # noqa: E402
from ami430_control import AMI430 as RealAMI430   # noqa: E402
from fake_ami430 import FakeMagnet, FakeAMI430Server   # noqa: E402
from test_bluefors_temp import FakeBluefors, KEY, _find_openssl   # noqa: E402
from bluefors_temp import normalize_fingerprint   # noqa: E402

assert core.MAGNET_CONFIG_ERROR is None, core.MAGNET_CONFIG_ERROR


class E2EMagnet(FakeMagnet):
    """可注入「拒絕某指令」的假 430；reject_at_rest 模擬比較嚴格的韌體。"""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.reject = {}                    # 指令前綴 → 錯誤字串（一次性）
        self.reject_at_rest = False

    def _dispatch(self, line):
        up = line.upper().strip()
        for prefix, err in list(self.reject.items()):
            if up.startswith(prefix):
                del self.reject[prefix]
                self.errors.append(err)
                return None
        if self.reject_at_rest:
            cmd = up.split(" ")[0]
            if cmd == "PAUSE" and self.state in (2, 8):
                self.errors.append('-109,"N/A in present mode"')
                return None
            if cmd in ("ZERO", "RAMP") and self.state == 8:
                self.errors.append('-109,"N/A in present mode"')
                return None
        return super()._dispatch(line)


# ---------- 假儀器 ----------
fakes, servers = {}, {}
for k, c in core.MAGNET_CONFIG.items():
    fm = E2EMagnet(name=c["name"], serial=c["serial"], coil=c["coil_constant_t_per_a"], ilim=c["current_limit_a"],
                   rate=c["ramp_rate_t_per_min"], upper=c["field_limit_t"], speed=600.0)
    fm.reject_at_rest = REJECT_AT_REST
    fakes[k] = fm
    servers[k] = FakeAMI430Server(fm).start()
PORT_OF_IP = {c["ip"]: servers[k].port for k, c in core.MAGNET_CONFIG.items()}


def ami_factory(ip, port=7180, timeout=5.0, expect_name=None, source_ip=None, hello=None):
    return RealAMI430("127.0.0.1", PORT_OF_IP[ip], timeout=2.0, expect_name=expect_name, hello=True)


ma.AMI430 = ami_factory

exe = _find_openssl()
if exe is None:
    sys.exit("找不到 openssl：請安裝 Git for Windows，或把 openssl 加進 PATH")
cert, keyf = os.path.join(RUN, "cert.pem"), os.path.join(RUN, "key.pem")
subprocess.run([exe, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", keyf, "-out", cert, "-days", "2",
                "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"], check=True, capture_output=True)
with open(cert, encoding="ascii") as f:
    EXPECTED_FP = normalize_fingerprint(hashlib.sha256(ssl.PEM_cert_to_DER_cert(f.read())).hexdigest())
bf = FakeBluefors(certfile=cert, keyfile=keyf).__enter__()
TM = "mapper.bf.temperatures.tmagnet"
bf.values[TM] = 2.7

# ---------- GUI 設定 ----------
ma.SETTINGS_FILE = os.path.join(RUN, "settings.json")
ma.DEFAULT_SETTINGS.update(bf_host="127.0.0.1", bf_port=bf.port, bf_key=KEY, source_ip="",
                           data_dir=os.path.join(RUN, "data"), temp_interval_s=0.3, max_read_gap_s=3.0)
dialogs = []
for _n in ("showinfo", "showwarning", "showerror"):
    setattr(ma.messagebox, _n, lambda *a, _n=_n, **k: dialogs.append((_n, a)))
ma.messagebox.askyesno = lambda *a, **k: (dialogs.append(("askyesno", a)) or True)

app = ma.MagnetApp()
results = []
handle_times = {}
_orig_handle = app._handle


def _timed_handle(ev):
    t0 = time.perf_counter()
    try:
        return _orig_handle(ev)
    finally:
        handle_times.setdefault(ev[0], []).append(time.perf_counter() - t0)


app._handle = _timed_handle


def pump(sec, until=None):
    t_end = time.time() + sec
    while time.time() < t_end:
        app.update()
        if until is not None and until():
            return True
        time.sleep(0.02)
    app.update()
    return bool(until()) if until is not None else True


def idle():
    return not app._op_running() and app.op_kind is None


def F():
    return tuple(round(app.mags[k].field(), 4) for k in "xyz")


def states():
    return {k: app.mags[k].state() for k in "xyz"}


def log_text():
    return app.log_text.get("1.0", "end")


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond or not extra else f"  [{extra}]"), flush=True)


def step(name):
    def deco(fn):
        try:
            fn()
        except Exception as ex:                     # noqa: BLE001
            check(f"{name}: no exception", False, f"{type(ex).__name__}: {ex}\n{traceback.format_exc()}")
        return fn
    return deco


def goto(x, y, z):
    app.man_mode.set("cart")
    for v, val in zip(app.man_vars, (x, y, z)):
        v.set(val)
    app._check_manual_target()
    app._goto_clicked()


def new_dialog_since(n, kind=None):
    return any(d for d in dialogs[n:] if kind is None or d[0] == kind)


def logged(substr, since=0):
    return substr in log_text()[since:]


app.sim_var.set(False)
app._mode_changed()


@step("fingerprint")
def _():
    app._fetch_fingerprint_clicked()
    check("fetch fingerprint fills the field", pump(10, lambda: app.set_vars["bf_fingerprint"].get() == EXPECTED_FP),
          app.set_vars["bf_fingerprint"].get())
    app._save_settings_clicked()


@step("test connection")
def _():
    n = len(dialogs)
    app._test_temp_connection()
    check("test connection reports all stages", pump(15, lambda: new_dialog_since(n, "showinfo")))
    txt = next((str(d[1][1]) for d in dialogs[n:] if d[0] == "showinfo"), "")
    check("test connection content", T("連線成功", "Connection successful") in txt and T("磁鐵: 2.7000 K", "Magnet: 2.7000 K") in txt and "MXC" in txt, txt[:200])


@step("connect")
def _():
    app._connect_all()
    check("connect real-mode magnets + temperature",
          pump(20, lambda: app.mags is not None and app.temp_monitor is not None))
    check("430 verification logged", pump(5, lambda: logged(T("✅ 三台 430", "✅ Name, serial number"))))
    check("interlock OK", pump(10, lambda: app.temp_interlock.evaluate()), app.temp_interlock.reason)
    check("mode locked", str(app.rb_sim.cget("state")) == "disabled")


@step("goto")
def _():
    goto(0.05, 0.02, 0.1)
    check("goto completes", pump(60, lambda: app._op_running() is False and idle() and F() == (0.05, 0.02, 0.1)),
          str(F()))


@step("sweep gc + GIF + hook")
def _():
    calls = []
    app.measure_hook = lambda i, t, a, app_: calls.append(i)
    for v, x in zip(app.sv, (0.1, 0.0, 0.0)):
        v.set(x)
    for v, x in zip(app.ev, (0.1, 90.0, 0.0)):
        v.set(x)
    app.v_steps.set(5)
    app.v_dwell.set(0.2)
    app.mode_cb.current(0)
    app.v_mode.set("gc")
    app.v_gif.set(True)
    app._schedule_preview()
    check("preview ok", pump(5, lambda: app._preview_ok))
    before = set(glob.glob(os.path.join(app.data_dir(), "sweep_*.csv")))
    mark = len(log_text())
    app._sweep_clicked()
    check("sweep starts", logged(T("🚀 開始掃描", "🚀 Sweep started"), mark))
    check("sweep completes", pump(120, lambda: idle() and logged(T("掃描結束", "Sweep ended"), mark)))
    new = sorted(set(glob.glob(os.path.join(app.data_dir(), "sweep_*.csv"))) - before)
    rows = list(csv.reader(open(new[-1], encoding="utf-8"))) if new else []
    check("sweep CSV has 5 points", len(rows) == 6, f"{len(rows)} rows")
    check("measure hook called 5 times", calls == [0, 1, 2, 3, 4], str(calls))
    check("GIF written", pump(5, lambda: bool(glob.glob(os.path.join(app.data_dir(), "sweep_*.gif")))))
    check("ends at last point", F() == (0.1, 0.0, 0.0), str(F()))
    app.measure_hook = None


@step("sweep spiral")
def _():
    for v, x in zip(app.sv, (0.1, 90.0, 0.0)):
        v.set(x)
    for v, x in zip(app.ev, (0.1, 90.0, 90.0)):
        v.set(x)
    app.v_steps.set(3)
    app.v_dwell.set(0.0)
    app.mode_cb.current(1)
    app.v_mode.set("sph")
    app.v_gif.set(False)
    app._schedule_preview()
    pump(5, lambda: app._preview_ok)
    app._sweep_clicked()
    check("spiral sweep completes at (0, 0.1, 0)", pump(120, lambda: idle() and F() == (0.0, 0.1, 0.0)), str(F()))


@step("interlock trip and recovery during goto")
def _():
    goto(0.0, 0.0, 1.5)                            # 走得夠遠（約 3 s），途中才來得及變熱
    pump(1.2)
    check("still ramping when it gets hot", app._op_running() and 0 < F()[2] < 1.4, str(F()))
    bf.values[TM] = 4.5
    check("interlock trips", pump(5, lambda: not app.temp_interlock.evaluate()))
    pump(1.0)
    z1 = F()[2]
    pump(1.5)
    check("field held while hot", app._op_running() and abs(F()[2] - z1) < 2e-3 and z1 < 1.5, f"{z1} -> {F()[2]}")
    check("reason shown", T("高於", "is above") in app.interlock_lbl.cget("text"), app.interlock_lbl.cget("text"))
    bf.values[TM] = 2.7
    check("goto resumes after cooling", pump(60, lambda: idle() and F() == (0.0, 0.0, 1.5)), str(F()))


@step("API down blocks ramps")
def _():
    bf.mode = "error500"
    check("interlock unsafe after read gap", pump(10, lambda: not app.temp_interlock.evaluate()),
          app.temp_interlock.reason)
    n = len(dialogs)
    goto(0.0, 0.0, 0.4)
    check("goto refused while API down", new_dialog_since(n, "showwarning") and idle())
    bf.mode = "ok"
    check("interlock recovers", pump(10, lambda: app.temp_interlock.evaluate()))


@step("pause / resume during goto")
def _():
    goto(0.0, 0.0, 0.6)
    pump(0.8)
    app._pause_clicked()
    pump(1.5)
    z1 = F()[2]
    pump(1.0)
    check("user pause holds field", app._op_running() and abs(F()[2] - z1) < 2e-3, f"{z1} -> {F()[2]}")
    app._resume_clicked()
    check("resume reaches target", pump(60, lambda: idle() and F() == (0.0, 0.0, 0.6)), str(F()))


@step("stop during goto zeroes")
def _():
    goto(0.0, 0.0, 1.0)
    pump(0.8)
    app._stop_clicked()
    check("stop -> AT ZERO", pump(60, lambda: idle() and F() == (0.0, 0.0, 0.0) and
                                   all(s == 8 for s in states().values())), f"{F()} {states()}")


@step("emergency pause and resume")
def _():
    goto(0.0, 0.0, 2.0)                            # 約 4 s 的移動，中途按 Esc
    check("moving before emergency", pump(10, lambda: 0.2 < app.mags["z"].field() < 1.5), str(F()))
    app._emergency_pause()
    check("emergency holds", pump(20, idle) and 0 < F()[2] < 2.0, str(F()))
    z1 = F()[2]
    pump(1.0)
    check("field stays put after emergency", abs(F()[2] - z1) < 2e-3, f"{z1} -> {F()[2]}")
    app._resume_clicked()
    check("resume goes to target", pump(60, lambda: idle() and F() == (0.0, 0.0, 2.0)), str(F()))


@step("interrupted zero resumes zeroing")
def _():
    app._zero_clicked()
    check("zeroing under way", pump(10, lambda: 0.2 < app.mags["z"].field() < 1.5), str(F()))
    app._emergency_pause()
    pump(20, idle)
    check("zero interruption remembered", app._interrupted_kind == "zero", str(app._interrupted_kind))
    app._resume_clicked()
    check("resume continues zeroing", pump(60, lambda: idle() and F() == (0.0, 0.0, 0.0)), str(F()))


@step("external PAUSE from the front panel")
def _():
    mark = len(log_text())
    import threading as _th
    seen_y = []

    def panel_pause():                              # 直接盯假儀器：Y 走到一半時有人按了面板 PAUSE
        t0 = time.time()
        while time.time() - t0 < 10:
            with fakes["y"].lock:
                fakes["y"].advance()
                b = fakes["y"].b
            if 0.1 < b < 0.5:
                seen_y.append(b)
                fakes["y"].handle("PAUSE")
                return
            time.sleep(0.005)
    goto(0.6, 0.6, 0.0)                            # 約 1.2 s 的移動
    _th.Thread(target=panel_pause, daemon=True).start()
    check("panel PAUSE injected mid-move", pump(10, lambda: bool(seen_y)), str(F()))
    check("external pause ends the op", pump(20, idle))
    check("external pause reported", logged(T("外部 PAUSE", "paused externally"), mark), log_text()[mark:][-300:])
    check("no axis left moving", all(s not in (1, 4, 5, 6) for s in states().values()), str(states()))
    check("stopped short of the target", F()[1] < 0.6, str(F()))


@step("external RAMP during dwell")
def _():
    mark = len(log_text())
    for v, x in zip(app.sv, (0.2, 90.0, 0.0)):
        v.set(x)
    for v, x in zip(app.ev, (0.2, 90.0, 45.0)):
        v.set(x)
    app.v_steps.set(3)
    app.v_dwell.set(3.0)
    app.mode_cb.current(0)
    app.v_mode.set("gc")
    app._schedule_preview()
    pump(5, lambda: app._preview_ok)
    app._sweep_clicked()
    check("first point reached", pump(60, lambda: logged("📍 [1/", mark)))
    pump(0.3)
    fakes["z"].handle("CONF:FIELD:TARG 0.05")          # 有人在停留時從面板改了 Z 的目標（HOLDING → 立刻 ramp）
    check("sweep aborted on external motion", pump(20, idle))
    check("external motion reported", logged(T("停留中", "during the dwell"), mark), log_text()[mark:][-300:])


@step("430 rejects a target")
def _():
    mark = len(log_text())
    app._zero_clicked()
    pump(60, idle)
    fakes["x"].reject["CONF:FIELD:TARG"] = '-105,"Out of range"'
    goto(0.1, 0.0, 0.0)
    check("rejection ends the op", pump(20, idle))
    check("rejection reported", logged("Out of range", mark), log_text()[mark:][-300:])
    check("nothing moved", F() == (0.0, 0.0, 0.0), str(F()))


@step("quench and clear")
def _():
    goto(0.0, 0.0, 0.2)
    pump(60, idle)
    fakes["z"].quench()
    check("quench banner", pump(5, lambda: app.quench_banner.winfo_ismapped()))
    app._clear_quench_clicked()
    check("quench cleared", pump(10, lambda: app.mags["z"].state() == 3))
    app._zero_clicked()
    check("zero after quench", pump(60, lambda: idle() and F() == (0.0, 0.0, 0.0)), str(F()))


@step("limits panel")
def _():
    app.lim_vars["sphere"].set("0.5")
    app._apply_limits_clicked()
    check("user |B| limit applied", core.SPHERE_T == 0.5)
    app.man_mode.set("cart")
    for v, val in zip(app.man_vars, (0.7, 0.0, 0.0)):
        v.set(val)
    app._check_manual_target()
    pump(0.3)
    check("goto disabled above the user limit", str(app.btn_goto.cget("state")) == "disabled")
    app._reset_limits_clicked()
    check("hard limits restored", core.SPHERE_T == 1.0)


@step("thresholds")
def _():
    n = len(dialogs)
    app.v_tpause.set("4.3")
    app._apply_thresholds()
    check("4.3 K rejected", new_dialog_since(n, "showerror") and app.temp_interlock.t_pause == 4.0)
    app.v_tpause.set("3.9")
    app.v_tresume.set("3.7")
    app._apply_thresholds()
    check("valid thresholds applied", app.temp_interlock.t_pause == 3.9 and app.temp_interlock.t_resume == 3.7)
    app.v_tpause.set("4.0")
    app.v_tresume.set("3.8")
    app._apply_thresholds()


@step("continuous log")
def _():
    app.contlog_var.set(True)
    app.v_contlog_s.set("1")
    app._contlog_toggled()
    pump(3.5)
    files = glob.glob(os.path.join(app.data_dir(), "monitor_*.csv"))
    rows = list(csv.reader(open(files[0], encoding="utf-8"))) if files else []
    check("monitor CSV rows written", len(rows) >= 3, f"{len(rows)} rows")
    app.contlog_var.set(False)
    app._contlog_toggled()


@step("read 430 errors")
def _():
    n = len(dialogs)
    app._read_errors_clicked()
    check("error dialog shown", pump(5, lambda: new_dialog_since(n, "showinfo")))


@step("settings round trip")
def _():
    app._save_settings_clicked()
    s = ma.load_settings()
    check("fingerprint persisted", s["bf_fingerprint"] == EXPECTED_FP)
    check("API key not persisted", s["bf_key"] == "")


@step("lost link while idle")
def _():
    fakes["y"].hang = True
    check("lost magnet detected and disconnected", pump(20, lambda: app.mags is None),
          app.mag_conn_lbl.cget("text"))
    fakes["y"].hang = False
    app._toggle_magnet()
    check("reconnect works", pump(20, lambda: app.mags is not None))


@step("stop pressed during zeroing keeps zeroing")
def _():
    goto(0.0, 0.0, 1.5)
    pump(60, idle)
    mark = len(log_text())
    app._zero_clicked()
    check("zeroing under way (stop test)", pump(10, lambda: 0.2 < app.mags["z"].field() < 1.4), str(F()))
    app._stop_clicked()
    check("stop during zeroing is ignored with a note", pump(5, lambda: logged(T("已在歸零中", "Already zeroing"), mark)))
    check("zeroing still completes", pump(60, lambda: idle() and F() == (0.0, 0.0, 0.0)), str(F()))


@step("external motion during a long measure hook")
def _():
    mark = len(log_text())

    def slow_hook(i, t, a, app_):
        if i == 0:
            fakes["y"].handle("CONF:FIELD:TARG 0.05")   # 量測中有人從面板改了 Y 的目標（HOLDING → 立刻 ramp）
        time.sleep(2.0)
    app.measure_hook = slow_hook
    for v, x in zip(app.sv, (0.2, 90.0, 0.0)):
        v.set(x)
    for v, x in zip(app.ev, (0.2, 90.0, 45.0)):
        v.set(x)
    app.v_steps.set(2)
    app.v_dwell.set(0.0)
    app.mode_cb.current(0)
    app.v_mode.set("gc")
    app.v_gif.set(False)
    app._schedule_preview()
    pump(5, lambda: app._preview_ok)
    app._sweep_clicked()
    check("sweep ends after the hook", pump(60, lambda: idle() and logged(T("掃描結束", "Sweep ended"), mark)))
    check("motion during the hook detected", logged(T("停留中", "during the dwell"), mark), log_text()[mark:][-300:])
    check("only the first point was measured", not logged("📍 [2/2]", mark))
    app.measure_hook = None
    app._zero_clicked()
    pump(60, idle)


@step("tolerated rejections are not flooding the log")
def _():
    n = log_text().count(T("被拒絕，但狀態已符合要求", "was rejected, but the state already matches the request"))
    # 每條連線、每台 430、每種指令最多提示一次；這次執行連了兩次（中途有「斷線後重連」），上限 2 × 3 軸 × 3 種指令
    check("at most one notice per axis, command and connection", n <= 18, f"{n} notices")


@step("close while an op is running")
def _():
    goto(0.0, 0.0, 1.0)
    pump(10, lambda: 0.1 < app.mags["z"].field() < 0.8)
    lt = log_text()
    bad = [ln for ln in lt.splitlines() if "介面事件處理失敗" in ln or "Handling a UI event failed" in ln or "Traceback" in ln]
    check("no GUI event errors", not bad, "\n".join(bad[:5]))
    if LANG == "en":                     # 英文介面的紀錄裡不該有中文（有的話就是漏翻或對照表壞了）
        cjk = [ln for ln in lt.splitlines() if any("\u4e00" <= ch <= "\u9fff" for ch in ln)]
        check("no Chinese text in the English log", not cjk, "\n".join(cjk[:5]))
    open(os.path.join(RUN, "gui_log.txt"), "w", encoding="utf-8").write(lt)
    app._on_close()
    check("no axis left moving after close", all(fakes[k].state not in (1, 4, 5, 6) for k in "xyz"),
          str({k: fakes[k].state for k in "xyz"}))
    check("Z stopped short of 1 T", fakes["z"].b < 1.0, str(fakes["z"].b))


print("--- GUI event handler time (s): kind  count  mean  max ---")
for kind, ts in sorted(handle_times.items(), key=lambda kv: -max(kv[1])):
    print(f"  {kind:12s} {len(ts):5d}  {sum(ts) / len(ts):.3f}  {max(ts):.3f}")
bf.__exit__(None, None, None)
for s in servers.values():
    s.stop()
ok = all(r[1] for r in results)
print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed", "(reject-at-rest firmware)" if REJECT_AT_REST else "")
print("紀錄資料夾：", RUN)
print("E2E", "OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
