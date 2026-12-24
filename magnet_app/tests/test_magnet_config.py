"""magnet_config 測試：設定檔的載入與嚴格驗證；沒有合法設定檔時模擬器照常運作、實機一律被拒絕。"""
import copy
import json
import os
import subprocess
import sys
import textwrap

import pytest

import magnet_config as mc
import vector_sweep_core as core
from magnet_config import MagnetConfigError, load_magnet_config, validate_magnet_config

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)

GOOD = {
    "_readme": "comment keys are ignored",
    "axes": {
        "x": {"ip": "192.0.2.31", "name": "UNIT_X-AX", "serial": "430-98-001",
              "coil_constant_t_per_a": 0.016, "current_limit_a": 65.0, "field_limit_t": 1.0,
              "ramp_rate_t_per_min": 0.05},
        "y": {"ip": "192.0.2.32", "name": "UNIT_Y-AX", "serial": "430-98-002",
              "coil_constant_t_per_a": 0.016, "current_limit_a": 65.0, "field_limit_t": 1.0,
              "ramp_rate_t_per_min": 0.05},
        "z": {"ip": "192.0.2.33", "name": "UNIT_Z-AX", "serial": "430-98-003",
              "coil_constant_t_per_a": 0.044, "current_limit_a": 70, "field_limit_t": 3.0,
              "ramp_rate_t_per_min": 0.05},
    },
}


def good():
    return copy.deepcopy(GOOD)


def write(tmp_path, text, name="magnet_config.json"):
    p = tmp_path / name
    p.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")
    return str(p)


# ---------- 合法的檔案 ----------
def test_valid_file_is_accepted(tmp_path):
    cfg = load_magnet_config(write(tmp_path, good()))
    assert set(cfg) == {"x", "y", "z"}
    assert cfg["x"] == {"ip": "192.0.2.31", "name": "UNIT_X-AX", "serial": "430-98-001",
                        "coil_constant_t_per_a": 0.016, "current_limit_a": 65.0, "field_limit_t": 1.0,
                        "ramp_rate_t_per_min": 0.05}
    assert cfg["z"]["current_limit_a"] == 70.0 and isinstance(cfg["z"]["current_limit_a"], float)   # 整數 → float
    assert "_readme" not in cfg


def test_utf8_bom_is_accepted(tmp_path):
    p = tmp_path / "magnet_config.json"
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps(good()).encode("utf-8"))      # 記事本存出來的 UTF-8 帶 BOM
    assert load_magnet_config(str(p))["y"]["serial"] == "430-98-002"


def test_tests_run_on_their_own_configuration():
    """測試不可讀到使用者本機的 magnet_config.json，也不可依賴範例檔。"""
    assert core.MAGNET_CONFIG_ERROR is None and core.hardware_config_ok()
    assert os.path.samefile(core.MAGNET_CONFIG_FILE, os.path.join(HERE, "magnet_config_for_tests.json"))
    assert core.MAGNET_CONFIG == load_magnet_config(os.path.join(HERE, "magnet_config_for_tests.json"))
    core.require_hardware_config()                       # 合法設定：不 raise


# ---------- 檔案層級的錯誤 ----------
def test_missing_file_is_refused(tmp_path):
    path = str(tmp_path / "magnet_config.json")
    with pytest.raises(MagnetConfigError) as ei:
        load_magnet_config(path)
    msg = str(ei.value)
    assert path in msg and mc.EXAMPLE_FILENAME in msg and "複製" in msg        # 告訴使用者怎麼做
    assert "找不到這個檔案" in msg and "Copy" not in msg                       # 中文介面只顯示中文


def test_messages_follow_the_interface_language(tmp_path):
    """英文介面：拒絕的原因、欄位層級的細節與建立設定檔的說明都是英文，沒有中文。"""
    import re
    import i18n
    cjk = re.compile("[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]")
    i18n.set_language("en")
    path = str(tmp_path / "magnet_config.json")
    cases = [path, mc.example_path(), write(tmp_path, "{not json", "bad.json")]
    d = good()
    d["axes"]["x"]["serial"] = "430"
    cases.append(write(tmp_path, d, "short.json"))
    d = good()
    d["axes"]["y"]["field_limit_t"] = "1.0"
    cases.append(write(tmp_path, d, "string.json"))
    for p in cases:
        with pytest.raises(MagnetConfigError) as ei:
            load_magnet_config(p)
        msg = str(ei.value)
        assert not cjk.search(msg.replace(APP, "<app>").replace(str(tmp_path), "<tmp>")), msg   # 路徑本身可能含中文
        assert "cannot be used" in msg and "Copy " + mc.EXAMPLE_FILENAME in msg, msg
    assert "the file was not found" in str(pytest.raises(MagnetConfigError, load_magnet_config, path).value)
    assert not cjk.search(mc.setup_hint(os.path.join("somewhere", "magnet_config.json")))


