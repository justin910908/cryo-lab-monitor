"""
bluefors_temp.py — Bluefors Control Software API 溫度讀取、背景監測、溫度連鎖

  BlueforsClient       對 https://<host>:49098/values/... 讀一個節點（和 notebook 裡的
                       read_bluefors_temperature 相同邏輯）。所有例外訊息都會把 API key 遮掉。
  fetch_server_fingerprint
                       取得伺服器 TLS 憑證的 SHA-256 指紋，給「釘選」用。
  SimTemperatureSource 模擬溫度來源（模擬模式用，可從 UI 調整數值來測試連鎖）。
  TempMonitor          背景執行緒，每隔 interval 秒讀一次磁鐵（與其他各層）溫度，
                       保留最新讀值與歷史曲線；掃場迴圈只讀快取，不在迴圈裡打 HTTP。
  TempInterlock        滯後連鎖：T ≥ t_pause → 不安全；之後要 T ≤ t_resume 才恢復。
                       讀不到溫度、資料過舊、狀態無效、NaN/inf → 一律視為不安全（fail-safe）。
  CombinedInterlock    溫度連鎖 + 使用者暫停鍵，給 ramp_vector 的 interlock 參數。

TLS：Control Software 用自簽憑證，一般 CA 驗證（verify=True）會失敗。安全的做法是「釘選指紋」：
  第一次用 fetch_server_fingerprint() 取得憑證的 SHA-256 指紋（確認當下網路可信），之後把它傳給
  BlueforsClient(cert_fingerprint=...)；指紋不符就拒絕連線，API key 不會被送到假冒的伺服器。
  若兩者都沒給（verify=False 且沒有指紋），每次建立連線 urllib3 會發 InsecureRequestWarning，本模組也會 log 一次警告。

依據：Bluefors Remote Access Control API Gen.1 Technical Reference v4.0。
磁鐵溫度計：裝在磁鐵上的 Cernox 溫度計（本程式以 API 節點名稱讀取，預設 mapper.bf.temperatures.tmagnet）。
            磁鐵規格書要求操作磁鐵時這支溫度計的讀值必須低於 4.2 K；本程式預設 4.0 K 暫停、3.8 K 恢復。

單元測試：tests/test_bluefors_temp.py（用 http.server 模擬 Bluefors API 回應，含 TLS 指紋釘選）。
"""
import collections
import hashlib
import logging
import math
import re
import socket
import ssl
import threading
import time
from urllib.parse import quote, quote_plus

import requests
from requests.adapters import HTTPAdapter

from i18n import tr as _, N_

log = logging.getLogger(__name__)

VALID_STATUS = {"SYNCHRONIZED", "CHANGED", "INDEPENDENT", "QUEUED"}
DEFAULT_MAGNET_NODE = "mapper.bf.temperatures.tmagnet"
DEFAULT_MXC_NODE = "mapper.bf.temperatures.tmixing"

STAGE_NODES = {                      # 顯示順序：磁鐵、4K 置頂，其餘在後
    "magnet": (N_("磁鐵"), "mapper.bf.temperatures.tmagnet"),
    "t4k":    (N_("4K 板"), "mapper.bf.temperatures.t4k"),
    "t50k":   (N_("50K 板"), "mapper.bf.temperatures.t50k"),
    "still":  ("Still", "mapper.bf.temperatures.tstill"),
    "mxc":    ("MXC", "mapper.bf.temperatures.tmixing"),
}

T_PAUSE_MAX_K = 4.2      # 磁鐵規格書的要求：操作磁鐵時，磁鐵溫度計的讀值必須低於 4.2 K
T_MAGNET_MIN_K = 1.5     # 合理下限：磁鐵掛在 4K 板，正常運轉時溫度明顯高於此值；讀到更低代表溫度計故障或節點設錯
_KEY_IN_URL = re.compile(r"([?&]key=)[^&\s'\")]*")


def _extract_node(data, node_name):
    if not isinstance(data, dict):
        raise RuntimeError(_("Bluefors data 格式錯誤：{type_name}").format(type_name=type(data).__name__))
    if "content" in data:
        return data
    if node_name in data:
        return data[node_name]
    if len(data) == 1:
        candidate = next(iter(data.values()))
        if isinstance(candidate, dict):
            return candidate
    raise RuntimeError(_("Bluefors 回應中找不到節點：{node_name}").format(node_name=node_name))


