from functools import lru_cache
import hashlib
import io
import json
import os
import re
import sqlite3
import threading
import time
import traceback
import uuid
import webbrowser
import zipfile
from contextlib import contextmanager
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file

import engine
import exports
import layout
import updater
import scholar

INSTANCE = uuid.uuid4().hex
validation = "等待权重"
ROOT = Path(__file__).resolve().parent
DATA = Path(os.getenv("GUJI_DATA", ROOT / "library")).resolve()
DATA.mkdir(exist_ok=True, parents=True)
app = Flask(__name__)
app.config.update(
    MAX_CONTENT_LENGTH=2 * 1024**3, TRUSTED_HOSTS=["localhost", "127.0.0.1"]
)


@contextmanager
def db():
    con = sqlite3.connect(DATA / "library.db", timeout=20)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


SCHEMA = """PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS previous_ocr(book TEXT,n INT,snapshot TEXT,PRIMARY KEY(book,n));
    CREATE TABLE IF NOT EXISTS books(id TEXT PRIMARY KEY,name TEXT,mode TEXT,total INTEGER);
    CREATE TABLE IF NOT EXISTS pages(book TEXT,n INT,state TEXT DEFAULT 'queued',original TEXT DEFAULT '',text TEXT DEFAULT '',meta TEXT DEFAULT '{}',checked INT DEFAULT 0,error TEXT DEFAULT '',rev INT DEFAULT 0,priority TEXT,PRIMARY KEY(book,n));"""
SCHEMA += scholar.SCHEMA
with db() as c:
    c.executescript(SCHEMA)


def path(b):
    return DATA / (b + ".pdf")


@app.before_request
def local():
    if request.method == "POST" and request.headers.get("X-Guji") != "local":
        abort(403)


@app.errorhandler(Exception)
def error(e):
    return jsonify(error=str(e)), getattr(e, "code", 500)


@app.get("/fonts/<name>.ttf")
def local_font(name):
    from bookfonts import FONTS

    if name not in FONTS:
        abort(404)
    return send_file(FONTS[name], mimetype="font/ttf", max_age=86400)


@app.get("/")
def index():
    return send_file(ROOT / "index.html")


write_lock = threading.RLock()


@app.before_request
def guard_update():
    if request.method == "POST":
        write_lock.acquire()
        request.environ["yc.write"] = True
        if updater.state["phase"] in ("installing", "restart"):
            abort(409, "正在更新，请稍候")


@app.teardown_request
def release_write(error):
    if request.environ.pop("yc.write", False):
        write_lock.release()


@app.get("/updates")
def updates():
    return updater.check(request.args.get("check") == "1")


@app.post("/updates")
def update():
    with updater.lock:
        info = updater.state
        if info["phase"] != "available" or info.get("sha") != request.json.get("sha"):
            abort(409, "请重新检查版本")
        if info.get("development"):
            abort(409, "这是 Git 开发目录，请使用 Git 更新，避免覆盖本地改动")
        with db() as c:
            if c.execute(
                "select 1 from pages where state in ('running','queued','redo','redoing') limit 1"
            ).fetchone():
                abort(409, "请先停止识别，或等所有书目识别完成")
        updater.state = dict(phase="installing", message="正在校验更新")
        threading.Thread(target=updater.run, args=(info["sha"],), daemon=True).start()
        return updater.state


@app.post("/delete/<b>")
def delete_book(b):
    if not re.fullmatch("[0-9a-f]{32}", b) or request.json.get("confirm") != b:
        abort(400, "请确认书目")
    with db() as c:
        c.execute("begin immediate")
        if not c.execute("select 1 from books where id=?", (b,)).fetchone():
            abort(404, "书目不存在")
        if c.execute(
            "select 1 from pages where book=? and state in ('running','redo','redoing','queued')",
            (b,),
        ).fetchone():
            abort(409, "请先停止本书识别，再删除")
        for table in ("previous_ocr", "readings", "pages"):
            c.execute(f"delete from {table} where book=?", (b,))
        c.execute("delete from books where id=?", (b,))
        path(b).unlink(missing_ok=True)
    scan_gaps.cache_clear()
    return dict(ok=True)


