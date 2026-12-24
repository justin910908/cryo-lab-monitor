"""
AMI Model 430 控制類別（Ethernet + SCPI，純 socket，不需額外套件）

依據手冊 mn-430-rev14：
  p.149 非 PAUSED 時改目標，430 會「立刻」開始 ramp（所以要先 PAUSE 再改目標）
  p.182 命令佇列與 -303 Input overflow（*OPC? 握手）
  p.186-187 連線埠 7180（有 Hello）/ 7185（無 Hello）/ 23（每 250 ms 廣播面板顯示，本類別拒絕使用）、終止字元
  p.206 FIELD:UNITS / RAMP:RATE:UNITS                      p.213-214 IPNAME?
  p.214-215 CONF:FIELD:TARG / CONF:RAMP:RATE:FIELD        p.216 FIELD:MAG? / CURR:MAG? / VOLT:SUPP?
  p.217-218 RAMP / PAUSE / ZERO / STATE? 回傳值表          p.219-220 PSwitch? / PERSistent? / QUench / QU:COUNT?
  p.225-226 SYST:ERR? 格式（0,"No errors"）與錯誤碼；SYST:ERR:COUNT?（p.168）

設計原則
  • 執行緒安全：同一條連線可能同時被「狀態監測執行緒」與「掃場執行緒」使用，
    每個「指令＋回覆」都在 RLock 裡完成，回覆不會互相錯位。
  • 失效即鎖死：I/O 例外（逾時、斷線）與「回覆格式不對」（代表回覆已錯位）都把連線標成 broken，
    之後所有指令都 raise。430 逾時後的回覆仍會晚到，若繼續用同一條連線，之後每個查詢都會拿到
    「上一個指令」的答案，那比斷線更危險（例如把 STATE? 的 2 當成 FIELD:MAG? 的 2 T）。重新建立物件才能繼續。
  • 指令一定要確認被接受：430 對設定/動作指令不回覆；被拒絕時只嗶一聲、把錯誤放進佇列並保留舊設定
    （p.225）。所以每個指令後都 *OPC? 握手再讀 SYST:ERR?，有錯誤就 raise InstrumentError（RAMP/PAUSE/ZERO 若狀態已符合只警告）；
    目標與斜率另外讀回比對。連線時先清空錯誤佇列，之後的錯誤才能歸給自己的指令。
  • 單位：本程式所有限制都以 T 與 T/min 表示。require_units() / limits()["units"] 讓呼叫端
    在連線時與每次掃描前都能確認 430 面板沒被改成 kG 或每秒（同樣的斜率數字會差 60 倍）。
  • 參數驗證：送往 430 的數值一律檢查是有限數且在合理範圍，避免 "nan" / "inf" 送進儀器。
  • 只用單行回覆的查詢：SETTINGS? / QUenchFile? 等「雙終止字元」查詢（p.193、p.220）不在此類別內，
    若要加，必須另外處理多行讀取，否則會讓後續回覆錯位。

單元測試：tests/test_ami430.py 用 tests/fake_ami430.py（模擬 430 協定的 TCP 伺服器）驗證。
"""
import logging
import math
import re
import socket
import threading
import time

from i18n import tr as _

log = logging.getLogger(__name__)

STATE_NAMES = {          # STATE? 回傳值（rev14 p.218）
    1: "RAMPING", 2: "HOLDING", 3: "PAUSED", 4: "MANUAL UP", 5: "MANUAL DOWN",
    6: "ZEROING", 7: "QUENCH", 8: "AT ZERO", 9: "HEATING SWITCH",
    10: "COOLING SWITCH", 11: "EXT RAMPDOWN",
}
DONE_STATES = {2, 8}             # HOLDING / AT ZERO：一次 ramp 完成
MOVING_STATES = {1, 4, 5, 6}     # RAMPING / MANUAL UP / MANUAL DOWN / ZEROING：磁場正在變
PAUSED_STATE = 3
QUENCH_STATE = 7
EXPECTED_UNITS = ("T", "min")    # 本程式所有限制值的單位
HELLO_TEXT = "American Magnetics Model 430 IP Interface"     # 7180 連上後的第一行（p.186）
BROADCAST_PORT = 23              # 每 250 ms 廣播面板顯示，回覆會和廣播混在一起（p.187）
ARRIVE_TOL_T = 5e-3              # HOLDING 時 FIELD:MAG? 與目標的容許差（只用來抓「根本沒去那裡」）
_ERR_RE = re.compile(r"^-?\d+\s*,")


