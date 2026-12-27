"""Update only distribution files from one pinned GitHub main revision."""

import hashlib
import io
import zipfile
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


REPO = "https://github.com/Libidooo/yunchuang-ocr"
VERSION = ROOT / "revision.txt"


def fetch(endpoint, raw=False):
    cmd = [
        "curl",
        "-fsSL",
        "--retry",
        "2",
        "--connect-timeout",
        "10",
        "--max-time",
        "720" if endpoint.endswith(".zip") else "30",
    ]
    if raw:
        cmd += ["-H", "Accept: application/vnd.github.raw+json"]
    url = endpoint if endpoint.startswith(REPO) else API + endpoint
    if endpoint.endswith(".zip"):
        with tempfile.TemporaryDirectory(dir=ROOT, prefix=".yc-stage-") as tmp:
            path = Path(tmp) / "update.zip"
            with subprocess.Popen(cmd + ["-o", str(path), url]) as proc:
                while proc.poll() is None:
                    if path.exists():
                        state["message"] = f"程序包 {path.stat().st_size / 1e6:.1f} MB"
                    time.sleep(0.5)
                if proc.returncode:
                    raise RuntimeError("程序包下载失败，请重试")
            return path.read_bytes()
    return subprocess.check_output(cmd + [url])


def remote_revision():
    refs = fetch(REPO + ".git/info/refs?service=git-upload-pack")
    match = re.search(rb"([a-f0-9]{40}) refs/heads/main(?:\n|\x00)", refs)
    if not match:
        raise ValueError("未找到 main 分支")
    return match[1].decode()


def archive_plan(sha):
    state["message"] = "正在下载 GitHub 程序包"
    data = fetch(REPO + "/archive/" + sha + ".zip")
    changes = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if z.comment != sha.encode():
            raise ValueError("程序包与目标提交不符")
        for item in z.infolist():
            name = item.filename.partition("/")[2]
            if not allowed(name):
                continue
            content = z.read(item)
            target = ROOT / name
            if target.is_symlink() or target.parent.is_symlink():
                raise ValueError("程序路径含符号链接")
            if not target.exists() or content != target.read_bytes():
                changes[name] = dict(
                    data=content,
                    sha=blob(content),
                    mode="100755" if item.external_attr >> 16 & 0o111 else "100644",
                )
    return sha, changes


def allowed(name):
    return bool(
        re.fullmatch(
            r"[A-Za-z0-9_\-一-鿿]+\.(py|html|js|css|md|command|bat|ps1|sh)|requirements\.txt|(?:manifest|chunks)\.json|contributions/README\.md|docs/[\w-]+\.png|fonts/(?:HanaMin[AB]\.ttf|WenJinMinchoP[023]-Regular\.ttf|WenJin-LICENSE\.md|LICENSE\.txt)",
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
            try:
                sha = remote_revision()
                if (ROOT / ".git").exists():
                    changes = (
                        subprocess.check_output(
                            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
                        ).strip()
                        != sha
                    )
                elif VERSION.is_file() and re.fullmatch(
                    "[a-f0-9]{40}", VERSION.read_text().strip()
                ):
                    changes = VERSION.read_text().strip() != sha or any(
                        not (ROOT / f"fonts/WenJinMinchoP{i}-Regular.ttf").exists()
                        for i in (0, 2, 3)
                    )
                else:
                    try:
                        sha, changes = plan()
                    except subprocess.CalledProcessError:
                        changes = True
            except (ValueError, subprocess.CalledProcessError):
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
    if not re.fullmatch("[a-f0-9]{40}", sha) or (ROOT / ".git").exists():
        raise ValueError("版本无效或是开发目录")
    try:
        revision, changes = plan()
    except subprocess.CalledProcessError:
        revision, changes = archive_plan(sha)
    if revision != sha:
        raise ValueError("版本已变化，请重新检查更新")
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".yc-stage-") as tmp:
        stage = Path(tmp)
        for name, entry in changes.items():
            state["message"] = "下载 " + name
            if "data" in entry:
                data = entry["data"]
            else:
                try:
                    data = fetch("git/blobs/" + entry["sha"], True)
                except subprocess.CalledProcessError:
                    _, archive = archive_plan(sha)
                    for key in changes:
                        changes[key]["data"] = archive[key]["data"]
                    data = changes[name]["data"]
            if blob(data) != entry["sha"]:
                raise ValueError("校验失败：" + name)
            if name.endswith(".py"):
                compile(data, name, "exec")
            file = stage / name
            file.parent.mkdir(exist_ok=True)
            file.write_bytes(data)
            if entry["mode"] == "100755":
                file.chmod(0o755)
        (stage / "revision.txt").write_text(sha + "\n")
        changes["revision.txt"] = {}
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
