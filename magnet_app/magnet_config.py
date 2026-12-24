"""
每台設備專屬的磁鐵設定（三台 AMI 430 的位址、名稱、序號、coil constant、電流上限、場上限、斜率上限）。

這些數值不寫在程式裡，也不進版控：
  magnet_config.json          本機設定檔（.gitignore 已排除）。由使用者依「自己的」磁鐵規格書與 430 設定填寫。
  magnet_config.example.json  範例檔（佔位值）。複製成 magnet_config.json 再改；範例檔本身不能用於實機。

載入規則（fail-safe）：
  • 檔案存在且通過 validate_magnet_config() → 正常使用。
  • 檔案不存在、格式錯、數值不合法、或仍是範例檔 → load_magnet_config() raise MagnetConfigError。
    vector_sweep_core 這時改用 simulation_config()（只給模擬器用的佔位值）；它的向量函式
    （verify_config、ramp_vector、zero_all、run_sweep）與 GUI 的實機連線都會拒絕實機，
    絕不會默默拿範例值去操作真的磁鐵。
    注意：底層驅動 ami430_control.AMI430 不讀這個設定檔，也不受這道關卡管制 —— 直接使用該類別時，
    只有 430 自己的單軸上限（coil constant × 電流上限）有效，沒有三軸合成場的允許區域檢查。
  • 環境變數 MAGNET_CONFIG_FILE 可指定另一個設定檔路徑（測試用它指向 tests/ 裡的測試設定）。

只用標準函式庫。
"""
import copy
import json
import math
import os

from i18n import tr as _

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILENAME = "magnet_config.json"
EXAMPLE_FILENAME = "magnet_config.example.json"
ENV_VAR = "MAGNET_CONFIG_FILE"
EXAMPLE_FLAG = "_example"                 # 範例檔裡的標記；留著它的檔案不能用於實機

AXES = ("x", "y", "z")
STRING_KEYS = ("ip", "name", "serial")
NUMBER_KEYS = ("coil_constant_t_per_a", "current_limit_a", "field_limit_t", "ramp_rate_t_per_min")
AXIS_KEYS = STRING_KEYS + NUMBER_KEYS
MIN_NAME_LEN = 3                          # verify_config() 用「包含」比對名稱與序號，太短等於沒核對
MIN_SERIAL_LEN = 5

# 只給模擬器用的佔位值（沒有 magnet_config.json 時 GUI 的模擬模式、SimAMI430 用這組）。
# 不是任何一顆真磁鐵的數值；vector_sweep_core 不允許用它連線或操作實機。
SIMULATION_CONFIG = {
    "x": {"ip": "192.0.2.11", "name": "X-AXIS", "serial": "430-00-001",
          "coil_constant_t_per_a": 0.016, "current_limit_a": 65.0,
          "field_limit_t": 1.0, "ramp_rate_t_per_min": 0.05},
    "y": {"ip": "192.0.2.12", "name": "Y-AXIS", "serial": "430-00-002",
          "coil_constant_t_per_a": 0.016, "current_limit_a": 65.0,
          "field_limit_t": 1.0, "ramp_rate_t_per_min": 0.05},
    "z": {"ip": "192.0.2.13", "name": "Z-AXIS", "serial": "430-00-003",
          "coil_constant_t_per_a": 0.044, "current_limit_a": 70.0,
          "field_limit_t": 3.0, "ramp_rate_t_per_min": 0.05},
}


class MagnetConfigError(RuntimeError):
    """magnet_config.json 不存在或內容不合法；或在沒有合法設定的情況下嘗試連線/操作實機。"""


def default_config_path():
    """設定檔路徑：環境變數 MAGNET_CONFIG_FILE（有設且非空白），否則是本模組旁邊的 magnet_config.json。"""
    env = (os.environ.get(ENV_VAR) or "").strip()
    return os.path.abspath(env) if env else os.path.join(HERE, CONFIG_FILENAME)


def example_path():
    return os.path.join(HERE, EXAMPLE_FILENAME)


def simulation_config():
    """模擬用佔位設定的副本。"""
    return copy.deepcopy(SIMULATION_CONFIG)


