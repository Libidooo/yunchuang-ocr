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
    if old != key.split():
        import ensurepip, importlib.util

        if importlib.util.find_spec("pip") is None:
            ensurepip.bootstrap()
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
    os.environ["OCR_DEVICE"] = device
    subprocess.run([sys.executable, "download.py"], check=True)
    os.execv(sys.executable, [sys.executable, "launch.py"])


if __name__ == "__main__":
    main()