@app.post("/upload")
def upload():
    f = request.files["pdf"]
    mode = request.form["mode"]
    b = uuid.uuid4().hex
    if mode not in (
        "auto",
        "quad",
        "whole",
        "rtl",
        "ltr",
    ) or not f.filename.lower().endswith(".pdf"):
        abort(400, "请选择 PDF")
    try:
        f.save(path(b))
        count = engine.page_count(path(b))
        if not 0 < count <= 20000:
            raise ValueError("页数不在 1–20000 范围内")
        plans = list(engine.plans(path(b), count, mode))
        count = len(plans)
    except Exception as e:
        path(b).unlink(missing_ok=True)
        abort(400, "无法阅读此 PDF，请检查文件完整性和加密状态：" + str(e))
    with db() as c:
        c.execute(
            "insert into books values(?,?,?,?)", (b, Path(f.filename).name, mode, count)
        )
        c.executemany(
            "insert into pages(book,n,meta) values(?,?,?)",
            ((b, i + 1, json.dumps(plan)) for i, plan in enumerate(plans)),
        )
    return dict(id=b)


@app.get("/status")
def status():
    with db() as c:
        books = [
            dict(r)
            for r in c.execute(
                """select b.*,sum(state='done') done,sum(state='error') failed,sum(state='paused') paused,sum(checked) checked,
                count(case when state='done' and checked=0 and priority<>'' then 1 end) priority_count,
                min(case when state='done' and checked=0 and priority<>'' then n end) priority_first,
                min(case when state='paused' then n end) first_paused,
                min(case when state<>'done' then n end) first_missing,
                min(case when state='queued' then n end) next_queued,
                sum(state in ('redo','redoing')) redoing,max(case when state in ('running','redoing') then n end) running from books b join pages p on b.id=p.book group by b.id order by b.rowid desc"""
            )
        ]
    chunks = 0
    for f in engine.root.glob("*.chunk"):
        try:
            chunks += f.stat().st_size
        except FileNotFoundError:
            pass
    return dict(
        books=books,
        instance=INSTANCE,
        ready=engine.ready(),
        validation=validation,
        progress=min(100, round(chunks / 47330869)),
    )


@lru_cache(maxsize=96)
def scan_gaps(pdf, source, box, text):
    if text.count("口") + text.count("○") < 2 or not pdf.exists():
        return text
    image = engine.render(pdf, source)
    return layout.framed_gaps(image.crop(box) if box else image, text)


def recognized(b, n, meta, text):
    return exports.normalize(
        scan_gaps(
            path(b), meta.get("source_page", n), tuple(meta.get("box") or []), text
        ),
        ocr=True,
    )


def prepared(row, initial=False):
    # Legacy rows have no standardized first draft. Never write back when viewing or exporting.
    data = dict(row)
    meta = json.loads(data["meta"])
    if initial:
        data = exports.initial_row(row)
    if not meta.get("gap_version") and (initial or not meta.get("normalized_edit")):
        if initial or not row["rev"] or row["text"] == row["original"]:
            data["text"] = recognized(row["book"], row["n"], meta, data["text"])
        else:
            # Only adapt placeholder sequences still present in the original OCR.
            data["text"] = re.sub(
                r"[口○□〓]{2,}",
                lambda m: exports.normalize(m[0], ocr=m[0] in row["original"]),
                data["text"],
            )
    data["text"] = exports.normalize(data["text"])
    return data


