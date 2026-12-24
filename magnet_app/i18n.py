"""
介面語言（繁體中文 / English）。只用標準函式庫，所有模組都可以 import。
Interface language (Traditional Chinese / English). Standard library only.

用法 / Usage
    from i18n import tr as _, N_

    _("連線失敗")                                        # 在「顯示的當下」翻譯 / translate at the moment of display
    _("目標 {b:.3f} T 超出限制").format(b=b)             # 有數值：具名欄位，先翻譯再 .format()
    LABELS = {"t_pause": N_("暫停門檻")}                 # 模組層級常數：N_() 只做標記（原樣傳回），
    _(LABELS[key])                                       #   用到的時候再 _()

    原始碼裡寫的中文就是查表的鍵（gettext 風格）。zh 直接傳回原文；en 查英文對照表，
    查不到就傳回中文原文。tr() 永遠不會 raise。
    The Chinese text in the source is the lookup key. tr() never raises; a missing
    translation falls back to the Chinese source text.

英文對照表 / English catalogues
    magnet_app/locale/en/<module_name>.json      UTF-8, {"中文原文": "English text", ...}
    每個 .py 檔一個同名的 json（foo.py → locale/en/foo.json；tools/ 底下的檔案也一樣），
    載入時全部合併成一張表。同一句中文出現在兩個檔案時，英文必須完全相同。
    One file per source module, merged at load time. The same Chinese key in two files
    must have the identical English text.

    magnet_app/locale/allow/<module_name>.json   [{"literal": "...", "reason": "..."}, ...]
    刻意不翻譯的中文字面值（字型名稱、比對儀器回覆的字串、資料檔欄位…）。只有測試會讀。
    Chinese literals that are deliberately not translated. Read by the tests only.

    tests/test_i18n.py 檢查：每個 _() / tr() / N_() 的字串都有英文、欄位一致、沒有多餘的鍵、
    _() 之外沒有漏掉的中文。

語言的決定順序 / Language selection order
    1. set_language("zh" | "en")                 程式明確指定
    2. 環境變數 MAGNET_APP_LANG = zh | en
    3. settings.json 的 "language"：zh | en | auto（預設 auto）
    4. 作業系統語系：zh* → zh，其他 → en
    模組層級用 N_() 標記的字串在每次顯示時翻譯，所以 set_language() 立即生效；
    但已經畫在視窗上的元件不會自己重畫，GUI 換語言後請重新啟動程式。
"""
import json
import locale as _locale
import os
import sys
import threading

__all__ = ["tr", "N_", "get_language", "set_language", "available_languages", "language_name",
           "language_source", "normalize_language", "ui_font_families", "plot_font_families",
           "catalog_errors", "reload_catalogs", "LANGUAGE_NAMES", "ENV_VAR", "SETTINGS_KEY",
           "LOCALE_DIR", "SETTINGS_FILE"]

HERE = os.path.dirname(os.path.abspath(__file__))
LOCALE_DIR = os.path.join(HERE, "locale")
SETTINGS_FILE = os.path.join(HERE, "settings.json")      # 和 magnet_app.py 的 SETTINGS_FILE 是同一個檔案
ENV_VAR = "MAGNET_APP_LANG"
SETTINGS_KEY = "language"

SOURCE_LANGUAGE = "zh"
LANGUAGES = ("zh", "en")
LANGUAGE_NAMES = {"zh": "繁體中文", "en": "English"}     # 各語言用自己的文字寫，不翻譯

# 字型：zh 需要 CJK 字型；en 不需要（清單裡第一個找得到的就用，最後一個是保底）
_UI_FONTS = {
    "zh": ("Microsoft JhengHei UI", "Microsoft JhengHei", "PingFang TC", "Noto Sans CJK TC"),
    "en": ("Segoe UI", "Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"),
}
_PLOT_FONTS = {
    "zh": ("Microsoft JhengHei", "Microsoft JhengHei UI", "PingFang TC", "Noto Sans CJK TC", "SimHei", "DejaVu Sans"),
    "en": ("DejaVu Sans", "Segoe UI", "Arial", "Helvetica"),     # DejaVu Sans 隨 matplotlib 安裝，一定找得到
}

_lock = threading.RLock()
_explicit = None          # set_language() 指定的語言；None = 自動
_resolved = None          # (language, source) 的快取
_catalogs = {}            # {"en": {中文: English}}
_catalog_errors = []


def normalize_language(value):
    """把 'zh-TW' / 'zh_TW.UTF-8' / 'Chinese (Traditional)_Taiwan' / 'EN' / 'en-US' 之類轉成 'zh' 或 'en'。
    'auto'、空字串、None、不是字串、認不得的 → None。"""
    if not isinstance(value, str):
        return None
    v = value.strip().lower().replace("_", "-")
    if not v or v == "auto":
        return None
    if v.startswith("zh") or v.startswith("chinese"):
        return "zh"
    if v.startswith("en"):
        return "en"
    return None


