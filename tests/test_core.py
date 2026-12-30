import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kopatch import textutil as tu  # noqa: E402
from kopatch.backends.base import Backend  # noqa: E402
from kopatch.cache import TranslationCache  # noqa: E402
from kopatch.engines import detect_engine  # noqa: E402
from kopatch.engines.unity import parse_xunity_file, update_ini, _escape_xunity  # noqa: E402
from kopatch.glossary import Glossary  # noqa: E402
from kopatch.steam import parse_vdf  # noqa: E402
from kopatch.translator import Entry, Translator  # noqa: E402

FAKE = {
    "Hello there, traveler.": "안녕하세요, 여행자님.",
    "Aria": "아리아",
    "Harold": "해럴드",
    "Potion": "포션",
    "Restores 50 HP.": "HP를 50 회복한다.",
    "Yes": "예", "No": "아니요",
}


class FakeBackend(Backend):
    """사전 + 규칙 기반 가짜 번역기: 토큰은 보존하고 나머지는 '번역'."""
    name = "fake"
    batch_size = 5

    def __init__(self, drop_tokens=False):
        self.calls = 0
        self.drop_tokens = drop_tokens

    def translate_batch(self, items, ctx):
        self.calls += 1
        out = []
        for it in items:
            if it.text in FAKE:
                out.append(FAKE[it.text])
                continue
            toks = re.findall(r"⟦G?\d+⟧", it.text)
            if self.drop_tokens:
                toks = toks[:-1]
            body = re.sub(r"⟦G?\d+⟧", "", it.text)
            words = len(body.split())
            out.append(" ".join(toks) + "를 " + " ".join(["가나다라"] * max(1, words)))
        return out


class TextUtilTest(unittest.TestCase):
    def test_protect_restore(self):
        m = tu.protect(r"\C[2]Harold\C[0] gave you \I[64]!", tu.PATTERNS_RPGMAKER)
        self.assertEqual(len(m.tokens), 3)
        self.assertNotIn("\\C", m.text)
        self.assertEqual(tu.restore(m.text, m), r"\C[2]Harold\C[0] gave you \I[64]!")

    def test_restore_mismatch(self):
        m = tu.protect(r"Hi \N[1]!", tu.PATTERNS_RPGMAKER)
        with self.assertRaises(tu.TokenMismatch):
            tu.restore("안녕!", m)

    def test_glossary_josa(self):
        m = tu.protect("Talk to Ember Knight now", [], {"Ember Knight": "잿불 기사"})
        # 번역기가 받침을 무시하고 '를'을 붙였다고 가정
        self.assertEqual(tu.restore(m.text.replace("Talk to ", "").replace(" now", "") + "를 만나라", m),
                         "잿불 기사를 만나라")
        m2 = tu.protect("Meet Aria", [], {"Aria": "아린"})
        self.assertEqual(tu.restore("⟦G0⟧를 만나라", m2), "아린을 만나라")

    def test_bracket_josa(self):
        self.assertEqual(tu.fix_josa_brackets("검은(는) 날카롭다. 방패을(를)"), "검은 날카롭다. 방패를")
        self.assertEqual(tu.fix_josa_brackets("서울(으)로 간다"), "서울로 간다")
        self.assertEqual(tu.fix_josa_brackets("집(으)로"), "집으로")

    def test_josa_after_codes(self):
        names = {"1": "해럴드", "2": "아리아"}
        f = lambda c: names.get(re.search(r"\d+", c).group(0))  # noqa: E731
        self.assertEqual(tu.fix_josa_after_codes(r"\N[1]는 웃었다.", r"\\N\[\d+\]", f), r"\N[1]는 웃었다.")
        self.assertEqual(tu.fix_josa_after_codes(r"\N[1]은(는) 웃었다.", r"\\N\[\d+\]", f), r"\N[1]는 웃었다.")
        self.assertEqual(tu.fix_josa_after_codes(r"\N[2]을 봤다", r"\\N\[\d+\]", f), r"\N[2]를 봤다")

    def test_wrap(self):
        lines = tu.wrap("가나다 라마바 사아자 차카타 파하", 14)
        self.assertTrue(all(tu.display_units(l) <= 14 for l in lines))
        self.assertEqual(" ".join(lines), "가나다 라마바 사아자 차카타 파하")
        code = re.compile(r"\\C\[\d+\]")
        lines = tu.wrap(r"\C[2]가나다\C[0] 라마바", 6, code, lambda c: 0)
        self.assertEqual(lines, [r"\C[2]가나다\C[0]", "라마바"])


class TranslatorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cache = TranslationCache(self.tmp / "c.sqlite")

    def tearDown(self):
        self.cache.close()
        shutil.rmtree(self.tmp)

    def test_cache_and_dedupe(self):
        be = FakeBackend()
        tr = Translator(be, self.cache, Glossary(), patterns=tu.PATTERNS_RPGMAKER)
        es = [Entry("a", "Hello there, traveler."), Entry("b", "Hello there, traveler."), Entry("c", "123")]
        res = tr.translate(es)
        self.assertEqual(res["a"], "안녕하세요, 여행자님.")
        self.assertEqual(res["b"], res["a"])
        self.assertNotIn("c", res)
        calls = be.calls
        tr.translate(es)
        self.assertEqual(be.calls, calls)  # 캐시 히트

    def test_token_fallback(self):
        be = FakeBackend(drop_tokens=True)
        tr = Translator(be, self.cache, Glossary(), patterns=tu.PATTERNS_RPGMAKER)
        res = tr.translate([Entry("a", r"Take \C[2]this\C[0] sword")])
        # 토큰이 빠지면 조각 번역으로 코드 100% 보존
        self.assertIn(r"\C[2]", res["a"])
        self.assertIn(r"\C[0]", res["a"])

    def test_manual_not_overwritten(self):
        self.cache.put("Yes", "네", "choice", manual=True)
        self.cache.put("Yes", "예", "choice", "fake")
        self.assertEqual(self.cache.get("Yes", "choice"), "네")
        csvp = self.tmp / "out.csv"
        self.assertEqual(self.cache.export_csv(csvp), 1)


def make_mv_game(root: Path) -> Path:
    www = root / "www"
    (www / "js").mkdir(parents=True)
    (www / "js" / "rpg_core.js").write_text("//")
    (www / "js" / "plugins.js").write_text("var $plugins =\n[\n];\n")
    (www / "fonts").mkdir()
    (www / "fonts" / "gamefont.css").write_text('@font-face { font-family: GameFont; src: url("mplus-1m-regular.ttf"); }\n')
    d = www / "data"
    d.mkdir()
    system = {"gameTitle": "Ember Tale", "currencyUnit": "G", "elements": ["", "Fire"], "skillTypes": ["", "Magic"],
              "weaponTypes": [""], "armorTypes": [""], "equipTypes": ["", "Weapon"],
              "terms": {"basic": ["Level"], "commands": ["Fight", None], "params": ["Max HP"],
                        "messages": {"alwaysDash": "Always Dash", "obtainGold": "%1\\G found!"}}}
    (d / "System.json").write_text(json.dumps(system))
    (d / "Actors.json").write_text(json.dumps([None, {"id": 1, "name": "Harold", "nickname": "", "profile": ""},
                                                {"id": 2, "name": "Aria", "nickname": "", "profile": ""}]))
    (d / "Items.json").write_text(json.dumps([None, {"id": 1, "name": "Potion", "description": "Restores 50 HP."}]))
    long_line = "This is a fairly long line of dialogue in English text"
    lst = [{"code": 101, "indent": 0, "parameters": ["", 0, 0, 2]}]
    lst += [{"code": 401, "indent": 0, "parameters": [long_line]} for _ in range(3)]
    lst += [{"code": 101, "indent": 0, "parameters": ["", 0, 0, 2]},
            {"code": 401, "indent": 0, "parameters": [r"\N[1] meets \N[2]. Take \C[2]this\C[0] now"]},
            {"code": 102, "indent": 0, "parameters": [["Yes", "No"], 1]},
            {"code": 402, "indent": 0, "parameters": [0, "Yes"]},
            {"code": 0, "indent": 1, "parameters": []},
            {"code": 402, "indent": 0, "parameters": [1, "No"]},
            {"code": 0, "indent": 1, "parameters": []},
            {"code": 404, "indent": 0, "parameters": []},
            {"code": 101, "indent": 0, "parameters": ["", 0, 0, 2]},
            {"code": 401, "indent": 0, "parameters": ["..."]},
            {"code": 0, "indent": 0, "parameters": []}]
    for _ in range(3):
        lst[0:0] = [{"code": 101, "indent": 0, "parameters": ["", 0, 0, 2]},
                    {"code": 401, "indent": 0, "parameters": [long_line]}]
    mp = {"displayName": "Old Town", "events": [None, {"id": 1, "pages": [{"list": lst}]}]}
    (d / "Map001.json").write_text(json.dumps(mp))
    return root


class RPGMakerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.game = make_mv_game(self.tmp / "Game")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_full_cycle(self):
        h = detect_engine(self.game)
        self.assertEqual(h.name, "rpgmaker")
        self.assertFalse(h.is_mz)
        entries = h.extract()
        ids = {e.id: e for e in entries}
        self.assertIn("Map001.json|displayName", ids)
        self.assertIn("System.json|terms.messages.obtainGold", ids)
        names = h.auto_glossary(entries)
        self.assertTrue(any(e.text == "Harold" for e in names))

        cache = TranslationCache(self.tmp / "c.sqlite")
        g = Glossary()
        tr = Translator(FakeBackend(), cache, g, patterns=h.patterns)
        for e, ko in zip(names, [tr.translate([n]).get(n.id) for n in names]):
            g.auto_terms[e.text] = ko
        res = tr.translate(entries)
        font = self.tmp / "ko.ttf"
        font.write_bytes(b"\0" * 20000)
        msg = h.apply(res, font)
        self.assertIn("적용 완료", msg)

        mp = json.loads((self.game / "www/data/Map001.json").read_text(encoding="utf-8"))
        lst = mp["events"][1]["pages"][0]["list"]
        texts = [c["parameters"][0] for c in lst if c["code"] == 401]
        # 모든 401 줄이 대화창 폭 안에 들어가야 함
        from kopatch.engines.rpgmaker import units
        self.assertTrue(all(units(t) <= h._cap["plain"] for t in texts), (texts, h._cap))
        self.assertTrue(any(r"\C[2]" in t for t in texts))
        # 이름 코드 뒤 조사: Harold→해럴드(받침 없음) → '를'
        self.assertTrue(any(r"\N[1]" in t for t in texts))
        self.assertIn("...", texts)  # 번역 대상 아닌 줄은 유지
        choice = next(c for c in lst if c["code"] == 102)
        self.assertEqual(choice["parameters"][0], ["예", "아니요"])
        self.assertEqual(mp["displayName"][:1] != "O", True)
        css = (self.game / "www/fonts/gamefont.css").read_text(encoding="utf-8")
        self.assertIn("unicode-range", css)
        self.assertIn("mplus-1m-regular.ttf", css)  # 원본 폰트 유지

        # 복구
        n = h.restore()
        self.assertGreater(n, 0)
        mp2 = json.loads((self.game / "www/data/Map001.json").read_text())
        self.assertEqual(mp2["displayName"], "Old Town")
        self.assertFalse((self.game / "www/fonts/KoPatch-Korean.ttf").exists())
        self.assertNotIn("unicode-range", (self.game / "www/fonts/gamefont.css").read_text())
        cache.close()

    def test_mz_font(self):
        (self.game / "www/js/rmmz_core.js").write_text("//")
        sysf = self.game / "www/data/System.json"
        s = json.loads(sysf.read_text())
        s["advanced"] = {"fallbackFonts": "Verdana, sans-serif", "mainFontFilename": "mplus-1m-regular.woff"}
        sysf.write_text(json.dumps(s))
        h = detect_engine(self.game)
        self.assertTrue(h.is_mz)
        font = self.tmp / "ko.ttf"
        font.write_bytes(b"\0" * 20000)
        h.apply({}, font)
        s2 = json.loads(sysf.read_text(encoding="utf-8"))
        self.assertTrue(s2["advanced"]["fallbackFonts"].startswith("kopatch-ko"))
        self.assertEqual(s2["advanced"]["mainFontFilename"], "mplus-1m-regular.woff")
        pj = (self.game / "www/js/plugins.js").read_text(encoding="utf-8")
        self.assertIn("KoPatchFont", pj)
        js = pj[pj.index("["):pj.rindex("]") + 1]
        self.assertEqual(json.loads(js)[0]["name"], "KoPatchFont")


