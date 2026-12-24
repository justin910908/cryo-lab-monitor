"""
三軸向量掃場的硬體層（搭配 ami430_control.AMI430）。
notebook 裡的 set_and_ramp_with_temp 就是這裡的 ramp_vector。

限制值的來源：
  MAGNET_CONFIG — 每軸的 IP、名稱、序號、coil constant、電流上限、場上限、斜率上限（單一來源）。
                  每台設備不同，所以不寫在程式裡：從本機的 magnet_config.json 載入（見 magnet_config.py，
                  範例檔 magnet_config.example.json）。沒有合法的設定檔時只能用模擬器：
                  本模組的 verify_config / ramp_vector / zero_all / run_sweep 與 GUI 的實機連線
                  都會拒絕實機（require_hardware_config()）。
                  底層驅動 ami430_control.AMI430 不受這道關卡管制（它不讀設定檔，只有 430 自己的
                  單軸上限，沒有三軸合成場的允許區域檢查）。
                  連線與每次掃描前都會用 verify_config() 和 430 實際回報值逐項核對。
  VECTOR_CONFIG — 三軸合成場的允許區域，430 不知道這件事，必須來自磁鐵規格書：
      "sphere_plus_z"：|B| ≤ 1 T 的球，加上橫向為 0 時 |Bz| ≤ 3 T 的軸線（保守，預設）
      "cylinder"     ：橫向 ≤ 1 T 且 |Bz| ≤ 3 T 同時成立（只有規格書明說才可用）

兩點之間怎麼走：
  三軸若各自用預載斜率獨立移動，實際軌跡是「每軸等速、先到先停」的折線，不是直線；
  就算兩端都在 1 T 球面上，中途也會凸出球外（45° 一步約 8%，5° 一步約 1.6%）。
  因此 ramp_vector() 每一段都用「三軸共同的斜率上限」（common_rate_cap：各軸 430 預載、MAGNET_CONFIG、
  使用者上限全部取最小）按位移比例縮放，三軸同時到達，實際軌跡成為直線弦；段結束後把斜率恢復為預載值。
  斜率只會往下調。共同上限很重要：各軸用自己的上限時，只要預載斜率不同，三軸就不會同時到達。
  球∪軸線不是凸集，從 (0,0,3) 直線前往 (0.5,0,0.5) 仍會離軸；plan_transition() 會檢查弦線，
  必要時插入 Z 軸上的中繼點；ramp_vector() 也會拒絕不安全的單步。
  430 不在 PAUSED 時改目標會立刻開始 ramp（rev14 p.149），所以每段都先 PAUSE、設好斜率與目標，
  連鎖安全才 RAMP。
"""
import logging
import math
import time
import threading

from ami430_control import (STATE_NAMES, EXPECTED_UNITS, MOVING_STATES, PAUSED_STATE, ARRIVE_TOL_T,
                            InstrumentError)
import magnet_config as _magnet_config
from i18n import tr as _
from magnet_config import MagnetConfigError          # noqa: F401  （讓呼叫端可以 from vector_sweep_core import）

logger = logging.getLogger(__name__)
log = logger                 # 模組層級用；有 log 參數（使用者回呼）的函式裡一律用 logger

# ====================== 磁鐵設定（單一來源） ======================
# 三軸合成場的允許區域（430 不知道這件事）。這裡的數值適用 3-1-1 T 的向量磁鐵
# （程式是為 AMI MAxes CC-MX-311-096-000-LD 寫的）；依該型磁鐵的規格書：
#   • 三軸同時通電時，合成場的額定上限是 10 kG（1 T），可朝任意方向旋轉；合成場超過這個值不在原廠保證範圍內。
#   • 單軸獨立操作的額定上限是 Z 30 kG（3 T）、X / Y 各 10 kG（1 T），超過同樣不在保證範圍內。
# → 允許區域 = |B| ≤ 1 T 的球 ∪ 純 Z 軸 |Bz| ≤ Z 軸場上限，就是 "sphere_plus_z"。
#   "cylinder"（橫向 ≤ 1 T 且 |Bz| ≤ 3 T 同時成立）會讓合成場超過 1 T，違反第一條，這種磁鐵不可使用。
# 換成別種磁鐵時，這一段必須依「你自己的」規格書修改。
VECTOR_CONFIG = {
    "sphere_t": 1.0,                  # 任意方向上限（合成場額定值 1 T）
    "envelope": "sphere_plus_z",      # 這種磁鐵只能用 sphere_plus_z（見上）
    "transverse_tol_t": 0.005,        # 橫向小於此值視為「在 Z 軸上」
}

# 每軸的 IP、430 名稱與序號、coil constant、電流上限、場上限、斜率上限：每台設備不同，
# 從本機的 magnet_config.json 載入並嚴格驗證（magnet_config.py）。數值必須來自使用者自己的磁鐵規格書
# 與三台 430 的實際設定；連線與每次掃描前 verify_config() 會再和 430 逐項核對。
# 載入失敗（沒有檔案、內容不合法、還是範例檔）時：MAGNET_CONFIG 改用只給模擬器的佔位值，
# MAGNET_CONFIG_ERROR 記下原因，require_hardware_config() 會讓本模組的向量函式（verify_config、ramp_vector、
# zero_all、run_sweep）與 GUI 的實機連線拒絕實機 —— 絕不拿佔位值操作真磁鐵。
# （底層驅動 ami430_control.AMI430 不經過這道關卡：直接使用它時只有 430 自己的單軸上限。）
RATE_FLOOR_TMIN = 1e-4                                 # T/min，縮放後的斜率下限
MAGNET_CONFIG_FILE = _magnet_config.default_config_path()
MAGNET_CONFIG_ERROR = None            # None = 設定檔合法，可用於實機；否則是給使用者看的原因
try:
    MAGNET_CONFIG = _magnet_config.load_magnet_config(MAGNET_CONFIG_FILE)
    if MAGNET_CONFIG["z"]["field_limit_t"] < VECTOR_CONFIG["sphere_t"]:
        raise MagnetConfigError(
            _("磁鐵設定檔 {path} 不能使用：axes.z.field_limit_t {z_limit} T "
              "低於 VECTOR_CONFIG 的合成場上限 {sphere} T；允許區域（球 ∪ Z 軸）是為 3-1-1 T 磁鐵寫的，"
              "別種磁鐵要先修改 vector_sweep_core.py 的 VECTOR_CONFIG。").format(
                path=MAGNET_CONFIG_FILE, z_limit=MAGNET_CONFIG["z"]["field_limit_t"],
                sphere=VECTOR_CONFIG["sphere_t"]))
    # 斜率上限低於程式的斜率下限時 set_user_limits() 永遠會 raise（GUI 一啟動就當掉）：在這裡乾淨地拒絕
    if min(_v["ramp_rate_t_per_min"] for _v in MAGNET_CONFIG.values()) < RATE_FLOOR_TMIN:
        raise MagnetConfigError(
            _("磁鐵設定檔 {path} 不能使用：ramp_rate_t_per_min 的最小值 {rate:g} T/min "
              "低於程式的斜率下限 {floor:g} T/min。").format(
                path=MAGNET_CONFIG_FILE, floor=RATE_FLOOR_TMIN,
                rate=min(_v["ramp_rate_t_per_min"] for _v in MAGNET_CONFIG.values())))
except MagnetConfigError as _ex:
    MAGNET_CONFIG = _magnet_config.simulation_config()
    MAGNET_CONFIG_ERROR = str(_ex)
    logger.warning(_("沒有可用的磁鐵設定檔，只能使用模擬模式：%s"), MAGNET_CONFIG_ERROR)


