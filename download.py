import hashlib
import json
import os
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

base = Path(__file__).resolve().parent
root = base / "weights/ocr"
files = json.loads((base / "manifest.json").read_text())


def download(name):
    size, digest = files[name]
    target = root / name

    def valid():
        if not target.exists() or target.stat().st_size != size:
            return False
        with target.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest() == digest

    if valid():
        return
    url = (
        os.getenv("MODEL_URL", "https://modelscope.ai/jzzh2004/TongGuOCR/resolve/main/")
        + name
    )
    step = 32 * 1024**2

    def get(start):
        end = min(start + step, size) - 1
        path = root / f"{name}.{start}.chunk"
        if not path.exists() or path.stat().st_size != end - start + 1:
            for attempt in range(12):
                offset = path.stat().st_size if path.exists() else 0
                if offset > end - start + 1:
                    path.unlink()
                    offset = 0
                if offset == end - start + 1:
                    break
                with path.open("ab") as out:
                    result = subprocess.run(
                        [
                            "curl",
                            "--connect-timeout",
                            "25",
                            "--max-time",
                            "1800",
                            "--speed-limit",
                            "512",
                            "--speed-time",
                            "90",
                            "-fsSL",
                            "-r",
                            f"{start + offset}-{end}",
                            url,
                        ],
                        stdout=out,
                    )
                if result.returncode == 0 and path.stat().st_size == end - start + 1:
                    break
                time.sleep(min(30, attempt * 3 + 1))
        if path.stat().st_size != end - start + 1:
            raise ValueError(path)
        print(name, start // step + 1, "/", (size + step - 1) // step, flush=True)
        return path

    with ThreadPoolExecutor(12) as pool:
        parts = list(pool.map(get, range(0, size, step)))
    tmp = root / (name + ".tmp")
    with tmp.open("wb") as out:
        for p in parts:
            with p.open("rb") as f:
                shutil.copyfileobj(f, out)
    with tmp.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            for p in parts:
                p.unlink()
            tmp.unlink()
            raise ValueError("文件校验失败，请重启重新下载 " + name)
    tmp.replace(target)
    for p in parts:
        p.unlink()


if __name__ == "__main__":
    root.mkdir(parents=True, exist_ok=True)
    for name in sorted(files, key=lambda n: files[n][0]):
        download(name)
    print("通古 OCR 权重校验通过")