# ---------- TLS 憑證指紋釘選 ----------
def normalize_fingerprint(fp):
    """把 SHA-256 指紋整理成 'AA:BB:…' 大寫格式；接受有無冒號、空白、大小寫。格式錯誤 → ValueError。"""
    raw = "".join(str(fp).split()).replace(":", "").lower()
    if len(raw) != 64 or any(c not in "0123456789abcdef" for c in raw):
        raise ValueError(_("憑證指紋必須是 SHA-256（64 個十六進位字元，可用冒號分隔）"))
    return ":".join(raw[i:i + 2].upper() for i in range(0, 64, 2))


def fetch_server_fingerprint(host, port=49098, timeout=5.0):
    """連到 host:port 取得 TLS 憑證，回傳 SHA-256 指紋 'AA:BB:…'。不驗證憑證（就是要拿它來釘選）。
    第一次使用時呼叫（trust on first use）：請在確定網路可信的情況下做，之後指紋不符就代表憑證換了或有人冒充。"""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, int(port)), timeout=timeout) as sock:
        with ctx.wrap_socket(sock, server_hostname=host) as tls:
            der = tls.getpeercert(binary_form=True)
    if not der:
        raise RuntimeError(_("{host}:{port} 沒有送出憑證（不是 TLS 服務？）").format(host=host, port=port))
    return normalize_fingerprint(hashlib.sha256(der).hexdigest())


class _FingerprintAdapter(HTTPAdapter):
    """讓 urllib3 在每次建立 TLS 連線時比對憑證指紋（assert_fingerprint）。
    有指紋時 urllib3 視為已驗證（is_verified=True），不會發 InsecureRequestWarning。"""

    def __init__(self, fingerprint, **kw):
        self.fingerprint = fingerprint
        super().__init__(**kw)

    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
        pool_kwargs["assert_fingerprint"] = self.fingerprint
        return super().init_poolmanager(connections, maxsize, block, **pool_kwargs)

    def proxy_manager_for(self, proxy, **proxy_kwargs):
        proxy_kwargs["assert_fingerprint"] = self.fingerprint
        return super().proxy_manager_for(proxy, **proxy_kwargs)


