"""Bluefors 溫度模組測試：假的 Bluefors API（http.server，含 HTTPS 指紋釘選）、背景監測、滯後連鎖。"""
import hashlib
import json
import logging
import os
import shutil
import socket
import ssl
import subprocess
import threading
import time
import traceback
import warnings
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
import urllib3

from bluefors_temp import (BlueforsClient, CombinedInterlock, SimTemperatureSource, STAGE_NODES, TempInterlock,
                           TempMonitor, fetch_server_fingerprint, normalize_fingerprint)

KEY = "s3cret-KEY/with=special&chars"


class FakeBluefors:
    """模擬 Control Software 的 /values/ API（Gen.1 回應格式）。mode 可切換各種異常。certfile 給了就走 HTTPS。"""

    def __init__(self, key=KEY, certfile=None, keyfile=None):
        self.key = key
        self.values = {node: t for node, t in [
            ("mapper.bf.temperatures.tmagnet", 3.5), ("mapper.bf.temperatures.t4k", 3.62),
            ("mapper.bf.temperatures.t50k", 44.0), ("mapper.bf.temperatures.tstill", 0.92),
            ("mapper.bf.temperatures.tmixing", 0.0185)]}
        self.mode = "ok"            # ok | no_valid | empty_value | outdated | not_json | error500 | nan | inf | text
        self.date_offset_ms = 0     # 讓回傳的時間戳變舊
        self.requests = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        # 用戶端故意中斷的連線（例如指紋不符時在握手後就斷線）是預期中的，不要把伺服器端的例外印到畫面上
        self.server.handle_error = lambda request, client_address: None
        if certfile:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certfile, keyfile)
            self.server.socket = ctx.wrap_socket(self.server.socket, server_side=True)
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05},
                                        daemon=True, name="FakeBluefors")

    def _handler(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body):
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                u = urlparse(self.path)
                q = parse_qs(u.query)
                fake.requests.append(self.path)
                if q.get("key", [""])[0] != fake.key:
                    return self._send(403, {"error": {"code": 403, "name": "Forbidden"}})
                if fake.mode == "error500":
                    return self._send(500, {"error": {"code": 500, "name": "Internal"}})
                if fake.mode == "not_json":
                    return self._send(200, b"<html>oops</html>")
                parts = u.path.strip("/").split("/")
                if parts[:1] != ["values"]:
                    return self._send(404, {"error": {"code": 404, "name": "Not found"}})
                node = ".".join(parts[1:])
                if node == "mapper.bf.temperatures":
                    return self._send(200, {"data": {n: {"name": n.split(".")[-1]} for n in fake.values}})
                if node not in fake.values:
                    return self._send(404, {"error": {"code": 404, "name": "Not found"}})
                now_ms = int(time.time() * 1000) - fake.date_offset_ms
                value = {"nan": "nan", "inf": "-inf", "text": "n/a"}.get(fake.mode, f"{fake.values[node]}")
                sample = {"value": value, "date": now_ms, "status": "SYNCHRONIZED", "outdated": fake.mode == "outdated"}
                content = {"latest_value": dict(sample)}
                if fake.mode == "no_valid":
                    content["latest_value"]["status"] = "INVALID"
                elif fake.mode == "empty_value":
                    content["latest_valid_value"] = {"value": "", "date": now_ms, "status": "INVALID",
                                                     "exception": "sensor open"}
                else:
                    content["latest_valid_value"] = sample
                self._send(200, {"data": {node: {"name": node.split(".")[-1], "type": "mapper", "content": content}}})
        return H

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        return False


@pytest.fixture
def bf():
    with FakeBluefors() as f:
        yield f


def client(bf, key=KEY, **kw):
    kw.setdefault("timeout", 2.0)
    kw.setdefault("scheme", "http")
    return BlueforsClient("127.0.0.1", bf.port, key, **kw)


