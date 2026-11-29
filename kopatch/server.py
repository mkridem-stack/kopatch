"""XUnity.AutoTranslator 'CustomTranslate' 용 로컬 번역 서버.

XUnity 가 GET /translate?from=en&to=ko&text=... 로 요청하면 번역문을 평문으로 돌려준다.
동시에 들어온 요청은 잠깐 모아서 한 번에 번역 (AI 엔진 호출 횟수 절약).
"""
from __future__ import annotations

import logging
import queue
import re
import threading
import time
import urllib.parse
from concurrent.futures import Future
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .translator import Entry, Translator

log = logging.getLogger("kopatch")


def guess_kind(text: str) -> str:
    t = text.strip()
    if len(t) > 45 or re.search(r"[.!?…][\"')\]]?\s", t + " ") and len(t.split()) > 4:
        return "dialogue"
    return "ui"


class TranslationServer:
    def __init__(self, translator: Translator, port: int, on_event=None, gather_ms: int = 400):
        self.translator = translator
        self.port = port
        self.on_event = on_event or (lambda kind, msg: None)
        self.gather = gather_ms / 1000
        self.q: queue.Queue[tuple[str, Future]] = queue.Queue()
        self.httpd: ThreadingHTTPServer | None = None
        self._stop = threading.Event()
        self.count = 0
        self.files: dict[str, tuple[bytes, str]] = {}   # 경로 → (내용, MIME) 예: 한글 폰트

    def start(self) -> None:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # 조용히
                pass

            def do_GET(self):
                u = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(u.query, keep_blank_values=True)
                if u.path == "/ping":
                    return self._send(200, "ok")
                if u.path in server.files:
                    data, ctype = server.files[u.path]
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if u.path != "/translate":
                    return self._send(404, "not found")
                text = (qs.get("text") or [""])[0]
                if not text.strip():
                    return self._send(200, text)
                fut: Future = Future()
                server.q.put((text, fut))
                try:
                    result = fut.result(timeout=600)
                except Exception as e:  # noqa: BLE001
                    log.warning("번역 실패: %s", e)
                    return self._send(500, str(e))
                self._send(200, result)

            def _send(self, code: int, body: str):
                data = body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", "*")  # HTML5 게임(file://)에서 호출 허용
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        threading.Thread(target=self._worker, daemon=True).start()
        self.on_event("start", f"번역 서버 실행 중: http://127.0.0.1:{self.port}")

    def stop(self) -> None:
        self._stop.set()
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
        self.on_event("stop", "번역 서버 중지")

    def _worker(self) -> None:
        bs = max(1, self.translator.backend.batch_size)
        while not self._stop.is_set():
            try:
                first = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            batch = [first]
            deadline = time.time() + self.gather
            while len(batch) < bs and time.time() < deadline:
                try:
                    batch.append(self.q.get(timeout=max(0.01, deadline - time.time())))
                except queue.Empty:
                    break
            entries = [Entry(str(i), t, guess_kind(t)) for i, (t, _) in enumerate(batch)]
            try:
                res = self.translator.translate(entries)
            except Exception as e:  # noqa: BLE001
                for _, fut in batch:
                    fut.set_exception(e)
                continue
            for i, (t, fut) in enumerate(batch):
                ko = res.get(str(i), t)
                fut.set_result(ko)
                self.count += 1
                self.on_event("line", f"{t[:50]}  →  {ko[:50]}")