class BlueforsClient:
    """讀取 Bluefors Control Software API 數值。host 是跑 Control Software 的那台電腦。

    scheme            預設 https（埠 49098）；測試或內網 http 埠可改 "http"。
    verify            requests 的 verify：True（CA 驗證，自簽憑證會失敗）、False、或 CA bundle 路徑。
    cert_fingerprint  伺服器憑證的 SHA-256 指紋；給了就做釘選，不符即拒絕（建議與 verify=False 搭配使用）。
    執行緒安全：requests.Session 不保證多執行緒同時使用，這裡以 lock 序列化（監測執行緒與 UI 的「測試連線」可能同時打）。"""

    def __init__(self, host, port=49098, key="", timeout=(3.0, 5.0), verify=False, scheme="https",
                 cert_fingerprint=None, warn_insecure=True):
        if scheme not in ("http", "https"):
            raise ValueError(_("scheme 必須是 http 或 https，收到 {scheme!r}").format(scheme=scheme))
        self.host, self.port = host, int(port)
        self.scheme = scheme
        self.base = f"{scheme}://{host}:{int(port)}"
        self.key = key or ""
        self.timeout = timeout
        self.verify = verify
        self.cert_fingerprint = normalize_fingerprint(cert_fingerprint) if cert_fingerprint else None
        self._session = requests.Session()
        self._lock = threading.Lock()
        if scheme == "https":
            if self.cert_fingerprint:
                self._session.mount("https://", _FingerprintAdapter(self.cert_fingerprint))
            elif verify is False and warn_insecure:
                log.warning(_("BlueforsClient %s：未驗證伺服器憑證（verify=False 且沒有 cert_fingerprint）。"
                              "API key 可能被網路上的冒充者取得；建議用 fetch_server_fingerprint() 取得指紋後釘選。"),
                            self.base)

    def __repr__(self):
        pin = "pinned" if self.cert_fingerprint else f"verify={self.verify!r}"
        return f"<BlueforsClient {self.base} key={'set' if self.key else 'none'} {pin}>"

    def close(self):
        self._session.close()

    # ---------- 內部 ----------
    def _redact(self, text):
        """把 API key 從錯誤訊息中遮掉：requests 的例外訊息會帶完整 URL。
        除了原文與兩種 URL 編碼（%20 與 +），URL 裡整個 key= 的值也一律換成 ***。"""
        text = _KEY_IN_URL.sub(r"\1***", text)
        if not self.key:
            return text
        for secret in {self.key, quote(self.key, safe=""), quote_plus(self.key, safe="")}:
            text = text.replace(secret, "***")
        return text

    def _get(self, path, **params):
        """GET base+path，回傳 JSON dict。連線/逾時/憑證問題 → ConnectionError；403 → PermissionError；
        其他非 2xx → RuntimeError。"""
        params = {"key": self.key, **params}
        try:
            with self._lock:
                r = self._session.get(f"{self.base}{path}", params=params, verify=self.verify, timeout=self.timeout)
        # 一律 `from None`：原始的 requests 例外訊息含完整 URL（?key=…），留在 __cause__ 會被 traceback 印出來
        except requests.exceptions.SSLError as ex:
            detail = self._redact(str(ex))
            if "fingerprint" in detail.lower():
                raise ConnectionError(_("Bluefors API 伺服器憑證指紋不符（{base}）：可能是憑證已更換，"
                                        "或有人冒充伺服器。請用 fetch_server_fingerprint() 重新確認後再更新設定。"
                                        "\n{detail}").format(base=self.base, detail=detail)) from None
            raise ConnectionError(_("Bluefors API TLS 驗證失敗（{base}）：{detail}").format(
                base=self.base, detail=detail)) from None
        except requests.RequestException as ex:
            raise ConnectionError(_("Bluefors API 連線失敗（{base}）：{error}").format(
                base=self.base, error=f"{type(ex).__name__}: {self._redact(str(ex))}")) from None
        if r.status_code == 403:
            try:
                err = r.json().get("error", {}) or {}
            except ValueError:
                err = {}
            raise PermissionError(_("Bluefors 拒絕存取（API key 無效或沒有 values 讀取權限）：{code} {name}").format(
                code=err.get('code', 403), name=err.get('name', r.reason)))
        if not r.ok:
            raise RuntimeError(_("Bluefors API HTTP {status_code} {reason}（{path}）").format(
                status_code=r.status_code, reason=r.reason, path=path))
        try:
            return r.json()
        except ValueError:
            raise RuntimeError(_("Bluefors API 回應不是 JSON（{path}）").format(path=path)) from None

    # ---------- 公開介面 ----------
    def read(self, node_name):
        """回傳 dict：temperature_k / timestamp_s / sample_age_s / status / outdated / valid。
        值為空、不是有限數、或沒有 latest_valid_value 時 raise。"""
        path = "/values/" + node_name.replace(".", "/") + "/"
        body = self._get(path, fields="name;type;content")
        node = _extract_node(body.get("data"), node_name)
        content = node.get("content") or {}
        sample = content.get("latest_valid_value")
        if not isinstance(sample, dict):
            lv = content.get("latest_value") or {}
            raise RuntimeError(_("{node_name} 目前沒有有效讀值（latest_value status={status}）").format(
                node_name=node_name, status=lv.get('status')))
        raw, date_ms = sample.get("value"), sample.get("date")
        if raw in ("", None) or date_ms is None:
            raise RuntimeError(_("{node_name} 值或時間戳為空：{detail}").format(
                node_name=node_name, detail=sample.get('exception', '')))
        try:
            temp = float(raw)
            ts = float(date_ms) / 1000.0
        except (TypeError, ValueError):
            raise RuntimeError(_("{node_name} 值或時間戳不是數字：value={raw!r} date={date_ms!r}").format(
                node_name=node_name, raw=raw, date_ms=date_ms)) from None
        if not math.isfinite(temp):
            raise RuntimeError(_("{node_name} 溫度不是有限數：{raw!r}").format(
                node_name=node_name, raw=raw))     # NaN/inf 會讓比較全部為 False，連鎖會失效
        if not math.isfinite(ts):
            raise RuntimeError(_("{node_name} 時間戳不是有限數：{date_ms!r}").format(node_name=node_name, date_ms=date_ms))
        status, outdated = sample.get("status"), bool(sample.get("outdated"))
        raw_age = time.time() - ts           # 負值 = Bluefors 電腦的時鐘比本機快
        return {
            "node": node_name,
            "temperature_k": temp,
            "timestamp_s": ts,
            "sample_age_s": max(0.0, raw_age),
            "sample_age_raw_s": raw_age,
            "status": status,
            "outdated": outdated,
            "valid": status in VALID_STATUS and not outdated,
        }

    def ping(self):
        """連線與授權測試：讀 /values/mapper/bf/temperatures/ 的淺層資料，成功回 True。"""
        self._get("/values/mapper/bf/temperatures/", recursion=1, style="flat", fields="name")
        return True