def wait_until(pred, timeout=3.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


# ---------- BlueforsClient（HTTP） ----------
def test_read_ok(bf):
    d = client(bf).read("mapper.bf.temperatures.tmagnet")
    assert d["node"] == "mapper.bf.temperatures.tmagnet"
    assert d["temperature_k"] == pytest.approx(3.5)
    assert d["status"] == "SYNCHRONIZED" and d["outdated"] is False and d["valid"] is True
    assert 0 <= d["sample_age_s"] < 2
    assert abs(d["timestamp_s"] - time.time()) < 2
    assert bf.requests[-1].startswith("/values/mapper/bf/temperatures/tmagnet/?")
    assert "fields=name%3Btype%3Bcontent" in bf.requests[-1]


def test_ping(bf):
    assert client(bf).ping() is True


def test_wrong_key_is_permission_error_and_key_not_leaked(bf):
    c = client(bf, key="wrong-key-123")
    with pytest.raises(PermissionError, match="拒絕存取") as ei:
        c.read("mapper.bf.temperatures.tmagnet")
    assert "wrong-key-123" not in str(ei.value)
    with pytest.raises(PermissionError):
        c.ping()


@pytest.mark.parametrize("key", [KEY, "s3cret KEY/with space+plus"])
def test_connection_refused_is_connection_error_and_key_not_leaked(key):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()                                           # 這個埠現在沒人聽
    c = BlueforsClient("127.0.0.1", port, key, scheme="http", timeout=1.0)
    with pytest.raises(ConnectionError, match="連線失敗") as ei:
        c.read("mapper.bf.temperatures.tmagnet")
    msg = str(ei.value)
    assert "s3cret" not in msg and "***" in msg
    # 完整 traceback（notebook、logging.exception 會印的）也不能帶出 key：原始 requests 例外不留在 __cause__
    err = ei.value
    tb = "".join(traceback.format_exception(type(err), err, err.__traceback__))   # 三參數寫法：Python 3.9 也能用
    assert "s3cret" not in tb
    assert ei.value.__cause__ is None and ei.value.__suppress_context__


def test_unknown_node_is_runtime_error(bf):
    with pytest.raises(RuntimeError, match="404"):
        client(bf).read("mapper.bf.temperatures.nothere")


def test_no_valid_value(bf):
    bf.mode = "no_valid"
    with pytest.raises(RuntimeError, match="沒有有效讀值"):
        client(bf).read("mapper.bf.temperatures.tmagnet")


def test_empty_value(bf):
    bf.mode = "empty_value"
    with pytest.raises(RuntimeError, match="sensor open"):
        client(bf).read("mapper.bf.temperatures.tmagnet")


@pytest.mark.parametrize("mode,match", [("nan", "有限數"), ("inf", "有限數"), ("text", "不是數字")])
def test_non_finite_or_non_numeric_value_is_rejected(bf, mode, match):
    bf.mode = mode
    with pytest.raises(RuntimeError, match=match):
        client(bf).read("mapper.bf.temperatures.tmagnet")


def test_outdated_flag_makes_invalid(bf):
    bf.mode = "outdated"
    d = client(bf).read("mapper.bf.temperatures.tmagnet")
    assert d["outdated"] is True and d["valid"] is False


def test_old_timestamp_reflected_in_age(bf):
    bf.date_offset_ms = 120_000
    d = client(bf).read("mapper.bf.temperatures.tmagnet")
    assert 118 < d["sample_age_s"] < 125


def test_server_error_and_not_json(bf):
    bf.mode = "error500"
    with pytest.raises(RuntimeError, match="500"):
        client(bf).read("mapper.bf.temperatures.tmagnet")
    bf.mode = "not_json"
    with pytest.raises(RuntimeError, match="不是 JSON"):
        client(bf).read("mapper.bf.temperatures.tmagnet")


def test_scheme_validation():
    with pytest.raises(ValueError):
        BlueforsClient("h", 1, "k", scheme="ftp")
    assert BlueforsClient("h", 49098, "k", cert_fingerprint="ab" * 32).base == "https://h:49098"


# ---------- TLS：憑證指紋釘選 ----------
def test_normalize_fingerprint():
    hex64 = "0123456789abcdef" * 4
    canon = normalize_fingerprint(hex64)
    assert canon == ":".join(hex64[i:i + 2].upper() for i in range(0, 64, 2))
    assert normalize_fingerprint(canon.lower()) == canon
    assert normalize_fingerprint(" " + canon.replace(":", " ") + " ") == canon
    for bad in ("", "abcd", "zz" * 32, "ab" * 20, "ab" * 33):
        with pytest.raises(ValueError):
            normalize_fingerprint(bad)


def _find_openssl():
    for cand in (shutil.which("openssl"), r"C:\Program Files\Git\mingw64\bin\openssl.exe",
                 r"C:\Program Files\Git\usr\bin\openssl.exe", "/usr/bin/openssl"):
        if cand and os.path.exists(cand):
            return cand
    return None


@pytest.fixture(scope="module")
def tls_cert(tmp_path_factory):
    """用 openssl 產生 127.0.0.1 的自簽憑證；沒有 openssl 就跳過 TLS 測試。回傳 (certfile, keyfile, sha256 指紋)。"""
    exe = _find_openssl()
    if exe is None:
        pytest.skip("找不到 openssl，略過 TLS 指紋測試")
    d = tmp_path_factory.mktemp("tls")
    cert, key = str(d / "cert.pem"), str(d / "key.pem")
    subprocess.run([exe, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert,
                    "-days", "2", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"],
                   check=True, capture_output=True)
    with open(cert, encoding="ascii") as f:
        der = ssl.PEM_cert_to_DER_cert(f.read())
    return cert, key, normalize_fingerprint(hashlib.sha256(der).hexdigest())


@pytest.fixture
def bfs(tls_cert):
    cert, key, _fp = tls_cert
    with FakeBluefors(certfile=cert, keyfile=key) as f:
        yield f


def test_fetch_server_fingerprint(bfs, tls_cert):
    assert fetch_server_fingerprint("127.0.0.1", bfs.port, timeout=2.0) == tls_cert[2]


def test_pinned_fingerprint_reads_without_insecure_warning(bfs, tls_cert, caplog):
    with warnings.catch_warnings(record=True) as w, caplog.at_level(logging.WARNING, logger="bluefors_temp"):
        warnings.simplefilter("always")
        c = client(bfs, scheme="https", verify=False, cert_fingerprint=tls_cert[2].lower().replace(":", ""))
        assert c.read("mapper.bf.temperatures.tmagnet")["temperature_k"] == pytest.approx(3.5)
        assert c.ping() is True
    assert not [x for x in w if issubclass(x.category, urllib3.exceptions.InsecureRequestWarning)]
    assert "未驗證" not in caplog.text


def test_wrong_fingerprint_is_rejected_before_key_is_sent(bfs):
    wrong = "00" * 32
    c = client(bfs, scheme="https", verify=False, cert_fingerprint=wrong)
    n_before = len(bfs.requests)
    with pytest.raises(ConnectionError, match="指紋不符") as ei:
        c.read("mapper.bf.temperatures.tmagnet")
    assert KEY not in str(ei.value) and "s3cret" not in str(ei.value)
    assert len(bfs.requests) == n_before            # 伺服器沒有收到任何帶 key 的請求


def test_unpinned_insecure_client_warns(bfs, caplog):
    with warnings.catch_warnings(record=True) as w, caplog.at_level(logging.WARNING, logger="bluefors_temp"):
        warnings.simplefilter("always")
        c = client(bfs, scheme="https", verify=False)
        assert c.read("mapper.bf.temperatures.tmagnet")["temperature_k"] == pytest.approx(3.5)
    assert "未驗證伺服器憑證" in caplog.text
    assert [x for x in w if issubclass(x.category, urllib3.exceptions.InsecureRequestWarning)]


def test_verify_with_ca_bundle_path(bfs, tls_cert):
    c = client(bfs, scheme="https", verify=tls_cert[0])
    assert c.read("mapper.bf.temperatures.tmagnet")["temperature_k"] == pytest.approx(3.5)
    strict = client(bfs, scheme="https", verify=True)                 # 系統 CA 不認得自簽憑證
    with pytest.raises(ConnectionError, match="TLS"):
        strict.read("mapper.bf.temperatures.tmagnet")


# ---------- TempMonitor ----------
def test_monitor_with_sim_source_reads_all_stages_and_recovers():
    src = SimTemperatureSource(magnet_k=3.4)
    updates = []
    mon = TempMonitor(src, interval_s=0.05, on_update=updates.append)
    mon.start()
    try:
        assert mon.wait_first(3.0)
        snap = mon.snapshot()
        assert set(snap["values"]) == set(STAGE_NODES)
        assert snap["latest"]["temperature_k"] == pytest.approx(3.4)
        assert snap["mxc_latest"]["temperature_k"] == pytest.approx(0.0185)
        assert snap["n_ok"] >= 1 and snap["error"] is None
        assert mon.latest["temperature_k"] == pytest.approx(3.4)
        assert len(mon.history_copy("magnet")) >= 1
        assert updates and "latest" in updates[0]

        src.set(fail=True)
        assert wait_until(lambda: mon.snapshot()["error"] is not None)
        assert "斷線" in mon.snapshot()["error"]
        last_ok = mon.snapshot()["last_ok_wall"]
        assert mon.snapshot()["latest"]["temperature_k"] == pytest.approx(3.4)   # 保留最後成功值

        src.set(fail=False, magnet_k=3.9)
        assert wait_until(lambda: mon.snapshot()["error"] is None and mon.snapshot()["last_ok_wall"] > last_ok)
        assert mon.snapshot()["latest"]["temperature_k"] == pytest.approx(3.9)

        src.set(magnet_k=float("nan"))                                      # 來源給 NaN → 當成讀取失敗
        assert wait_until(lambda: mon.snapshot()["error"] is not None and "有限數" in mon.snapshot()["error"])
        assert mon.snapshot()["latest"]["temperature_k"] == pytest.approx(3.9)
    finally:
        mon.stop(join=True, timeout=3.0)
    assert not mon.is_alive()


def test_monitor_against_fake_api(bf):
    mon = TempMonitor(client(bf), interval_s=0.05)
    mon.start()
    try:
        assert mon.wait_first(5.0)
        snap = mon.snapshot()
        assert snap["errors"] == {k: None for k in STAGE_NODES}
        assert snap["values"]["t4k"]["temperature_k"] == pytest.approx(3.62)
        assert snap["values"]["mxc"]["temperature_k"] == pytest.approx(0.0185)
    finally:
        mon.stop(join=True, timeout=3.0)


def test_monitor_tracks_how_long_a_timestamp_has_been_unchanged():
    class FrozenSource(SimTemperatureSource):
        def read(self, node_name):
            d = super().read(node_name)
            d["timestamp_s"] = 1_700_000_000.0            # Control Software 一直回同一個樣本
            return d

    mon = TempMonitor(FrozenSource(), interval_s=0.05)
    mon.start()
    try:
        assert mon.wait_first(3.0)
        first = mon.snapshot()["latest"]["first_seen_mono"]
        n0 = mon.snapshot()["n_ok"]
        assert wait_until(lambda: mon.snapshot()["n_ok"] > n0 + 1)
        snap = mon.snapshot()
        assert snap["latest"]["first_seen_mono"] == first     # 時間戳沒變 → 保留第一次看到的時間
        assert snap["last_ok_mono"] is not None and snap["last_ok_mono"] > first
    finally:
        mon.stop(join=True, timeout=3.0)


def test_monitor_validation():
    with pytest.raises(ValueError):
        TempMonitor(SimTemperatureSource(), interval_s=0)
    with pytest.raises(ValueError, match="magnet"):
        TempMonitor(SimTemperatureSource(), nodes={"mxc": "x"})


# ---------- TempInterlock ----------
class StubMonitor:
    def __init__(self):
        self.snap = None
        self.set_temp(3.5)

    def set_temp(self, t, *, age=0.0, valid=True, status="SYNCHRONIZED", gap=0.0, error=None,
                 unchanged_for=0.0, raw_age=None, wall_gap=None):
        now, now_m = time.time(), time.monotonic()
        self.snap = {
            "latest": None if t is None else {"temperature_k": t, "sample_age_s": age, "status": status,
                                              "valid": valid, "outdated": not valid, "timestamp_s": now - age,
                                              "sample_age_raw_s": age if raw_age is None else raw_age,
                                              "first_seen_mono": now_m - unchanged_for},
            "error": error, "last_ok_wall": now - (gap if wall_gap is None else wall_gap), "last_attempt_wall": now,
            "last_ok_mono": now_m - gap, "last_attempt_mono": now_m,
            "n_ok": 1, "n_fail": 0, "values": {}, "errors": {},
        }

    def snapshot(self):
        return dict(self.snap)


def test_interlock_hysteresis():
    mon = StubMonitor()
    il = TempInterlock(mon, t_pause=4.0, t_resume=3.8)
    assert il() is True and il.reason == "" and il.last == 3.5
    mon.set_temp(4.1)
    assert il() is False and il.tripped and "高於 4.00" in il.reason
    mon.set_temp(3.9)                        # 低於暫停門檻但還沒到恢復門檻 → 仍不安全
    assert il() is False and il.tripped
    mon.set_temp(3.79)
    assert il() is True and not il.tripped and il.reason == ""


def test_interlock_threshold_equality_matches_ui_text():
    """UI 文字：「≥ 暫停門檻 → PAUSE；≤ 恢復門檻才繼續」，剛好等於門檻時要照字面行為。"""
    mon = StubMonitor()
    il = TempInterlock(mon, t_pause=4.0, t_resume=3.8)
    mon.set_temp(4.0)
    assert il() is False and il.tripped
    mon.set_temp(3.8)
    assert il() is True and not il.tripped


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), "n/a", None])
def test_interlock_rejects_non_finite_temperature(bad):
    mon = StubMonitor()
    il = TempInterlock(mon)
    mon.snap["latest"]["temperature_k"] = bad
    assert il() is False and "無效" in il.reason
    assert il.tripped is False                 # 不是溫度過高，是資料壞掉；修好後不需等降溫
    mon.set_temp(3.5)
    assert il() is True


