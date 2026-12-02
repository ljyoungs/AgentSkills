"""Exercise the V0.5 SQLite table layout without inventing historical metadata."""
import json
import sqlite3
from contextlib import closing
import tempfile
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from backend.app import create_app, digest


class LegacyUpgradeTest(unittest.TestCase):
    def test_old_rows_survive_repeated_startup_and_access_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.db"
            resource = Path(tmp) / "resources"
            resource.mkdir()
            (resource / "fixture.txt").write_text("Synthetic authorized attachment", encoding="utf-8")
            member_until = int(time.time()) + 3600
            with closing(sqlite3.connect(path)) as old, old:
                # These are the pre-workflow tables; no intake_records/worker_pulses.
                old.executescript("""
                    CREATE TABLE sources (id INTEGER PRIMARY KEY, name VARCHAR(160) NOT NULL UNIQUE,
                        public_url TEXT, allow_preview BOOLEAN NOT NULL, allow_member BOOLEAN NOT NULL,
                        rights_note TEXT NOT NULL);
                    CREATE TABLE intelligence (id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES sources(id),
                        external_id VARCHAR(500) NOT NULL, title VARCHAR(300) NOT NULL, summary TEXT NOT NULL,
                        content TEXT NOT NULL, category VARCHAR(100) NOT NULL, kind VARCHAR(30) NOT NULL,
                        tags JSON NOT NULL, resources JSON NOT NULL, has_tutorial BOOLEAN NOT NULL,
                        published_at INTEGER NOT NULL, status VARCHAR(20) NOT NULL, fingerprint VARCHAR(64) NOT NULL,
                        UNIQUE (source_id, external_id));
                    CREATE TABLE item_origins (item_id INTEGER PRIMARY KEY REFERENCES intelligence(id), source_url TEXT NOT NULL);
                    CREATE TABLE users (id INTEGER PRIMARY KEY, token_hash VARCHAR(64) NOT NULL UNIQUE, member_until INTEGER NOT NULL);
                    CREATE TABLE feedback (id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES intelligence(id),
                        user_id INTEGER NOT NULL REFERENCES users(id), rating INTEGER NOT NULL, comment TEXT NOT NULL,
                        experience VARCHAR(30) NOT NULL, approved BOOLEAN NOT NULL, UNIQUE(item_id,user_id));
                """)
                old.execute("INSERT INTO sources VALUES (1,?,?,?,?,?)",
                            ("Legacy synthetic source", "https://example.com/", 1, 1, "Synthetic permission fixture"))
                for item_id, status in enumerate(("published", "draft", "withdrawn"), 1):
                    old.execute("INSERT INTO intelligence VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                (item_id, 1, f"legacy-{item_id}", f"Legacy fixture {item_id}", "Reviewed historical summary",
                                 "Synthetic original full text", "Local", "case", json.dumps(["legacy"]),
                                 json.dumps([{"name": "Fixture", "file": "fixture.txt", "deliverable": True}]),
                                 1, 1234567890, status, digest(f"fixture {item_id}")))
                old.execute("INSERT INTO item_origins VALUES (1,'https://www.v2ex.com/t/123?p=1')")
                old.execute("INSERT INTO users VALUES (1,?,?)", (digest("synthetic-legacy-user-token"), member_until))
                old.execute("INSERT INTO feedback VALUES (1,1,1,4,'Synthetic old review','read',1)")
                tables = ("sources", "intelligence", "item_origins", "users", "feedback")
                before = {t: old.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in tables}

            admin = {"Authorization": "Bearer synthetic-legacy-admin-token"}
            user = {"Authorization": "Bearer synthetic-legacy-user-token"}
            for _ in range(2):
                app = create_app("sqlite:///" + path.as_posix(), "synthetic-legacy-admin-token", resource)
                with TestClient(app) as client:
                    counts = client.get("/admin/workflow/overview", headers=admin).json()["counts"]
                    self.assertEqual(counts["total"], 3)
                    self.assertEqual(counts["observed_last_24h"], 0)
                    self.assertEqual(counts["visible"], 1)
                    context = client.get("/admin/workflow/items/1/context", headers=admin).json()
                    self.assertEqual(context["channel"], "legacy")
                    self.assertIsNone(context["first_seen_at"])
                    self.assertIsNone(context["original"])
                    self.assertEqual(client.get("/intelligence").json()["total"], 1)
                    self.assertEqual(client.get("/intelligence/1").json()["score"], 4)
                    self.assertEqual(client.get("/intelligence/1/content").status_code, 403)
                    self.assertEqual(client.get("/intelligence/1/content", headers=user).json()["content"],
                                     "Synthetic original full text")
                    self.assertEqual(client.get("/intelligence/1/resources/0/download", headers=user).text,
                                     "Synthetic authorized attachment")
            with closing(sqlite3.connect(path)) as upgraded, upgraded:
                after = {t: upgraded.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in tables}
                self.assertEqual(before, after)
                records = upgraded.execute("SELECT item_id,original,first_seen_at,changed_at FROM intake_records ORDER BY item_id").fetchall()
                self.assertEqual([x[0] for x in records], [1, 2, 3])
                self.assertTrue(all(x[1] in (None, "null") and x[2] is None and x[3] is None for x in records))
                self.assertTrue(upgraded.execute("SELECT canonical_hash FROM intake_records WHERE item_id=1").fetchone()[0])


if __name__ == "__main__":
    unittest.main()
