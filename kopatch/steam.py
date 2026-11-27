"""설치된 스팀 게임 목록 찾기 (레지스트리 + libraryfolders.vdf + appmanifest)."""
from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass
class SteamGame:
    appid: str
    name: str
    path: Path


def parse_vdf(text: str) -> dict:
    """Valve KeyValues(텍스트 VDF) 최소 파서."""
    tokens = re.findall(r'"((?:[^"\\]|\\.)*)"|([{}])', text)
    stack: list[dict] = [{}]
    key = None
    for quoted, brace in tokens:
        if brace == "{":
            new: dict = {}
            stack[-1][key] = new
            stack.append(new)
            key = None
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        elif key is None:
            key = quoted
        else:
            stack[-1][key] = quoted.replace("\\\\", "\\")
            key = None
    return stack[0]


def steam_root() -> Path | None:
    if sys.platform == "win32":
        try:
            import winreg
            for hive, sub in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                              (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam")):
                try:
                    with winreg.OpenKey(hive, sub) as k:
                        for val in ("SteamPath", "InstallPath"):
                            try:
                                p = Path(winreg.QueryValueEx(k, val)[0])
                                if p.exists():
                                    return p
                            except OSError:
                                pass
                except OSError:
                    pass
        except ImportError:
            pass
        for guess in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"):
            if Path(guess).exists():
                return Path(guess)
    else:
        for guess in ("~/.steam/steam", "~/.local/share/Steam"):
            p = Path(os.path.expanduser(guess))
            if p.exists():
                return p
    return None


def library_folders(root: Path) -> list[Path]:
    libs = [root]
    vdf = root / "steamapps" / "libraryfolders.vdf"
    if vdf.exists():
        data = parse_vdf(vdf.read_text(encoding="utf-8", errors="replace"))
        for v in (data.get("libraryfolders") or {}).values():
            if isinstance(v, dict) and v.get("path"):
                p = Path(v["path"])
                if p not in libs:
                    libs.append(p)
    return libs


def installed_games(root: Path | None = None) -> list[SteamGame]:
    root = root or steam_root()
    if not root:
        return []
    games = []
    for lib in library_folders(root):
        apps = lib / "steamapps"
        for acf in sorted(apps.glob("appmanifest_*.acf")):
            try:
                st = parse_vdf(acf.read_text(encoding="utf-8", errors="replace")).get("AppState", {})
            except OSError:
                continue
            d = apps / "common" / st.get("installdir", "")
            if st.get("installdir") and d.is_dir():
                games.append(SteamGame(st.get("appid", ""), st.get("name", d.name), d))
    # 툴/런타임 제외
    skip = ("Steamworks", "Proton", "Steam Linux Runtime", "Redistributable", "SteamVR")
    return sorted((g for g in games if not any(s in g.name for s in skip)), key=lambda g: g.name.lower())
