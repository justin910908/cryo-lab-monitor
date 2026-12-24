"""介面語言（i18n.py）的測試，也是「中英文是否完整」的把關。

靜態檢查的範圍：magnet_app/*.py 與 tools/*.py（不含 tests/ 與使用者自己的 measure_hook.py）。
  1. 每個 _() / tr() / N_() 的中文字面值，在 locale/en/<模組名>.json 都有非空的英文。
  2. 英文的 {欄位} 和中文原文完全相同（名稱、轉換、格式規格都一樣）；英文裡沒有中文字或全形標點。
  3. 對照表沒有用不到的鍵；同一句中文在不同檔案的英文相同。
  4. _() 之外沒有中文字面值（docstring 除外；刻意不翻的列在 locale/allow/<模組名>.json 並寫明原因）。
  5. 用了 `from i18n import tr as _` 的檔案不可以再把 _ 當變數名稱（for _ in ...、a, _ = ...）。
以及執行期的行為：查不到就傳回原文、切換語言、語言的決定順序、字型清單。
"""
import ast
import glob
import json
import os
import re
import string
import threading

import pytest

import i18n

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.dirname(TESTS_DIR)
REPO_DIR = os.path.dirname(APP_DIR)
EN_DIR = os.path.join(APP_DIR, "locale", "en")
ALLOW_DIR = os.path.join(APP_DIR, "locale", "allow")

# 不掃描的檔案：使用者自己寫的量測掛鉤（不在版控裡）
EXCLUDED_FILES = {"measure_hook.py"}

# 中日韓文字、注音、中文標點、全形符號
CJK_RE = re.compile("[\u2e80-\u2fdf\u3000-\u303f\u3040-\u30ff\u3100-\u312f\u3400-\u4dbf\u4e00-\u9fff"
                    "\uf900-\ufaff\ufe30-\ufe4f\uff00-\uffef]")
PERCENT_RE = re.compile(r"%(?:\([^)]*\))?[-+0-9.]*[sdifgexr]")
TR_NAMES = {"_", "tr", "N_"}


def source_files():
    files = sorted(glob.glob(os.path.join(APP_DIR, "*.py")) + glob.glob(os.path.join(REPO_DIR, "tools", "*.py")))
    return [f for f in files if os.path.basename(f) not in EXCLUDED_FILES]


def module_name(path):
    return os.path.splitext(os.path.basename(path))[0]


SOURCE_FILES = source_files()
MODULES = {module_name(f): f for f in SOURCE_FILES}
IDS = [module_name(f) for f in SOURCE_FILES]


def _is_tr_call(node):
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    if isinstance(f, ast.Name):
        return f.id in TR_NAMES
    return (isinstance(f, ast.Attribute) and f.attr in ("tr", "N_")
            and isinstance(f.value, ast.Name) and f.value.id == "i18n")