class InstrumentError(RuntimeError):
    """430 拒絕了指令（錯誤佇列出現新錯誤），或讀回的設定與送出的不符。"""


def _finite(x, what):
    """把 x 轉成 float 並確認是有限數，否則 ValueError。"""
    try:
        v = float(x)
    except (TypeError, ValueError):
        raise ValueError(_("{what} 必須是數字，收到 {x!r}").format(what=what, x=x)) from None
    if not math.isfinite(v):
        raise ValueError(_("{what} 必須是有限數，收到 {v!r}").format(what=what, v=v))
    return v


# ---------- 回覆解析（任何一個失敗 → 視為回覆錯位） ----------
def _parse_float(s):
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(_("不是有限數：{s!r}").format(s=s))
    return v


def _parse_count(s):
    v = int(s.strip())
    if v < 0:
        raise ValueError(_("負數：{s!r}").format(s=s))
    return v


def _parse_01(s):
    if s == "0":
        return False
    if s == "1":
        return True
    raise ValueError(_("預期 0 或 1：{s!r}").format(s=s))


def _parse_state(s):
    v = int(s.strip())
    if v not in STATE_NAMES:
        raise ValueError(_("未知狀態碼：{s!r}").format(s=s))
    return v


def _parse_segcount(s):
    v = int(s.strip())
    if not 1 <= v <= 10:
        raise ValueError(_("斜率段數必須 1-10：{s!r}").format(s=s))
    return v


def _parse_err(s):
    if not _ERR_RE.match(s):
        raise ValueError(_("不是錯誤字串格式：{s!r}").format(s=s))
    return s


def _parse_opc(s):
    if s != "1":
        raise ValueError(_("*OPC? 應回 1：{s!r}").format(s=s))
    return True


def _quantum(text):
    """數字字串最後一位代表的大小（"0.0500" → 1e-4）。讀回比對的容差依 430 實際給的位數決定。"""
    t = text.strip().lower()
    if "e" in t:
        mant, _sep, exp = t.partition("e")
        return _quantum(mant) * 10.0 ** int(exp)
    if "." in t:
        return 10.0 ** -len(t.split(".", 1)[1])
    return 1.0


def _parse_num_q(s):
    return _parse_float(s), _quantum(s)


def _parse_pair_q(s):
    """"0.0500,1.0000" → ((0.05, 1e-4), (1.0, 1e-4))（p.215）"""
    parts = s.split(",")
    if len(parts) < 2:
        raise ValueError(_("預期「斜率,上限」：{s!r}").format(s=s))
    return _parse_num_q(parts[0]), _parse_num_q(parts[1])