def test_setup_hint_never_says_to_copy_the_example_onto_itself():
    hint = mc.setup_hint(mc.example_path())
    assert os.path.join(APP, mc.CONFIG_FILENAME) in hint
    assert hint.count(mc.EXAMPLE_FILENAME) == 1                              # 只出現在「來源」，不是目的地
    other = os.path.join(APP, "somewhere", "my.json")
    assert other in mc.setup_hint(other)


@pytest.mark.parametrize("text", [
    "",                                   # 空檔
    "{not json",                          # 語法錯
    "[1, 2, 3]",                          # 最上層不是物件
    "null",
    '"axes"',
])
def test_not_a_json_object_is_refused(tmp_path, text):
    with pytest.raises(MagnetConfigError):
        load_magnet_config(write(tmp_path, text))


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
@pytest.mark.parametrize("key", mc.NUMBER_KEYS)
def test_nan_and_inf_literals_are_refused(tmp_path, literal, key):
    d = good()
    d["axes"]["x"][key] = "@@"
    text = json.dumps(d).replace('"@@"', literal)
    assert literal in text
    with pytest.raises(MagnetConfigError):
        load_magnet_config(write(tmp_path, text))


def test_overflowing_number_is_refused(tmp_path):
    text = json.dumps(good()).replace('"field_limit_t": 3.0', '"field_limit_t": 1e999')    # json 讀成 inf
    assert "1e999" in text
    with pytest.raises(MagnetConfigError, match="有限"):
        load_magnet_config(write(tmp_path, text))


def test_huge_integer_is_refused_cleanly(tmp_path):
    """400 位數的整數：json 讀成 int，float() 會 OverflowError —— 必須是乾淨的 MagnetConfigError。"""
    text = json.dumps(good()).replace('"current_limit_a": 70', '"current_limit_a": 1' + "0" * 400)
    assert "0" * 400 in text
    with pytest.raises(MagnetConfigError, match="有限"):
        load_magnet_config(write(tmp_path, text))
    d = good()
    d["axes"]["z"]["current_limit_a"] = 10 ** 400
    with pytest.raises(MagnetConfigError, match="axes.z.current_limit_a"):
        validate_magnet_config(d)


def test_duplicate_keys_are_refused(tmp_path):
    text = json.dumps(good()).replace('"ip": "192.0.2.31"', '"ip": "192.0.2.31", "ip": "192.0.2.99"')
    with pytest.raises(MagnetConfigError, match="重複"):
        load_magnet_config(write(tmp_path, text))


def test_example_file_is_valid_but_refused_for_hardware():
    path = mc.example_path()
    assert os.path.isfile(path)
    with pytest.raises(MagnetConfigError, match="範例檔"):
        load_magnet_config(path)                                 # 範例檔不能直接拿來用
    cfg = load_magnet_config(path, allow_example=True)            # 但除了標記以外格式必須合法
    assert set(cfg) == {"x", "y", "z"}
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    assert raw["_example"] is True and raw["_readme"]


def test_copied_example_with_flag_left_in_is_refused(tmp_path):
    d = good()
    d["_example"] = True
    with pytest.raises(MagnetConfigError, match="範例檔"):
        load_magnet_config(write(tmp_path, d))
    d["_example"] = False
    assert set(load_magnet_config(write(tmp_path, d))) == {"x", "y", "z"}
    d["_example"] = "no"
    with pytest.raises(MagnetConfigError):
        load_magnet_config(write(tmp_path, d))


# ---------- 內容的錯誤 ----------
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), 0, 0.0, -0.05, -1,
                                 True, False, None, "0.05", "", [0.05], {"v": 0.05}])