class SimTemperatureSource:
    """模擬溫度來源。value 可由 UI 隨時改動，用來測試連鎖是否會 PAUSE/恢復。"""

    def __init__(self, magnet_k=3.50, mxc_k=0.0185):
        self.magnet_k = float(magnet_k)
        self.mxc_k = float(mxc_k)
        self.stages = {"t4k": 3.62, "t50k": 44.0, "tstill": 0.92}
        self.fail = False               # True → 模擬 API 斷線
        self._lock = threading.Lock()

    def set(self, magnet_k=None, fail=None, mxc_k=None):
        with self._lock:
            if magnet_k is not None:
                self.magnet_k = float(magnet_k)
            if mxc_k is not None:
                self.mxc_k = float(mxc_k)
            if fail is not None:
                self.fail = bool(fail)

    def read(self, node_name):
        with self._lock:
            if self.fail:
                raise ConnectionError(_("模擬：Bluefors API 斷線"))
            if "mixing" in node_name:
                val = self.mxc_k
            elif "tmagnet" in node_name:
                val = self.magnet_k
            else:
                val = next((v for k, v in self.stages.items() if k in node_name), self.magnet_k)
        now = time.time()
        return {"node": node_name, "temperature_k": val, "timestamp_s": now, "sample_age_s": 0.0,
                "status": "SYNCHRONIZED", "outdated": False, "valid": True}

    def ping(self):
        return True

    def close(self):
        pass


