"""Install in the dedicated environment created by install.sh / install.ps1."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    os.chdir(Path(__file__).resolve().parent)
    if sys.prefix == sys.base_prefix:
        raise SystemExit("请使用 install.sh 或 install.ps1 安装")
    venv = Path(sys.prefix)
    mac = sys.platform == "darwin"
    default = "mps" if mac else ("cuda" if shutil.which("nvidia-smi") else "cpu")
    marker = venv / "yunchuang-install.txt"
    old = marker.read_text().split() if marker.exists() else []
    device = os.environ.get("OCR_DEVICE", old[0] if old else default)
    wheels = {"cpu": "cpu", "cuda": "cu128", "xpu": "xpu"}
    if device not in (("mps", "cpu") if mac else wheels):
        raise SystemExit("Unsupported OCR_DEVICE: " + device)
    key = (
        device + " " + hashlib.sha256(Path("requirements.txt").read_bytes()).hexdigest()
    )
    print(f"[3/5] 安装或复用 Python 依赖 · {device}", flush=True)
    if old != key.split():
        import importlib.util

        if importlib.util.find_spec("pip") is None:
            subprocess.run([sys.executable, "-m", "ensurepip"], check=True)
        pip = [sys.executable, "-m", "pip", "install", "--timeout", "180"]
        if not mac:
            backend = wheels[device]
            subprocess.run(
                pip
                + [
                    "--index-url",
                    f"https://download.pytorch.org/whl/{backend}",
                    f"torch==2.10.0+{backend}",
                    f"torchvision==0.25.0+{backend}",
                ],
                check=True,
            )
        subprocess.run(
            pip
            + [
                "--index-url",
                os.getenv("GUJI_INDEX", "https://pypi.tuna.tsinghua.edu.cn/simple"),
                "-r",
                "requirements.txt",
            ],
            check=True,
        )
        subprocess.run([sys.executable, "-m", "pip", "check"], check=True)
        marker.write_text(key)
        (venv / "installed").touch()
        if not mac:
            (venv / "backend.txt").write_text(wheels[device])
    if "--deps-only" in sys.argv:
        return
    os.environ["OCR_DEVICE"] = device
    print("[4/5] 通古 OCR · Ctrl+C 可中断，在同一目录重跑安装命令以续传", flush=True)
    subprocess.run([sys.executable, "download.py"], check=True)
    print("[5/5] 校验通过，启动本地工作台", flush=True)
    os.execv(sys.executable, [sys.executable, "launch.py"])


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, subprocess.CalledProcessError):
        sys.exit("安装或运行已停止。请保留此目录，重新执行同一命令继续。")