def hardware_config_ok():
    """magnet_config.json 是否合法（True 才允許連線/操作實機）。"""
    return MAGNET_CONFIG_ERROR is None


def require_hardware_config(mags=None):
    """沒有合法的 magnet_config.json 時 raise MagnetConfigError（fail-safe：不拿模擬用的佔位值操作真磁鐵）。
    mags 給了的話，全部都是模擬器（屬性 simulated 為 True）就放行；只要有一台不是模擬器就拒絕。
    mags=None 表示「接下來要碰實機」，設定不合法就拒絕。
    PAUSE（_pause_all、緊急 PAUSE）不經過這裡：停止磁場變化永遠允許。"""
    if MAGNET_CONFIG_ERROR is None:
        return
    if mags is not None and all(getattr(m, "simulated", False) is True for m in mags.values()):
        return
    raise MagnetConfigError(_("沒有合法的磁鐵設定檔，拒絕連線或操作實機（REFUSED: no valid magnet configuration, "
                              "real hardware will not be connected or operated）。\n{reason}")
                            .format(reason=MAGNET_CONFIG_ERROR))


AXIS_LIMITS = {k: v["field_limit_t"] for k, v in MAGNET_CONFIG.items()}   # T，單軸軟體上限
SPHERE_T = VECTOR_CONFIG["sphere_t"]
ZLINE_T = MAGNET_CONFIG["z"]["field_limit_t"]
ENVELOPE = VECTOR_CONFIG["envelope"]
TRANSVERSE_TOL = VECTOR_CONFIG["transverse_tol_t"]
RAMP_RATE_TMIN = min(v["ramp_rate_t_per_min"] for v in MAGNET_CONFIG.values())  # 估時間/看門狗用
MAX_VECTOR = SPHERE_T                                  # 舊名稱，UI 仍用到
DONE_STATES = {2, 8}                                   # HOLDING / AT ZERO（rev14 p.218）
QUENCH_STATE = 7
EXT_RAMPDOWN_STATE = 11                                # 外部降場（rev14 p.218）
_EPS = 1e-6
USER_RATE_CAP = RAMP_RATE_TMIN                         # 使用者可再往下設的斜率上限（T/min）

HARD_LIMITS = {                                        # 硬上限（不可調高），來自 MAGNET_CONFIG / VECTOR_CONFIG
    "axis": dict(AXIS_LIMITS), "sphere": SPHERE_T, "zline": ZLINE_T, "rate": RAMP_RATE_TMIN,
}


def set_user_limits(axis=None, sphere_t=None, zline_t=None, rate_tmin=None):
    """使用者在程式裡把上限再調低（例如本次實驗只允許 0.5 T）。任何一項高於硬上限都會 raise。
    沒給的項目（None / 沒列出的軸）一律恢復成硬上限；不帶參數呼叫 = 全部重設。回傳目前生效的上限 dict。"""
    global SPHERE_T, ZLINE_T, RAMP_RATE_TMIN, USER_RATE_CAP
    axis = dict(axis or {})
    new_axis = dict(HARD_LIMITS["axis"])
    for k, v in axis.items():
        v = float(v)
        if not math.isfinite(v) or v <= 0 or v > HARD_LIMITS["axis"][k] + _EPS:
            raise ValueError(_("{axis} 軸上限 {value} T 必須在 0 與 {hard} T 之間")
                             .format(axis=k, value=v, hard=HARD_LIMITS["axis"][k]))
        new_axis[k] = v
    sp = HARD_LIMITS["sphere"] if sphere_t is None else float(sphere_t)
    zl = HARD_LIMITS["zline"] if zline_t is None else float(zline_t)
    rt = HARD_LIMITS["rate"] if rate_tmin is None else float(rate_tmin)
    if not math.isfinite(sp) or sp <= 0 or sp > HARD_LIMITS["sphere"] + _EPS:
        raise ValueError(_("合成場上限 {value} T 必須在 0 與 {hard} T 之間")
                         .format(value=sp, hard=HARD_LIMITS["sphere"]))
    if not math.isfinite(zl) or zl <= 0 or zl > HARD_LIMITS["zline"] + _EPS:
        raise ValueError(_("純 Z 軸上限 {value} T 必須在 0 與 {hard} T 之間")
                         .format(value=zl, hard=HARD_LIMITS["zline"]))
    if zl < sp:
        raise ValueError(_("純 Z 軸上限不能低於合成場上限"))
    if not math.isfinite(rt) or rt < RATE_FLOOR_TMIN or rt > HARD_LIMITS["rate"] + 1e-9:
        raise ValueError(_("斜率上限 {value} T/min 必須在 {floor} 與 {hard} T/min 之間")
                         .format(value=rt, floor=RATE_FLOOR_TMIN, hard=HARD_LIMITS["rate"]))
    AXIS_LIMITS.update(new_axis)           # 就地更新：所有以 AXIS_LIMITS 為預設值的函式都看得到
    SPHERE_T, ZLINE_T, USER_RATE_CAP = sp, zl, rt
    RAMP_RATE_TMIN = rt
    return current_limits()


def current_limits():
    return {"axis": dict(AXIS_LIMITS), "sphere": SPHERE_T, "zline": ZLINE_T, "rate": USER_RATE_CAP}


def verify_config(mags, config=MAGNET_CONFIG, tol_coil=2e-5, tol_field=2e-3, warn=None):
    """把 430 實際回報的名稱、序號、單位、coil constant、電流上限、斜率段與 config 逐項核對。
    任何不符就 raise —— 代表有人改過 430 設定，或接錯機器。回傳 {axis: limits()}。
    單位一定要核對：面板若被改成 kG 或每秒，所有限制值的意義都變了（斜率差 60 倍）。
    預載斜率低於 config 不算錯（可能是有人刻意調慢），但會透過 warn(msg) 與 logger 警告：
    那也可能是上次中斷時沒恢復的縮放斜率；三軸會一起用最慢的共同斜率，移動時間比預估長。
    沒有合法的 magnet_config.json 時，只接受模擬器；有任何一台實機就 raise MagnetConfigError。"""
    require_hardware_config(mags)
    problems, presets, warnings_ = [], {}, []
    for k, m in mags.items():
        c = config[k]
        if c["name"].upper() not in m.name.upper():
            problems.append(f"{k}: IPNAME {m.name!r} ≠ {c['name']}")
        idn = m.idn()
        if c["serial"] not in idn:
            problems.append(_("{axis}: *IDN? {idn!r} 不含序號 {serial}").format(axis=k, idn=idn, serial=c["serial"]))
        lim = m.limits()
        presets[k] = lim
        units = lim.get("units")
        if units is None and hasattr(m, "units"):
            units = m.units()
        if units is not None and tuple(units) != tuple(EXPECTED_UNITS):
            problems.append(_("{axis}: 430 單位為 {units}，程式假設 {expected}（面板單位被改過？）")
                            .format(axis=k, units=tuple(units), expected=tuple(EXPECTED_UNITS)))
        if abs(lim["coil_const"] - c["coil_constant_t_per_a"]) > tol_coil:
            problems.append(f"{k}: coil constant {lim['coil_const']} ≠ {c['coil_constant_t_per_a']}")
        if abs(lim["current_limit"] - c["current_limit_a"]) > 1e-3:
            problems.append(f"{k}: current limit {lim['current_limit']} ≠ {c['current_limit_a']}")
        segs = lim["segments"]
        if len(segs) != 1:
            problems.append(_("{axis}: 有 {n} 段斜率，預期 1 段").format(axis=k, n=len(segs)))
        else:
            rate, upper = segs[0]
            if rate > c["ramp_rate_t_per_min"] + 1e-9:
                problems.append(_("{axis}: 430 斜率 {rate} T/min 高於設定上限 {limit}")
                                .format(axis=k, rate=rate, limit=c["ramp_rate_t_per_min"]))
            elif rate < c["ramp_rate_t_per_min"] * (1 - 1e-3):
                warnings_.append(_("{axis}: 430 預載斜率 {rate:g} T/min 低於 MAGNET_CONFIG 的 {config_rate:g}"
                                   "（面板調慢過，或上次中斷沒恢復的縮放斜率）")
                                 .format(axis=k, rate=rate, config_rate=c["ramp_rate_t_per_min"]))
            if abs(upper - c["field_limit_t"]) > tol_field:
                problems.append(_("{axis}: 斜率段上限 {upper} ≠ field_limit {field_limit}")
                                .format(axis=k, upper=upper, field_limit=c["field_limit_t"]))
        if c["field_limit_t"] > lim["max_field"] + 1e-6:
            problems.append(_("{axis}: field_limit {field_limit} 超過 coil×I_lim = {max_field:.3f}")
                            .format(axis=k, field_limit=c["field_limit_t"], max_field=lim["max_field"]))
    if problems:
        raise RuntimeError(_("430 設定與 MAGNET_CONFIG 不符：\n  {problems}").format(problems="\n  ".join(problems)))
    if warnings_:
        msg = (_("{warnings}。三軸會一起用共同斜率 {rate:g} T/min。")
               .format(warnings=_("；").join(warnings_), rate=common_rate_cap(presets)))
        logger.warning(msg)
        if warn is not None:
            warn(msg)
    return presets


