"""Exercise real curl ranges with a tiny local model and no external network."""

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import download


class ResumeTest(unittest.TestCase):
    def test_resume_partial_skip_valid_and_replace_corrupt(self):
        data = b"abcdefghijklmn"
        name = "model.safetensors"
        requests = []

        def digest(payload):
            return hashlib.sha256(payload).hexdigest()

        class RangeServer(BaseHTTPRequestHandler):
            def do_GET(self):
                request = self.headers["Range"]
                requests.append(request)
                start, end = map(int, request.removeprefix("bytes=").split("-"))
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
                self.end_headers()
                self.wfile.write(data[start : end + 1])

            def log_message(self, *args):
                pass

        with (
            tempfile.TemporaryDirectory() as folder,
            ThreadingHTTPServer(("127.0.0.1", 0), RangeServer) as server,
        ):
            root = Path(folder)
            hashes = [digest(data[i : i + 5]) for i in range(0, len(data), 5)]
            (root / "chunks.json").write_text(json.dumps({name: hashes}))
            for offset, payload in [(0, data[:5]), (5, data[5:7]), (10, b"xxxx")]:
                (root / f"{name}.{offset}.chunk").write_bytes(payload)
            url = f"http://127.0.0.1:{server.server_port}/"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with (
                    patch.dict(
                        os.environ,
                        MODEL_URL=url,
                        NO_PROXY="127.0.0.1",
                        no_proxy="127.0.0.1",
                    ),
                    patch.multiple(
                        download,
                        base=root,
                        root=root,
                        files={name: [len(data), digest(data)]},
                        step=5,
                        stop=threading.Event(),
                    ),
                ):
                    download.download(name)
                    download.download(name)
                self.assertEqual((root / name).read_bytes(), data)
                self.assertCountEqual(requests, ["bytes=7-9", "bytes=10-13"])
                self.assertFalse(list(root.glob("*.chunk")))
            finally:
                server.shutdown()
                thread.join()