class TempMonitor(threading.Thread):
    """背景輪詢各層溫度。每個週期先讀磁鐵（連鎖用），再讀其他層。
    latest = 磁鐵最近一次成功讀值；values[key] = 各層最近一次成功讀值；errors[key] = 最近失敗原因。
    history[key]: deque of (wall_time, T)。on_update(snapshot) 在監測執行緒裡被呼叫。"""

    def __init__(self, source, nodes=None, interval_s=2.0, history_len=7200, on_update=None,
                 magnet_node=None, mxc_node=None):
        super().__init__(daemon=True, name="TempMonitor")
        if not interval_s > 0:
            raise ValueError(_("interval_s 必須 > 0，收到 {interval_s}").format(interval_s=interval_s))
        self.source = source
        self.nodes = dict(nodes) if nodes else {k: v[1] for k, v in STAGE_NODES.items()}
        if magnet_node:                      # 舊介面相容
            self.nodes["magnet"] = magnet_node
        if mxc_node:
            self.nodes["mxc"] = mxc_node
        if "magnet" not in self.nodes:
            raise ValueError(_("nodes 必須包含 'magnet'（連鎖用的磁鐵溫度節點）"))
        self.interval_s = float(interval_s)
        self.on_update = on_update
        self._stop_evt = threading.Event()   # 不能叫 _stop：會覆蓋 threading.Thread._stop()，join() 會壞掉
        self._first_cycle = threading.Event()
        self._lock = threading.Lock()
        self.values = {k: None for k in self.nodes}
        self.errors = {k: None for k in self.nodes}
        self.history = {k: collections.deque(maxlen=history_len) for k in self.nodes}
        self.last_ok_wall = 0.0          # 磁鐵溫度最近一次成功讀取的電腦時間（顯示用）
        self.last_attempt_wall = 0.0
        self.last_ok_mono = None         # 同上，但用 time.monotonic()：連鎖判斷用，不受電腦時鐘調整影響
        self.last_attempt_mono = None
        self.n_ok = 0
        self.n_fail = 0

    @property
    def latest(self):
        with self._lock:
            return self.values.get("magnet")

    @property
    def error(self):
        with self._lock:
            return self.errors.get("magnet")

    def run(self):
        order = ["magnet"] + [k for k in self.nodes if k != "magnet"]
        try:
            while not self._stop_evt.is_set():
                t0 = time.monotonic()
                with self._lock:
                    self.last_attempt_wall = time.time()
                    self.last_attempt_mono = t0
                for key in order:
                    if self._stop_evt.is_set():
                        break
                    self._read_one(key)
                self._first_cycle.set()
                if self.on_update is not None:
                    try:
                        self.on_update(self.snapshot())
                    except Exception:
                        log.exception(_("TempMonitor on_update 回呼發生例外"))
                self._stop_evt.wait(max(0.2, self.interval_s - (time.monotonic() - t0)))
        finally:
            self._first_cycle.set()      # 即使執行緒異常結束，wait_first() 也不會卡住

    def _read_one(self, key):
        node = self.nodes[key]
        try:
            d = self.source.read(node)
            if not math.isfinite(float(d["temperature_k"])):
                raise ValueError(_("溫度不是有限數：{value!r}").format(value=d['temperature_k']))
        except Exception as ex:
            msg = f"{type(ex).__name__}: {ex}"
            with self._lock:
                was_ok = self.errors[key] is None
                self.errors[key] = msg
                if key == "magnet":
                    self.n_fail += 1
            if was_ok:
                log.warning(_("溫度讀取失敗 %s (%s): %s"), key, node, msg)
            return
        d = dict(d)
        now_m = time.monotonic()
        with self._lock:
            was_failing = self.errors[key] is not None
            prev = self.values.get(key)
            # 時間戳沒變的樣本保留第一次看到的時間：「多久沒更新」用本機 monotonic 算，不受兩台電腦時差影響
            if prev is not None and prev.get("timestamp_s") == d.get("timestamp_s") and "first_seen_mono" in prev:
                d["first_seen_mono"] = prev["first_seen_mono"]
            else:
                d["first_seen_mono"] = now_m
            self.values[key] = d
            self.errors[key] = None
            self.history[key].append((time.time(), d["temperature_k"]))
            if key == "magnet":
                self.last_ok_wall = time.time()
                self.last_ok_mono = now_m
                self.n_ok += 1
        if was_failing:
            log.info(_("溫度讀取恢復 %s (%s): %.4f K"), key, node, d["temperature_k"])

    def wait_first(self, timeout=None):
        """等第一個完整週期結束（不論成功或失敗）。回傳是否在 timeout 內完成。"""
        return self._first_cycle.wait(timeout)

    def snapshot(self):
        with self._lock:
            return {
                "latest": dict(self.values["magnet"]) if self.values.get("magnet") else None,
                "mxc_latest": dict(self.values["mxc"]) if self.values.get("mxc") else None,
                "values": {k: (dict(v) if v else None) for k, v in self.values.items()},
                "errors": dict(self.errors),
                "error": self.errors.get("magnet"),
                "last_ok_wall": self.last_ok_wall,
                "last_attempt_wall": self.last_attempt_wall,
                "last_ok_mono": self.last_ok_mono,
                "last_attempt_mono": self.last_attempt_mono,
                "n_ok": self.n_ok,
                "n_fail": self.n_fail,
            }

    def history_copy(self, key="magnet"):
        with self._lock:
            return list(self.history.get(key, []))

    def stop(self, join=False, timeout=None):
        """要求停止。join=True 時等執行緒結束（最多 timeout 秒；None = 等到結束）。"""
        self._stop_evt.set()
        if join and self.is_alive() and threading.current_thread() is not self:
            self.join(timeout)