class MiscTest(unittest.TestCase):
    def test_vdf(self):
        v = parse_vdf('"libraryfolders"\n{\n "0"\n {\n  "path"  "C:\\\\Steam"\n }\n}\n')
        self.assertEqual(v["libraryfolders"]["0"]["path"], "C:\\Steam")

    def test_xunity_roundtrip(self):
        s = "a=b\nline"
        line = f"{_escape_xunity(s)}={_escape_xunity('가=나')}"
        self.assertEqual(parse_xunity_file(line), {s: "가=나"})

    def test_update_ini(self):
        out = update_ini("[Service]\nEndpoint=GoogleTranslate\n; c\n[General]\nLanguage=en\n",
                         {"Service": {"Endpoint": "CustomTranslate"}, "Custom": {"Url": "http://x"}})
        self.assertIn("Endpoint=CustomTranslate", out)
        self.assertIn("; c", out)
        self.assertIn("[Custom]\nUrl=http://x", out)

    def test_glossary_file(self):
        tmp = Path(tempfile.mkdtemp())
        p = tmp / "g.txt"
        Glossary.ensure_template(p)
        p.write_text(p.read_text(encoding="utf-8") + "\n[용어]\nEmber Knight = 잿불 기사\n[말투]\nAria = 반말\n",
                     encoding="utf-8")
        g = Glossary.load(p)
        self.assertEqual(g.terms["Ember Knight"], "잿불 기사")
        self.assertEqual(g.tones["Aria"], "반말")
        shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()


class UnityServerTest(unittest.TestCase):
    def test_detect_and_server(self):
        import struct
        import urllib.parse
        import urllib.request
        from kopatch.server import TranslationServer
        tmp = Path(tempfile.mkdtemp())
        g = tmp / "MyGame"
        (g / "MyGame_Data" / "Managed").mkdir(parents=True)
        (g / "MyGame_Data" / "globalgamemanagers").write_bytes(b"\0" * 20 + b"2021.3.16f1\0" + b"\0" * 100)
        pe = bytearray(512)
        pe[0:2] = b"MZ"
        pe[0x3C:0x40] = struct.pack("<I", 0x80)
        pe[0x84:0x86] = struct.pack("<H", 0x8664)
        (g / "MyGame.exe").write_bytes(bytes(pe))
        h = detect_engine(g)
        self.assertEqual(h.name, "unity")
        self.assertEqual(h.unity_version, "2021.3.16f1")
        self.assertTrue(h.x64)
        self.assertFalse(h.il2cpp)
        cfg = h.configure(port=18799)
        self.assertIn("Endpoint=CustomTranslate", cfg.read_text())

        cache = TranslationCache(tmp / "c.sqlite")
        tr = Translator(FakeBackend(), cache, Glossary(), patterns=h.patterns)
        srv = TranslationServer(tr, 18799, gather_ms=100)
        srv.start()
        try:
            def ask(t):
                q = urllib.parse.urlencode({"from": "en", "to": "ko", "text": t})
                return urllib.request.urlopen(f"http://127.0.0.1:18799/translate?{q}", timeout=10).read().decode()
            self.assertEqual(ask("Yes"), "예")
            self.assertIn("<color=#ff0>", ask("Press <color=#ff0>Start</color> to begin"))
        finally:
            srv.stop()
        h.apply({"Yes": "예", "a=b": "가"})
        self.assertEqual(parse_xunity_file((h.tr_dir / "KoPatch.txt").read_text(encoding="utf-8")),
                         {"Yes": "예", "a=b": "가"})
        out = h.export_patch(tmp / "p.zip")
        import zipfile
        names = zipfile.ZipFile(out).namelist()
        self.assertIn("BepInEx/Translation/ko/Text/KoPatch.txt", names)
        self.assertFalse(any(n.endswith(".dll") for n in names))
        cache.close()
        shutil.rmtree(tmp)


class LLMBackendTest(unittest.TestCase):
    def test_prompt_and_parse(self):
        from kopatch.backends import llm
        from kopatch.backends.base import BatchContext, BatchItem
        sent = {}

        def fake_http(url, data=None, headers=None, **kw):
            sent.update(url=url, data=data, headers=headers)
            content = '```json\n{"1": "⟦0⟧아리아, 어서 와!", "2": "예"}\n```'
            return json.dumps({"choices": [{"message": {"content": content}}]}).encode()
        orig = llm.http_request
        llm.http_request = fake_http
        try:
            be = llm.LLMBackend("gemini", api_key="k")
            out = be.translate_batch(
                [BatchItem("⟦0⟧Welcome, Aria!", "dialogue", "Harold"), BatchItem("Yes", "choice")],
                BatchContext(glossary={"Aria": "아리아"}, tones={"Harold": "반말"}, previous=["Hi."]))
        finally:
            llm.http_request = orig
        self.assertEqual(out, ["⟦0⟧아리아, 어서 와!", "예"])
        self.assertTrue(sent["url"].endswith("/chat/completions"))
        self.assertEqual(sent["headers"]["Authorization"], "Bearer k")
        user = sent["data"]["messages"][1]["content"]
        for s in ("Aria → 아리아", "Harold: 반말", "Hi."):
            self.assertIn(s, user)