def priority_reason(draft, issues):
    """Evaluate the initial OCR once, using the editor's red-mark thresholds."""
    kinds = {m[1] for m in exports.tag.finditer(draft)}
    reasons = [kind for kind in ("夹注", "印章") if kind in kinds]
    flat = exports.tag.sub(r"\2", draft).replace("\n", "")
    red = {m.start() for m in re.finditer("[□�〓]", flat)}
    attention = {m.start() for m in re.finditer(r"[?？]|" + exports.rare.pattern, flat)}
    for issue in issues:
        match = re.fullmatch(r"低分词元 (.+?) · (\d+)% ｜(.*)", issue)
        if not match or int(match[2]) >= 55 or "�" in match[1]:
            continue
        token, ctx = match[1], match[3]
        # Repeated characters count only when the surrounding text picks one location.
        hits = []
        for occurrence in re.finditer(re.escape(token), flat):
            at = occurrence.start()
            weight = 0
            for candidate in re.finditer(re.escape(token), ctx):
                j = candidate.start()
                left = right = 0
                while min(j, at) > left and ctx[j - left - 1] == flat[at - left - 1]:
                    left += 1
                end = len(token)
                while (
                    j + end + right < len(ctx)
                    and at + end + right < len(flat)
                    and ctx[j + end + right] == flat[at + end + right]
                ):
                    right += 1
                weight = max(weight, left + right)
            hits.append((weight, at))
        if hits:
            best, at = max(hits)
            if (
                best >= min(1, len(ctx) - len(token))
                and sum(w == best for w, _ in hits) == 1
            ):
                group = red if int(match[2]) < 35 else attention
                group.update(range(at, at + len(token)))
    if len(red) >= 10:
        reasons.append("重点达到 10 处")
    if len(attention - red) >= 20:
        reasons.append("留意达到 20 处")
    return "、".join(reasons)


def initial_priority(row):
    return priority_reason(
        prepared(row, initial=True)["text"], json.loads(row["meta"]).get("issues", [])
    )


def index_priorities():
    # Old libraries keep their original text, saved corrections and revision numbers.
    with db() as c:
        if "priority" not in {r["name"] for r in c.execute("pragma table_info(pages)")}:
            c.execute("alter table pages add column priority text")
        if c.execute("pragma user_version").fetchone()[0] < 1:
            # Rebuild cached reasons once, including interrupted re-recognition.
            c.execute(
                "update pages set priority=null where state in ('done','redo','redoing')"
            )
            c.execute("pragma user_version=1")
        for row in c.execute(
            "select * from pages where state in ('done','redo','redoing') and priority is null"
        ):
            reason = initial_priority(row)
            c.execute(
                "update pages set priority=? where book=? and n=?",
                (reason, row["book"], row["n"]),
            )


index_priorities()


@app.get("/page/<b>/<int:n>")
def page(b, n):
    with db() as c:
        row = c.execute("select * from pages where book=? and n=?", (b, n)).fetchone()
        if not row:
            abort(404)
        meta = json.loads(row["meta"])
        # All leaves of one PDF page are consecutive; never guess by dividing n by four.
        source = meta.get("source_page", n)
        siblings = [
            dict(r)
            for r in c.execute(
                """
            select n, json_extract(meta,'$.position') position, json_extract(meta,'$.box') box
            from pages where book=? and n between ? and ?
            and coalesce(json_extract(meta,'$.source_page'),n)=? order by n
        """,
                (b, n - 3, n + 3, source),
            )
        ]
        for item in siblings:
            item["box"] = json.loads(item["box"]) if item["box"] else None
            item["position"] = exports.position(item["position"])
        last = c.execute(
            "select coalesce(json_extract(meta,'$.source_page'),n) from pages where book=? order by n desc limit 1",
            (b,),
        ).fetchone()[0]
        data = prepared(row)
        previews = []
        if row["state"] == "done":

            def render_leaf():
                image = engine.render(path(b), source)
                return image.crop(meta["box"]) if meta.get("box") else image

            try:
                previews = scholar.private_previews(
                    c, data, meta, render_leaf, request.args.get("glyph", type=int)
                )
            except Exception:
                app.logger.exception("字图预览失败，保留原码")
        return data | {
            "private_glyphs": previews,
            "previous": bool(
                c.execute(
                    "select 1 from previous_ocr where book=? and n=?", (b, n)
                ).fetchone()
            ),
            "siblings": siblings,
            "pdf_pages": last,
            "meta": meta,
            "restored": recognized(b, n, meta, row["original"]),
            "box_pattern": exports.BOX_PATTERN,
            "priority_next": c.execute(
                """select min(n) from pages where book=? and n>? and state='done'
                   and checked=0 and priority<>''""",
                (b, n),
            ).fetchone()[0],
            "pending": [
                r[0]
                for r in c.execute(
                    "select n from pages where book=? and checked=0 order by n", (b,)
                )
            ],
        }


