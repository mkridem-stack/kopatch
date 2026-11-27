# KoPatch 한글패치 훅 — 이 파일과 kopatch 폴더를 지우면 원래대로 돌아갑니다.
# Ren'Py 7(Python 2) / 8(Python 3) 공용 코드입니다.

init -2 python:
    import os as _kp_os
    _kp_dir = _kp_os.path.join(config.gamedir, "kopatch")
    _kp_font = "kopatch/ko.ttf"
    _kp_has_font = _kp_os.path.exists(_kp_os.path.join(_kp_dir, "ko.ttf"))

    def _kp_group(orig):
        """한글 글자만 한글 폰트로, 나머지는 원래 폰트 그대로."""
        if not _kp_has_font or not isinstance(orig, basestring if str is bytes else str):
            return orig
        g = FontGroup()
        for a, b in ((0x1100, 0x11FF), (0x3130, 0x318F), (0xA960, 0xA97F), (0xAC00, 0xD7A3), (0xD7B0, 0xD7FF)):
            g.add(_kp_font, a, b)
        g.add(orig, None, None)
        return g

    # gui.rpy 방식 게임: gui.*_font 를 한글 지원 폰트 그룹으로
    try:
        for _kp_name in list(vars(gui).keys()):
            if _kp_name.endswith("_font"):
                setattr(gui, _kp_name, _kp_group(getattr(gui, _kp_name)))
        gui.language = "korean-with-spaces"   # 한국어 어절 단위 줄바꿈
    except Exception:
        pass

init 999 python:
    import io as _kp_io, json as _kp_json, os as _kp_os

    try:
        if not isinstance(style.default.font, FontGroup):
            style.default.font = _kp_group(style.default.font)
        style.default.language = "korean-with-spaces"
    except Exception:
        pass

    def _kp_read(name, default):
        p = _kp_os.path.join(_kp_dir, name)
        if not _kp_os.path.exists(p):
            return default
        with _kp_io.open(p, "r", encoding="utf-8") as f:
            return _kp_json.loads(f.read())

    def _kp_write(name, obj):
        if not _kp_os.path.isdir(_kp_dir):
            _kp_os.makedirs(_kp_dir)
        data = _kp_json.dumps(obj, ensure_ascii=True, indent=0)
        with _kp_io.open(_kp_os.path.join(_kp_dir, name), "w", encoding="utf-8") as f:
            f.write(data if not isinstance(data, bytes) else data.decode("ascii"))

    # ── 1) 추출 모드: 스크립트 전체 대사/선택지를 뽑아내고 종료 ──
    if _kp_os.path.exists(_kp_os.path.join(_kp_dir, "extract.flag")):
        _kp_out = []
        _kp_speakers = {}
        for _kp_node in list(renpy.game.script.namemap.values()):
            try:
                if isinstance(_kp_node, renpy.ast.Say):
                    _kp_who = ""
                    if _kp_node.who:
                        if _kp_node.who not in _kp_speakers:
                            try:
                                _kp_c = renpy.python.py_eval(_kp_node.who)
                                _kp_speakers[_kp_node.who] = getattr(_kp_c, "name", None) or ""
                            except Exception:
                                _kp_speakers[_kp_node.who] = _kp_node.who
                        _kp_who = _kp_speakers[_kp_node.who]
                        if not isinstance(_kp_who, (type(u""), type(""))):
                            _kp_who = ""
                    _kp_out.append({"t": _kp_node.what, "k": "dialogue", "s": _kp_who,
                                    "f": getattr(_kp_node, "filename", ""), "l": getattr(_kp_node, "linenumber", 0)})
                elif isinstance(_kp_node, renpy.ast.Menu):
                    for _kp_item in _kp_node.items:
                        if _kp_item and _kp_item[0]:
                            _kp_out.append({"t": _kp_item[0], "k": "choice", "s": "",
                                            "f": getattr(_kp_node, "filename", ""), "l": getattr(_kp_node, "linenumber", 0)})
            except Exception:
                pass
        _kp_out.sort(key=lambda x: (x["f"], x["l"]))
        _kp_names = sorted(set(v for v in _kp_speakers.values() if v))
        _kp_write("extracted.json", {"version": renpy.version(), "items": _kp_out, "speakers": _kp_names})
        try:
            _kp_os.remove(_kp_os.path.join(_kp_dir, "extract.flag"))
        except Exception:
            pass
        renpy.quit()

    # ── 2) 번역 모드 ──
    _kp_tr = _kp_read("translations.json", {})
    _kp_done = set(_kp_tr.values())
    _kp_pending = set(_kp_read("pending.json", []))
    _kp_pending_n = [len(_kp_pending)]

    def _kp_has_latin(s):
        for ch in s:
            if ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
                return True
        return False

    def _kp_note(s):
        """번역 안 된 문장을 모아둔다 → KoPatch 에서 '추가 번역' 가능."""
        if s in _kp_done or s in _kp_pending or len(_kp_pending) > 20000 or not _kp_has_latin(s):
            return
        _kp_pending.add(s)
        if len(_kp_pending) - _kp_pending_n[0] >= 30:
            _kp_save_pending()

    def _kp_save_pending():
        _kp_pending_n[0] = len(_kp_pending)
        try:
            _kp_write("pending.json", sorted(_kp_pending))
        except Exception:
            pass

    _kp_prev_filter = config.say_menu_text_filter

    def _kp_say_filter(s):
        if _kp_prev_filter is not None:
            s = _kp_prev_filter(s)
        t = _kp_tr.get(s)
        if t is None:
            _kp_note(s)
            return s
        return t

    _kp_prev_replace = config.replace_text

    def _kp_replace(s):
        if _kp_prev_replace is not None:
            s = _kp_prev_replace(s)
        t = _kp_tr.get(s)
        if t is None:
            _kp_note(s)
            return s
        return t

    config.say_menu_text_filter = _kp_say_filter
    config.replace_text = _kp_replace
    config.quit_callbacks.append(_kp_save_pending)