class DetectTest(unittest.TestCase):
    def test_nested_and_library(self):
        from kopatch.engines import diagnose, find_games
        tmp = Path(tempfile.mkdtemp())
        # 압축 해제로 한 단계 더 들어간 경우: Games/MyRPG/MyRPG v1.2/www/...
        make_mv_game(tmp / "Games" / "MyRPG" / "MyRPG v1.2")
        (tmp / "Games" / "Novel" / "game").mkdir(parents=True)
        (tmp / "Games" / "Novel" / "renpy").mkdir()
        (tmp / "Games" / "Unknown").mkdir()
        (tmp / "Games" / "Unknown" / "thing.exe").write_bytes(b"MZ")
        h = detect_engine(tmp / "Games" / "MyRPG")
        self.assertEqual(h.name, "rpgmaker")
        self.assertEqual(h.game_dir.name, "MyRPG v1.2")
        names = sorted(x.name for x in find_games(tmp / "Games"))
        self.assertEqual(names, ["renpy", "rpgmaker"])
        self.assertIsNone(detect_engine(tmp / "Games" / "Unknown"))
        self.assertIn("thing.exe", diagnose(tmp / "Games" / "Unknown"))
        shutil.rmtree(tmp)


def make_electron_game(root: Path) -> Path:
    from kopatch.engines import asar as asarlib
    src = root / "_src"
    (src / "dist").mkdir(parents=True)
    (src / "package.json").write_text('{"name":"ailab","main":"main.js"}')
    (src / "main.js").write_text("const {app}=require('electron'); win.loadFile('dist/index.html');")
    (src / "dist" / "index.html").write_text(
        '<!doctype html><html><head><meta charset="utf-8"><title>AI Lab</title></head><body>'
        '<button id="b" title="Start the game">Start</button><div id="d"></div>'
        '<canvas id="c" width="300" height="80"></canvas><script src="bundle.js"></script></body></html>',
        encoding="utf-8")
    (src / "dist" / "bundle.js").write_text(
        'const t={hire:"Hire Researcher",msg:"Your lab has grown!",cls:"flex items-center justify-between",'
        'k:"onClick",u:"https://x.com/a",img:"assets/bg.png",css:"0 0 4px rgba(0,0,0,.5)",fn:"return a&&b"};'
        'document.getElementById("d").textContent=t.hire;'
        'var x=document.getElementById("c").getContext("2d");x.fillText("Day "+5,10,40);'
        'window.__drawn=true;', encoding="utf-8")
    res = root / "resources"
    res.mkdir(parents=True)
    asarlib.pack(src, res / "app.asar")
    shutil.rmtree(src)
    (res / "game-assets").mkdir()
    (res / "game-assets" / "events.json").write_text(json.dumps({"e": [{"title": "Funding Round", "id": "ev_1"}]}))
    (root / "AI Lab Tycoon.exe").write_bytes(b"MZ" + b"\0" * 100)
    return root