@app.get("/scan/<b>/<int:n>")
def scan(b, n):
    with db() as c:
        row = c.execute(
            "select meta from pages where book=? and n=?", (b, n)
        ).fetchone()
        if not row:
            abort(404)
    out = io.BytesIO()
    plan = json.loads(row[0])
    im = engine.render(path(b), plan.get("source_page", n))
    if plan.get("box") and not request.args.get("full"):
        im = im.crop(plan["box"])
    im.save(out, "JPEG", quality=92)
    out.seek(0)
    return send_file(out, "image/jpeg")


@app.post("/save/<b>/<int:n>")
def save(b, n):
    d = request.json
    t = d["text"]
    if not isinstance(t, str) or len(t) > 200000:
        abort(400)
    t = exports.normalize(t)
    if not exports.valid(t):
        abort(400, "夹注、印章须逐行闭合，不可嵌套或留空")
    with db() as c:
        if not c.execute(
            "update pages set text=?,checked=?,meta=json_set(meta,'$.normalized_edit',1),rev=rev+1 where book=? and n=? and rev=? and state='done'",
            (t, int(bool(d["checked"])), b, n, d["rev"]),
        ).rowcount:
            abort(409, "页面已改变，请复制修订后刷新")
    return dict(ok=True)


# A preview belongs to one account and one exact book snapshot. Keep only the
# last ZIP in memory; the private library never receives local file paths.
book_preview = None
preview_lock = threading.Lock()


def book_snapshot(c, b, data):
    fields = {}
    for key, label in (
        ("title", "书名"),
        ("author", "作者"),
        ("publisher", "出版社"),
        ("year", "出版年代"),
    ):
        value = scholar.field(data, key, 150)
        if not value or len(value.splitlines()) != 1:
            abort(400, label + "为必填项，不详请填「未知」")
        fields[key] = value
    book = c.execute("select * from books where id=?", (b,)).fetchone()
    rows = c.execute(
        "select * from pages where book=? and state='done' order by n", (b,)
    ).fetchall()
    if (
        not book
        or not rows
        or [r["n"] for r in rows] != list(range(1, book["total"] + 1))
    ):
        abort(409, "整书尚未全部识别完成，请先补齐未完成或失败的书影。")
    rows = [prepared(r) for r in rows]
    for r in rows:
        r["readings"] = scholar.entries(c, r)
    fields.update(
        category="books",
        schema="yunchuang.book/1",
        total=len(rows),
        checked=sum(r["checked"] for r in rows),
        mode=book["mode"],
    )
    snapshot = scholar.digest(
        json.dumps([fields, rows], ensure_ascii=False, sort_keys=True)
    )
    return fields, rows, snapshot


def book_archive(fields, rows):
    import base64

    book = dict(name=fields["title"], mode=fields["mode"], id=uuid.uuid4().hex)
    scholar.annotate_images(rows)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("书目.json", json.dumps(fields, ensure_ascii=False, indent=2))
        for kind, name in [
            ("vertical", "竖排.docx"),
            ("horizontal", "横排.docx"),
            ("md", "校本.md"),
            ("jsonl", "语料.jsonl"),
            ("review", "待核对.txt"),
            ("glyphs", "生僻字报告.txt"),
        ]:
            z.writestr(name, exports.export(book, rows, kind, linked=True))
        z.writestr("模型原文.txt", exports.model_text(book, rows))
        z.writestr("校勘文字与方向标记.txt", exports.model_text(book, rows, True))
        for row in rows:
            for item in row["readings"]:
                if item.get("png"):
                    z.writestr(
                        "glyphs/" + item["id"] + ".png", base64.b64decode(item["png"])
                    )
        fields["files"] = z.namelist()
    archive = out.getvalue()
    sha = hashlib.sha256(archive).hexdigest()
    fields.update(
        sha256=sha,
        bytes=len(archive),
        download=f"https://github.com/{scholar.REPO}/releases/download/book-{sha}/book.zip",
    )
    return json.dumps(
        fields, ensure_ascii=False, sort_keys=True, indent=2
    ) + "\n", archive


