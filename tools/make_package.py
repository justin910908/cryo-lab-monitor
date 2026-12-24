"""
把專案打包成 ZIP，方便搬到自己的另一台電腦（公開使用者請直接 git clone，不需要這個工具）：

  cryo-lab-monitor_program_YYYYMMDD.zip         只含 git 追蹤的檔案（`git ls-files`）：程式、測試、文件。
                                                不含 .git、不含任何被 .gitignore 排除或未追蹤的檔案。

  cryo-lab-monitor_reference-docs_YYYYMMDD.zip  只有加上 --with-reference 才會產生：reference/ 裡的原廠文件。
                                                內含有版權、可能受保密義務約束的原廠資料，只能自己留存，
                                                不可公開、不可上傳到 GitHub（含 Releases）或任何公開位置。

本機檔案不會被打包，換電腦時要自己手動複製：
  magnet_app/settings.json        程式設定（可能含明文 API key）
  magnet_app/magnet_config.json   這台設備的磁鐵設定（三台 430 的位址、名稱、序號與磁鐵參數）

兩個 ZIP 解壓縮到同一個位置，會合成同一個 cryo-lab-monitor/ 資料夾。
打包完會逐一檢查 ZIP 的完整性。

用法（在專案根目錄；需要 git）：
    python tools/make_package.py                     輸出到 dist/
    python tools/make_package.py --out D:\\某處       輸出到指定資料夾（建議不要放在 OneDrive 同步的資料夾）
    python tools/make_package.py --with-reference    另外產生原廠文件的 ZIP（不可公開散布）
    python tools/make_package.py --help              顯示用法（不打包）

不認得的參數、或這個資料夾不是 git repo 時，會直接結束，不建立任何資料夾或檔案。
"""
import datetime
import os
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "magnet_app"))
from i18n import tr as _            # noqa: E402
TOP = "cryo-lab-monitor"
LOCAL_ONLY = ("magnet_app/settings.json", "magnet_app/magnet_config.json")   # 不打包；要手動複製
NEVER_NAMES = {"settings.json", "magnet_config.json"}                        # 就算被誤加進版控也不打包
CATALOG_PREFIX = "magnet_app/locale/"   # 介面翻譯表：locale/en/magnet_config.json 是 magnet_config.py 的英文對照表，不是設定檔


def _arcname(path):
    return TOP + "/" + os.path.relpath(path, ROOT).replace(os.sep, "/")


def tracked_files():
    """git 追蹤的檔案（相對於專案根目錄、用 / 分隔）。不是 git repo 或沒有 git 就 raise。"""
    try:
        r = subprocess.run(["git", "-C", ROOT, "ls-files", "-z"], capture_output=True, check=True)
    except FileNotFoundError:
        raise RuntimeError(_("找不到 git：這個工具只打包 git 追蹤的檔案，請先安裝 git")) from None
    except subprocess.CalledProcessError as ex:
        raise RuntimeError(_("git ls-files 失敗（這個資料夾不是 git repo？）：{detail}").format(
            detail=ex.stderr.decode('utf-8', 'replace').strip())) from None
    return sorted(p for p in r.stdout.decode("utf-8").split("\0") if p)


def add_tracked(zf, files):
    """只加入 git 追蹤（files：tracked_files() 的結果）、而且目前存在於工作目錄的檔案。"""
    n = size = 0
    for rel in files:
        parts = rel.split("/")
        if parts[0] in (".git", "reference", "BlueFors_docs") or (parts[-1] in NEVER_NAMES and not rel.startswith(CATALOG_PREFIX)):
            print(_("  略過 {rel}（不該打包的檔案）").format(rel=rel))
            continue
        full = os.path.join(ROOT, *parts)
        if not os.path.isfile(full):
            print(_("  略過 {rel}（已追蹤但工作目錄裡沒有這個檔案）").format(rel=rel))
            continue
        zf.write(full, TOP + "/" + rel)
        n += 1
        size += os.path.getsize(full)
    return n, size


def add_tree(zf, base, skip_dirs):
    n = size = 0
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs)
        if not dirnames and not filenames:      # 空資料夾也保留，維持原廠安裝套件的結構
            zf.writestr(_arcname(dirpath) + "/", "")
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            zf.write(full, _arcname(full))
            n += 1
            size += os.path.getsize(full)
    return n, size