class ElectronTest(unittest.TestCase):
    def test_asar_roundtrip(self):
        from kopatch.engines import asar as asarlib
        tmp = Path(tempfile.mkdtemp())
        (tmp / "a" / "sub").mkdir(parents=True)
        (tmp / "a" / "x.txt").write_text("hello")
        (tmp / "a" / "sub" / "y.bin").write_bytes(bytes(range(256)) * 3)
        asarlib.pack(tmp / "a", tmp / "t.asar")
        asarlib.extract(tmp / "t.asar", tmp / "b")
        self.assertEqual((tmp / "b" / "x.txt").read_text(), "hello")
        self.assertEqual((tmp / "b" / "sub" / "y.bin").read_bytes(), bytes(range(256)) * 3)
        shutil.rmtree(tmp)

    def test_looks_human(self):
        from kopatch.engines.electron import looks_human, to_template
        for s in ("Hire Researcher", "Your lab has grown!", "Start", "Funding Round", "Day {n} begins"):
            self.assertTrue(looks_human(s), s)
        for s in ("flex items-center justify-between", "onClick", "https://x.com/a", "assets/bg.png",
                  "0 0 4px rgba(0,0,0,.5)", "return a&&b", "ev_1", "utf-8", "getElementById", "useState hook"):
            self.assertFalse(looks_human(s), s)
        self.assertEqual(to_template("Day 5", "5일차"), ("Day ⟨0⟩", "⟨0⟩일차"))
        self.assertIsNone(to_template("Day 5", "다섯째 날"))

    def test_extract_apply_restore(self):
        tmp = Path(tempfile.mkdtemp())
        g = make_electron_game(tmp / "game")
        h = detect_engine(g)
        self.assertEqual(h.name, "electron")
        texts = {e.text for e in h.extract()}
        for s in ("Hire Researcher", "Your lab has grown!", "Start", "Start the game", "Funding Round", "AI Lab"):
            self.assertIn(s, texts)
        self.assertNotIn("flex items-center justify-between", texts)
        font = tmp / "ko.ttf"
        font.write_bytes(b"\0" * 20000)
        h.apply({"Start": "시작", "Hire Researcher": "연구원 고용", "Day 5": "5일차"}, font)
        res = g / "resources"
        self.assertFalse((res / "app.asar").exists())
        self.assertTrue((res / "app.asar.kopatch-orig").exists())
        html = (res / "app" / "dist" / "index.html").read_text(encoding="utf-8")
        self.assertIn('src="kopatch/kopatch.js"', html)
        self.assertLess(html.index("kopatch.js"), html.index("bundle.js"))
        d = (res / "app" / "dist" / "kopatch" / "kopatch_dict.js").read_text(encoding="utf-8")
        self.assertIn('"Day ⟨0⟩": "⟨0⟩일차"', d)
        h2 = detect_engine(g)  # 패치 후에도 다시 인식/재적용 가능
        self.assertEqual(h2.name, "electron")
        self.assertIn("Hire Researcher", {e.text for e in h2.extract()})
        h2.apply({"Start": "시작"}, None)
        self.assertGreater(h2.restore(), 0)
        self.assertTrue((res / "app.asar").exists())
        self.assertFalse((res / "app").exists())
        self.assertFalse((res / "app.asar.kopatch-orig").exists())
        shutil.rmtree(tmp)


class ElectronLauncherTest(unittest.TestCase):
    def test_integrity_fuse_means_launcher(self):
        from kopatch.engines.asar import FUSE_SENTINEL, read_fuses
        tmp = Path(tempfile.mkdtemp())
        g = make_electron_game(tmp / "game")
        exe = g / "AI Lab Tycoon.exe"
        exe.write_bytes(b"MZ" + b"\0" * 5000 + FUSE_SENTINEL + b"\x01\x0800001000" + b"\0" * 100)
        self.assertEqual(read_fuses(exe)["EnableEmbeddedAsarIntegrityValidation"], "1")
        h = detect_engine(g)
        self.assertTrue(h.needs_launcher)
        msg = h.apply({"Start": "시작"}, None)
        self.assertIn("한글로 게임 실행", msg)
        self.assertTrue((g / "resources" / "app.asar").exists())   # 게임 파일은 그대로
        self.assertFalse((g / "resources" / "app").exists())
        shutil.rmtree(tmp)


class PackagingTest(unittest.TestCase):
    def test_all_resources_bundled(self):
        """kopatch/ 안의 .py 가 아닌 파일은 모두 exe 빌드 설정에 포함돼야 한다 (v0.3.0 사고 재발 방지)."""
        root = Path(__file__).resolve().parents[1]
        resources = [p for p in (root / "kopatch").rglob("*") if p.is_file() and p.suffix not in (".py", ".pyc")]
        self.assertTrue(resources)
        for cfg in (root / ".github/workflows/build.yml", root / "build_exe.bat"):
            text = cfg.read_text(encoding="utf-8").replace("\\", "/")
            for r in resources:
                self.assertIn(r.relative_to(root).as_posix(), text, f"{cfg.name} 에 {r.name} 누락")

    def test_selfcheck(self):
        try:
            import tkinter  # noqa: F401
        except ImportError:
            self.skipTest("tkinter 없는 환경")
        from kopatch.__main__ import main
        self.assertEqual(main(["selfcheck"]), 0)


