from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

with ZipFile("芸窗-古籍校勘台.zip", "w", ZIP_DEFLATED) as z:
    for name in [
        "README.md",
        "revision.txt",
        "docs/cover.png",
        "docs/progress.png",
        "docs/section1.png",
        "docs/section2.png",
        "docs/section3.png",
        "setup_local.py",
        "install.sh",
        "install.ps1",
        "app.py",
        "updater.py",
        "bookfonts.py",
        "fonts/HanaMinA.ttf",
        "fonts/HanaMinB.ttf",
        "fonts/LICENSE.txt",
        "engine.py",
        "layout.py",
        "download.py",
        "manifest.json",
        "chunks.json",
        "index.html",
        "exports.py",
        "requirements.txt",
        "launch.py",
        "smoke.py",
        "test_pipeline.py",
        "test_download.py",
        "test_maintenance.py",
        "启动芸窗.command",
        "start-windows.bat",
        "使用说明.md",
    ]:
        z.write(Path(name), "芸窗/" + name)