def test_interlock_fail_safe_conditions():
    mon = StubMonitor()
    il = TempInterlock(mon, max_sample_age_s=60, max_read_gap_s=30)
    mon.set_temp(None, error="ConnectionError: x")
    assert il() is False and "尚未讀到" in il.reason and il.last is None
    mon.set_temp(3.5, gap=31, error="timeout")
    assert il() is False and "中斷" in il.reason
    mon.set_temp(3.5, valid=False, status="INVALID")
    assert il() is False and "無效" in il.reason
    mon.set_temp(3.5, age=61)
    assert il() is False and "過舊" in il.reason
    mon.set_temp(3.5, age=20, gap=20)        # 合計 40 s，各自都在門檻內且加起來不超過 60 → 安全
    assert il() is True
    mon.set_temp(3.5, age=40, gap=25)        # 合計 65 s → 不安全
    assert il() is False and "過舊" in il.reason


def test_interlock_threshold_validation():
    mon = StubMonitor()
    with pytest.raises(ValueError, match="滯後"):
        TempInterlock(mon, t_pause=3.8, t_resume=4.0)
    with pytest.raises(ValueError, match="滯後"):
        TempInterlock(mon, t_pause=4.0, t_resume=4.0)        # 零滯後會在門檻上抖動，拒絕
    with pytest.raises(ValueError):
        TempInterlock(mon, t_pause=0, t_resume=0)
    with pytest.raises(ValueError):
        TempInterlock(mon, t_pause=float("nan"), t_resume=3.8)
    with pytest.raises(ValueError, match="4.2"):
        TempInterlock(mon, t_pause=42.0, t_resume=3.8)       # 想打 4.2 打成 42：連鎖形同關閉
    with pytest.raises(ValueError, match="下限"):
        TempInterlock(mon, t_pause=4.0, t_resume=1.2)        # 恢復門檻低於合理下限，永遠恢復不了
    with pytest.raises(ValueError):
        TempInterlock(mon, max_sample_age_s=float("nan"))
    il = TempInterlock(mon, 4.0, 3.8)
    with pytest.raises(ValueError):
        il.set_thresholds(4.0, 4.1)
    with pytest.raises(ValueError):
        il.set_thresholds(4.0, 4.0)
    with pytest.raises(ValueError, match="4.2"):
        il.set_thresholds(4.3, 3.9)
    il.set_thresholds(4.2, 3.9)                              # 剛好 4.2：連鎖在 T ≥ 4.2 時觸發，仍符合規格
    assert (il.t_pause, il.t_resume) == (4.2, 3.9)
    with pytest.raises(ValueError):
        il.set_max_sample_age(float("nan"))
    il.set_max_sample_age(30)
    assert il.max_sample_age_s == 30.0