class UpgradeTest(unittest.TestCase):
    def test_retranslate_only_other_engine(self):
        tmp = Path(tempfile.mkdtemp())
        cache = TranslationCache(tmp / "c.sqlite")
        cache.put("Yes", "예(구글)", "choice", "google")
        cache.put("No", "아니(사람)", "choice", "google", manual=True)
        cache.put("Hello there, traveler.", "안녕(이미 fake)", "dialogue", "fake")

        class Flaky(FakeBackend):
            def translate_batch(self, items, ctx):
                return ["" if it.text == "Potion" else FAKE.get(it.text, "x") for it in items]
        cache.put("Potion", "물약(구글)", "name", "google")
        tr = Translator(Flaky(), cache, Glossary(), upgrade=True)
        res = tr.translate([Entry("y", "Yes", "choice"), Entry("n", "No", "choice"),
                            Entry("h", "Hello there, traveler.", "dialogue"), Entry("p", "Potion", "name")])
        self.assertEqual(res["y"], "예")                 # 다른 엔진 → 다시 번역
        self.assertEqual(res["n"], "아니(사람)")         # 사람이 고친 번역 유지
        self.assertEqual(res["h"], "안녕(이미 fake)")    # 같은 엔진 → 건너뜀
        self.assertEqual(res["p"], "물약(구글)")         # 다시 번역 실패 → 기존 유지
        self.assertEqual(tr.upgraded, 1)
        # upgrade=False 면 캐시 그대로
        self.assertEqual(Translator(FakeBackend(), cache, Glossary()).translate([Entry("p", "Potion", "name")])["p"],
                         "물약(구글)")
        cache.close()
        shutil.rmtree(tmp)

    def test_template_key_and_model_choice(self):
        from kopatch.engines.electron import strings_from_js, template_key
        from kopatch.backends.llm import choose_model
        self.assertEqual(template_key("Dear ${p.name} — thank you for your interest"),
                         "Dear ⟨0⟩ — thank you for your interest")
        self.assertIsNone(template_key("${a}-${b}"))
        self.assertIsNone(template_key("translate(${x}px, ${y}px)"))
        js = 'el.textContent = `Dear ${user.name}, welcome to ${lab}!`; x=`${a}px`;'
        self.assertIn("Dear ⟨0⟩, welcome to ⟨1⟩!", list(strings_from_js(js)))
        self.assertEqual(choose_model(["models/gemini-2.0-flash", "models/gemini-3.1-flash", "models/gemini-3.1-flash-lite",
                                       "models/gemini-3.1-pro", "models/text-embedding-004"]), "gemini-3.1-flash")
        self.assertIsNone(choose_model(["gpt-x"]))


class ApiKeyTest(unittest.TestCase):
    def test_clean_key(self):
        from kopatch.backends import BackendError, clean_api_key, make_backend
        self.assertEqual(clean_api_key(" AIzaSyABC​123 \n"), "AIzaSyABC123")
        self.assertEqual(clean_api_key('"AIzaXYZ"'), "AIzaXYZ")
        with self.assertRaises(BackendError) as cm:
            make_backend("gemini", "ㅁㅑzaSyABC")
        self.assertIn("1번째 글자", str(cm.exception))


class UnityFontTest(unittest.TestCase):
    def test_tmp_font_modes_and_version(self):
        tmp = Path(tempfile.mkdtemp())
        g = tmp / "Neon"
        (g / "Neon_Data" / "Managed").mkdir(parents=True)
        (g / "Neon_Data" / "globalgamemanagers").write_bytes(b"\0" * 20 + b"6000.0.32f1\0" + b"\0" * 100)
        (g / "Neon.exe").write_bytes(b"MZ")
        h = detect_engine(g)
        self.assertEqual(h.unity_version, "6000.0.32f1")
        cfg = h.configure(port=18799).read_text()
        self.assertIn("FallbackFontTextMeshPro=Malgun Gothic", cfg)
        self.assertIn("OverrideFontTextMeshPro=\n", cfg)
        cfg = h.configure(port=18799, tmp_mode="override").read_text()
        self.assertIn("OverrideFontTextMeshPro=Malgun Gothic", cfg)
        self.assertIn("FallbackFontTextMeshPro=\n", cfg)
        self.assertEqual(cfg.count("OverrideFontTextMeshPro="), 1)   # 덮어쓰기, 중복 없음
        (g / "BepInEx" / "LogOutput.log").write_text(
            "[Info   :   BepInEx] Loading [XUnity Auto Translator 5.6.4]\n[Info:XUnity] other\n"
            "[Warning:XUnity.AutoTranslator] TextMesh Pro does not expose a compatible runtime font creation method.\n")
        log = h.font_log()
        self.assertIn("5.6.4", log)
        self.assertIn("font creation", log)
        shutil.rmtree(tmp)