# ---------- 允許區域 ----------
def allowed(bx, by, bz, axis_limits=AXIS_LIMITS):
    """單一向量是否落在允許區域內。"""
    for k, v in zip("xyz", (bx, by, bz)):
        if abs(v) > axis_limits[k] + _EPS:
            return False
    r = math.hypot(bx, by)
    if ENVELOPE == "cylinder":
        return r <= SPHERE_T + _EPS and abs(bz) <= ZLINE_T + _EPS
    in_sphere = math.sqrt(bx * bx + by * by + bz * bz) <= SPHERE_T + _EPS
    on_zline = r <= TRANSVERSE_TOL and abs(bz) <= ZLINE_T + _EPS
    return in_sphere or on_zline


def check_vector(bx, by, bz, axis_limits=AXIS_LIMITS, max_vector=None):
    """不允許就 raise ValueError；回傳 |B|。（max_vector 參數保留給舊呼叫，已不使用）"""
    for k, v in zip("xyz", (bx, by, bz)):
        if abs(v) > axis_limits[k] + _EPS:
            raise ValueError(_("{axis} 軸目標 {value:+.4f} T 超過單軸上限 {limit} T")
                             .format(axis=k, value=v, limit=axis_limits[k]))
    mag = math.sqrt(bx * bx + by * by + bz * bz)
    if not allowed(bx, by, bz, axis_limits):
        r = math.hypot(bx, by)
        raise ValueError(_("({bx:+.3f}, {by:+.3f}, {bz:+.3f}) 不在允許區域：|B|={mag:.3f} T，橫向={r:.3f} T，"
                           "模式={envelope}（球 {sphere} T，純 Z 軸 {zline} T）")
                         .format(bx=bx, by=by, bz=bz, mag=mag, r=r, envelope=ENVELOPE, sphere=SPHERE_T, zline=ZLINE_T))
    return mag


def chord_path(a, b, n=200):
    """三軸同步（同時到達）時的實際軌跡＝直線弦，回傳 n 個取樣點（含終點）。"""
    return [tuple(p + (q - p) * i / n for p, q in zip(a, b)) for i in range(1, n + 1)]


def excess(bx, by, bz, axis_limits=AXIS_LIMITS):
    """點超出允許區域多少（T）；在區域內回 0。"""
    ex = max([0.0] + [abs(v) - axis_limits[k] for k, v in zip("xyz", (bx, by, bz))])
    r = math.hypot(bx, by)
    if ENVELOPE == "cylinder":
        env = max(0.0, r - SPHERE_T, abs(bz) - ZLINE_T)
    else:
        sph = max(0.0, math.sqrt(bx * bx + by * by + bz * bz) - SPHERE_T)
        zl = max(0.0, r - TRANSVERSE_TOL, abs(bz) - ZLINE_T)
        env = min(sph, zl)
    return max(ex, env)


def transition_ok(a, b):
    """a→b 的直線弦是否全程在允許區域內。
    起點 a 是 430 量到的實際場，可能因讀值雜訊、或使用者剛把上限調低而略在區域外；
    這時只要弦上每一點的「超出量」不大於從起點線性遞減到 0 的額度（一路往內走）就允許。"""
    ex0 = excess(*a)
    pts = chord_path(a, b)
    n = len(pts)
    if ex0 <= _EPS:
        return all(allowed(*p) for p in pts)
    return all(excess(*p) <= ex0 * (1 - i / n) + _EPS for i, p in enumerate(pts, 1))


def plan_transition(a, b):
    """回傳從 a 安全走到 b 的目標序列（不含 a，含 b）。必要時經由 Z 軸上的中繼點。"""
    check_vector(*b)

    def zc(p):
        return (0.0, 0.0, max(-SPHERE_T, min(SPHERE_T, p[2])))

    for wps in ([], [zc(a)], [zc(b)], [zc(a), zc(b)]):
        legs, prev, ok = [*wps, tuple(b)], tuple(a), True
        for q in legs:
            if not (allowed(*q) and transition_ok(prev, q)):
                ok = False
                break
            prev = q
        if ok:
            return legs
    raise ValueError(_("找不到從 {start} 到 {end} 的安全路徑")
                     .format(start=tuple(round(v, 3) for v in a), end=tuple(round(v, 3) for v in b)))


# ---------- 溫度連鎖（滯後；舊版精簡介面） ----------
MAGNET_T_MAX_K = 4.2      # 磁鐵規格書的要求：操作磁鐵時，磁鐵溫度計的讀值必須低於 4.2 K
MAGNET_T_MIN_K = 1.5      # 合理下限：磁鐵掛在 4K 板，正常運轉時溫度明顯高於此值；讀到更低代表溫度計故障或節點設錯


class TempInterlock:
    """read_temp() 回傳 K。≥ t_pause 回 False（PAUSE），之後要 ≤ t_resume 才回 True。
    read_temp 失敗、NaN/inf、低於 t_min（不合理）一律視為不安全；t_pause 不得高於 MAGNET_T_MAX_K。
    注意：GUI 用的是 bluefors_temp.TempInterlock（多了資料逾時、讀取中斷的判斷）；
    這個類別保留給 notebook / 腳本直接傳 read_temp 函式的用法。"""
    def __init__(self, read_temp, t_pause=4.0, t_resume=3.8, t_min=MAGNET_T_MIN_K):
        t_pause, t_resume, t_min = float(t_pause), float(t_resume), float(t_min)
        if not t_pause <= MAGNET_T_MAX_K:
            raise ValueError(_("暫停門檻 {t_pause} K 不得高於 {t_max} K（磁鐵規格）")
                             .format(t_pause=t_pause, t_max=MAGNET_T_MAX_K))
        if not 0 < t_min < t_resume < t_pause:
            raise ValueError(_("門檻必須 0 < 下限 {t_min} < 恢復 {t_resume} < 暫停 {t_pause} K（需要滯後）")
                             .format(t_min=t_min, t_resume=t_resume, t_pause=t_pause))
        self.read_temp, self.t_pause, self.t_resume, self.t_min = read_temp, t_pause, t_resume, t_min
        self.tripped = False
        self.last = None

    def __call__(self):
        try:
            self.last = float(self.read_temp())
        except Exception:
            self.last = None
            self.tripped = True
            return False
        if not math.isfinite(self.last):          # NaN/inf 的比較全為 False，不擋會 fail-open
            self.tripped = True
            return False
        if self.last < self.t_min:                # 溫度計故障或節點設錯：不安全，但不改滯後狀態
            return False
        if self.tripped and self.last <= self.t_resume:
            self.tripped = False
        elif not self.tripped and self.last >= self.t_pause:
            self.tripped = True
        return not self.tripped