@pytest.mark.parametrize("key", mc.NUMBER_KEYS)
def test_invalid_numbers_are_rejected(key, bad):
    d = good()
    d["axes"]["y"][key] = bad
    with pytest.raises(MagnetConfigError, match="axes.y." + key):
        validate_magnet_config(d)


@pytest.mark.parametrize("key", mc.STRING_KEYS)
@pytest.mark.parametrize("bad", ["", " ", "has space", " lead", "trail ", "tab\there", 123, None, True, ["a"]])
def test_invalid_strings_are_rejected(key, bad):
    d = good()
    d["axes"]["x"][key] = bad
    with pytest.raises(MagnetConfigError, match="axes.x." + key):
        validate_magnet_config(d)


def test_identity_strings_must_be_long_enough_to_mean_something():
    d = good()
    d["axes"]["x"]["name"] = "X"                      # verify_config 用包含比對：太短等於沒核對
    with pytest.raises(MagnetConfigError, match="axes.x.name"):
        validate_magnet_config(d)
    d = good()
    d["axes"]["x"]["serial"] = "430"
    with pytest.raises(MagnetConfigError, match="axes.x.serial"):
        validate_magnet_config(d)


@pytest.mark.parametrize("key", mc.AXIS_KEYS)
def test_missing_field_is_rejected(key):
    d = good()
    del d["axes"]["z"][key]
    with pytest.raises(MagnetConfigError, match="缺少"):
        validate_magnet_config(d)


def test_unknown_keys_are_rejected():
    d = good()
    d["axes"]["x"]["field_limit_T"] = 1.0             # 打錯大小寫
    with pytest.raises(MagnetConfigError, match="不認得"):
        validate_magnet_config(d)
    d = good()
    d["vector"] = {"sphere_t": 9.0}
    with pytest.raises(MagnetConfigError, match="不認得"):
        validate_magnet_config(d)


@pytest.mark.parametrize("mutate", [
    lambda d: d.pop("axes"),
    lambda d: d.__setitem__("axes", []),
    lambda d: d["axes"].pop("y"),
    lambda d: d["axes"].__setitem__("w", copy.deepcopy(d["axes"]["x"])),
    lambda d: d["axes"].__setitem__("X", d["axes"].pop("x")),
    lambda d: d["axes"].__setitem__("x", "192.0.2.31"),
])
def test_axes_must_be_exactly_xyz_objects(mutate):
    d = good()
    mutate(d)
    with pytest.raises(MagnetConfigError):
        validate_magnet_config(d)


@pytest.mark.parametrize("top", [None, [], "axes", 3, True])
def test_top_level_must_be_an_object(top):
    with pytest.raises(MagnetConfigError):
        validate_magnet_config(top)


@pytest.mark.parametrize("key", mc.STRING_KEYS)
def test_axes_must_not_share_address_name_or_serial(key):
    d = good()
    d["axes"]["y"][key] = d["axes"]["x"][key]
    with pytest.raises(MagnetConfigError, match="相同"):
        validate_magnet_config(d)


def test_name_or_serial_contained_in_another_axis_is_rejected():
    d = good()
    d["axes"]["x"]["name"] = "UNIT"                   # "UNIT" 也包含在 UNIT_Y-AX 裡：接錯軸核對不出來
    with pytest.raises(MagnetConfigError, match="一部分"):
        validate_magnet_config(d)
    d = good()
    d["axes"]["z"]["serial"] = "430-98-0021"          # 包含 Y 軸的 430-98-002
    with pytest.raises(MagnetConfigError, match="一部分"):
        validate_magnet_config(d)


def test_field_limit_above_coil_times_current_is_rejected():
    d = good()
    d["axes"]["x"]["field_limit_t"] = 1.2             # 0.016 × 65 = 1.04
    with pytest.raises(MagnetConfigError, match="coil_constant"):
        validate_magnet_config(d)


def test_validation_does_not_modify_input_and_returns_new_objects():
    d = good()
    before = copy.deepcopy(d)
    out = validate_magnet_config(d)
    assert d == before
    out["x"]["field_limit_t"] = 99.0
    assert d["axes"]["x"]["field_limit_t"] == 1.0


def test_simulation_config_is_valid_and_a_copy():
    sim = mc.simulation_config()
    assert validate_magnet_config({"axes": sim}) == sim
    sim["x"]["field_limit_t"] = 99.0
    assert mc.SIMULATION_CONFIG["x"]["field_limit_t"] == 1.0


