"""최소한의 Chrome DevTools Protocol 클라이언트 (표준 라이브러리만 사용).

Electron/Chromium 게임을 --remote-debugging-port 로 실행한 뒤,
게임 파일을 바꾸지 않고 번역 스크립트를 화면에 넣기 위해 사용한다.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import threading
import urllib.parse
import urllib.request


class CDPError(RuntimeError):
    pass


class WebSocket:
    def __init__(self, url: str, timeout: float = 10):
        u = urllib.parse.urlparse(url)
        self.sock = socket.create_connection((u.hostname, u.port or 80), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        path = u.path + (("?" + u.query) if u.query else "")
        req = (f"GET {path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\n"
               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise CDPError("웹소켓 연결이 끊겼습니다")
            resp += chunk
        head, self._buf = resp.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise CDPError("웹소켓 연결 거부: " + head.split(b"\r\n", 1)[0].decode(errors="replace"))

    def _read(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(max(65536, n - len(self._buf)))
            if not chunk:
                raise CDPError("웹소켓 연결이 끊겼습니다")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        header = bytes([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload)) if n < 4096 else \
            (int.from_bytes(payload, "big") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "big")).to_bytes(n, "big")
        self.sock.sendall(header + mask + masked)

    def send(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def recv(self) -> str:
        parts: list[bytes] = []
        while True:
            b1, b2 = self._read(2)
            opcode, n = b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if b2 & 0x80 else None
            data = self._read(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if opcode == 0x9:      # ping
                self._send_frame(0xA, data)
                continue
            if opcode == 0x8:      # close
                raise CDPError("웹소켓이 닫혔습니다")
            if opcode in (0x0, 0x1, 0x2):
                parts.append(data)
                if b1 & 0x80:
                    return b"".join(parts).decode("utf-8", errors="replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class CDPSession:
    def __init__(self, ws_url: str):
        self.ws = WebSocket(ws_url)
        self._id = 0

    def call(self, method: str, params: dict | None = None, timeout: float = 15) -> dict:
        self._id += 1
        mid = self._id
        self.ws.sock.settimeout(timeout)
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise CDPError(f"{method}: {msg['error'].get('message')}")
                return msg.get("result", {})

    def close(self) -> None:
        self.ws.close()


def list_targets(port: int, timeout: float = 2) -> list[dict]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def inject(ws_url: str, source: str) -> CDPSession:
    """앞으로 열릴 모든 문서 + 지금 열려 있는 문서에 스크립트를 넣는다.

    주의: 연결을 닫으면 Chromium 이 등록된 스크립트를 지우므로, 돌려받은 세션을
    게임이 끝날 때까지 열어 두어야 새로고침/화면 전환 후에도 번역이 유지된다.
    """
    s = CDPSession(ws_url)
    try:
        s.call("Page.enable")  # 이게 없으면 새 문서에 스크립트가 들어가지 않는다 (실측 확인)
        s.call("Page.setBypassCSP", {"enabled": True})  # 게임의 보안 정책이 번역 서버 호출을 막지 않도록
        s.call("Page.addScriptToEvaluateOnNewDocument", {"source": source})
        s.call("Runtime.evaluate", {"expression": source, "allowUnsafeEvalBlockedByCSP": True})
    except Exception:
        s.close()
        raise

    def drain():  # 연결 유지 (들어오는 메시지는 버림)
        s.ws.sock.settimeout(None)
        try:
            while True:
                s.ws.recv()
        except (OSError, CDPError):
            pass
    threading.Thread(target=drain, daemon=True).start()
    return s