# ---------- 三軸同步掃描 ----------
class ExternalPauseError(RuntimeError):
    """操作中有軸被外部 PAUSE（面板、MagnetDAQ、其他程式）。三軸已 PAUSE，磁場保持。"""


class ExternalMotionError(RuntimeError):
    """應該靜止時有軸在動（外部送了 RAMP）。三軸已 PAUSE。"""


class AxisPauseError(ConnectionError):
    """有軸送不出 PAUSE。"""


def _pause_all(mags):
    """三軸全部 PAUSE。一台失聯也要繼續嘗試暫停其他兩台；回傳 PAUSE 失敗的軸（空 list = 全部成功）。"""
    failed = []
    for k, m in mags.items():
        try:
            m.pause()
        except Exception as ex:
            logger.error(_("PAUSE %s 軸失敗：%s: %s"), k, type(ex).__name__, ex)
            failed.append(k)
    return failed


def _pause_or_raise(mags, why):
    failed = _pause_all(mags)
    if failed:
        raise AxisPauseError(_("{axes} 軸 PAUSE 失敗（{why}）").format(axes=",".join(failed).upper(), why=why))


def _pause_for_setup(mags):
    """出發前三軸 PAUSE。回傳「PAUSE 被 430 拒絕、但本來就沒在動」的軸（有些韌體在 AT ZERO/HOLDING 不接受 PAUSE）：
    這些軸改目標會立刻開始走（rev14 p.149），所以要等連鎖安全、準備 RAMP 時才設目標。送不到 PAUSE → raise。"""
    deferred, failed = [], []
    for k, m in mags.items():
        try:
            if m.pause() is False:
                deferred.append(k)
        except Exception as ex:
            logger.error(_("PAUSE %s 軸失敗：%s: %s"), k, type(ex).__name__, ex)
            failed.append(k)
    if failed:
        raise AxisPauseError(_("{axes} 軸 PAUSE 失敗（出發前）").format(axes=",".join(failed).upper()))
    return deferred


def common_rate_cap(presets):
    """三軸共用的斜率上限（T/min）：每軸 430 預載（所有段取最小）、MAGNET_CONFIG、使用者上限，全部取最小。
    三軸必須用同一個上限按位移比例縮放才會同時到達，軌跡才是 transition_ok() 檢查過的直線弦；
    各軸用自己的上限時，只要預載斜率不同（面板改過、上次中斷沒恢復的縮放斜率），軌跡就會凸出允許區域。"""
    caps = [USER_RATE_CAP]
    for k, p in (presets or {}).items():
        caps.append(MAGNET_CONFIG[k]["ramp_rate_t_per_min"])
        segs = p.get("segments") or []
        if segs:
            caps.append(min(r for r, _upper in segs))
    return min(caps)


def leg_timeout_s(prev, tgt, presets=None, factor=3.0, margin_s=60.0):
    """一段 ramp 的看門狗秒數：用實際會用的共同斜率估時間 × factor + margin。"""
    rate = common_rate_cap(presets) if presets else USER_RATE_CAP
    return factor * step_time_s(prev, tgt, rate_tmin=rate) + margin_s


def zero_timeout_s(fields, presets=None, factor=3.0, margin_s=60.0):
    """歸零的看門狗秒數。fields = 目前 (Bx, By, Bz)。"""
    return leg_timeout_s(tuple(fields), (0.0, 0.0, 0.0), presets, factor, margin_s)


def _secure_after_error(mags, targets, say, poll, ramp_active, finish_timeout_s,
                        interlock=None, stop_event=None, on_poll=None):
    """ramp_vector 中途出錯時呼叫：盡量讓三軸停在允許區域內。回傳送不到 PAUSE 的軸。

    1. 每軸送 PAUSE；原連線失效的軸用新連線再送一次（emergency_pause）。
    2. 仍送不到的軸會繼續 RAMP 到本段目標（RAMP 會一直走到目標，rev14 p.217）。預測「其他軸停在現在、
       失聯軸到達目標」的終點：在允許區域內 → 其他軸保持 PAUSE；在區域外 → 只有在溫度連鎖安全、
       使用者沒有按停止時，才讓其他軸以同步斜率走完這段弦（本段終點一定在允許區域內）。
       途中連鎖不安全、按了停止／Esc、或有軸被 PAUSE，就立刻 PAUSE 其他軸。有軸 QUENCH 時不再移動任何軸。"""
    unreachable = []
    for k, m in mags.items():
        try:
            m.pause()
            continue
        except (ConnectionError, OSError):
            pass
        except Exception as ex:             # 430 有回應但拒絕（例如 QUENCH 中）：不算失聯
            logger.error(_("PAUSE %s 軸被拒絕：%s"), k, ex)
            continue
        try:
            if hasattr(m, "emergency_pause"):
                m.emergency_pause()
                say(_("⚠ {axis} 軸原連線失效，已用新連線送出 PAUSE").format(axis=k.upper()))
                continue
        except Exception as ex:
            logger.error(_("%s 軸用新連線送 PAUSE 也失敗：%s"), k, ex)
        unreachable.append(k)
    lost = ",".join(unreachable).upper()
    if not unreachable:
        return []
    if not ramp_active:
        say(_("⛔ {lost} 軸失聯、送不到 PAUSE（當時沒有在 ramp）。請立刻檢查該台 430。").format(lost=lost))
        return unreachable
    healthy = {k: m for k, m in mags.items() if k not in unreachable}
    held = {}
    for k in "xyz":
        if k in unreachable:
            held[k] = targets[k]
        else:
            try:
                held[k] = healthy[k].field()
            except Exception:
                held[k] = targets[k]
    end = tuple(held[k] for k in "xyz")
    tgt = tuple(targets[k] for k in "xyz")
    if allowed(*end):
        say(_("⛔ {lost} 軸失聯、送不到 PAUSE，會自己走到本段目標；其他軸已 PAUSE，預估終點 "
              "({ex:+.3f}, {ey:+.3f}, {ez:+.3f}) T 在允許區域內。請立刻檢查該台 430。")
            .format(lost=lost, ex=end[0], ey=end[1], ez=end[2]))
        return unreachable
    try:
        states = {k: m.state() for k, m in healthy.items()}
    except Exception:
        states = {}
    if any(st == QUENCH_STATE for st in states.values()):
        say(_("⛔ {lost} 軸失聯，且有軸 QUENCH：不再移動其他軸。請立刻到 430 面板處理。").format(lost=lost))
        return unreachable
    def must_hold():
        if stop_event is not None and stop_event.is_set():
            return _("使用者按了停止")
        if interlock is not None:
            try:
                if not interlock():
                    return _("溫度連鎖不安全（{reason}）").format(reason=getattr(interlock, "reason", ""))
            except Exception as ex:
                return _("連鎖判斷失敗（{error}）").format(error=f"{type(ex).__name__}: {ex}")
        return None

    why = must_hold()
    if why:
        say(_("⛔ {lost} 軸失聯、送不到 PAUSE。其他軸停在原地預估會超出允許區域，但{why}，其他軸維持 PAUSE。"
              "請立刻到 {lost} 軸的 430 面板按 PAUSE。").format(lost=lost, why=why))
        return unreachable
    say(_("⛔ {lost} 軸失聯、送不到 PAUSE。若其他軸停在原地，終點 ({ex:+.3f}, {ey:+.3f}, {ez:+.3f}) T "
          "會超出允許區域；讓其他軸以同步斜率走完這段到 ({tx:+.3f}, {ty:+.3f}, {tz:+.3f}) T。")
        .format(lost=lost, ex=end[0], ey=end[1], ez=end[2], tx=tgt[0], ty=tgt[1], tz=tgt[2]))
    finished, failed = False, []
    try:
        for k, m in healthy.items():
            try:
                m.ramp()
            except Exception as ex:
                logger.error(_("%s 軸恢復 RAMP 失敗：%s"), k, ex)
        deadline = time.monotonic() + finish_timeout_s
        while time.monotonic() < deadline:
            try:
                states = {k: m.state() for k, m in healthy.items()}
                if on_poll is not None:
                    on_poll(states, {k: m.field() for k, m in healthy.items()})
            except Exception as ex:
                why = _("讀取失敗（{error}）").format(error=f"{type(ex).__name__}: {ex}")
                break
            if any(st == QUENCH_STATE for st in states.values()):
                why = _("有軸 QUENCH")
                break
            if all(st in DONE_STATES for st in states.values()):
                finished = True
                break
            if any(st == PAUSED_STATE for st in states.values()):
                why = _("有軸被 PAUSE（Esc、面板或其他程式）")
                break
            why = must_hold()
            if why:
                break
            time.sleep(poll)
        else:
            why = _("超過預估時間")
    finally:
        failed = _pause_all(healthy)             # 任何結束方式（含 KeyboardInterrupt）都先讓其他軸停下
    if failed:
        say(_("⛔ {axes} 軸也 PAUSE 失敗！請立刻到所有 430 面板按 PAUSE。").format(axes=",".join(failed).upper()))
    elif finished:
        say(_("⛔ 其他軸已走完這段並 PAUSE；{lost} 軸仍失聯，請立刻檢查該台 430。").format(lost=lost))
    else:
        say(_("⛔ 走完這段的過程中止（{why}），其他軸已 PAUSE；{lost} 軸仍失聯，請立刻到該台 430 面板按 PAUSE。")
            .format(why=why, lost=lost))
    return unreachable


