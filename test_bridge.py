import json
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from werkzeug.serving import make_server

import app
import pipeline
import scholar


class Bridge(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        data = patch.object(app, "DATA", self.root)
        data.start()
        self.addCleanup(data.stop)
        with app.db() as c:
            c.executescript(app.SCHEMA)
        server = make_server("127.0.0.1", 0, app.app, threaded=True)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        port = patch.object(pipeline, "PORT", server.server_port)
        port.start()
        self.addCleanup(port.stop)

    def cli(self, *args):
        with patch.object(sys, "argv", ["pipeline.py", *map(str, args)]):
            return pipeline.main()

    def test_evidence(self):
        pdf = self.root / "样本.pdf"
        image = Image.new("RGB", (240, 320), "white")
        image.save(pdf, save_all=True, append_images=[image])
        key = self.cli("import", pdf, "--mode", "whole")["id"]
        self.assertEqual(self.cli("status", key)["books"][0]["name"], pdf.name)
        with self.assertRaises(TimeoutError):
            self.cli("wait", key, "--timeout", 0)
        text = "𠛬峯【夹注：注】\n\n乙【印章：印】"
        with app.db() as c:
            c.execute(
                "update pages set state='done',checked=(n=1),text=?,original=?,meta=json_set(meta,'$.gap_version',1)",
                (text, text),
            )
            scholar.add(
                c,
                {"book": key, "n": 1, "text": text},
                {"start": 1, "raw": "峯", "kind": "异体字", "reading": "山峰"},
                None,
            )
        self.cli("wait", key)
        out = self.root / "证据.zip"
        result = self.cli("pack", key, "--scans", "-o", out)
        self.assertEqual(result["pages"], 1)
        with zipfile.ZipFile(out) as z:
            page = json.loads(z.read("pages.jsonl"))
            self.assertTrue(z.read(page["scan"]).startswith(b"\xff\xd8"))
            chunks = list(map(json.loads, z.read("segments.jsonl").splitlines()))
            self.assertEqual(
                [v["type"] for v in chunks], ["body", "annotation", "body", "seal"]
            )
            self.assertEqual([v["line"] for v in chunks], [1, 1, 3, 3])
            self.assertEqual(chunks[0]["search_text"], "𠛬山峰")
            self.assertEqual(chunks[0]["reading_ids"], [page["readings"][0]["id"]])
            for v in chunks:
                self.assertEqual(text[v["start"] : v["end"]], v["original_text"])
        self.assertEqual(
            self.cli("pack", "--all", "--include-drafts", "-o", out)["pages"], 2
        )
        with app.db() as c:
            c.execute("update pages set checked=0")
        with self.assertRaises(ValueError):
            self.cli("pack", key, "-o", out)
        with zipfile.ZipFile(out) as z:
            self.assertEqual(json.loads(z.read("manifest.json"))["pages"], 2)