def test_interlock_plausibility_floor():
    mon = StubMonitor()
    il = TempInterlock(mon)
    for t in (0.0185, 0.92, -0.35, 0.0):                      # MXC、Still 節點、負值、0 K
        mon.set_temp(t)
        assert il() is False and "合理下限" in il.reason
        assert il.tripped is False                          # 不是過熱：恢復正常讀值後不必等降溫
    mon.set_temp(3.5)
    assert il() is True


def test_interlock_uses_monotonic_clock_for_the_read_gap():
    mon = StubMonitor()
    il = TempInterlock(mon, max_read_gap_s=30)
    mon.set_temp(3.5, gap=31, wall_gap=0)                    # 電腦時鐘被往回調：wall 看起來剛讀到，其實 31 s 沒讀
    assert il() is False and "中斷" in il.reason
    mon.set_temp(3.5, gap=0, wall_gap=-3600)                 # 反過來：時鐘往前跳一小時也不影響
    assert il() is True


def test_interlock_detects_a_frozen_timestamp_and_clock_skew():
    mon = StubMonitor()
    il = TempInterlock(mon, max_sample_age_s=60)
    mon.set_temp(3.5, unchanged_for=61)                      # 每次都讀得到，但樣本時間戳一直沒變
    assert il() is False and "沒有更新" in il.reason
    mon.set_temp(3.5, age=0.0, raw_age=-120)                 # Bluefors 電腦時鐘比本機快 2 分鐘
    assert il() is False and "時鐘" in il.reason
    mon.set_temp(3.5, age=0.0, raw_age=-5)                   # 幾秒的時差可以接受
    assert il() is True


def test_interlock_is_thread_safe_under_concurrent_evaluate():
    mon = StubMonitor()
    il = TempInterlock(mon)
    errors = []

    def worker():
        try:
            for i in range(500):
                mon.set_temp(3.5 if i % 2 else 4.5)
                il.evaluate()
        except Exception as ex:          # noqa: BLE001
            errors.append(ex)

    ts = [threading.Thread(target=worker) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    assert errors == []


# ---------- CombinedInterlock ----------
def test_combined_interlock():
    mon = StubMonitor()
    pause = threading.Event()
    holder = {"il": None}
    ci = CombinedInterlock(lambda: holder["il"], pause)
    assert ci() is False and "沒有溫度連鎖" in ci.reason and ci.tripped is True
    holder["il"] = TempInterlock(mon)
    assert ci() is True and ci.reason == "" and ci.last == 3.5
    pause.set()
    assert ci() is False and ci.reason == "使用者暫停"
    pause.clear()
    mon.set_temp(4.5)
    assert ci() is False and "高於" in ci.reason and ci.tripped is True
    direct = CombinedInterlock(TempInterlock(StubMonitor()), threading.Event())
    assert direct() is True