def ramp_vector(mags, bx, by, bz, interlock=None, stop_event=None, poll=0.5,
                axis_limits=AXIS_LIMITS, max_vector=None, log=print,
                on_poll=None, timeout_s=None, presets=None, sync_rates=True, arrive_tol_t=ARRIVE_TOL_T):
    """三軸同步前往 (bx, by, bz)。回傳 True 表示到達；被 stop_event 中止回傳 False（三軸 PAUSE，磁場保持）。

    每一段的順序：
      1. 目標與直線弦都要在允許區域內、單位要是 (T, min)。
      2. 三軸 PAUSE（430 不在 PAUSED 時改目標會立刻開始 ramp，rev14 p.149）。
      3. 三軸斜率 = 共同上限 common_rate_cap() × 位移比例 → 三軸同時到達，軌跡是直線弦。
      4. 設三軸目標（PAUSED 中，不會動）。
      5. 每圈：stop_event → PAUSE、回傳 False；QUENCH → PAUSE、raise；interlock() 為 True 才送 RAMP
         （第一次也一樣：不安全就不出發）；為 False 時 PAUSE，暫停中有軸在動（外部 RAMP）就再 PAUSE；
         ramp 中有軸被外部 PAUSE → 三軸 PAUSE、raise ExternalPauseError。
      6. 三軸都 HOLDING/AT ZERO → 確認量測場與目標相符（arrive_tol_t）→ 回傳 True。
      7. 結束（含例外）把斜率恢復成預載值；恢復失敗會記錄（下次 verify_config 也會警告）。
    任何例外：先讓三軸停在允許區域內（_secure_after_error；某軸失聯時可能讓其他軸走完這段弦），再 raise。
    presets: verify_config() 的結果；None 時自行查詢。
    on_poll(states, fields): 每次輪詢呼叫，給即時顯示用（在同一執行緒，可安全讀 socket）。
    timeout_s: 看門狗；只計算非暫停時間，超過就 PAUSE 並 raise TimeoutError。"""
    say = log or (lambda *_args: None)
    require_hardware_config(mags)
    check_vector(bx, by, bz, axis_limits)
    if stop_event is not None and stop_event.is_set():
        return False
    here = tuple(mags[k].field() for k in "xyz")
    if not transition_ok(here, (bx, by, bz)):
        raise ValueError(_("從 {here} 直接前往 ({bx:+.3f}, {by:+.3f}, {bz:+.3f}) "
                           "會經過允許區域之外；請用 run_sweep()/plan_transition() 分段")
                         .format(here=tuple(round(v, 3) for v in here), bx=bx, by=by, bz=bz))
    targets = {"x": bx, "y": by, "z": bz}
    if presets is None:
        presets = {k: m.limits() for k, m in mags.items()}
    for k in mags:
        units = presets[k].get("units")
        if units is not None and tuple(units) != tuple(EXPECTED_UNITS):
            raise RuntimeError(_("{axis} 軸 430 單位為 {units}，程式假設 {expected}，拒絕 ramp")
                               .format(axis=k, units=tuple(units), expected=tuple(EXPECTED_UNITS)))

    cap = common_rate_cap({k: presets[k] for k in mags})
    d = {k: targets[k] - h for k, h in zip("xyz", here)}
    dmax = max(abs(v) for v in d.values())
    if not sync_rates:
        raise ValueError(_("sync_rates=False 已停用：三軸不同步時軌跡不是直線弦，可能離開允許區域，也不會套用斜率上限"))
    plan = {}
    if sync_rates:
        for k in mags:
            segs = presets[k]["segments"]
            if len(segs) != 1:
                raise ValueError(_("{axis} 軸有 {n} 段斜率；三軸同步只支援單段，請在 430 面板把斜率段數設為 1")
                                 .format(axis=k, n=len(segs)))
            rate0, upper = segs[0]
            if not rate0 > 0:
                raise ValueError(_("{axis} 軸 430 預載斜率 {rate} 不合理").format(axis=k, rate=rate0))
            r = cap if dmax < 1e-6 else max(RATE_FLOOR_TMIN, cap * abs(d[k]) / dmax)
            plan[k] = (min(r, cap), upper, rate0)
    finish_s = 3.0 * (dmax / cap * 60.0) + 60.0

    deferred = _pause_for_setup(mags)        # 在 try 外：還沒改任何設定，失敗就直接 raise
    preset_rate = {}
    unreachable = []
    paused, ramped, waiting_logged = True, False, False
    active_t = 0.0
    try:
        for k, (r, upper, rate0) in plan.items():
            preset_rate[k] = (rate0, upper)
            mags[k].set_ramp_rate(r, upper)
        for k, m in mags.items():
            if k not in deferred:            # PAUSE 被拒的軸：等連鎖安全、準備 RAMP 時才設目標
                m.set_target(targets[k], max_field=axis_limits[k])

        while True:
            if stop_event is not None and stop_event.is_set():
                _pause_or_raise(mags, "stop_event")
                paused = True
                say(_("stop_event：三軸已 PAUSE"))
                return False

            states = {k: m.state() for k, m in mags.items()}
            for k, st in states.items():
                if st == QUENCH_STATE:
                    paused = not _pause_all(mags)
                    try:
                        errs = mags[k].errors()
                    except Exception:
                        errs = "?"
                    raise RuntimeError(_("{axis} 軸 QUENCH；errors={errors}").format(axis=k, errors=errs))

            ok = True if interlock is None else bool(interlock())
            if ok and paused:
                resumed = ramped
                # 先記成「在 ramp」：RAMP（或 PAUSE 被拒軸的設目標）送到一半出錯時，處理程序才知道可能已有軸在走
                paused, ramped = False, True
                for k in deferred:
                    mags[k].set_target(targets[k], max_field=axis_limits[k])
                deferred = []
                for m in mags.values():
                    m.ramp()
                if resumed:
                    say(_("連鎖解除，三軸繼續 RAMP"))
                elif waiting_logged:
                    say(_("連鎖恢復安全，三軸開始 RAMP"))
                time.sleep(poll)
                continue                       # 重新讀狀態：這一圈的 states 是 RAMP 之前的
            if not ok:
                reason = f"{getattr(interlock, 'reason', '')} T={getattr(interlock, 'last', None)}"
                if not paused:
                    _pause_or_raise(mags, _("連鎖"))
                    paused = True
                    say(_("連鎖觸發，三軸 PAUSE（{reason}）").format(reason=reason))
                else:
                    if not ramped and not waiting_logged:
                        say(_("連鎖不安全，尚未送 RAMP，等待中（{reason}）").format(reason=reason))
                        waiting_logged = True
                    moving = [k for k, st in states.items() if st in MOVING_STATES]
                    if moving:
                        _pause_or_raise(mags, _("暫停中外部 RAMP"))
                        say(_("連鎖暫停中 {axes} 軸在動（外部 RAMP？），再次 PAUSE")
                            .format(axes=",".join(moving).upper()))

            if on_poll is not None:
                fields = {k: m.field() for k, m in mags.items()}
                on_poll(states, fields)

            if not paused:
                ext = [k for k, st in states.items() if st in (PAUSED_STATE, EXT_RAMPDOWN_STATE)]
                if ext:
                    if stop_event is not None and stop_event.is_set():
                        continue                # 使用者的 Esc／停止：下一圈走 stop_event 分支
                    paused = not _pause_all(mags)
                    if any(states[k] == EXT_RAMPDOWN_STATE for k in ext):
                        raise ExternalPauseError(_("{axes} 軸進入外部降場（EXT RAMPDOWN），"
                                                   "已對三軸送 PAUSE；請檢查觸發外部降場的設備")
                                                 .format(axes=",".join(ext).upper()))
                    raise ExternalPauseError(_("{axes} 軸被外部 PAUSE（面板、MagnetDAQ 或其他程式），"
                                               "三軸已 PAUSE、磁場保持")
                                             .format(axes=",".join(ext).upper()))
                if all(st in DONE_STATES for st in states.values()):
                    fields = {k: m.field() for k, m in mags.items()}
                    bad = [_("{axis}: {field:+.5f} T（目標 {target:+.5f}）")
                           .format(axis=k, field=fields[k], target=targets[k]) for k in mags
                           if abs(fields[k] - targets[k]) > arrive_tol_t]
                    if bad:
                        paused = not _pause_all(mags)
                        raise InstrumentError(_("430 回報已到達，但量測場與目標不符：{details}")
                                              .format(details=_("；").join(bad)))
                    return True
                active_t += poll
                if timeout_s is not None and active_t > timeout_s:
                    paused = not _pause_all(mags)
                    raise TimeoutError(_("超過 {timeout:.0f} s 仍未到達目標，states={states}，已 PAUSE")
                                       .format(timeout=timeout_s, states=states))
            time.sleep(poll)
    except BaseException:
        try:
            unreachable = _secure_after_error(mags, targets, say, poll, ramp_active=ramped and not paused,
                                              finish_timeout_s=finish_s, interlock=interlock,
                                              stop_event=stop_event, on_poll=on_poll)
        except BaseException:                    # 處理程序本身出錯或被中斷：至少再送一次 PAUSE
            logger.exception(_("_secure_after_error 失敗"))
            _pause_all(mags)
        raise
    finally:
        for k, (rate0, upper) in preset_rate.items():
            if k in unreachable:
                logger.error(_("%s 軸失聯，斜率未能恢復為預載 %g T/min"), k, rate0)
                continue
            try:
                st = mags[k].state()
                if st in MOVING_STATES:          # 還在動時改斜率會打亂同步；寧可留著縮放斜率（下次連線會警告）
                    logger.error(_("%s 軸仍在動（%s），暫不恢復預載斜率 %g T/min"), k, STATE_NAMES.get(st, st), rate0)
                    continue
                mags[k].set_ramp_rate(rate0, upper)
            except Exception as ex:
                logger.error(_("%s 軸斜率未能恢復為預載 %g T/min：%s（下次連線 verify_config 會警告）"), k, rate0, ex)