@app.post("/library-access")
def library_access():
    release_write(None)
    return dict(account=scholar.collaborator())


def share_submission(b, n, data):
    global book_preview
    release_write(None)
    account = scholar.collaborator()
    action = data["action"]
    whole = data.get("scope") == "book"
    with db() as c:
        c.execute("begin")
        if whole:
            fields, rows, snapshot = book_snapshot(c, b, data)
        else:
            row = c.execute(
                "select * from pages where book=? and n=? and state='done'", (b, n)
            ).fetchone()
            if not row or row["rev"] != data.get("rev"):
                abort(409, "书影状态发生变化，请重新打开")
            payload = scholar.contribution(c, prepared(row), data)
    archive = None
    if whole:
        with preview_lock:
            if not book_preview or book_preview[:2] != (account, snapshot):
                if action != "preview":
                    abort(409, "书目、稿件或账号变化，请重新预览整书")
                book_preview = (account, snapshot, *book_archive(fields, rows))
            payload, archive = book_preview[2:]
    token = scholar.digest(account + "\n" + payload)
    if action == "preview":
        return dict(payload=payload, token=token, account=account)
    if data.get("token") != token:
        abort(409, "请重新预览并确认内容")
    if action == "inspect" and whole:
        return send_file(
            io.BytesIO(archive), as_attachment=True, download_name="book.zip"
        )
    if action != "publish" or data.get("confirmed") is not True:
        abort(409, "请重新预览并确认共享授权")
    return dict(url=scholar.publish(payload, archive, account))


@app.get("/readings/<b>/<int:n>")
@app.post("/readings/<b>/<int:n>")
def readings(b, n):
    data = request.get_json() if request.method == "POST" else {}
    action = data.get("action")
    if action in ("preview", "inspect", "publish"):
        return share_submission(b, n, data)
    with db() as c:
        if action:
            c.execute("begin immediate")
        row = c.execute("select * from pages where book=? and n=?", (b, n)).fetchone()
        if (
            not row
            or row["state"] != "done"
            or (action and data.get("rev") != row["rev"])
        ):
            abort(409, "书影状态发生变化，请重新打开")
        page = prepared(row)
        if action == "add":

            def render():
                meta = json.loads(page["meta"])
                image = engine.render(path(b), meta.get("source_page", n))
                return image.crop(meta["box"]) if meta.get("box") else image

            scholar.add(c, page, data, render)
        elif action == "remove":
            c.execute(
                "delete from readings where book=? and n=? and id=?", (b, n, data["id"])
            )
        return dict(items=scholar.entries(c, page, True), checked=bool(page["checked"]))


@app.get("/reading-search")
def reading_search():
    query = request.args.get("q", "").strip()[:64]
    with db() as c:
        items = []
        for row in c.execute(
            """select b.name,r.book,r.n,r.item,r.clip from readings r
          join books b on b.id=r.book where instr(json_extract(item,'$.raw')||' '||
          json_extract(item,'$.reading')||' '||json_extract(item,'$.note'),?)>0
          order by r.rowid desc limit 40""",
            (query,),
        ):
            item = json.loads(row["item"])
            item.update(book=row["book"], n=row["n"], source=row["name"])
            if row["clip"]:
                import base64

                item["png"] = base64.b64encode(row["clip"]).decode()
            items.append(item)
    return dict(items=items)


