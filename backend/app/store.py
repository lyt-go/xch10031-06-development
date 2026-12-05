"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def _start(self, db, modules):
        """Start a transaction and pin every module's snapshot in memory."""
        db.execute("BEGIN IMMEDIATE")
        records = {module: self.read(db, module) for module in modules}
        return self.active.set((db, records))

    def _commit(self, db, records):
        db.executemany(
            "INSERT INTO modules(name, records) VALUES(?,?) "
            "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
            [
                (module, json.dumps(rows, ensure_ascii=False))
                for module, rows in records.items()
            ],
        )

    @contextmanager
    def edit(self, module):
        with self.edit_set([module]):
            yield

    @contextmanager
    def edit_set(self, modules):
        """Multi-module transaction: check-and-write across modules stays atomic.

        Every module in ``modules`` is loaded once and written back together, so
        a quota check against one ledger and a receipt written under another
        module either both land or both roll back.
        """
        wanted = {module for module in modules}
        with closing(self.connect()) as db, db:
            token = self._start(db, wanted)
            try:
                records = self.active.get()[1]
                yield
                self._commit(db, records)
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, records = active
            if module in records:
                return records[module]
            # Not pinned: read it under the active transaction so it cannot drift.
            return self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
