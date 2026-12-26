import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import app
import updater


class Maintenance(unittest.TestCase):
    def test_delete_is_scoped_and_busy_book_is_protected(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "DATA", Path(tmp)):
            a, b = "a" * 32, "b" * 32
            with app.db() as c:
                c.executescript(app.SCHEMA)
                for book, state in [(a, "paused"), (b, "running")]:
                    app.path(book).write_bytes(b"pdf")
                    c.execute("insert into books values(?,?,?,1)", (book, book, "auto"))
                    c.execute(
                        "insert into pages(book,n,state) values(?,1,?)", (book, state)
                    )
                    c.execute("insert into previous_ocr values(?,1,?)", (book, "校本"))
            client = app.app.test_client()
            headers = {"X-Guji": "local"}
            self.assertEqual(
                client.post("/delete/" + a, json={"confirm": a}).status_code, 403
            )
            self.assertEqual(
                client.post(
                    "/delete/" + a, json={"confirm": b}, headers=headers
                ).status_code,
                400,
            )
            self.assertEqual(
                client.post(
                    "/delete/" + b, json={"confirm": b}, headers=headers
                ).status_code,
                409,
            )
            self.assertEqual(
                client.post(
                    "/delete/" + a, json={"confirm": a}, headers=headers
                ).status_code,
                200,
            )
            self.assertFalse(app.path(a).exists())
            self.assertTrue(app.path(b).exists())
            with app.db() as c:
                for table in ["pages", "previous_ocr", "books"]:
                    self.assertEqual(
                        [r[0] for r in c.execute("select * from " + table)], [b]
                    )

    def test_rollback(self):
        for path in [
            "../app.py",
            "library/library.db",
            "library/records.py",
            "weights/ocr/config.json",
            ".venv/x.py",
            ".tools/uv",
        ]:
            self.assertFalse(updater.allowed(path))
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(updater, "ROOT", Path(tmp)),
            patch.object(updater, "state", {}),
        ):
            data = b"# new"
            files = {
                name: dict(sha=updater.blob(data), mode="100644")
                for name in ["app.py", "requirements.txt"]
            }
            (Path(tmp) / "app.py").write_text("# old")
            with (
                patch.object(updater, "plan", return_value=("f" * 40, files)),
                patch.object(updater, "fetch", return_value=data),
                patch.object(
                    updater.subprocess, "run", side_effect=RuntimeError("failed")
                ),
            ):
                with self.assertRaises(RuntimeError):
                    updater.install("f" * 40)
            self.assertEqual((Path(tmp) / "app.py").read_text(), "# old")
            self.assertFalse((Path(tmp) / "requirements.txt").exists())
