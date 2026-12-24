# 安裝說明

繁體中文 | [English](INSTALL.md)

這份文件說明如何安裝、設定、搬移、更新與移除這個專案裡的程式。操作磁鐵的方法請看
[使用手冊](docs/user-manual.zh-TW.md)；專案概觀請看 [README](README.zh-TW.md)。

> **連接實機之前請先讀這一段。** 這個軟體控制的是超導向量磁鐵。你填在
> `magnet_config.json`（第 4 章）裡的數值決定軟體允許做什麼；數值填錯可能造成失超或損壞磁鐵。
> 本軟體不附任何擔保（見 [LICENSE](LICENSE)）。在有合法的 `magnet_config.json` 之前，
> 程式只能使用模擬模式，第一次使用也應該從模擬模式開始。

## 目錄

1. [需求](#1-需求)
2. [取得程式](#2-取得程式)
3. [建立 Python 環境](#3-建立-python-環境)
4. [建立 magnet_config.json](#4-建立-magnet_configjson)
5. [環境檢查](#5-環境檢查)
6. [啟動程式](#6-啟動程式)
7. [第一次設定](#7-第一次設定)
8. [把安裝搬到另一台電腦](#8-把安裝搬到另一台電腦)
9. [更新](#9-更新)
10. [移除](#10-移除)

---

## 1. 需求

軟體：

| 項目 | 需求 |
|---|---|
| 作業系統 | Windows 10 或 11。兩個 `.bat` 指令檔只能在 Windows 使用。Linux 與 macOS 未經測試（3.3 節）。 |
| Python | 3.9 以上，含 `tkinter`。版本更舊時 `check_env.py` 會回報 `[FAIL]`。`setup_env.bat` 建立 conda 環境時使用 Python 3.11。 |
| Python 套件 | `matplotlib`、`numpy`、`requests`、`pillow`（列在 `magnet_app/requirements.txt`）。`pytest` 只有執行單元測試時需要。 |
| Anaconda 或 Miniconda | 非必要。`setup_env.bat` 與 `run_magnet_app.bat` 找得到 conda 就使用 conda，找不到就改用一般的 Python。 |
| git | 非必要。`git clone`、`git pull` 與 `tools/make_package.py` 需要它。 |
| openssl | 非必要，只有測試會用到。沒有它時，HTTPS 相關的單元測試會略過，`tests/gui_e2e.py` 無法執行。安裝 Git for Windows 就會有。 |

硬體，只有實機操作才需要（模擬模式完全不需要）：

- 三台 AMI Model 430 電源供應器控制器，每軸一台，可經由乙太網路的 TCP 埠 7180（或 7185）連線。
  每一台都必須設定成：磁場單位為 tesla、斜率的時間單位為分鐘、斜率段剛好一段。
- 量測電腦上有一張與三台 430 在同一個子網路的網路卡。
- 一台執行 Bluefors Control Software 的控制電腦，已開啟 API，並有一把具讀取權限的 API key。
  程式只從它讀取溫度。使用手冊 3.1 節列出需要準備好的項目；實際的操作步驟在 Bluefors 的 API 文件裡，
  請向 Bluefors 取得。
- 你自己那顆磁鐵的規格書。原廠手冊與規格書不隨本專案散布，請向 American Magnetics 與
  Bluefors 取得。

## 2. 取得程式

任選一種：

- **git clone**（建議；之後更新只要 `git pull`）：

  ```
  git clone https://github.com/justin910908/cryo-lab-monitor.git
  ```

  會建立 `cryo-lab-monitor` 資料夾。

- **下載 ZIP**：在 GitHub 頁面按 Code，再按 Download ZIP，然後解壓縮。解壓縮出來的資料夾名稱帶有
  分支名稱，例如 `cryo-lab-monitor-main`。這樣取得的資料夾不是 git 儲存庫，所以不能使用
  `git pull`，也不能執行 `tools/make_package.py`（這個工具會以「git ls-files 失敗」的錯誤停止，
  不會建立任何資料夾或檔案）。

放在哪裡：建議放在本機資料夾，例如 `C:\cryo-lab-monitor`。不要放在 OneDrive 這類雲端同步的
資料夾裡。程式預設把 `settings.json`、日誌檔與資料檔寫在自己旁邊，同步中的檔案可能剛好在程式
要寫入時被鎖住；而且若 `settings.json` 裡記住了 API key，也會被上傳到雲端。路徑建議不要含中文
等非 ASCII 字元，這是針對批次檔與其他工具的保險做法；Python 程式本身不受影響。

以下的範例都假設放在 `C:\cryo-lab-monitor`。

## 3. 建立 Python 環境

在 Windows 上，除非你想自己管理環境，否則請用 3.1 節的方式。

### 3.1 Windows：setup_env.bat

雙擊 `magnet_app\setup_env.bat`，或在命令提示字元執行：

```
cd /d C:\cryo-lab-monitor\magnet_app
setup_env.bat
```

它不會連線任何儀器；唯一的網路存取是 Python 套件庫（需要建立環境時還有 conda 的頻道）。
它依序做這些事：

1. 切換到自己所在的資料夾（`magnet_app`）。
2. 決定 conda 環境名稱，依下列順序採用第一個有設定的：
   1. 命令列的第一個參數，例如 `setup_env.bat myenv`；
   2. 環境變數 `MAGNET_ENV`；
   3. 預設值 `qd_meas`。

   名稱會不加引號直接傳給 conda，所以請用不含空白的名稱。
3. 尋找 conda：先看 `PATH`（例如在 Anaconda Prompt 裡），再依序看 `%USERPROFILE%`、
   `%LOCALAPPDATA%`、`%ProgramData%` 與 `C:\` 底下的 `anaconda3` 或 `miniconda3` 裡的
   `condabin\conda.bat`。
4. 找到 conda 時，啟用該環境。啟用失敗就詢問：

   ```
   The conda environment "qd_meas" does not exist. Create it now with Python 3.11? [Y/N]
   ```

   按 `Y` 建立並啟用環境；按 `N` 結束指令檔。
5. 找不到 conda 時，印出 `[WARN] conda not found; packages will be installed for py -3`，
   改用 Python 啟動器 `py -3`；沒有啟動器時用 `PATH` 上的 `python`。這種情況下套件會直接裝進
   那個 Python 本身，不是裝進獨立的環境。不用 conda 又想要獨立環境的話，請改用 3.2 節。
6. 執行 `pip install -r requirements.txt`。已經安裝的套件維持原來的版本，只下載缺少的套件。
   失敗時印出一行 `[ERROR]` 後停止。
7. 執行 `pip install pytest`。失敗時印出一行 `[WARN]` 後繼續，單元測試會被略過。
8. 執行 `check_env.py --tests`：先做第 5 章的環境檢查，再跑單元測試（約 30 秒）。測試只使用
   這台電腦上模擬的儀器。
9. 檢查沒有任何 `[FAIL]` 時，印出 `Done. Start the program with run_magnet_app.bat`，等你按任意鍵。
   只要有一項 `[FAIL]`，就改印一行 `[ERROR]`，等你按任意鍵後以結束碼 1 結束。

所以看到 `Done.` 就表示沒有 `[FAIL]`。`[WARN]` 不會讓腳本停下來，仍請看一下它上面的輸出。
各種結果的意義見第 5 章。兩個 `.bat` 自己印出的訊息一律是英文；`check_env.py` 的輸出則跟著
介面語言。

### 3.2 Windows：用 venv 與 pip 手動安裝

```
cd /d C:\cryo-lab-monitor\magnet_app
py -3 -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
python -m pip install pytest
python check_env.py --tests
```

`.venv` 已被 git 忽略。`requirements-dev.txt` 可以一次安裝同樣的套件加上 `pytest`
（`python -m pip install -r requirements-dev.txt`）。

用這種方式時，請在已啟用該環境的命令提示字元裡用 `python magnet_app.py` 啟動程式（6.2 節）。
`run_magnet_app.bat` 不認得 `.venv`：它找得到 conda 就用 conda，否則用 `py -3` 或 `python`。

### 3.3 Linux 與 macOS（未經測試）

這個程式只在 Windows 上開發與執行過。以下內容都沒有測試過，只能當作起點。

```
cd cryo-lab-monitor/magnet_app
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install pytest
python check_env.py --tests
python magnet_app.py
```

注意事項：

- `tkinter` 不是用 pip 安裝的。Debian 或 Ubuntu 請安裝系統套件 `python3-tk`（其他發行版的名稱
  類似）。macOS 上 python.org 的安裝程式已內含；用 Homebrew 安裝的 Python 需要另外安裝
  `python-tk`。
- `.bat` 指令檔不適用，請改用上面的指令。
- 繁體中文介面需要中文字型。程式會尋找微軟正黑體（Microsoft JhengHei）、PingFang TC 或
  Noto Sans CJK TC。都沒有的話請改用英文介面（`MAGNET_APP_LANG=en`）。

## 4. 建立 magnet_config.json

`magnet_app/magnet_config.json` 描述的是某一套特定的設備：三台 Model 430 各自的位址與身分，
以及磁鐵的各項上限。這個檔案被 git 忽略，永遠不會進入這個儲存庫。儲存庫裡只有範例檔
`magnet_app/magnet_config.example.json`，裡面的數值全是佔位值，不是任何一顆真實磁鐵的資料。

### 4.1 沒有這個檔案時會怎樣

檔案不存在、讀不到、內容不合法、或仍標記為範例檔時：

- 程式照常啟動，模擬模式可以使用（用內建的佔位值）。
- 實機模式的連線會被拒絕，而且在開啟任何網路連線之前就拒絕。對話框與日誌會顯示
  「沒有合法的磁鐵設定檔，拒絕連線或操作實機（REFUSED: …）。」以及原因。
- 「設定」分頁裡唯讀的「磁鐵硬參數」方框會顯示警告與原因。
- `check_env.py` 回報 `[WARN] 磁鐵設定檔`（不是 `[FAIL]`，因為模擬模式仍可使用）。
- `vector_sweep_core.py` 的向量函式（`verify_config`、`ramp_vector`、`zero_all`、`run_sweep`）
  會拒絕模擬器以外的任何磁鐵物件。

程式絕不會拿預設值去操作實機。這道保護有一個範圍限制：`ami430_control.py` 裡的底層驅動類別
`AMI430` 不讀這個檔案，也不受它管制。直接使用該類別的程式，只受每台 430 自己的單軸上限限制，
沒有三軸合成場的檢查。

### 4.2 步驟

1. 複製範例檔：

   ```
   cd /d C:\cryo-lab-monitor\magnet_app
   copy magnet_config.example.json magnet_config.json
   ```

2. 用文字編輯器打開 `magnet_config.json`，把 `axes` 底下的每一個值都換成你自己設備的值（4.3 節）。
3. 刪掉 `"_example": true,` 這一行。這一行還在的時候，檔案不能用於實機。
4. 以 UTF-8 編碼儲存，然後在已啟用環境的狀態下（第 5 章）執行 `python check_env.py`。出現
   `[OK] 磁鐵設定檔` 表示檔案通過驗證。
5. 程式如果正在執行，請重新啟動。這個檔案只在啟動時讀取一次。

不要猜數值。某個數字如果規格書上沒有、也無法從 430 讀出來，請先查清楚再繼續。

### 4.3 欄位

檔案的結構如下（數值為佔位值）：

```json
{
  "axes": {
    "x": {
      "ip": "192.168.1.101",
      "name": "X-AXIS",
      "serial": "430-00-001",
      "coil_constant_t_per_a": 0.016,
      "current_limit_a": 65.0,
      "field_limit_t": 1.0,
      "ramp_rate_t_per_min": 0.05
    },
    "y": { "...": "同樣的七個欄位" },
    "z": { "...": "同樣的七個欄位" }
  }
}
```

這裡的 `y` 與 `z` 是省略寫法；實際的檔案裡每一軸都要有完整的七個欄位，寫法同
`magnet_config.example.json`。

| 欄位 | 意義 | 數值從哪裡來 |
|---|---|---|
| `ip` | 該軸 Model 430 的網路位址。 | 430 的網路設定（面板）。 |
| `name` | 430 的系統名稱，也就是遠端查詢 `IPNAME?` 的回覆。連線時，430 回報的名稱必須包含這段文字（不分大小寫）。 | 430 的網路設定。 |
| `serial` | 430 的序號，寫法要和它 `*IDN?` 回覆裡的一樣。連線時，回覆必須包含這段文字（大小寫須相同）。 | 430 本身（背板標籤或 `*IDN?`）。這是控制器的序號，不是磁鐵的序號。 |
| `coil_constant_t_per_a` | Coil constant，單位 tesla／安培。必須和 430 裡儲存的值（`COIL?`，磁場單位設為 tesla 時）相差不超過 2e-5 T/A。 | 磁鐵規格書上該軸的磁場對電流比值。規格書若以 kG/A 表示，除以 10。再確認 430 裡存的是同一個值。 |
| `current_limit_a` | 電流上限，單位安培。必須和 430 裡儲存的值（`CURR:LIM?`）相差不超過 1e-3 A。 | 430 的電流上限設定。不可高於規格書上該軸的額定操作電流。 |
| `field_limit_t` | 這個軟體在該軸上最多會要求的磁場，單位 tesla。z 軸的值同時是純 Z 方向操作的上限。必須等於 430 唯一那段斜率段的上限（相差不超過 2e-3 T）。 | 規格書上該軸的額定磁場（10 kG = 1 T），或你自行選定的較低值。430 斜率段的上限要設成同一個數字。 |
| `ramp_rate_t_per_min` | 軟體的斜率上限，單位 tesla／分鐘。430 裡儲存的斜率不可以比它高；比它低可以接受，但會出現警告。 | 不高於規格書上該軸的額定斜率。規格書若以 A/s 表示，乘上 coil constant（T/A）再乘 60。三軸永遠一起用各項上限中最低的那個斜率移動。 |

430 裡儲存的值可以在面板上查看，也可以用原廠的 MagnetDAQ 程式讀取。MagnetDAQ 與本程式不要
同時對同一組 430 下指令。

有兩項上限不在這個檔案裡，而是寫在 `vector_sweep_core.py`（`VECTOR_CONFIG`）與溫度連鎖的
程式碼中：

- 合成場的允許區域：任意方向 1 T 的球，加上純 Z 軸到 `axes.z.field_limit_t` 的線段。
- 溫度連鎖使用的磁鐵溫度上限 4.2 K。

這兩項適用於 z 軸額定 3 T、x 與 y 軸各 1 T、可旋轉合成場額定 1 T 的向量磁鐵（程式是為 AMI 的
CC-MX-311-096-000-LD 型磁鐵寫的）。**你的磁鐵如果合成場額定值不同，JSON 檔無法表達這件事；
使用前必須修改並檢查程式碼。**

### 4.4 驗證規則

下列任何一項不符時，`magnet_config.py` 會拒絕這個檔案，訊息裡會指出是哪一個欄位。

檔案層級：

- 必須是合法的 JSON（UTF-8，有沒有 BOM 都可以），最上層必須是物件。
- 最上層以 `_` 開頭的鍵視為註解，會被忽略。除此之外只能有 `axes`。
- `_example` 若存在，只能是 `true` 或 `false`；是 `true` 時檔案會被拒絕。
- 重複的鍵會被拒絕；`NaN`、`Infinity`、`-Infinity` 也會被拒絕。

軸：

- `axes` 必須剛好是 `x`、`y`、`z` 三軸。
- 每一軸必須剛好是那七個欄位。少一個欄位、或多出不認得的欄位（包括寫在軸裡面的 `_comment`）
  都算錯誤。

文字欄位（`ip`、`name`、`serial`）：

- 必須是 JSON 字串，任何位置都不可以有空白字元。
- `name` 至少 3 個字元，`serial` 至少 5 個字元。
- 三軸的值必須各不相同（比對時不分大小寫）。
- 任何一軸的 `name` 不可以是另一軸 `name` 的一部分，`serial` 也一樣。否則網路線接到別台 430
  時，身分核對仍然會通過。
- `ip` 除了上述規則之外，不檢查格式。

數值欄位：

- 必須是 JSON 數字。`"0.05"` 這種字串與布林值都會被拒絕。
- 必須是有限的數，而且大於 0。
- `field_limit_t` 不可超過 `coil_constant_t_per_a` × `current_limit_a`。

`vector_sweep_core.py` 載入檔案時另外檢查兩項：

- `axes.z.field_limit_t` 不可低於 1 T 的球上限。
- `ramp_rate_t_per_min` 的最小值不可低於 1e-4 T/min。

通過驗證只代表檔案格式正確、內容前後一致。每次連線磁鐵時與每次掃描之前，程式還會把它和三台
430 實際回報的內容逐項核對：名稱、序號、單位（tesla 與分鐘）、coil constant、電流上限、斜率段
數目、斜率、斜率段上限。有任何一項不符就中止連線，並列出不符的項目。

### 4.5 使用放在別處的設定檔

環境變數 `MAGNET_CONFIG_FILE` 可以指定另一個路徑。它有設定而且不是空白時，程式會改用那個檔案，
不用 `magnet_app/magnet_config.json`。單元測試就是用它載入測試專用的設定，所以測試不會讀到你的
設定檔。

## 5. 環境檢查

執行檢查之前，要先啟用第 3 章建立的 Python 環境：在 Anaconda Prompt 裡先執行
`conda activate qd_meas`；使用 venv 時先執行 `.venv\Scripts\activate`；如果 `setup_env.bat`
顯示過 `conda not found`，就用 `py -3 check_env.py` 取代 `python check_env.py`。否則檢查會用
PATH 上的 `python` 執行，套件會全部顯示 `[FAIL]`。

```
cd /d C:\cryo-lab-monitor\magnet_app
python check_env.py
python check_env.py --tests
```

`check_env.py` 只做本機檢查，不連線任何儀器，也不經由網路送出任何資料。檢查的項目依序是：
介面語言、Python 版本、必要的套件、能否開啟 Tk 視窗、字型、程式模組能否載入、磁鐵設定檔、
`settings.json`、紀錄資料夾能否寫入（資料夾不存在時會建立）、設定的本機來源 IP 是否屬於
這台電腦、有沒有 `openssl`。

選項：

| 選項 | 作用 |
|---|---|
| （無） | 執行上面列出的檢查。 |
| `--tests` | 另外用 `pytest` 執行單元測試（約 30 秒）。 |

沒有其他選項。輸出的語言跟著介面語言（7.3 節）；要指定語言請設定 `MAGNET_APP_LANG=zh` 或
`MAGNET_APP_LANG=en`。

全新安裝、中文介面時的輸出範例（有刪節）：

```
=== 三軸向量磁鐵控制程式：環境檢查（不連任何儀器） ===
[OK] 介面語言: 繁體中文（要換語言：設定環境變數 MAGNET_APP_LANG=zh 或 en，或改 settings.json 的 "language"）
[OK] Python 版本: 3.12.10  (C:\cryo-lab-monitor\magnet_app\.venv\Scripts\python.exe)
[OK] 套件 numpy: 2.5.5
...
[OK] 圖形介面（Tk）可以開啟
[OK] 介面中文字型: Microsoft JhengHei UI
[OK] 圖表中文字型: Microsoft JhengHei
[OK] 載入程式模組
[WARN] 磁鐵設定檔: 只能使用模擬模式，實機連線會被拒絕。
       磁鐵設定檔 C:\cryo-lab-monitor\magnet_app\magnet_config.json 不能使用：找不到這個檔案
       請把 magnet_config.example.json 複製成 C:\cryo-lab-monitor\magnet_app\magnet_config.json，依照你自己的磁鐵規格書 ...
[OK] 設定檔: 還沒有 settings.json（第一次使用：到程式的「設定」分頁填寫後按「儲存設定」）
[OK] 紀錄資料夾可以寫入: C:\cryo-lab-monitor\magnet_app\sweep_data
[WARN] 本機來源 IP: 這台電腦沒有 169.254.5.101 這個位址。接磁鐵交換器的網卡要設成這個 IP，或到程式的「設定」分頁改成這台電腦正確的位址
[OK] Bluefors 主機（這裡不測試連線）: 192.168.0.103:49098；連線請用程式裡的「測試連線」
[OK] openssl（只有測試需要）: C:\Program Files\Git\usr\bin\openssl.exe

沒有 [FAIL]；有 2 項 [WARN]，請看上面的說明。
```

範例裡的兩個位址是程式內建的預設值；請在「設定」分頁換成你自己的（第 7 章）。磁鐵設定檔不能
使用時，同一段原因可能還會以沒有標記的警告訊息，在 `[OK] 載入程式模組` 之前多出現一次。

怎麼看結果：

| 標記 | 意義 | 結束碼 |
|---|---|---|
| `[OK]` | 這一項沒問題。 | |
| `[WARN]` | 程式可以啟動，但有功能受限，或有事情需要留意。 | 沒有 `[FAIL]` 時為 0 |
| `[FAIL]` | 排除之前不能使用程式。 | 1 |

最後一行是總結：`全部 [OK]。`、`沒有 [FAIL]；有 N 項 [WARN]，請看上面的說明。`，或
`有 N 項 [FAIL]：請先排除再使用。`

`[WARN]` 的項目：

| 項目 | 原因 | 處理方式 |
|---|---|---|
| 磁鐵設定檔 | 沒有合法的 `magnet_config.json`。原因印在這一行下面。 | 見第 4 章。只用模擬模式的話不需要處理。 |
| 本機來源 IP | 這台電腦沒有任何一張網路卡使用「本機來源 IP」所設定的位址。 | 把接 430 的那張網路卡設成這個位址，或修改設定（7.2 節）。只用模擬模式的話不需要處理。 |
| 介面中文字型／圖表中文字型 | 使用繁體中文介面，但找不到中文字型。 | 安裝微軟正黑體或 Noto Sans CJK TC 之類的字型，或改用英文介面。不影響控制。 |
| openssl（只有測試需要） | 找不到 `openssl`。 | 只影響測試。安裝 Git for Windows 就會有。 |
| 單元測試 | 加了 `--tests`，但沒有安裝 `pytest`。 | `python -m pip install pytest` |

`[FAIL]` 的項目：

| 項目 | 處理方式 |
|---|---|
| Python 版本 | 安裝 Python 3.9 以上，或改用有該版本的環境。 |
| 套件 … | 在你使用的環境裡執行 `python -m pip install -r requirements.txt`。`tkinter` 見 3.3 節。 |
| 圖形介面（Tk） | 無法開啟 Tk 視窗，例如在沒有顯示器的工作階段裡執行。 |
| 載入程式模組 | 錯誤訊息會指出原因。常見的原因是 `magnet_app` 資料夾沒有複製完整。 |
| 設定檔 | `settings.json` 無法載入。 |
| 紀錄資料夾 | 紀錄資料夾無法建立或寫入。請在「設定」分頁改用別的資料夾。 |
| 單元測試 | 至少有一個測試失敗；這一行上方的 pytest 輸出會指出是哪一個。測試沒有全部通過時不要操作實機。 |

缺少套件時，從「圖形介面」到「Bluefors 主機」的檢查都會略過。請先裝好套件再檢查一次。

## 6. 啟動程式

### 6.1 run_magnet_app.bat

雙擊 `magnet_app\run_magnet_app.bat`。它會：

1. 切換到自己所在的資料夾。
2. 用和 `setup_env.bat` 相同的規則決定 conda 環境名稱：第一個參數，其次 `MAGNET_ENV`，最後是
   `qd_meas`。例如 `run_magnet_app.bat myenv`。
3. 在和 `setup_env.bat` 相同的位置尋找 conda 並啟用環境。啟用失敗時印出一行 `[ERROR]`，提示你
   先執行 `setup_env.bat` 或指定環境名稱，然後停止。它不會建立環境。
4. 找不到 conda 時，印出 `[WARN] conda not found; using py -3`，改用 `py -3`；沒有啟動器時用
   `python`。
5. 執行 `magnet_app.py`。程式因錯誤而結束時，視窗會停住，讓你看到訊息。

### 6.2 從命令提示字元啟動

在 Anaconda Prompt 裡：

```
cd /d C:\cryo-lab-monitor\magnet_app
conda activate qd_meas
python magnet_app.py
```

使用 venv 時，在一般的命令提示字元裡把第二行換成 `.venv\Scripts\activate`。

### 6.3 啟動後的狀態

程式一開始一定是模擬模式（選在「模擬（不碰硬體）」）。在你選「實機（430 + Bluefors）」並按下
連線按鈕之前，不會連線任何儀器。日誌的第一行是：

```
程式啟動。模式預設為「模擬」；切到「實機」再按連線才會碰硬體。Esc = 緊急 PAUSE。
```

要不管已儲存的設定、直接用某一種語言啟動，請先設定 `MAGNET_APP_LANG`，例如先執行
`set MAGNET_APP_LANG=zh` 再執行 `python magnet_app.py`。

## 7. 第一次設定

切到「設定」分頁。設定存在 `magnet_app/settings.json`，這個檔案被 git 忽略。按分頁最下方的「儲存設定」時
與關閉程式時都會寫入。每個欄位的完整說明在[使用手冊](docs/user-manual.zh-TW.md)；這裡只列
第一次使用時要處理的欄位。

### 7.1 Bluefors 溫度 API

| 欄位 | 填什麼 | 預設值 |
|---|---|---|
| 主機 IP | 執行 Bluefors Control Software 的控制電腦的位址，例如 `192.168.1.100`。 | `192.168.0.103` |
| HTTPS 埠 | Control Software 的加密 API 埠。 | `49098` |
| API key | 在控制電腦上為本程式建立的金鑰，例如 `YOUR_API_KEY`。只需要讀取權限。 | 空白 |
| 記住 API key（明文存在 settings.json） | 勾選時，金鑰會以明文寫進 `settings.json`。不勾選時金鑰不會儲存，每次啟動後都要重新輸入。共用電腦、或資料夾會同步到雲端時不要勾選。 | 不勾選 |
| 憑證指紋 SHA-256 | 由「取得指紋」填入，見下方。 | 空白 |

釘選憑證指紋：

1. 確認這台電腦接的是實驗室的內部網路。
2. 填好主機 IP 與 HTTPS 埠，按「取得指紋」。程式會連線控制電腦一次，並顯示它的憑證的
   SHA-256 指紋。
3. 在對話框按「是」把指紋填入欄位，再按「儲存設定」。

之後每次連線都會比對指紋。指紋不符時連線會被拒絕，也不會送出 API key。欄位留空時程式仍然可以
連線，但金鑰是經由未驗證的 TLS 送出，而且每次連線時日誌都會出現警告。之後如果「取得指紋」回報
指紋不符，請先確認 Control Software 的憑證確實換過，再接受新的指紋。

「測試連線」會讀取一次溫度並顯示結果。

### 7.2 AMI 430 連線

| 欄位 | 填什麼 | 預設值 |
|---|---|---|
| 本機來源 IP | 這台電腦接三台 430 的那張網路卡的位址。 | `169.254.5.101` |
| 430 連線埠 | `7180`，或 `7185`（沒有 Hello 訊息；7180 被舊連線佔住時可改用）。 | `7180` |
| 紀錄資料夾 | 掃描資料、連續紀錄與 `magnet_app.log` 的存放位置。相對路徑是相對於 `magnet_app`。建議放在不會被雲端同步的資料夾。 | `sweep_data` |

三台 430 的位址不在這裡填，而是來自 `magnet_config.json`（第 4 章）。

### 7.3 語言

同一個區塊裡的「語言 / Language」選單有 `Auto / 自動`、`繁體中文`、`English` 三個選項。
一選就會存進 `settings.json`，下次啟動程式時生效。

語言依下列順序決定：

1. 環境變數 `MAGNET_APP_LANG`（`zh` 或 `en`），有設定時優先；
2. `settings.json` 的 `"language"`（`zh`、`en` 或 `auto`）；
3. 作業系統的顯示語言：中文就用繁體中文介面，其他一律用英文介面。

`check_env.py` 與 `tools/make_package.py` 也依同樣的規則決定輸出語言。

### 7.4 第一次連接實機之前

先在模擬模式演練，再依照[使用手冊](docs/user-manual.zh-TW.md)裡第一次實機操作的步驟進行。

## 8. 把安裝搬到另一台電腦

最簡單的做法是在新電腦上從 GitHub 重新安裝（第 2、3 章），再把 8.2 節列出的本機檔案複製過去。

新電腦不能上網，或你想把自己對已追蹤檔案的修改一起帶過去時，可以使用打包工具。

### 8.1 tools/make_package.py

在 git clone 下來的專案根目錄執行。`PATH` 上要有 `git`。

```
cd /d C:\cryo-lab-monitor
python tools/make_package.py
python tools/make_package.py --out D:\transfer
```

| 選項 | 作用 |
|---|---|
| （無） | 把 `cryo-lab-monitor_program_YYYYMMDD.zip` 寫到專案根目錄的 `dist\`。`dist/` 已被 git 忽略。 |
| `--out 資料夾` | 改寫到指定的資料夾；資料夾不存在時會建立。 |
| `--with-reference` | 另外產生 `cryo-lab-monitor_reference-docs_YYYYMMDD.zip`，見 8.3 節。 |
| `-h`、`--help` | 顯示用法後結束，不打包。 |

不認得的參數會被拒絕：工具印出「不認得的參數：…」與用法後結束，不建立任何東西。

程式 ZIP 的內容剛好是 git 追蹤的檔案（`git ls-files`），採用它們在工作資料夾裡目前的狀態，
放在最上層的 `cryo-lab-monitor/` 資料夾底下。裡面沒有 `.git` 資料夾，也沒有被忽略或未追蹤的
檔案。所以你新建立但還沒有加入 git 的檔案不會在裡面。每個 ZIP 寫完之後都會重新讀一次並核對
檢查碼。

執行時的輸出（中文介面）：

```
打包 C:\cryo-lab-monitor → D:\transfer
  程式 ZIP 只含 git 追蹤的檔案（不含 .git、未追蹤或被忽略的檔案）
  cryo-lab-monitor_program_20261225.zip: 43 個檔案，原始 0.8 MB，ZIP 0.3 MB，檢查通過
  沒有打包原廠文件（reference/）。需要搬到自己的另一台電腦時加 --with-reference；那個 ZIP 不可公開散布。

下列本機檔案沒有打包（不進版控），換電腦時請自己手動複製到新電腦的同一個位置：
  magnet_app/settings.json（這台電腦上沒有）
  magnet_app/magnet_config.json（存在）
  settings.json 可能含明文 API key；magnet_config.json 是這台設備的磁鐵設定，沒有它新電腦只能用模擬模式。
完成。把 ZIP 複製到新電腦，解壓縮後照 INSTALL.zh-TW.md 操作。
```

檔案數與大小會隨版本不同。

在新電腦上把 ZIP 解壓縮（會得到 `cryo-lab-monitor\`），再從第 3 章繼續。ZIP 裡沒有 `.git`
資料夾，所以那份程式不能用 `git pull` 更新。

### 8.2 要手動複製的本機檔案

這些檔案被 git 忽略，永遠不會被打包。請複製到新電腦上的同一個位置。

| 檔案 | 內容 | 備註 |
|---|---|---|
| `magnet_app/magnet_config.json` | 這套設備的磁鐵設定。 | 沒有它，新電腦只能使用模擬模式。 |
| `magnet_app/settings.json` | 程式設定，包含已釘選的憑證指紋。 | 可能含明文的 API key。不複製的話，要重做第 7 章。 |
| `magnet_app/measure_hook.py` | 你自己寫的量測 hook（如果有）。 | 工具不會列出這個檔案。 |
| 你的紀錄資料夾（預設 `magnet_app/sweep_data/`） | 掃描資料與日誌。 | 想在新電腦上保留舊資料才需要。工具不會列出這個資料夾。 |

`settings.json` 與 `magnet_config.json` 請用你信任的管道傳送，不要附在 issue、電子郵件或公開
貼文裡。

複製完成後，在新電腦上：

1. 執行 `setup_env.bat` 或 `python check_env.py --tests`。
2. 看 `本機來源 IP` 那一行。新電腦接 430 的那張網路卡要設成設定裡的位址，否則就要修改設定。
3. 原本沒有勾選「記住 API key（明文存在 settings.json）」的話，要重新輸入 API key。
4. 連接實機之前，先在模擬模式演練一次。

### 8.3 --with-reference：這個 ZIP 絕對不可以公開

`--with-reference` 是給自己在專案根目錄的 `reference/` 資料夾裡保存原廠文件的人用的。那個
資料夾被 git 忽略，不屬於本專案。加上這個選項時，工具會先印出警告，再把整個資料夾打包成
`cryo-lab-monitor_reference-docs_YYYYMMDD.zip`。兩個 ZIP 解壓縮到同一個位置，會合成同一個
`cryo-lab-monitor\` 資料夾。沒有 `reference/` 資料夾時，工具會說明沒有原廠文件可以打包，只產生
程式 ZIP。

那個 ZIP 裡是有版權的原廠資料，而且可能受保密義務約束。只能自己留存，或在自己的實驗室內部
搬移。不可以公開，不可以上傳到 GitHub（包括 Releases 與 issue 附件），也不可以用公開連結分享。

## 9. 更新

使用 git clone 的話：

```
cd /d C:\cryo-lab-monitor
git pull
cd magnet_app
setup_env.bat
```

`setup_env.bat` 會安裝新增的必要套件，並重新執行檢查與測試。自己管理環境的話，改為執行
`python -m pip install -r requirements.txt` 與 `python check_env.py --tests`。

`git pull` 不會動到 `magnet_config.json`、`settings.json`、`measure_hook.py` 與你的紀錄資料夾，
因為 git 忽略它們。

沒有 git 的話（下載的 ZIP 或打包的 ZIP）：把新版本解壓縮到新的資料夾，把 8.2 節的本機檔案複製
進去，在新資料夾裡執行安裝步驟。新資料夾通過檢查之前，先保留舊的資料夾。

每次更新之後：

1. 確認結果沒有 `[FAIL]`，而且 `磁鐵設定檔` 那一行仍然是 `[OK]`。載入程式會拒絕缺少的欄位與
   不認得的欄位，所以新版本如果改了格式，請拿你的檔案和新的 `magnet_config.example.json` 比對。
2. 切到實機之前，先在模擬模式把你要做的操作完整跑一次。

## 10. 移除

這個程式不會在系統裡安裝任何東西，只會寫入自己的資料夾與你設定的紀錄資料夾。

1. 先留下還需要的東西：紀錄資料夾、`magnet_app/magnet_config.json`、
   `magnet_app/settings.json` 與 `magnet_app/measure_hook.py`。
2. 刪除專案資料夾。`settings.json` 可能含有明文的 API key；請確認備份或你無法掌控的同步資料夾
   裡沒有留下副本。
3. 沒有其他程式使用時，移除 Python 環境：
   - conda：`conda env remove -n qd_meas`（或你自己取的名稱）。這個環境如果在執行
     `setup_env.bat` 之前就已經存在，或有其他程式在使用，請保留。
   - venv：`.venv` 資料夾在專案資料夾裡，會一起被刪除。
   - 沒有用 conda 也沒有用 venv：套件是直接裝在 Python 本身。沒有其他程式需要時，可以用
     `python -m pip uninstall matplotlib numpy requests pillow pytest` 移除。
4. 不再需要那把 API key 的話，請在 Bluefors Control Software 裡把它刪除。
