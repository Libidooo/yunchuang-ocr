"""Update only distribution files from one pinned GitHub main revision."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parent
API = "https://api.github.com/repos/Libidooo/yunchuang-ocr/"
lock = threading.Lock()
state = {"phase": "idle"}
checked = 0


def fetch(endpoint, raw=False):
    cmd = [
        "curl",
        "-fsSL",
        "--retry",
        "2",
        "--connect-timeout",
        "10",
        "--max-time",
        "90",
    ]
    if raw:
        cmd += ["-H", "Accept: application/vnd.github.raw+json"]
    return subprocess.check_output(cmd + [API + endpoint])


def allowed(name):
    return bool(
        re.fullmatch(
            r"[A-Za-z0-9_\-一-鿿]+\.(py|html|js|css|md|command|bat|ps1|sh)|requirements\.txt|(?:manifest|chunks)\.json|docs/[\w-]+\.png|fonts/(?:HanaMin[AB]\.ttf|LICENSE\.txt)",
            name,
        )
    )


def blob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def plan():
    tree = json.loads(fetch("git/trees/main?recursive=1"))
    if tree.get("truncated") or not re.fullmatch("[a-f0-9]{40}", tree["sha"]):
        raise ValueError("版本清单不完整")
    changes = {}
    for entry in tree["tree"]:
        name = entry["path"]
        if entry["mode"] not in ("100644", "100755") or not allowed(name):
            continue
        path = ROOT / name
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("程序路径含符号链接：" + name)
        if not path.exists() or blob(path.read_bytes()) != entry["sha"]:
            changes[name] = entry
    return tree["sha"], changes


def check(force=False):
    global state, checked
    with lock:
        if state["phase"] in ("installing", "restart") or (
            not force and checked and time.monotonic() - checked < 900
        ):
            return state
        try:
            sha, changes = plan()
            state = dict(
                phase="available" if changes else "current",
                sha=sha,
                development=(ROOT / ".git").exists(),
            )
        except Exception:
            state = dict(phase="offline", message="暂时无法连接 GitHub，点击重试")
        checked = time.monotonic()
        return state


def install(sha):
    revision, changes = plan()
    if revision != sha or not changes or (ROOT / ".git").exists():
        raise ValueError("版本已变化，请重新检查更新")
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".yc-stage-") as tmp:
        stage = Path(tmp)
        for name, entry in changes.items():
            state["message"] = "下载 " + name
            data = fetch("git/blobs/" + entry["sha"], True)
            if blob(data) != entry["sha"]:
                raise ValueError("校验失败：" + name)
            if name.endswith(".py"):
                compile(data, name, "exec")
            file = stage / name
            file.parent.mkdir(exist_ok=True)
            file.write_bytes(data)
            if entry["mode"] == "100755":
                file.chmod(0o755)
        backup = Path(tempfile.mkdtemp(prefix=".yc-backup-", dir=ROOT))
        replaced = []
        try:
            for name in changes:
                target = ROOT / name
                target.parent.mkdir(exist_ok=True)
                if target.exists():
                    (backup / name).parent.mkdir(exist_ok=True)
                    shutil.copy2(target, backup / name)
                os.replace(stage / name, target)
                replaced.append(name)
            if "requirements.txt" in changes:
                state["message"] = "准备新版依赖"
                subprocess.run(
                    [sys.executable, str(ROOT / "setup_local.py"), "--deps-only"],
                    cwd=ROOT,
                    check=True,
                )
        except Exception:
            for name in reversed(replaced):
                if (backup / name).exists():
                    os.replace(backup / name, ROOT / name)
                else:
                    (ROOT / name).unlink(missing_ok=True)
            raise


def run(sha):
    global state
    try:
        install(sha)
        state = dict(phase="restart", message="正在重启")
        time.sleep(2)
        os.environ["NO_BROWSER"] = "1"
        os.execv(sys.executable, [sys.executable, str(ROOT / "app.py")])
    except Exception as exc:
        state = dict(phase="error", message="更新失败，请重试：" + str(exc)[:120])
