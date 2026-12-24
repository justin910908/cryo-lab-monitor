"""
模擬 AMI Model 430 遠端介面的 TCP 伺服器（協定依 mn-430-rev14 Remote Interface Reference）。

只給單元測試用：
  • 連上後送兩行 Hello（p.186），回覆以 <CR><LF> 結尾，接受 CR / LF / CRLF / ';' 作終止字元
  • 實作驅動程式用到的所有指令（STATE?、FIELD:MAG?、CONF:FIELD:TARG、CONF:RAMP:RATE:FIELD、SYST:ERR? …）
  • 未知指令像真機一樣「不回覆、只把錯誤放進錯誤佇列」—— 用來測逾時處理
  • 被拒絕的設定/動作指令（超出範圍、QUENCH 中 RAMP）同樣只進錯誤佇列、保留舊設定（p.225）
  • HOLDING / AT ZERO 時改目標會立刻開始 ramp（p.149）
  • hang=True：收到指令但完全不回覆（模擬網路卡住）
  • inject：下一個查詢回覆之前先送出這些行（模擬埠 23 的廣播、回覆錯位）
  • speed：時間倍率，6000 → 1 秒代表 100 分鐘，掃場測試才跑得快
"""
import math
import socketserver
import threading
import time

HELLO = b"American Magnetics Model 430 IP Interface\r\nHello.\r\n"


