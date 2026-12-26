import os
import subprocess
import sys
import urllib.request
import webbrowser
from pathlib import Path

os.chdir(Path(__file__).resolve().parent)
url = "http://127.0.0.1:" + os.getenv("GUJI_PORT", "8716")
try:
    with urllib.request.urlopen(url + "/status", timeout=2) as r:
        if b'"books"' in r.read():
            webbrowser.open(url)
            sys.exit(0)
except OSError:
    pass
import download

if not all((download.root / name).exists() for name in download.files):
    print("正在下载通古 OCR。可随时关闭并重新启动，已完成分片将被复用。", flush=True)
subprocess.run([sys.executable, "app.py"], check=True)