def _from_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return normalize_language(data.get(SETTINGS_KEY)) if isinstance(data, dict) else None
    except Exception:
        return None


def _from_system():
    """作業系統的介面語言：zh* → zh，其他（含判斷不出來）→ en。
    Windows 問系統的顯示語言（Git Bash 之類的終端機會自己設 LANG，不代表使用者的語言）；
    其他系統看 LC_ALL / LC_MESSAGES / LANGUAGE / LANG。"""
    if sys.platform.startswith("win"):
        try:
            import ctypes
            langid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            return "zh" if (langid & 0x3FF) == 0x04 else "en"      # 主語言 0x04 = Chinese
        except Exception:
            pass
    else:
        for var in ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"):
            v = os.environ.get(var, "").strip()
            if v and v.upper() not in ("C", "POSIX") and not v.upper().startswith("C."):
                return "zh" if v.lower().startswith("zh") else "en"
    try:
        name = _locale.getlocale()[0] or ""
    except Exception:
        name = ""
    return "zh" if normalize_language(name) == "zh" else "en"


def _resolve():
    global _resolved
    with _lock:
        if _resolved is None:
            if _explicit is not None:
                _resolved = (_explicit, "explicit")
            else:
                lang = normalize_language(os.environ.get(ENV_VAR))
                if lang is not None:
                    _resolved = (lang, "env")
                else:
                    lang = _from_settings()
                    _resolved = (lang, "settings") if lang is not None else (_from_system(), "system")
        return _resolved


def get_language():
    """目前的介面語言：'zh' 或 'en'。"""
    return _resolve()[0]


def language_source():
    """目前語言是怎麼決定的：'explicit' / 'env' / 'settings' / 'system'。"""
    return _resolve()[1]


def set_language(lang=None):
    """明確指定語言（'zh' / 'en'，也接受 'zh-TW'、'en-US' 這類寫法）。
    None 或 'auto' = 取消指定，回到 環境變數 → settings.json → 系統語系 的自動判斷。
    認不得的值 raise ValueError。傳回生效的語言。"""
    global _explicit, _resolved
    if lang is None or (isinstance(lang, str) and lang.strip().lower() in ("", "auto")):
        new = None
    else:
        new = normalize_language(lang)
        if new is None:
            raise ValueError(f"unknown language {lang!r}; use one of {', '.join(LANGUAGES)} or 'auto'")
    with _lock:
        _explicit = new
        _resolved = None
    return get_language()


def available_languages():
    """可選的語言代碼清單：['zh', 'en']。顯示名稱用 language_name()。"""
    return list(LANGUAGES)


def language_name(lang):
    """語言的顯示名稱（各語言用自己的文字）：'zh' → '繁體中文'，'en' → 'English'，'auto' → 'Auto / 自動'。"""
    code = normalize_language(lang)
    return LANGUAGE_NAMES[code] if code else "Auto / 自動"


def _load_catalog(lang):
    """合併 locale/<lang>/*.json。壞掉的檔案略過並記在 catalog_errors()，不會 raise。"""
    merged = {}
    folder = os.path.join(LOCALE_DIR, lang)
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".json"))
    except OSError:
        names = []
    for name in names:
        path = os.path.join(folder, name)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("top level must be a JSON object")
        except Exception as ex:
            _catalog_errors.append(f"{path}: {type(ex).__name__}: {ex}")
            continue
        for k, v in data.items():
            if isinstance(v, str) and v:
                merged.setdefault(k, v)
    return merged


def _catalog(lang):
    cat = _catalogs.get(lang)
    if cat is None:
        with _lock:
            cat = _catalogs.get(lang)
            if cat is None:
                cat = _catalogs[lang] = _load_catalog(lang)
    return cat


def reload_catalogs():
    """丟掉已載入的對照表，下次 tr() 重新讀檔（測試用）。"""
    with _lock:
        _catalogs.clear()
        del _catalog_errors[:]


def catalog_errors():
    """載入對照表時略過的檔案與原因（正常是空的）。"""
    for lang in LANGUAGES:
        if lang != SOURCE_LANGUAGE:
            _catalog(lang)
    return list(_catalog_errors)


def tr(text):
    """把中文原文翻成目前的語言。查不到、或發生任何錯誤 → 傳回原文。永遠不會 raise。"""
    try:
        lang = get_language()
        if lang == SOURCE_LANGUAGE or not isinstance(text, str):
            return text
        return _catalog(lang).get(text) or text
    except Exception:
        return text


def N_(text):
    """只做標記、不翻譯（原樣傳回）：給模組層級的常數用，顯示時再 tr()。"""
    return text


def ui_font_families():
    """Tk 介面字型的候選清單（依目前語言）。en 不需要 CJK 字型。"""
    return list(_UI_FONTS[get_language()])


def plot_font_families():
    """matplotlib 的 font.sans-serif 候選清單（依目前語言）。en 不需要 CJK 字型。"""
    return list(_PLOT_FONTS[get_language()])