class AMI430:
    """一台 Model 430 的連線。建構即連線、核對 Hello 與軸名、清空錯誤佇列；失敗時連線會被關掉。"""

    def __init__(self, ip, port=7180, timeout=5.0, expect_name=None, source_ip=None, hello=None):
        """source_ip：電腦有多張網卡時，指定從哪張網卡的位址送出（例如 169.254.5.101）。
        hello：None = 依埠號（7180 讀 Hello、7185 不讀、其他埠（例如轉發）最多等 0.5 s 看有沒有 Hello）；True/False 強制。"""
        if int(port) == BROADCAST_PORT:
            raise ValueError(_("埠 23 會每 250 ms 廣播面板顯示（rev14 p.187），查詢回覆會和廣播混在一起；請用 7180 或 7185"))
        src = (source_ip, 0) if source_ip else None
        self._lock = threading.RLock()
        self.ip, self.port, self.timeout = ip, int(port), float(timeout)
        self.source_ip = source_ip
        self.expect_name = expect_name
        self._hello = hello
        self.broken = False          # 一旦 I/O 出錯或回覆錯位就標記；之後所有指令都 raise
        self.broken_reason = ""
        self.name = ""
        self.sock = None
        self._buf = b""
        self.startup_errors = []
        self._tolerated = set()      # 已提示過「被拒絕但狀態已符合」的指令（每種只提示一次）
        self.sock = socket.create_connection((ip, self.port), timeout=self.timeout, source_address=src)
        try:
            mode = hello if hello is not None else {7180: True, 7185: False}.get(self.port)
            if mode is True:
                self._read_hello(optional=False)
            elif mode is None:
                self._read_hello(optional=True)
            # 用 IPNAME?（系統名稱，rev14 p.214）確認接到的是預期的軸
            self.name = self.query("IPNAME?")
            if expect_name is not None and expect_name.upper() not in self.name.upper():
                raise RuntimeError(_("{ip} 回報名稱 {name!r}，不含預期的 {expect_name!r}")
                                   .format(ip=ip, name=self.name, expect_name=expect_name))
            # 清掉連線前留下的錯誤（面板、其他程式），之後每個指令後讀 SYST:ERR? 才能判斷自己的指令是否被拒絕
            self.startup_errors = self.errors()
        except Exception:
            self.close()             # 任何初始化失敗都把 socket 關掉，7180 才不會被殘留連線佔住
            raise
        log.info("AMI430 connected %s:%s name=%r", ip, self.port, self.name)
        if self.startup_errors:
            log.warning(_("AMI430 %s 連線時錯誤佇列已有（已清除）：%s"), self.name, "; ".join(self.startup_errors))

    # ---------- 生命週期 ----------
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def __repr__(self):
        st = "broken" if self.broken else "ok"
        return f"<AMI430 {self.name or '?'} {self.ip}:{self.port} {st}>"

    def close(self):
        """關閉連線。關閉後任何指令都 raise ConnectionError（與 I/O 失效相同處理）。
        不取 _lock：可能從另一個執行緒呼叫來中止正在 recv 的查詢。"""
        if not self.broken:
            self.broken = True
            self.broken_reason = _("close() 已呼叫")
        try:
            if self.sock is not None:
                self.sock.close()
        except Exception:
            pass

    def emergency_pause(self, timeout=2.0):
        """原連線失效時，開一條新連線送 PAUSE（逾時常常是暫時的，新連線多半還連得上）。成功回 True，失敗 raise。"""
        m2 = AMI430(self.ip, self.port, timeout=timeout, expect_name=self.name or self.expect_name,
                    source_ip=self.source_ip, hello=self._hello)
        try:
            m2.pause()
        finally:
            m2.close()
        log.warning(_("AMI430 %s：原連線失效，已用新連線送出 PAUSE"), self.name)
        return True

    # ---------- 底層 I/O ----------
    def _read_hello(self, optional):
        """讀並核對 Hello 兩行（p.186）。optional=True：最多等 0.5 s，沒收到就當作沒有 Hello。"""
        if optional and b"\n" not in self._buf:
            self.sock.settimeout(0.5)
            try:
                chunk = self.sock.recv(4096)
            except (socket.timeout, TimeoutError):
                return
            except OSError as ex:
                self._mark_broken(f"{type(ex).__name__}: {ex}")
                raise ConnectionError(_("{ip}:{port} 讀取 Hello 失敗：{ex}")
                                      .format(ip=self.ip, port=self.port, ex=ex)) from ex
            finally:
                try:
                    self.sock.settimeout(self.timeout)
                except OSError:
                    pass
            if not chunk:
                self._mark_broken(_("連線被對方關閉"))
                raise ConnectionError(_("{ip}:{port} 連上後立刻被關閉").format(ip=self.ip, port=self.port))
            self._buf += chunk
        first = self._readline()
        if HELLO_TEXT.upper() not in first.upper():
            self._mark_broken(_("Hello 不符：{first!r}").format(first=first))
            raise ConnectionError(_("{ip}:{port} 連上後收到 {first!r}，不是 Model 430 的 Hello（接錯機器或埠？）")
                                  .format(ip=self.ip, port=self.port, first=first))
        second = self._readline()
        if "HELLO" not in second.upper():
            self._mark_broken(_("Hello 第二行不符：{second!r}").format(second=second))
            raise ConnectionError(_("{ip}:{port} Hello 第二行是 {second!r}，預期 'Hello.'")
                                  .format(ip=self.ip, port=self.port, second=second))

    def _readline(self):
        """讀一行回覆（430 以 <CR><LF> 結尾，rev14 p.186）。任何例外都把連線標成 broken（見模組說明）。"""
        try:
            while b"\n" not in self._buf:
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise ConnectionError("Model 430 closed the connection")
                self._buf += chunk
        except (socket.timeout, TimeoutError) as ex:
            self._mark_broken(_("逾時 {timeout:.1f} s 沒有回覆").format(timeout=self.timeout))
            raise ConnectionError(_("{ip} 在 {timeout:.1f} s 內沒有回覆（指令可能不被接受，或網路中斷），"
                                    "連線已關閉，請重新連線").format(ip=self.ip, timeout=self.timeout)) from ex
        except Exception as ex:
            self._mark_broken(f"{type(ex).__name__}: {ex}")
            raise ConnectionError(_("{ip} 讀取失敗（{error}），連線已關閉，請重新連線")
                                  .format(ip=self.ip, error=f"{type(ex).__name__}: {ex}")) from ex
        line, _sep, self._buf = self._buf.partition(b"\n")
        return line.decode("ascii", errors="replace").strip()

    def _mark_broken(self, why):
        self.broken = True
        self.broken_reason = why
        self._buf = b""
        log.error("AMI430 %s (%s) connection broken: %s", self.name, self.ip, why)
        try:
            self.sock.close()
        except Exception:
            pass

    def write(self, cmd):
        """送出一行指令。430 接受 CR / LF / CRLF / ';' 作終止字元（rev14 p.186）。
        送出前緩衝區若還有沒讀走的資料，代表回覆已錯位 → 鎖死。"""
        if self.broken:
            raise ConnectionError(_("{ip} 連線已失效（{reason}），請重新連線")
                                  .format(ip=self.ip, reason=self.broken_reason))
        if "\n" in cmd or "\r" in cmd or ";" in cmd:
            raise ValueError(_("指令不可含終止字元：{cmd!r}").format(cmd=cmd))
        if self._buf.strip():
            stray = self._buf[:80]
            self._mark_broken(_("送出 {cmd} 前緩衝區有未預期的資料 {stray!r}").format(cmd=cmd, stray=stray))
            raise ConnectionError(_("{ip} 收到未預期的資料 {stray!r}，回覆已錯位，連線已關閉，請重新連線")
                                  .format(ip=self.ip, stray=stray))
        log.debug("AMI430 %s >> %s", self.ip, cmd)
        try:
            self.sock.sendall((cmd + "\n").encode("ascii"))
        except Exception as ex:
            self._mark_broken(f"{type(ex).__name__}: {ex}")
            raise ConnectionError(_("{ip} 送出失敗（{error}），連線已關閉")
                                  .format(ip=self.ip, error=f"{type(ex).__name__}: {ex}")) from ex

    def query(self, cmd):
        """送出查詢並讀一行回覆（整段在鎖內，其他執行緒不會插隊）。回傳原始字串。"""
        with self._lock:
            self.write(cmd)
            resp = self._readline()
        log.debug("AMI430 %s << %s", self.ip, resp)
        return resp

    def _query_parsed(self, cmd, parse, what):
        """查詢並解析；解析失敗代表回覆錯位或不是 430 → 鎖死連線並 raise ConnectionError。"""
        with self._lock:
            resp = self.query(cmd)
            try:
                return parse(resp)
            except (TypeError, ValueError, IndexError):
                self._mark_broken(_("{cmd} 回覆無法解析：{resp!r}").format(cmd=cmd, resp=resp))
                raise ConnectionError(_("{ip} 對 {cmd} 回覆 {resp!r}，不是預期的{what}；回覆可能已錯位，"
                                        "連線已關閉，請重新連線")
                                      .format(ip=self.ip, cmd=cmd, resp=resp, what=what)) from None

    def opc(self):
        """*OPC? 要等前面所有指令執行完才回 '1'（rev14 p.182）。不是 '1' → 回覆錯位，鎖死。"""
        return self._query_parsed("*OPC?", _parse_opc, _("「1」"))

    def _exec(self, cmd):
        """送出無回覆指令 → *OPC? 握手 → 讀 SYST:ERR?。430 拒絕的指令只會進錯誤佇列（p.225），
        所以有錯誤就讀空佇列並 raise InstrumentError（訊息含錯誤內容）。
        用 SYST:ERR? 而不是 SYST:ERR:COUNT?：前者是各版韌體都有的基本查詢。"""
        with self._lock:
            self.write(cmd)
            self.opc()
            first = self._query_parsed("SYST:ERR?", _parse_err, _("錯誤字串"))
            if first.startswith("0,"):
                return
            errs = [first] + self.errors()
            raise InstrumentError(_("{name}：430 拒絕「{cmd}」：{errors}")
                                  .format(name=self.name or self.ip, cmd=cmd, errors="; ".join(errs)))

    _cmd = _exec    # 舊名稱

    # ---------- 查詢 ----------
    def idn(self):          return self.query("*IDN?")                 # 含序號與韌體版本
    def state(self):        return self._query_parsed("STATE?", _parse_state, _("狀態碼 1-11"))      # p.218
    def state_name(self):   return STATE_NAMES.get(self.state(), "?")
    def field(self):        return self._query_parsed("FIELD:MAG?", _parse_float, _("數值"))      # p.216
    def current(self):      return self._query_parsed("CURR:MAG?", _parse_float, _("數值"))
    def supply_v(self):     return self._query_parsed("VOLT:SUPP?", _parse_float, _("數值"))
    def quenched(self):     return self._query_parsed("QU?", _parse_01, "0/1")                # p.219
    def target(self):       return self._query_parsed("FIELD:TARG?", _parse_float, _("數值"))     # p.214
    def quench_count(self): return self._query_parsed("QU:COUNT?", _parse_count, _("非負整數"))    # p.220
    def error_count(self):  return self._query_parsed("SYST:ERR:COUNT?", _parse_count, _("非負整數"))   # p.168
    def persistent(self):   return self._query_parsed("PERS?", _parse_01, "0/1")              # p.219
    def pswitch_installed(self): return self._query_parsed("PS:INST?", _parse_01, "0/1")      # p.170

    def clear_quench(self):
        """QUench 0：清除 quench 狀態（等同面板 RESET QUENCH，SHIFT+3；rev14 p.219）。
        清除後 430 會自動進入 PAUSED 並維持當下電流。面板的 RESET QUENCH 被上鎖時會 raise InstrumentError。"""
        self._exec("QU 0")

    def units(self):
        """回傳 (場單位, 斜率時間單位)。0=kG/1=T；0=每秒/1=每分（rev14 p.206）。其他回覆 → 錯位，鎖死。"""
        with self._lock:
            f = self._query_parsed("FIELD:UNITS?", _parse_01, "0/1")
            t = self._query_parsed("RAMP:RATE:UNITS?", _parse_01, "0/1")
        return ("T" if f else "kG"), ("min" if t else "s")

    def require_units(self, expected=EXPECTED_UNITS):
        """確認 430 的單位就是本程式假設的 (T, min)，否則 RuntimeError。
        連線時與每次掃描前都要呼叫：單位若被面板改成每秒，同樣的斜率數字會快 60 倍。"""
        u = self.units()
        if tuple(u) != tuple(expected):
            raise RuntimeError(_("{name}: 430 單位為 {units}，本程式假設 {expected}；"
                                 "請在 430 面板改回單位後重新連線")
                               .format(name=self.name or self.ip, units=u, expected=tuple(expected)))
        return u

    def errors(self):
        """讀空錯誤緩衝區（FIFO，最多 10 筆）。沒錯誤時回 0,"No errors"（rev14 p.225）"""
        errs = []
        with self._lock:
            for _i in range(10):
                e = self._query_parsed("SYST:ERR?", _parse_err, _("錯誤字串"))
                if e.startswith("0,"):
                    break
                errs.append(e)
        return errs

    # ---------- 設定 ----------
    def set_ramp_rate(self, rate, upper_bound, segment=1):
        """CONF:RAMP:RATE:FIELD <seg>,<rate>,<upper bound>（rev14 p.215），送出後讀回比對。
        單位依目前 FIELD:UNITS / RAMP:RATE:UNITS。rate 與 upper_bound 都必須 > 0。"""
        rate = _finite(rate, _("斜率"))
        upper_bound = _finite(upper_bound, _("斜率段上限"))
        segment = int(segment)
        if rate <= 0 or round(rate, 6) <= 0:
            raise ValueError(_("斜率必須 > 0（且 ≥ 1e-6，送出時取 6 位小數），收到 {rate}").format(rate=rate))
        if upper_bound <= 0:
            raise ValueError(_("斜率段上限必須 > 0，收到 {upper_bound}").format(upper_bound=upper_bound))
        if segment < 1:
            raise ValueError(_("斜率段編號必須 ≥ 1，收到 {segment}").format(segment=segment))
        with self._lock:
            self._exec(f"CONF:RAMP:RATE:FIELD {segment},{rate:.6f},{upper_bound:.4f}")   # 固定小數格式
            (rb_rate, q_rate), (rb_up, q_up) = self._query_parsed(f"RAMP:RATE:FIELD:{segment}?", _parse_pair_q,
                                                                  _("「斜率,上限」"))
        # 容差：430 回傳的位數或 1% 取大者。真正被拒的指令已由錯誤佇列抓到，讀回比對是第二道防線，不能誤判
        if (abs(rb_rate - rate) > max(0.5 * q_rate + 1e-6, 0.01 * rate)
                or abs(rb_up - upper_bound) > 0.5 * q_up + 5e-5):
            raise InstrumentError(_("{name}: 斜率段 {segment} 讀回 {rb_rate},{rb_up}，"
                                    "與送出的 {rate:.6f},{upper_bound:.4f} 不符")
                                  .format(name=self.name, segment=segment, rb_rate=rb_rate, rb_up=rb_up,
                                          rate=rate, upper_bound=upper_bound))

    def limits(self):
        """讀出 AMI 預載的單軸參數：coil constant、current limit、各 ramp segment、單位。
        回傳 dict；max_field = coil_const × current_limit（單軸硬上限，不含三軸合成場限制）。"""
        with self._lock:
            coil = self._query_parsed("COIL?", _parse_float, _("數值"))
            ilim = self._query_parsed("CURR:LIM?", _parse_float, _("數值"))
            n = self._query_parsed("RAMP:RATE:SEG?", _parse_segcount, _("段數 1-10"))
            segs = []
            for s in range(1, n + 1):
                (rate, _q1), (upper, _q2) = self._query_parsed(f"RAMP:RATE:FIELD:{s}?", _parse_pair_q,
                                                               _("「斜率,上限」"))
                segs.append((rate, upper))
            units = self.units()
        return {"coil_const": coil, "current_limit": ilim,
                "max_field": coil * ilim, "segments": segs, "units": units}

    def _check_target(self, field, max_field):
        """目標必須是有限數且不超過單軸上限（max_field 未給時用 430 的 coil × I_lim）。回傳 (field, max_field)。"""
        field = _finite(field, _("目標場"))
        if max_field is None:
            max_field = self.limits()["max_field"]
        if abs(field) > max_field:
            raise ValueError(_("{name}: 目標 {field} 超過單軸上限 {max_field:.3f}")
                             .format(name=self.name, field=field, max_field=max_field))
        return field, max_field

    def set_target(self, field, max_field=None):
        """CONF:FIELD:TARG <field>（rev14 p.214），需已設 coil constant；送出後讀回 FIELD:TARG? 比對。
        注意：430 不在 PAUSED 時，改目標會立刻開始 ramp（p.149）；要「設好再一起走」請先 pause()。
        max_field 未給時以 limits() 的單軸上限檢查；三軸合成場的限制由呼叫端另外檢查。"""
        field, max_field = self._check_target(field, max_field)
        with self._lock:
            self._exec(f"CONF:FIELD:TARG {field:.6f}")
            rb, q = self._query_parsed("FIELD:TARG?", _parse_num_q, _("數值"))
        if abs(rb - field) > 0.5 * q + 5e-6:
            raise InstrumentError(_("{name}: 目標讀回 {rb}，與送出的 {field:.6f} 不符")
                                  .format(name=self.name, rb=rb, field=field))

    # ---------- 動作 ----------
    # 430 在某些狀態下是否接受「多餘」的動作指令（例如 AT ZERO 時送 PAUSE 或 ZERO），手冊沒有寫清楚，
    # 各版韌體也可能不同。所以動作指令被拒絕時先看狀態：已經是想要的結果就只記警告並回傳 False，否則 raise。
    _PAUSE_OK_STATES = {2, 3, 7, 8, 9, 10}      # 磁場沒有在變：HOLDING、PAUSED、QUENCH、AT ZERO、開關加熱/冷卻
    _ZERO_OK_STATES = {6, 8}                    # ZEROING、AT ZERO

    def _rejected_but_fine(self, cmd, ex, fine):
        if not fine:
            raise ex
        if cmd not in self._tolerated:
            self._tolerated.add(cmd)
            log.warning(_("AMI430 %s：「%s」被拒絕，但狀態已符合要求，視為完成。這台 430 的韌體在這種狀態下不接受 %s，"
                          "之後同樣情況不再提示（%s）"), self.name, cmd, cmd, ex)
        else:
            log.debug(_("AMI430 %s：「%s」被拒絕但狀態已符合（%s）"), self.name, cmd, ex)
        return False

    def pause(self):
        """PAUSE：停在目前場值（rev14 p.217）。被接受回傳 True；被拒絕但本來就沒在動（例如 AT ZERO）回傳 False；
        被拒絕而且還在動 → raise InstrumentError。"""
        try:
            self._exec("PAUSE")
            return True
        except InstrumentError as ex:
            return self._rejected_but_fine("PAUSE", ex, self.state() in self._PAUSE_OK_STATES)

    def ramp(self):
        """RAMP：以設定斜率往目標走（rev14 p.217）。被拒絕時，若已在 RAMPING、或已停在目標上，視為完成。"""
        try:
            self._exec("RAMP")
            return True
        except InstrumentError as ex:
            st = self.state()
            fine = st == 1 or (st in DONE_STATES and abs(self.target() - self.field()) <= ARRIVE_TOL_T)
            return self._rejected_but_fine("RAMP", ex, fine)

    def zero(self):
        """ZERO：以目前斜率掃到 0（rev14 p.218）。被拒絕時，若已在 ZEROING 或 AT ZERO，視為完成。"""
        try:
            self._exec("ZERO")
            return True
        except InstrumentError as ex:
            return self._rejected_but_fine("ZERO", ex, self.state() in self._ZERO_OK_STATES)

    def ramp_to(self, field, poll=0.5, interlock=None, stop_event=None, timeout_s=None, max_field=None,
                arrive_tol=ARRIVE_TOL_T):
        """單軸：PAUSE → 設目標 → （連鎖安全才）RAMP → 輪詢 STATE? 直到 HOLDING/AT ZERO，回傳到達時的場值。
        interlock(): 回 False 時保持/進入 PAUSE；暫停中若被外部 RAMP，再送 PAUSE；恢復 True 時才 RAMP。
        stop_event: 被 set 時 PAUSE 並回傳 None（磁場保持）。
        timeout_s: 看門狗，只計算非暫停時間；超過就 PAUSE 並 raise TimeoutError。
        到達時量測場與目標差超過 arrive_tol → raise InstrumentError。任何例外離開前都會盡力送 PAUSE。"""
        field, max_field = self._check_target(field, max_field)
        # 先 PAUSE：HOLDING 時改目標會立刻開始 ramp（p.149）。PAUSE 被拒（有些韌體在 AT ZERO/HOLDING 不接受）時，
        # 改目標就會立刻出發，所以等連鎖安全、準備 RAMP 時才設目標。
        deferred = self.pause() is False
        if not deferred:
            self.set_target(field, max_field=max_field)
        paused = True
        active_t = 0.0
        try:
            while True:
                if stop_event is not None and stop_event.is_set():
                    self.pause()
                    return None
                st = self.state()
                if st == QUENCH_STATE:
                    raise RuntimeError(f"{self.name}: QUENCH; errors={self.errors()}")
                ok = True if interlock is None else bool(interlock())
                if ok and paused:
                    if deferred:
                        self.set_target(field, max_field=max_field)
                        deferred = False
                    self.ramp()
                    paused = False
                    time.sleep(poll)
                    continue                  # 重新讀狀態（這一圈的 st 是 RAMP 之前的）
                if not ok:
                    if not paused or st in MOVING_STATES:
                        self.pause()
                    paused = True
                if not paused and st in DONE_STATES:
                    b = self.field()
                    if abs(b - field) > arrive_tol:
                        raise InstrumentError(_("{name}: 狀態 {state}，但量測 {b:+.5f} T 與目標 "
                                                "{field:+.5f} T 差 {diff:.5f} T")
                                              .format(name=self.name, state=STATE_NAMES[st], b=b, field=field,
                                                      diff=abs(b - field)))
                    return b
                if not paused:
                    active_t += poll
                    if timeout_s is not None and active_t > timeout_s:
                        self.pause()
                        raise TimeoutError(_("{name}: 超過 {timeout_s:.0f} s 仍未到達目標（state={st}），已 PAUSE")
                                           .format(name=self.name, timeout_s=timeout_s, st=st))
                time.sleep(poll)
        except BaseException:
            try:
                self.pause()
            except Exception:
                pass
            raise