class FakeMagnet:
    """一台 430 的狀態機。所有存取都在 lock 裡。"""

    def __init__(self, name="TEST_X-AX", serial="430-99-001", coil=0.016, ilim=65.0,
                 rate=0.05, upper=1.0, speed=6000.0, field_units=1, rate_units=1):
        self.name, self.serial, self.coil, self.ilim = name, serial, coil, ilim
        self.segments = [(rate, upper)]
        self.field_units, self.rate_units = field_units, rate_units      # 1 = T, 1 = per minute
        self.speed = speed
        self.b = 0.0
        self.target = 0.0
        self.state = 8                      # AT ZERO
        self.errors = []
        self.quench_count = 0
        self.hang = False
        self.inject = []                    # 下一個查詢回覆前先送出的行
        self.reject = {}                    # 指令前綴 → 錯誤字串：下一個符合的指令被拒絕一次（測試注入）
        self.reject_at_rest = False         # 模擬較嚴格的韌體：HOLDING/AT ZERO 拒絕 PAUSE，AT ZERO 拒絕 ZERO/RAMP
        self.commands = []                  # 收到的所有指令（測試用）
        self.connections = 0
        self.lock = threading.RLock()
        self._t = time.time()

    # ----- 物理模擬 -----
    def advance(self):
        now = time.time()
        dt = (now - self._t) * self.speed
        self._t = now
        if self.state in (1, 6):
            tgt = self.target if self.state == 1 else 0.0
            step = self.segments[0][0] / 60.0 * dt
            if abs(tgt - self.b) <= step:
                self.b = tgt
                self.state = 2 if self.state == 1 else 8
            else:
                self.b += math.copysign(step, tgt - self.b)

    def quench(self):
        with self.lock:
            self.advance()
            self.state, self.b = 7, 0.0
            self.quench_count += 1

    # ----- 協定 -----
    def handle(self, line):
        """處理一行指令；回傳回覆字串或 None（無回覆）。"""
        with self.lock:
            self.commands.append(line)
            self.advance()
            return self._dispatch(line)

    def _dispatch(self, line):
        up = line.upper().strip()
        cmd, _, arg = up.partition(" ")
        arg = arg.strip()
        for prefix, err in list(self.reject.items()):
            if up.startswith(prefix):
                del self.reject[prefix]
                self.errors.append(err)
                return None
        if self.reject_at_rest and ((cmd == "PAUSE" and self.state in (2, 8))
                                    or (cmd in ("ZERO", "RAMP") and self.state == 8)):
            self.errors.append('-109,"N/A in present mode"')
            return None
        if cmd == "*IDN?":
            return f"AMERICAN MAGNETICS INC.,MODEL 430,{self.serial},3.15"
        if cmd == "IPNAME?":
            return self.name
        if cmd == "*OPC?":
            return "1"
        if cmd == "STATE?":
            return str(self.state)
        if cmd in ("FIELD:MAG?", "FIELD:MAGNET?"):
            return f"{self.b:.6f}"
        if cmd in ("CURR:MAG?", "CURRENT:MAGNET?"):
            return f"{self.b / self.coil:.4f}"
        if cmd in ("VOLT:SUPP?", "VOLTAGE:SUPPLY?"):
            return "0.0100"
        if cmd in ("QU?", "QUENCH?"):
            return "1" if self.state == 7 else "0"
        if cmd in ("QU:COUNT?", "QUENCH:COUNT?"):
            return str(self.quench_count)
        if cmd in ("QU", "QUENCH"):
            if arg == "0":
                if self.state == 7:
                    self.state = 3          # 清除後進 PAUSED（p.219）
            elif arg == "1":
                self.state, self.b = 7, 0.0
                self.quench_count += 1
            else:
                self.errors.append('-102,"Invalid argument"')
            return None
        if cmd in ("FIELD:TARG?", "FIELD:TARGET?"):
            return f"{self.target:.6f}"
        if cmd == "FIELD:UNITS?":
            return str(self.field_units)
        if cmd == "RAMP:RATE:UNITS?":
            return str(self.rate_units)
        if cmd in ("SYST:ERR?", "SYSTEM:ERROR?"):
            return self.errors.pop(0) if self.errors else '0,"No errors"'
        if cmd in ("SYST:ERR:COUNT?", "SYSTEM:ERROR:COUNT?"):
            return str(len(self.errors))
        if cmd in ("PERS?", "PERSISTENT?"):
            return "0"
        if cmd in ("PS:INST?", "PSWITCH:INSTALLED?"):
            return "0"
        if cmd in ("COIL?", "COILCONST?"):
            return f"{self.coil:.5f}"
        if cmd in ("CURR:LIM?", "CURRENT:LIMIT?"):
            return f"{self.ilim:.4f}"
        if cmd in ("RAMP:RATE:SEG?", "RAMP:RATE:SEGMENTS?"):
            return str(len(self.segments))
        if cmd.startswith("RAMP:RATE:FIELD:") and cmd.endswith("?"):
            try:
                n = int(cmd[len("RAMP:RATE:FIELD:"):-1])
            except ValueError:
                n = 0
            if 1 <= n <= len(self.segments):
                r, u = self.segments[n - 1]
                return f"{r:.4f},{u:.4f}"
            self.errors.append('-105,"Out of range"')
            return None
        if cmd in ("CONF:RAMP:RATE:FIELD", "CONFIGURE:RAMP:RATE:FIELD"):
            try:
                seg, r, u = arg.split(",")
                seg, r, u = int(seg), float(r), float(u)
            except ValueError:
                self.errors.append('-102,"Invalid argument"')
                return None
            if not 1 <= seg <= len(self.segments) or r <= 0 or u <= 0:
                self.errors.append('-105,"Out of range"')
                return None
            self.segments[seg - 1] = (r, u)
            return None
        if cmd in ("CONF:FIELD:TARG", "CONFIGURE:FIELD:TARGET"):
            try:
                v = float(arg)
            except ValueError:
                self.errors.append('-102,"Invalid argument"')
                return None
            if abs(v) > self.coil * self.ilim:
                self.errors.append('-105,"Out of range"')
                return None
            self.target = v
            if self.state in (2, 8) and abs(v - self.b) > 1e-12:
                self.state = 1                      # 不在 PAUSED：改目標立刻開始 ramp（p.149）
            return None
        if cmd in ("RAMP", "ZERO") and self.state == 7:
            self.errors.append('-302,"Quench condition"')
            return None
        if cmd == "RAMP":
            self.state = 2 if abs(self.target - self.b) < 1e-12 else 1
            return None
        if cmd == "PAUSE":
            if self.state != 7:
                self.state = 3
            return None
        if cmd == "ZERO":
            self.state = 8 if abs(self.b) < 1e-12 else 6
            return None
        # 未知指令：真機不回覆，只記錯誤（p.225）
        self.errors.append('-201,"Unrecognized query"' if up.endswith("?") else '-101,"Unrecognized command"')
        return None


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        mag = self.server.magnet
        with mag.lock:
            mag.connections += 1
        try:
            if self.server.send_hello:
                self.request.sendall(HELLO if self.server.send_hello is True else self.server.send_hello)
            buf = b""
            while True:
                chunk = self.request.recv(4096)
                if not chunk:
                    break
                buf += chunk
                while True:
                    idxs = [i for i in (buf.find(b"\n"), buf.find(b"\r"), buf.find(b";")) if i >= 0]
                    if not idxs:
                        break
                    i = min(idxs)
                    raw, buf = buf[:i], buf[i + 1:]
                    line = raw.decode("ascii", "replace").strip()
                    if not line:
                        continue
                    resp = mag.handle(line)
                    if mag.hang or resp is None:
                        continue
                    with mag.lock:
                        extra, mag.inject = list(mag.inject), []
                    for ln in extra:
                        self.request.sendall((ln + "\r\n").encode("ascii"))
                    self.request.sendall((resp + "\r\n").encode("ascii"))
        except OSError:
            pass
        finally:
            with mag.lock:
                mag.connections -= 1


class FakeAMI430Server:
    """在 127.0.0.1 的隨機埠上跑一台假 430。用 with 或 start()/stop()。
    send_hello：True = 標準 Hello；False = 不送（像 7185）；bytes = 送這段內容（測試接錯機器）。"""

    def __init__(self, magnet=None, send_hello=True):
        self.magnet = magnet or FakeMagnet()
        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Handler)
        self.server.daemon_threads = True
        self.server.magnet = self.magnet
        self.server.send_hello = send_hello
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever,
                                        kwargs={"poll_interval": 0.05}, daemon=True, name="FakeAMI430")

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()
        return False
