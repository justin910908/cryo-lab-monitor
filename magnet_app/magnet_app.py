#!/usr/bin/env python3
"""
magnet_app.py — 三軸向量磁鐵控制程式（桌面應用程式，Tkinter + matplotlib）

功能
  • 連線三台 AMI Model 430（X/Y/Z），連線時以 verify_config() 逐項核對 430 設定
  • 透過 Bluefors Control Software API 監測磁鐵溫度（與 MXC），畫溫度曲線
  • 溫度連鎖：磁鐵溫度高於「暫停門檻」→ 三軸 PAUSE；降到「恢復門檻」以下才繼續 RAMP。
    讀不到溫度、資料過舊、狀態無效 → 同樣視為不安全。所有由本程式發出的 ramp（手動前往、
    旋轉掃描、歸零）都受連鎖保護；「溫度守護」勾選時，即使不是本程式發出的 ramp
    （例如面板上按 RAMP）也會在超溫時被 PAUSE。
  • 手動前往任意向量（直角或球座標）、暫停／繼續／歸零、緊急 PAUSE
  • 旋轉掃描：起點→終點（B, θ, φ），自動規劃安全路徑（允許區域、中繼點、同步斜率），
    3D 預覽與即時顯示，每點停留後可呼叫量測 hook，紀錄 CSV（與 GIF）
  • 模擬模式：不碰硬體，可用「模擬溫度」測試連鎖行為

執行
  python magnet_app.py
  需要：matplotlib numpy requests pillow（tkinter 隨 Python 內建）

檔案
  settings.json      本程式的設定（Bluefors 主機、網卡來源 IP、門檻…），由「設定」分頁儲存
  magnet_config.json 這台設備的磁鐵設定（三台 430 的 IP、名稱、序號、coil constant、上限）。不進版控；
                     由 magnet_config.example.json 複製後依自己的磁鐵規格書填寫。沒有它只能用模擬模式。
  measure_hook.py    （可選）定義 def measure(i, target, actual, app): ... 每個測量點停留後呼叫
  sweep_data/        掃描紀錄 CSV / GIF 與 magnet_app.log

磁鐵本身的參數：每軸的 IP、序號、coil constant、場上限、斜率上限在 magnet_config.json（載入後是
vector_sweep_core.MAGNET_CONFIG），允許區域在 vector_sweep_core.py 的 VECTOR_CONFIG。那是單一來源，
連線與每次掃描前都會和 430 核對。
"""
import csv
import io
import json
import math
import os
import queue
import sys
import threading
import time
import traceback
from datetime import datetime

import tkinter as tk
from tkinter import ttk, messagebox
from tkinter import font as tkfont

import numpy as np
import matplotlib
matplotlib.use("TkAgg")
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.ticker import MaxNLocator
from mpl_toolkits.mplot3d import Axes3D  # noqa: F401  註冊 3d projection

APP_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP_DIR)

from ami430_control import AMI430, STATE_NAMES, MOVING_STATES as _CORE_MOVING   # noqa: E402,F401
import vector_sweep_core as core                                       # noqa: E402
import i18n                                                            # noqa: E402
from i18n import tr as _, N_                                           # noqa: E402
from vector_sweep_core import (MAGNET_CONFIG, ENVELOPE, QUENCH_STATE, DONE_STATES, SimAMI430,   # noqa: E402
                               verify_config, allowed, check_vector, expand_path, plan_transition,
                               ramp_vector, great_circle_path, spherical_path, sph2cart, step_time_s)
# 注意：SPHERE_T / ZLINE_T / AXIS_LIMITS / RAMP_RATE_TMIN 一律用 core.XXX 讀，
# 因為「磁場上限」面板會用 core.set_user_limits() 在執行中改掉它們。
from bluefors_temp import (BlueforsClient, SimTemperatureSource, TempMonitor,     # noqa: E402
                           TempInterlock, CombinedInterlock, STAGE_NODES,
                           fetch_server_fingerprint, normalize_fingerprint, check_thresholds, T_MAGNET_MIN_K)

matplotlib.rcParams["font.sans-serif"] = i18n.plot_font_families()      # 依介面語言；英文介面不需要中文字型
matplotlib.rcParams["axes.unicode_minus"] = False
import logging, warnings                                                # noqa: E402,E401
logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
warnings.filterwarnings("ignore", message="Glyph")

APP_TITLE = N_("三軸向量磁鐵控制  —  AMI 430 × 3 + Bluefors 溫度連鎖")
SETTINGS_FILE = os.path.join(APP_DIR, "settings.json")
MOVING_STATES = {1, 4, 5, 6}            # RAMPING / MANUAL UP / MANUAL DOWN / ZEROING
DEFAULT_SETTINGS = {
    "bf_host": "192.168.0.103",         # 跑 Bluefors Control Software 的控制電腦
    "bf_port": 49098,
    "bf_key": "",
    "bf_fingerprint": "",               # Control Software 憑證的 SHA-256 指紋（釘選；空白 = 不驗證憑證）
    "remember_key": False,
    "nodes": {k: v[1] for k, v in STAGE_NODES.items()},   # 各層溫度節點（磁鐵 / 4K / 50K / Still / MXC）
    "temp_interval_s": 2.0,
    "source_ip": "169.254.5.101",       # 本機接磁鐵交換器那張網卡的位址
    "ami_port": 7180,
    "t_pause": 4.0,
    "t_resume": 3.8,
    "max_sample_age_s": 60.0,
    "max_read_gap_s": 30.0,
    "guard": True,
    "data_dir": "sweep_data",
    "save_gif": True,
    "sim_speed": 60.0,
    "user_limits": {},                  # 使用者在程式裡調低的上限：sphere / zline / rate / axis{x,y,z}
    "cont_log": False,                  # 連續紀錄（磁場 + 各層溫度）
    "cont_log_interval_s": 5.0,
    "sweep": {},                        # 上次的掃描參數
    "language": "auto",                 # 介面語言：auto（跟系統）/ zh / en；由 i18n.py 在啟動時讀取
}


# 語言選單的文字一律中英並列（不經過 _()）：看不懂目前介面語言的人也要找得到、看得懂
LANG_LABEL = "語言 / Language"
LANG_RESTART_HINT = "重新啟動程式後生效 / Takes effect after restarting the program"
LANG_SAVED_NOTE = "介面語言已儲存，重新啟動程式後生效。 / Interface language saved; restart the program to apply it."
LANG_UNSAVED_NOTE = ("介面語言尚未儲存（{error}）：請按「{button}」後重新啟動程式。 / "
                     "Interface language not saved ({error}): press \"{button}\", then restart the program.")
LANG_ENV_NOTE = ("注意：環境變數 MAGNET_APP_LANG 優先於這個設定。 / "
                 "Note: the MAGNET_APP_LANG environment variable overrides this setting.")

_TEMP_LABELS = {"t_pause": N_("暫停門檻"), "t_resume": N_("恢復門檻"), "max_sample_age_s": N_("資料逾時"),
                "max_read_gap_s": N_("讀取中斷判定"), "temp_interval_s": N_("讀取週期")}


def validate_temp_settings(s):
    """溫度相關設定的完整檢查；不合法就 raise ValueError（訊息給使用者看）。
    門檻：t_min < 恢復 < 暫停 ≤ 4.2 K；逾時、週期：> 0 的有限數，且讀取週期 < 讀取中斷判定；
    磁鐵節點不能空白，也不能和其他層的節點相同（連鎖必須讀磁鐵本身的溫度計）。"""
    vals = {}
    for k, label in _TEMP_LABELS.items():
        try:
            v = float(s[k])
        except (KeyError, TypeError, ValueError):
            raise ValueError(_("{label} 必須是數字，收到 {value!r}").format(label=_(label), value=s.get(k))) from None
        if not (math.isfinite(v) and v > 0):
            raise ValueError(_("{label} 必須是大於 0 的有限數，收到 {value}").format(label=_(label), value=v))
        vals[k] = v
    check_thresholds(vals["t_pause"], vals["t_resume"])
    if vals["temp_interval_s"] >= vals["max_read_gap_s"]:
        raise ValueError(_("讀取週期 {interval:g} s 必須小於讀取中斷判定 {gap:g} s，"
                           "否則連鎖每個週期都會判定為中斷").format(interval=vals['temp_interval_s'],
                                                                 gap=vals['max_read_gap_s']))
    nodes = s.get("nodes") or {}
    mag = str(nodes.get("magnet") or "").strip()
    if not mag:
        raise ValueError(_("磁鐵溫度節點不能空白"))
    dup = [_(STAGE_NODES.get(k, (k,))[0]) for k, v in nodes.items() if k != "magnet" and str(v or "").strip() == mag]
    if dup:
        raise ValueError(_("磁鐵節點 {node} 和「{stages}」相同；連鎖必須讀磁鐵本身的溫度計").format(
            node=mag, stages=_("、").join(dup)))
    return vals


def _as_bool(v, default):
    """手改過的 settings.json 可能把布林寫成字串："false" 用 bool() 會變成 True，這裡逐字判斷。"""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and math.isfinite(v):
        return v != 0
    if isinstance(v, str):
        t = v.strip().lower()
        if t in ("1", "true", "yes", "on"):
            return True
        if t in ("0", "false", "no", "off", ""):
            return False
    return default


class _QueueLogHandler(logging.Handler):
    """把核心模組（驅動、溫度、掃場）的 WARNING 以上轉到 GUI 日誌。只 put 到 queue，不碰 Tk（可能在背景執行緒）。"""

    def __init__(self, q):
        super().__init__(level=logging.WARNING)
        self.q = q

    def emit(self, record):
        try:
            self.q.put(("log", f"⚠ {record.getMessage()}"))
        except Exception:
            pass


def load_settings():
    s = json.loads(json.dumps(DEFAULT_SETTINGS))      # deep copy
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            loaded = json.load(f)
        # 舊版設定檔相容：node_magnet / node_mxc → nodes
        nodes = dict(s["nodes"])
        nodes.update(loaded.pop("nodes", {}) or {})
        if loaded.get("node_magnet"):
            nodes["magnet"] = loaded.pop("node_magnet")
        if loaded.get("node_mxc"):
            nodes["mxc"] = loaded.pop("node_mxc")
        s.update(loaded)
        s["nodes"] = nodes
    except Exception:
        pass
    # 手改過的 settings.json 型別不對（例如 "t_pause": "4"）時不要讓程式起不來：逐項轉型，壞的用預設值
    for k, dv in DEFAULT_SETTINGS.items():
        if isinstance(dv, bool):
            s[k] = _as_bool(s.get(k, dv), dv)
        elif isinstance(dv, (int, float)):
            try:
                v = float(s.get(k, dv))
                s[k] = type(dv)(v) if math.isfinite(v) else dv
            except (TypeError, ValueError, OverflowError):
                s[k] = dv
        elif isinstance(dv, dict) and not isinstance(s.get(k), dict):
            s[k] = dict(dv)
        elif isinstance(dv, str) and not isinstance(s.get(k), str):
            s[k] = dv
    # 節點一定是非空字串，而且只留認得的層；其他型別（數字、null）換回預設
    nodes = s.get("nodes") if isinstance(s.get("nodes"), dict) else {}
    s["nodes"] = {key: (nodes[key].strip() if isinstance(nodes.get(key), str) and nodes[key].strip()
                        else STAGE_NODES[key][1]) for key in STAGE_NODES}
    # 溫度設定不合法（門檻超過 4.2 K、NaN、週期太長、磁鐵節點和其他層相同…）→ 換回預設，不讓連鎖帶著壞設定啟動
    try:
        validate_temp_settings(s)
    except (ValueError, TypeError, AttributeError) as ex:
        print(_("settings.json 的溫度設定無效，改用預設值："), ex)
        for k in _TEMP_LABELS:
            s[k] = DEFAULT_SETTINGS[k]
        try:
            validate_temp_settings(s)
        except (ValueError, TypeError, AttributeError):
            s["nodes"] = dict(DEFAULT_SETTINGS["nodes"])
    return s


def save_settings(s):
    out = dict(s)
    if not out.get("remember_key"):
        out["bf_key"] = ""
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


def fmt_time(sec):
    sec = max(0, int(sec))
    if sec >= 3600:
        return f"{sec // 3600} h {sec % 3600 // 60} min"
    return f"{sec // 60} min {sec % 60} s"


def cart2sph(bx, by, bz):
    b = math.sqrt(bx * bx + by * by + bz * bz)
    if b < 1e-9:
        return 0.0, 0.0, 0.0
    th = math.degrees(math.acos(max(-1.0, min(1.0, bz / b))))
    ph = math.degrees(math.atan2(by, bx)) % 360.0
    return b, th, ph


# ====================== 3D 繪圖 ======================
def scene_extent(points, min_extent=0.05):
    m = max([abs(c) for pt in points for c in pt] + [min_extent])
    return m * 1.25


def guide_radius_of(path):
    mags_ = [math.sqrt(sum(c * c for c in pt)) for pt in path]
    if not mags_:
        return None
    mean = sum(mags_) / len(mags_)
    if mean > 0 and (max(mags_) - min(mags_)) / mean < 0.05:
        return mean
    return None


def setup_axes(ax, extent, guide_radius=None):
    u = np.linspace(0, 2 * np.pi, 36)
    v = np.linspace(0, np.pi, 18)

    def sphere(r, **kw):
        ax.plot_wireframe(r * np.outer(np.cos(u), np.sin(v)), r * np.outer(np.sin(u), np.sin(v)),
                          r * np.outer(np.ones_like(u), np.cos(v)), **kw)

    SPH, ZL = core.SPHERE_T, core.ZLINE_T          # 目前生效的上限（可能已被使用者調低）
    if extent >= SPH:
        sphere(SPH, color="gray", alpha=0.12, linewidth=0.5)
        if ENVELOPE == "cylinder":
            zz = np.linspace(-min(ZL, extent), min(ZL, extent), 13)
            ax.plot_wireframe(SPH * np.outer(np.cos(u), np.ones_like(zz)),
                              SPH * np.outer(np.sin(u), np.ones_like(zz)),
                              np.outer(np.ones_like(u), zz), color="gray", alpha=0.08, linewidth=0.4)
    if guide_radius is not None and guide_radius > 0.02 * extent:
        sphere(guide_radius, color="tab:blue", alpha=0.10, linewidth=0.4)
    zl = min(ZL, extent)
    if ENVELOPE != "cylinder":
        ax.plot([0, 0], [0, 0], [-zl, zl], color="black", alpha=0.30, linewidth=2.5,
                label=_("純 Z 軸可到 ±{zl:g} T").format(zl=ZL))
    ax.plot([-extent, extent], [0, 0], [0, 0], "k--", alpha=0.25, linewidth=0.8)
    ax.plot([0, 0], [-extent, extent], [0, 0], "k--", alpha=0.25, linewidth=0.8)
    ax.plot([0, 0], [0, 0], [-extent, extent], "k--", alpha=0.25, linewidth=0.8)
    ax.set_xlim(-extent, extent); ax.set_ylim(-extent, extent); ax.set_zlim(-extent, extent)
    ax.set_box_aspect((1, 1, 1))
    for axis in (ax.xaxis, ax.yaxis, ax.zaxis):
        axis.set_major_locator(MaxNLocator(5))
    ax.tick_params(labelsize=8, pad=1)
    ax.set_xlabel("X (T)", fontsize=9, labelpad=2)
    ax.set_ylabel("Y (T)", fontsize=9, labelpad=2)
    ax.set_zlabel("Z (T)", fontsize=9, labelpad=2)
    ax.view_init(elev=22, azim=-55)


