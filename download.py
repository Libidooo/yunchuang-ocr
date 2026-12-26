import hashlib
import json
import os
import shutil
import subprocess
import time
import threading
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

base = Path(__file__).resolve().parent
root = base / "weights/ocr"
files = json.loads((base / "manifest.json").read_text())


step = 32 * 1024**2
stop = threading.Event()


def saved_bytes(name):
    total = 0
    for path in root.glob(name + ".*.chunk"):
        try:
            total += path.stat().st_size
        except FileNotFoundError:  # A worker just discarded a corrupt chunk.
            continue
    return total


def report(name, size, done):
    initial = saved_bytes(name)
    start = time.monotonic()
    while True:
        count = saved_bytes(name)
        speed = max(0, count - initial) / max(0.1, time.monotonic() - start) / 1e6
        filled = min(20, count * 20 // size)
        bar = "#" * filled + "-" * (20 - filled)
        unit, scale = ("MB", 1e6) if size >= 1e6 else ("B", 1)
        print(
            f"{name} [{bar}] {100 * count / size:5.1f}%  "
            f"{count / scale:,.2f} / {size / scale:,.2f} {unit}  {speed:.2f} MB/s",
            flush=True,
        )
        if done.wait(2):
            break


def download(name):
    size, digest = files[name][:2]
    target = root / name

    def valid():
        if not target.exists() or target.stat().st_size != size:
            return False
        with target.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest() == digest

    if valid():
        print(f"已校验 · {name}，跳过下载", flush=True)
        return
    url = (
        os.getenv("MODEL_URL", "https://modelscope.ai/jzzh2004/TongGuOCR/resolve/main/")
        + name
    )
    hashes = (
        json.loads((base / "chunks.json").read_text()).get(name, [])
        if (base / "chunks.json").exists()
        else []
    )

    def get(start):
        end = min(start + step, size) - 1
        path = root / f"{name}.{start}.chunk"
        length = end - start + 1
        for attempt in range(13):
            if stop.is_set():
                raise InterruptedError()
            offset = path.stat().st_size if path.exists() else 0
            if offset == length:
                if (
                    not hashes
                    or hashlib.sha256(path.read_bytes()).hexdigest()
                    == hashes[start // step]
                ):
                    return path
                path.unlink()
                offset = 0
            if offset > length:
                path.unlink()
                offset = 0
            if attempt == 12:
                raise RuntimeError(f"{name} 下载中断，请在原目录重试")
            if attempt:
                print(
                    f"{name} 分片 {start // step + 1} 重试 {attempt}，从 {offset} 字节继续",
                    flush=True,
                )
                if stop.wait(min(30, attempt * 3)):
                    raise InterruptedError()
            with path.open("ab") as out:
                with subprocess.Popen(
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
                ) as proc:
                    while proc.poll() is None:
                        if stop.wait(0.25):
                            proc.terminate()
                            break
        raise RuntimeError(name)

    done = threading.Event()
    monitor = threading.Thread(target=report, args=(name, size, done), daemon=True)
    monitor.start()
    with ThreadPoolExecutor(12) as pool:
        try:
            parts = list(pool.map(get, range(0, size, step)))
        except BaseException:
            stop.set()
            raise
        finally:
            done.set()
            monitor.join()
    print(f"{name} 100% · {size:,} 字节 · 正在合并并校验", flush=True)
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
    try:
        for name in sorted(files, key=lambda n: files[n][0]):
            download(name)
    except KeyboardInterrupt:
        sys.exit("已暂停，下载分片已保留。")
    print("通古 OCR 权重校验通过")
