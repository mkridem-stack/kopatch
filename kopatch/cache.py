"""번역 메모리 (SQLite). 같은 문장은 다시 번역하지 않고, 사람이 고친 번역은 절대 덮어쓰지 않는다."""
from __future__ import annotations

import csv
import sqlite3
import threading
from pathlib import Path


class TranslationCache:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS tm (
                src TEXT NOT NULL, kind TEXT NOT NULL DEFAULT '',
                dst TEXT NOT NULL, backend TEXT, manual INTEGER DEFAULT 0,
                PRIMARY KEY (src, kind))"""
        )
        self.db.commit()

    def get(self, src: str, kind: str = "") -> str | None:
        with self._lock:
            row = self.db.execute("SELECT dst FROM tm WHERE src=? AND kind=?", (src, kind)).fetchone()
            if row is None and kind:
                row = self.db.execute("SELECT dst FROM tm WHERE src=? AND manual=1", (src,)).fetchone()
        return row[0] if row else None

    def get_entry(self, src: str, kind: str = "") -> tuple[str, str, bool] | None:
        """(번역, 번역한 엔진, 사람이 고쳤는지)"""
        with self._lock:
            row = self.db.execute("SELECT dst, backend, manual FROM tm WHERE src=? AND kind=?", (src, kind)).fetchone()
            if row is None and kind:
                row = self.db.execute("SELECT dst, backend, manual FROM tm WHERE src=? AND manual=1", (src,)).fetchone()
        return (row[0], row[1] or "", bool(row[2])) if row else None

    def put(self, src: str, dst: str, kind: str = "", backend: str = "", manual: bool = False) -> None:
        with self._lock:
            if not manual:
                row = self.db.execute("SELECT manual FROM tm WHERE src=? AND kind=?", (src, kind)).fetchone()
                if row and row[0]:
                    return
            self.db.execute(
                "INSERT OR REPLACE INTO tm (src, kind, dst, backend, manual) VALUES (?,?,?,?,?)",
                (src, kind, dst, backend, 1 if manual else 0),
            )
            self.db.commit()

    def all(self) -> dict[str, str]:
        with self._lock:
            return dict(self.db.execute("SELECT src, dst FROM tm ORDER BY manual"))

    def export_csv(self, out: Path) -> int:
        """엑셀에서 열어 검수할 수 있는 CSV로 내보내기."""
        with self._lock:
            rows = self.db.execute("SELECT src, dst, kind, manual FROM tm ORDER BY kind, src").fetchall()
        with out.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["원문", "번역", "종류", "검수완료(1)"])
            w.writerows(rows)
        return len(rows)

    def import_csv(self, src_csv: Path) -> int:
        """검수한 CSV를 다시 불러온다. 번역이 바뀐 줄이나 검수완료=1인 줄은 '수동 번역'으로 고정."""
        n = 0
        with src_csv.open(encoding="utf-8-sig", newline="") as f:
            r = csv.reader(f)
            next(r, None)
            for row in r:
                if len(row) < 2 or not row[0]:
                    continue
                src, dst = row[0], row[1]
                kind = row[2] if len(row) > 2 else ""
                manual = len(row) > 3 and row[3].strip() == "1"
                old = self.get(src, kind)
                if manual or (old is not None and old != dst):
                    self.put(src, dst, kind, "manual", manual=True)
                    n += 1
        return n

    def close(self) -> None:
        self.db.close()