def draw_scene(ax, path=(), trace=(), current=None, start=None, end=None, legs=None,
               bad=False, title=""):
    ax.cla()
    pts = list(path) + list(trace) + [p for p in (current, start, end) if p is not None]
    if legs:
        pts += list(legs)
    extent = scene_extent(pts)
    setup_axes(ax, extent, guide_radius=guide_radius_of(list(path)) if path else None)
    if legs and len(legs) > len(path):
        xs, ys, zs = zip(*legs)
        ax.plot(xs, ys, zs, color="orange", linestyle="--", linewidth=1, alpha=0.8, label=_("含中繼點的實際目標"))
    if path:
        xs, ys, zs = zip(*path)
        ax.plot(xs, ys, zs, color="red" if bad else "purple", linestyle=":", linewidth=1.5,
                marker="o", markersize=3, label=_("規劃路徑（超出允許區域！）") if bad else _("規劃路徑"))
    if start is not None:
        ax.quiver(0, 0, 0, *start, color="blue", arrow_length_ratio=0.12, linewidth=2, label=_("起點"))
        ax.text(*start, "  S", color="blue", fontsize=9)
    if end is not None:
        ax.quiver(0, 0, 0, *end, color="green", arrow_length_ratio=0.12, linewidth=2, label=_("終點"))
        ax.text(*end, "  E", color="green", fontsize=9)
    if trace:
        xs, ys, zs = zip(*trace)
        ax.plot(xs, ys, zs, color="red", linewidth=2, marker="o", markersize=4, label=_("已完成"))
    if current is not None:
        ax.quiver(0, 0, 0, *current, color="red", arrow_length_ratio=0.12, linewidth=3.5)
        ax.scatter([current[0]], [current[1]], [current[2]], color="red", s=60)
        bmag = math.sqrt(sum(c * c for c in current))
        ax.text2D(0.98, 0.97, f"Bx {current[0]:+.4f}  By {current[1]:+.4f}  Bz {current[2]:+.4f} T\n|B| = {bmag:.4f} T",
                  transform=ax.transAxes, fontsize=8, family="monospace", ha="right", va="top",
                  bbox=dict(boxstyle="round", facecolor="white", alpha=0.8))
    ax.set_title(title, fontsize=10, fontweight="bold")
    ax.legend(loc="upper left", fontsize=7, framealpha=0.7)