@app.post("/redo/<b>/<int:n>")
def redo(b, n):
    d = request.json
    for box in (d.get("exclude"), d.get("first")):
        if box is not None and not (
            isinstance(box, list)
            and len(box) == 4
            and all(type(x) in (int, float) for x in box)
            and 0 <= box[0] < box[2] <= 1
            and 0 <= box[1] < box[3] <= 1
        ):
            abort(400, "请重新框选")
    box = {"excluded": d.get("exclude"), "first_zone": d.get("first")}
    with db() as c:
        c.execute("begin immediate")
        key = (b, n)
        row = c.execute("select * from pages where book=? and n=?", key).fetchone()
        if not row or row["rev"] != d.get("rev") or row["state"] != "done":
            abort(409, "书影状态已改变，请刷新")
        if d.get("undo"):
            old = c.execute(
                "select snapshot from previous_ocr where book=? and n=?", key
            ).fetchone()
            if not old:
                abort(409, "没有可恢复的旧稿")
            snapshot = json.loads(old[0])
            snapshot["priority"] = initial_priority(snapshot)
            c.execute(
                "update pages set original=:original,text=:text,meta=:meta,checked=:checked,priority=:priority,error='',rev=rev+1 where book=:book and n=:n",
                snapshot,
            )
            c.execute("delete from previous_ocr where book=? and n=?", key)
        else:
            c.execute(
                "update pages set state='redo',rev=rev+1,error='',meta=json_set(meta,'$.redo_box',json(?)) where book=? and n=?",
                (json.dumps(box), b, n),
            )
    return dict(ok=True)


@app.post("/recognition/<b>/<action>")
def recognition(b, action):
    if action not in ("stop", "resume", "single", "range"):
        abort(404)
    with db() as c:
        c.execute("begin immediate")
        if action == "stop":
            active = c.execute(
                "select 1 from pages where book=? and state in ('running','redoing')",
                (b,),
            ).fetchone()
            changed = c.execute(
                "update pages set state='paused' where book=? and state in ('queued','running')",
                (b,),
            ).rowcount
            changed += c.execute(
                "update pages set state='done',meta=json_remove(meta,'$.redo_box') where book=? and state in ('redo','redoing')",
                (b,),
            ).rowcount
            if active:
                engine.cancel.set()
        else:
            data = request.get_json() if request.is_json else {}
            if not isinstance(data, dict):
                abort(400, "请指定书影序号")
            start = data.get("n", 1 if action == "resume" else None)
            if (
                type(start) is not int
                or not 1 <= start <= 2**63 - 1
                or not c.execute(
                    "select 1 from pages where book=? and n=?", (b, start)
                ).fetchone()
            ):
                abort(400, "书影序号超出范围")
            if action in ("single", "range"):
                end = start if action == "single" else data.get("end")
                if (
                    type(end) is not int
                    or not start <= end <= 2**63 - 1
                    or not c.execute(
                        "select 1 from pages where book=? and n=?", (b, end)
                    ).fetchone()
                ):
                    abort(400, "结束幅不能早于起始幅或超出本册范围")
                if c.execute(
                    "select 1 from pages where book=? and state in ('running','queued','redo','redoing')",
                    (b,),
                ).fetchone():
                    abort(409, "请先停止本册识别")
                changed = c.execute(
                    "update pages set state='queued',error='' where book=? and n between ? and ? and state in ('paused','error')",
                    (b, start, end),
                ).rowcount
                if not changed and action == "single":
                    abort(409, "这一幅已识别，请翻到该幅使用「重新识别本页」")
                first = c.execute(
                    "select min(n) from pages where book=? and state='queued'", (b,)
                ).fetchone()[0]
                return dict(
                    changed=changed, skipped=end - start + 1 - changed, first=first
                )
            else:
                changed = c.execute(
                    "update pages set state='queued' where book=? and n>=? and state='paused'",
                    (b, start),
                ).rowcount
    return dict(changed=changed)


@app.post("/retry/<b>")
def retry(b):
    with db() as c:
        c.execute(
            "update pages set state='queued',error='' where book=? and state='error'",
            (b,),
        )
    return dict(ok=True)


def missing_ranges(numbers):
    ranges = []
    for n in numbers:
        if ranges and ranges[-1][1] + 1 == n:
            ranges[-1][1] = n
        else:
            ranges.append([n, n])
    return "、".join(str(a) if a == b else f"{a}–{b}" for a, b in ranges)


