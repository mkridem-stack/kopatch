"""KoPatch 명령줄 / GUI 진입점.

    python -m kopatch                 GUI 실행
    python -m kopatch list            설치된 스팀 게임과 엔진 목록
    python -m kopatch patch <폴더>     자동 번역 + 적용 (RPG Maker / Ren'Py)
    python -m kopatch unity <폴더>     Unity: 모드 설치 + 번역 서버 실행
    python -m kopatch restore <폴더>   원상 복구
    python -m kopatch export <폴더> <csv> / import <폴더> <csv>   번역 검수
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path


def _progress(stage: str, done: int, total: int) -> None:
    if total:
        bar = "#" * int(30 * done / total)
        print(f"\r[{stage}] {bar:<30} {done}/{total}", end="", flush=True)
        if done == total:
            print()


def main(argv: list[str] | None = None) -> int:
    from .backends import BACKEND_CHOICES
    from .fonts import FONTS

    ap = argparse.ArgumentParser(prog="kopatch", description="스팀 게임 한글패치 도구")
    ap.add_argument("--backend", choices=list(BACKEND_CHOICES))
    ap.add_argument("--key", help="API 키 (Gemini / DeepL 등)")
    ap.add_argument("--model")
    ap.add_argument("--base-url")
    ap.add_argument("--src", help="원문 언어 (en, ja, zh-CN ...)")
    ap.add_argument("--font", help=f"폰트: {', '.join(FONTS)} 또는 .ttf 경로, none=폰트 변경 안 함")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("list")
    sub.add_parser("selfcheck", help="실행 파일에 필요한 리소스가 모두 들어 있는지 점검")
    for name in ("patch", "unity", "restore", "detect", "extract"):
        p = sub.add_parser(name)
        p.add_argument("game")
    for name in ("export", "import"):
        p = sub.add_parser(name)
        p.add_argument("game")
        p.add_argument("csv")
    p = sub.add_parser("unity-export")
    p.add_argument("game")
    p.add_argument("zip")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if args.cmd == "selfcheck":
        return selfcheck()
    if not args.cmd:
        from .gui import run_gui
        return run_gui()

    from .project import Project, Settings
    s = Settings.load()
    for attr, val in (("backend", args.backend), ("api_key", args.key), ("model", args.model),
                      ("base_url", args.base_url), ("src_lang", args.src), ("font", args.font)):
        if val is not None:
            setattr(s, attr, "" if val == "none" else val)

    if args.cmd == "list":
        from .engines import detect_engine
        from .steam import installed_games
        games = installed_games()
        if not games:
            print("스팀 게임을 찾지 못했습니다.")
        for g in games:
            h = detect_engine(g.path)
            tag = "지원" if h and h.supported else ("미지원" if h else "?")
            print(f"[{tag:^4}] {g.name:<40} {h.label if h else '알 수 없음'}")
        return 0

    proj = Project(Path(args.game), s)
    h = proj.handler
    print(f"엔진: {h.describe()}")
    if not h.supported:
        print(h.note)
        return 2

    if args.cmd == "detect":
        return 0
    if args.cmd == "restore":
        print(f"{proj.restore()}개 파일 복구 완료")
        return 0
    if args.cmd == "export":
        print(f"{proj.cache.export_csv(Path(args.csv))}줄 내보냄 → 엑셀로 열어 '번역' 열을 고치고 import 하세요")
        return 0
    if args.cmd == "import":
        print(f"{proj.cache.import_csv(Path(args.csv))}줄 수동 번역으로 고정")
        return 0
    if args.cmd == "extract" and h.name == "renpy":
        h.run_extraction()
        print(f"{len(h.extract())}개 문장 추출")
        return 0

    if args.cmd == "patch":
        if h.mode == "runtime":
            print("Unity 게임은 'unity' 명령을 사용하세요.")
            return 2
        if h.name == "renpy" and not (h.kp / "extracted.json").exists():
            print("게임을 한 번 실행해 대사를 추출합니다... (자동으로 꺼집니다)")
            h.run_extraction()
        tr = proj.translate_all(_progress)
        print(proj.apply(tr))
        if proj.translator and proj.translator.failed:
            print(f"※ 번역 실패 {len(proj.translator.failed)}개 (원문 유지). 다시 실행하면 재시도합니다.")
        return 0

    if args.cmd == "unity":
        from .server import TranslationServer
        h.install()
        h.configure(port=s.port, src_lang=s.src_lang, tmp_mode=s.unity_tmp_mode)
        tr = proj.make_translator()
        srv = TranslationServer(tr, s.port, on_event=lambda k, m: print(m))
        srv.start()
        print("이제 스팀에서 게임을 실행하세요. 종료하려면 Ctrl+C")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            srv.stop()
        return 0

    if args.cmd == "unity-export":
        print(f"배포용 패치 생성: {h.export_patch(Path(args.zip))}")
        return 0
    return 1


def selfcheck() -> int:
    """배포용 exe 점검: 코드가 읽는 모든 리소스 파일이 실제로 있는지, 주요 모듈이 import 되는지."""
    import importlib
    from .engines import electron, renpy
    problems = []
    for path in (electron.HOOK_SRC, renpy.HOOK_SRC):
        try:
            if len(path.read_text(encoding="utf-8")) < 100:
                problems.append(f"내용 없음: {path}")
        except OSError as e:
            problems.append(f"없음: {path} ({e})")
    for mod in ("kopatch.gui", "kopatch.cdp", "kopatch.server", "kopatch.engines.unity"):
        try:
            importlib.import_module(mod)
        except Exception as e:  # noqa: BLE001
            problems.append(f"import 실패: {mod} ({e})")
    out = "\n".join(problems) if problems else "OK"
    print(out)
    try:  # 창 모드 exe 는 콘솔 출력이 안 보이므로 파일로도 남김
        from pathlib import Path as _P
        _P.home().joinpath(".kopatch").mkdir(exist_ok=True)
        _P.home().joinpath(".kopatch", "selfcheck.txt").write_text(out, encoding="utf-8")
    except OSError:
        pass
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