def build(path, add):
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        n, size = add(zf)
    with zipfile.ZipFile(path) as zf:            # 完整性檢查：每個檔案都重新讀一次並核對 CRC
        bad = zf.testzip()
    if bad is not None:
        raise RuntimeError(_("{path} 裡的 {bad} 損壞").format(path=path, bad=bad))
    print(_("  {name}: {n} 個檔案，原始 {raw_mb:.1f} MB，ZIP {zip_mb:.1f} MB，檢查通過").format(
        name=os.path.basename(path), n=n, raw_mb=size / 1e6, zip_mb=os.path.getsize(path) / 1e6))
    return n


def usage():
    return _("用法（在專案根目錄；需要 git）：\n"
             "  python tools/make_package.py [--out 資料夾] [--with-reference]\n"
             "\n"
             "  --out 資料夾        輸出到指定資料夾（預設是專案裡的 dist/）\n"
             "  --with-reference    另外產生原廠文件的 ZIP（含版權、可能受保密義務約束的資料，不可公開散布）\n"
             "  -h, --help          顯示這段說明，不打包")


def main():
    args = sys.argv[1:]
    if "-h" in args or "--help" in args:
        print(usage())
        return
    with_reference = False
    out = os.path.join(ROOT, "dist")
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--with-reference":
            with_reference = True
        elif a == "--out":
            if i + 1 >= len(args) or args[i + 1].startswith("--"):
                sys.exit(_("--out 後面要接輸出資料夾"))
            i += 1
            out = args[i]
        else:                                   # 不認得的參數一律拒絕，不要默默照預設值打包
            sys.exit(_("不認得的參數：{arg}").format(arg=a) + "\n\n" + usage())
        i += 1
    try:
        files = tracked_files()                 # 先確認能列出追蹤檔，再建立資料夾與 ZIP，失敗時不留下空的 ZIP
    except RuntimeError as ex:
        sys.exit(str(ex))
    os.makedirs(out, exist_ok=True)
    stamp = datetime.date.today().strftime("%Y%m%d")
    print(_("打包 {root} → {out}").format(root=ROOT, out=out))
    print(_("  程式 ZIP 只含 git 追蹤的檔案（不含 .git、未追蹤或被忽略的檔案）"))
    build(os.path.join(out, f"{TOP}_program_{stamp}.zip"), lambda zf: add_tracked(zf, files))

    ref = os.path.join(ROOT, "reference")
    if with_reference:
        if os.path.isdir(ref):
            print()
            print(_("  !!! 警告 / WARNING !!!\n"
                    "  下面這個 ZIP 內含原廠文件：有版權，而且可能受保密義務約束（CONFIDENTIAL）。\n"
                    "  只能自己留存或在實驗室內部搬移；不可公開、不可上傳到 GitHub（含 Releases）、雲端分享連結或任何公開位置。\n"
                    "  This ZIP contains copyrighted and possibly confidential vendor material. It must NOT be published,\n"
                    "  uploaded to GitHub (including Releases) or shared publicly."))
            build(os.path.join(out, f"{TOP}_reference-docs_{stamp}.zip"),
                  lambda zf: add_tree(zf, ref, {"__pycache__"}))
        else:
            print(_("  沒有 reference/ 資料夾，沒有原廠文件可以打包"))
    else:
        print(_("  沒有打包原廠文件（reference/）。需要搬到自己的另一台電腦時加 --with-reference；那個 ZIP 不可公開散布。"))

    print()
    print(_("下列本機檔案沒有打包（不進版控），換電腦時請自己手動複製到新電腦的同一個位置："))
    for rel in LOCAL_ONLY:
        if os.path.isfile(os.path.join(ROOT, *rel.split("/"))):
            print(_("  {rel}（存在）").format(rel=rel))
        else:
            print(_("  {rel}（這台電腦上沒有）").format(rel=rel))
    print(_("  settings.json 可能含明文 API key；magnet_config.json 是這台設備的磁鐵設定，沒有它新電腦只能用模擬模式。"))
    print(_("完成。把 ZIP 複製到新電腦，解壓縮後照 INSTALL.zh-TW.md 操作。"))


if __name__ == "__main__":
    main()