def zero_all(mags, poll=0.5, stop_event=None, timeout_s=None, interlock=None, presets=None, log=None,
             on_poll=None):
    """三軸歸零（ZERO，rev14 p.218），三軸都 AT ZERO(8) 回傳 True。
    - 斜率：ZERO 用目前斜率走，所以先把每軸（每一段）斜率設成共同上限 common_rate_cap()（含使用者上限），
      結束後恢復預載。ZERO 時各軸獨立走向 0、各分量絕對值單調變小，|B| 與橫向分量都不會變大，
      軌跡一定在允許區域內，不需要同步。
    - interlock：送 ZERO 前先檢查，不安全就不出發；途中不安全 → PAUSE，恢復 → 再送 ZERO；
      暫停中有軸在動（外部 RAMP）→ 再 PAUSE。
    - stop_event 被 set、或有軸被外部 PAUSE → 三軸 PAUSE 並回傳 False（磁場保持）。
    - timeout_s：只計算非暫停時間；超過 → PAUSE、raise TimeoutError。QUENCH → PAUSE、raise RuntimeError。"""
    say = log or (lambda *_args: None)
    require_hardware_config(mags)
    if presets is None:
        presets = {k: m.limits() for k, m in mags.items()}
    for k in mags:
        units = presets[k].get("units")
        if units is not None and tuple(units) != tuple(EXPECTED_UNITS):
            raise RuntimeError(_("{axis} 軸 430 單位為 {units}，程式假設 {expected}，拒絕歸零")
                               .format(axis=k, units=tuple(units), expected=tuple(EXPECTED_UNITS)))
    cap = common_rate_cap({k: presets[k] for k in mags})
    if stop_event is not None and stop_event.is_set():
        return False
    _pause_or_raise(mags, _("歸零前"))
    preset_rate = {}
    paused, zeroed, waiting_logged = True, False, False
    active_t = 0.0
    try:
        for k, m in mags.items():
            for i, (r0, up) in enumerate(presets[k]["segments"], 1):
                preset_rate[(k, i)] = (r0, up)
                m.set_ramp_rate(cap, up, segment=i)
        while True:
            if stop_event is not None and stop_event.is_set():
                _pause_or_raise(mags, "stop_event")
                say(_("歸零被中止，三軸 PAUSE（磁場保持）。"))
                return False
            states = {k: m.state() for k, m in mags.items()}
            if any(st == QUENCH_STATE for st in states.values()):
                _pause_all(mags)
                raise RuntimeError(_("歸零中 QUENCH：{states}").format(states=states))
            ok = True if interlock is None else bool(interlock())
            if ok and paused:
                for k, m in mags.items():
                    if states[k] != 8:           # 已經 AT ZERO 的軸不必再送（有些韌體會拒絕）
                        m.zero()
                if zeroed:
                    say(_("連鎖解除，繼續歸零"))
                elif waiting_logged:
                    say(_("連鎖恢復安全，開始歸零"))
                paused, zeroed = False, True
                time.sleep(poll)
                continue                       # 重新讀狀態：這一圈的 states 是 ZERO 之前的
            if not ok:
                reason = getattr(interlock, "reason", "")
                if not paused:
                    _pause_or_raise(mags, _("連鎖"))
                    paused = True
                    say(_("連鎖觸發，歸零 PAUSE（{reason}）").format(reason=reason))
                else:
                    if not zeroed and not waiting_logged:
                        say(_("連鎖不安全，尚未送 ZERO，等待中（{reason}）").format(reason=reason))
                        waiting_logged = True
                    moving = [k for k, st in states.items() if st in MOVING_STATES]
                    if moving:
                        _pause_or_raise(mags, _("暫停中外部 RAMP"))
                        say(_("歸零暫停中 {axes} 軸在動（外部 RAMP？），再次 PAUSE")
                            .format(axes=",".join(moving).upper()))
            if on_poll is not None:
                fields = {k: m.field() for k, m in mags.items()}
                on_poll(states, fields)
            if not paused:
                if all(st == 8 for st in states.values()):
                    return True
                if any(st == PAUSED_STATE for st in states.values()):
                    if stop_event is not None and stop_event.is_set():
                        continue
                    _pause_all(mags)
                    say(_("歸零中有軸被外部 PAUSE，三軸 PAUSE（磁場保持）。要繼續請再按「歸零」。"))
                    return False
                active_t += poll
                if timeout_s is not None and active_t > timeout_s:
                    _pause_all(mags)
                    raise TimeoutError(_("歸零超過 {timeout:.0f} s 仍未完成，states={states}，已 PAUSE")
                                       .format(timeout=timeout_s, states=states))
            time.sleep(poll)
    except BaseException:
        _pause_all(mags)        # 歸零途中任何位置都在允許區域內；失聯的軸會自己走到 0
        raise
    finally:
        for (k, i), (r0, up) in preset_rate.items():
            try:
                mags[k].set_ramp_rate(r0, up, segment=i)
            except Exception as ex:
                logger.error(_("%s 軸第 %d 段斜率未能恢復為預載 %g T/min：%s"), k, i, r0, ex)


