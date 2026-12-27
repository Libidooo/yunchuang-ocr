"""Local automation bridge for a running 芸窗 workbench. Standard library only."""

import argparse
import hashlib
import http.client
import json
import os
import re
import shutil
import sys
import tempfile
import time
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path

PORT = 8716


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


@contextmanager
def request(path, pdf=None, mode="auto"):
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=600)
    try:
        if pdf is None:
            conn.request("GET", path)
        else:
            if pdf.suffix.lower() != ".pdf" or any(c in pdf.name for c in '\r\n"\\'):
                raise ValueError("请选择文件名不含引号、反斜线或换行的 PDF")
            boundary = uuid.uuid4().hex
            head = (
                f'--{boundary}\r\nContent-Disposition: form-data; name="mode"\r\n\r\n{mode}\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="pdf"; filename="{pdf.name}"\r\n'
                "Content-Type: application/pdf\r\n\r\n"
            ).encode()
            tail = f"\r\n--{boundary}--\r\n".encode()
            with pdf.open("rb") as src:
                conn.putrequest("POST", path)
                conn.putheader("X-Guji", "local")
                conn.putheader(
                    "Content-Type", "multipart/form-data; boundary=" + boundary
                )
                conn.putheader(
                    "Content-Length",
                    str(len(head) + os.fstat(src.fileno()).st_size + len(tail)),
                )
                conn.endheaders(head)
                conn.send(src)
                conn.send(tail)
        res = conn.getresponse()
        if res.status != 200:
            raise ValueError(
                f"HTTP {res.status}: " + res.read(1024).decode(errors="replace")
            )
        yield res
    finally:
        conn.close()


def books(ids):
    with request("/status") as res:
        available = {b["id"]: b for b in json.load(res)["books"]}
    if not ids:
        return list(available.values())
    missing = set(ids) - available.keys()
    if missing:
        raise ValueError("未找到书目：" + ", ".join(sorted(missing)))
    return [available[k] for k in dict.fromkeys(ids)]


def segments(page):
    # Anchor offsets in the saved transcription, never in the normalized search copy.
    text = page["original_text"]
    cursor = 0
    line_no = 1
    readings = iter(sorted(page["readings"], key=lambda r: r["start"]))
    item = next(readings, None)
    for span in page["spans"]:
        kind = span["type"]
        prefix = {"body": "", "annotation": "【夹注：", "seal": "【印章："}[kind]
        token = prefix + span["text"] + ("】" if prefix else "")
        if not text.startswith(token, cursor):
            raise ValueError("校订原文与结构不一致：" + page["page_id"])
        start = cursor + len(prefix)
        previous = 0
        for match in re.finditer(r"[^\r\n]+", span["text"]):
            line_no += span["text"].count("\n", previous, match.start())
            previous = match.end()
            left, right = start + match.start(), start + match.end()
            search, pos, refs = [], left, []
            vector, glosses = [], []
            while item and item["start"] < right:
                at, raw = item["start"], item["raw"]
                if at < pos or at + len(raw) > right or not text.startswith(raw, at):
                    raise ValueError("考释定位不一致：" + page["page_id"])
                search.extend([text[pos:at], item["reading"] or raw])
                gloss = item.get("gloss")
                vector.extend(
                    [
                        text[pos:at],
                        (gloss["text"] or "〓") if gloss else (item["reading"] or raw),
                    ]
                )
                if gloss:
                    glosses.append(dict(**gloss, reading_id=item["id"], start=at))
                refs.append(item["id"])
                pos = at + len(raw)
                item = next(readings, None)
            search.append(text[pos:right])
            if match[0].strip():
                yield dict(
                    segment_id=f"{page['page_id']}:{left}-{right}",
                    **{
                        k: page[k]
                        for k in (
                            "page_id",
                            "book_id",
                            "source",
                            "source_page",
                            "position",
                            "n",
                            "checked",
                            "text_sha256",
                        )
                    },
                    type=kind,
                    line=line_no,
                    start=left,
                    end=right,
                    original_text=match[0],
                    search_text="".join(search),
                    reading_ids=refs,
                    vector_text="".join(vector) + text[pos:right],
                    glyph_readings=glosses,
                )
        line_no += span["text"].count("\n", previous)
        cursor += len(token)
    if cursor != len(text) or item:
        raise ValueError("校订记录不完整：" + page["page_id"])