@app.get("/export/<b>/<kind>")
@app.get("/export/<b>/<kind>/<int:start>/<int:end>")
def output(b, kind, start=None, end=None):
    initial = request.args.get("initial") == "1"
    include_model = request.args.get("model") == "1" and kind != "model"
    lines = request.args.get("lines", "keep")
    orientation = request.args.get("orientation", "both")
    if lines not in ("keep", "flow") or orientation not in (
        "vertical",
        "horizontal",
        "both",
    ):
        abort(400, "无效的排版选项")
    partial = request.args.get("partial") == "1"
    bounded = start is not None
    if bounded and (partial or b == "all" or not 1 <= start <= end):
        abort(400, "请选择单册内有效的起止书影序号")
    if partial and b == "all":
        abort(400, "已识别部分仅支持单册导出")
    if b == "all" and kind != "zip":
        abort(400, "多册请使用 ZIP")
    ext = {
        "vertical": "竖排.docx",
        "horizontal": "横排.docx",
        "md": "校本.md",
        "jsonl": "语料.jsonl",
        "review": "待核对.txt",
        "glyphs": "生僻字报告.txt",
    }
    if kind not in [*ext, "zip", "model"]:
        abort(404)
    out = io.BytesIO()
    with db() as c, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        c.execute("begin")
        books = c.execute(
            "select * from books where id=? or ?='all'", (b, b)
        ).fetchall()
        count = 0
        for book in books:
            lo, hi = (start, end) if bounded else (1, book["total"])
            if hi > book["total"]:
                abort(400, "结束幅超出本册范围")
            rows = c.execute(
                "select * from pages where book=? and n between ? and ? and state='done' order by n",
                (book["id"], lo, hi),
            ).fetchall()
            if bounded:
                done = {r["n"] for r in rows}
                missing = [n for n in range(lo, hi + 1) if n not in done]
                if missing:
                    return jsonify(
                        error=(
                            f"所选区间有 {len(missing)} 幅未完成识别：第 {missing_ranges(missing)} 幅。"
                            "请等待识别完成，或用「识别指定页」补齐后再下载。"
                        )
                    ), 409
                suffix = f"-第{lo}幅" if lo == hi else f"-第{lo}-{hi}幅"
            else:
                if not rows or (not partial and len(rows) != book["total"]):
                    continue
                suffix = f"-已识别{len(rows)}幅" if partial else ""
            if kind == "model":
                return send_file(
                    io.BytesIO(exports.model_text(book, rows)),
                    as_attachment=True,
                    download_name=Path(book["name"]).stem[:65]
                    + suffix
                    + "-模型原文.txt",
                )
            rows = [prepared(r, initial) for r in rows]
            if not initial and kind not in ("glyphs", "review"):
                for row in rows:
                    row["readings"] = scholar.entries(c, row)
                scholar.annotate_images(rows)
            count += 1
            stem = Path(book["name"]).stem[:65] + "-" + book["id"][:6] + suffix
            if initial:
                stem += "-原始识别文本"
            else:
                stem += "-校勘稿"
            if include_model:
                z.writestr(stem + "/模型原文.txt", exports.model_text(book, rows))
                if not initial:
                    z.writestr(
                        stem + "/校勘文字与方向标记.txt",
                        exports.model_text(book, rows, True),
                    )
            if kind != "zip" and not include_model:
                return send_file(
                    io.BytesIO(exports.export(book, rows, kind, lines)),
                    as_attachment=True,
                    download_name=stem + "-" + ext[kind],
                )
            for k, label in ext.items():
                if kind != "zip" and k != kind:
                    continue
                if (
                    kind == "zip"
                    and k in ("vertical", "horizontal")
                    and orientation not in ("both", k)
                ):
                    continue
                if initial and k == "review":
                    continue
                if k == "md":
                    import base64

                    for row in rows:
                        for item in row.get("readings", []):
                            if "png" in item:
                                z.writestr(
                                    stem + "/glyphs/" + item["id"] + ".png",
                                    base64.b64decode(item["png"]),
                                )
                z.writestr(
                    stem + "/" + label,
                    exports.export(book, rows, k, lines, linked=True),
                )
        if not count:
            abort(409, "本册还没有识别完成的书影" if partial else "尚无完整识别的书籍")
    out.seek(0)
    return send_file(
        out,
        as_attachment=True,
        download_name=(
            stem + ".zip"
            if partial or bounded
            else ("古籍原始识别文本.zip" if initial else "古籍校勘稿.zip")
        ),
    )