# ====================== 主程式 ======================
class MagnetApp(tk.Tk):
    POLL_IDLE_S = 1.0           # 閒置時讀三軸狀態的週期
    LIVE_REDRAW_S = 1.5         # 即時 3D 重畫最短間隔
    CHART_REDRAW_S = 2.0

    def __init__(self):
        super().__init__()
        self._dpi_aware()
        self.title(_(APP_TITLE))
        self.geometry("1560x980")
        self.minsize(1200, 760)
        self.settings = load_settings()
        self._en = i18n.get_language() == "en"      # 英文字串較長：少數寫死的元件寬度要跟著放寬
        self._pick_fonts()

        # ---- 狀態 ----
        self.mags = None
        self.sim = False
        self.temp_monitor = None
        self.temp_source = None
        self.temp_interlock = None
        self.op_thread = None
        self.op_kind = None
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self._zero_on_stop = True
        self.last_fields = {"x": 0.0, "y": 0.0, "z": 0.0}
        self.last_states = {}
        self.last_targets = {"x": None, "y": None, "z": None}
        self.sweep_path, self.sweep_trace = [], []
        self._last_live_draw = 0.0
        self._last_chart_draw = 0.0
        self._last_preview_pos = None
        self._preview_after = None
        self._guard_announced = False
        self._quench_announced = False
        self._last_interlock_reason = ""
        self._last_cont_log = 0.0
        self._sweep_t0 = None
        self._sweep_est_total = 0.0
        self._sweep_est_done = 0.0
        self._manual_ok = False
        self._preview_ok = False
        self._connecting = set()            # 進行中的連線（"mag" / "temp"）：期間鎖住模式切換、擋重複連線
        self._interrupted_kind = None       # 上次被中斷的操作（"zero" → 「繼續」要接著歸零，不是回到舊目標）
        self._op_mags = None                # 操作執行緒啟動時的那組 mags（出錯時 PAUSE 它，不是 self.mags）
        self._mags_lost_pending = None      # 操作中偵測到磁鐵斷線：等操作結束再中斷連線
        self._zeroing = False               # 操作執行緒正在歸零
        self._monitor_errors = set()        # 背景監測已回報過的非連線錯誤（避免洗版）
        self._data_dir_warned = False
        self._measure_hook_error = None
        self.q = queue.Queue()
        self._log_handler = _QueueLogHandler(self.q)
        for _name in ("ami430_control", "bluefors_temp", "vector_sweep_core"):
            logging.getLogger(_name).addHandler(self._log_handler)
        self.measure_hook = self._load_measure_hook()

        # 使用者上限（settings.json）先套到 core，UI 的 spinbox 上限才會正確
        try:
            ul = self.settings.get("user_limits") or {}
            core.set_user_limits(axis=ul.get("axis"), sphere_t=ul.get("sphere"),
                                 zline_t=ul.get("zline"), rate_tmin=ul.get("rate"))
        except Exception as ex:
            print(_("user_limits 無效，改用硬上限："), ex)
            core.set_user_limits()
            self.settings["user_limits"] = {}

        self._build_ui()
        self._apply_settings_to_vars()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind_all("<Escape>", lambda e: self._emergency_pause())
        self.after(150, self._drain)
        self.after(1000, self._tick)
        self._log(_("程式啟動。模式預設為「模擬」；切到「實機」再按連線才會碰硬體。Esc = 緊急 PAUSE。"))
        if core.MAGNET_CONFIG_ERROR:
            self._log(_("⚠ 沒有合法的磁鐵設定檔，只能使用模擬模式（實機連線會被拒絕）：{error}").format(
                error=core.MAGNET_CONFIG_ERROR))
        if self.settings.get("user_limits"):
            self._log(_("已載入使用者上限：{limits}").format(limits=self._limits_text()))
        if self._measure_hook_error:
            self._log(_("❌ measure_hook.py 載入失敗，掃描時不會量測：{error}").format(error=self._measure_hook_error))
        elif self.measure_hook is not None:
            self._log(_("已載入 measure_hook.py：每個測量點停留後會呼叫 measure()"))
        self._schedule_preview()

    # ---------- 基礎 ----------
    def _dpi_aware(self):
        if sys.platform.startswith("win"):
            try:
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except Exception:
                pass

    def _pick_fonts(self):
        fams = set(tkfont.families())
        for fam in i18n.ui_font_families():
            if fam in fams:
                self.option_add("*Font", (fam, 10))
                self.base_family = fam
                break
        else:
            self.base_family = tkfont.nametofont("TkDefaultFont").actual()["family"]
        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        elif "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Big.TButton", font=(self.base_family, 11, "bold"), padding=6)
        style.configure("Danger.TButton", font=(self.base_family, 11, "bold"), foreground="#b00020", padding=6)
        style.configure("Head.TLabel", font=(self.base_family, 11, "bold"))
        style.configure("Treeview", rowheight=24)

    def _load_measure_hook(self):
        path = os.path.join(APP_DIR, "measure_hook.py")
        if not os.path.exists(path):
            return None
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("measure_hook", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            fn = getattr(mod, "measure", None)
            if not callable(fn):
                self._measure_hook_error = _("檔案裡沒有 measure(i, target, actual, app) 函式")
                return None
            return fn
        except Exception as ex:
            self._measure_hook_error = f"{type(ex).__name__}: {ex}"
            print(_("measure_hook.py 載入失敗："), ex)
            return None

    def data_dir(self):
        """紀錄資料夾。設定的資料夾建不起來（磁碟拔掉、沒有權限）時改用程式旁的 sweep_data，並在日誌提醒一次。"""
        d = self.settings.get("data_dir") or "sweep_data"
        if not os.path.isabs(d):
            d = os.path.join(APP_DIR, d)
        try:
            os.makedirs(d, exist_ok=True)
            return d
        except OSError as ex:
            fallback = os.path.join(APP_DIR, "sweep_data")
            os.makedirs(fallback, exist_ok=True)
            if not self._data_dir_warned:
                self._data_dir_warned = True
                self.q.put(("log", _("⚠ 紀錄資料夾 {d} 無法使用（{ex}），改存到 {fallback}").format(d=d, ex=ex, fallback=fallback)))
            return fallback

    # ---------- UI ----------
    def _build_ui(self):
        self._build_toolbar()
        body = ttk.Panedwindow(self, orient="horizontal")
        body.pack(fill="both", expand=True, padx=6, pady=(0, 4))
        left_outer = ttk.Frame(body, width=600 if self._en else 500)     # 英文字串較長
        left_outer.pack_propagate(False)              # 固定左欄寬度，不隨內容縮小
        right = ttk.Frame(body)
        body.add(left_outer, weight=0)
        body.add(right, weight=1)
        left = self._scrollable(left_outer)
        self._build_left(left)
        self._build_right(right)
        self._build_statusbar()

    def _scrollable(self, parent):
        """左欄內容較多，放進可捲動的 Canvas（滑鼠滾輪可捲）。"""
        canvas = tk.Canvas(parent, highlightthickness=0, borderwidth=0)
        vsb = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = ttk.Frame(canvas, padding=(0, 0, 4, 0))
        win = canvas.create_window((0, 0), window=inner, anchor="nw")

        def on_inner(e):
            canvas.configure(scrollregion=canvas.bbox("all"))
        def on_canvas(e):
            canvas.itemconfigure(win, width=e.width)
        inner.bind("<Configure>", on_inner)
        canvas.bind("<Configure>", on_canvas)

        def wheel(e):
            # 只有滑鼠在左欄上才捲動左欄
            w = self.winfo_containing(e.x_root, e.y_root)
            while w is not None:
                if w == canvas:
                    canvas.yview_scroll(-1 if (e.delta > 0 or e.num == 4) else 1, "units")
                    return
                w = w.master
        self.bind_all("<MouseWheel>", wheel, add="+")
        self.bind_all("<Button-4>", wheel, add="+")
        self.bind_all("<Button-5>", wheel, add="+")
        return inner

    def _build_toolbar(self):
        bar = ttk.Frame(self, padding=(8, 6))
        bar.pack(fill="x")
        ttk.Label(bar, text=_("三軸向量磁鐵控制"), font=(self.base_family, 14, "bold")).pack(side="left", padx=(0, 16))
        self.mode_lbl = ttk.Label(bar, text=_("模擬模式"), font=(self.base_family, 11, "bold"), foreground="#1565c0")
        self.mode_lbl.pack(side="left", padx=(0, 12))

        ind = ttk.Frame(bar)
        ind.pack(side="left", padx=8)
        self.indicators = {}
        for key, label in (("x", "X"), ("y", "Y"), ("z", "Z"), ("t", _("溫度"))):
            c = tk.Canvas(ind, width=16, height=16, highlightthickness=0)
            c.create_oval(2, 2, 14, 14, fill="#9e9e9e", outline="#616161", tags="dot")
            c.pack(side="left", padx=(8, 2))
            ttk.Label(ind, text=label).pack(side="left")
            self.indicators[key] = c
        self.quench_banner = ttk.Label(bar, text="", font=(self.base_family, 11, "bold"), foreground="#ffffff",
                                       background="#b00020", padding=(8, 2))

        ttk.Button(bar, text=_("⛔ 緊急 PAUSE（三軸）  [Esc]"), style="Danger.TButton",
                   command=self._emergency_pause).pack(side="right", padx=4)

    # ---- 左欄：連線 ----
    def _build_connect_panel(self, parent):
        f = ttk.LabelFrame(parent, text=_(" 連線 "), padding=8)
        f.pack(fill="x", pady=(0, 6))
        mrow = ttk.Frame(f)
        mrow.pack(fill="x")
        ttk.Label(mrow, text=_("模式")).pack(side="left")
        self.sim_var = tk.BooleanVar(value=True)
        self.rb_sim = ttk.Radiobutton(mrow, text=_("模擬（不碰硬體）"), variable=self.sim_var, value=True,
                                      command=self._mode_changed)
        self.rb_real = ttk.Radiobutton(mrow, text=_("實機（430 + Bluefors）"), variable=self.sim_var, value=False,
                                       command=self._mode_changed)
        self.rb_sim.pack(side="left", padx=(6, 4))
        self.rb_real.pack(side="left", padx=4)

        grid = ttk.Frame(f)
        grid.pack(fill="x", pady=(6, 0))
        grid.columnconfigure(1, weight=1)
        self.btn_mag = ttk.Button(grid, text=_("🔌 連線磁鐵 (X/Y/Z)"), command=self._toggle_magnet,
                                  width=26 if self._en else 20, style="Big.TButton")
        self.btn_mag.grid(row=0, column=0, sticky="w", pady=2)
        self.mag_conn_lbl = ttk.Label(grid, text=_("未連線"), foreground="#757575", wraplength=200 if self._en else 250)
        self.mag_conn_lbl.grid(row=0, column=1, sticky="w", padx=8)
        self.btn_temp = ttk.Button(grid, text=_("🌡 連線溫度 (Bluefors)"), command=self._toggle_temp,
                                   width=26 if self._en else 20, style="Big.TButton")
        self.btn_temp.grid(row=1, column=0, sticky="w", pady=2)
        self.temp_conn_lbl = ttk.Label(grid, text=_("未連線"), foreground="#757575", wraplength=200 if self._en else 250)
        self.temp_conn_lbl.grid(row=1, column=1, sticky="w", padx=8)
        brow = ttk.Frame(f)
        brow.pack(fill="x", pady=(4, 0))
        self.btn_all = ttk.Button(brow, text=_("全部連線"), command=self._connect_all, width=12 if self._en else 10)
        self.btn_all.pack(side="left")
        ttk.Button(brow, text=_("全部中斷"), command=self._disconnect_all, width=12 if self._en else 10).pack(side="left", padx=6)
        self.conn_hint = ttk.Label(brow, text="", foreground="#757575")
        self.conn_hint.pack(side="left", padx=6)

    # ---- 左欄：磁場上限 ----
    def _build_limits_panel(self, parent):
        hl = core.HARD_LIMITS
        f = ttk.LabelFrame(parent, text=_(" 磁場上限（軟體，只能比硬上限低） "), padding=8)
        f.pack(fill="x", pady=(0, 6))
        self.lim_vars = {}
        g = ttk.Frame(f)
        g.pack(fill="x")

        def cell(r, c, label, key, hard):
            ttk.Label(g, text=label).grid(row=r, column=c, sticky="e", pady=2, padx=(8 if c else 0, 0))
            v = tk.StringVar()
            e = ttk.Entry(g, textvariable=v, width=6)
            e.grid(row=r, column=c + 1, padx=(3, 0))
            ttk.Label(g, text=f"(≤{hard:g})", foreground="#757575").grid(row=r, column=c + 2, sticky="w", padx=(2, 0))
            self.lim_vars[key] = v

        cell(0, 0, "|B| ≤", "sphere", hl["sphere"])
        cell(0, 3, _("純Z ≤"), "zline", hl["zline"])
        cell(0, 6, _("斜率 ≤"), "rate", hl["rate"])
        cell(1, 0, "X ≤", "x", hl["axis"]["x"])
        cell(1, 3, "Y ≤", "y", hl["axis"]["y"])
        cell(1, 6, "Z ≤", "z", hl["axis"]["z"])
        ttk.Label(g, text=_("T；斜率 T/min"), foreground="#757575").grid(row=0, column=9, sticky="w", padx=(6, 0))
        brow = ttk.Frame(f)
        brow.pack(fill="x", pady=(6, 0))
        ttk.Button(brow, text=_("套用上限"), command=self._apply_limits_clicked).pack(side="left")
        ttk.Button(brow, text=_("恢復硬上限"), command=self._reset_limits_clicked).pack(side="left", padx=6)
        self.lim_lbl = ttk.Label(brow, text="", foreground="#2e7d32")
        self.lim_lbl.pack(side="left", padx=6)
        self._refresh_limits_panel()

    def _build_left(self, parent):
        self._build_connect_panel(parent)

        # ---- 溫度（各層）與連鎖 ----
        f = ttk.LabelFrame(parent, text=_(" 低溫恆溫器溫度 / 磁鐵溫度連鎖 "), padding=8)
        f.pack(fill="x", pady=(0, 6))
        top = ttk.Frame(f)
        top.pack(fill="x")
        top.columnconfigure(0, weight=1)
        top.columnconfigure(1, weight=1)
        self.stage_lbls = {}        # key -> (name_label, value_label)
        for col, key in enumerate(("magnet", "t4k")):          # 磁鐵、4K 置頂、放大
            name = STAGE_NODES[key][0]
            cellf = ttk.Frame(top)
            cellf.grid(row=0, column=col, sticky="w")
            n = ttk.Label(cellf, text=_("{name}（連鎖）").format(name=_(name)) if key == "magnet" else _(name),
                          foreground="#616161")
            n.pack(anchor="w")
            v = ttk.Label(cellf, text="--.--- K", font=(self.base_family, 24, "bold"), foreground="#757575")
            v.pack(anchor="w")
            self.stage_lbls[key] = (n, v)
        self.temp_big = self.stage_lbls["magnet"][1]
        self.temp_sub = ttk.Label(f, text=_("狀態：未連線"), foreground="#757575", wraplength=440)
        self.temp_sub.pack(anchor="w")
        low = ttk.Frame(f)
        low.pack(fill="x", pady=(4, 0))
        for col, key in enumerate(("t50k", "still", "mxc")):
            name = STAGE_NODES[key][0]
            n = ttk.Label(low, text=_("{name}：").format(name=_(name)), foreground="#616161")
            n.grid(row=0, column=2 * col, sticky="e", padx=(0 if col == 0 else 12, 0))
            v = ttk.Label(low, text="--", font=(self.base_family, 11, "bold"))
            v.grid(row=0, column=2 * col + 1, sticky="w")
            self.stage_lbls[key] = (n, v)
        self.mxc_lbl = self.stage_lbls["mxc"][1]

        g = ttk.Frame(f)
        g.pack(fill="x", pady=(6, 0))
        self.v_tpause = tk.StringVar()
        self.v_tresume = tk.StringVar()
        self.v_maxage = tk.StringVar()
        ttk.Label(g, text=_("暫停 ≥")).grid(row=0, column=0, sticky="e")
        ttk.Entry(g, textvariable=self.v_tpause, width=6).grid(row=0, column=1, padx=3)
        ttk.Label(g, text="K").grid(row=0, column=2, sticky="w")
        ttk.Label(g, text=_("恢復 ≤")).grid(row=0, column=3, sticky="e", padx=(8, 0))
        ttk.Entry(g, textvariable=self.v_tresume, width=6).grid(row=0, column=4, padx=3)
        ttk.Label(g, text="K").grid(row=0, column=5, sticky="w")
        ttk.Label(g, text=_("逾時")).grid(row=0, column=6, sticky="e", padx=(8, 0))
        ttk.Entry(g, textvariable=self.v_maxage, width=5).grid(row=0, column=7, padx=3)
        ttk.Label(g, text="s").grid(row=0, column=8, sticky="w")
        ttk.Button(g, text=_("套用門檻"), command=self._apply_thresholds, width=9).grid(row=0, column=9, padx=(10, 0))
        self.guard_var = tk.BooleanVar(value=True)
        self._guard_on = True                       # 背景執行緒只讀這個普通屬性，不碰 Tk 變數
        self.guard_var.trace_add("write", lambda *_a: setattr(self, "_guard_on", bool(self.guard_var.get())))
        ttk.Checkbutton(f, text=_("溫度守護：非本程式發出的 ramp 超溫時也自動 PAUSE"),
                        variable=self.guard_var).pack(anchor="w", pady=(4, 0))

        self.sim_temp_frame = ttk.Frame(f)
        self.sim_temp_frame.pack(fill="x", pady=(6, 0))
        ttk.Label(self.sim_temp_frame, text=_("模擬溫度")).pack(side="left")
        self.v_simtemp = tk.DoubleVar(value=3.50)
        sb = ttk.Spinbox(self.sim_temp_frame, from_=0.0, to=20.0, increment=0.05, width=7,
                         textvariable=self.v_simtemp, command=self._apply_sim_temp)
        sb.pack(side="left", padx=4)
        sb.bind("<Return>", lambda e: self._apply_sim_temp())
        ttk.Label(self.sim_temp_frame, text="K").pack(side="left")
        self.v_simfail = tk.BooleanVar(value=False)
        ttk.Checkbutton(self.sim_temp_frame, text=_("模擬 API 斷線"), variable=self.v_simfail,
                        command=self._apply_sim_temp).pack(side="left", padx=10)

        self._build_limits_panel(parent)

        # ---- 三軸狀態 ----
        f2 = ttk.LabelFrame(parent, text=_(" 三軸狀態 "), padding=8)
        f2.pack(fill="x", pady=(0, 6))
        cols = ("axis", "field", "state", "target")
        self.tree = ttk.Treeview(f2, columns=cols, show="headings", height=3)
        for c, w, txt in (("axis", 50, _("軸")), ("field", 110, _("磁場 (T)")), ("state", 110, _("狀態")), ("target", 110, _("目標 (T)"))):
            self.tree.heading(c, text=txt)
            self.tree.column(c, width=w, anchor="center")
        for k in "xyz":
            self.tree.insert("", "end", iid=k, values=(k.upper(), "--", _("未連線"), "--"))
        self.tree.pack(fill="x")
        vrow = ttk.Frame(f2)
        vrow.pack(fill="x", pady=(6, 0))
        self.vec_lbl = ttk.Label(vrow, text="|B| = --   θ = --   φ = --", font=(self.base_family, 10, "bold"))
        self.vec_lbl.pack(side="left")
        self.btn_quench = ttk.Button(vrow, text=_("清除 QUENCH"), command=self._clear_quench_clicked, state="disabled")
        self.btn_quench.pack(side="right")
        self.btn_errs = ttk.Button(vrow, text=_("讀 430 錯誤"), command=self._read_errors_clicked, state="disabled")
        self.btn_errs.pack(side="right", padx=4)

        # ---- 手動控制 ----
        f3 = ttk.LabelFrame(parent, text=_(" 手動控制 "), padding=8)
        f3.pack(fill="x", pady=(0, 6))
        self.man_mode = tk.StringVar(value="cart")
        mrow = ttk.Frame(f3)
        mrow.pack(fill="x")
        ttk.Radiobutton(mrow, text=_("直角座標 (Bx, By, Bz)"), variable=self.man_mode, value="cart",
                        command=self._man_mode_changed).pack(side="left")
        ttk.Radiobutton(mrow, text=_("球座標 (B, θ, φ)"), variable=self.man_mode, value="sph",
                        command=self._man_mode_changed).pack(side="left", padx=10)
        grid = ttk.Frame(f3)
        grid.pack(fill="x", pady=(6, 0))
        self.man_labels, self.man_vars = [], []
        for i, (lab, val) in enumerate((("Bx (T)", 0.0), ("By (T)", 0.0), ("Bz (T)", 0.0))):
            l = ttk.Label(grid, text=lab, width=9)
            l.grid(row=0, column=2 * i, sticky="e")
            v = tk.StringVar(value=f"{val:g}")
            e = ttk.Entry(grid, textvariable=v, width=8)
            e.grid(row=0, column=2 * i + 1, padx=(2, 10))
            v.trace_add("write", lambda *_a: self._check_manual_target())
            self.man_labels.append(l)
            self.man_vars.append(v)
        self.man_check = ttk.Label(f3, text="", foreground="#616161")
        self.man_check.pack(anchor="w", pady=(4, 0))
        brow = ttk.Frame(f3)
        brow.pack(fill="x", pady=(6, 0))
        self.btn_goto = ttk.Button(brow, text=_("▶ 前往目標"), style="Big.TButton", command=self._goto_clicked)
        self.btn_goto.pack(side="left", padx=(0, 4))
        self.btn_pause = ttk.Button(brow, text=_("⏸ 暫停"), command=self._pause_clicked)
        self.btn_pause.pack(side="left", padx=4)
        self.btn_resume = ttk.Button(brow, text=_("⏵ 繼續"), command=self._resume_clicked)
        self.btn_resume.pack(side="left", padx=4)
        self.btn_zero = ttk.Button(brow, text=_("⏹ 歸零"), command=self._zero_clicked)
        self.btn_zero.pack(side="left", padx=4)

        # ---- 操作進度 ----
        f4 = ttk.LabelFrame(parent, text=_(" 進行中的操作 "), padding=8)
        f4.pack(fill="x")
        orow = ttk.Frame(f4)
        orow.pack(fill="x")
        self.op_lbl = ttk.Label(orow, text=_("閒置"))
        self.op_lbl.pack(side="left")
        self.eta_lbl = ttk.Label(orow, text="", foreground="#616161")
        self.eta_lbl.pack(side="right")
        self.progress = ttk.Progressbar(f4, mode="determinate", maximum=1, value=0)
        self.progress.pack(fill="x", pady=(4, 0))
        self.interlock_lbl = ttk.Label(f4, text="", foreground="#b00020", wraplength=420)
        self.interlock_lbl.pack(anchor="w", pady=(4, 0))

        # ---- 連續紀錄 ----
        f5 = ttk.LabelFrame(parent, text=_(" 連續紀錄（磁場 + 各層溫度 → CSV） "), padding=8)
        f5.pack(fill="x")
        self.contlog_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(f5, text=_("啟用，每"), variable=self.contlog_var, command=self._contlog_toggled).pack(side="left")
        self.v_contlog_s = tk.StringVar(value="5")
        ttk.Entry(f5, textvariable=self.v_contlog_s, width=5).pack(side="left", padx=3)
        ttk.Label(f5, text=_("秒寫一列")).pack(side="left")
        self.contlog_lbl = ttk.Label(f5, text="", foreground="#757575")
        self.contlog_lbl.pack(side="left", padx=8)

    def _build_right(self, parent):
        self.nb = ttk.Notebook(parent)
        self.nb.pack(fill="both", expand=True)
        self._build_sweep_tab()
        self._build_live_tab()
        self._build_chart_tab()
        self._build_log_tab()
        self._build_settings_tab()

    def _build_sweep_tab(self):
        tab = ttk.Frame(self.nb, padding=6)
        self.nb.add(tab, text=_(" 旋轉掃描 "))
        form = ttk.Frame(tab)
        form.pack(fill="x")

        def group(title, defaults, col):
            g = ttk.LabelFrame(form, text=f" {title} ", padding=6)
            g.grid(row=0, column=col, sticky="nsew", padx=4)
            vars_ = []
            for r, (lab, val, lo, hi, inc) in enumerate(defaults):
                ttk.Label(g, text=lab).grid(row=r, column=0, sticky="e", pady=2)
                v = tk.DoubleVar(value=val)
                sb = ttk.Spinbox(g, from_=lo, to=hi, increment=inc, textvariable=v, width=8,
                                 command=self._schedule_preview)
                sb.grid(row=r, column=1, padx=4)
                sb.bind("<KeyRelease>", lambda e: self._schedule_preview())
                vars_.append(v)
                if r == 0:
                    self.b_spinboxes.append(sb)      # 場強 spinbox，上限隨「磁場上限」更新
            return vars_

        self.b_spinboxes = []
        self.sv = group(_("🔵 起點"), ((_("總場強 B (T)"), 0.1, 0.0, core.ZLINE_T, 0.01), (_("Z 夾角 θ (°)"), 0.0, 0.0, 180.0, 1.0),
                                   (_("XY 方位 φ (°)"), 0.0, 0.0, 360.0, 1.0)), 0)
        self.ev = group(_("🟢 終點"), ((_("總場強 B (T)"), 0.1, 0.0, core.ZLINE_T, 0.01), (_("Z 夾角 θ (°)"), 90.0, 0.0, 180.0, 1.0),
                                   (_("XY 方位 φ (°)"), 0.0, 0.0, 360.0, 1.0)), 1)
        g = ttk.LabelFrame(form, text=_(" ⚙️ 掃描參數 "), padding=6)
        g.grid(row=0, column=2, sticky="nsew", padx=4)
        ttk.Label(g, text=_("測量點數")).grid(row=0, column=0, sticky="e", pady=2)
        self.v_steps = tk.IntVar(value=10)
        sb = ttk.Spinbox(g, from_=2, to=500, increment=1, textvariable=self.v_steps, width=8, command=self._schedule_preview)
        sb.grid(row=0, column=1, padx=4)
        sb.bind("<KeyRelease>", lambda e: self._schedule_preview())
        ttk.Label(g, text=_("每點停留 (s)")).grid(row=1, column=0, sticky="e", pady=2)
        self.v_dwell = tk.DoubleVar(value=2.0)
        sb = ttk.Spinbox(g, from_=0.0, to=3600.0, increment=0.5, textvariable=self.v_dwell, width=8, command=self._schedule_preview)
        sb.grid(row=1, column=1, padx=4)
        sb.bind("<KeyRelease>", lambda e: self._schedule_preview())
        ttk.Label(g, text=_("路徑模式")).grid(row=2, column=0, sticky="e", pady=2)
        self.v_mode = tk.StringVar(value="gc")
        cb = ttk.Combobox(g, state="readonly", width=22, values=(_("大圓等角速旋轉 (slerp)"), _("螺旋：θ、φ 各自線性")))
        cb.current(0)
        self.mode_cb = cb
        cb.grid(row=2, column=1, columnspan=2, padx=4, sticky="w")
        cb.bind("<<ComboboxSelected>>", lambda e: (self.v_mode.set("gc" if cb.current() == 0 else "sph"), self._schedule_preview()))
        self.v_gif = tk.BooleanVar(value=True)
        ttk.Checkbutton(g, text=_("存 GIF 動畫"), variable=self.v_gif).grid(row=3, column=0, columnspan=2, sticky="w")
        form.columnconfigure(2, weight=1)

        brow = ttk.Frame(tab)
        brow.pack(fill="x", pady=6)
        self.btn_sweep = ttk.Button(brow, text=_("▶ 開始掃描"), style="Big.TButton", command=self._sweep_clicked)
        self.btn_sweep.pack(side="left")
        self.btn_stop = ttk.Button(brow, text=_("⏹ 停止並歸零"), style="Danger.TButton", command=self._stop_clicked)
        self.btn_stop.pack(side="left", padx=8)
        self.est_lbl = ttk.Label(brow, text="")
        self.est_lbl.pack(side="left", padx=12)

        self.prev_fig = Figure(figsize=(6.4, 5.6), dpi=96)
        self.prev_ax = self.prev_fig.add_subplot(111, projection="3d")
        self.prev_canvas = FigureCanvasTkAgg(self.prev_fig, master=tab)
        self.prev_canvas.get_tk_widget().pack(fill="both", expand=True)

    def _build_live_tab(self):
        tab = ttk.Frame(self.nb, padding=6)
        self.nb.add(tab, text=_(" 即時 3D "))
        self.live_info = ttk.Label(tab, text="", font=("Consolas", 10))
        self.live_info.pack(anchor="w")
        self.live_fig = Figure(figsize=(6.4, 6.0), dpi=96)
        self.live_ax = self.live_fig.add_subplot(111, projection="3d")
        self.live_canvas = FigureCanvasTkAgg(self.live_fig, master=tab)
        self.live_canvas.get_tk_widget().pack(fill="both", expand=True)
        draw_scene(self.live_ax, current=(0.0, 0.0, 0.0), title=_("尚未連線"))
        self.live_canvas.draw_idle()

    def _build_chart_tab(self):
        tab = ttk.Frame(self.nb, padding=6)
        self.nb.add(tab, text=_(" 溫度曲線 "))
        row = ttk.Frame(tab)
        row.pack(fill="x")
        ttk.Label(row, text=_("顯示範圍")).pack(side="left")
        self.chart_range = ttk.Combobox(row, state="readonly", width=10, values=(_("10 分鐘"), _("30 分鐘"), _("1 小時"), _("全部")))
        self.chart_range.current(1)
        self.chart_range.pack(side="left", padx=6)
        self.chart_range.bind("<<ComboboxSelected>>", lambda e: self._redraw_chart(force=True))
        self.chart_fig = Figure(figsize=(6.4, 4.5), dpi=96)
        self.chart_ax = self.chart_fig.add_subplot(111)
        self.chart_canvas = FigureCanvasTkAgg(self.chart_fig, master=tab)
        self.chart_canvas.get_tk_widget().pack(fill="both", expand=True)

    def _build_log_tab(self):
        tab = ttk.Frame(self.nb, padding=6)
        self.nb.add(tab, text=_(" 日誌 "))
        row = ttk.Frame(tab)
        row.pack(fill="x")
        ttk.Button(row, text=_("清除畫面"), command=lambda: self.log_text.delete("1.0", "end")).pack(side="right")
        self.log_text = tk.Text(tab, wrap="word", height=20, font=("Consolas", 10))
        sb = ttk.Scrollbar(tab, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log_text.pack(fill="both", expand=True)

    def _build_settings_tab(self):
        tab = ttk.Frame(self.nb, padding=10)
        self.nb.add(tab, text=_(" 設定 "))
        self.set_vars = {}

        def row(parent, r, label, key, width=28, show=None):
            ttk.Label(parent, text=label).grid(row=r, column=0, sticky="e", pady=3, padx=(0, 6))
            v = tk.StringVar()
            e = ttk.Entry(parent, textvariable=v, width=width, show=show)
            e.grid(row=r, column=1, sticky="w")
            self.set_vars[key] = v
            return e

        g1 = ttk.LabelFrame(tab, text=_(" Bluefors 溫度 API（跑 Control Software 的控制電腦） "), padding=8)
        g1.pack(fill="x", pady=4)
        row(g1, 0, _("主機 IP"), "bf_host")
        row(g1, 1, _("HTTPS 埠"), "bf_port", 8)
        row(g1, 2, "API key", "bf_key", 40, show="•")
        self.v_remember = tk.BooleanVar(value=False)
        ttk.Checkbutton(g1, text=_("記住 API key（明文存在 settings.json）"), variable=self.v_remember).grid(row=2, column=2, padx=8)
        row(g1, 3, _("憑證指紋 SHA-256"), "bf_fingerprint", 40)
        ttk.Button(g1, text=_("取得指紋"), command=self._fetch_fingerprint_clicked).grid(row=3, column=2, padx=8, sticky="w")
        r = 4
        for key, (name, _node) in STAGE_NODES.items():
            row(g1, r, _("{name} 節點").format(name=_(name)), f"node_{key}", 40)
            r += 1
        row(g1, r, _("讀取週期 (s)"), "temp_interval_s", 8)
        ttk.Button(g1, text=_("測試連線"), command=self._test_temp_connection).grid(row=r, column=2, padx=8)

        g2 = ttk.LabelFrame(tab, text=_(" AMI 430 連線 "), padding=8)
        g2.pack(fill="x", pady=4)
        row(g2, 0, _("本機來源 IP"), "source_ip", 18)
        ttk.Label(g2, text=_("（接磁鐵交換器那張網卡的位址，例如 169.254.5.101）")).grid(row=0, column=2, sticky="w")
        ttk.Label(g2, text=_("430 連線埠")).grid(row=1, column=0, sticky="e", pady=3)
        self.v_amiport = tk.StringVar(value="7180")
        ttk.Combobox(g2, textvariable=self.v_amiport, values=("7180", "7185"), width=6, state="readonly").grid(row=1, column=1, sticky="w")
        ttk.Label(g2, text=_("（7185 沒有 Hello 訊息；7180 被舊連線佔住時可改用）")).grid(row=1, column=2, sticky="w")
        row(g2, 2, _("紀錄資料夾"), "data_dir", 28)
        row(g2, 3, _("模擬時間倍率"), "sim_speed", 8)
        # 介面語言：存在 settings.json 的 "language"（auto / zh / en），i18n.py 在下次啟動、建立任何元件之前讀取
        ttk.Label(g2, text=LANG_LABEL).grid(row=4, column=0, sticky="e", pady=3, padx=(0, 6))
        self._lang_codes = ["auto"] + i18n.available_languages()
        self.lang_cb = ttk.Combobox(g2, state="readonly", width=16,
                                    values=[i18n.language_name(c) for c in self._lang_codes])
        self.lang_cb.current(0)
        self.lang_cb.grid(row=4, column=1, sticky="w")
        self.lang_cb.bind("<<ComboboxSelected>>", lambda e: self._language_changed())
        self.lang_hint = ttk.Label(g2, text=LANG_RESTART_HINT, foreground="#757575", wraplength=560)
        self.lang_hint.grid(row=4, column=2, sticky="w", padx=(8, 0))

        g3 = ttk.LabelFrame(tab, text=_(" 磁鐵硬參數（magnet_config.json 與 vector_sweep_core.py 的 VECTOR_CONFIG，唯讀） "), padding=8)
        g3.pack(fill="both", expand=True, pady=4)
        txt = tk.Text(g3, height=9, font=("Consolas", 9))
        hl = core.HARD_LIMITS
        lines = [f"{k.upper()}: {v['ip']}  {v['name']}  {v['serial']}  coil={v['coil_constant_t_per_a']} T/A  "
                 f"I_lim={v['current_limit_a']} A  B_lim={v['field_limit_t']} T  rate≤{v['ramp_rate_t_per_min']} T/min"
                 for k, v in MAGNET_CONFIG.items()]
        lines.append(_("允許區域：{envelope}  任意方向 ≤ {sphere} T，純 Z 軸 ≤ {zline} T，斜率 ≤ {rate} T/min").format(
            envelope=ENVELOPE, sphere=hl['sphere'], zline=hl['zline'], rate=hl['rate']))
        lines.append(_("（要改這些硬上限請改 magnet_config.json / vector_sweep_core.py 後重新啟動；程式內「磁場上限」面板只能往下調）"))
        if core.MAGNET_CONFIG_ERROR:
            lines.insert(0, _("⚠ 沒有合法的 magnet_config.json：以下是模擬用的佔位值，實機模式不能連線。"))
            lines.append(core.MAGNET_CONFIG_ERROR)
        txt.insert("1.0", "\n".join(lines))
        txt.configure(state="disabled")
        txt.pack(fill="both", expand=True)

        brow = ttk.Frame(tab)
        brow.pack(fill="x", pady=6)
        ttk.Button(brow, text=_("💾 儲存設定"), command=self._save_settings_clicked).pack(side="left")
        ttk.Label(brow, text=_("設定檔：{path}").format(path=SETTINGS_FILE), foreground="#757575").pack(side="left", padx=10)

    def _build_statusbar(self):
        bar = ttk.Frame(self, relief="sunken", padding=(6, 2))
        bar.pack(fill="x", side="bottom")
        self.status_left = ttk.Label(bar, text="")
        self.status_left.pack(side="left")
        self.status_right = ttk.Label(bar, text=_("磁鐵：未連線 ｜ 溫度：未連線"))
        self.status_right.pack(side="right")

    # ---------- 設定 ----------
    def _apply_settings_to_vars(self):
        s = self.settings
        for k in ("bf_host", "bf_port", "bf_key", "bf_fingerprint", "temp_interval_s", "source_ip", "data_dir", "sim_speed"):
            self.set_vars[k].set(str(s.get(k, "")))
        for key in STAGE_NODES:
            self.set_vars[f"node_{key}"].set(s["nodes"].get(key, STAGE_NODES[key][1]))
        self.v_remember.set(bool(s.get("remember_key", False)))
        self.v_amiport.set(str(s.get("ami_port", 7180)))
        self.lang_cb.current(self._lang_codes.index(i18n.normalize_language(s.get("language")) or "auto"))
        self.v_tpause.set(f"{s['t_pause']:g}")
        self.v_tresume.set(f"{s['t_resume']:g}")
        self.v_maxage.set(f"{s['max_sample_age_s']:g}")
        self.guard_var.set(bool(s.get("guard", True)))
        self.v_gif.set(bool(s.get("save_gif", True)))
        self.contlog_var.set(bool(s.get("cont_log", False)))
        self.v_contlog_s.set(f"{s.get('cont_log_interval_s', 5.0):g}")
        sw = s.get("sweep") or {}
        try:
            if sw:
                for v, x in zip(self.sv, sw["start"]):
                    v.set(float(x))
                for v, x in zip(self.ev, sw["end"]):
                    v.set(float(x))
                self.v_steps.set(int(sw["steps"]))
                self.v_dwell.set(float(sw["dwell"]))
                self.v_mode.set(sw.get("mode", "gc"))
                self.mode_cb.current(0 if self.v_mode.get() == "gc" else 1)
        except Exception:
            pass
        self._contlog_toggled(silent=True)

    def _collect_settings(self):
        s = dict(self.settings)
        for k in ("bf_host", "bf_key", "bf_fingerprint", "source_ip", "data_dir"):
            s[k] = self.set_vars[k].get().strip()
        if s["bf_fingerprint"]:
            s["bf_fingerprint"] = normalize_fingerprint(s["bf_fingerprint"])     # 格式錯誤會 raise ValueError
        s["nodes"] = {key: self.set_vars[f"node_{key}"].get().strip() or STAGE_NODES[key][1] for key in STAGE_NODES}
        s["bf_port"] = int(float(self.set_vars["bf_port"].get()))
        s["temp_interval_s"] = float(self.set_vars["temp_interval_s"].get())
        s["sim_speed"] = float(self.set_vars["sim_speed"].get())
        s["ami_port"] = int(self.v_amiport.get())
        s["remember_key"] = bool(self.v_remember.get())
        s["language"] = self._selected_language()
        if self.temp_interlock is not None:
            # 溫度連鎖在跑：用「正在生效」的門檻；欄位改了但沒按「套用門檻」的值不算數
            s["t_pause"], s["t_resume"] = self.temp_interlock.t_pause, self.temp_interlock.t_resume
            s["max_sample_age_s"] = self.temp_interlock.max_sample_age_s
        else:
            s["t_pause"] = float(self.v_tpause.get())
            s["t_resume"] = float(self.v_tresume.get())
            s["max_sample_age_s"] = float(self.v_maxage.get())
        s["guard"] = bool(self.guard_var.get())
        s["save_gif"] = bool(self.v_gif.get())
        s["cont_log"] = bool(self.contlog_var.get())
        s["cont_log_interval_s"] = max(1.0, float(self.v_contlog_s.get() or 5))
        s["user_limits"] = self._user_limits_dict()
        try:
            s["sweep"] = {"start": [v.get() for v in self.sv], "end": [v.get() for v in self.ev],
                          "steps": int(self.v_steps.get()), "dwell": float(self.v_dwell.get()), "mode": self.v_mode.get()}
        except Exception:
            pass
        validate_temp_settings(s)        # 門檻、逾時、週期、磁鐵節點；不合法 raise ValueError
        return s

    # ---------- 介面語言 ----------
    def _selected_language(self):
        """語言選單目前選的代碼：'auto' / 'zh' / 'en'。"""
        i = self.lang_cb.current()
        return self._lang_codes[i] if 0 <= i < len(self._lang_codes) else "auto"

    def _language_changed(self):
        """語言選單改了：已畫好的元件不會重畫，所以只把選擇存進 settings.json，並用中英並列的文字提醒
        「重新啟動後生效」。不開對話框（modal 對話框會擋住 Esc 緊急 PAUSE）。"""
        self.settings["language"] = self._selected_language()
        try:
            save_settings(self.settings)
            note = LANG_SAVED_NOTE
        except Exception as ex:
            note = LANG_UNSAVED_NOTE.format(error=f"{type(ex).__name__}: {ex}", button=_("💾 儲存設定"))
        if i18n.normalize_language(os.environ.get(i18n.ENV_VAR)):
            note += "\n" + LANG_ENV_NOTE
        self.lang_hint.configure(text=note, foreground="#e65100")
        self._log(note.replace("\n", " "))

    # ---------- 磁場上限 ----------
    def _user_limits_dict(self):
        """目前 core 生效的上限中，與硬上限不同的部分（存進 settings.json）。"""
        cur, hl = core.current_limits(), core.HARD_LIMITS
        out = {}
        if cur["sphere"] < hl["sphere"]:
            out["sphere"] = cur["sphere"]
        if cur["zline"] < hl["zline"]:
            out["zline"] = cur["zline"]
        if cur["rate"] < hl["rate"]:
            out["rate"] = cur["rate"]
        ax = {k: v for k, v in cur["axis"].items() if v < hl["axis"][k]}
        if ax:
            out["axis"] = ax
        return out

    def _limits_text(self):
        c = core.current_limits()
        return (_("|B| ≤ {sphere:g} T，純 Z ≤ {zline:g} T，X/Y/Z ≤ {x:g}/{y:g}/{z:g} T，"
                  "斜率 ≤ {rate:g} T/min").format(sphere=c['sphere'], zline=c['zline'], x=c['axis']['x'],
                                                y=c['axis']['y'], z=c['axis']['z'], rate=c['rate']))

    def _refresh_limits_panel(self):
        c = core.current_limits()
        self.lim_vars["sphere"].set(f"{c['sphere']:g}")
        self.lim_vars["zline"].set(f"{c['zline']:g}")
        self.lim_vars["rate"].set(f"{c['rate']:g}")
        for k in "xyz":
            self.lim_vars[k].set(f"{c['axis'][k]:g}")
        lowered = bool(self._user_limits_dict())
        self.lim_lbl.configure(text=_("⚠ 已調低（見狀態列）") if lowered else _("目前 = 硬上限"),
                               foreground="#e65100" if lowered else "#2e7d32")
        for sb in getattr(self, "b_spinboxes", []):
            sb.configure(to=c["zline"])
        if hasattr(self, "status_right"):
            self._update_statusbar()

    def _apply_limits_clicked(self):
        if self._op_running():
            messagebox.showwarning(_("磁場上限"), _("有操作進行中，請先停止再改上限。"))
            return
        try:
            vals = {k: float(v.get()) for k, v in self.lim_vars.items()}
            core.set_user_limits(axis={k: vals[k] for k in "xyz"}, sphere_t=vals["sphere"],
                                 zline_t=vals["zline"], rate_tmin=vals["rate"])
        except Exception as ex:
            messagebox.showerror(_("磁場上限"), _("無法套用：{ex}").format(ex=ex))
            self._refresh_limits_panel()
            return
        self.settings["user_limits"] = self._user_limits_dict()
        self._refresh_limits_panel()
        self._log(_("磁場上限已套用：{limits}").format(limits=self._limits_text()))
        self._schedule_preview()
        self._check_manual_target()
        # 目前磁場若已超出新上限，只提醒，不自動動作
        here = tuple(self.last_fields[k] for k in "xyz")
        if self.mags is not None and not allowed(*here):
            messagebox.showwarning(_("磁場上限"), _("注意：目前磁場已超出新的上限。程式不會自動改變磁場；"
                                             "之後只接受「一路往區域內走」的目標（例如歸零，或直接往內縮的點）。"))

    def _reset_limits_clicked(self):
        if self._op_running():
            messagebox.showwarning(_("磁場上限"), _("有操作進行中，請先停止。"))
            return
        core.set_user_limits()
        self.settings["user_limits"] = {}
        self._refresh_limits_panel()
        self._log(_("磁場上限恢復為硬上限：{limits}").format(limits=self._limits_text()))
        self._schedule_preview()
        self._check_manual_target()

    def _save_settings_clicked(self):
        try:
            self.settings = self._collect_settings()
            save_settings(self.settings)
            self._log(_("設定已儲存。"))
        except Exception as ex:
            messagebox.showerror(_("設定"), _("無法儲存：{ex}").format(ex=ex))

    def _apply_thresholds(self):
        try:
            tp, tr, ma = float(self.v_tpause.get()), float(self.v_tresume.get()), float(self.v_maxage.get())
            validate_temp_settings(dict(self.settings, t_pause=tp, t_resume=tr, max_sample_age_s=ma))   # 先驗證再套用
            if self.temp_interlock is not None:
                self.temp_interlock.set_thresholds(tp, tr)
                self.temp_interlock.set_max_sample_age(ma)
            self.settings.update(t_pause=tp, t_resume=tr, max_sample_age_s=ma)
            self._log(_("溫度門檻：暫停 ≥ {tp:g} K，恢復 ≤ {tr:g} K，資料逾時 {ma:g} s").format(tp=tp, tr=tr, ma=ma))
            self._redraw_chart(force=True)
        except Exception as ex:
            messagebox.showerror(_("門檻"), str(ex))

    def _apply_sim_temp(self):
        if isinstance(self.temp_source, SimTemperatureSource):
            try:
                self.temp_source.set(magnet_k=float(self.v_simtemp.get()), fail=bool(self.v_simfail.get()))
            except Exception:
                pass

    # ---------- 連線 ----------
    def _mode_changed(self):
        sim = bool(self.sim_var.get())
        self.mode_lbl.configure(text=_("模擬模式") if sim else _("⚠ 實機模式"), foreground="#1565c0" if sim else "#b00020")
        self._update_mode_lock()

    def _update_mode_lock(self):
        """任一連線存在、或正在連線時鎖住模式切換：避免「實機磁鐵配上模擬溫度」這種組合。"""
        locked = self.mags is not None or self.temp_monitor is not None or bool(self._connecting)
        st = "disabled" if locked else "normal"
        self.rb_sim.configure(state=st)
        self.rb_real.configure(state=st)
        self.conn_hint.configure(text=_("（要改模式請先全部中斷）") if locked else "")
        if self.mags is not None or self.temp_monitor is not None:
            sim = self.sim if self.mags is not None else isinstance(self.temp_source, SimTemperatureSource)
            self.sim_var.set(sim)
            self.mode_lbl.configure(text=_("模擬模式") if sim else _("⚠ 實機模式"), foreground="#1565c0" if sim else "#b00020")

    def _temp_mode_mismatch(self):
        """實機磁鐵卻接著模擬溫度來源 → 連鎖讀的是假溫度，絕不允許。"""
        return (self.mags is not None and not self.sim
                and isinstance(self.temp_source, SimTemperatureSource))

    def _connect_all(self):
        if self.temp_monitor is None:
            self._toggle_temp()
        if self.mags is None:
            self._toggle_magnet()

    def _disconnect_all(self):
        if self._op_running():
            messagebox.showwarning(_("連線"), _("有操作進行中，請先停止。"))
            return
        if self.mags is not None:
            self._disconnect_magnet()
        if self.temp_monitor is not None:
            self._disconnect_temp()

    def _toggle_magnet(self):
        if self.mags is not None:
            if self._op_running():
                messagebox.showwarning(_("磁鐵"), _("有操作進行中，請先停止。"))
                return
            self._disconnect_magnet()
            return
        if "mag" in self._connecting:            # 「全部連線」連按：已經在連了
            return
        try:
            s = self._collect_settings()
        except Exception as ex:
            messagebox.showerror(_("設定"), str(ex))
            return
        self.settings = s
        sim = bool(self.sim_var.get())
        if not sim:                              # 沒有合法的 magnet_config.json：實機一律不連（不開任何 socket）
            try:
                core.require_hardware_config()
            except core.MagnetConfigError as ex:
                self._log(_("❌ 拒絕連線實機：{ex}").format(ex=ex))
                messagebox.showerror(_("磁鐵設定檔"), str(ex))
                return
        self._connecting.add("mag")
        self._update_mode_lock()
        self.btn_mag.configure(state="disabled", text=_("連線中…"))
        self.mag_conn_lbl.configure(text=(_("建立模擬磁鐵…") if sim else
                                          _("連線 {hosts} …").format(hosts=', '.join(v['ip'] for v in MAGNET_CONFIG.values()))), foreground="#616161")
        self._log(_("連線三台 430…") if not sim else _("建立模擬磁鐵…"))

        def work():
            mags = {}
            try:
                if sim:
                    mags = {k: SimAMI430(k, speed=s["sim_speed"]) for k in "xyz"}
                else:
                    core.require_hardware_config()
                    for k, v in MAGNET_CONFIG.items():
                        mags[k] = AMI430(v["ip"], port=s["ami_port"], expect_name=v["name"], source_ip=s["source_ip"])
                info = []
                for k, m in mags.items():
                    m.require_units()
                    info.append(f"{k.upper()}: {m.name} | {m.idn()} | {m.state_name()} | {m.field():+.4f} T")
                    if getattr(m, "startup_errors", None):
                        info.append(_("⚠ {axis}: 連線時錯誤佇列已有（已清除）：{errors}").format(
                            axis=k.upper(), errors='; '.join(m.startup_errors)))
                verify_config(mags, warn=lambda msg: info.append("⚠ " + msg))
                self.q.put(("mags_ok", mags, sim, info))
            except Exception as ex:
                for m in mags.values():          # 連到一半失敗：把已開的連線關掉，7180 才不會被佔住
                    try:
                        m.close()
                    except Exception:
                        pass
                self.q.put(("mags_fail", f"{type(ex).__name__}: {ex}"))

        threading.Thread(target=work, daemon=True).start()

    def _disconnect_magnet(self):
        mags, self.mags = self.mags, None
        if mags:
            for m in mags.values():
                try:
                    m.close()
                except Exception:
                    pass
        self.btn_mag.configure(text=_("🔌 連線磁鐵 (X/Y/Z)"), state="normal")
        self.mag_conn_lbl.configure(text=_("未連線"), foreground="#757575")
        for k in "xyz":
            self._set_indicator(k, "#9e9e9e")
            self.tree.item(k, values=(k.upper(), "--", _("未連線"), "--"))
        self.btn_errs.configure(state="disabled")
        self.btn_quench.configure(state="disabled")
        self._set_quench_banner(False)
        self._log(_("磁鐵已中斷連線。"))
        self._update_statusbar()
        self._update_mode_lock()
        self._set_op_buttons(False)

    def _toggle_temp(self):
        if self.temp_monitor is not None:
            if self._op_running():
                messagebox.showwarning(_("溫度"), _("有操作進行中，溫度連鎖不能中斷；請先停止操作。"))
                return
            self._disconnect_temp()
            return
        if "temp" in self._connecting:
            return
        try:
            s = self._collect_settings()
        except Exception as ex:
            messagebox.showerror(_("設定"), str(ex))
            return
        self.settings = s
        sim = bool(self.sim_var.get())
        if sim and self.mags is not None and not self.sim:
            messagebox.showerror(_("溫度"), _("磁鐵是實機連線，不能使用模擬溫度來源。"))
            return
        if sim:
            self.temp_source = SimTemperatureSource(magnet_k=float(self.v_simtemp.get()))
        else:
            if not s["bf_key"]:
                messagebox.showwarning(_("溫度"), _("請在「設定」分頁填入 Bluefors API key。"))
                return
            try:
                self.temp_source = BlueforsClient(s["bf_host"], s["bf_port"], s["bf_key"],
                                                  cert_fingerprint=s.get("bf_fingerprint") or None,
                                                  warn_insecure=False)      # 下面自己用介面文字提醒
            except Exception as ex:
                messagebox.showerror(_("溫度"), f"{type(ex).__name__}: {ex}")
                return
            if not s.get("bf_fingerprint"):
                self._log(_("⚠ 未釘選 Bluefors 憑證指紋：API key 以未驗證的 TLS 送出，內網上的冒充者可能取得；"
                          "請到「設定」按「取得指紋」。"))
        self._connecting.add("temp")
        self._update_mode_lock()
        self.btn_temp.configure(state="disabled", text=_("連線中…"))
        self.temp_conn_lbl.configure(text=_("模擬溫度來源…") if sim else _("連線 {host}:{port} …").format(host=s['bf_host'], port=s['bf_port']), foreground="#616161")

        def work():
            try:
                self.temp_source.ping()
                self.q.put(("temp_ok", sim))
            except Exception as ex:
                self.q.put(("temp_fail", f"{type(ex).__name__}: {ex}"))

        threading.Thread(target=work, daemon=True).start()

    def _start_temp_monitor(self):
        """建立並啟動溫度監測與連鎖。兩者都建成功才指派給 self（失敗時保持 None 並 raise）。
        on_update 帶著監測物件本身：中斷後才送到的舊事件會被 _handle 丟掉，不會把畫面刷回「連鎖：OK」。"""
        s = self.settings
        mon = TempMonitor(self.temp_source, nodes=s["nodes"], interval_s=s["temp_interval_s"])
        il = TempInterlock(mon, s["t_pause"], s["t_resume"], s["max_sample_age_s"], s["max_read_gap_s"])
        mon.on_update = lambda snap, mon=mon: self.q.put(("temp", snap, mon))
        self.temp_monitor, self.temp_interlock = mon, il
        mon.start()

    def _disconnect_temp(self):
        if self.temp_monitor is not None:
            self.temp_monitor.stop()
        self.temp_monitor = None
        self.temp_interlock = None
        self.btn_temp.configure(text=_("🌡 連線溫度 (Bluefors)"), state="normal")
        self.temp_conn_lbl.configure(text=_("未連線"), foreground="#757575")
        self._set_indicator("t", "#9e9e9e")
        for key, (n, v) in self.stage_lbls.items():
            v.configure(text="--.--- K" if key in ("magnet", "t4k") else "--", foreground="#757575")
        self.temp_sub.configure(text=_("狀態：未連線"), foreground="#757575")
        self._log(_("溫度監測已停止。"))
        self._update_statusbar()
        self._update_mode_lock()

    def _fetch_fingerprint_clicked(self):
        """向 Control Software 取得目前憑證的 SHA-256 指紋（背景執行緒，不讓介面與 Esc 卡住），
        結果回到主執行緒由 _fingerprint_result 讓使用者確認後填入（trust on first use）。"""
        host = self.set_vars["bf_host"].get().strip()
        try:
            port = int(float(self.set_vars["bf_port"].get()))
        except ValueError as ex:
            messagebox.showerror(_("憑證指紋"), _("埠號無效：{ex}").format(ex=ex))
            return
        self._log(_("取得 {host}:{port} 的憑證指紋中…").format(host=host, port=port))

        def work():
            try:
                self.q.put(("fingerprint", host, port, fetch_server_fingerprint(host, port), None))
            except Exception as ex:
                self.q.put(("fingerprint", host, port, None, f"{type(ex).__name__}: {ex}"))
        threading.Thread(target=work, daemon=True, name="FetchFingerprint").start()

    def _fingerprint_result(self, host, port, fp, err):
        if err:
            messagebox.showerror(_("憑證指紋"), err)
            return
        cur = self.set_vars["bf_fingerprint"].get().strip()
        if cur:
            try:
                same = normalize_fingerprint(cur) == fp
            except ValueError:
                same = False
            if same:
                messagebox.showinfo(_("憑證指紋"), _("伺服器指紋與已儲存的相同：\n{fp}").format(fp=fp))
                return
            if not messagebox.askyesno(_("憑證指紋不符"),
                                       _("{host}:{port} 目前的憑證指紋\n{fp}\n與已儲存的\n{cur}\n不同。\n\n"
                                         "只有在你確定 Control Software 的憑證剛換過（例如重灌）時才該接受；"
                                         "否則可能有人在網路上冒充伺服器。要覆蓋嗎？").format(
                                           host=host, port=port, fp=fp, cur=cur)):
                return
        elif not messagebox.askyesno(_("憑證指紋"),
                                     _("{host}:{port} 的憑證 SHA-256 指紋：\n{fp}\n\n"
                                       "這是第一次取得（trust on first use）。請確認目前連的是實驗室內網、"
                                       "沒有可疑設備，再接受。之後指紋不符會拒絕連線、不送出 API key。要填入嗎？").format(
                                         host=host, port=port, fp=fp)):
            return
        self.set_vars["bf_fingerprint"].set(fp)
        self._log(_("Bluefors 憑證指紋已釘選：{fp}（記得「儲存設定」）").format(fp=fp))

    def _test_temp_connection(self):
        """在背景執行緒測試 Bluefors 連線並讀五層溫度（網路逾時最多數十秒，不能卡住介面與 Esc 緊急 PAUSE）。"""
        try:
            s = self._collect_settings()
        except Exception as ex:
            messagebox.showerror(_("測試"), f"{type(ex).__name__}: {ex}")
            return
        self._log(_("測試 Bluefors 連線 {host}:{port} …").format(host=s['bf_host'], port=s['bf_port']))

        def work():
            try:
                c = BlueforsClient(s["bf_host"], s["bf_port"], s["bf_key"],
                                   cert_fingerprint=s.get("bf_fingerprint") or None, warn_insecure=False)
                c.ping()
                lines = [_("連線成功。") if s.get("bf_fingerprint") else _("連線成功。（⚠ 未釘選憑證指紋）")]
                for key, node in s["nodes"].items():
                    try:
                        d = c.read(node)
                        lines.append(f"{_(STAGE_NODES[key][0])}: {d['temperature_k']:.4f} K  status={d['status']}  "
                                     f"age={d['sample_age_s']:.0f} s  valid={d['valid']}")
                        if key == "magnet" and d["temperature_k"] < T_MAGNET_MIN_K:
                            lines.append(_("  ⚠ 磁鐵溫度低於合理下限 {t_min:g} K：節點可能設成其他層，連鎖會判定不安全").format(
                                t_min=T_MAGNET_MIN_K))
                    except Exception as ex:
                        lines.append(f"{_(STAGE_NODES[key][0])}: ✗ {ex}")
                self.q.put(("info", _("測試"), "\n".join(lines)))
            except Exception as ex:
                self.q.put(("error", _("測試"), f"{type(ex).__name__}: {ex}"))
        threading.Thread(target=work, daemon=True, name="TempTest").start()

    # ---------- 430 錯誤 / QUENCH ----------
    def _read_errors_clicked(self):
        if self.mags is None:
            return
        mags = self.mags

        def work():
            out = []
            for k, m in mags.items():
                try:
                    errs = m.errors()
                    out.append(f"{k.upper()}: " + (_("無錯誤") if not errs else " | ".join(errs)))
                except Exception as ex:
                    out.append(_("{axis}: 讀取失敗 {ex!r}").format(axis=k.upper(), ex=ex))
            self.q.put(("log", _("430 錯誤緩衝區：{items}").format(items=_("；").join(out))))
            self.q.put(("info", _("430 錯誤緩衝區"), "\n".join(out)))
        threading.Thread(target=work, daemon=True).start()

    def _clear_quench_clicked(self):
        if self.mags is None:
            return
        quenched = [k for k, st in self.last_states.items() if st == QUENCH_STATE]
        if not quenched:
            messagebox.showinfo("QUENCH", _("目前沒有軸處於 QUENCH 狀態。"))
            return
        if not messagebox.askyesno(_("清除 QUENCH"),
                                   _("{axes} 軸處於 QUENCH。\n\n"
                                     "請先確認：磁鐵溫度已回到正常、失超原因已排除、液面/壓力正常。\n"
                                     "清除後 430 會進入 PAUSED 並維持當下電流（通常為 0）。\n\n確定送出 QUench 0？").format(
                                       axes=', '.join(k.upper() for k in quenched))):
            return
        mags = self.mags

        def work():
            for k in quenched:
                try:
                    mags[k].clear_quench()
                    self.q.put(("log", _("{axis} 軸已送 QUench 0（清除失超狀態）→ {state}").format(
                        axis=k.upper(), state=mags[k].state_name())))
                except Exception as ex:
                    self.q.put(("log", _("{axis} 軸清除 QUENCH 失敗：{ex!r}（面板 RESET QUENCH 可能被上鎖）").format(
                        axis=k.upper(), ex=ex)))
            self._quench_announced = False
        threading.Thread(target=work, daemon=True).start()

    def _set_quench_banner(self, on, axes=()):
        if on:
            self.quench_banner.configure(text=_("⚡ QUENCH：{axes} 軸").format(axes=', '.join(a.upper() for a in axes)))
            if not self.quench_banner.winfo_ismapped():
                self.quench_banner.pack(side="left", padx=12)
        else:
            if self.quench_banner.winfo_ismapped():
                self.quench_banner.pack_forget()

    # ---------- 背景監測（三軸狀態 + 溫度守護） ----------
    def _start_mag_monitor(self):
        mags = self.mags

        def loop():
            # 只服務「啟動時的那一組」mags：中斷再重連會啟動新的執行緒，舊的要自己結束，不然會有兩個監測在跑
            while self.mags is mags:
                if not self._op_running():
                    try:
                        states = {k: m.state() for k, m in mags.items()}
                        fields = {k: m.field() for k, m in mags.items()}
                        try:
                            self.last_targets = {k: m.target() for k, m in mags.items()}
                        except Exception:
                            pass
                        self.q.put(("status", states, fields, "idle"))
                        self._guard_check(mags, states)
                    except (ConnectionError, OSError) as ex:
                        if self.mags is mags:            # 不是被正常中斷，才回報連線中斷
                            self.q.put(("mags_lost", f"{type(ex).__name__}: {ex}"))
                        break
                    except Exception as ex:              # 其他錯誤不是斷線：記一次，繼續監測
                        msg = f"{type(ex).__name__}: {ex}"
                        if msg not in self._monitor_errors:
                            self._monitor_errors.add(msg)
                            self.q.put(("log", _("⚠ 背景監測發生錯誤（繼續監測）：{msg}").format(msg=msg)))
                time.sleep(self.POLL_IDLE_S)
        threading.Thread(target=loop, daemon=True, name="MagMonitor").start()

    def _guard_check(self, mags, states):
        """非本程式發出的 ramp（面板操作、MagnetDAQ）在超溫／讀不到溫度時也 PAUSE。只 PAUSE，不自動恢復。
        另外：任一軸 QUENCH 時，其餘仍在動的軸一律 PAUSE（不受「溫度守護」勾選影響）。"""
        moving = [k for k, st in states.items() if st in MOVING_STATES]
        if moving and any(st == QUENCH_STATE for st in states.values()):
            core._pause_all(mags)
            self.q.put(("log", _("⚡ 偵測到 QUENCH，{axes} 軸仍在動，已送 PAUSE").format(
                axes=','.join(k.upper() for k in moving))))
            return
        il = self.temp_interlock               # 只讀一次：使用者可能同時在主執行緒中斷溫度監測
        if not self._guard_on or il is None:
            return
        if not moving:
            self._guard_announced = False
            return
        ok = il.evaluate()
        if not ok:
            core._pause_all(mags)
            if not self._guard_announced:
                self._guard_announced = True
                self.q.put(("log", _("🛡 溫度守護：{reason}；偵測到 {axes} 軸在動，已送 PAUSE").format(
                    reason=il.reason, axes=','.join(k.upper() for k in moving))))

    # ---------- 操作：共用 ----------
    def _op_running(self):
        return self.op_thread is not None and self.op_thread.is_alive()

    def _require_ready(self, need_temp=True):
        if self.mags is None:
            messagebox.showwarning(_("磁鐵"), _("尚未連線磁鐵。"))
            return False
        if self._op_running():
            messagebox.showwarning(_("操作"), _("已有操作進行中。"))
            return False
        if self._temp_mode_mismatch():
            messagebox.showerror(_("溫度連鎖"), _("磁鐵是實機，溫度卻是模擬來源：連鎖讀的是假溫度。請全部中斷後用實機溫度重新連線。"))
            return False
        if need_temp:
            if self.temp_interlock is None:
                messagebox.showwarning(_("溫度連鎖"), _("尚未連線溫度監測，沒有連鎖不能 ramp。"))
                return False
            if not self.temp_interlock.evaluate():
                messagebox.showwarning(_("溫度連鎖"), _("目前不允許 ramp：\n{reason}").format(reason=self.temp_interlock.reason))
                return False
        return True

    def _start_op(self, kind, fn, label):
        self.op_kind = kind
        self.stop_event.clear()
        self.pause_event.clear()
        self._zero_on_stop = True
        self._op_mags = self.mags
        self.op_lbl.configure(text=label)
        self._set_op_buttons(True)
        self.op_thread = threading.Thread(target=self._op_wrapper, args=(fn, self.mags), daemon=True, name=f"op-{kind}")
        self.op_thread.start()

    def _op_wrapper(self, fn, op_mags=None):
        try:
            fn()
        except Exception as ex:
            mags = op_mags or {}                 # 這個操作自己的 mags：self.mags 可能已被斷線處理清成 None
            try:
                failed = core._pause_all(mags)
            except Exception:
                failed = list(mags)
            held = (_("三軸已 PAUSE（磁場保持）") if not failed else
                    _("⚠ {axes} 軸 PAUSE 失敗！請立刻按該台 430 面板的 RAMP/PAUSE").format(axes=','.join(failed).upper()))
            self.q.put(("log", _("❌ 操作例外：{error} —— {held}").format(error=f"{type(ex).__name__}: {ex}", held=held)))
            self.q.put(("log", traceback.format_exc().strip().splitlines()[-1]))
        finally:
            self.q.put(("op_done", threading.current_thread()))

    def _make_interlock(self):
        # 傳 getter 而不是物件：溫度監測若在操作中斷線再重連，進行中的操作會接到新的連鎖；
        # 溫度監測是 None、或實機磁鐵配上模擬溫度時，CombinedInterlock 一律回「不安全」。
        self._op_interlock = CombinedInterlock(
            lambda: None if self._temp_mode_mismatch() else self.temp_interlock, self.pause_event)
        return self._op_interlock

    def _watchdog_s(self, prev, tgt, presets):
        """看門狗秒數：用實際會用的共同斜率（430 預載、config、使用者上限取最小）估時間 ×3 + 60 s。"""
        return core.leg_timeout_s(prev, tgt, presets)

    def _run_hook_watched(self, mags, i, tgt, act):
        """（操作執行緒）呼叫量測 hook，同時用另一條執行緒每 0.5 s 監看三軸（外部 RAMP、QUENCH、磁場離開測量點）。
        監看發現問題會立刻 PAUSE 三軸；hook 結束後再把問題丟出來，讓掃描中止。hook 自己的例外只記錄、掃描繼續。"""
        done = threading.Event()
        problem = []

        def watch():
            while not done.wait(0.5):
                try:
                    self._dwell_watch(mags, act)
                except Exception as ex:          # _dwell_watch 已經 PAUSE 三軸
                    problem.append(ex)
                    return
        w = threading.Thread(target=watch, daemon=True, name="HookWatch")
        w.start()
        try:
            self.measure_hook(i, tgt, act, self)
        except Exception as ex:
            self.q.put(("log", _("measure_hook 例外（掃描繼續）：{ex!r}").format(ex=ex)))
        finally:
            done.set()
            w.join(10)
        if problem:
            raise problem[0]

    def _pause_all_async(self, ok_msg):
        """（主執行緒呼叫）在背景執行緒對三軸送 PAUSE，回報哪一軸失敗。"""
        mags = self.mags

        def work():
            failed = core._pause_all(mags)
            self.q.put(("log", ok_msg if not failed else
                        _("⛔ {axes} 軸 PAUSE 失敗！請立刻按該台 430 面板的 RAMP/PAUSE").format(axes=','.join(failed).upper())))
        threading.Thread(target=work, daemon=True, name="PauseAll").start()

    def _dwell_watch(self, mags, expected=None):
        """（操作執行緒）停留／量測期間三軸應該靜止：更新狀態顯示；有軸在動（外部 RAMP、外部降場）、QUENCH、
        或磁場已離開測量點（外部改動在兩次檢查之間就做完了）→ PAUSE 並中止，避免量測記到錯誤的磁場。"""
        states = {k: m.state() for k, m in mags.items()}
        fields = {k: m.field() for k, m in mags.items()}
        self._on_poll(states, fields)
        if any(st == QUENCH_STATE for st in states.values()):
            core._pause_all(mags)
            raise RuntimeError(_("停留中偵測到 QUENCH：{states}").format(states=states))
        moving = [k for k, st in states.items() if st in MOVING_STATES or st == core.EXT_RAMPDOWN_STATE]
        if moving:
            core._pause_all(mags)
            raise core.ExternalMotionError(_("停留中 {axes} 軸在動（面板、MagnetDAQ 或其他程式送了 RAMP），"
                                             "三軸已 PAUSE、掃描中止").format(axes=','.join(moving).upper()))
        if expected is not None:
            off = [_("{axis} {actual:+.4f}（應為 {expected:+.4f}）").format(axis=k.upper(), actual=fields[k], expected=e) for k, e in zip("xyz", expected)
                   if abs(fields[k] - e) > core.ARRIVE_TOL_T]
            if off:
                core._pause_all(mags)
                raise core.ExternalMotionError(_("停留中磁場離開了測量點：{items} T；可能有人從面板或其他程式改動，"
                                                 "三軸已 PAUSE、掃描中止").format(items=_("、").join(off)))

    def _on_poll(self, states, fields):
        self.q.put(("status", states, fields, "op"))

    def _read_fields(self):
        return tuple(self.mags[k].field() for k in "xyz")

    def _handle_stop(self):
        """ramp_vector 因 stop_event 回傳 False 之後：依 _zero_on_stop 決定歸零或保持。"""
        # 先 clear 再讀旗標：若 Esc（先設 _zero_on_stop=False 再 set stop_event）剛好插在中間，
        # 不是讀到 False 走「保持」，就是 stop_event 仍為 set 讓歸零迴圈第一圈就 PAUSE，兩種都不會吞掉 Esc。
        self.stop_event.clear()
        # 使用者暫停要在這裡（操作執行緒、ramp_vector 已返回之後）才清掉：若在按「停止」的瞬間就清，
        # 操作執行緒可能在看到 stop_event 之前先看到「暫停已解除」而送出 RAMP。
        self.pause_event.clear()
        if self._zero_on_stop:
            self.q.put(("log", _("使用者停止：三軸歸零中…")))
            self._zero_with_interlock()
        else:
            self._interrupted_kind = "goto"
            self.q.put(("log", _("緊急 PAUSE：三軸保持目前磁場。")))

    def _zero_with_interlock(self):
        self._zeroing = True                 # 「⏹ 停止並歸零」在歸零中按下時不要中斷歸零
        try:
            return self._zero_body()
        finally:
            self._zeroing = False

    def _zero_body(self):
        """三軸歸零（core.zero_all）：送 ZERO 前與途中都受溫度連鎖／使用者暫停保護，斜率不超過使用者上限，
        有看門狗。stop_event 或外部 PAUSE → 三軸 PAUSE 並回傳 False；之後按「繼續」會接著歸零。"""
        mags = self.mags
        interlock = self._make_interlock()
        presets = verify_config(mags, warn=lambda m: self.q.put(("log", "⚠ " + m)))
        self.last_targets = {"x": 0.0, "y": 0.0, "z": 0.0}
        self._interrupted_kind = "zero"
        self.q.put(("op_label", _("歸零中…")))
        here = self._read_fields()
        ok = core.zero_all(mags, poll=0.5, stop_event=self.stop_event, interlock=interlock, presets=presets,
                           timeout_s=core.zero_timeout_s(here, presets), log=lambda m: self.q.put(("log", m)),
                           on_poll=self._on_poll)
        if ok:
            self._interrupted_kind = None
            self.q.put(("log", _("✅ 三軸 AT ZERO")))
        return ok

    # ---------- 操作：手動前往 ----------
    def _manual_target(self):
        vals = [float(v.get()) for v in self.man_vars]
        if self.man_mode.get() == "sph":
            return tuple(sph2cart(*vals))
        return tuple(vals)

    def _man_mode_changed(self):
        try:
            cur = self._manual_target_from_other_mode()
        except Exception:
            cur = None
        if self.man_mode.get() == "sph":
            labels = ("B (T)", "θ (°)", "φ (°)")
        else:
            labels = ("Bx (T)", "By (T)", "Bz (T)")
        for l, t in zip(self.man_labels, labels):
            l.configure(text=t)
        if cur is not None:
            for v, x in zip(self.man_vars, cur):
                v.set(f"{x:.4g}")
        self._check_manual_target()

    def _manual_target_from_other_mode(self):
        vals = [float(v.get()) for v in self.man_vars]
        if self.man_mode.get() == "sph":          # 剛切成球座標：目前欄位是直角
            return cart2sph(*vals)
        return sph2cart(*vals)                     # 剛切成直角：目前欄位是球

    def _check_manual_target(self):
        try:
            tgt = self._manual_target()
            check_vector(*tgt)
            here = tuple(self.last_fields[k] for k in "xyz")
            legs = plan_transition(here, tgt)
            t = sum(step_time_s(a, b) for a, b in zip([here] + legs[:-1], legs))
            msg = _("目標 ({x:+.3f}, {y:+.3f}, {z:+.3f}) T，|B|={b:.3f} T，預估 {eta}").format(
                x=tgt[0], y=tgt[1], z=tgt[2], b=math.sqrt(sum(c*c for c in tgt)), eta=fmt_time(t))
            if len(legs) > 1:
                msg += _("，經 {n} 個中繼點").format(n=len(legs)-1)
            self.man_check.configure(text=msg, foreground="#2e7d32")
            self._manual_ok = True
        except Exception as ex:
            self.man_check.configure(text=str(ex)[:120], foreground="#b00020")
            self._manual_ok = False
        self.btn_goto.configure(state="normal" if (self._manual_ok and self.mags is not None and not self._op_running()) else "disabled")

    def _goto_clicked(self):
        if not self._require_ready():
            return
        try:
            tgt = self._manual_target()
            check_vector(*tgt)
        except Exception as ex:
            messagebox.showerror(_("目標"), str(ex))
            return
        if not self.sim and not messagebox.askyesno(_("確認"), _("實機：三軸前往 ({x:+.4f}, {y:+.4f}, {z:+.4f}) T？").format(x=tgt[0], y=tgt[1], z=tgt[2])):
            return
        self._log(_("前往 ({x:+.4f}, {y:+.4f}, {z:+.4f}) T").format(x=tgt[0], y=tgt[1], z=tgt[2]))
        self._interrupted_kind = None
        self._start_op("goto", lambda: self._op_goto(tgt), _("手動前往中…"))

    def _op_goto(self, tgt):
        """（操作執行緒）規劃路徑 → 逐段 ramp_vector。"""
        mags = self.mags
        interlock = self._make_interlock()
        presets = verify_config(mags, warn=lambda m: self.q.put(("log", "⚠ " + m)))
        prev = self._read_fields()
        legs = plan_transition(prev, tgt)
        if len(legs) > 1:
            self.q.put(("log", _("需經中繼點：{points}").format(points=[tuple(round(v, 3) for v in q) for q in legs[:-1]])))
        for leg in legs:
            self.last_targets = dict(zip("xyz", leg))
            tmo = self._watchdog_s(prev, leg, presets)
            ok = ramp_vector(mags, *leg, interlock=interlock, stop_event=self.stop_event,
                             log=lambda m: self.q.put(("log", m)), on_poll=self._on_poll,
                             timeout_s=tmo, presets=presets)
            if not ok:
                self._handle_stop()
                return
            prev = self._read_fields()
        self.q.put(("log", _("✅ 到達 ({x:+.4f}, {y:+.4f}, {z:+.4f}) T").format(x=prev[0], y=prev[1], z=prev[2])))

    # ---------- 操作：暫停 / 繼續 / 歸零 / 停止 / 緊急 ----------
    def _pause_clicked(self):
        if self.mags is None:
            return
        if self._op_running():
            self.pause_event.set()
            self._log(_("使用者暫停：三軸將在下一次輪詢 PAUSE（磁場保持）"))
        else:
            self._pause_all_async(_("已送 PAUSE 給三軸"))

    def _resume_clicked(self):
        if self.mags is None:
            return
        if self._op_running():
            self.pause_event.clear()
            self._log(_("使用者解除暫停"))
            return
        # 沒有操作在跑（例如緊急 PAUSE 之後）：不能直接對三軸送 RAMP——ramp_vector 結束時已把斜率
        # 恢復成預載值，三軸會各走各的（先到先停），軌跡不再是直線弦，可能繞出允許區域。
        # 改成：讀回三台 430 目前的目標，當成一次正常的「前往」（重新規劃路徑、同步斜率、受連鎖保護）。
        if not self._require_ready():
            return
        if self._interrupted_kind == "zero":
            # 上次是歸零被中斷：ZERO 不會改 430 的目標設定（rev14 p.149），若照目標「繼續」會把磁場拉回原本的值
            if not self.sim and not messagebox.askyesno(_("確認"), _("上次歸零被中斷。繼續把三軸歸零？")):
                return
            self._log(_("繼續歸零…"))
            self._start_op("zero", self._zero_with_interlock, _("歸零中…"))
            return
        mags = self.mags
        self._log(_("讀取 430 目前的目標…"))

        def work():                           # 讀儀器放背景：連線卡住時不能讓介面與 Esc 跟著卡住
            try:
                tgt = tuple(mags[k].target() for k in "xyz")
                check_vector(*tgt)
                self.q.put(("resume_target", mags, tgt, None))
            except Exception as ex:
                self.q.put(("resume_target", mags, None, f"{type(ex).__name__}: {ex}"))
        threading.Thread(target=work, daemon=True, name="ResumeTarget").start()

    def _resume_to_target(self, mags, tgt, err):
        """（主執行緒）讀回 430 的目標後，確認並開始「繼續前往」。"""
        if err:
            messagebox.showerror(_("繼續"), _("無法以 430 目前的目標繼續：{err}").format(err=err))
            return
        if mags is not self.mags or not self._require_ready():
            return
        if not self.sim and not messagebox.askyesno(_("確認"), _("三軸繼續前往 430 目前的目標 ({x:+.4f}, {y:+.4f}, {z:+.4f}) T？").format(x=tgt[0], y=tgt[1], z=tgt[2])):
            return
        self._log(_("繼續：前往 430 目前目標 ({x:+.4f}, {y:+.4f}, {z:+.4f}) T").format(x=tgt[0], y=tgt[1], z=tgt[2]))
        self._start_op("goto", lambda: self._op_goto(tgt), _("繼續前往中…"))

    def _zero_clicked(self):
        if not self._require_ready():
            return
        if not self.sim and not messagebox.askyesno(_("確認"), _("三軸歸零？")):
            return
        self._log(_("三軸歸零…"))
        self._start_op("zero", self._zero_with_interlock, _("歸零中…"))

    def _stop_clicked(self):
        if self.mags is None:
            return
        if self._op_running():
            if self._zeroing:
                self._log(_("⏹ 已在歸零中，不會中斷。要讓磁場保持在目前位置請按 Esc（緊急 PAUSE）。"))
                return
            self._zero_on_stop = True
            self.stop_event.set()            # pause_event 由操作執行緒在 _handle_stop 裡清（見該處說明）
            self._log(_("⏹ 停止請求：三軸 PAUSE → 歸零"))
        else:
            self._zero_clicked()

    def _emergency_pause(self):
        if self.mags is None:
            return
        self._zero_on_stop = False
        self.stop_event.set()
        self._pause_all_async(_("⛔ 緊急 PAUSE：三軸已 PAUSE，磁場保持"))

    # ---------- 操作：旋轉掃描 ----------
    def _sweep_params(self):
        s = tuple(v.get() for v in self.sv)
        e = tuple(v.get() for v in self.ev)
        n = int(self.v_steps.get())
        dwell = float(self.v_dwell.get())
        return s, e, n, dwell, self.v_mode.get()

    def _make_path(self):
        s, e, n, dwell, mode = self._sweep_params()
        gen = great_circle_path if mode == "gc" else spherical_path
        return gen(s, e, n)

    def _schedule_preview(self, *_args):
        if self._preview_after is not None:
            try:
                self.after_cancel(self._preview_after)
            except Exception:
                pass
        self._preview_after = self.after(300, self._update_preview)

    def _update_preview(self):
        self._preview_after = None
        try:
            s, e, n, dwell, mode = self._sweep_params()
            path = self._make_path()
        except Exception as ex:
            self.est_lbl.configure(text=_("參數錯誤：{ex}").format(ex=ex), foreground="#b00020")
            return
        here = tuple(self.last_fields[k] for k in "xyz")
        self._last_preview_pos = here
        bad, err, legs = False, "", []
        try:
            legs = expand_path(here, path)
        except ValueError as ex:
            bad, err = True, str(ex)
        if bad:
            title = _("路徑不可行（{envelope}）\n{error}").format(envelope=ENVELOPE, error=err[:70])
            self.est_lbl.configure(text=_("路徑超出允許區域"), foreground="#b00020")
            leg_pts = None
        else:
            prev, total = here, 0.0
            for q, is_pt in legs:
                total += step_time_s(prev, q) + (dwell if is_pt else 0.0)
                prev = q
            n_wp = sum(1 for _q, p in legs if not p)
            title = (_("{n} 個測量點 + {n_wp} 個中繼點，預估 {eta} @ {rate:g} T/min") if n_wp else
                     _("{n} 個測量點，預估 {eta} @ {rate:g} T/min")).format(
                         n=n, n_wp=n_wp, eta=fmt_time(total), rate=core.USER_RATE_CAP)
            self.est_lbl.configure(text=_("預估 {eta}").format(eta=fmt_time(total)), foreground="#2e7d32")
            leg_pts = [q for q, _p in legs] if n_wp else None
        draw_scene(self.prev_ax, path=path, start=sph2cart(*s), end=sph2cart(*e), legs=leg_pts, bad=bad,
                   current=here if any(abs(c) > 1e-6 for c in here) else None, title=title)
        self.prev_canvas.draw_idle()
        self._preview_ok = not bad
        self._set_op_buttons(self._op_running())

    def _sweep_clicked(self):
        if not self._require_ready():
            return
        if not getattr(self, "_preview_ok", False):
            messagebox.showwarning(_("掃描"), _("預覽顯示路徑超出允許區域，請先修正參數。"))
            return
        try:
            s, e, n, dwell, mode = self._sweep_params()
            path = self._make_path()
        except Exception as ex:
            messagebox.showerror(_("掃描"), str(ex))
            return
        if not self.sim and not messagebox.askyesno(
                _("確認"), _("實機掃描：{n} 點，起點 B={sb:g} T θ={st:g}° φ={sp:g}° → 終點 B={eb:g} T θ={et:g}° φ={ep:g}°\n"
                          "{estimate}。開始？").format(n=n, sb=s[0], st=s[1], sp=s[2], eb=e[0], et=e[1], ep=e[2],
                                                    estimate=self.est_lbl.cget('text'))):
            return
        self.sweep_path, self.sweep_trace = list(path), []
        # 預估總時間（給剩餘時間用）
        try:
            here = tuple(self.last_fields[k] for k in "xyz")
            prev, total = here, 0.0
            for q, is_pt in expand_path(here, path):
                total += step_time_s(prev, q) + (dwell if is_pt else 0.0)
                prev = q
        except Exception:
            total = 0.0
        self._sweep_est_total, self._sweep_est_done = total, 0.0
        self._sweep_t0 = self._sweep_seg_t0 = time.time()
        self.settings["sweep"] = {"start": list(s), "end": list(e), "steps": n, "dwell": dwell, "mode": mode}
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        csv_name = os.path.join(self.data_dir(), f"sweep_{stamp}.csv")
        gif_name = os.path.join(self.data_dir(), f"sweep_{stamp}.gif") if self.v_gif.get() else None
        self.progress.configure(maximum=n, value=0)
        self._interrupted_kind = None
        self._log(_("🚀 開始掃描：{n} 點，{kind}，{mode}，停留 {dwell} s，紀錄 {file}").format(
            n=n, kind=_("模擬") if self.sim else _("實機"), mode=mode, dwell=dwell, file=os.path.basename(csv_name)))
        self._start_op("sweep", lambda: self._op_sweep(path, dwell, csv_name, gif_name), _("掃描中 {i}/{n}").format(i=0, n=n))

    def _op_sweep(self, path, dwell, csv_name, gif_name):
        mags = self.mags
        n = len(path)
        interlock = self._make_interlock()
        frames = []
        agg_fig = Figure(figsize=(5.2, 5.2), dpi=90)
        FigureCanvasAgg(agg_fig)
        agg_ax = agg_fig.add_subplot(111, projection="3d")

        with open(csv_name, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["i", "time", "tgt_x", "tgt_y", "tgt_z", "act_x", "act_y", "act_z", "B_mag", "temp_K"])

            def on_step(i, tgt, act):
                self.sweep_trace.append(act)
                # 紀錄與畫圖出錯（磁碟滿、字型問題…）只記 log，不讓掃描中途 PAUSE
                try:
                    writer.writerow([i, datetime.now().isoformat(timespec="seconds"), *[f"{v:.6f}" for v in tgt],
                                     *[f"{v:.6f}" for v in act], f"{math.sqrt(sum(a*a for a in act)):.6f}",
                                     interlock.last if interlock.last is not None else ""])
                    f.flush()
                except Exception as ex:
                    self.q.put(("log", _("CSV 寫入失敗（掃描繼續）：{ex!r}").format(ex=ex)))
                self.q.put(("progress", i + 1, n))
                self.q.put(("log", _("📍 [{i}/{n}] 到達 ({x:+.4f}, {y:+.4f}, {z:+.4f}) T").format(
                    i=i+1, n=n, x=act[0], y=act[1], z=act[2])))
                self.q.put(("live", list(path), list(self.sweep_trace), act, _("測量點 {i}/{n}").format(i=i+1, n=n)))
                if gif_name:
                    try:
                        draw_scene(agg_ax, path=path, trace=self.sweep_trace, current=act, title=_("測量點 {i}/{n}").format(i=i+1, n=n))
                        buf = io.BytesIO()
                        agg_fig.savefig(buf, format="png")
                        frames.append(buf.getvalue())
                    except Exception as ex:
                        self.q.put(("log", _("GIF 畫格失敗（掃描繼續）：{ex!r}").format(ex=ex)))
                # 停留期間繼續看三軸（狀態顯示、外部 RAMP、QUENCH）：操作進行中背景監測不會輪詢
                t_end = time.monotonic() + dwell
                while not self.stop_event.is_set():
                    left = t_end - time.monotonic()
                    if left <= 0:
                        break
                    self._dwell_watch(mags, act)
                    time.sleep(min(0.5, left))
                if not self.stop_event.is_set():
                    self._dwell_watch(mags, act)         # 量測前最後確認一次：磁場還在測量點上
                if self.measure_hook is not None and not self.stop_event.is_set():
                    self._run_hook_watched(mags, i, tgt, act)

            def on_poll(states, fields):
                self._on_poll(states, fields)
                now = time.time()
                if now - self._last_live_draw > self.LIVE_REDRAW_S:
                    self._last_live_draw = now
                    i = len(self.sweep_trace)
                    self.q.put(("live", list(path), list(self.sweep_trace), tuple(fields[k] for k in "xyz"),
                                _("前往測量點 {i}/{n}").format(i=min(i+1, n), n=n)))

            presets = verify_config(mags, warn=lambda m: self.q.put(("log", "⚠ " + m)))
            prev = self._read_fields()
            completed = True
            for i, tgt in enumerate(path):
                self.q.put(("op_label", _("掃描中 {i}/{n}").format(i=i+1, n=n)))
                legs = plan_transition(prev, tgt)
                self._sweep_seg_t0 = time.time()
                try:
                    seg_est = sum(step_time_s(a, b) for a, b in zip([prev] + legs[:-1], legs)) + dwell
                except Exception:
                    seg_est = 0.0
                if len(legs) > 1:
                    self.q.put(("log", _("第 {i} 點需經中繼點：{points}").format(
                        i=i+1, points=[tuple(round(v, 3) for v in q) for q in legs[:-1]])))
                stopped = False
                for leg in legs:
                    self.last_targets = dict(zip("xyz", leg))
                    tmo = self._watchdog_s(prev, leg, presets)
                    ok = ramp_vector(mags, *leg, interlock=interlock, stop_event=self.stop_event,
                                     log=lambda m: self.q.put(("log", m)), on_poll=on_poll,
                                     timeout_s=tmo, presets=presets)
                    if not ok:
                        stopped = True
                        break
                    prev = self._read_fields()
                if stopped:
                    completed = False
                    break
                on_step(i, tgt, prev)
                self._sweep_est_done += seg_est
                if self.stop_event.is_set():
                    completed = False
                    break
            if completed:
                self.q.put(("log", _("✅ 掃描完成，磁場保持在最後一點（要歸零請按「停止並歸零」或「歸零」）")))
            else:
                self._handle_stop()

        if frames and len(frames) > 1 and gif_name:
            try:
                from PIL import Image
                ims = [Image.open(io.BytesIO(b)).convert("P", palette=Image.ADAPTIVE) for b in frames]
                ims[0].save(gif_name, save_all=True, append_images=ims[1:], duration=500, loop=0)
                self.q.put(("log", _("🎬 動畫已存：{file}（{frames} 格）").format(file=os.path.basename(gif_name), frames=len(frames))))
            except Exception as ex:
                self.q.put(("log", _("GIF 存檔失敗：{ex!r}").format(ex=ex)))

    # ---------- 事件處理（主執行緒） ----------
    def _drain(self):
        """事件幫浦（主執行緒）。單一事件處理失敗只記錄，下一輪一定會排程——否則畫面、QUENCH 橫幅、
        操作結束通知都會永久停住。"""
        try:
            for _i in range(200):
                try:
                    ev = self.q.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._handle(ev)
                except Exception as ex:
                    try:
                        self._log(_("❌ 介面事件處理失敗（{kind}）：{error}").format(
                            kind=ev[0] if ev else '?', error=f"{type(ex).__name__}: {ex}"))
                    except Exception:
                        traceback.print_exc()
        finally:
            self.after(150, self._drain)

    def _later(self, fn, *args):
        """對話框延到事件幫浦之外再開：在 _handle 裡直接開 modal 對話框會讓整個事件佇列停住。"""
        self.after_idle(lambda: fn(*args))

    def _handle(self, ev):
        kind = ev[0]
        if kind == "log":
            self._log(ev[1])
        elif kind == "status":
            _kind, states, fields, src = ev
            self._update_status(states, fields)
        elif kind == "temp":
            if len(ev) > 2 and ev[2] is not self.temp_monitor:
                return                            # 已中斷（或換掉）的監測送來的舊事件
            self._update_temp(ev[1])
        elif kind == "live":
            _kind, path, trace, current, title = ev
            draw_scene(self.live_ax, path=path, trace=trace, current=current, title=title)
            self.live_canvas.draw_idle()
        elif kind == "progress":
            self.progress.configure(value=ev[1])
        elif kind == "op_label":
            self.op_lbl.configure(text=ev[1])
        elif kind == "op_done":
            if len(ev) > 1 and ev[1] is not self.op_thread:
                return                               # 上一個操作遲到的結束通知：新的操作已經在跑
            if self.op_kind == "sweep" and self._sweep_t0 is not None:
                self._log(_("掃描結束，實際用時 {elapsed}").format(elapsed=fmt_time(time.time() - self._sweep_t0)))
            self.op_kind = None
            self._sweep_t0 = None
            self.op_lbl.configure(text=_("閒置"))
            self.eta_lbl.configure(text="")
            self.interlock_lbl.configure(text="")
            self._last_interlock_reason = ""
            self._op_mags = None
            self._set_op_buttons(False)
            self._schedule_preview()
            if self._mags_lost_pending is not None and self.mags is not None:
                why, self._mags_lost_pending = self._mags_lost_pending, None
                self._disconnect_magnet()
                self.mag_conn_lbl.configure(text=_("連線中斷：{why}").format(why=why[:80]), foreground="#b00020")
        elif kind == "info":
            self._later(messagebox.showinfo, ev[1], ev[2])
        elif kind == "error":
            self._later(messagebox.showerror, ev[1], ev[2])
        elif kind == "fingerprint":
            self._later(self._fingerprint_result, *ev[1:])
        elif kind == "resume_target":
            self._later(self._resume_to_target, *ev[1:])
        elif kind == "mags_ok":
            _kind, mags, sim, info = ev
            self._connecting.discard("mag")
            if not sim and isinstance(self.temp_source, SimTemperatureSource) and self.temp_monitor is not None:
                for m in mags.values():
                    try:
                        m.close()
                    except Exception:
                        pass
                self._log(_("❌ 實機磁鐵不能搭配模擬溫度來源：已關閉剛建立的磁鐵連線。請全部中斷，用實機溫度重新連線。"))
                self.btn_mag.configure(text=_("🔌 連線磁鐵 (X/Y/Z)"), state="normal")
                self.mag_conn_lbl.configure(text=_("拒絕：溫度是模擬來源"), foreground="#b00020")
                self._update_mode_lock()
                return
            self.mags, self.sim = mags, sim
            self._interrupted_kind = None
            self._mags_lost_pending = None
            for line in info:
                self._log(line)
            self._log(_("✅ 三台 430 的名稱、序號、單位、coil constant、電流上限、斜率段已核對") if not sim else _("✅ 模擬磁鐵就緒"))
            self.btn_mag.configure(text=_("⏏ 中斷磁鐵"), state="normal")
            self.mag_conn_lbl.configure(text=(_("模擬磁鐵 ×3 已就緒") if sim else
                                              _("已連線（{names}）").format(names=', '.join(m.name for m in mags.values()))), foreground="#2e7d32")
            self.btn_errs.configure(state="normal")
            self.btn_quench.configure(state="normal")
            self._start_mag_monitor()
            self._update_statusbar()
            self._update_mode_lock()
            self._set_op_buttons(False)
        elif kind == "mags_fail":
            self._connecting.discard("mag")
            self._log(_("❌ 磁鐵連線失敗：{error}").format(error=ev[1]))
            self.btn_mag.configure(text=_("🔌 連線磁鐵 (X/Y/Z)"), state="normal")
            self.mag_conn_lbl.configure(text=_("連線失敗：{error}").format(error=ev[1][:80]), foreground="#b00020")
            self._update_mode_lock()
            self._later(messagebox.showerror, _("磁鐵連線失敗"), ev[1])
        elif kind == "mags_lost":
            self._log(_("❌ 磁鐵連線中斷：{error}").format(error=ev[1]))
            if self._op_running():
                # 操作執行緒還握著這組 mags：先讓它自己失敗並 PAUSE，操作結束（op_done）再中斷連線
                self._mags_lost_pending = ev[1]
                return
            self._disconnect_magnet()
            self.mag_conn_lbl.configure(text=_("連線中斷：{why}").format(why=ev[1][:80]), foreground="#b00020")
        elif kind == "temp_ok":
            self._connecting.discard("temp")
            if ev[1] and self.mags is not None and not self.sim:
                self._log(_("❌ 實機磁鐵不能搭配模擬溫度來源，未啟動溫度監測。"))
                self.btn_temp.configure(text=_("🌡 連線溫度 (Bluefors)"), state="normal")
                self._update_mode_lock()
                return
            try:
                self._start_temp_monitor()
            except Exception as ex:
                self.temp_monitor = self.temp_interlock = None
                self._log(_("❌ 溫度監測無法啟動：{error}").format(error=f"{type(ex).__name__}: {ex}"))
                self.btn_temp.configure(text=_("🌡 連線溫度 (Bluefors)"), state="normal")
                self.temp_conn_lbl.configure(text=_("啟動失敗：{error}").format(error=str(ex)[:80]), foreground="#b00020")
                self._update_mode_lock()
                return
            self.btn_temp.configure(text=_("⏏ 停止溫度"), state="normal")
            self.temp_conn_lbl.configure(text=_("模擬溫度來源") if ev[1] else _("已連線 {host}:{port}").format(host=self.settings['bf_host'], port=self.settings['bf_port']),
                                         foreground="#2e7d32")
            self._log(_("✅ 溫度來源連線成功（模擬）") if ev[1] else
                      _("✅ 溫度來源連線成功（{host}:{port}）").format(host=self.settings['bf_host'],
                                                                   port=self.settings['bf_port']))
            self._update_statusbar()
            self._update_mode_lock()
        elif kind == "temp_fail":
            self._connecting.discard("temp")
            self.btn_temp.configure(text=_("🌡 連線溫度 (Bluefors)"), state="normal")
            self.temp_conn_lbl.configure(text=_("連線失敗：{error}").format(error=ev[1][:80]), foreground="#b00020")
            self._log(_("❌ 溫度連線失敗：{error}").format(error=ev[1]))
            self._update_mode_lock()
            self._later(messagebox.showerror, _("溫度連線失敗"), ev[1])

    def _update_status(self, states, fields):
        self.last_states, self.last_fields = dict(states), dict(fields)
        for k in "xyz":
            st = states.get(k)
            name = STATE_NAMES.get(st, "?")
            tgt = self.last_targets.get(k)
            self.tree.item(k, values=(k.upper(), f"{fields[k]:+.4f}", name, "--" if tgt is None else f"{tgt:+.4f}"))
            color = "#2e7d32" if st in DONE_STATES else ("#b00020" if st == QUENCH_STATE else ("#f9a825" if st in MOVING_STATES else "#1565c0"))
            self._set_indicator(k, color)
        b, th, ph = cart2sph(fields["x"], fields["y"], fields["z"])
        self.vec_lbl.configure(text=f"|B| = {b:.4f} T   θ = {th:6.1f}°   φ = {ph:6.1f}°")
        self.live_info.configure(text=f"Bx {fields['x']:+.4f}  By {fields['y']:+.4f}  Bz {fields['z']:+.4f} T   |B| {b:.4f} T   "
                                      f"{'  '.join(k.upper()+':'+STATE_NAMES.get(states[k], '?') for k in 'xyz')}")
        if self.op_kind is None:
            now = time.time()
            if now - self._last_live_draw > self.LIVE_REDRAW_S:
                self._last_live_draw = now
                draw_scene(self.live_ax, current=(fields["x"], fields["y"], fields["z"]), title=_("目前磁場"))
                self.live_canvas.draw_idle()
            here = (fields["x"], fields["y"], fields["z"])
            if self._last_preview_pos is None or max(abs(a - b_) for a, b_ in zip(here, self._last_preview_pos)) > 2e-3:
                self._schedule_preview()
        quenched = [k for k in "xyz" if states.get(k) == QUENCH_STATE]
        self._set_quench_banner(bool(quenched), quenched)
        if quenched and not self._quench_announced:
            self._quench_announced = True
            self.bell()
            self._log(_("⚡ QUENCH：{axes} 軸失超！其餘軸已 PAUSE。排除原因後可按「清除 QUENCH」。").format(
                axes=', '.join(k.upper() for k in quenched)))
        elif not quenched:
            self._quench_announced = False
        if self.op_kind is not None:
            r = getattr(getattr(self, "_op_interlock", None), "reason", "")
            self.interlock_lbl.configure(text=_("⏸ PAUSE 中：{reason}").format(reason=r) if r else "")
            if r and r != self._last_interlock_reason and _("使用者暫停") not in r:
                self.bell()                          # 連鎖觸發時響一聲
            self._last_interlock_reason = r
            self._update_eta()
        else:
            self._check_manual_target()

    @staticmethod
    def _fmt_temp(key, t):
        if t is None:
            return "--"
        if key == "mxc" or t < 0.5:
            return f"{t*1000:.1f} mK"
        return f"{t:.3f} K"

    def _update_temp(self, snap):
        d = snap["latest"]
        vals, errs = snap["values"], snap["errors"]
        # 其他層：有值就顯示，讀不到就顯示 ✗
        for key, (n, v) in self.stage_lbls.items():
            if key == "magnet":
                continue
            dv = vals.get(key)
            if dv is not None:
                stale = errs.get(key) is not None
                v.configure(text=self._fmt_temp(key, dv["temperature_k"]) + (_(" (舊)") if stale else ""),
                            foreground="#616161" if stale else "#212121")
            else:
                v.configure(text="✗", foreground="#b00020")
        if d is None:
            self.temp_big.configure(text="--.--- K", foreground="#b00020")
            self.temp_sub.configure(text=_("磁鐵溫度讀取失敗：{error}").format(error=snap['error']), foreground="#b00020")
            self._set_indicator("t", "#b00020")
        else:
            ok = self.temp_interlock.evaluate() if self.temp_interlock else False
            gap = (time.monotonic() - snap["last_ok_mono"]) if snap.get("last_ok_mono") is not None else 0.0
            age = d["sample_age_s"] + gap
            self.temp_big.configure(text=f"{d['temperature_k']:.3f} K",
                                    foreground="#2e7d32" if ok else "#b00020")
            if ok:
                sub = _("連鎖：OK ｜ {status} ｜ 資料年齡 {age:.0f} s ｜ 讀取成功 {n_ok} / 失敗 {n_fail}").format(
                    status=d['status'], age=age, n_ok=snap['n_ok'], n_fail=snap['n_fail'])
                col = "#2e7d32"
            else:
                sub = f"⚠ {self.temp_interlock.reason}"
                col = "#b00020"
            if snap["error"] and gap > 3 * self.settings["temp_interval_s"]:
                sub += _(" ｜ 最近錯誤：{error}").format(error=snap['error'][:60])
            self.temp_sub.configure(text=sub, foreground=col)
            self._set_indicator("t", "#2e7d32" if ok else "#b00020")
        self._redraw_chart()
        self._update_statusbar()

    def _redraw_chart(self, force=False):
        now = time.time()
        if not force and now - self._last_chart_draw < self.CHART_REDRAW_S:
            return
        self._last_chart_draw = now
        ax = self.chart_ax
        ax.cla()
        rng = {_("10 分鐘"): 600, _("30 分鐘"): 1800, _("1 小時"): 3600, _("全部"): None}[self.chart_range.get()]
        ys_all = []
        for key, color, style, lw in (("magnet", "#1565c0", "-", 1.4), ("t4k", "#6a1b9a", "--", 1.0)):
            hist = self.temp_monitor.history_copy(key) if self.temp_monitor else []
            if rng:
                hist = [(t, v) for t, v in hist if now - t <= rng]
            if hist:
                xs = [(t - now) / 60.0 for t, v in hist]
                ys = [v for t, v in hist]
                ys_all += ys
                ax.plot(xs, ys, color=color, linestyle=style, linewidth=lw, label=_(STAGE_NODES[key][0]))
        tp, tr = self.settings["t_pause"], self.settings["t_resume"]
        ax.axhline(tp, color="#b00020", linestyle="--", linewidth=1, label=_("暫停 {t:g} K").format(t=tp))
        ax.axhline(tr, color="#2e7d32", linestyle="--", linewidth=1, label=_("恢復 {t:g} K").format(t=tr))
        ax.set_xlabel(_("時間（分鐘，0 = 現在）"))
        ax.set_ylabel(_("溫度 (K)"))
        ax.grid(alpha=0.3)
        ax.legend(loc="upper left", fontsize=8)
        if ys_all:
            lo = min(min(ys_all), tr) - 0.1
            hi = max(max(ys_all), tp) + 0.1
            ax.set_ylim(lo, hi)
        self.chart_canvas.draw_idle()

    # ---------- 預估剩餘時間 / 連續紀錄 ----------
    def _update_eta(self):
        if self.op_kind != "sweep" or self._sweep_t0 is None:
            self.eta_lbl.configure(text="")
            return
        elapsed = time.time() - self._sweep_t0
        remain = max(0.0, self._sweep_est_total - self._sweep_est_done_now())
        self.eta_lbl.configure(text=_("已用 {elapsed} ｜ 預估剩餘 {remain}").format(elapsed=fmt_time(elapsed), remain=fmt_time(remain)))

    def _sweep_est_done_now(self):
        # 已完成的點所佔的預估時間 + 目前這段已經過的時間（粗估）
        return min(self._sweep_est_total, self._sweep_est_done + max(0.0, time.time() - self._sweep_seg_t0))

    def _contlog_toggled(self, silent=False):
        on = bool(self.contlog_var.get())
        if on:
            try:
                iv = max(1.0, float(self.v_contlog_s.get()))
            except ValueError:
                iv = 5.0
            self.v_contlog_s.set(f"{iv:g}")
            self.settings["cont_log_interval_s"] = iv
            self.contlog_lbl.configure(text=f"→ {self._contlog_path()}")
            if not silent:
                self._log(_("連續紀錄啟用，每 {iv:g} s 寫入 {file}").format(iv=iv, file=os.path.basename(self._contlog_path())))
        else:
            self.contlog_lbl.configure(text="")
            if not silent:
                self._log(_("連續紀錄停止。"))
        self.settings["cont_log"] = on

    def _contlog_path(self):
        return os.path.join(self.data_dir(), f"monitor_{datetime.now().strftime('%Y%m%d')}.csv")

    def _contlog_write(self):
        path = self._contlog_path()
        new = not os.path.exists(path)
        snap = self.temp_monitor.snapshot() if self.temp_monitor else None
        f = self.last_fields if self.mags is not None else {"x": "", "y": "", "z": ""}
        st = {k: STATE_NAMES.get(self.last_states.get(k), "") for k in "xyz"} if self.mags is not None else {k: "" for k in "xyz"}
        bmag = math.sqrt(sum(float(v) ** 2 for v in f.values())) if self.mags is not None else ""
        temps = {key: (snap["values"][key]["temperature_k"] if snap and snap["values"].get(key) else "") for key in STAGE_NODES}
        with open(path, "a", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(["time", "Bx_T", "By_T", "Bz_T", "B_T", "state_x", "state_y", "state_z"]
                           + [f"T_{key}_K" for key in STAGE_NODES] + ["op"])
            w.writerow([datetime.now().isoformat(timespec="seconds"), f["x"], f["y"], f["z"], bmag,
                        st["x"], st["y"], st["z"]] + [temps[key] for key in STAGE_NODES] + [self.op_kind or ""])

    # ---------- 小工具 ----------
    def _set_indicator(self, key, color):
        self.indicators[key].itemconfigure("dot", fill=color)

    def _set_op_buttons(self, running):
        ok_path = getattr(self, "_preview_ok", False)
        has = self.mags is not None
        self.btn_sweep.configure(state="normal" if (has and ok_path and not running) else "disabled")
        self.btn_goto.configure(state="normal" if (has and not running and getattr(self, "_manual_ok", False)) else "disabled")
        self.btn_zero.configure(state="normal" if (has and not running) else "disabled")
        self.btn_stop.configure(state="normal" if has else "disabled")
        self.btn_pause.configure(state="normal" if has else "disabled")
        self.btn_resume.configure(state="normal" if has else "disabled")

    def _update_statusbar(self):
        m = _("未連線") if self.mags is None else (_("模擬") if self.sim else _("實機（{src} → {hosts}:{port}）").format(src=self.settings['source_ip'], hosts='/'.join(v['ip'] for v in MAGNET_CONFIG.values()), port=self.settings['ami_port']))
        t = _("未連線") if self.temp_monitor is None else (_("模擬") if isinstance(self.temp_source, SimTemperatureSource) else f"{self.settings['bf_host']}:{self.settings['bf_port']}")
        c = core.current_limits()
        self.status_right.configure(text=_("磁鐵：{m} ｜ 溫度：{t} ｜ 上限 |B|≤{sphere:g} T, Z≤{zline:g} T, {rate:g} T/min").format(
            m=m, t=t, sphere=c['sphere'], zline=c['zline'], rate=c['rate']))

    def _log(self, msg):
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
        self.log_text.insert("end", line + "\n")
        self.log_text.see("end")
        self.status_left.configure(text=line[:140])
        try:
            with open(os.path.join(self.data_dir(), "magnet_app.log"), "a", encoding="utf-8") as f:
                f.write(datetime.now().strftime("%Y-%m-%d ") + line + "\n")
        except Exception:
            pass

    def _tick(self):
        # 模擬溫度欄位只在模擬模式顯示；溫度顯示在資料停更時變灰
        if self.sim_var.get():
            if not self.sim_temp_frame.winfo_ismapped():
                self.sim_temp_frame.pack(fill="x", pady=(6, 0))
        else:
            self.sim_temp_frame.pack_forget()
        if self.temp_monitor is not None:
            snap = self.temp_monitor.snapshot()
            gap = (time.monotonic() - snap["last_ok_mono"]) if snap.get("last_ok_mono") is not None else None
            if snap["latest"] is not None and gap is not None and gap > self.settings["max_read_gap_s"]:
                self.temp_big.configure(foreground="#b00020")
                self.temp_sub.configure(text=_("⚠ 溫度讀取中斷 {gap:.0f} s（{error}）").format(gap=gap, error=snap['error']), foreground="#b00020")
                self._set_indicator("t", "#b00020")
            if not self.temp_monitor.is_alive():
                self.temp_big.configure(foreground="#b00020")
                self.temp_sub.configure(text=_("⚠ 溫度監測執行緒已停止（連鎖判定不安全），請重新連線溫度"), foreground="#b00020")
                self._set_indicator("t", "#b00020")
        if self.op_kind == "sweep":
            self._update_eta()
        if self.contlog_var.get() and (self.mags is not None or self.temp_monitor is not None):
            try:
                iv = float(self.settings.get("cont_log_interval_s", 5.0))
            except (TypeError, ValueError):
                iv = 5.0
            if time.time() - self._last_cont_log >= iv:
                self._last_cont_log = time.time()
                try:
                    self._contlog_write()
                except Exception as ex:
                    self.contlog_var.set(False)
                    self._log(_("連續紀錄寫入失敗，已停止：{ex!r}").format(ex=ex))
        self.after(1000, self._tick)

    def _on_close(self):
        if self._op_running():
            if not messagebox.askyesno(_("關閉"), _("有操作進行中。關閉程式會送 PAUSE 給三軸並保持磁場，確定？")):
                return
            self._zero_on_stop = False
            self.stop_event.set()
            # 等操作執行緒自己看到 stop_event 並 PAUSE 後再關 socket；
            # 不然它可能在我們 PAUSE 之後才送出 RAMP（連鎖剛解除那一瞬間），程式關了磁鐵還在走。
            self.op_thread.join(timeout=8.0)
            try:
                core._pause_all(self.mags)
            except Exception:
                pass
        if self.temp_monitor is not None:
            self.temp_monitor.stop()
        mags, self.mags = self.mags, None
        if mags:
            for m in mags.values():
                try:
                    m.close()
                except Exception:
                    pass
        try:
            save_settings(self._collect_settings())
        except Exception:
            pass
        self.destroy()


if __name__ == "__main__":
    app = MagnetApp()
    app.mainloop()