def setup_hint(path=None):
    """告訴使用者怎麼建立設定檔（這段訊息是實機被拒絕時看到的第一句話；依介面語言顯示中文或英文）。
    path 指到範例檔本身時（MAGNET_CONFIG_FILE 設成範例檔），複製的目的地改說預設的 magnet_config.json。"""
    path = path or default_config_path()
    if os.path.basename(path).lower() == EXAMPLE_FILENAME.lower():
        path = os.path.join(HERE, CONFIG_FILENAME)
    return _("請把 {example} 複製成 {path}，依照你自己的磁鐵規格書與三台 430 的實際設定填入每一個欄位，"
             "並刪掉 \"{flag}\" 那一行。沒有合法的設定檔時只能使用模擬模式。").format(
                 example=EXAMPLE_FILENAME, path=path, flag=EXAMPLE_FLAG)


def _number(value, where):
    # bool 是 int 的子類別，要先擋；字串（"0.05"）也不接受，避免打錯型別卻被默默轉換
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MagnetConfigError(_("{where} 必須是數字（JSON number），讀到 {value!r}").format(where=where, value=value))
    try:
        value = float(value)
    except OverflowError:                 # 位數極多的整數轉不成 float：當成「不是有限的數」拒絕，不讓它變成 traceback
        raise MagnetConfigError(_("{where} 必須是有限的數，讀到的整數太大").format(where=where)) from None
    if not math.isfinite(value):
        raise MagnetConfigError(_("{where} 必須是有限的數，讀到 {value!r}").format(where=where, value=value))
    if value <= 0:
        raise MagnetConfigError(_("{where} 必須大於 0，讀到 {value!r}").format(where=where, value=value))
    return value


def _string(value, where, min_len=1):
    if not isinstance(value, str):
        raise MagnetConfigError(_("{where} 必須是字串，讀到 {value!r}").format(where=where, value=value))
    if value != value.strip() or any(ch.isspace() for ch in value):
        raise MagnetConfigError(_("{where} 不可含空白字元，讀到 {value!r}").format(where=where, value=value))
    if len(value) < min_len:
        raise MagnetConfigError(_("{where} 至少要 {min_len} 個字元，讀到 {value!r}")
                                .format(where=where, min_len=min_len, value=value))
    return value


