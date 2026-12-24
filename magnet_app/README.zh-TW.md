# magnet_app：模組說明

繁體中文 | [English](README.md)

給維護或想重複使用這個資料夾裡程式碼的人。安裝請看 [INSTALL.zh-TW.md](../INSTALL.zh-TW.md)；
操作磁鐵請看[使用手冊](../docs/user-manual.zh-TW.md)；專案概觀、安全注意事項與設定參考請看
[專案 README](../README.zh-TW.md)。

這個軟體驅動的是超導磁鐵。修改這裡的任何東西之前，請先讀
[專案 README 的安全注意事項](../README.zh-TW.md#安全注意事項與免責聲明)。

## 模組

| 檔案 | 用途 | 引用本資料夾的模組 | 第三方套件 |
|---|---|---|---|
| `ami430_control.py` | `AMI430`：對一台 AMI Model 430 的一條 TCP 連線（SCPI）。 | `i18n` | 無 |
| `bluefors_temp.py` | `BlueforsClient`、`fetch_server_fingerprint`、`TempMonitor`、`TempInterlock`、`CombinedInterlock`、`SimTemperatureSource`。 | `i18n` | `requests` |
| `magnet_config.py` | 載入並驗證 `magnet_config.json`；`MagnetConfigError`；模擬器用的佔位值。 | `i18n` | 無 |
| `vector_sweep_core.py` | `MAGNET_CONFIG`、`VECTOR_CONFIG`、使用者上限、允許區域、路徑規劃、`verify_config`、`ramp_vector`、`zero_all`、`run_sweep`、`SimAMI430`。 | `ami430_control`、`magnet_config`、`i18n` | 無 |
| `magnet_app.py` | `MagnetApp`，Tkinter 桌面程式。 | 以上全部 | `numpy`、`matplotlib`、`pillow`（GIF） |
| `i18n.py` | 介面語言與翻譯查表（`tr`、`N_`）。 | 無 | 無 |
| `check_env.py` | 環境檢查；加 `--tests` 另外執行單元測試。 | 會 import 上述模組 | 無 |
| `measure_hook_example.py` | 選用的 `measure_hook.py` 的範本。 | 無 | 無 |

模組之間直接以名稱互相 import（`import vector_sweep_core`），所以這個資料夾必須在 `sys.path` 裡。
`magnet_app.py` 與 `check_env.py` 會自己加入。

## 限制值放在哪裡

- **每軸的數值**（位址、名稱、序號、coil constant、電流上限、場上限、斜率上限）在 `magnet_config.json`，
  在 `vector_sweep_core` 被 import 時載入一次，結果是 `vector_sweep_core.MAGNET_CONFIG`。
  檔案不存在或不合法時，`MAGNET_CONFIG` 是模擬器用的佔位值，
  `vector_sweep_core.MAGNET_CONFIG_ERROR` 記下原因（`None` 代表合法）。
- **三軸合成場的允許區域**是 `vector_sweep_core.py` 的 `VECTOR_CONFIG`：`sphere_t`（1 T）、
  `envelope`（`"sphere_plus_z"`）、`transverse_tol_t`（0.005 T）。它是為 3-1-1 T 的向量磁鐵寫的，
  不能從設定檔調整；合成場額定值不同的磁鐵必須修改這裡的程式碼。
- **溫度上限**是 `bluefors_temp.py` 的 `T_PAUSE_MAX_K = 4.2` 與 `T_MAGNET_MIN_K = 1.5`
  （`vector_sweep_core.py` 另有 `MAGNET_T_MAX_K`、`MAGNET_T_MIN_K`，給保留在那裡、供腳本使用的精簡版
  `TempInterlock`）。
- **使用者上限**（在 GUI 裡設定）只能把硬上限往下調：
  `vector_sweep_core.set_user_limits(axis=None, sphere_t=None, zline_t=None, rate_tmin=None)`。
  這個函式會重新指定模組的全域變數，所以 `SPHERE_T`、`ZLINE_T`、`RAMP_RATE_TMIN`、`USER_RATE_CAP`
  要用 `core.名稱` 讀取，不要用 `from vector_sweep_core import 名稱`。

## 實機關卡

沒有合法的 `magnet_config.json` 時，`vector_sweep_core.require_hardware_config(mags=None)` 會 raise
`MagnetConfigError`；只有在 `mags` 裡每個物件的屬性 `simulated` 都是 `True` 時才放行（`SimAMI430` 有這個屬性）。
呼叫它的地方有 `verify_config`、`ramp_vector`、`zero_all`、`run_sweep`，以及 GUI 在實機模式開啟連線之前。

有兩件事刻意不經過這道關卡：

- PAUSE（`_pause_all`、緊急 PAUSE）。停止磁場變化永遠允許。
- `ami430_control.AMI430`。驅動不讀 `magnet_config.json`；直接使用時，只有 430 自己回報的單軸上限
  （coil constant × 電流上限）有效，它完全不知道三軸合成場的允許區域。
  請不要把驅動描述成受保護的，也不要新增繞過 `vector_sweep_core` 去改變磁場的呼叫。

## 修改前應該知道的設計原則

驅動（`ami430_control.py`）：

- 每個指令與它的回覆都在同一條連線的鎖裡完成，狀態監測執行緒與操作執行緒的回覆不會互相錯位。
- 任何 I/O 錯誤、逾時或格式不對的回覆，都會把連線標成失效，之後所有呼叫都 raise。
  否則晚到的回覆會被當成下一個查詢的答案。要繼續使用必須重新建立 `AMI430` 物件。
- 430 對設定與動作指令不會回覆；指令被拒絕時只在錯誤佇列裡多一筆。
  所以驅動在每個指令後以 `*OPC?` 握手並讀取錯誤佇列，目標與斜率另外讀回比對。
- 只實作單行回覆的查詢。要加多行回覆的查詢，必須另外寫讀取邏輯。
- 拒絕使用埠 23（它會廣播面板顯示）。埠 7180 連上後有一行 Hello，7185 沒有。
- 所有限制值的單位都是 T 與 T/min。`require_units()` 與 `limits()["units"]` 讓呼叫端確認
  430 沒有被改成 kG 或每秒。

向量層（`vector_sweep_core.py`）：

- 每一段的順序固定：三軸 PAUSE、在暫停中設好斜率與目標、連鎖安全才送 RAMP。
  430 不在 PAUSED 時，一改目標就會立刻開始 ramp。
- 三軸使用同一個共同斜率上限（430 預載值、`MAGNET_CONFIG`、使用者上限取最小），再按位移比例縮放，
  所以三軸同時到達，軌跡是直線弦。結束後恢復預載的斜率。
- 允許區域（球加 Z 軸線）不是凸集。`plan_transition()` 會插入 Z 軸上的中繼點；
  `ramp_vector()` 會拒絕弦線離開允許區域的單步。
- `verify_config()` 在連線時與每次掃描前都會執行。

溫度（`bluefors_temp.py`）：

- 掃場迴圈裡不發 HTTP 請求。`TempMonitor` 在自己的執行緒輪詢；`TempInterlock` 只判斷快取的快照，
  任何有疑慮的情況都視為不安全。
- 讀取間隔用 monotonic 時鐘量測。
- `requests` 的例外一律以 `from None` 重新 raise，並把金鑰遮掉，因為原始訊息含有帶 `?key=` 的完整 URL。

GUI（`magnet_app.py`）：

- 只有主執行緒可以操作 Tk。背景執行緒把事件放進 `self.q`，由 `_drain()` 處理。
- 操作（手動前往、掃描、歸零）在單一的操作執行緒裡執行；有操作進行中時不能再開始另一個。
- modal 對話框會擋住 Esc（緊急 PAUSE）。操作進行中可能執行到的程式碼不要開對話框，改寫日誌。

## 本機檔案（已被 git 忽略）

| 檔案 | 由誰寫入 | 內容 |
|---|---|---|
| `magnet_config.json` | 使用者 | 這台設備的磁鐵設定。 |
| `settings.json` | GUI | 程式設定；勾選「記住 API key」時會含有明文的 API 金鑰。 |
| `measure_hook.py` | 使用者 | 選用的量測 hook。 |
| `sweep_data/` | GUI | 預設的紀錄資料夾：掃描的 CSV 與 GIF、`monitor_YYYYMMDD.csv`、`magnet_app.log`。 |

注意：`locale/en/magnet_config.json` 是 `magnet_config.py` 的英文對照表，不是設定檔。
`.gitignore` 與 `tools/make_package.py` 都為它設了例外。

## 翻譯

原始碼裡的中文就是查表的鍵；英文放在 `locale/en/<模組名稱>.json`。

```python
from i18n import tr as _, N_

_("連線失敗")
_("目標 {b:.3f} T 超出限制").format(b=b)        # named placeholders; format after translating
LABELS = {"t_pause": N_("暫停門檻")}             # module level: mark with N_(), translate when shown
```

- 不要把 f-string、字串相加的結果或已經格式化的字串傳給 `_()`。
- 在這些模組裡 `_` 是函式，不要拿它當作用完就丟的變數名稱。
- 會被儲存、比對或寫進資料檔的字串（狀態名稱、CSV 欄位名稱、設定檔的鍵、SCPI 指令）不翻譯。
- 必須保持不翻譯的中文字面值，要列在 `locale/allow/<模組名稱>.json` 並寫明原因。
- 在 import 時就組好的訊息（例如 `MAGNET_CONFIG_ERROR`）會停留在 import 當下的語言。
  換語言時已經畫好的元件不會重畫，GUI 需要重新啟動。
- 不要在 `locale/` 裡放 `__init__.py`，那會蓋掉標準函式庫的 `locale` 模組。

這些規則由 `tests/test_i18n.py` 檢查。

## 測試

在這個資料夾執行：

```
python -m pip install -r requirements-dev.txt
python -m pytest tests -q -p no:cacheprovider
```

| 檔案 | 涵蓋範圍 |
|---|---|
| `tests/test_ami430.py` | 驅動，對象是 `tests/fake_ami430.py`（依 Model 430 協定寫的 TCP 伺服器）。 |
| `tests/test_bluefors_temp.py` | API 用戶端（對象是 `http.server` 寫的假 API）、TLS 指紋釘選（需要 openssl）、監測、連鎖。 |
| `tests/test_vector_core.py` | 允許區域、路徑規劃、三軸同步 ramp、歸零、掃描、各種故障情況，使用 `SimAMI430`。 |
| `tests/test_magnet_config.py` | 設定檔的載入與驗證，以及實機關卡。 |
| `tests/test_i18n.py` | 對照表是否完整，以及上述規則。 |
| `tests/gui_e2e.py` | 整個 GUI 在實機模式下對 `127.0.0.1` 上的假儀器執行。會開啟視窗，需手動執行：`python tests/gui_e2e.py [--lang=zh\|en] [--reject-at-rest]`。pytest 不會自動收集。 |

`tests/conftest.py` 在 import 任何模組之前，把 `MAGNET_CONFIG_FILE` 指到
`tests/magnet_config_for_tests.json`，並強制 `MAGNET_APP_LANG=zh`，因為測試比對的是中文訊息。
它也會在每個測試前後重設使用者上限，並中止卡住超過 120 秒的測試。

沒有任何測試會連到真實的儀器。用模擬器做的自動化測試，不能取代在自己的硬體上以低磁場謹慎進行的第一次實測。