def check_thresholds(t_pause, t_resume, t_min=T_MAGNET_MIN_K):
    """溫度門檻檢查：有限數、t_min < t_resume < t_pause ≤ T_PAUSE_MAX_K。不合法 → ValueError（訊息給使用者看）。"""
    t_pause, t_resume, t_min = float(t_pause), float(t_resume), float(t_min)
    if not all(math.isfinite(v) and v > 0 for v in (t_pause, t_resume, t_min)):
        raise ValueError(_("門檻必須是 > 0 K 的有限數：暫停 {t_pause}、恢復 {t_resume}、下限 {t_min}").format(
            t_pause=t_pause, t_resume=t_resume, t_min=t_min))
    if t_pause > T_PAUSE_MAX_K:
        raise ValueError(_("暫停門檻 {t_pause:g} K 不得高於 {t_max:g} K（磁鐵規格：溫度計 < 4.2 K 才能操作磁鐵）").format(
            t_pause=t_pause, t_max=T_PAUSE_MAX_K))
    if t_resume >= t_pause:
        raise ValueError(_("恢復門檻 {t_resume:g} K 必須低於暫停門檻 {t_pause:g} K（需要滯後）").format(
            t_resume=t_resume, t_pause=t_pause))
    if t_resume <= t_min:
        raise ValueError(_("恢復門檻 {t_resume:g} K 必須高於合理下限 {t_min:g} K").format(t_resume=t_resume, t_min=t_min))
    return t_pause, t_resume


_check_thresholds = check_thresholds     # 舊名稱


class TempInterlock:
    """從 TempMonitor 的快取判斷是否允許 ramp（不打 HTTP，可在 0.5 s 迴圈裡呼叫）。

    不安全的情況（任一成立）：
      - 從未讀到溫度，或最近一次成功讀值距今超過 max_read_gap_s（API 斷線；用 monotonic 時鐘量）
      - API 回報的資料本身過舊（sample_age_s + 讀取間隔 > max_sample_age_s）或 valid=False
      - 樣本時間戳超過 max_sample_age_s 沒有變（本機 monotonic 量，不受兩台電腦時差影響）
      - Bluefors 電腦的時鐘比本機快超過 max_sample_age_s（無法判斷資料新舊）
      - 溫度不是有限數（NaN/inf 會讓所有比較為 False，必須明確擋下）
      - T < t_min（不合理：溫度計故障或節點設成其他層）
      - T ≥ t_pause（之後要 T ≤ t_resume 才解除，滯後）；t_pause 不得高於 T_PAUSE_MAX_K（4.2 K）
    屬性 last（最近溫度）、reason（不安全原因）、tripped（溫度是否處於觸發狀態）供 UI 顯示。
    evaluate() 可能同時被掃場執行緒與 UI 的守護執行緒呼叫，內部以 lock 保護滯後狀態。"""

    def __init__(self, monitor, t_pause=4.0, t_resume=3.8, max_sample_age_s=60.0, max_read_gap_s=30.0,
                 t_min=T_MAGNET_MIN_K):
        self.monitor = monitor
        self.t_min = float(t_min)
        self.t_pause, self.t_resume = check_thresholds(t_pause, t_resume, self.t_min)
        self.max_sample_age_s = float(max_sample_age_s)
        self.max_read_gap_s = float(max_read_gap_s)
        if not all(math.isfinite(v) and v > 0 for v in (self.max_sample_age_s, self.max_read_gap_s)):
            raise ValueError(_("max_sample_age_s 與 max_read_gap_s 必須是 > 0 的有限數"))
        self._lock = threading.Lock()
        self.tripped = False
        self.last = None
        self.reason = ""

    def set_thresholds(self, t_pause, t_resume):
        t_pause, t_resume = check_thresholds(t_pause, t_resume, self.t_min)
        with self._lock:
            self.t_pause, self.t_resume = t_pause, t_resume

    def set_max_sample_age(self, seconds):
        v = float(seconds)
        if not (math.isfinite(v) and v > 0):
            raise ValueError(_("資料逾時必須是 > 0 的有限數，收到 {seconds!r}").format(seconds=seconds))
        with self._lock:
            self.max_sample_age_s = v

    def evaluate(self):
        snap = self.monitor.snapshot()
        d = snap["latest"]
        now_m = time.monotonic()
        with self._lock:
            if d is None:
                self.last = None
                self.reason = _("尚未讀到溫度（{detail}）").format(detail=snap['error'] or _("等待第一筆資料"))
                return False
            try:
                self.last = float(d["temperature_k"])
            except (TypeError, ValueError, KeyError):
                self.last = None
            if self.last is None or not math.isfinite(self.last):
                self.reason = _("溫度值無效（{value!r}）").format(value=d.get('temperature_k'))
                return False
            last_ok_m = snap.get("last_ok_mono")
            gap = (now_m - last_ok_m) if last_ok_m is not None else (time.time() - snap["last_ok_wall"])
            if gap < 0:
                self.reason = _("本機時鐘倒退，無法判斷溫度讀取間隔")
                return False
            if gap > self.max_read_gap_s:
                self.reason = _("溫度讀取中斷 {gap:.0f} s（{error}）").format(gap=gap, error=snap['error'])
                return False
            if not d["valid"]:
                self.reason = _("溫度資料狀態無效（{status}）").format(status=d['status'])
                return False
            age = d["sample_age_s"] + gap
            if age > self.max_sample_age_s:
                self.reason = _("溫度資料過舊 {age:.0f} s（兩台電腦時間不同步？）").format(age=age)
                return False
            seen = d.get("first_seen_mono")
            if seen is not None and now_m - seen > self.max_sample_age_s:
                self.reason = _("溫度資料 {age:.0f} s 沒有更新（時間戳不變）").format(age=now_m - seen)
                return False
            raw = d.get("sample_age_raw_s")
            if raw is not None and raw < -self.max_sample_age_s:
                self.reason = _("Bluefors 電腦時鐘比本機快 {ahead:.0f} s，無法判斷資料新舊"
                                "（請同步兩台電腦時間）").format(ahead=-raw)
                return False
            if self.last < self.t_min:
                self.reason = _("磁鐵溫度 {t:.3f} K 低於合理下限 {t_min:g} K"
                                "（溫度計故障，或磁鐵節點設成其他層？）").format(t=self.last, t_min=self.t_min)
                return False
            if self.tripped and self.last <= self.t_resume:
                self.tripped = False
            elif not self.tripped and self.last >= self.t_pause:
                self.tripped = True
            if self.tripped:
                self.reason = _("磁鐵溫度 {t:.3f} K 高於 {t_pause:.2f} K"
                                "（需降至 {t_resume:.2f} K 以下）").format(
                    t=self.last, t_pause=self.t_pause, t_resume=self.t_resume)
                return False
            self.reason = ""
            return True

    def __call__(self):
        return self.evaluate()


