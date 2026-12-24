# cryo-lab-monitor（低溫實驗室監控工具）

繁體中文 | [English](README.md)

給稀釋冷凍機實驗室使用的監控與控制軟體，以 Python 撰寫。它做兩件事：

1. **讀取 Bluefors 溫度。** `magnet_app/bluefors_temp.py` 透過 Bluefors Control Software 的 HTTPS API
   讀取各層溫度，包含 TLS 憑證指紋釘選、背景監測執行緒，以及 fail-safe 的溫度連鎖。
   這個模組可以單獨使用，不需要磁鐵。
2. **控制三軸向量磁鐵。** `magnet_app/magnet_app.py` 是桌面程式（Tkinter），把三台 AMI Model 430
   電源供應器控制器（X、Y、Z）當成一顆向量磁鐵來操作：前往指定的磁場向量、旋轉掃描（每個測量點可呼叫量測 hook）、
   暫停／停止／歸零，並以 Bluefors 讀到的磁鐵溫度做連鎖。

適合的對象：在 Bluefors 低溫恆溫器裡操作超導向量磁鐵，希望程式送出的每個儀器指令都能對回原廠手冊，
而且不接任何硬體也能完整試用與測試的人。

介面有繁體中文與 English 兩種語言。預設跟隨作業系統；可在「設定」分頁的「語言 / Language」選單切換
（重新啟動後生效），或設定環境變數 `MAGNET_APP_LANG=zh` 或 `MAGNET_APP_LANG=en`。
詳見[介面語言](#介面語言)。

## 安全注意事項與免責聲明

**連接實機之前請先讀完這一節。**

- 這個軟體驅動的是低溫恆溫器裡的超導磁鐵。上限、coil constant 或斜率填錯，可能造成磁鐵失超，
  也可能損壞磁鐵或冷凍機。
- 所有限制值都必須來自**你自己的**磁鐵規格書，以及**你自己的** Model 430 的實際設定。
  `magnet_config.example.json` 裡的數字只是示意用的佔位值，不是任何一顆真實磁鐵的資料。
- 三軸合成場的允許區域**不在**設定檔裡，而是寫在 `magnet_app/vector_sweep_core.py` 的 `VECTOR_CONFIG`：
  任意方向 1 T 的球，加上純 Z 軸到 Z 軸場上限的軸線。連鎖可接受的最高暫停門檻（磁鐵溫度計 4.2 K）
  同樣寫死在程式碼裡（`magnet_app/bluefors_temp.py` 的 `T_PAUSE_MAX_K`）。
  這些數值適用 3-1-1 T 的向量磁鐵（程式是為 AMI MAxes CC-MX-311-096-000-LD 寫的）。
  你的磁鐵若有不同的合成場額定值或溫度要求，使用前必須先修改程式碼。
- 軟體連鎖不能取代 Model 430 本身的保護、磁鐵的失超保護，或任何硬體安全機制。
  430 面板上的 RAMP/PAUSE 鍵永遠有效，是最後一道手動停止。
- 溫度連鎖只會讓正在變化的磁場 PAUSE，不會把保持中的磁場降下來或歸零；磁鐵在有場狀態下升溫時，
  本程式不會有任何動作。
- 本軟體依「現狀」提供，不附任何擔保，使用風險由使用者自行承擔。見 [LICENSE](LICENSE)。
- 這是獨立的專案，與 Bluefors、American Magnetics、Lake Shore Cryotronics 沒有任何隸屬關係，
  也未經這些公司認可或支援。產品名稱與商標屬於各自的所有人。
- 本專案不散布原廠手冊、規格書與測試報告，請向 American Magnetics 與 Bluefors 取得。

沒有合法的 `magnet_app/magnet_config.json` 時，哪些地方會拒絕實機：

| 進入點 | 沒有合法的 `magnet_config.json` 時 |
|---|---|
| GUI，模式選「實機（430 + Bluefors）」後按「🔌 連線磁鐵 (X/Y/Z)」 | 在開啟任何 socket 之前就拒絕，並以錯誤視窗與日誌說明原因。 |
| `vector_sweep_core.verify_config`、`ramp_vector`、`zero_all`、`run_sweep` | raise `MagnetConfigError`（訊息含「REFUSED: …」），除非傳入的磁鐵物件全部都是模擬器。 |
| GUI 的模擬模式、`vector_sweep_core.SimAMI430` | 可以使用，數值是程式內建的佔位值。 |
| PAUSE 與緊急 PAUSE | 永遠不受限制：停止磁場變化永遠允許。 |
| `ami430_control.AMI430`（底層驅動類別） | **不受這道關卡管制。** 它不讀 `magnet_config.json`。直接使用時，只有那台 430 自己回報的單軸上限（coil constant × 電流上限）有效；沒有三軸合成場的允許區域檢查，也沒有溫度連鎖（除非你自己傳入）。 |
| `bluefors_temp` | 不受限制：它只讀取溫度。 |

如果你在 `AMI430` 之上自己寫腳本，這份文件描述的保護機制都不會套用在它上面。

## 需求

硬體（只有操作實機時需要；模擬模式完全不需要）：

- 三台 AMI Model 430 電源供應器控制器，每軸一台，可透過乙太網路的 TCP 埠 7180（或 7185）連線。
  每台都必須設成磁場單位 tesla、斜率時間單位分鐘，而且只有一段斜率；否則程式會拒絕 ramp。
- Bluefors 低溫恆溫器：控制電腦上的 Bluefors Control Software 已啟用 API（HTTPS，預設埠 49098），
  並有一把具備 values 讀取權限的 API 金鑰。本程式只讀不寫。
  預設的節點名稱是裝有磁鐵溫度計的系統所用的名稱
  （`mapper.bf.temperatures.tmagnet`、`t4k`、`t50k`、`tstill`、`tmixing`），可以修改。
- 一台同時連得到三台 430 與 Bluefors 控制電腦的量測電腦。

軟體：

| 項目 | 需求 |
|---|---|
| 作業系統 | Windows 10 或 11。開發與測試都在 Windows 11 上進行。兩個 `.bat` 只能在 Windows 使用。Linux 與 macOS 未經測試；就目前所知，Python 程式碼本身沒有非 Windows 不可的部分。 |
| Python | 3.9 以上，含 `tkinter`（低於 3.9 時 `check_env.py` 會顯示 `[FAIL]`）。測試最近一次是用 Python 3.12 執行；`setup_env.bat` 建立的 conda 環境是 Python 3.11。 |
| 套件 | `matplotlib`、`numpy`、`requests`、`pillow`（`magnet_app/requirements.txt`）。執行測試另需 `pytest`（`magnet_app/requirements-dev.txt`）。 |
| 選用 | Anaconda 或 Miniconda（有的話 `.bat` 會使用）、git、openssl（只有測試需要；Git for Windows 內含）。 |

網路：程式只會連到 `magnet_config.json` 裡的三個 430 位址，以及「設定」分頁填的 Bluefors 主機，
不會連到其他地方。安裝套件時需要連到 Python 套件庫。

## 快速開始

完整說明（含 Linux／macOS 的注意事項）在 [INSTALL.zh-TW.md](INSTALL.zh-TW.md)。

### Windows：使用批次檔

```
git clone https://github.com/justin910908/cryo-lab-monitor.git
cd cryo-lab-monitor\magnet_app
setup_env.bat
```

`setup_env.bat` 會啟用 conda 環境 `qd_meas`（不存在時會詢問是否建立；環境名稱也可以用參數或
`MAGNET_ENV` 指定）、安裝缺少的套件，再執行環境檢查與單元測試。沒有 conda 時改用 `py -3` 或 `python`。
它不會連到任何儀器。

建立磁鐵設定檔（只有操作實機時需要）：

```
copy magnet_config.example.json magnet_config.json
notepad magnet_config.json
```

把**每一個**值都換成你的磁鐵與三台 430 的數值，再刪掉 `"_example": true` 那一行。接著檢查並啟動。有 conda 時，在 Anaconda Prompt 裡：

```
conda activate qd_meas
python check_env.py
run_magnet_app.bat
```

沒有 conda 時（`setup_env.bat` 顯示過 `[WARN] conda not found`），用腳本當時使用的同一個 Python：

```
py -3 check_env.py
run_magnet_app.bat
```

### 手動安裝（venv 與 pip）

```
git clone https://github.com/justin910908/cryo-lab-monitor.git
cd cryo-lab-monitor\magnet_app
py -3 -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements-dev.txt
copy magnet_config.example.json magnet_config.json
notepad magnet_config.json
python check_env.py --tests
python magnet_app.py
```

`check_env.py` 只做本機檢查。每一項標成 `[OK]`、`[WARN]` 或 `[FAIL]`；有任何 `[FAIL]` 時結束碼為 1。
沒有 `magnet_config.json` 或內容不合法只是 `[WARN]`（「只能使用模擬模式，實機連線會被拒絕。」），
因為模擬模式仍然可用。

## 不接硬體試用（模擬模式）

不需要 `magnet_config.json`，不需要儀器，也不需要網路。

1. 啟動程式（`run_magnet_app.bat` 或 `python magnet_app.py`）。「連線」面板的模式預設就是
   「模擬（不碰硬體）」。
2. 按「全部連線」。程式會建立三台模擬的 430 與一個模擬溫度來源。
3. 切到「旋轉掃描」分頁，設定一個小掃描（例如 B = 0.1 T、θ 從 0° 到 90°、5 個測量點），
   按「▶ 開始掃描」。
4. 掃描進行中，把溫度面板的「模擬溫度」改成 4.5 後按 Enter：三軸暫停，並顯示原因。
   改回 3.5 後按 Enter：掃描繼續。勾選「模擬 API 斷線」可以看到讀取中斷時連鎖觸發
   （約 30 秒後，是實際時間）。
5. 試試 Esc（緊急 PAUSE）、「⏵ 繼續」與「⏹ 停止並歸零」。

模擬的時間比實際快：「設定」分頁的「模擬時間倍率」預設是 60（1 秒代表 1 分鐘）。

腳本裡也可以使用同一套模擬器：`vector_sweep_core.SimAMI430` 與
`bluefors_temp.SimTemperatureSource`。

## 只使用 Bluefors 溫度讀取

`magnet_app/bluefors_temp.py` 只相依 `requests`，以及同一個資料夾裡的 `i18n.py`（和它的 `locale/` 資料夾）。
它沒有命令列介面，是一個函式庫模組；請依照下面的方式在腳本或 notebook 裡使用。

### Bluefors 端的準備

這一步只要做一次，由能操作 Bluefors 控制電腦的人進行。確切的選單位置依 Control Software 版本而定，
請以 Bluefors 的 API 文件為準（Remote Access Control API Gen.1 Technical Reference，請向 Bluefors 取得）。
需要完成的事情：

1. 在 Control Software 裡啟用 API，並確認 HTTPS 埠（本程式預設使用 49098）。
2. 為本程式建立一把存取金鑰，**只給讀取 values 的權限**。本程式從不寫入。
3. 量測電腦連得到控制電腦的那個埠。

金鑰依 Gen.1 API 的規格，以每個請求的 `key` 查詢參數送出。`BlueforsClient` 產生的所有例外訊息
都會把金鑰換成 `***`。

### TLS 憑證指紋釘選

Control Software 的 HTTPS 使用自簽憑證，一般的 CA 驗證會失敗。這個模組改用釘選憑證的方式：

1. `fetch_server_fingerprint(host, port=49098, timeout=5.0)` 會**不經驗證**連線一次，
   傳回伺服器憑證的 SHA-256 指紋（格式 `AA:BB:...`）。這是 trust on first use：請在可信任的網路上進行。
2. 把這個值以 `cert_fingerprint=` 傳給 `BlueforsClient`。之後每一次 TLS 連線都會比對指紋；
   不符時用戶端 raise `ConnectionError`，帶有 API 金鑰的請求不會送出。
3. 沒有指紋時（`verify=False` 是預設值，而且沒給 `cert_fingerprint`）仍然可以連線，
   但伺服器沒有經過驗證，模組會記一筆警告。如果你已經匯出憑證，可以傳 `verify="path/to/ca.pem"`，
   這個參數會原樣交給 `requests`。

在 GUI 裡，同樣的事情是用「設定」分頁的「取得指紋」按鈕完成。

### 在腳本裡讀取溫度

在專案根目錄執行（或自行調整路徑）：

```python
import sys
sys.path.insert(0, "magnet_app")     # path to the magnet_app folder

from bluefors_temp import BlueforsClient, STAGE_NODES, fetch_server_fingerprint

HOST, PORT, KEY = "192.168.1.100", 49098, "YOUR_API_KEY"

# Step 1 (once, on a network you trust): print the server certificate fingerprint.
print(fetch_server_fingerprint(HOST, PORT))

# Step 2: the first run stops below with ValueError until you paste the printed value here;
# then delete step 1.
FINGERPRINT = "PASTE_THE_FINGERPRINT_HERE"

client = BlueforsClient(HOST, port=PORT, key=KEY, cert_fingerprint=FINGERPRINT)
try:
    client.ping()                                    # checks the connection and the key
    for stage, (label, node) in STAGE_NODES.items():
        d = client.read(node)
        print(f"{stage:7s} {d['temperature_k']:.4f} K  status={d['status']}  "
              f"age={d['sample_age_s']:.0f} s  valid={d['valid']}")
finally:
    client.close()
```

步驟 1 在可信任的網路上做一次，印出伺服器憑證指紋；步驟 2 把印出的值貼進 `FINGERPRINT`，然後刪掉步驟 1。
還沒貼上指紋之前，第一次執行會在印出指紋之後以 `ValueError` 停止，這是預期的行為。

`client.read(node_name)` 傳回一個 dict，內容有 `node`、`temperature_k`、`timestamp_s`、
`sample_age_s`、`sample_age_raw_s`、`status`、`outdated`、`valid`。可能的例外：
`ConnectionError`（網路、逾時、TLS）、`PermissionError`（HTTP 403：金鑰錯誤或沒有讀取權限）、
`RuntimeError`（其他 HTTP 錯誤、沒有有效讀值、數值不是有限數）。指紋不是 64 個十六進位字元時，
建立用戶端就會 raise `ValueError`。

### 背景監測與連鎖

接在同一個腳本裡，放在上一個範例的 `client.close()` 之後（它沿用 `BlueforsClient`、`HOST`、`PORT`、
`KEY` 與 `FINGERPRINT`）：

```python
import time
from bluefors_temp import TempMonitor, TempInterlock

client = BlueforsClient(HOST, port=PORT, key=KEY, cert_fingerprint=FINGERPRINT)
monitor = TempMonitor(client, interval_s=2.0)        # background thread; reads all five stages
monitor.start()
monitor.wait_first(timeout=30)
interlock = TempInterlock(monitor, t_pause=4.0, t_resume=3.8)
for _ in range(3):
    safe = interlock()             # False when too warm, stale, invalid or unreadable
    print(interlock.last, "OK" if safe else interlock.reason)
    time.sleep(2)
monitor.stop(join=True)
client.close()
```

`TempInterlock` 是 fail-safe 的。下列任一情況都會傳回 `False`：磁鐵溫度大於等於 `t_pause`
（之後要降到小於等於 `t_resume` 才恢復）、還沒讀到任何溫度、最近一次成功讀取距今超過 `max_read_gap_s`
（預設 30 s）、樣本比 `max_sample_age_s`（預設 60 s）舊或時間戳這麼久沒有變、API 把資料標為無效、
數值是 NaN 或無限大、溫度低於 `t_min`（預設 1.5 K，代表節點設錯或溫度計故障）。
`t_pause` 不得高於 4.2 K。

## 使用磁鐵控制程式

以下是概觀。每一個步驟、每一個面板與每一則錯誤訊息的說明都在[使用手冊](docs/user-manual.zh-TW.md)。

1. **設定。** 在「設定」分頁填入 Bluefors 的「主機 IP」、「HTTPS 埠」與「API key」，按「取得指紋」，
   確認各層的節點名稱，填入「本機來源 IP」（量測電腦接磁鐵交換器那張網路卡的位址），
   按「測試連線」，再按「💾 儲存設定」。
2. **先用模擬模式演練**，做法如上一節。
3. **連線。** 按「全部中斷」，選「實機（430 + Bluefors）」，按「🔌 連線磁鐵 (X/Y/Z)」。
   程式會把每台 430 的名稱、序號、單位、coil constant、電流上限、斜率段和 `magnet_config.json` 逐項核對，
   不符就拒絕繼續；唯一的例外是 430 的斜率低於設定的上限，這只會出現警告。
   接著按「🌡 連線溫度 (Bluefors)」，等溫度面板顯示「連鎖：OK」。
   實機磁鐵不能搭配模擬溫度來源。
4. **上限。** 「磁場上限（軟體，只能比硬上限低）」面板可以為這次實驗把上限調低：
   「|B| ≤」、「純Z ≤」、「斜率 ≤」，以及「X ≤」「Y ≤」「Z ≤」。按「套用上限」生效，
   按「恢復硬上限」取消。這些值永遠不能高於 `magnet_config.json` 與 `VECTOR_CONFIG` 的數值。
5. **連鎖。** 「暫停 ≥」（預設 4.0 K，最高 4.2 K）、「恢復 ≤」（預設 3.8 K）、「逾時」（預設 60 s），
   再按「套用門檻」。勾選「溫度守護：非本程式發出的 ramp 超溫時也自動 PAUSE」時，
   只要磁鐵與溫度都已在本程式連線，從面板或其他程式發出的 ramp 在連鎖不安全時也會被 PAUSE。
   連鎖只會讓正在變化的磁場 PAUSE，不會把保持中的磁場降下來或歸零。
6. **前往某個向量。** 在「手動控制」選「直角座標 (Bx, By, Bz)」或「球座標 (B, θ, φ)」，輸入目標，
   按「▶ 前往目標」。程式會在允許區域內規劃路徑（必要時插入 Z 軸上的中繼點），
   把三軸的斜率按位移比例縮放，讓三軸沿直線同時到達，而且只有在連鎖安全時才送出 RAMP。
   實機模式下每個操作都會先跳出確認視窗。
7. **旋轉掃描。** 在「旋轉掃描」分頁設定「🔵 起點」與「🟢 終點」（總場強 B、Z 夾角 θ、XY 方位 φ）、
   「測量點數」（2 到 500）、「每點停留 (s)」與「路徑模式」：
   「大圓等角速旋轉 (slerp)」沿大圓以固定角度間隔旋轉；「螺旋：θ、φ 各自線性」則讓 θ 與 φ 各自線性內插。
   3D 預覽會顯示路徑與預估時間。按「▶ 開始掃描」開始。掃描結束後磁場保持在最後一點。
8. **暫停、停止、歸零。** 「⏸ 暫停」讓三軸暫停並保留目前的操作；「⏵ 繼續」接著做。
   「⏹ 停止並歸零」結束操作、PAUSE，再把三軸降到零。「⏹ 歸零」在沒有操作時把三軸歸零。
   「⛔ 緊急 PAUSE（三軸）  [Esc]」或鍵盤 Esc 會讓三軸立刻 PAUSE、磁場保持，不會歸零。
9. **資料輸出。** 所有檔案都寫在紀錄資料夾（「設定」分頁的「紀錄資料夾」；預設是
   `magnet_app/sweep_data/`）：

   | 檔案 | 內容 |
   |---|---|
   | `sweep_YYYYMMDD_HHMMSS.csv` | 每個測量點一列：`i, time, tgt_x, tgt_y, tgt_z, act_x, act_y, act_z, B_mag, temp_K` |
   | `sweep_YYYYMMDD_HHMMSS.gif` | 掃描的動畫（有勾選「存 GIF 動畫」時） |
   | `monitor_YYYYMMDD.csv` | 連續紀錄（啟用時）：`time, Bx_T, By_T, Bz_T, B_T, state_x, state_y, state_z, T_magnet_K, T_t4k_K, T_t50k_K, T_still_K, T_mxc_K, op` |
   | `magnet_app.log` | 「日誌」分頁顯示的所有內容 |

   欄位名稱與檔案格式在兩種介面語言下都相同。

## 設定參考

### magnet_config.json

位置：`magnet_app/magnet_config.json`（已被 git 忽略），或環境變數 `MAGNET_CONFIG_FILE` 指定的路徑。
範本：`magnet_app/magnet_config.example.json`。這個檔案只在 `vector_sweep_core` 被 import 時讀取一次；
修改後要重新啟動程式。

```json
{
  "axes": {
    "x": { "ip": "...", "name": "...", "serial": "...",
           "coil_constant_t_per_a": 0.0, "current_limit_a": 0.0,
           "field_limit_t": 0.0, "ramp_rate_t_per_min": 0.0 },
    "y": { },
    "z": { }
  }
}
```

| 欄位（每軸） | 型別 | 意義 | 連線時與每次掃描前和 430 核對的內容 |
|---|---|---|---|
| `ip` | 字串 | 該軸 Model 430 的網路位址。 | 連線本身。 |
| `name` | 字串，至少 3 個字元 | 430 的 IP name（`IPNAME?` 的回覆）。 | 430 回報的名稱必須包含這段文字（不分大小寫）。 |
| `serial` | 字串，至少 5 個字元 | 430 的序號，寫法與 `*IDN?` 回覆裡的相同。 | `*IDN?` 必須包含這段文字。 |
| `coil_constant_t_per_a` | 大於 0 的數 | 430 裡儲存的 coil constant，單位 T/A。 | 相差不得超過 2e-5 T/A。 |
| `current_limit_a` | 大於 0 的數 | 430 裡儲存的電流上限，單位 A。 | 相差不得超過 1e-3 A。 |
| `field_limit_t` | 大於 0 的數 | 本軟體在該軸最高可以要求的磁場，單位 T。z 的值同時是純 Z 軸的上限。 | 必須等於 430 唯一一段斜率的上限（相差 2e-3 T 以內），而且不得超過 coil constant × 電流上限。 |
| `ramp_rate_t_per_min` | 大於 0 的數 | 斜率的軟體上限，單位 T/min。三軸一律以所有上限中最低的那個移動。 | 430 的斜率不得高於這個值；低於這個值只會警告。 |

`magnet_config.py` 的檢查規則（違反任何一條，設定檔就不合法，程式只能使用模擬模式；絕不會改用預設值）：

- 最上層是物件。以 `_` 開頭的鍵是註解。其餘只能有 `axes`，裡面剛好是 `x`、`y`、`z` 三軸，
  每軸剛好是上面七個欄位。
- `"_example": true` 是範例檔的標記；還留著它的檔案會被拒絕。
- 字串不可含空白字元。三軸的 `ip`、`name`、`serial` 必須各不相同，而且任一軸的 name 或 serial
  不可以是另一軸的子字串。
- 數值必須是 JSON number（不接受字串或布林）、有限、大於 0。NaN、Infinity 與重複的鍵都會被拒絕。
- `field_limit_t` ≤ `coil_constant_t_per_a` × `current_limit_a`。
- `axes.z.field_limit_t` 不得低於 `VECTOR_CONFIG["sphere_t"]`（1 T）；最小的 `ramp_rate_t_per_min`
  不得低於 1e-4 T/min。

### settings.json

`magnet_app/settings.json` 在按「💾 儲存設定」與關閉程式時寫入，已被 git 忽略。檔案不存在時使用預設值；
型別不對的項目會換成預設值；溫度相關的設定不合法時，整組換回預設值。

| 鍵 | 預設值 | 意義 |
|---|---|---|
| `bf_host` | `"192.168.0.103"` | Bluefors 控制電腦的位址。預設值只是預先填好的內容，請改成你自己的。 |
| `bf_port` | `49098` | Control Software API 的 HTTPS 埠。 |
| `bf_key` | `""` | API 金鑰。只有 `remember_key` 為 true 時才會寫進檔案，而且是明文。 |
| `remember_key` | `false` | 「記住 API key（明文存在 settings.json）」。 |
| `bf_fingerprint` | `""` | 釘選的憑證 SHA-256 指紋；空白代表不驗證伺服器憑證。 |
| `nodes` | `magnet`：`mapper.bf.temperatures.tmagnet`、`t4k`：`...t4k`、`t50k`：`...t50k`、`still`：`...tstill`、`mxc`：`...tmixing` | 各層在 API 裡的節點名稱。磁鐵節點供連鎖使用，不可與其他層相同。 |
| `temp_interval_s` | `2.0` | 讀取週期。必須小於 `max_read_gap_s`。 |
| `source_ip` | `"169.254.5.101"` | 本機用來連 430 的那張網路卡的位址。預設值只是預先填好的內容，請改成你自己的。 |
| `ami_port` | `7180` | 430 的 TCP 埠：7180 或 7185。 |
| `t_pause` | `4.0` | 暫停門檻（K）；最高 4.2。 |
| `t_resume` | `3.8` | 恢復門檻（K）；低於 `t_pause`、高於 1.5。 |
| `max_sample_age_s` | `60.0` | 資料逾時。 |
| `max_read_gap_s` | `30.0` | 讀取中斷判定。GUI 上沒有這個欄位；要改請直接編輯檔案。 |
| `guard` | `true` | 溫度守護（針對不是本程式發出的 ramp）。 |
| `data_dir` | `"sweep_data"` | 紀錄資料夾；相對路徑是相對於 `magnet_app/`。 |
| `save_gif` | `true` | 每次掃描存一個 GIF。 |
| `sim_speed` | `60.0` | 模擬時間倍率。 |
| `user_limits` | `{}` | 在「磁場上限」面板調低的上限：`sphere`、`zline`、`rate`、`axis` {`x`, `y`, `z`}。 |
| `cont_log` | `false` | 連續紀錄的開關。 |
| `cont_log_interval_s` | `5.0` | 連續紀錄的間隔；最少 1 s。 |
| `sweep` | `{}` | 上次的掃描參數：`start`、`end`、`steps`、`dwell`、`mode`（`"gc"` 或 `"sph"`）。 |
| `language` | `"auto"` | 介面語言：`"auto"`、`"zh"` 或 `"en"`。 |

### 環境變數

| 變數 | 使用的地方 | 意義 |
|---|---|---|
| `MAGNET_CONFIG_FILE` | `magnet_config.py` | 指定另一個磁鐵設定檔的路徑，取代 `magnet_app/magnet_config.json`。含有 `"_example": true` 的檔案在這裡同樣會被拒絕。 |
| `MAGNET_APP_LANG` | `i18n.py` | `zh` 或 `en`（也接受 `zh-TW`、`en-US` 這類寫法）。優先於 `settings.json` 裡儲存的語言。 |
| `MAGNET_ENV` | `setup_env.bat`、`run_magnet_app.bat` | conda 環境的名稱（預設 `qd_meas`）。批次檔的命令列參數優先於這個變數。 |

### 介面語言

語言依下列順序決定：程式碼呼叫 `i18n.set_language()`、`MAGNET_APP_LANG`、`settings.json` 的 `"language"`、
作業系統（在 Windows 上是系統的顯示語言：中文顯示繁體中文，其他語言顯示 English）。

在 GUI 裡：「設定」分頁的「語言 / Language」，選項有「Auto / 自動」、「繁體中文」、「English」。
選擇後立刻儲存，下次啟動程式時生效。在命令提示字元裡只對這一次生效的寫法：

```
set MAGNET_APP_LANG=en
python magnet_app.py
```

資料檔、設定檔的鍵與儀器指令都不隨語言改變。

## measure_hook：在每個測量點自動量測

要在旋轉掃描的每個測量點執行自己的量測，把 `magnet_app/measure_hook_example.py` 複製成
`magnet_app/measure_hook.py`（已被 git 忽略）。程式啟動時會載入它，並在日誌寫下
「已載入 measure_hook.py：每個測量點停留後會呼叫 measure()」。檔案裡必須定義：

```python
def measure(i, target, actual, app):
    ...
```

| 參數 | 意義 |
|---|---|
| `i` | 第幾個測量點，從 0 開始。 |
| `target` | 規劃的磁場向量 `(Bx, By, Bz)`，單位 T。 |
| `actual` | 430 回報的磁場向量 `(Bx, By, Bz)`，單位 T。 |
| `app` | `MagnetApp` 物件。`app.temp_interlock.last` 是最近一次的磁鐵溫度（K）；`app.data_dir()` 傳回紀錄資料夾。 |

它在到達測量點並停留完畢之後被呼叫。hook 裡 raise 的例外只會寫進日誌，掃描會繼續。最小範例：

```python
import os
import time


def measure(i, target, actual, app):
    path = os.path.join(app.data_dir(), "measure_hook_log.txt")
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%H:%M:%S')} point {i} "
                f"B=({actual[0]:+.4f},{actual[1]:+.4f},{actual[2]:+.4f}) T "
                f"T_magnet={app.temp_interlock.last}\n")
```

hook 在程式的操作執行緒裡執行，不是 GUI 執行緒：它必須 return，掃描才會往下走，而且不可以直接操作 Tk 元件。
要在日誌寫一行請用 `app.q.put(("log", "文字"))`。hook 執行期間，程式仍持續監看三軸；
有軸在動、失超或磁場離開測量點時會讓三軸 PAUSE。hook 是你自己的程式碼，
這份文件描述的檢查不涵蓋它做的事。

## 執行測試

不需要硬體，也不會連到任何儀器。測試使用假的 Model 430 TCP 伺服器（`tests/fake_ami430.py`）、
在 `127.0.0.1` 上的假 Bluefors API，以及測試專用的磁鐵設定（`tests/magnet_config_for_tests.json`）。

單元測試，在 `magnet_app` 資料夾執行：

```
python -m pip install -r requirements-dev.txt
python -m pytest tests -q -p no:cacheprovider
```

通過時最後一行類似 `346 passed in 30s`（數字會隨測試增加而變大），沒有 `failed` 或 `error`。
沒有 openssl 時，TLS 相關的測試會顯示為 skipped。`python check_env.py --tests` 會在環境檢查之後執行同一套測試。

GUI 端到端測試（會開啟程式視窗約兩分鐘；執行期間不要操作那個視窗）：

```
python tests/gui_e2e.py
python tests/gui_e2e.py --lang=en
python tests/gui_e2e.py --reject-at-rest
```

它在實機模式下執行 GUI，對象是 `127.0.0.1` 上的假儀器；測試內建的防護會拒絕連到其他任何位址。
`--lang=zh|en` 選擇介面語言（預設 `zh`）；`--reject-at-rest` 讓假 430 模擬較嚴格的韌體。需要 openssl。
通過時最後會印出 `N/N checks passed` 與 `E2E OK`，結束碼為 0。pytest 不會自動收集這個檔案。

## 專案結構

```
cryo-lab-monitor/
├── README.md, README.zh-TW.md        本說明
├── INSTALL.md, INSTALL.zh-TW.md      安裝、設定、搬移、更新
├── LICENSE                           MIT 授權條款
├── .gitignore, .gitattributes
├── docs/
│   ├── user-manual.md                使用手冊（English）
│   └── user-manual.zh-TW.md          使用手冊（繁體中文）
├── magnet_app/
│   ├── README.md, README.zh-TW.md    給維護程式的人的說明
│   ├── magnet_app.py                 桌面程式（Tkinter + matplotlib）
│   ├── vector_sweep_core.py          允許區域、路徑規劃、三軸同步 ramp、歸零、模擬器
│   ├── ami430_control.py             AMI Model 430 驅動（TCP 上的 SCPI）
│   ├── bluefors_temp.py              Bluefors API 用戶端、監測執行緒、溫度連鎖
│   ├── magnet_config.py              magnet_config.json 的載入與驗證
│   ├── magnet_config.example.json    magnet_config.json 的範本
│   ├── i18n.py                       介面語言的選擇與翻譯查表
│   ├── locale/en/*.json              英文對照表，每個模組一個檔案
│   ├── locale/allow/*.json           刻意不翻譯的中文字面值（只有測試會讀）
│   ├── check_env.py                  環境檢查（只做本機檢查）
│   ├── measure_hook_example.py       量測 hook 範例
│   ├── setup_env.bat                 Windows 上第一次使用的安裝
│   ├── run_magnet_app.bat            Windows 上的啟動檔
│   ├── requirements.txt, requirements-dev.txt
│   └── tests/
│       ├── conftest.py, fake_ami430.py, magnet_config_for_tests.json
│       ├── test_ami430.py, test_bluefors_temp.py, test_vector_core.py
│       ├── test_magnet_config.py, test_i18n.py
│       └── gui_e2e.py                GUI 端到端測試（手動執行）
└── tools/
    └── make_package.py               把 git 追蹤的檔案打包成 ZIP，用來搬移自己的安裝
```

在本機產生、不會進版控的檔案：`magnet_app/magnet_config.json`、`magnet_app/settings.json`、
`magnet_app/measure_hook.py`、`magnet_app/sweep_data/`。

## 疑難排解

| 現象 | 原因與處理 |
|---|---|
| 啟動時日誌出現「⚠ 沒有合法的磁鐵設定檔，只能使用模擬模式（實機連線會被拒絕）：…」 | `magnet_config.json` 不存在、不合法，或還留著 `"_example": true`。訊息裡有檔案路徑與原因。修正後重新啟動。模擬模式不受影響。 |
| 跳出「磁鐵設定檔」視窗，日誌出現「❌ 拒絕連線實機：…」 | 原因同上，發生在實機模式按下連線時。程式沒有對任何儀器送出任何東西。 |
| 「❌ 磁鐵連線失敗：…」並列出與 430 不符的項目 | `magnet_config.json` 裡的某個值和 430 回報的不同（名稱、序號、單位、coil constant、電流上限、斜率段）。找出哪一邊是錯的再修正；不要只為了讓訊息消失而改檔案。 |
| 連線 430 逾時 | 檢查「本機來源 IP」（必須是這台電腦上的位址）、網路線，以及是否有其他程式佔住埠 7180；可以在「設定」分頁改用 7185。 |
| 「憑證指紋不符」 | Control Software 的憑證換過，或回應的不是原本那台電腦。先向負責控制電腦的人確認，再接受新的指紋。 |
| 「Bluefors 拒絕存取（API key 無效或沒有 values 讀取權限）」 | 金鑰錯誤，或金鑰沒有讀取權限。 |
| 連鎖原因「磁鐵溫度 … K 低於合理下限 1.5 K…」 | 磁鐵節點設成了其他層，或溫度計故障。檢查「設定」分頁的節點名稱。 |
| 連鎖原因「溫度資料過舊 … s…」或「Bluefors 電腦時鐘比本機快 … s…」 | 兩台電腦的時鐘不一致，或 Control Software 沒有在更新資料。請同步兩台電腦的時間。 |
| 中文顯示成方框 | 沒有安裝中文字型。安裝一種（例如微軟正黑體或 Noto Sans CJK TC），或使用 `MAGNET_APP_LANG=en`。 |
| 語言沒有改變 | 重新啟動程式。有設定 `MAGNET_APP_LANG` 時，它優先於選單的選擇。 |
| `run_magnet_app.bat` 顯示「Cannot activate the conda environment」 | 先執行 `setup_env.bat`，或把環境名稱當參數：`run_magnet_app.bat myenv`。 |
| `settings.json` 或資料檔寫不進去 | 資料夾正在被同步，或是唯讀。專案與紀錄資料夾請放在雲端同步資料夾之外。 |

更多情況與確切的訊息文字請看[使用手冊](docs/user-manual.zh-TW.md)。

## 文件

| 文件 | 內容 |
|---|---|
| [INSTALL.zh-TW.md](INSTALL.zh-TW.md) / [INSTALL.md](INSTALL.md) | 安裝、`magnet_config.json`、環境檢查、搬到另一台電腦、更新。 |
| [docs/user-manual.zh-TW.md](docs/user-manual.zh-TW.md) / [docs/user-manual.md](docs/user-manual.md) | 操作磁鐵：第一次設定、每個面板、掃描、連鎖、上限、紀錄檔、異常狀況、錯誤訊息、在 notebook 裡使用。 |
| [magnet_app/README.zh-TW.md](magnet_app/README.zh-TW.md) / [magnet_app/README.md](magnet_app/README.md) | 給維護程式碼的人的模組說明。 |
| [README.md](README.md) | 本文件的英文版。 |

程式碼註解引用了 AMI Model 430 手冊（revision 14）的頁碼，並依據 Bluefors Remote Access Control API Gen.1
Technical Reference v4.0。這些文件不隨專案提供，
請向原廠取得。

## 參與貢獻

歡迎提出 issue 與 pull request。請注意：

- 送出 pull request 之前先執行單元測試，並說明這項修改是在實機上驗證過，還是只用模擬器測試。
- 不要放入任何場域專屬的資料：序號、位址、API 金鑰、憑證指紋、原廠文件，或從規格書抄下來的數值。
  `magnet_config.json` 與 `settings.json` 被 git 忽略就是這個原因。
- 修改上限、允許區域或連鎖時，必須附上測試。

新增或修改使用者看得到的字串：

1. 原始碼裡的中文就是查表的鍵。用 `_()` 包住一整個字串：`_("連線失敗")`。有數值時使用具名欄位，
   先翻譯再格式化：`_("目標 {b:.3f} T 超出限制").format(b=b)`。不要把 f-string 或字串相加的結果傳給 `_()`。
   模組層級的常數用 `N_()` 標記，顯示時再用 `_()` 翻譯。
2. 把英文加到 `magnet_app/locale/en/<模組名稱>.json`，鍵是同一句中文（檔名與模組同名，
   `tools/` 底下的檔案也一樣）。欄位（含格式規格）必須完全相同。
3. 同一句中文出現在兩個模組時，兩個檔案裡的英文必須相同。
4. 在 `magnet_app` 執行 `python -m pytest tests/test_i18n.py -q -p no:cacheprovider`。
   它會檢查每個字串都有英文、欄位一致、沒有多餘的鍵，以及 `_()` 之外沒有遺漏的中文。

寫進資料檔的文字（CSV 欄位名稱、JSON 的鍵）不翻譯。

## 授權

MIT。見 [LICENSE](LICENSE)。Copyright (c) 2026 justin910908.
