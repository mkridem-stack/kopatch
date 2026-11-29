"""패치 전 원본 백업 / 원상복구. 백업은 게임 폴더의 _kopatch/backup 에 저장된다."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

WORKDIR = "_kopatch"


class Backup:
    def __init__(self, game_dir: Path):
        self.root = game_dir
        self.dir = game_dir / WORKDIR / "backup"
        self.manifest_path = self.dir / "manifest.json"
        self.manifest = {"modified": [], "added": [], "renamed": []}
        if self.manifest_path.exists():
            self.manifest.update(json.loads(self.manifest_path.read_text(encoding="utf-8")))

    def _save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path.write_text(json.dumps(self.manifest, ensure_ascii=False, indent=1), encoding="utf-8")

    def before_write(self, path: Path) -> None:
        """파일을 수정/생성하기 전에 호출. 원본은 단 한 번만 백업한다."""
        if self.is_inside_added(path):
            return  # 통째로 새로 만든 폴더 안 → 복구 시 폴더째 삭제되므로 백업 불필요
        rel = path.relative_to(self.root).as_posix()
        if rel in self.manifest["modified"] or rel in self.manifest["added"]:
            return
        if path.exists():
            dst = self.dir / "files" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dst)
            self.manifest["modified"].append(rel)
        else:
            self.manifest["added"].append(rel)
        self._save()

    def write_text(self, path: Path, text: str, encoding: str = "utf-8") -> None:
        self.before_write(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding=encoding, newline="")

    def write_bytes(self, path: Path, data: bytes) -> None:
        self.before_write(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def copy_file(self, src: Path, dst: Path) -> None:
        self.before_write(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    def add_dir(self, path: Path) -> None:
        """통째로 새로 만든 폴더 (예: BepInEx). 복구 시 삭제."""
        rel = path.relative_to(self.root).as_posix() + "/"
        if rel not in self.manifest["added"]:
            self.manifest["added"].append(rel)
            self._save()

    def rename(self, src: Path, dst: Path) -> None:
        """원본 파일 이름을 바꿔 비활성화 (예: app.asar → app.asar.orig). 복구 시 되돌림."""
        pair = [src.relative_to(self.root).as_posix(), dst.relative_to(self.root).as_posix()]
        if pair not in self.manifest["renamed"]:
            src.rename(dst)
            self.manifest["renamed"].append(pair)
            self._save()

    def is_inside_added(self, path: Path) -> bool:
        rel = path.relative_to(self.root).as_posix()
        return any(a.endswith("/") and rel.startswith(a) for a in self.manifest["added"])

    @property
    def has_patch(self) -> bool:
        return bool(self.manifest["modified"] or self.manifest["added"] or self.manifest["renamed"])

    def restore(self) -> int:
        n = 0
        for rel in self.manifest["modified"]:
            src = self.dir / "files" / rel
            if src.exists():
                (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, self.root / rel)
                n += 1
        for rel in self.manifest["added"]:
            p = self.root / rel.rstrip("/")
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
                n += 1
            elif p.exists():
                p.unlink()
                n += 1
        for src, dst in reversed(self.manifest["renamed"]):
            d, sp = self.root / dst, self.root / src
            if d.exists() and not sp.exists():
                d.rename(sp)
                n += 1
        shutil.rmtree(self.dir, ignore_errors=True)
        self.manifest = {"modified": [], "added": [], "renamed": []}
        return n
