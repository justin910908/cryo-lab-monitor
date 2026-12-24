"""
新電腦環境檢查（只做本機檢查，不會連任何儀器或網路）。

用法（在 magnet_app 資料夾）：
    python check_env.py            檢查 Python、套件、圖形介面、中文字型、設定檔、磁鐵設定檔、紀錄資料夾、網卡位址
    python check_env.py --tests    另外執行單元測試（需要 pytest）
每一項標成 [OK]、[WARN] 或 [FAIL]；有 [FAIL] 時結束碼為 1。
輸出語言跟著介面語言（環境變數 MAGNET_APP_LANG=zh 或 en；見 i18n.py）。

Environment check for a new computer (local checks only; never contacts an instrument or the network).
Usage (in the magnet_app folder):
    python check_env.py            check Python, packages, GUI, fonts, settings, magnet configuration, data folder, NIC address
    python check_env.py --tests    also run the unit tests (needs pytest)
Each item is marked [OK], [WARN] or [FAIL]; the exit code is 1 if there is any [FAIL].
The output follows the interface language (environment variable MAGNET_APP_LANG=zh or en; see i18n.py).
"""
import os
import shutil
import socket
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import i18n                        # noqa: E402
from i18n import tr as _           # noqa: E402

try:
    sys.stdout.reconfigure(errors="replace")      # 中文 Windows 主控台（cp950）印不出的字元換成 ?，不會中斷
except Exception:
    pass

LEVELS = []


def report(level, item, detail=""):
    LEVELS.append(level)
    print(f"[{level}] {item}" + (f": {detail}" if detail else ""), flush=True)


def check_python():
    v = sys.version_info
    text = f"{v.major}.{v.minor}.{v.micro}  ({sys.executable})"
    if v < (3, 9):
        report("FAIL", _("Python 版本"), _("{text}；需要 3.9 以上").format(text=text))
    else:
        report("OK", _("Python 版本"), text)


def check_packages():
    ok = True
    for mod, pip_name in (("numpy", "numpy"), ("matplotlib", "matplotlib"), ("requests", "requests"),
                          ("urllib3", "urllib3"), ("PIL", "pillow"), ("tkinter", _("隨 Python 安裝"))):
        try:
            m = __import__(mod)
            report("OK", _("套件 {mod}").format(mod=mod), str(getattr(m, "__version__", getattr(m, "TkVersion", ""))))
        except Exception as ex:
            ok = False
            report("FAIL", _("套件 {mod}").format(mod=mod),
                   _("{error}；請安裝 {pip_name}（pip install -r requirements.txt）")
                   .format(error=f"{type(ex).__name__}: {ex}", pip_name=pip_name))
    return ok


def check_gui():
    try:
        import tkinter as tk
        from tkinter import font as tkfont
        root = tk.Tk()
        root.withdraw()
        families = set(tkfont.families())
        root.destroy()
        report("OK", _("圖形介面（Tk）可以開啟"))
    except Exception as ex:
        report("FAIL", _("圖形介面（Tk）"), f"{type(ex).__name__}: {ex}")
        return
    # 中文字型只有中文介面需要；英文介面找不到中文字型不算問題
    need_cjk = i18n.get_language() == "zh"
    not_needed = _("沒有中文字型（英文介面不需要）")
    cjk = [f for f in ("Microsoft JhengHei UI", "Microsoft JhengHei", "PingFang TC", "Noto Sans CJK TC") if f in families]
    report("OK" if cjk or not need_cjk else "WARN", _("介面中文字型"),
           cjk[0] if cjk else _("找不到微軟正黑體等中文字型，介面文字可能顯示不正常") if need_cjk else not_needed)
    try:
        from matplotlib import font_manager
        names = {f.name for f in font_manager.fontManager.ttflist}
        mcjk = [f for f in ("Microsoft JhengHei", "PingFang TC", "Noto Sans CJK TC", "SimHei") if f in names]
        report("OK" if mcjk or not need_cjk else "WARN", _("圖表中文字型"),
               mcjk[0] if mcjk else _("圖表上的中文會變成方框（不影響控制）") if need_cjk else not_needed)
    except Exception as ex:
        report("WARN", _("圖表中文字型"), f"{type(ex).__name__}: {ex}")


def check_program():
    try:
        import ami430_control, bluefors_temp, vector_sweep_core   # noqa: F401,E401
        import magnet_app
    except Exception as ex:
        report("FAIL", _("載入程式模組"), f"{type(ex).__name__}: {ex}")
        return None
    report("OK", _("載入程式模組"))
    return magnet_app


