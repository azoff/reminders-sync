"""The shared list: one row per item, linked to each provider's id for it."""

from __future__ import annotations

import sqlite3
import time


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path)
        self.db.executescript(
            "CREATE TABLE IF NOT EXISTS item ("
            " uid INTEGER PRIMARY KEY, title TEXT NOT NULL,"
            " parent INTEGER REFERENCES item(uid), created INTEGER NOT NULL);"
            "CREATE TABLE IF NOT EXISTS link ("
            " uid INTEGER NOT NULL REFERENCES item(uid), provider TEXT NOT NULL, ext_id TEXT NOT NULL,"
            " PRIMARY KEY (provider, ext_id), UNIQUE (uid, provider));"
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);"
        )
        # done: checked off or deleted while a provider was away; its copy there closes when it's back
        if "done" not in {r[1] for r in self.db.execute("PRAGMA table_info(item)")}:
            self.db.execute("ALTER TABLE item ADD COLUMN done TEXT")
        self.db.commit()

    def items(self) -> list[tuple[int, str, int | None]]:
        """Parents before their children."""
        return list(self.db.execute(
            "SELECT uid, title, parent FROM item WHERE done IS NULL ORDER BY parent IS NOT NULL, uid"))

    def done_items(self) -> list[tuple[int, str]]:
        return list(self.db.execute("SELECT uid, done FROM item WHERE done IS NOT NULL"))

    def set_done(self, uid: int, outcome: str) -> None:
        self.db.execute("UPDATE item SET parent = NULL WHERE parent = ?", (uid,))
        self.db.execute("UPDATE item SET done = ? WHERE uid = ?", (outcome, uid))
        self.db.commit()

    def unlink(self, uid: int, provider: str) -> None:
        self.db.execute("DELETE FROM link WHERE uid = ? AND provider = ?", (uid, provider))
        self.db.commit()

    def new(self, title: str, parent: int | None) -> int:
        cur = self.db.execute("INSERT INTO item (title, parent, created) VALUES (?, ?, ?)", (title, parent, int(time.time())))
        self.db.commit()
        return cur.lastrowid

    def set_title(self, uid: int, title: str) -> None:
        self.db.execute("UPDATE item SET title = ? WHERE uid = ?", (title, uid))
        self.db.commit()

    def drop(self, uid: int) -> None:
        self.db.execute("UPDATE item SET parent = NULL WHERE parent = ?", (uid,))
        self.db.execute("DELETE FROM link WHERE uid = ?", (uid,))
        self.db.execute("DELETE FROM item WHERE uid = ?", (uid,))
        self.db.commit()

    def links(self, uid: int) -> dict[str, str]:
        return dict(self.db.execute("SELECT provider, ext_id FROM link WHERE uid = ?", (uid,)))

    def link(self, uid: int, provider: str, ext_id: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO link VALUES (?, ?, ?)", (uid, provider, ext_id))
        self.db.commit()

    def uid_for(self, provider: str, ext_id: str) -> int | None:
        row = self.db.execute("SELECT uid FROM link WHERE provider = ? AND ext_id = ?", (provider, ext_id)).fetchone()
        return row[0] if row else None

    def get(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def put(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))
        self.db.commit()