class RateLimitTest(unittest.TestCase):
    def test_quota_fallback_no_split_priority(self):
        from kopatch.backends.base import QuotaExceeded, TransientError, _is_daily_quota, _retry_delay
        self.assertEqual(_retry_delay('{"error":{"details":[{"retryDelay": "34s"}]}}'), 34.0)
        self.assertTrue(_is_daily_quota('"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"'))
        self.assertFalse(_is_daily_quota('"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"'))
        tmp = Path(tempfile.mkdtemp())
        cache = TranslationCache(tmp / "c.sqlite")
        order = []

        class AI(FakeBackend):
            name = "gemini"
            is_llm = True
            batch_size = 2
            calls = 0

            def translate_batch(self, items, ctx):
                AI.calls += 1
                order.extend(it.text for it in items)
                if AI.calls == 2:
                    raise TransientError("HTTP 429 (재시도 후 실패)")
                if AI.calls >= 3:
                    raise QuotaExceeded("무료 하루 사용량을 모두 썼습니다.")
                return ["AI:" + it.text for it in items]

        class G(FakeBackend):
            name = "google"
            label = "Google"

            def translate_batch(self, items, ctx):
                return ["G:" + it.text for it in items]
        es = [Entry(f"e{i}", f"Line number {chr(65 + i)} here", "ui", priority=p)
              for i, p in enumerate([2, 2, 1, 1, 0, 0, 2])]
        tr = Translator(AI(), cache, Glossary(), fallback=G())
        res = tr.translate(es)
        self.assertEqual(order[:2], ["Line number E here", "Line number F here"])   # 화면에 나온 문장(0) 먼저
        self.assertEqual(res["e4"], "AI:Line number E here")
        self.assertNotIn("e2", res)          # 일시 오류 묶음: 쪼개지 않고 건너뜀 (호출 1번)
        self.assertEqual(AI.calls, 3)        # 쪼개서 재요청하지 않음 → 호출 수 폭증 없음
        self.assertTrue(tr.quota_hit)
        self.assertEqual(res["e0"], "G:Line number A here")    # 하루 한도 이후 Google 로 마무리
        self.assertEqual(res["e6"], "G:Line number G here")
        self.assertEqual(cache.get_entry("Line number A here", "ui")[1], "google")   # 나중에 '다시 번역' 대상
        cache.close()
        shutil.rmtree(tmp)

    def test_dev_filter_and_extract_priority(self):
        from kopatch.engines.electron import looks_dev, strings_from_js
        for dev in ("%s: Function components do not support contextType.", "Animation key already exists: ",
                    "CCW", "' + childTag + '"):
            self.assertTrue(looks_dev(dev) or dev not in set(strings_from_js(f'x="{dev}"')), dev)
        for game in ("Show me around", "I'll figure it out", "Train a new model", "click to continue", "OK", "Start"):
            self.assertFalse(looks_dev(game), game)
        js = "/* it's a comment, don't extract */ var a='Show me around'; // won't\nvar b=\"Hire Researcher\";"
        self.assertEqual(sorted(strings_from_js(js)), ["Hire Researcher", "Show me around"])
        tmp = Path(tempfile.mkdtemp())
        g = make_electron_game(tmp / "game")
        h = detect_engine(g)
        h.work.mkdir(parents=True, exist_ok=True)
        (h.work / "seen.json").write_text(json.dumps(["Hire Researcher"]))
        pr = {e.text: e.priority for e in h.extract()}
        self.assertEqual(pr["Hire Researcher"], 0)    # 화면에 나온 문장
        self.assertEqual(pr["Funding Round"], 1)      # 게임 데이터(JSON)
        self.assertEqual(pr["Your lab has grown!"], 2)  # 코드 속 문장
        shutil.rmtree(tmp)