def test_default_path_honours_environment_variable(monkeypatch, tmp_path):
    monkeypatch.delenv(mc.ENV_VAR, raising=False)
    assert mc.default_config_path() == os.path.join(APP, "magnet_config.json")
    monkeypatch.setenv(mc.ENV_VAR, "   ")
    assert mc.default_config_path() == os.path.join(APP, "magnet_config.json")
    monkeypatch.setenv(mc.ENV_VAR, str(tmp_path / "other.json"))
    assert mc.default_config_path() == str(tmp_path / "other.json")


# ---------- 沒有合法設定檔：模擬器可用，實機被拒絕 ----------
class RecordingMagnet:
    """假裝是一台實機 430（沒有 simulated 屬性）；記下所有被呼叫的方法。被呼叫任何方法都代表防線失效。"""

    def __init__(self):
        self.calls = []
        self.name = "REAL"

    def __getattr__(self, attr):
        if attr.startswith("__"):
            raise AttributeError(attr)

        def method(*a, **kw):
            self.calls.append(attr)
            raise AssertionError(f"實機不該收到 {attr}()")
        return method


def real_mags():
    return {k: RecordingMagnet() for k in "xyz"}


def sim_mags(speed=6000.0):
    return {k: core.SimAMI430(k, speed=speed) for k in "xyz"}


@pytest.fixture
def no_config(monkeypatch):
    monkeypatch.setattr(core, "MAGNET_CONFIG_ERROR", "磁鐵設定檔 … 不能使用：找不到這個檔案")


def test_without_config_every_hardware_entry_point_refuses(no_config):
    assert not core.hardware_config_ok()
    with pytest.raises(MagnetConfigError, match="REFUSED"):
        core.require_hardware_config()
    for call in (lambda m: core.require_hardware_config(m),
                 lambda m: core.verify_config(m),
                 lambda m: core.ramp_vector(m, 0.1, 0.0, 0.0, log=None),
                 lambda m: core.zero_all(m),
                 lambda m: core.run_sweep(m, [(0.1, 0.0, 0.0)], log=None)):
        mags = real_mags()
        with pytest.raises(MagnetConfigError, match="REFUSED"):
            call(mags)
        assert all(m.calls == [] for m in mags.values())          # 一個指令都沒送出


def test_without_config_one_real_axis_among_simulators_is_refused(no_config):
    mags = sim_mags()
    mags["z"] = RecordingMagnet()
    with pytest.raises(MagnetConfigError):
        core.ramp_vector(mags, 0.1, 0.0, 0.0, log=None)
    assert mags["z"].calls == []
    assert mags["x"].state() == 8 and mags["x"].target() == 0.0      # 模擬軸也沒被動到


def test_simulated_attribute_must_be_exactly_true(no_config):
    mags = real_mags()
    for m in mags.values():
        m.simulated = "yes"                                       # 不是 True：不算模擬器
    with pytest.raises(MagnetConfigError):
        core.require_hardware_config(mags)


def test_without_config_the_simulator_still_works(no_config):
    mags = sim_mags()
    core.require_hardware_config(mags)                            # 全是模擬器：放行
    assert set(core.verify_config(mags)) == {"x", "y", "z"}
    assert core.run_sweep(mags, [(0.1, 0.0, 0.0), (0.0, 0.0, 0.1)], log=None, poll=0.01) is True
    assert core.zero_all(mags, poll=0.01) is True


def test_with_valid_config_non_simulated_magnets_are_not_blocked_by_the_gate():
    core.require_hardware_config(real_mags())                     # 合法設定（測試設定）：不 raise


def _run_snippet(code, env_file):
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", MAGNET_CONFIG_FILE=env_file)
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code)], cwd=APP, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)


