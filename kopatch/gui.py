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
from .engines import detect_engine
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
        self.geometry("1080x700")
        self.minsize(900, 600)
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
        ttk.Label(hdr, text="내 스팀 게임", style="Title.TLabel").pack(side="left")
        ttk.Button(hdr, text="새로고침", command=self.refresh_games).pack(side="right")
        ttk.Button(hdr, text="폴더 직접 선택…", command=self.pick_folder).pack(side="right", padx=4)
        self.tree = ttk.Treeview(left, columns=("engine", "state"), show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="게임")
        self.tree.heading("engine", text="엔진")
        self.tree.heading("state", text="상태")
        self.tree.column("#0", width=230)
        self.tree.column("engine", width=130)
        self.tree.column("state", width=70, anchor="center")
        self.tree.tag_configure("unsupported", foreground="#999")
        self.tree.tag_configure("patched", foreground="#0a7d32")
        self.tree.pack(fill="both", expand=True, pady=(8, 0))
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.paths: dict[str, Path] = {}

        # 오른쪽: 작업 패널
        right = ttk.Frame(pw, padding=(12, 0, 0, 0))
        pw.add(right, weight=4)
        self.game_title = ttk.Label(right, text="왼쪽에서 게임을 선택하세요", style="Title.TLabel")
        self.game_title.pack(anchor="w")
        self.game_info = ttk.Label(right, text="", style="Sub.TLabel", wraplength=560, justify="left")
        self.game_info.pack(anchor="w", pady=(2, 8))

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
        self.key_entry = ttk.Entry(box, textvariable=self.key_var, show="•")
        self.key_entry.grid(row=2, column=1, sticky="ew", padx=6, pady=2)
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

        self.actions = ttk.Frame(right)
        self.actions.pack(fill="x", pady=10)

        self.progress = ttk.Progressbar(right, mode="determinate")
        self.progress.pack(fill="x")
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
        s.api_key = self.key_var.get().strip()
        s.model = self.model_var.get().strip()
        s.src_lang = next((k for k, v in LANGS.items() if v == self.lang_var.get()), "en")
        fl = self.font_var.get()
        s.font = next((k for k, v in FONTS.items() if v["label"] == fl), fl)
        s.save()
        return s

    # ───────────────────────────── 게임 목록 ─────────────────────────────
    def refresh_games(self):
        self.tree.delete(*self.tree.get_children())
        self.paths.clear()
        self._log("스팀 라이브러리 검색 중…")

        def work():
            rows = []
            for g in installed_games():
                h = detect_engine(g.path)
                rows.append((g.name, g.path, h))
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

    def pick_folder(self):
        d = filedialog.askdirectory(title="게임 설치 폴더 선택 (exe 파일이 있는 폴더)")
        if d:
            p = Path(d)
            iid = self._add_game_row(p.name, p, detect_engine(p))
            self.tree.selection_set(iid)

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
            self.game_info.configure(text=str(e))
            self._set_actions([])
            return
        h = self.project.handler
        self.game_title.configure(text=self.tree.item(sel[0], "text"))
        info = f"엔진: {h.describe()}\n폴더: {path}"
        if not h.supported:
            info += f"\n\n{h.note}"
        self.game_info.configure(text=info)
        if not h.supported:
            self._set_actions([])
        elif h.mode == "runtime":
            self._set_actions([
                ("① 번역 모드 설치", self.unity_install, True),
                ("② 번역 서버 시작/중지", self.toggle_server, True),
                ("검수 번역 반영", self.unity_apply, False),
                ("배포용 패치 만들기", self.unity_export, False),
                ("용어집 편집", self.edit_glossary, False),
                ("번역 검수(CSV)", self.review_menu, False),
                ("원상 복구", self.restore, False),
            ])
        else:
            self._set_actions([
                ("한글패치 시작", self.run_patch, True),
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

    def run_patch(self):
        p = self.project

        def job():
            h = p.handler
            if h.name == "renpy" and not (h.kp / "extracted.json").exists():
                self.events.put(("log", "게임을 한 번 실행해 대사를 추출합니다. 게임 창이 떴다가 자동으로 꺼집니다…"))
                h.run_extraction()
            p.make_translator()
            tr = p.translate_all(self._progress_cb)
            self.events.put(("log", "게임 파일에 적용 중… (원본은 자동 백업됨)"))
            msg = p.apply(tr)
            failed = len(p.translator.failed) if p.translator else 0
            if failed:
                msg += f"\n※ {failed}개 문장은 번역에 실패해 원문으로 남았습니다. 다시 누르면 그 부분만 재시도합니다."
            return msg + "\n\n이제 게임을 실행해 보세요!"
        self._run_bg("한글패치", job)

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
            p.handler.configure(port=p.settings.port, src_lang=p.settings.src_lang)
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
            p.handler.configure(port=p.settings.port, src_lang=p.settings.src_lang)
            tr = p.make_translator()
            self.server = TranslationServer(tr, p.settings.port, on_event=lambda k, m: self.events.put(("log", m)))
            self.server.start()
            self._log("이제 스팀에서 게임을 실행하세요. 게임하는 동안 이 창을 켜두세요.")
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("서버 시작 실패", str(e))
            self.server = None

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
                    for name, path, h in data:
                        self._add_game_row(name, path, h)
                    self._log(f"게임 {len(data)}개 발견" if data else
                              "스팀 게임을 찾지 못했습니다. '폴더 직접 선택'을 사용하세요.")
                elif kind == "progress":
                    stage, done, total = data
                    self.progress.configure(maximum=max(total, 1), value=done)
                    self.status.configure(text=f"{stage} 번역 중… {done}/{total}")
                elif kind == "log":
                    self._log(data)
                elif kind in ("done", "error"):
                    self.busy = False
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
    App().mainloop()
    return 0
