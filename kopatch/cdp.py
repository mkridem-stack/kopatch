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


class CDPConnection:
    """요청/응답 + 이벤트를 동시에 처리하는 연결 (백그라운드 수신 스레드)."""

    def __init__(self, ws_url: str, on_event=None):
        from concurrent.futures import Future
        self._Future = Future
        self.ws = WebSocket(ws_url)
        self.ws.sock.settimeout(None)
        self.on_event = on_event or (lambda method, params: None)
        self._id = 0
        self._pending: dict[int, object] = {}
        self._lock = threading.Lock()
        self.closed = threading.Event()
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self) -> None:
        try:
            while True:
                msg = json.loads(self.ws.recv())
                if "id" in msg:
                    fut = self._pending.pop(msg["id"], None)
                    if fut is not None:
                        if "error" in msg:
                            fut.set_exception(CDPError(msg["error"].get("message", "CDP 오류")))
                        else:
                            fut.set_result(msg.get("result", {}))
                elif "method" in msg:
                    try:
                        self.on_event(msg["method"], msg.get("params", {}))
                    except Exception:  # noqa: BLE001
                        pass
        except (OSError, CDPError, ValueError):
            pass
        finally:
            self.closed.set()
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.set_exception(CDPError("연결 종료"))

    def send(self, method: str, params: dict | None = None):
        fut = self._Future()
        with self._lock:
            self._id += 1
            mid = self._id
            self._pending[mid] = fut
            self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        return fut

    def call(self, method: str, params: dict | None = None, timeout: float = 15) -> dict:
        return self.send(method, params).result(timeout=timeout)

    def close(self) -> None:
        self.ws.close()


BRIDGE = "__kopatchBridge"


def attach_bridge(ws_url: str, source: str, on_message) -> CDPConnection:
    """번역 스크립트를 넣고, 페이지 ↔ KoPatch 통신 통로를 연다 (게임의 네트워크 정책과 무관).

    페이지에서 window.__kopatchBridge(JSON문자열) 을 부르면 on_message(conn, context_id, dict) 가 호출된다.
    """
    def on_event(method, params):
        if method == "Runtime.bindingCalled" and params.get("name") == BRIDGE:
            try:
                payload = json.loads(params.get("payload") or "{}")
            except ValueError:
                return
            on_message(conn, params.get("executionContextId"), payload)

    conn = CDPConnection(ws_url, on_event)
    try:
        conn.call("Page.enable")  # 없으면 새 문서에 스크립트가 들어가지 않는다 (실측)
        conn.call("Page.setBypassCSP", {"enabled": True})
        conn.call("Runtime.enable")   # 이게 없으면 새로고침 후 통로(바인딩)가 사라진다 (실측)
        conn.call("Runtime.addBinding", {"name": BRIDGE})
        conn.call("Page.addScriptToEvaluateOnNewDocument", {"source": source})
        conn.call("Runtime.evaluate", {"expression": source, "allowUnsafeEvalBlockedByCSP": True})
    except Exception:
        conn.close()
        raise
    return conn


def reply(conn: CDPConnection, context_id, data: dict) -> None:
    """페이지의 window.__kopatchReceive(data) 호출."""
    params = {"expression": "window.__kopatchReceive && window.__kopatchReceive(" +
                            json.dumps(data, ensure_ascii=False) + ")"}
    if context_id is not None:
        params["contextId"] = context_id
    conn.send("Runtime.evaluate", params)