# ---------- 路徑產生 ----------
def sph2cart(b, theta_deg, phi_deg):
    th, ph = math.radians(theta_deg), math.radians(phi_deg)
    return b * math.sin(th) * math.cos(ph), b * math.sin(th) * math.sin(ph), b * math.cos(th)


def spherical_path(s, e, steps):
    """在 (B, θ, φ) 各自線性內插——θ、φ 同時變化時是螺旋，不是等速旋轉。s, e = (B, θ, φ)。"""
    out = []
    for i in range(steps):
        t = i / (steps - 1) if steps > 1 else 0.0
        b = s[0] + (e[0] - s[0]) * t
        th = s[1] + (e[1] - s[1]) * t
        ph = s[2] + (e[2] - s[2]) * t
        out.append(sph2cart(b, th, ph))
    return out


def _perp(v):
    """回傳與 v 垂直的單位向量（用於反向端點時選旋轉平面）。"""
    ax = (1.0, 0.0, 0.0) if abs(v[0]) < 0.9 else (0.0, 1.0, 0.0)
    c = (v[1] * ax[2] - v[2] * ax[1], v[2] * ax[0] - v[0] * ax[2], v[0] * ax[1] - v[1] * ax[0])
    n = math.sqrt(sum(x * x for x in c))
    return tuple(x / n for x in c)


def great_circle_path(s, e, steps):
    """沿起點到終點的大圓等角速旋轉（slerp），|B| 線性變化。真正的「旋轉方向」用這個。
    起終點恰好相反（如 θ 0→180）時大圓不唯一，這裡自動選一個平面（從 +z 出發時經 +y 轉到 −z）。"""
    v0, v1 = sph2cart(1.0, s[1], s[2]), sph2cart(1.0, e[1], e[2])
    dot = max(-1.0, min(1.0, sum(a * b for a, b in zip(v0, v1))))
    omega = math.acos(dot)
    if math.sin(omega) < 1e-9:                     # 同向或反向
        u = _perp(v0)
        out = []
        for i in range(steps):
            t = i / (steps - 1) if steps > 1 else 0.0
            b = s[0] + (e[0] - s[0]) * t
            ang = omega * t
            out.append(tuple(b * (math.cos(ang) * a + math.sin(ang) * c) for a, c in zip(v0, u)))
        return out
    out = []
    for i in range(steps):
        t = i / (steps - 1) if steps > 1 else 0.0
        b = s[0] + (e[0] - s[0]) * t
        w0, w1 = math.sin((1 - t) * omega) / math.sin(omega), math.sin(t * omega) / math.sin(omega)
        out.append(tuple(b * (w0 * a + w1 * c) for a, c in zip(v0, v1)))
    return out


# ---------- 掃描迴圈（在背景執行緒跑，UI 才不會卡住） ----------
def step_time_s(prev, tgt, rate_tmin=None):
    """從 prev 到 tgt 三軸各自以 rate_tmin 直線前進，所需秒數 = 最大單軸位移 / 斜率。"""
    if rate_tmin is None:
        rate_tmin = USER_RATE_CAP
    d = max(abs(a - b) for a, b in zip(prev, tgt))
    return d / rate_tmin * 60.0


def expand_path(start, path):
    """把路徑展開成實際會送給 430 的所有目標（含中繼點）。回傳 [(leg_target, is_measure_point), ...]。"""
    out, prev = [], tuple(start)
    for tgt in path:
        legs = plan_transition(prev, tgt)
        for j, leg in enumerate(legs):
            out.append((leg, j == len(legs) - 1))
        prev = tuple(tgt)
    return out


def run_sweep(mags, path, interlock=None, stop_event=None, on_step=None, on_poll=None,
              log=print, zero_on_stop=True, watchdog_factor=3.0, poll=0.5):
    """依序前往 path 裡的每個向量；每一步先用 plan_transition 展開成安全的分段。
    on_step(i, target, actual): 到達每個測量點後呼叫（停留、量測、畫圖都放這裡）。
    on_poll(states, fields): 掃場中每次輪詢呼叫。
    看門狗：每段允許 watchdog_factor × 預估時間（用共同斜率）+ 60 s。
    stop_event 被 set：PAUSE → (可選) 歸零（受同一個 interlock 保護、有看門狗）→ 回傳 False。
    任何例外：三軸 PAUSE 後重新 raise。"""
    say = log or (lambda *_args: None)
    require_hardware_config(mags)             # 在 try 之外：設定不合法時連 PAUSE 以外的指令都不送
    try:
        presets = verify_config(mags, warn=lambda m: say(f"⚠ {m}"))          # 每次掃描前再核對一次
        prev = tuple(mags[k].field() for k in "xyz")
        for i, tgt in enumerate(path):
            legs = plan_transition(prev, tgt)
            if len(legs) > 1:
                say(_("第 {n} 點需經中繼點：{waypoints}")
                    .format(n=i + 1, waypoints=[tuple(round(v, 3) for v in q) for q in legs[:-1]]))
            for leg in legs:
                tmo = leg_timeout_s(prev, leg, presets, factor=watchdog_factor)
                reached = ramp_vector(mags, *leg, interlock=interlock, stop_event=stop_event, poll=poll,
                                      log=log, on_poll=on_poll, timeout_s=tmo, presets=presets)
                if not reached:
                    if zero_on_stop:
                        say(_("使用者中止，三軸歸零中…"))
                        here = tuple(mags[k].field() for k in "xyz")
                        zero_all(mags, poll=poll, interlock=interlock, presets=presets, log=log,
                                 timeout_s=zero_timeout_s(here, presets, factor=watchdog_factor))
                    return False
                prev = tuple(mags[k].field() for k in "xyz")
            actual = prev
            if on_step is not None:
                on_step(i, tgt, actual)
        return True
    except Exception:
        _pause_all(mags)
        raise