def check_magnet_config():
    """magnet_config.json（這台設備的磁鐵設定）。沒有或不合法只是 [WARN]：模擬模式照常可用，但實機會被拒絕。"""
    import vector_sweep_core as core
    if core.MAGNET_CONFIG_ERROR is None:
        axes = ", ".join(f"{k.upper()} {v['ip']} {v['name']}" for k, v in core.MAGNET_CONFIG.items())
        report("OK", _("磁鐵設定檔"), _("{path}（{axes}）；連線時會再和三台 430 逐項核對")
               .format(path=core.MAGNET_CONFIG_FILE, axes=axes))
    else:
        report("WARN", _("磁鐵設定檔"), _("只能使用模擬模式，實機連線會被拒絕。") + "\n       "
               + core.MAGNET_CONFIG_ERROR.replace("\n", "\n       "))


def check_settings(ma):
    exists = os.path.exists(ma.SETTINGS_FILE)
    try:
        s = ma.load_settings()
    except Exception as ex:
        report("FAIL", _("設定檔"), f"{ma.SETTINGS_FILE}: {type(ex).__name__}: {ex}")
        return
    report("OK", _("設定檔"), ma.SETTINGS_FILE if exists else
           _("還沒有 settings.json（第一次使用：到程式的「設定」分頁填寫後按「儲存設定」）"))
    d = s.get("data_dir") or "sweep_data"
    if not os.path.isabs(d):
        d = os.path.join(HERE, d)
    try:
        os.makedirs(d, exist_ok=True)
        probe = os.path.join(d, ".write_test")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
        report("OK", _("紀錄資料夾可以寫入"), d)
    except Exception as ex:
        report("FAIL", _("紀錄資料夾"), f"{d}: {type(ex).__name__}: {ex}")
    src = (s.get("source_ip") or "").strip()
    if src:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind((src, 0))                   # 只綁本機位址，不送出任何封包
            report("OK", _("本機來源 IP"), _("{src} 在這台電腦上").format(src=src))
        except OSError:
            report("WARN", _("本機來源 IP"), _("這台電腦沒有 {src} 這個位址。接磁鐵交換器的網卡要設成這個 IP，"
                                              "或到程式的「設定」分頁改成這台電腦正確的位址").format(src=src))
    report("OK", _("Bluefors 主機（這裡不測試連線）"), _("{host}:{port}；連線請用程式裡的「測試連線」")
           .format(host=s.get("bf_host"), port=s.get("bf_port")))


def check_openssl():
    exe = shutil.which("openssl")
    for cand in (r"C:\Program Files\Git\mingw64\bin\openssl.exe", r"C:\Program Files\Git\usr\bin\openssl.exe"):
        if not exe and os.path.exists(cand):
            exe = cand
    report("OK" if exe else "WARN", _("openssl（只有測試需要）"),
           exe or _("找不到：HTTPS 相關的單元測試會略過，tests/gui_e2e.py 無法執行（安裝 Git for Windows 即可）"))


def run_tests():
    try:
        import pytest   # noqa: F401
    except ImportError:
        report("WARN", _("單元測試"), _("沒有安裝 pytest（pip install pytest）"))
        return
    print(_("執行單元測試（約 30 秒）…"), flush=True)
    r = subprocess.run([sys.executable, "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider"], cwd=HERE,
                       env=dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1"))
    report("OK" if r.returncode == 0 else "FAIL", _("單元測試"),
           _("全部通過") if r.returncode == 0 else _("結束碼 {code}，請看上面的訊息").format(code=r.returncode))


def main():
    print(_("=== 三軸向量磁鐵控制程式：環境檢查（不連任何儀器） ==="), flush=True)
    report("OK", _("介面語言"), _("{name}（要換語言：設定環境變數 MAGNET_APP_LANG=zh 或 en，或改 settings.json 的 \"language\"）")
           .format(name=i18n.language_name(i18n.get_language())))
    check_python()
    if check_packages():
        check_gui()
        ma = check_program()
        if ma is not None:
            check_magnet_config()
            check_settings(ma)
    check_openssl()
    if "--tests" in sys.argv:
        run_tests()
    n_fail, n_warn = LEVELS.count("FAIL"), LEVELS.count("WARN")
    print()
    if n_fail:
        print(_("有 {n} 項 [FAIL]：請先排除再使用。").format(n=n_fail))
    elif n_warn:
        print(_("沒有 [FAIL]；有 {n} 項 [WARN]，請看上面的說明。").format(n=n_warn))
    else:
        print(_("全部 [OK]。"))
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