def _imports_tr(tree):
    """這個檔案有沒有 from i18n import tr / N_（有的話 _()、tr()、N_() 才算翻譯呼叫）。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "i18n":
            return True
        if isinstance(node, ast.Import) and any(a.name == "i18n" for a in node.names):
            return True
    return False


class Scan:
    """一個 .py 檔的掃描結果。"""

    def __init__(self, path):
        self.path = path
        with open(path, encoding="utf-8") as f:
            self.tree = ast.parse(f.read(), filename=path)
        self.uses_i18n = _imports_tr(self.tree)
        self.translated = {}        # 中文字面值 → 行號（_() / tr() / N_() 的引數）
        self.bad_calls = []         # (行號, 原因)：_() 的引數不是單一字面值或變數
        self.untranslated = []      # (行號, 字面值)：_() 之外的中文字面值
        self.shadowing = []         # 行號：把 _ 當變數名稱
        wrapped, docstrings = set(), set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                docstrings.add(id(node.value))          # docstring 與單獨一行的字串：執行時沒有作用
            if self.uses_i18n and _is_tr_call(node):
                if len(node.args) != 1 or node.keywords:
                    self.bad_calls.append((node.lineno, "must be called with exactly one positional argument"))
                    continue
                arg = node.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    wrapped.add(id(arg))
                    self.translated.setdefault(arg.value, node.lineno)
                elif isinstance(arg, ast.JoinedStr):
                    self.bad_calls.append((node.lineno, "f-string inside _(): use _(\"... {name} ...\").format(name=...)"))
                elif isinstance(arg, ast.BinOp):
                    self.bad_calls.append((node.lineno, "concatenation or % inside _(): translate one whole literal"))
                elif isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute) and arg.func.attr == "format":
                    self.bad_calls.append((node.lineno, ".format() inside _(): write _(\"...\").format(...)"))
                elif isinstance(arg, ast.Constant):
                    self.bad_calls.append((node.lineno, "argument is not a string"))
            if self.uses_i18n:
                if isinstance(node, ast.Name) and node.id == "_" and isinstance(node.ctx, (ast.Store, ast.Del)):
                    self.shadowing.append(node.lineno)
                elif isinstance(node, ast.arg) and node.arg == "_":
                    self.shadowing.append(node.lineno)
                elif isinstance(node, ast.ExceptHandler) and node.name == "_":
                    self.shadowing.append(node.lineno)
                elif isinstance(node, (ast.Import, ast.ImportFrom)):
                    for a in node.names:
                        from_i18n = isinstance(node, ast.ImportFrom) and node.module == "i18n" and a.name == "tr"
                        if a.asname == "_" and not from_i18n:
                            self.shadowing.append(node.lineno)
        for node in ast.walk(self.tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and CJK_RE.search(node.value)
                    and id(node) not in wrapped and id(node) not in docstrings):
                self.untranslated.append((getattr(node, "lineno", 0), node.value))
        self.untranslated.sort()


_scans = {}


def scan(path):
    if path not in _scans:
        _scans[path] = Scan(path)
    return _scans[path]


def _load_json_strict(path):
    """讀 JSON；同一個物件裡鍵重複就 raise。"""
    def pairs(items):
        keys = [k for k, _v in items]
        dup = sorted({k for k in keys if keys.count(k) > 1})
        if dup:
            raise ValueError(f"duplicate keys: {dup}")
        return dict(items)
    with open(path, encoding="utf-8") as f:
        return json.load(f, object_pairs_hook=pairs)


def load_catalog(name):
    path = os.path.join(EN_DIR, name + ".json")
    return _load_json_strict(path) if os.path.exists(path) else {}


def load_allow(name):
    path = os.path.join(ALLOW_DIR, name + ".json")
    return _load_json_strict(path) if os.path.exists(path) else []


def fields(text):
    """str.format 的欄位集合 {(名稱, 轉換, 格式規格)}；text 不是合法的 format 字串時傳回 None。"""
    try:
        return {(name, conv or "", spec or "") for _lit, name, spec, conv in string.Formatter().parse(text)
                if name is not None}
    except ValueError:
        return None


def _where(path, line):
    return f"{os.path.relpath(path, REPO_DIR)}:{line}"


# ---------------------------------------------------------------- 靜態檢查（完整性把關）

def test_module_names_are_unique():
    assert len(MODULES) == len(SOURCE_FILES), "two scanned .py files share a name: their locale files would collide"
    assert "i18n" in MODULES and "check_env" in MODULES


@pytest.mark.parametrize("path", SOURCE_FILES, ids=IDS)
def test_tr_calls_are_well_formed(path):
    s = scan(path)
    assert not s.bad_calls, "\n".join(f"{_where(path, ln)}: {why}" for ln, why in s.bad_calls)


@pytest.mark.parametrize("path", SOURCE_FILES, ids=IDS)
def test_every_translatable_string_has_english(path):
    s = scan(path)
    cat = load_catalog(module_name(path))
    missing = [(ln, text) for text, ln in s.translated.items()
               if not (isinstance(cat.get(text), str) and cat[text].strip())]
    assert not missing, (f"missing in locale/en/{module_name(path)}.json:\n"
                         + "\n".join(f"{_where(path, ln)}: {text!r}" for ln, text in sorted(missing)))


@pytest.mark.parametrize("path", SOURCE_FILES, ids=IDS)
def test_placeholders_use_names(path):
    """有欄位的字串必須用具名欄位（{b:.3f}），不可以用 {} 或 {0}：英文語序不同時才排得動。"""
    bad = []
    for text, ln in scan(path).translated.items():
        fs = fields(text)
        if fs and any(not name or name[0].isdigit() for name, _c, _s in fs):
            bad.append(f"{_where(path, ln)}: {text!r}")
    assert not bad, "\n".join(bad)


@pytest.mark.parametrize("path", SOURCE_FILES, ids=IDS)
def test_no_chinese_outside_tr(path):
    """_() 之外不可以有中文字面值（docstring 除外）；刻意不翻的列在 locale/allow/<模組名>.json。"""
    s = scan(path)
    allowed = {e["literal"] for e in load_allow(module_name(path)) if isinstance(e, dict) and "literal" in e}
    left = [(ln, text) for ln, text in s.untranslated if text not in allowed]
    assert not left, (f"{len(left)} Chinese literal(s) outside _() in {os.path.relpath(path, REPO_DIR)} "
                      f"(wrap them in _() or list them in locale/allow/{module_name(path)}.json):\n"
                      + "\n".join(f"{_where(path, ln)}: {text!r}" for ln, text in left[:60])
                      + ("\n..." if len(left) > 60 else ""))


@pytest.mark.parametrize("path", SOURCE_FILES, ids=IDS)
def test_underscore_is_not_shadowed(path):
    s = scan(path)
    assert not s.shadowing, ("`_` is the translation function in this file; do not use it as a variable name: "
                             + ", ".join(_where(path, ln) for ln in sorted(set(s.shadowing))))


def _catalog_files():
    return sorted(glob.glob(os.path.join(EN_DIR, "*.json")))


def test_catalog_files_load_and_match_a_module():
    assert _catalog_files(), "no locale/en/*.json found"
    for path in _catalog_files():
        name = module_name(path)
        assert name in MODULES, f"{path}: there is no scanned module named {name}.py"
        data = _load_json_strict(path)
        assert isinstance(data, dict), path
        for k, v in data.items():
            assert isinstance(k, str) and k, (path, k)
            assert isinstance(v, str) and v.strip(), f"{path}: empty English text for {k!r}"
    assert i18n.catalog_errors() == []


def test_catalogs_have_no_unused_keys():
    for path in _catalog_files():
        name = module_name(path)
        used = set(scan(MODULES[name]).translated) if name in MODULES else set()
        unused = sorted(set(_load_json_strict(path)) - used)
        assert not unused, f"locale/en/{name}.json has keys that {name}.py does not use: {unused}"


def test_english_has_the_same_placeholders_and_no_chinese():
    bad = []
    for path in _catalog_files():
        for zh, en in _load_json_strict(path).items():
            where = f"locale/en/{os.path.basename(path)}: {zh!r}"
            if CJK_RE.search(en):
                bad.append(f"{where}: the English text contains Chinese characters or full-width punctuation: {en!r}")
            fz, fe = fields(zh), fields(en)
            if fz is not None and fe != fz:
                bad.append(f"{where}: placeholders differ: zh {sorted(fz)} / en "
                           f"{sorted(fe) if fe is not None else 'not a valid format string'}")
            if fz is None and (en.count("{"), en.count("}")) != (zh.count("{"), zh.count("}")):
                bad.append(f"{where}: braces differ from the source")
            if sorted(PERCENT_RE.findall(zh)) != sorted(PERCENT_RE.findall(en)):
                bad.append(f"{where}: %-format fields differ")
            if (zh.startswith("\n"), zh.endswith("\n")) != (en.startswith("\n"), en.endswith("\n")):
                bad.append(f"{where}: leading / trailing newline differs")
    assert not bad, "\n".join(bad)


def test_same_chinese_has_the_same_english_everywhere():
    seen, bad = {}, []
    for path in _catalog_files():
        for zh, en in _load_json_strict(path).items():
            if zh in seen and seen[zh][1] != en:
                bad.append(f"{zh!r}: {seen[zh][0]} says {seen[zh][1]!r}, {os.path.basename(path)} says {en!r}")
            seen.setdefault(zh, (os.path.basename(path), en))
    assert not bad, "the same Chinese text must have one English text:\n" + "\n".join(bad)


def test_allow_lists_are_well_formed_and_not_stale():
    for path in sorted(glob.glob(os.path.join(ALLOW_DIR, "*.json"))):
        name = module_name(path)
        assert name in MODULES, f"{path}: there is no scanned module named {name}.py"
        data = _load_json_strict(path)
        assert isinstance(data, list), f"{path}: must be a JSON list"
        literals = []
        for e in data:
            assert isinstance(e, dict) and set(e) == {"literal", "reason"}, f"{path}: bad entry {e!r}"
            assert isinstance(e["literal"], str) and CJK_RE.search(e["literal"]), f"{path}: {e!r}"
            assert isinstance(e["reason"], str) and len(e["reason"].strip()) >= 5, f"{path}: reason missing in {e!r}"
            literals.append(e["literal"])
        assert len(literals) == len(set(literals)), f"{path}: duplicate entries"
        present = {text for _ln, text in scan(MODULES[name]).untranslated}
        stale = sorted(set(literals) - present)
        assert not stale, f"{path}: entries that no longer occur in {name}.py: {stale}"


# ---------------------------------------------------------------- 執行期行為

KEY = "單元測試"                 # check_env.py 的一個鍵
KEY_EN = "Unit tests"


def test_conftest_forces_chinese():
    assert i18n.get_language() == "zh"
    assert i18n.language_source() == "explicit"
    assert os.environ[i18n.ENV_VAR] == "zh"
    assert i18n.tr(KEY) == KEY


def test_switching_language():
    assert i18n.set_language("en") == "en"
    assert i18n.get_language() == "en"
    assert i18n.tr(KEY) == KEY_EN
    assert i18n.set_language("zh") == "zh"
    assert i18n.tr(KEY) == KEY
    assert i18n.set_language("en-US") == "en" and i18n.set_language("zh_TW") == "zh"


def test_missing_translation_falls_back_to_chinese():
    i18n.set_language("en")
    assert i18n.tr("這一句沒有英文翻譯 {x}") == "這一句沒有英文翻譯 {x}"
    assert i18n.tr("") == ""


def test_tr_never_raises():
    i18n.set_language("en")
    for value in (None, 3, 2.5, b"x", ["a"], {"a": 1}, object):
        assert i18n.tr(value) is value
    assert i18n.N_(KEY) == KEY                       # N_() 只做標記


def test_placeholders_format_after_translation():
    src = "結束碼 {code}，請看上面的訊息"
    assert i18n.tr(src).format(code=3) == "結束碼 3，請看上面的訊息"
    i18n.set_language("en")
    assert i18n.tr(src).format(code=3) == "exit code 3; see the messages above"


def test_set_language_rejects_unknown():
    with pytest.raises(ValueError):
        i18n.set_language("fr")
    with pytest.raises(ValueError):
        i18n.set_language(5)
    assert i18n.get_language() == "zh"               # 沒有被改掉


def test_available_languages_and_names():
    assert i18n.available_languages() == ["zh", "en"]
    assert i18n.language_name("zh") == "繁體中文" and i18n.language_name("en") == "English"
    assert "Auto" in i18n.language_name("auto")
    for raw, want in (("zh", "zh"), ("ZH-tw", "zh"), ("zh_TW.UTF-8", "zh"), ("Chinese (Traditional)_Taiwan", "zh"),
                      ("en", "en"), ("EN_us", "en"), ("English_United States", "en"),
                      ("auto", None), ("", None), ("  ", None), (None, None), (1, None), ("fr", None)):
        assert i18n.normalize_language(raw) == want, raw


@pytest.fixture
def auto_language(monkeypatch, tmp_path):
    """取消明確指定，並把 settings.json 與系統語系換成測試可以控制的。"""
    settings = tmp_path / "settings.json"
    monkeypatch.setattr(i18n, "SETTINGS_FILE", str(settings))
    monkeypatch.delenv(i18n.ENV_VAR, raising=False)
    system = {"lang": "en"}
    monkeypatch.setattr(i18n, "_from_system", lambda: system["lang"])

    def configure(env=None, setting=None, system_lang="en", raw_settings=None):
        if env is None:
            monkeypatch.delenv(i18n.ENV_VAR, raising=False)
        else:
            monkeypatch.setenv(i18n.ENV_VAR, env)
        if raw_settings is not None:
            settings.write_text(raw_settings, encoding="utf-8")
        elif setting is None:
            if settings.exists():
                settings.unlink()
        else:
            settings.write_text(json.dumps({"language": setting}), encoding="utf-8")
        system["lang"] = system_lang
        return i18n.set_language(None), i18n.language_source()
    return configure


def test_selection_order(auto_language):
    assert auto_language(system_lang="zh") == ("zh", "system")
    assert auto_language(system_lang="en") == ("en", "system")
    assert auto_language(setting="zh", system_lang="en") == ("zh", "settings")
    assert auto_language(setting="en", system_lang="zh") == ("en", "settings")
    assert auto_language(setting="auto", system_lang="zh") == ("zh", "system")
    assert auto_language(env="en", setting="zh", system_lang="zh") == ("en", "env")
    assert auto_language(env="zh", setting="en", system_lang="en") == ("zh", "env")
    # 明確指定蓋過一切
    auto_language(env="zh", setting="zh", system_lang="zh")
    assert i18n.set_language("en") == "en" and i18n.language_source() == "explicit"
    # 取消指定後回到自動判斷
    assert i18n.set_language("auto") == "zh" and i18n.language_source() == "env"


def test_bad_values_are_ignored(auto_language):
    assert auto_language(env="klingon", setting="en", system_lang="zh") == ("en", "settings")
    assert auto_language(env="auto", setting="xx", system_lang="zh") == ("zh", "system")
    assert auto_language(setting=5, system_lang="zh") == ("zh", "system")
    assert auto_language(raw_settings="{not json", system_lang="en") == ("en", "system")
    assert auto_language(raw_settings="[1, 2]", system_lang="zh") == ("zh", "system")


def test_system_locale_detection_returns_a_language():
    assert i18n._from_system() in ("zh", "en")


def test_default_settings_have_language_auto():
    import magnet_app
    assert magnet_app.DEFAULT_SETTINGS["language"] == "auto"
    assert os.path.samefile(os.path.dirname(magnet_app.SETTINGS_FILE), os.path.dirname(i18n.SETTINGS_FILE))
    assert os.path.basename(magnet_app.SETTINGS_FILE) == os.path.basename(i18n.SETTINGS_FILE)


def test_broken_or_missing_catalog_never_raises(monkeypatch, tmp_path):
    en = tmp_path / "en"
    en.mkdir()
    (en / "a_broken.json").write_text("{not json", encoding="utf-8")
    (en / "b_list.json").write_text("[1]", encoding="utf-8")
    (en / "c_ok.json").write_text(json.dumps({"甲": "A", "乙": "", "丙": 5}), encoding="utf-8")
    monkeypatch.setattr(i18n, "LOCALE_DIR", str(tmp_path))
    i18n.reload_catalogs()
    try:
        i18n.set_language("en")
        assert i18n.tr("甲") == "A"
        assert i18n.tr("乙") == "乙" and i18n.tr("丙") == "丙"      # 空的或不是字串 → 原文
        assert i18n.tr(KEY) == KEY                                 # 這個資料夾裡沒有 → 原文
        assert len(i18n.catalog_errors()) == 2
        monkeypatch.setattr(i18n, "LOCALE_DIR", str(tmp_path / "does_not_exist"))
        i18n.reload_catalogs()
        assert i18n.tr("甲") == "甲" and i18n.catalog_errors() == []
    finally:
        monkeypatch.undo()
        i18n.reload_catalogs()
    i18n.set_language("en")
    assert i18n.tr(KEY) == KEY_EN


def test_tr_is_usable_from_threads():
    i18n.reload_catalogs()
    i18n.set_language("en")
    out, errors = [], []

    def work():
        try:
            out.extend(i18n.tr(KEY) for _i in range(200))
        except Exception as ex:                      # pragma: no cover
            errors.append(ex)
    threads = [threading.Thread(target=work) for _i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert not errors and out == [KEY_EN] * 1600


def test_english_fonts_do_not_need_cjk():
    cjk_fonts = {"Microsoft JhengHei UI", "Microsoft JhengHei", "PingFang TC", "Noto Sans CJK TC", "SimHei"}
    assert i18n.ui_font_families()[0] in cjk_fonts and i18n.plot_font_families()[0] in cjk_fonts
    assert i18n.plot_font_families()[-1] == "DejaVu Sans"
    i18n.set_language("en")
    assert not cjk_fonts & set(i18n.ui_font_families())
    assert not cjk_fonts & set(i18n.plot_font_families())
    assert i18n.plot_font_families()[0] == "DejaVu Sans"         # 隨 matplotlib 安裝，一定有


def test_check_env_output_follows_the_language(capsys):
    """轉換完成的範例模組：同一個函式在兩種語言下的輸出。"""
    import check_env
    check_env.check_python()
    assert "Python 版本" in capsys.readouterr().out
    i18n.set_language("en")
    check_env.check_python()
    out = capsys.readouterr().out
    assert "Python version" in out and "Python 版本" not in out


def test_locale_folder_is_not_a_package():
    """locale/ 不可以有 __init__.py：否則從 magnet_app 資料夾執行程式時會蓋掉標準函式庫的 locale 模組。"""
    assert not os.path.exists(os.path.join(APP_DIR, "locale", "__init__.py"))
    import locale
    assert hasattr(locale, "getlocale")