IMPORT_SNIPPET = """
    import sys
    import vector_sweep_core as core
    import magnet_config as mc
    assert core.MAGNET_CONFIG_ERROR, "should have recorded why the file is unusable"
    assert not core.hardware_config_ok()
    assert core.MAGNET_CONFIG == mc.simulation_config()        # placeholders only
    assert core.HARD_LIMITS["sphere"] == 1.0 and core.HARD_LIMITS["zline"] == 3.0
    mags = {k: core.SimAMI430(k, speed=6000.0) for k in "xyz"}
    core.verify_config(mags)
    assert core.run_sweep(mags, [(0.1, 0.0, 0.0)], log=None, poll=0.01) is True
    assert core.zero_all(mags, poll=0.01) is True
    try:
        core.require_hardware_config()
    except core.MagnetConfigError as ex:
        assert "REFUSED" in str(ex) and core.MAGNET_CONFIG_ERROR in str(ex)
    else:
        sys.exit("hardware was not refused")

    class Real:
        name = "REAL"
        def __getattr__(self, a):
            if a == "simulated":
                raise AttributeError(a)
            raise SystemExit("real hardware was touched: " + a)
    for call in (core.verify_config, core.zero_all, lambda m: core.ramp_vector(m, 0.1, 0, 0),
                 lambda m: core.run_sweep(m, [(0.1, 0, 0)])):
        try:
            call({k: Real() for k in "xyz"})
        except core.MagnetConfigError:
            pass
        else:
            sys.exit("hardware was not refused")
    print("SNIPPET-OK")
"""


def test_import_with_missing_file_gives_simulation_only(tmp_path):
    r = _run_snippet(IMPORT_SNIPPET, str(tmp_path / "does_not_exist.json"))
    assert r.returncode == 0 and "SNIPPET-OK" in r.stdout, r.stdout + r.stderr
    assert "magnet_config.example.json" in r.stderr          # 啟動時的警告就告訴使用者怎麼做


def test_import_with_invalid_file_gives_simulation_only(tmp_path):
    d = good()
    d["axes"]["x"]["coil_constant_t_per_a"] = -0.016
    r = _run_snippet(IMPORT_SNIPPET, write(tmp_path, d))
    assert r.returncode == 0 and "SNIPPET-OK" in r.stdout, r.stdout + r.stderr


def test_import_with_example_file_gives_simulation_only():
    r = _run_snippet(IMPORT_SNIPPET, mc.example_path())
    assert r.returncode == 0 and "SNIPPET-OK" in r.stdout, r.stdout + r.stderr


def test_import_with_z_limit_below_the_vector_sphere_gives_simulation_only(tmp_path):
    d = good()
    d["axes"]["z"]["field_limit_t"] = 0.5              # 低於 VECTOR_CONFIG 的 1 T 球：允許區域不適用這種磁鐵
    r = _run_snippet(IMPORT_SNIPPET, write(tmp_path, d))
    assert r.returncode == 0 and "SNIPPET-OK" in r.stdout, r.stdout + r.stderr


def test_import_with_ramp_rate_below_the_floor_gives_simulation_only(tmp_path):
    d = good()
    for k in "xyz":
        d["axes"][k]["ramp_rate_t_per_min"] = 0.00005   # 低於 RATE_FLOOR_TMIN：set_user_limits() 會永遠 raise
    r = _run_snippet(IMPORT_SNIPPET + """
    assert "ramp_rate_t_per_min" in core.MAGNET_CONFIG_ERROR
    core.set_user_limits()                               # 不 raise：GUI 啟動時會呼叫它
    print("FLOOR-OK")
""", write(tmp_path, d))
    assert r.returncode == 0 and "SNIPPET-OK" in r.stdout and "FLOOR-OK" in r.stdout, r.stdout + r.stderr


def test_import_with_huge_integer_gives_simulation_only(tmp_path):
    text = json.dumps(good()).replace('"current_limit_a": 70', '"current_limit_a": 1' + "0" * 400)
    r = _run_snippet(IMPORT_SNIPPET, write(tmp_path, text))
    assert r.returncode == 0 and "SNIPPET-OK" in r.stdout, r.stdout + r.stderr


def test_import_with_valid_file_allows_hardware(tmp_path):
    code = """
        import vector_sweep_core as core
        assert core.MAGNET_CONFIG_ERROR is None and core.hardware_config_ok()
        core.require_hardware_config()
        assert core.MAGNET_CONFIG["x"]["serial"] == "430-98-001"
        assert core.AXIS_LIMITS == {"x": 1.0, "y": 1.0, "z": 3.0}
        print("SNIPPET-OK")
    """
    r = _run_snippet(code, write(tmp_path, good()))
    assert r.returncode == 0 and "SNIPPET-OK" in r.stdout, r.stdout + r.stderr