class CombinedInterlock:
    """溫度連鎖 + 使用者暫停鍵，給 ramp_vector 的 interlock 參數。

    temp_interlock 可以是 TempInterlock，或是「回傳目前 TempInterlock 的函式」（每次呼叫重新取得，
    這樣溫度監測在操作中被中斷再重連時，進行中的操作會接到新的連鎖）。
    沒有溫度連鎖（None）一律視為不安全——絕不在沒有溫度資料的情況下 ramp。"""

    def __init__(self, temp_interlock, pause_event):
        self._temp = temp_interlock
        self.pause_event = pause_event
        self.last = None
        self.reason = ""

    @property
    def temp(self):
        """目前的 TempInterlock（或 None）。TempInterlock 本身也是 callable（__call__ = evaluate），
        所以不能用 callable() 判斷是不是 getter，要看有沒有 evaluate。"""
        t = self._temp
        if t is None or hasattr(t, "evaluate"):
            return t
        return t() if callable(t) else t

    @property
    def tripped(self):
        t = self.temp
        return t.tripped if t is not None else True

    def __call__(self):
        t = self.temp
        if t is None:
            self.reason = _("沒有溫度連鎖（溫度監測未連線或已中斷）")
            return False
        t_ok = t.evaluate()
        self.last = t.last
        user_ok = not self.pause_event.is_set()
        if not t_ok:
            self.reason = t.reason
        elif not user_ok:
            self.reason = _("使用者暫停")
        else:
            self.reason = ""
        return t_ok and user_ok