def verify_model():
    global validation
    validation = "正在校验模型"
    for name, (_, expected) in engine.files.items():
        with (engine.root / name).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise ValueError("校验失败：" + name)
    validation = "正在试识别校样"
    from smoke import run

    try:
        run()
    except RuntimeError as e:
        if str(e) not in ("未找到中文字体", "校样首尾未匹配，请检查推理输出"):
            raise
        validation = "校样未通过，请人工试读"
        return
    validation = str(engine.runtime()[1].device).upper() + " · 校样首尾匹配"


def worker():
    global validation
    if not engine.ready():
        import subprocess
        import sys

        validation = "正在下载"
        if subprocess.call([sys.executable, str(ROOT / "download.py")]):
            validation = "下载中断，关闭终端并重启续传"
            return
    try:
        verify_model()
    except Exception as e:
        traceback.print_exc()
        validation = "初始化失败，请重启：" + str(e)[:140]
        return
    with db() as c:
        c.execute("update pages set state='queued' where state='running'")
        c.execute("update pages set state='redo' where state='redoing'")
    while True:
        if not engine.ready():
            time.sleep(3)
            continue
        with db() as c:
            c.execute("begin immediate")
            job = c.execute(
                "select book,n,mode from pages join books on books.id=book where state in ('queued','redo') order by state='redo' desc,books.rowid,n limit 1"
            ).fetchone()
            if job:
                engine.cancel.clear()
                c.execute(
                    "update pages set state=case when state='redo' then 'redoing' else 'running' end where book=? and n=?",
                    tuple(job)[:2],
                )
        if not job:
            time.sleep(1)
            continue
        b, n, mode = job
        run_page(b, n, mode)


def run_page(b, n, mode):
    try:
        with db() as c:
            prev = dict(
                c.execute("select * from pages where book=? and n=?", (b, n)).fetchone()
            )
            source = json.loads(prev["meta"])
            plan = {
                k: source[k]
                for k in ("source_page", "position", "box", "source_size")
                if k in source
            }
            if prev["state"] == "redoing":
                box = source.pop("redo_box", None)
                prev["meta"] = json.dumps(source, ensure_ascii=False)
                if box:
                    plan.update({k: v for k, v in box.items() if v})
        text, meta = engine.process_leaf(path(b), n, mode, plan)
        if engine.cancel.is_set():
            return
        draft = recognized(b, n, meta, exports.structure(meta))
        meta["gap_version"] = 1
        meta["first_draft"] = draft
        with db() as c:
            c.execute("begin immediate")
            if engine.cancel.is_set():
                return
            if prev["state"] == "redoing":
                if not draft.strip():
                    raise ValueError("未识别出文字")
                c.execute(
                    "insert or replace into previous_ocr values(?,?,?)",
                    (b, n, json.dumps(prev, ensure_ascii=False)),
                )
            c.execute(
                "update pages set state='done',checked=0,error='',original=?,text=?,meta=?,priority=? where book=? and n=?",
                (
                    text,
                    draft,
                    json.dumps(meta, ensure_ascii=False),
                    priority_reason(draft, meta.get("issues", [])),
                    b,
                    n,
                ),
            )
    except engine.RecognitionStopped:
        return
    except Exception as e:
        with db() as c:
            c.execute("begin immediate")
            if engine.cancel.is_set():
                return
            traceback.print_exc()
            c.execute(
                "update pages set state=case when state='redoing' then 'done' else 'error' end,meta=json_remove(meta,'$.redo_box'),error=? where book=? and n=?",
                (str(e)[:600], b, n),
            )
        time.sleep(2)


if __name__ == "__main__":
    from waitress import create_server
    import bookfonts

    bookfonts.install_user_fonts()

    port = int(os.getenv("GUJI_PORT", "8716"))
    server = create_server(
        app, host="127.0.0.1", port=port, max_request_body_size=2 * 1024**3
    )
    threading.Thread(target=worker, daemon=True).start()
    if not os.getenv("NO_BROWSER"):
        webbrowser.open(f"http://127.0.0.1:{port}")
    server.run()