# ---------- 模擬的 430（介面與 AMI430 相同；沒接硬體時用） ----------
class SimAMI430:
    """以目前斜率線性逼近目標；speed = 時間倍率（60 → 1 秒代表 1 分鐘）。
    比照真機（rev14）：limits() 回報「目前」的斜率設定（不是 config）；HOLDING/AT ZERO 時改目標會立刻開始
    ramp（p.149）；QUENCH 中 RAMP/ZERO 被拒絕（InstrumentError，像真機的 -302），PAUSE 不會清除 quench。
    測試用旗標：sim_units（假裝面板單位被改）、sim_link_down（假裝連線中斷：所有指令 raise ConnectionError，
    但物理照常進行——失聯的 430 會繼續走到目標）。"""

    simulated = True          # require_hardware_config() 靠這個屬性分辨模擬器與實機

    def __init__(self, axis, speed=60.0):
        self.axis, self.cfg, self.speed = axis, MAGNET_CONFIG[axis], speed
        self.name = "SIM_" + self.cfg["name"]
        self.ip, self.port = "sim", 0
        self.rate = self.cfg["ramp_rate_t_per_min"]
        self.upper = self.cfg["field_limit_t"]
        self.sim_units = tuple(EXPECTED_UNITS)
        self.sim_link_down = False
        self.sim_reject_at_rest = False             # 模擬「HOLDING/AT ZERO 時拒絕 PAUSE、AT ZERO 時拒絕 ZERO/RAMP」的韌體
        self.broken = False
        self._b = self._target = 0.0
        self._state, self._t = 8, time.time()
        self._nq = 0
        self._lock = threading.RLock()

    def _io(self):
        if self.sim_link_down:
            raise ConnectionError(_("{name}: 模擬連線中斷").format(name=self.name))
        if self.broken:
            raise ConnectionError(_("{name}: 連線已關閉").format(name=self.name))

    def _advance(self):
        now = time.time()
        dt = (now - self._t) * self.speed
        self._t = now
        if self._state in (1, 6):
            tgt = self._target if self._state == 1 else 0.0
            step = self.rate / 60.0 * dt
            if abs(tgt - self._b) <= step:
                self._b, self._state = tgt, (2 if self._state == 1 else 8)
            else:
                self._b += math.copysign(step, tgt - self._b)

    def idn(self):
        self._io()
        return f"SIMULATED,MODEL 430,{self.cfg['serial']},0.00"

    def units(self):
        self._io()
        return tuple(self.sim_units)

    def errors(self):
        self._io()
        return []

    def error_count(self):
        self._io()
        return 0

    def persistent(self):
        self._io()
        return False

    def pswitch_installed(self):
        self._io()
        return False

    def close(self):
        self.broken = True

    def require_units(self, expected=EXPECTED_UNITS):
        self._io()
        if tuple(self.sim_units) != tuple(expected):
            raise RuntimeError(_("{name}: 430 單位為 {units}，本程式假設 {expected}")
                               .format(name=self.name, units=tuple(self.sim_units), expected=tuple(expected)))
        return tuple(self.sim_units)

    def emergency_pause(self, timeout=2.0):
        """模擬「開新連線送 PAUSE」：連線中斷時一樣失敗。"""
        if self.sim_link_down:
            raise ConnectionError(_("{name}: 模擬連線中斷（新連線也連不上）").format(name=self.name))
        with self._lock:
            self._advance()
            if self._state != 7:
                self._state = 3
        return True

    def state(self):
        self._io()
        with self._lock:
            self._advance()
            return self._state

    def state_name(self):
        return STATE_NAMES.get(self.state(), "?")

    def field(self):
        self._io()
        with self._lock:
            self._advance()
            return self._b

    def current(self):
        return self.field() / self.cfg["coil_constant_t_per_a"]

    def target(self):
        self._io()
        return self._target

    def quenched(self):
        self._io()
        return self._state == 7

    def quench_count(self):
        self._io()
        return self._nq

    def sim_quench(self):
        """測試用：模擬一次 quench（state 7，場降到 0）"""
        with self._lock:
            self._advance()
            self._state, self._b = 7, 0.0
            self._nq += 1

    def clear_quench(self):
        self._io()
        with self._lock:
            self._advance()
            if self._state == 7:
                self._state = 3

    def limits(self):
        self._io()
        c = self.cfg
        return {"coil_const": c["coil_constant_t_per_a"], "current_limit": c["current_limit_a"],
                "max_field": c["coil_constant_t_per_a"] * c["current_limit_a"],
                "segments": [(self.rate, self.upper)], "units": tuple(self.sim_units)}

    def set_ramp_rate(self, rate, upper_bound, segment=1):
        self._io()
        rate, upper_bound = float(rate), float(upper_bound)
        if not (math.isfinite(rate) and rate > 0 and math.isfinite(upper_bound) and upper_bound > 0):
            raise ValueError(_("{name}: 斜率 {rate} / 段上限 {upper} 不合法")
                             .format(name=self.name, rate=rate, upper=upper_bound))
        with self._lock:
            self._advance()
            self.rate, self.upper = rate, upper_bound

    def set_target(self, field, max_field=None):
        self._io()
        field = float(field)
        if not math.isfinite(field):
            raise ValueError(_("{name}: 目標 {field} 不是有限數").format(name=self.name, field=field))
        lim = AXIS_LIMITS[self.axis] if max_field is None else max_field
        if abs(field) > lim:
            raise ValueError(_("{name}: 目標 {field} 超過單軸上限 {limit}")
                             .format(name=self.name, field=field, limit=lim))
        with self._lock:
            self._advance()
            self._target = field
            if self._state in (2, 8) and abs(field - self._b) > 1e-12:
                self._state = 1               # 真機：不在 PAUSED 時改目標會立刻開始 ramp（rev14 p.149）

    def ramp(self):
        self._io()
        with self._lock:
            self._advance()
            if self._state == 7:
                raise InstrumentError(_("{name}：430 拒絕「RAMP」：-302,\"Quench condition\"").format(name=self.name))
            if self.sim_reject_at_rest and self._state == 8:
                if abs(self._target - self._b) > 1e-12:
                    raise InstrumentError(_("{name}：430 拒絕「RAMP」：-109,\"N/A in present mode\"")
                                          .format(name=self.name))
                return False
            self._state = 2 if abs(self._target - self._b) < 1e-12 else 1
            return True

    def pause(self):
        """回傳 True = 已 PAUSED；False = 被拒絕但本來就沒在動（QUENCH，或 sim_reject_at_rest 模擬的韌體）。"""
        self._io()
        with self._lock:
            self._advance()
            if self._state == 7 or (self.sim_reject_at_rest and self._state in (2, 8)):
                return False
            self._state = 3
            return True

    def zero(self):
        self._io()
        with self._lock:
            self._advance()
            if self._state == 7:
                raise InstrumentError(_("{name}：430 拒絕「ZERO」：-302,\"Quench condition\"").format(name=self.name))
            if self.sim_reject_at_rest and self._state == 8:
                return False
            self._state = 8 if abs(self._b) < 1e-12 else 6
            return True