def validate_magnet_config(data, allow_example=False):
    """嚴格檢查 json 讀出的內容，回傳 {"x": {...}, "y": {...}, "z": {...}}（新的 dict，數值都是 float）。
    任何問題都 raise MagnetConfigError。檢查項目：
      • 最上層是物件；以 "_" 開頭的鍵是註解（忽略）；其餘只能有 "axes"
      • "_example" 為 true 的是範例檔，除非 allow_example=True 否則拒絕
      • axes 剛好是 x、y、z 三軸；每軸剛好是 AXIS_KEYS 這七個欄位，不能多也不能少
      • ip / name / serial：不含空白的字串；name 至少 3 字元、serial 至少 5 字元（verify_config 用包含比對）；
        三軸互不相同，而且任一軸的 name / serial 不可是另一軸的子字串（否則接錯軸也核對得過）
      • 四個數值：JSON number（不接受布林、字串）、有限（拒絕 NaN / inf）、大於 0
      • field_limit_t 不可超過 coil_constant_t_per_a × current_limit_a（和 verify_config 同一條規則）"""
    if not isinstance(data, dict):
        raise MagnetConfigError(_("設定檔最上層必須是 JSON 物件"))
    unknown = sorted(k for k in data if not k.startswith("_") and k != "axes")
    if unknown:
        raise MagnetConfigError(_("設定檔有不認得的鍵：{unknown}（註解請用 \"_\" 開頭的鍵）").format(unknown=unknown))
    flag = data.get(EXAMPLE_FLAG, False)
    if not isinstance(flag, bool):
        raise MagnetConfigError(_("\"{flag}\" 只能是 true 或 false").format(flag=EXAMPLE_FLAG))
    if flag and not allow_example:
        raise MagnetConfigError(_("這還是範例檔（\"{flag}\": true），裡面是佔位值，不能用於實機").format(flag=EXAMPLE_FLAG))
    axes = data.get("axes")
    if not isinstance(axes, dict):
        raise MagnetConfigError(_("設定檔缺少 \"axes\" 物件"))
    if sorted(axes) != sorted(AXES):
        raise MagnetConfigError(_("\"axes\" 必須剛好是 x、y、z 三軸，讀到 {found}").format(found=sorted(axes)))
    out = {}
    for k in AXES:
        c = axes[k]
        if not isinstance(c, dict):
            raise MagnetConfigError(_("axes.{axis} 必須是 JSON 物件").format(axis=k))
        missing = [key for key in AXIS_KEYS if key not in c]
        extra = sorted(key for key in c if key not in AXIS_KEYS)
        if missing:
            raise MagnetConfigError(_("axes.{axis} 缺少欄位：{missing}").format(axis=k, missing=missing))
        if extra:
            raise MagnetConfigError(_("axes.{axis} 有不認得的欄位：{extra}").format(axis=k, extra=extra))
        entry = {
            "ip": _string(c["ip"], f"axes.{k}.ip"),
            "name": _string(c["name"], f"axes.{k}.name", MIN_NAME_LEN),
            "serial": _string(c["serial"], f"axes.{k}.serial", MIN_SERIAL_LEN),
        }
        for key in NUMBER_KEYS:
            entry[key] = _number(c[key], f"axes.{k}.{key}")
        max_field = entry["coil_constant_t_per_a"] * entry["current_limit_a"]
        if entry["field_limit_t"] > max_field + 1e-6:
            raise MagnetConfigError(_("axes.{axis}.field_limit_t {field_limit} 超過 "
                                      "coil_constant × current_limit = {max_field:.4f} T")
                                    .format(axis=k, field_limit=entry["field_limit_t"], max_field=max_field))
        out[k] = entry
    for key in STRING_KEYS:
        for a in AXES:
            for b in AXES:
                if a < b and out[a][key].upper() == out[b][key].upper():
                    raise MagnetConfigError(_("axes.{a}.{key} 與 axes.{b}.{key} 相同（{value!r}）；三軸必須各不相同")
                                            .format(a=a, b=b, key=key, value=out[a][key]))
    for key in ("name", "serial"):
        for a in AXES:
            for b in AXES:
                if a != b and out[a][key].upper() in out[b][key].upper():
                    raise MagnetConfigError(_("axes.{a}.{key} {value_a!r} 是 axes.{b}.{key} {value_b!r} 的一部分；"
                                              "這樣接錯軸時核對不出來")
                                            .format(a=a, b=b, key=key, value_a=out[a][key], value_b=out[b][key]))
    return out


def _reject_constant(name):
    raise MagnetConfigError(_("設定檔含有不合法的數值 {name}").format(name=name))


def _no_duplicate_keys(pairs):
    seen = {}
    for k, v in pairs:
        if k in seen:
            raise MagnetConfigError(_("設定檔有重複的鍵 {key!r}").format(key=k))
        seen[k] = v
    return seen


def load_magnet_config(path=None, allow_example=False):
    """讀取並驗證設定檔，回傳 {"x": {...}, "y": {...}, "z": {...}}。
    檔案不存在、讀不到、不是合法 JSON、含 NaN/Infinity、重複的鍵、或內容不合法 → raise MagnetConfigError
    （訊息含檔案路徑與 setup_hint()）。不會退回任何預設值。"""
    path = path or default_config_path()
    try:
        if not os.path.isfile(path):
            raise MagnetConfigError(_("找不到這個檔案"))
        try:
            with open(path, encoding="utf-8-sig") as f:
                data = json.load(f, parse_constant=_reject_constant, object_pairs_hook=_no_duplicate_keys)
        except MagnetConfigError:
            raise
        except (OSError, ValueError, RecursionError) as ex:
            raise MagnetConfigError(_("讀不到或不是合法的 JSON（{kind}: {error}）")
                                    .format(kind=type(ex).__name__, error=ex)) from None
        return validate_magnet_config(data, allow_example=allow_example)
    except MagnetConfigError as ex:
        raise MagnetConfigError(_("磁鐵設定檔 {path} 不能使用：{reason}\n{hint}")
                                .format(path=path, reason=ex, hint=setup_hint(path))) from None
