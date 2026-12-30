"""XUnity.AutoTranslator 'CustomTranslate' 용 로컬 번역 서버.

XUnity 가 GET /translate?from=en&to=ko&text=... 로 요청하면 번역문을 평문으로 돌려준다.
동시에 들어온 요청은 잠깐 모아서 한 번에 번역 (AI 엔진 호출 횟수 절약).
"""
from __future__ import annotations

import json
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
    def __init__(self, translator: Translator, port: int, on_event=None, gather_ms: int = 150):
        self.translator = translator
        self.port = port
        self.on_event = on_event or (lambda kind, msg: None)
        self.gather = gather_ms / 1000
        self.q: queue.Queue[tuple[str, Future]] = queue.Queue()
        self.httpd: ThreadingHTTPServer | None = None
        self._stop = threading.Event()
        self.count = 0
        self.files: dict[str, tuple[bytes, str]] = {}   # 경로 → (내용, MIME) 예: 한글 폰트
        self.missed_path = None   # HTML5 훅이 알려준 '번역 못 한 문장' 저장 위치 (Path)
        self._missed_lock = threading.Lock()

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
                if u.path == "/hello":
                    url = (qs.get("u") or [""])[0]
                    n = (qs.get("n") or ["0"])[0]
                    server.on_event("hello", f"✔ 게임 화면에 번역 스크립트 연결됨 (사전 {n}문장): {url[:80]}")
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

            def do_POST(self):
                u = urllib.parse.urlparse(self.path)
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(min(n, 20_000_000)) if n else b""
                if u.path in ("/missed", "/seen") and server.missed_path is not None:
                    try:
                        keys = json.loads(body.decode("utf-8"))
                        (server.add_missed if u.path == "/missed" else server.add_seen)(keys)
                    except (ValueError, OSError) as e:
                        log.warning("missed 저장 실패: %s", e)
                    return self._send(200, "ok")
                return self._send(404, "not found")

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

    def translate_texts(self, texts: list[str], timeout: float = 600) -> list[str]:
        """HTTP 없이 바로 번역 (CDP 통로용). 다른 요청과 함께 묶여서 번역된다."""
        futs = []
        for t in texts:
            fut: Future = Future()
            self.q.put((t, fut))
            futs.append(fut)
        return [f.result(timeout=timeout) for f in futs]

    def add_seen(self, keys: list) -> None:
        if self.missed_path is not None:
            self._add_to(self.missed_path.with_name("seen.json"), keys)

    def add_missed(self, keys: list) -> None:
        if self.missed_path is not None:
            self._add_to(self.missed_path, keys)

    def _add_to(self, path, keys: list) -> None:
        with self._missed_lock:
            have = set(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else set()
            new = {k for k in keys if isinstance(k, str) and k.strip()} - have
            if new:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(sorted(have | new), ensure_ascii=False), encoding="utf-8")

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
