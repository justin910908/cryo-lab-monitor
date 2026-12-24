"""
把這個檔案改名為 measure_hook.py 放在 magnet_app.py 旁邊，程式啟動時會自動載入。
每個測量點「到達並停留」之後呼叫 measure(i, target, actual, app)：
  i       第幾個測量點（從 0 開始）
  target  規劃的目標向量 (Bx, By, Bz) T
  actual  430 回報的實際向量 (Bx, By, Bz) T
  app     MagnetApp 物件：app.temp_interlock.last 是磁鐵溫度、app.data_dir() 是紀錄資料夾
在這裡接 PNA / Qblox 量測；raise 例外只會寫進日誌，掃描會繼續。

Rename this file to measure_hook.py and keep it next to magnet_app.py; the program loads it at start-up.
After each measurement point has been reached and the dwell time has passed, the program calls
measure(i, target, actual, app):
  i       index of the measurement point (starting at 0)
  target  planned target vector (Bx, By, Bz) in T
  actual  actual vector reported by the 430s (Bx, By, Bz) in T
  app     the MagnetApp object: app.temp_interlock.last is the magnet temperature,
          app.data_dir() is the data folder
Put your PNA / Qblox measurement here. An exception raised here is only written to the log; the sweep continues.

這個檔案寫的是資料檔，內容固定用英文，不隨介面語言改變。要顯示訊息給使用者時才用翻譯：
The line written below goes to a data file, so it is fixed English and does not follow the interface
language. Use the translation function only for messages shown to the user:
    from i18n import tr as _
    app.q.put(("log", _("第 {i} 點量測完成").format(i=i)))
（自己加的句子若要有英文，請加到 locale/en/<檔名>.json；沒有加就顯示中文原文。
  Add the English text to locale/en/<file name>.json; without it the Chinese source text is shown.）
"""
import os
import time


def measure(i, target, actual, app):
    # 範例：把時間與向量寫到一個檔案；換成你的 PNA 量測與存檔
    # Example: append the time and the field vector to a file; replace with your own measurement.
    path = os.path.join(app.data_dir(), "measure_hook_log.txt")
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%H:%M:%S')} point {i} B=({actual[0]:+.4f},{actual[1]:+.4f},{actual[2]:+.4f}) T "
                f"T_magnet={app.temp_interlock.last}\n")