def pack(selected, out, drafts=False, scans=False):
    if out.suffix.lower() != ".zip":
        raise ValueError("输出文件必须是 .zip")
    manifest = {
        "schema": "yunchuang.evidence/1",
        "scope": "done" if drafts else "checked",
        "scans": scans,
        "books": [],
        "pages": 0,
        "segments": 0,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        root = Path(tmp)
        with zipfile.ZipFile(root / "bundle.zip", "w", zipfile.ZIP_DEFLATED) as archive:
            with (
                (root / "pages.jsonl").open("wb") as pages,
                (root / "segments.jsonl").open("wb") as chunks,
            ):
                for book in selected:
                    key = book["id"]
                    if not re.fullmatch("[a-zA-Z0-9_-]+", key):
                        raise ValueError("书目标识无效")
                    entry = {
                        "book_id": key,
                        "source": book["name"],
                        "total": book["total"],
                        "included": 0,
                    }
                    manifest["books"].append(entry)
                    if not book["done"]:
                        continue
                    with request(f"/export/{key}/jsonl?partial=1") as res:
                        for line in res:
                            page = json.loads(line)
                            if not drafts and not page["checked"]:
                                continue
                            n = int(page["n"])
                            page["page_id"] = f"{key}:{n}"
                            page["text_sha256"] = hashlib.sha256(
                                page["original_text"].encode()
                            ).hexdigest()
                            if scans:
                                page["scan"] = f"scans/{key}/{n}.jpg"
                                with (
                                    request(f"/scan/{key}/{n}") as image,
                                    archive.open(page["scan"], "w") as dest,
                                ):
                                    shutil.copyfileobj(image, dest)
                            pages.write(encode(page))
                            entry["included"] += 1
                            manifest["pages"] += 1
                            for chunk in segments(page):
                                chunks.write(encode(chunk))
                                manifest["segments"] += 1
            if not manifest["pages"]:
                raise ValueError(
                    "没有符合范围的书影。默认只导出已核定页；如需草稿请加 --include-drafts"
                )
            for name in ("pages.jsonl", "segments.jsonl"):
                archive.write(root / name, name)
            archive.writestr("manifest.json", encode(manifest))
        os.replace(root / "bundle.zip", out)
    return dict(output=str(out), **manifest)


def main():
    parser = argparse.ArgumentParser(description="芸窗自动化接口（请先启动本地工作台）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("import", help="导入一本 PDF，返回书目 id")
    add.add_argument("pdf", type=Path)
    add.add_argument(
        "--mode", choices=["auto", "whole", "rtl", "ltr", "quad"], default="auto"
    )
    sub.add_parser("status", help="查询书目和进度").add_argument("ids", nargs="*")
    wait = sub.add_parser("wait", help="等待指定书目识别完成")
    wait.add_argument("ids", nargs="+")
    wait.add_argument("--timeout", type=int, default=86400, help="秒，默认 24 小时")
    bundle = sub.add_parser("pack", help="将已核定的校勘成果打包")
    bundle.add_argument("ids", nargs="*")
    bundle.add_argument("--all", action="store_true", help="全部书目")
    bundle.add_argument("-o", "--output", type=Path, required=True)
    bundle.add_argument(
        "--include-drafts", action="store_true", help="包含尚未核定的已识别页"
    )
    bundle.add_argument("--scans", action="store_true", help="附各幅书影 JPEG")
    args = parser.parse_args()
    if args.cmd == "import":
        with request("/upload", args.pdf, args.mode) as res:
            return json.load(res)
    if args.cmd == "pack" and bool(args.ids) == args.all:
        parser.error("请指定书目 id 或 --all，二选一")
    selected = books(args.ids)
    if args.cmd == "pack":
        return pack(selected, args.output, args.include_drafts, args.scans)
    if args.cmd == "wait":
        deadline = time.monotonic() + args.timeout
        while any(b["done"] != b["total"] for b in selected):
            if any(b["paused"] or b["failed"] for b in selected):
                raise ValueError("识别已暂停或失败，请运行 status 检查")
            if time.monotonic() >= deadline:
                raise TimeoutError("等待超时，识别任务未取消")
            time.sleep(min(3, max(0, deadline - time.monotonic())))
            selected = books(args.ids)
    return {"books": selected}


if __name__ == "__main__":
    try:
        sys.stdout.buffer.write(encode(main()))
    except (OSError, ValueError, http.client.HTTPException, KeyError) as exc:
        sys.stderr.buffer.write(encode({"error": str(exc)}))
        sys.exit(1)
