"""Electron app.asar 읽기/쓰기 (표준 라이브러리만 사용).

구조: [uint32 4][uint32 header_size] [header pickle: uint32 payload, uint32 json_len, json, pad] [파일 데이터...]
"""
from __future__ import annotations

import json
import struct
from pathlib import Path

FUSE_SENTINEL = b"dL7pKGdnNz796PbbjQWNKmHXBZaB9tsX"
FUSE_NAMES = ["RunAsNode", "EnableCookieEncryption", "EnableNodeOptionsEnvironmentVariable",
              "EnableNodeCliInspectArguments", "EnableEmbeddedAsarIntegrityValidation",
              "OnlyLoadAppFromAsar", "LoadBrowserProcessSpecificV8Snapshot", "GrantFileProtocolExtraPrivileges"]


def read_header(asar: Path) -> tuple[dict, int]:
    with asar.open("rb") as f:
        head = f.read(16)
        if len(head) < 16:
            raise ValueError("asar 파일이 너무 작습니다")
        header_size = struct.unpack("<I", head[4:8])[0]
        json_len = struct.unpack("<I", head[12:16])[0]
        header = json.loads(f.read(json_len).decode("utf-8"))
    return header, 8 + header_size


def iter_files(node: dict, prefix: str = ""):
    for name, entry in (node.get("files") or {}).items():
        path = f"{prefix}{name}"
        if "files" in entry:
            yield from iter_files(entry, path + "/")
        elif "link" not in entry:
            yield path, entry


def extract(asar: Path, out_dir: Path) -> int:
    """app.asar → 폴더. app.asar.unpacked 에 있는 파일도 함께 복사."""
    header, base = read_header(asar)
    unpacked = asar.with_name(asar.name + ".unpacked")
    n = 0
    with asar.open("rb") as f:
        for path, entry in iter_files(header):
            dst = out_dir / path
            if ".." in Path(path).parts:
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            if entry.get("unpacked"):
                src = unpacked / path
                if src.exists():
                    dst.write_bytes(src.read_bytes())
                    n += 1
                continue
            f.seek(base + int(entry["offset"]))
            dst.write_bytes(f.read(int(entry["size"])))
            if entry.get("executable"):
                dst.chmod(0o755)
            n += 1
    return n


def pack(src_dir: Path, asar: Path) -> int:
    """폴더 → app.asar (무결성 해시 없이)."""
    root: dict = {"files": {}}
    blobs: list[Path] = []
    offset = 0
    for p in sorted(src_dir.rglob("*")):
        if not p.is_file():
            continue
        parts = p.relative_to(src_dir).parts
        node = root
        for part in parts[:-1]:
            node = node["files"].setdefault(part, {"files": {}})
        size = p.stat().st_size
        node["files"][parts[-1]] = {"size": size, "offset": str(offset)}
        blobs.append(p)
        offset += size
    js = json.dumps(root, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    pad = (4 - len(js) % 4) % 4
    header_pickle = struct.pack("<II", 4 + len(js) + pad, len(js)) + js + b"\0" * pad
    with asar.open("wb") as f:
        f.write(struct.pack("<II", 4, len(header_pickle)))
        f.write(header_pickle)
        for p in blobs:
            f.write(p.read_bytes())
    return len(blobs)


def read_fuses(exe: Path) -> dict[str, str]:
    """Electron 보안 퓨즈 상태 ('0' 꺼짐, '1' 켜짐, 'r' 제거됨). 못 찾으면 빈 dict."""
    chunk = 16 * 1024 * 1024
    tail = b""
    try:
        with exe.open("rb") as f:
            while True:
                data = f.read(chunk)
                if not data:
                    return {}
                buf = tail + data
                i = buf.find(FUSE_SENTINEL)
                if i >= 0:
                    rest = buf[i + len(FUSE_SENTINEL):] + f.read(64)
                    length = rest[1]
                    wire = rest[2:2 + length].decode("ascii", "replace")
                    return {FUSE_NAMES[k] if k < len(FUSE_NAMES) else f"fuse{k}": v for k, v in enumerate(wire)}
                tail = buf[-len(FUSE_SENTINEL):]
    except (OSError, IndexError):
        return {}


def read_files(asar: Path, want) -> "iter":
    """asar 를 풀지 않고 파일 내용을 읽는다. want(path, size) 가 True 인 파일만."""
    header, base = read_header(asar)
    unpacked = asar.with_name(asar.name + ".unpacked")
    with asar.open("rb") as f:
        for path, entry in iter_files(header):
            size = int(entry.get("size", 0))
            if not want(path, size):
                continue
            if entry.get("unpacked"):
                p = unpacked / path
                if p.exists():
                    yield path, p.read_bytes()
                continue
            f.seek(base + int(entry["offset"]))
            yield path, f.read(size)
