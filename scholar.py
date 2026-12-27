"""Local, source-anchored readings and explicit GitHub review submissions."""

import base64
import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import shutil
from pathlib import Path
import uuid

from flask import abort
from PIL import Image

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings(
 id TEXT PRIMARY KEY,book TEXT,n INTEGER,anchor TEXT,item TEXT,clip BLOB);
CREATE INDEX IF NOT EXISTS readings_leaf ON readings(book,n);
"""
REPO = "Libidooo/yunchuang-library"
REPO_ID = 1513787692
KINDS = ("异体字", "俗字", "避讳字", "造字", "合文", "未编码字", "校勘记")


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def field(data, key, limit):
    value = data.get(key, "")
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        abort(400, "字段格式或长度不正确：" + key)
    return value.strip()


def entries(c, page, history=False):
    anchor = digest(page["text"])
    result = []
    for row in c.execute(
        "select * from readings where book=? and n=?", (page["book"], page["n"])
    ):
        stale = row["anchor"] != anchor
        if stale and not history:
            continue
        item = json.loads(row["item"])
        if history:
            item["stale"] = stale
        if row["clip"]:
            item["png"] = base64.b64encode(row["clip"]).decode()
        result.append(item)
    return sorted(result, key=lambda r: r["start"])


PRIVATE = re.compile(r"[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]")


SINGLE = re.compile(r"[^\s【】][\ufe00-\ufe0f\U000e0100-\U000e01ef]?")


def private_previews(c, page, meta, render, selected=None):
    """Per occurrence only: no global meaning is assigned to a private code."""
    text = page["text"]
    import bookfonts
    import exports

    saved = {
        r["start"]: r
        for r in entries(c, page)
        if r.get("png") and (r.get("inline") or PRIVATE.fullmatch(r["raw"]))
    }
    result = [
        dict(
            start=pos,
            png=r["png"],
            box=r["box"],
            saved=True,
            inline=r.get("inline", False),
        )
        for pos, r in saved.items()
    ]
    blocks = meta.get("blocks", [])
    if (
        len(blocks) != 1
        or not re.search(r"<(?:far_)?left[|](?:far_)?up>", blocks[0].get("raw", ""))
        or text != exports.normalize(page["original"])
        or "【" in text
    ):
        return result
    lines = []
    targets = []
    start = 0
    for col, line in enumerate(text.split("\n")):
        units = re.findall(r".[\ufe00-\ufe0f\U000e0100-\U000e01ef]?", line)
        lines.append(units)
        for i, ch in enumerate(units):
            if start not in saved and (
                start == selected
                or PRIVATE.fullmatch(ch)
                or (exports.rare.fullmatch(ch) and not bookfonts.family(ch))
            ):
                targets.append((start, col, i))
            start += len(ch)
        start += 1
    if not targets:
        return result
    import layout

    image = render()
    for offset, box in layout.vertical_glyph_boxes(image, lines, targets).items():
        crop = image.crop(tuple(round(v * s) for v, s in zip(box, image.size * 2)))
        crop.thumbnail((128, 128))
        buf = io.BytesIO()
        crop.save(buf, "PNG")
        result.append(
            dict(
                start=offset,
                box=box,
                png=base64.b64encode(buf.getvalue()).decode(),
                saved=False,
            )
        )
    return result


def add(c, page, data, render):
    text = page["text"]
    start = data.get("start")
    raw = data.get("raw")
    kind = data.get("kind")
    if (
        type(start) != int
        or start < 0
        or not isinstance(raw, str)
        or not 1 <= len(raw) <= 64
        or not raw.strip()
        or not text.startswith(raw, start)
        or kind not in KINDS
        or re.search(r"[\r\n【】]", raw)
        or text[start : start + 1] in ("\ufe0e", "\ufe0f")
        or re.search(
            r"[\ufe00-\ufe0f\U000e0100-\U000e01ef]",
            text[start : start + 1] + text[start + len(raw) : start + len(raw) + 1],
        )
    ):
        abort(400, "请选中完整的字或短语，不含换行及结构标记")
    for tag in re.finditer("【(?:印章|夹注)：", text):
        if start < tag.end() and start + len(raw) > tag.start():
            abort(400, "请只选择标记内的文字")
    reading = field(data, "reading", 64)
    note = field(data, "note", 1500)
    if re.search(r"[\n\r【】]", reading):
        abort(400, "检索字请勿包含换行或结构标记")
    box = data.get("box")
    clip = None
    if box is not None:
        if (
            not isinstance(box, list)
            or len(box) != 4
            or not all(type(x) in (float, int) and 0 <= x <= 1 for x in box)
            or not 0 < box[2] - box[0] <= 0.35
            or not 0 < box[3] - box[1] <= 0.35
        ):
            abort(400, "请只框取一个字或合文，宽高不超过书影的 35%")
        image = render()
        crop = image.crop(tuple(round(v * s) for v, s in zip(box, image.size * 2)))
        if min(crop.size) < 4:
            abort(400, "字形框太小，请重新框选")
        crop.thumbnail((384, 384), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        crop.convert("RGB").save(buf, "PNG")
        clip = buf.getvalue()
    if not (reading or note or clip):
        abort(400, "请填写检索字、考释或框取字形")
    if data.get("inline") and not (clip and SINGLE.fullmatch(raw)):
        abort(400, "请先选中单个字并框取原图，再勾选行内字图")
    for other in entries(c, page):
        if other["start"] < start + len(raw) and start < other["start"] + len(
            other["raw"]
        ):
            abort(409, "选区已有记录，请先移除旧记录或更换选区")
    key = "YC-" + uuid.uuid4().hex
    item = dict(
        id=key,
        start=start,
        line=text.count("\n", 0, start) + 1,
        raw=raw,
        kind=kind,
        reading=reading,
        note=note,
        box=box,
        inline=bool(data.get("inline")),
    )
    c.execute(
        "insert into readings values(?,?,?,?,?,?)",
        (
            key,
            page["book"],
            page["n"],
            digest(text),
            json.dumps(item, ensure_ascii=False),
            clip,
        ),
    )
    return key


def replace(text, items, transform):
    for item in reversed(items):
        pos = item["start"]
        text = text[:pos] + transform(item) + text[pos + len(item["raw"]) :]
    return text


def search_text(text, items):
    return replace(text, items, lambda r: r["reading"] or r["raw"])


HAN = re.compile(r"[〇\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U00033479]")


def parallel_reading(line, index, corpus):
    """Require a unique reading with >=4 matching neighbours in another passage."""
    left, right = line[:index], line[index + 1 :]
    left = re.search(HAN.pattern + r"{0,8}$", left)[0]
    right = re.match(HAN.pattern + r"{0,8}", right)[0]
    # A gap at the edge of a transcription is not a shared character.
    left = left.lstrip("缺")
    right = right.rstrip("缺")
    for size in range(min(8, len(left) + len(right)), 3, -1):
        hits = {}
        for a in range(max(0, size - len(right)), min(len(left), size) + 1):
            prefix, suffix = left[len(left) - a :], right[: size - a]
            # Literal prefilter avoids running an unanchored regex over the book.
            anchor = max((prefix, suffix), key=len)
            pattern = re.compile(
                "(?=" + prefix + "(" + HAN.pattern + ")" + suffix + ")"
            )
            for leaf, passage in corpus:
                if anchor not in passage:
                    continue
                for match in pattern.finditer(passage):
                    if match[1] != "缺":
                        hits.setdefault(match[1], leaf)
                    if len(hits) > 1:
                        return None
        if hits:
            ch, leaf = next(iter(hits.items()))
            return dict(text=ch, source="parallel", leaf=leaf)
    return None


def annotate_images(rows):
    """Enrich export copies only. Never turn conjectures into human readings."""
    corpus = None
    known = {}
    for row in rows:
        for item in row.get("readings", []):
            if (
                item.get("png")
                and item.get("reading")
                and SINGLE.fullmatch(item["raw"])
            ):
                known.setdefault(item["png"], set()).add(item["reading"])
    for row in rows:
        for item in row.get("readings", []):
            if not (item.get("inline") and item.get("png")):
                continue
            ch = item["raw"]
            matches = known.get(item["png"], set())
            if item.get("reading"):
                gloss = dict(text=item["reading"], source="human")
            elif len(matches) == 1:
                gloss = dict(text=next(iter(matches)), source="same_crop")
            elif HAN.match(ch):
                gloss = dict(text=ch, source="transcription")
            else:
                if corpus is None:
                    corpus = [(r["n"], r["text"]) for r in rows]
                start = item["start"]
                text = row["text"]
                gloss = parallel_reading(text, start, corpus) or dict(
                    text="", source="unknown"
                )
            item["gloss"] = gloss


def vector_value(item):
    if "gloss" in item:
        return item["gloss"]["text"] or "〓"
    return item["reading"] or item["raw"]


def gloss_label(item):
    g = item["gloss"]
    if not g["text"]:
        return "〔拟释：未详〕"
    return ("〔释字：" if g["source"] == "human" else "〔拟释：") + g["text"] + "〕"


def contribution(c, page, data):
    title = field(data, "title", 150)
    if not title or not page["checked"]:
        abort(400, "请先核定本幅，并填写文献题名")
    meta = json.loads(page["meta"])
    items = entries(c, page)
    mode = data.get("scope")
    result = dict(
        schema="yunchuang/1",
        category="pages" if mode == "page" else "readings",
        source=title,
        pdf_page=meta.get("source_page", page["n"]),
        position=meta.get("position", "整页"),
        leaf=page["n"],
    )
    if mode == "page":
        result.update(
            original_text=page["text"], search_text=search_text(page["text"], items)
        )
    else:
        items = [i for i in items if i["id"] == mode]
        if not items:
            abort(409, "请重新选择有效考释")
    for item in items:
        if not data.get("images"):
            item.pop("png", None)
            item.pop("box", None)
    result["readings"] = items
    text = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if len(text.encode()) > 900000:
        abort(400, "稿件超过 900 KB，请取消附图或单独提交一条考释")
    return text


def gh_cli():
    cli = shutil.which("gh") or next(
        (
            str(p)
            for p in (
                Path.home() / ".local/bin/gh",
                Path("/opt/homebrew/bin/gh"),
                Path("/usr/local/bin/gh"),
            )
            if p.is_file()
        ),
        "gh",
    )
    return cli


def github(path, body=None):
    args = [gh_cli(), "api", "--hostname", "github.com", path]
    if body is not None:
        args += ["--input", "-"]
        if "/contents/" in path:
            args += ["--method", "PUT"]
    try:
        p = subprocess.run(
            args,
            input=json.dumps(body).encode() if body is not None else None,
            capture_output=True,
            timeout=35,
            env={**os.environ, "GH_PROMPT_DISABLED": "1"},
        )
    except (OSError, subprocess.TimeoutExpired):
        abort(503, "请检查网络，并安装 GitHub CLI，运行 gh auth login 后重试")
    if p.returncode:
        if path == "user":
            abort(403, "无法确认 GitHub 账号，请检查网络并运行 gh auth login")
        if path == "repos/" + REPO:
            abort(403, "无法进入私有共建库。请确认已接受邀请，且 gh 登录的是受邀账号。")
        abort(
            502, "GitHub 操作未完成。请检查 gh 登录和仓库授权；如已创建分支可原样重试。"
        )
    return json.loads(p.stdout)


def collaborator():
    user = github("user")["login"]
    repo = github("repos/" + REPO)
    if (
        repo.get("id") != REPO_ID
        or repo.get("private") is not True
        or repo.get("full_name") != REPO
        or not repo.get("permissions", {}).get("push")
        or not re.fullmatch("[a-zA-Z0-9-]+", user)
    ):
        abort(403, "仅限私有共建库的写入协作者，请联系库管理员核对权限。")
    return user


def upload_bundle(manifest, archive):
    sha = manifest["sha256"]
    if hashlib.sha256(archive).hexdigest() != sha:
        abort(409, "整书包已变化，请重新预览")
    tag = "book-" + sha
    repo = "repos/" + REPO
    refs = github(repo + "/git/matching-refs/tags/" + tag)
    if not any(r["ref"] == "refs/tags/" + tag for r in refs):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "book.zip"
            file.write_bytes(archive)
            try:
                result = subprocess.run(
                    [
                        gh_cli(),
                        "release",
                        "create",
                        tag,
                        str(file),
                        "--repo",
                        "github.com/" + REPO,
                        "--target",
                        "main",
                        "--prerelease",
                        "--latest=false",
                        "--title",
                        "整书 · " + manifest["title"][:90],
                        "--notes",
                        "待审成果，以 main 的 books 目录为收录依据。SHA-256: " + sha,
                    ],
                    capture_output=True,
                    timeout=1800,
                    env={**os.environ, "GH_PROMPT_DISABLED": "1"},
                )
            except (OSError, subprocess.TimeoutExpired):
                abort(503, "上传中断，请核对私有库 Releases 后重试")
            if result.returncode:
                abort(
                    502, "整书包未确认上传。请检查网络及私有库 Releases 中的同名草稿。"
                )
    release = github(repo + "/releases/tags/" + tag)
    assets = release.get("assets", [])
    if (
        len(assets) != 1
        or assets[0].get("name") != "book.zip"
        or assets[0].get("digest") != "sha256:" + sha
    ):
        abort(409, "远端整书附件校验未通过，未提交审核")


def publish(text, archive=None, account=None):
    user = collaborator()
    if account is not None and user != account:
        abort(409, "GitHub 账号已变化，请重新预览")
    record = json.loads(text)
    category = record["category"]
    label = {"books": "整书成果", "pages": "单幅校勘", "readings": "单条考释"}[category]
    if category == "books":
        upload_bundle(record, archive)
    upstream = target = "repos/" + REPO
    owner = REPO.split("/")[0]
    key = digest(text)
    branch = category + "/" + user + "-" + key[:20]
    path = f"{category}/{key}.json"
    query = upstream + f"/pulls?state=all&head={owner}:{branch}&base=main"
    previous = github(query)
    if previous:
        return previous[0]["html_url"]
    refs = github(target + "/git/matching-refs/heads/" + branch)
    ref = next((r for r in refs if r["ref"] == "refs/heads/" + branch), None)
    if not ref:
        sha = github(upstream + "/git/ref/heads/main")["object"]["sha"]
        github(target + "/git/refs", dict(ref="refs/heads/" + branch, sha=sha))
    else:
        sha = ref["object"]["sha"]
    tree = github(target + "/git/trees/" + sha + "?recursive=1")
    if tree.get("truncated"):
        abort(409, "远端清单不完整，未写入")
    if not any(entry["path"] == path for entry in tree["tree"]):
        github(
            target + "/contents/" + path,
            dict(
                branch=branch,
                message="提交" + label + " " + key[:12],
                content=base64.b64encode(text.encode()).decode(),
            ),
        )
    diff = github(upstream + f"/compare/main...{owner}:{branch}")
    files = diff.get("files", [])
    if len(files) != 1 or files[0]["filename"] != path or files[0]["status"] != "added":
        abort(409, "分支含其他改动或稿件已收录，未发起合并")
    stored = github(target + "/contents/" + path + "?ref=" + branch)
    if base64.b64decode(stored["content"]) != text.encode():
        abort(409, "远端稿件与预览不一致，已中止")
    return github(
        upstream + "/pulls",
        dict(
            title=label
            + " · "
            + record.get("title", record.get("source", ""))[:80].replace("\n", " ")
            + " · "
            + key[:12],
            head=branch,
            base="main",
            body="请复核出处、校勘状态及共享授权。"
            + (
                "\n\n[下载整书 ZIP](" + record["download"] + ")"
                if category == "books"
                else ""
            ),
        ),
    )["html_url"]
