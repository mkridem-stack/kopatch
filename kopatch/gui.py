"""KoPatch GUI (tkinter — 파이썬 기본 포함, 추가 설치 불필요)."""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import traceback
import webbrowser
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import __version__
from .backends import BACKEND_CHOICES
from .engines import detect_engine, diagnose, find_games
from .fonts import FONTS
from .project import Project, Settings
from .steam import installed_games

LANGS = {"en": "영어", "ja": "일본어", "zh-CN": "중국어(간체)", "zh-TW": "중국어(번체)", "auto": "자동 감지"}
KEY_HELP = {
    "gemini": ("https://aistudio.google.com/apikey", "Google AI Studio 에서 무료 키 발급 (구글 계정만 있으면 됨)"),
    "deepl": ("https://www.deepl.com/pro-api", "DeepL API Free 가입 (월 50만 자 무료)"),
    "ollama": ("https://ollama.com/download", "Ollama 설치 후 'ollama pull exaone3.5:7.8b' 실행"),
    "lmstudio": ("https://lmstudio.ai", "LM Studio 설치 후 모델 로드 → 서버 시작"),
}


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"KoPatch 한글패치 도우미 v{__version__}")
        # 화면 배율(125%, 150% 등)에 맞춰 창 크기 조정
        scale = max(1.0, self.winfo_fpixels("1i") / 96)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(int(1120 * scale), int(sw * 0.92)), min(int(720 * scale), int(sh * 0.88))
        self.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
        self.minsize(min(int(900 * scale), sw), min(int(580 * scale), sh))
        self.scale = scale
        self.settings = Settings.load()
        self.project: Project | None = None
        self.server = None
        self.events: queue.Queue = queue.Queue()
        self.busy = False
        self._style()
        self._build()
        self.after(100, self._pump)
        self.after(200, self.refresh_games)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ───────────────────────────── UI ─────────────────────────────
    def _style(self):
        st = ttk.Style(self)
        if sys.platform == "win32" and "vista" in st.theme_names():
            st.theme_use("vista")
        elif "clam" in st.theme_names():
            st.theme_use("clam")
        base = ("Malgun Gothic", 10) if sys.platform == "win32" else ("NanumGothic", 10)
        self.option_add("*Font", base)
        st.configure(".", font=base)
        st.configure("Title.TLabel", font=(base[0], 15, "bold"))
        st.configure("Sub.TLabel", foreground="#666")
        st.configure("Accent.TButton", font=(base[0], 11, "bold"), padding=8)
        st.configure("Treeview", rowheight=26)

    def _build(self):
        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True, padx=10, pady=10)

        # 왼쪽: 게임 목록
        left = ttk.Frame(pw)
        pw.add(left, weight=3)
        hdr = ttk.Frame(left)
        hdr.pack(fill="x")
        ttk.Label(hdr, text="내 게임", style="Title.TLabel").pack(side="left")
        ttk.Button(hdr, text="새로고침", command=self.refresh_games).pack(side="right")
        ttk.Button(hdr, text="게임 모음 폴더 검색…", command=self.scan_library).pack(side="right", padx=4)
        ttk.Button(hdr, text="게임 폴더 추가…", command=self.pick_folder).pack(side="right")
        self.tree = ttk.Treeview(left, columns=("engine", "state"), show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="게임")
        self.tree.heading("engine", text="엔진")
        self.tree.heading("state", text="상태")
        sc = self.scale
        self.tree.column("#0", width=int(220 * sc), minwidth=int(120 * sc))
        self.tree.column("engine", width=int(140 * sc), minwidth=int(80 * sc))
        self.tree.column("state", width=int(60 * sc), minwidth=int(50 * sc), anchor="center", stretch=False)
        self.tree.tag_configure("unsupported", foreground="#999")
        self.tree.tag_configure("patched", foreground="#0a7d32")
        self.tree.pack(fill="both", expand=True, pady=(8, 0))
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Button-3>", self._tree_menu)
        ttk.Label(left, text="스팀 게임은 자동으로 표시됩니다. 다른 곳에 설치된 게임은 '게임 폴더 추가'로 등록하세요.\n"
                             "(우클릭: 폴더 열기 / 목록에서 제거)", style="Sub.TLabel", wraplength=int(420 * sc)
                  ).pack(anchor="w", pady=(6, 0))
        self.paths: dict[str, Path] = {}

        # 오른쪽: 작업 패널
        right = ttk.Frame(pw, padding=(12, 0, 0, 0))
        pw.add(right, weight=4)
        self.game_title = ttk.Label(right, text="왼쪽에서 게임을 선택하세요", style="Title.TLabel")
        self.game_title.pack(anchor="w")
        self.game_info = ttk.Label(right, text="", style="Sub.TLabel", wraplength=500, justify="left")
        self.game_info.pack(anchor="w", fill="x", pady=(2, 8))
        right.bind("<Configure>", lambda e: self.game_info.configure(wraplength=max(200, e.width - 30)))

        box = ttk.LabelFrame(right, text=" 번역 설정 ", padding=10)
        box.pack(fill="x")
        box.columnconfigure(1, weight=1)
        ttk.Label(box, text="번역 엔진").grid(row=0, column=0, sticky="w")
        self.backend_var = tk.StringVar(value=BACKEND_CHOICES.get(self.settings.backend))
        cb = ttk.Combobox(box, textvariable=self.backend_var, values=list(BACKEND_CHOICES.values()), state="readonly")
        cb.grid(row=0, column=1, sticky="ew", padx=6, pady=2)
        cb.bind("<<ComboboxSelected>>", lambda e: self._update_key_row())
        self.key_link = ttk.Label(box, text="", foreground="#1a5fb4", cursor="hand2")
        self.key_link.grid(row=1, column=1, sticky="w", padx=6)
        self.key_link.bind("<Button-1>", lambda e: self._open_key_help())

        ttk.Label(box, text="API 키").grid(row=2, column=0, sticky="w")
        self.key_var = tk.StringVar(value=self.settings.api_key)
        kf = ttk.Frame(box)
        kf.grid(row=2, column=1, sticky="ew", padx=6, pady=2)
        kf.columnconfigure(0, weight=1)
        self.key_entry = ttk.Entry(kf, textvariable=self.key_var, show="•")
        self.key_entry.grid(row=0, column=0, sticky="ew")
        self.key_btn = ttk.Button(kf, text="키 확인", width=8, command=self.test_key)
        self.key_btn.grid(row=0, column=1, padx=(4, 0))
        ttk.Label(box, text="모델 (선택)").grid(row=3, column=0, sticky="w")
        self.model_var = tk.StringVar(value=self.settings.model)
        ttk.Entry(box, textvariable=self.model_var).grid(row=3, column=1, sticky="ew", padx=6, pady=2)

        ttk.Label(box, text="원문 언어").grid(row=4, column=0, sticky="w")
        self.lang_var = tk.StringVar(value=LANGS.get(self.settings.src_lang, "영어"))
        ttk.Combobox(box, textvariable=self.lang_var, values=list(LANGS.values()), state="readonly",
                     width=16).grid(row=4, column=1, sticky="w", padx=6, pady=2)

        ttk.Label(box, text="한글 폰트").grid(row=5, column=0, sticky="w")
        fr = ttk.Frame(box)
        fr.grid(row=5, column=1, sticky="ew", padx=6, pady=2)
        fr.columnconfigure(0, weight=1)
        font_labels = [v["label"] for v in FONTS.values()]
        cur = FONTS.get(self.settings.font, {}).get("label", self.settings.font)
        self.font_var = tk.StringVar(value=cur or font_labels[0])
        ttk.Combobox(fr, textvariable=self.font_var, values=font_labels).grid(row=0, column=0, sticky="ew")
        ttk.Button(fr, text="파일…", width=6, command=self._pick_font).grid(row=0, column=1, padx=(4, 0))
        ttk.Label(box, text="※ 원래 폰트는 그대로 두고, 한글 글자에만 이 폰트를 씁니다.",
                  style="Sub.TLabel").grid(row=6, column=1, sticky="w", padx=6)
        self.live_fast_var = tk.BooleanVar(value=self.settings.live_fast)
        ttk.Checkbutton(box, variable=self.live_fast_var,
                        text="게임 중 실시간 번역은 빠른 Google 번역 사용 (권장 — 나중에 '다시 번역'으로 품질 개선)"
                        ).grid(row=7, column=1, sticky="w", padx=6, pady=(4, 0))

        self.actions = ttk.Frame(right)
        self.actions.pack(fill="x", pady=10)

        pf = ttk.Frame(right)
        pf.pack(fill="x")
        self.progress = ttk.Progressbar(pf, mode="determinate")
        self.progress.pack(side="left", fill="x", expand=True)
        self.stop_btn = ttk.Button(pf, text="중지", width=6, command=self.stop_work, state="disabled")
        self.stop_btn.pack(side="left", padx=(6, 0))
        self.status = ttk.Label(right, text="", style="Sub.TLabel")
        self.status.pack(anchor="w")
        self.log = tk.Text(right, height=12, wrap="word", relief="flat", background="#f6f6f6")
        self.log.pack(fill="both", expand=True, pady=(6, 0))
        self._update_key_row()

    def _update_key_row(self):
        key = self._backend_key()
        url_text = KEY_HELP.get(key)
        self.key_link.configure(text=("▶ " + url_text[1]) if url_text else "키 필요 없음 — 바로 사용 가능")
        needs = key in ("gemini", "deepl", "custom")
        self.key_entry.configure(state="normal" if needs else "disabled")
        self.key_btn.configure(state="normal" if needs or key in ("ollama", "lmstudio") else "disabled")

    def test_key(self):
        """짧은 문장 하나를 번역해 보며 키/연결이 정상인지 확인."""
        s = self._collect_settings()

        def work():
            from .backends import BatchContext, BatchItem, make_backend
            try:
                be = make_backend(s.backend, s.api_key, s.model, s.base_url)
                out = be.translate_batch([BatchItem("Welcome to your new lab!", "dialogue")], BatchContext())
                model = getattr(be, "model", "")
                msg = f"✔ 정상입니다{f' (모델: {model})' if model else ''}\n예시: Welcome to your new lab! → {out[0]}"
                self.events.put(("keyok", msg))
            except Exception as e:  # noqa: BLE001
                self.events.put(("keyfail", str(e)))
        self._log("번역 엔진 연결 확인 중…")
        threading.Thread(target=work, daemon=True).start()

    def _open_key_help(self):
        h = KEY_HELP.get(self._backend_key())
        if h:
            webbrowser.open(h[0])

    def _backend_key(self) -> str:
        label = self.backend_var.get()
        return next((k for k, v in BACKEND_CHOICES.items() if v == label), "google")

    def _pick_font(self):
        p = filedialog.askopenfilename(filetypes=[("폰트", "*.ttf *.otf")])
        if p:
            self.font_var.set(p)

    def _collect_settings(self) -> Settings:
        s = self.settings
        s.backend = self._backend_key()
        raw_key = self.key_var.get()
        try:
            from .backends import clean_api_key
            s.api_key = clean_api_key(raw_key)
            if s.api_key != raw_key:
                self.key_var.set(s.api_key)   # 공백/보이지 않는 문자 제거해서 다시 표시
        except Exception:  # noqa: BLE001 — 한글 섞인 키는 그대로 두고, 번역 시작 때 안내
            s.api_key = raw_key.strip()
        s.model = self.model_var.get().strip()
        s.src_lang = next((k for k, v in LANGS.items() if v == self.lang_var.get()), "en")
        fl = self.font_var.get()
        s.font = next((k for k, v in FONTS.items() if v["label"] == fl), fl)
        s.live_fast = bool(self.live_fast_var.get())
        s.save()
        return s

    # ───────────────────────────── 게임 목록 ─────────────────────────────
    def refresh_games(self):
        self.tree.delete(*self.tree.get_children())
        self.paths.clear()
        self._log("게임 목록을 불러오는 중…")
        custom = list(self.settings.games)

        def work():
            rows, seen = [], set()
            for g in installed_games():
                h = detect_engine(g.path)
                rows.append((g.name, g.path, h, "steam"))
                seen.add(str(g.path))
            for d in custom:
                p = Path(d)
                if str(p) in seen:
                    continue
                if not p.exists():
                    rows.append((p.name + " (폴더 없음)", p, None, "missing"))
                    continue
                rows.append((p.name, p, detect_engine(p), "custom"))
            self.events.put(("games", rows))
        threading.Thread(target=work, daemon=True).start()

    def _add_game_row(self, name, path, h):
        if h is None:
            eng, state, tag = "알 수 없음", "-", "unsupported"
        elif not h.supported:
            eng, state, tag = h.label, "미지원", "unsupported"
        else:
            patched = h.backup.has_patch
            eng, state, tag = h.label, ("적용됨" if patched else "가능"), ("patched" if patched else "")
        iid = self.tree.insert("", "end", text=name, values=(eng, state), tags=(tag,))
        self.paths[iid] = path
        return iid

    def _remember(self, path: Path):
        sp = str(path)
        if sp not in self.settings.games:
            self.settings.games.append(sp)
            self.settings.save()

    def pick_folder(self):
        d = filedialog.askdirectory(title="게임 폴더 선택 (게임 실행 파일이 들어 있는 폴더)")
        if not d:
            return
        p = Path(d)
        h = detect_engine(p)
        if h is not None:
            p = h.game_dir  # 하위 폴더에서 찾은 경우 실제 게임 폴더로
        for iid, existing in self.paths.items():
            if existing == p:
                self.tree.selection_set(iid)
                return
        self._remember(p)
        iid = self._add_game_row(p.name, p, h)
        self.tree.selection_set(iid)
        self.tree.see(iid)

    def scan_library(self):
        d = filedialog.askdirectory(title="게임들이 모여 있는 폴더 선택 (예: D:\\Games)")
        if not d:
            return
        self._log(f"'{d}' 안의 게임을 찾는 중…")

        def work():
            self.events.put(("scanned", find_games(Path(d))))
        threading.Thread(target=work, daemon=True).start()

    def _tree_menu(self, e):
        iid = self.tree.identify_row(e.y)
        if not iid:
            return
        self.tree.selection_set(iid)
        path = self.paths[iid]
        m = tk.Menu(self, tearoff=0)
        m.add_command(label="폴더 열기", command=lambda: _open_file(path))
        if str(path) in self.settings.games:
            m.add_command(label="목록에서 제거", command=lambda: self._forget(iid))
        m.tk_popup(e.x_root, e.y_root)

    def _forget(self, iid):
        sp = str(self.paths.pop(iid))
        if sp in self.settings.games:
            self.settings.games.remove(sp)
            self.settings.save()
        self.tree.delete(iid)

    def copy_diagnosis(self):
        sel = self.tree.selection()
        if not sel:
            return
        text = f"KoPatch v{__version__} 진단 정보\n" + diagnose(self.paths[sel[0]])
        self.clipboard_clear()
        self.clipboard_append(text)
        self._log(text)
        messagebox.showinfo("복사됨", "폴더 구성 정보를 클립보드에 복사했습니다.\n"
                                     "개발자에게 붙여넣기(Ctrl+V)로 전달해 주세요.")

    def _on_select(self, _e=None):
        sel = self.tree.selection()
        if not sel or self.busy:
            return
        path = self.paths[sel[0]]
        try:
            self.project = Project(path, self._collect_settings())
        except Exception as e:  # noqa: BLE001
            self.project = None
            self.game_title.configure(text=self.tree.item(sel[0], "text"))
            self.game_info.configure(text=f"{e}\n폴더: {path}\n\n"
                                          "• 게임 실행 파일(.exe)이 들어 있는 폴더를 골랐는지 확인하세요.\n"
                                          "• 맞다면 아직 모르는 엔진입니다. '진단 정보 복사'를 눌러 개발자에게 보내주세요.")
            self._set_actions([("진단 정보 복사", self.copy_diagnosis, True)])
            return
        h = self.project.handler
        self.game_title.configure(text=self.tree.item(sel[0], "text"))
        info = f"엔진: {h.describe()}\n폴더: {path}"
        if not h.supported:
            info += f"\n\n{h.note}"
        self.game_info.configure(text=info)
        if not h.supported:
            self._set_actions([("진단 정보 복사", self.copy_diagnosis, False)])
        elif h.mode == "runtime":
            self._set_actions([
                ("① 번역 모드 설치", self.unity_install, True),
                ("② 번역 서버 시작/중지", self.toggle_server, True),
                ("□ 글자 깨짐 해결" if self.settings.unity_tmp_mode == "fallback" else "원래 폰트로 되돌리기",
                 self.unity_font_mode, False),
                ("폰트 로그 확인", self.unity_font_log, False),
                ("검수 번역 반영", self.unity_apply, False),
                ("배포용 패치 만들기", self.unity_export, False),
                ("용어집 편집", self.edit_glossary, False),
                ("번역 검수(CSV)", self.review_menu, False),
                ("원상 복구", self.restore, False),
            ])
        else:
            if getattr(h, "needs_launcher", False):
                self._set_actions([
                    ("① 번역 준비", self.run_patch, True),
                    ("② ▶ 한글로 게임 실행", self.launch_game, True),
                    ("선택한 엔진으로 다시 번역", self.retranslate, False),
                    ("용어집 편집", self.edit_glossary, False),
                    ("번역 검수(CSV)", self.review_menu, False),
                ])
                return
            live = [("실시간 번역 서버 시작/중지", self.toggle_server, False)] if getattr(h, "live", False) else []
            self._set_actions([
                ("한글패치 시작", self.run_patch, True),
                *live,
                ("선택한 엔진으로 다시 번역", self.retranslate, False),
                ("용어집 편집", self.edit_glossary, False),
                ("번역 검수(CSV)", self.review_menu, False),
                ("원상 복구", self.restore, False),
            ])

    def _set_actions(self, buttons):
        for w in self.actions.winfo_children():
            w.destroy()
        for i, (label, cmd, accent) in enumerate(buttons):
            ttk.Button(self.actions, text=label, command=cmd,
                       style="Accent.TButton" if accent else "TButton").grid(row=i // 4, column=i % 4,
                                                                             sticky="ew", padx=3, pady=3)
        for c in range(4):
            self.actions.columnconfigure(c, weight=1)

    # ───────────────────────────── 작업 ─────────────────────────────
    def _run_bg(self, title, fn):
        if self.busy:
            messagebox.showinfo("작업 중", "이전 작업이 끝날 때까지 기다려주세요.")
            return
        if not self.project:
            return
        self.project.settings = self._collect_settings()
        self.busy = True
        self.stop_btn.configure(state="normal")
        self._log(f"── {title} ──")

        def work():
            try:
                msg = fn()
                self.events.put(("done", msg or "완료"))
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                self.events.put(("error", str(e)))
        threading.Thread(target=work, daemon=True).start()

    def _progress_cb(self, stage, done, total):
        self.events.put(("progress", (stage, done, total)))

    def retranslate(self):
        s = self._collect_settings()
        label = BACKEND_CHOICES.get(s.backend, s.backend)
        if not messagebox.askyesno(
                "선택한 엔진으로 다시 번역",
                f"지금 선택된 번역 엔진으로 다시 번역합니다:\n  {label}\n\n"
                "• 다른 엔진으로 번역된 문장만 다시 번역합니다 (이미 이 엔진으로 번역된 문장은 건너뜀)\n"
                "• 직접 고친 번역(CSV 검수)은 바뀌지 않습니다\n"
                "• 다시 번역에 실패한 문장은 기존 번역을 그대로 씁니다\n\n"
                "문장이 많으면 수십 분 걸릴 수 있습니다. 진행할까요?"):
            return
        self.run_patch(upgrade=True)

    def run_patch(self, upgrade: bool = False):
        p = self.project

        def job():
            h = p.handler
            if h.name == "renpy" and not (h.kp / "extracted.json").exists():
                self.events.put(("log", "게임을 한 번 실행해 대사를 추출합니다. 게임 창이 떴다가 자동으로 꺼집니다…"))
                h.run_extraction()
            tr = p.translate_all(self._progress_cb, upgrade=upgrade)
            if upgrade and p.translator:
                self.events.put(("log", f"{p.translator.upgraded}개 문장을 새 엔진으로 다시 번역했습니다."))
            self.events.put(("log", "게임 파일에 적용 중… (원본은 자동 백업됨)"))
            msg = p.apply(tr)
            t = p.translator
            if t and t.stop_event.is_set():
                msg = ("중지했습니다. 지금까지 번역된 문장은 저장되어 바로 쓸 수 있습니다.\n"
                       "나머지는 게임 중 실시간 번역으로 처리되고, 다시 누르면 이어서 번역합니다.\n\n" + msg)
            if t and t.quota_hit:
                msg += (f"\n※ {t.quota_hit} 그 뒤 문장은 Google 번역으로 마무리했습니다.\n"
                        "   내일 [선택한 엔진으로 다시 번역]을 누르면 AI 번역으로 바뀝니다.")
            failed = len(t.failed) if t else 0
            if failed and not (t and t.stop_event.is_set()):
                msg += f"\n※ {failed}개 문장은 번역에 실패해 원문으로 남았습니다. 다시 누르면 그 부분만 재시도합니다."
            return msg + "\n\n이제 게임을 실행해 보세요!"
        self._run_bg("한글패치", job)

    def stop_work(self):
        t = self.project.translator if self.project else None
        if t:
            t.stop_event.set()
            self._log("중지 요청됨 — 지금 번역 중인 묶음이 끝나면 멈춥니다.")
        self.stop_btn.configure(state="disabled")

    def restore(self):
        if not messagebox.askyesno("원상 복구", "한글패치를 제거하고 원래 파일로 되돌릴까요?\n(번역 기록은 남아 있어 다시 적용할 때 빠릅니다)"):
            return
        if self.server:
            self.toggle_server()
        self._run_bg("원상 복구", lambda: f"{self.project.restore()}개 파일 복구 완료")

    def unity_install(self):
        if not messagebox.askyesno("확인", "모드 로더(BepInEx)를 설치합니다.\n\n"
                                   "온라인 게임이나 안티치트가 있는 게임에서는 계정 제재 위험이 있으니 "
                                   "싱글 플레이 게임에서만 사용하세요.\n\n계속할까요?"):
            return
        p = self.project

        def job():
            p.handler.install(log=lambda m: self.events.put(("log", m)))
            p.handler.configure(port=p.settings.port, src_lang=p.settings.src_lang,
                                tmp_mode=p.settings.unity_tmp_mode)
            return ("설치 완료. 이제 '② 번역 서버 시작'을 누르고 스팀에서 게임을 실행하세요.\n"
                    "처음 보는 문장은 번역에 잠깐 시간이 걸리고, 한 번 번역된 문장은 즉시 표시됩니다.")
        self._run_bg("Unity 번역 모드 설치", job)

    def toggle_server(self):
        from .server import TranslationServer
        if self.server:
            self.server.stop()
            self.server = None
            return
        try:
            p = self.project
            p.settings = self._collect_settings()
            if hasattr(p.handler, "configure"):
                p.handler.configure(port=p.settings.port, src_lang=p.settings.src_lang,
                                tmp_mode=p.settings.unity_tmp_mode)
            tr = p.make_translator(live=True, assign=False)
            self.server = TranslationServer(tr, p.settings.port, on_event=lambda k, m: self.events.put(("log", m)))
            self.server.missed_path = p.work / "missed.json"
            self.server.start()
            self._log("이제 스팀에서 게임을 실행하세요. 게임하는 동안 이 창을 켜두세요.")
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("서버 시작 실패", str(e))
            self.server = None

    def launch_game(self):
        """파일을 고칠 수 없는 게임: KoPatch 가 게임을 실행하며 번역을 넣는다."""
        from .fonts import get_font
        from .server import TranslationServer
        p = self.project

        def job():
            font = None
            if p.settings.font:
                try:
                    font = get_font(p.settings.font)
                except Exception as e:  # noqa: BLE001
                    self.events.put(("log", f"폰트 다운로드 실패 — 윈도우 기본 한글 폰트를 사용합니다 ({e})"))
            if self.server is None:
                tr = p.make_translator(live=True, assign=False)
                self.server = TranslationServer(tr, p.settings.port,
                                                on_event=lambda k, m: self.events.put(("log", m)))
                self.server.start()
            self.server.missed_path = p.work / "missed.json"
            if font:
                self.server.files["/kopatch/ko.ttf"] = (font.read_bytes(), "font/ttf")
            srv = self.server
            proc = p.handler.launch(p.cache.all(), srv.translate_texts, font,
                                    log=lambda m: self.events.put(("log", m)), missed_fn=srv.add_missed,
                                    seen_fn=srv.add_seen)
            return (f"게임을 실행했습니다 (PID {proc.pid}).\n"
                    "게임하는 동안 KoPatch 를 켜 두세요. 처음 보는 문장도 바로 번역되어 저장됩니다.")
        # 번역 준비가 진행 중이어도 게임은 켤 수 있다 (이미 번역된 문장으로 시작, 나머지는 실시간 번역)
        p.settings = self._collect_settings()
        self._log("── 한글로 게임 실행 ──")

        def side():
            try:
                self.events.put(("log", "✔ " + job()))
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                self.events.put(("log", f"✖ 오류: {e}"))
        threading.Thread(target=side, daemon=True).start()

    def unity_font_mode(self):
        p = self.project
        s = self._collect_settings()
        if s.unity_tmp_mode == "fallback":
            if not messagebox.askyesno(
                    "글자 깨짐 해결",
                    "한글이 네모(□)로 보이는 TextMeshPro 글자의 폰트를 '맑은 고딕'으로 교체합니다.\n\n"
                    "• 한글은 확실히 보이지만, 그 글자들의 영문/숫자 모양도 맑은 고딕으로 바뀝니다\n"
                    "• 언제든 '원래 폰트로 되돌리기'로 돌아올 수 있습니다\n\n"
                    "적용 후 게임을 다시 실행하세요. 진행할까요?"):
                return
            s.unity_tmp_mode = "override"
        else:
            s.unity_tmp_mode = "fallback"
        s.save()
        p.handler.configure(port=s.port, src_lang=s.src_lang, tmp_mode=s.unity_tmp_mode)
        self._log("폰트 방식: " + ("교체 (맑은 고딕)" if s.unity_tmp_mode == "override"
                                  else "대체 (원래 폰트 유지, 한글만 맑은 고딕)") + " — 게임을 다시 실행하세요.")
        self._on_select()

    def unity_font_log(self):
        text = self.project.handler.font_log()
        self._log("── Unity 폰트 로그 ──\n" + text)
        self.clipboard_clear()
        self.clipboard_append(text)
        messagebox.showinfo("폰트 로그", "로그 창에 표시하고 클립보드에도 복사했습니다.\n"
                                       "문제가 계속되면 붙여넣기(Ctrl+V)로 보내주세요.")

    def unity_apply(self):
        p = self.project

        def job():
            collected = p.handler.collected()
            final = {}
            for src, dst in collected.items():
                final[src] = p.cache.get(src, "ui") or p.cache.get(src, "dialogue") or dst
            return p.handler.apply(final)
        self._run_bg("검수 번역 반영", job)

    def unity_export(self):
        out = filedialog.asksaveasfilename(defaultextension=".zip", initialfile="한글패치.zip",
                                           filetypes=[("zip", "*.zip")])
        if out:
            self._run_bg("배포용 패치", lambda: f"생성 완료: {self.project.handler.export_patch(Path(out))}\n"
                                                "(게임 원본 파일은 포함되지 않습니다)")

    def edit_glossary(self):
        if not self.project:
            return
        GlossaryEditor(self, self.project.glossary_path)

    def review_menu(self):
        if not self.project:
            return
        m = tk.Menu(self, tearoff=0)
        m.add_command(label="번역 내보내기 (엑셀에서 열기)…", command=self._export_csv)
        m.add_command(label="고친 번역 가져오기…", command=self._import_csv)
        m.tk_popup(self.winfo_pointerx(), self.winfo_pointery())

    def _export_csv(self):
        out = filedialog.asksaveasfilename(defaultextension=".csv", initialfile="번역검수.csv",
                                           filetypes=[("CSV", "*.csv")])
        if out:
            n = self.project.cache.export_csv(Path(out))
            self._log(f"{n}줄 내보냄. '번역' 열을 고친 뒤 '가져오기' 하고 한글패치를 다시 적용하세요.")
            _open_file(Path(out))

    def _import_csv(self):
        p = filedialog.askopenfilename(filetypes=[("CSV", "*.csv")])
        if p:
            n = self.project.cache.import_csv(Path(p))
            self._log(f"{n}줄을 수동 번역으로 고정했습니다. (자동 번역이 덮어쓰지 않음)")

    # ───────────────────────────── 이벤트 ─────────────────────────────
    def _pump(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "games":
                    for name, path, h, _src in data:
                        self._add_game_row(name, path, h)
                    steam = sum(1 for r in data if r[3] == "steam")
                    self._log(f"게임 {len(data)}개 (스팀 {steam}개)" if data else
                              "등록된 게임이 없습니다. '게임 폴더 추가' 또는 '게임 모음 폴더 검색'으로 등록하세요.")
                elif kind == "scanned":
                    added = 0
                    known = set(self.paths.values())
                    for h in data:
                        if h.game_dir in known:
                            continue
                        self._remember(h.game_dir)
                        self._add_game_row(h.game_dir.name, h.game_dir, h)
                        added += 1
                    self._log(f"게임 {len(data)}개 발견, {added}개 새로 추가" if data else
                              "게임을 찾지 못했습니다. 게임 폴더를 하나씩 '게임 폴더 추가'로 등록해 보세요.")
                elif kind == "progress":
                    stage, done, total = data
                    self.progress.configure(maximum=max(total, 1), value=done)
                    self.status.configure(text=f"{stage} 번역 중… {done}/{total}")
                elif kind == "log":
                    self._log(data)
                elif kind in ("keyok", "keyfail"):
                    self._log(data if kind == "keyok" else "✖ " + data)
                    (messagebox.showinfo if kind == "keyok" else messagebox.showerror)(
                        "키 확인", data)
                elif kind in ("done", "error"):
                    self.busy = False
                    self.stop_btn.configure(state="disabled")
                    self.status.configure(text="")
                    self._log(("✔ " if kind == "done" else "✖ 오류: ") + data)
                    (messagebox.showinfo if kind == "done" else messagebox.showerror)(
                        "완료" if kind == "done" else "오류", data)
                    self._on_select()
        except queue.Empty:
            pass
        self.after(100, self._pump)

    def _log(self, msg: str):
        self.log.insert("end", msg + "\n")
        self.log.see("end")

    def _on_close(self):
        if self.server:
            self.server.stop()
        self.destroy()


class GlossaryEditor(tk.Toplevel):
    def __init__(self, master, path: Path):
        super().__init__(master)
        self.title("용어집 / 말투 설정")
        self.geometry("640x520")
        self.path = path
        ttk.Label(self, text="고유명사 번역과 캐릭터 말투를 정해두면 번역이 훨씬 자연스러워집니다.",
                  padding=8).pack(anchor="w")
        self.text = tk.Text(self, wrap="none", undo=True)
        self.text.pack(fill="both", expand=True, padx=8)
        self.text.insert("1.0", path.read_text(encoding="utf-8"))
        bar = ttk.Frame(self, padding=8)
        bar.pack(fill="x")
        ttk.Button(bar, text="저장", command=self.save).pack(side="right")
        ttk.Label(bar, text="저장 후 '한글패치 시작'을 다시 누르면 새로 번역된 문장에 반영됩니다.",
                  style="Sub.TLabel").pack(side="left")

    def save(self):
        self.path.write_text(self.text.get("1.0", "end-1c"), encoding="utf-8")
        self.destroy()


def _open_file(p: Path):
    try:
        if sys.platform == "win32":
            os.startfile(str(p))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p)])
    except OSError:
        pass


def run_gui() -> int:
    if sys.platform == "win32":
        try:  # 고해상도 모니터에서 글자가 흐리거나 창이 잘리지 않도록
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            pass
    App().mainloop()
    return 0
