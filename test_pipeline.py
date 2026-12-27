import io
import json
import os
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image, ImageDraw

import app
import engine


class Workflow(unittest.TestCase):
    def test_mixed_source_pages(self):
        import exports

        book = dict(id="mixed", name="残卷_23-25.pdf", mode="auto")
        rows = []
        for page, positions in enumerate(
            (("整页",), ("右", "左"), ("上右", "上左", "下右", "下左")), 1
        ):
            for pos in positions:
                rows.append(
                    dict(
                        n=len(rows) + 1,
                        checked=False,
                        original="甲\n乙",
                        text="甲\n乙",
                        meta=json.dumps(dict(source_page=page, position=pos)),
                    )
                )
        data = exports.export(book, rows, "jsonl", "flow")
        leaves = list(map(json.loads, data.splitlines()))
        self.assertEqual([r["source_page"] for r in leaves], [1, 2, 2, 3, 3, 3, 3])
        for i, leaf in enumerate(leaves, 1):
            self.assertEqual(leaf["text"], "甲乙")
            self.assertEqual([p["text"] for p in leaf["paragraphs"]], ["甲", "乙"])
            for part in leaf["paragraphs"] + leaf["spans"]:
                self.assertEqual(part["leaf"], i)
                self.assertEqual(part["source_page"], leaf["source_page"])
                self.assertEqual(part["position"], leaf["position"])

        from docx import Document

        for kind in ("vertical", "horizontal"):
            doc = Document(io.BytesIO(exports.export(book, rows, kind, "keep")))
            footers = [section.footer.paragraphs[0] for section in doc.sections]
            self.assertEqual(
                [f.text for f in footers],
                [
                    "原书第 1 页",
                    "原书第 2 页 · 右",
                    "原书第 2 页 · 左",
                    "原书第 3 页 · 右上",
                    "原书第 3 页 · 左上",
                    "原书第 3 页 · 右下",
                    "原书第 3 页 · 左下",
                ],
            )
            self.assertTrue(all(f.alignment == 1 for f in footers))
            self.assertEqual([p.text for p in doc.paragraphs], ["甲", "乙"] * 7)

    def test_user_fonts(self):
        import bookfonts

        with (
            TemporaryDirectory() as temp,
            patch("sys.platform", "darwin"),
            patch.dict(os.environ, HOME=temp, GUJI_SKIP_FONTS="1"),
        ):
            src = Path(temp) / "sample.ttf"
            src.write_bytes(b"test")
            dst = Path(temp) / "Library/Fonts/sample.ttf"
            with patch.object(bookfonts, "FONTS", {"sample": src}):
                bookfonts.install_user_fonts()
                self.assertFalse(dst.exists())
                os.environ["GUJI_SKIP_FONTS"] = "0"
                bookfonts.install_user_fonts()
                self.assertEqual(dst.read_bytes(), b"test")
                dst.write_bytes(b"existing")
                bookfonts.install_user_fonts()
                self.assertEqual(dst.read_bytes(), b"existing")

    def test_embedded_fonts(self):
        from uuid import UUID
        from docx.oxml import parse_xml
        from docx.oxml.ns import qn
        from fontTools.ttLib import TTFont
        import exports, bookfonts

        book = dict(id="test", name="字库.pdf", mode="auto")
        row = dict(
            n=1,
            checked=False,
            rev=0,
            original="甲",
            text="口〓捨報𨯳𠛬【夹注：𣱵】【印章：祖】\ue001",
            meta="{}",
        )
        self.assertIn("字库未覆盖", exports.export(book, [row], "glyphs").decode())
        markdown = exports.export(book, [row], "md").decode()
        self.assertNotIn("待核对", markdown)
        self.assertIn(row["text"], markdown)
        for direction in ("vertical", "horizontal"):
            with zipfile.ZipFile(
                io.BytesIO(exports.export(book, [row], direction))
            ) as doc:
                table = parse_xml(doc.read("word/fontTable.xml"))
                body = parse_xml(doc.read("word/document.xml"))
                self.assertIn("\ue001", "".join(body.itertext()))
                self.assertNotIn("待核对", "".join(body.itertext()))
                self.assertIn("口〓", "".join(body.itertext()))
                for chars in "祖捨報𠛬𣱵𨯳":
                    name = bookfonts.family(chars)
                    entry = next(e for e in table if e.get(qn("w:name")) == name)
                    key = UUID(
                        entry.find(qn("w:embedRegular")).get(qn("w:fontKey"))
                    ).bytes[::-1]
                    data = bytearray(
                        doc.read(f"word/fonts/{bookfonts.FONTS[name].stem}.odttf")
                    )
                    for i in range(32):
                        data[i] ^= key[i % 16]
                    with TTFont(io.BytesIO(data)) as font:
                        for char in chars:
                            self.assertIn(ord(char), font.getBestCmap())
                            node = next(
                                e for e in body.iter(qn("w:t")) if e.text == char
                            )
                            self.assertEqual(
                                node.getparent().rPr.rFonts.get(qn("w:eastAsia")), name
                            )

    def test_glyph_report(self):
        import exports

        row = dict(
            n=4,
            checked=True,
            original="甲",
            text="口〓\n𡨜",
            meta=json.dumps(dict(source_page=2, position="上右")),
        )
        data = exports.export(
            dict(id="test", name="书.pdf", mode="auto"), [row], "glyphs", "flow"
        ).decode()
        self.assertIn("原 PDF 第 2 页 · 右上 · 书影 4 · 第 2 行 | 𡨜 | U+21A1C", data)
        self.assertIn("共 1 处", data)

    def test_placeholders(self):
        import exports, layout

        self.assertEqual(exports.normalize("□■⬜️�【缺字】口？○𡨜"), "〓〓〓〓〓口？○𡨜")
        self.assertEqual(
            exports.normalize("□□口口口口\n○口", ocr=True), "〓" * 6 + "\n〓〓"
        )
        self.assertEqual(exports.normalize("口口相传"), "口口相传")
        im = Image.new("L", (200, 440), 255)
        d = ImageDraw.Draw(im)
        for y in (18, 420):
            d.rectangle((0, y, 199, y + 1), fill=0)
        lines = ["口" + "甲" * 9] * 5
        for x in (180, 140):
            d.rectangle((x - 12, 28, x + 12, 52), outline=0, width=3)
        self.assertEqual(layout.framed_gaps(im, "\n".join(lines)).count("〓"), 2)

    def test_device(self):
        from types import SimpleNamespace as NS

        for expected in ["cuda", "xpu", "mps", "cpu"]:

            def backend(name):
                return NS(is_available=lambda: expected == name)

            torch = NS(
                cuda=backend("cuda"),
                xpu=backend("xpu"),
                backends=NS(mps=backend("mps")),
            )
            with patch.dict(os.environ, OCR_DEVICE="auto"):
                self.assertEqual(engine.choose_device(torch), expected)
            with patch.dict(os.environ, OCR_DEVICE="cpu"):
                self.assertEqual(engine.choose_device(torch), "cpu")

    def test_spans(self):
        import exports

        raw = "碑高三尺廣二尺二寸<left|far_up>闕字數難稽正書今在<left|far_up>文𡨜<right|down>下<left>闕<left|up>字"
        draft = exports.structure(dict(blocks=[dict(raw=raw)], issues=[]))
        self.assertEqual(draft.count("【夹注："), 2)
        self.assertIn("【印章：下闕】", draft)
        self.assertEqual(exports.glyphs(draft)[0]["code"], "U+21A1C")
        self.assertTrue(exports.valid(draft))
        for t in [
            "【夹注：未完",
            "【印章：】",
            "【印章：甲\n乙】",
            "【印章：【夹注：乙】】",
        ]:
            self.assertFalse(exports.valid(t))

    def test_interlinear(self):
        import exports

        raw = "甲<right|down>某<left>地<left|far_up>縣志<left|up>亦同<right|down>乙"
        self.assertEqual(
            exports.structure(dict(blocks=[dict(raw=raw)], issues=[])),
            "甲\n【夹注：某地縣志亦同】乙",
        )

    def test_layout(self):
        import layout

        for rows, cols in [(1, 1), (1, 2), (2, 2)]:
            im = Image.new("L", (cols * 410, rows * 610), 255)
            d = ImageDraw.Draw(im)
            for y in range(rows):
                for x in range(cols):
                    for i in range(10, 390, 30):
                        d.rectangle(
                            (
                                x * 410 + i,
                                y * 610 + 25,
                                x * 410 + i + 12,
                                y * 610 + 580,
                            ),
                            fill=0,
                        )
            self.assertEqual(len(layout.split(im)), rows * cols)

    def test_short_interlinear(self):
        import exports

        def read(raw):
            meta = dict(blocks=[dict(raw=raw)], issues=[])
            draft = exports.structure(meta)
            self.assertEqual(meta["blocks"][0]["raw"], raw)
            return draft

        raw = "丁子王錫爵兩<left|up>八丙申貝在寶用<left|up>作<right|down>兄<left>癸<right|down>彝十九月<left|up>惟王九祀世昌"
        self.assertEqual(
            read(raw),
            "丁子王錫爵兩\n八丙申貝在寶用\n作【夹注：兄癸】彝十九月\n惟王九祀世昌",
        )
        self.assertEqual(
            read("甲<right|down>乙<left>丙<right|down>丁"), "甲【夹注：乙丙】丁"
        )
        self.assertNotIn("夹注", read("甲<right|down>乙<left|far_up>丙<right|down>丁"))
        self.assertEqual(
            read("用作<right|down>兄<left>癸<left|far_up>彝十九月"),
            "用作【夹注：兄癸】\n彝十九月",
        )
        self.assertNotIn("夹注", read("甲<right|down>下<left>闕<right|down>丁"))

    def test_priority_rules(self):
        judge = app.priority_reason
        self.assertFalse(judge("〓" * 9 + "𣱵" * 19 + "口" * 22, []))
        self.assertTrue(judge("〓" * 10, []))
        self.assertIn("留意", judge("𣱵" * 20, []))
        self.assertFalse(judge("〓" * 9 + "甲", ["低分词元 甲 · 35% ｜甲"]))
        self.assertTrue(judge("〓" * 9 + "甲", ["低分词元 甲 · 34% ｜甲"]))
        self.assertFalse(judge("〓" * 9, ["低分词元 〓 · 12% ｜〓"]))
        draft = "？" * 19 + "甲"
        self.assertTrue(judge(draft, ["低分词元 甲 · 54% ｜甲"]))
        self.assertFalse(judge(draft, ["低分词元 甲 · 55% ｜甲"]))
        self.assertFalse(
            judge(draft, ["低分词元 甲 · 35% ｜甲", "低分词元 甲 · 34% ｜甲"])
        )
        self.assertEqual(judge("【夹注：一作乙】【印章：甲】", []), "夹注、印章")
        self.assertFalse(judge("正文", ["第 3 行偏短，核对夹注或断行"]))

    def test_priority_status(self):
        with TemporaryDirectory() as temp, patch.object(app, "DATA", Path(temp)):
            with app.db() as db:
                db.executescript(app.SCHEMA)
                db.execute("insert into books values('a','校样.pdf','auto',3)")
                for n, draft in enumerate(
                    ["〓" * 9, "【印章：甲】【夹注：乙】" + "〓" * 10, "？" * 20], 1
                ):
                    db.execute(
                        "insert into pages(book,n,state,text,meta) values ('a',?,'done',?,?)",
                        (n, draft, json.dumps(dict(first_draft=draft, gap_version=1))),
                    )
                db.execute("update pages set priority=''")
            app.index_priorities()
            cl = app.app.test_client()

            def counts():
                book = cl.get("/status").json["books"][0]
                return book["priority_count"], book["priority_first"]

            self.assertEqual(counts(), (2, 2))
            self.assertEqual(cl.get("/page/a/2").json["priority_next"], 3)
            self.assertIsNone(cl.get("/page/a/3").json["priority_next"])
            for rev, checked in enumerate([False, True, False]):
                result = cl.post(
                    "/save/a/2",
                    headers={"X-Guji": "local"},
                    json=dict(text="改后", checked=checked, rev=rev),
                )
                self.assertEqual(result.status_code, 200)
                self.assertEqual(counts(), (1, 3) if checked else (2, 2))
                self.assertEqual(
                    cl.get("/page/a/1").json["priority_next"], 3 if checked else 2
                )

    def test_partial_export(self):
        with TemporaryDirectory() as temp, patch.object(app, "DATA", Path(temp)):
            with app.db() as db:
                db.executescript(app.SCHEMA)
                db.execute("insert into books values('a','校样.pdf','auto',6)")
                for n, state in enumerate(
                    ["done", "error", "running", "done", "paused", "queued"], 1
                ):
                    db.execute(
                        "insert into pages(book,n,state,text,meta) values ('a',?,?,?,?)",
                        (
                            n,
                            state,
                            f"校稿{n}",
                            json.dumps(dict(source_page=n + 5, gap_version=1)),
                        ),
                    )
            cl = app.app.test_client()
            self.assertEqual(cl.get("/export/a/md").status_code, 409)
            self.assertEqual(cl.get("/export/all/zip").status_code, 409)
            result = cl.get("/export/a/jsonl?partial=1")
            rows = [json.loads(line) for line in result.data.splitlines()]
            self.assertEqual(
                [(r["n"], r["source_page"]) for r in rows], [(1, 6), (4, 9)]
            )
            with app.db() as db:
                db.execute("update pages set state='paused'")
            self.assertEqual(cl.get("/export/a/md?partial=1").status_code, 409)

    def test_redo_one(self):
        with (
            TemporaryDirectory() as temp,
            patch.object(app, "DATA", Path(temp)),
            patch.object(engine, "cancel", app.threading.Event()),
        ):
            with app.db() as db:
                db.executescript(app.SCHEMA)
                db.execute("insert into books values('a','甲.pdf','auto',2)")
                db.execute(
                    "insert into pages(book,n,state,text,checked,meta) values('a',1,'done','旧稿',1,?),('a',2,'paused','',0,'{}')",
                    (
                        json.dumps(
                            dict(
                                source_page=1, position="整页", blocks=[], gap_version=1
                            )
                        ),
                    ),
                )
            cl = app.app.test_client()

            def redo(**data):
                return cl.post(
                    "/redo/a/1", headers={"X-Guji": "local"}, json=data
                ).status_code

            self.assertEqual(redo(rev=0, exclude=[0, 0, 0.5, 0.5]), 200)
            self.assertEqual(redo(rev=0), 409)
            with app.db() as db:
                db.execute("update pages set state='redoing' where state='redo'")

            def recognize(im):
                self.assertEqual(im.getpixel((0, 0)), 255)
                self.assertEqual(im.getpixel((88, 88)), 0)
                return "用作<right|down>兄<left>癸<left|up>彝十九月", [], "test"

            with (
                patch.object(engine, "render", return_value=Image.new("L", (100, 100))),
                patch.object(engine, "recognize", side_effect=recognize),
                patch.object(app, "recognized", side_effect=lambda b, n, m, t: t),
            ):
                app.run_page("a", 1, "auto")
            with app.db() as db:
                self.assertEqual(
                    tuple(
                        db.execute(
                            "select text,checked from pages where n=1"
                        ).fetchone()
                    ),
                    ("用作【夹注：兄癸】\n彝十九月", 0),
                )
            self.assertEqual(redo(rev=1, undo=True), 200)
            with app.db() as db:
                self.assertEqual(
                    tuple(
                        db.execute(
                            "select text,checked from pages where n=1"
                        ).fetchone()
                    ),
                    ("旧稿", 1),
                )
                self.assertEqual(
                    db.execute("select state from pages where n=2").fetchone()[0],
                    "paused",
                )

    def test_single_and_resume_from_selected_leaf(self):
        with TemporaryDirectory() as temp, patch.object(app, "DATA", Path(temp)):
            with app.db() as db:
                db.executescript(app.SCHEMA)
                db.execute("insert into books values('a','甲.pdf','auto',5)")
                db.execute(
                    "insert into pages(book,n,state,text,checked) values('a',1,'done','校订',1)"
                )
                db.executemany(
                    "insert into pages(book,n,state) values('a',?,'paused')",
                    [(n,) for n in range(2, 6)],
                )
            cl = app.app.test_client()

            def post(action, n):
                return cl.post(
                    "/recognition/a/" + action,
                    json={"n": n},
                    headers={"X-Guji": "local"},
                )

            for bad in (0, 6, True, 1.5, None):
                self.assertEqual(post("single", bad).status_code, 400)
            self.assertEqual(post("single", 1).status_code, 409)
            self.assertEqual(post("single", 4).json["changed"], 1)
            self.assertEqual(post("single", 3).status_code, 409)
            status = cl.get("/status").json["books"][0]
            self.assertEqual(
                (status["first_paused"], status["next_queued"], status["paused"]),
                (2, 4, 3),
            )
            with app.db() as db:
                db.execute("update pages set state='done' where n=4")
            self.assertEqual(cl.get("/status").json["books"][0]["first_missing"], 2)
            self.assertEqual(post("resume", 3).json["changed"], 2)
            with app.db() as db:
                self.assertEqual(
                    [r[0] for r in db.execute("select state from pages order by n")],
                    ["done", "paused", "queued", "done", "queued"],
                )
                self.assertEqual(
                    tuple(
                        db.execute(
                            "select text,checked from pages where n=1"
                        ).fetchone()
                    ),
                    ("校订", 1),
                )

    def test_bounded_scan(self):
        with TemporaryDirectory() as temp, patch.object(app, "DATA", Path(temp)):
            with app.db() as db:
                db.executescript(app.SCHEMA)
                db.execute("insert into books values('a','甲.pdf','auto',6)")
                db.executemany(
                    "insert into pages(book,n,state) values('a',?,?)",
                    enumerate(
                        ["paused", "done", "error", "done", "paused", "paused"], 1
                    ),
                )
                db.execute("update pages set text='校订', checked=1 where n=4")
            cl = app.app.test_client()

            def scan(start, end):
                return cl.post(
                    "/recognition/a/range",
                    json={"n": start, "end": end},
                    headers={"X-Guji": "local"},
                )

            for bad in (0, 1, 7, True, 3.5, None):
                self.assertEqual(scan(2, bad).status_code, 400)
            self.assertEqual(scan(2, 2).json["changed"], 0)
            self.assertEqual(scan(2, 5).json, dict(first=3, changed=2, skipped=2))
            with app.db() as db:
                self.assertEqual(
                    [r[0] for r in db.execute("select state from pages order by n")],
                    ["paused", "done", "queued", "done", "queued", "paused"],
                )
                self.assertEqual(
                    tuple(
                        db.execute(
                            "select text,checked from pages where n=4"
                        ).fetchone()
                    ),
                    ("校订", 1),
                )

    def test_download_interval(self):
        with TemporaryDirectory() as temp, patch.object(app, "DATA", Path(temp)):
            with app.db() as db:
                db.executescript(app.SCHEMA)
                db.execute("insert into books values('a','甲.pdf','auto',8)")
                db.executemany(
                    "insert into pages(book,n,state,text) values('a',?,?,'甲')",
                    enumerate(
                        [
                            "paused",
                            "done",
                            "done",
                            "running",
                            "error",
                            "done",
                            "redo",
                            "paused",
                        ],
                        1,
                    ),
                )
            cl = app.app.test_client()
            for bounds in ("0/3", "3/2", "1/9", "2/3?partial=1"):
                self.assertEqual(cl.get("/export/a/jsonl/" + bounds).status_code, 400)
            self.assertEqual(cl.get("/export/all/zip/2/3").status_code, 400)
            for kind in ("zip", "vertical", "md", "model", "jsonl"):
                r = cl.get(f"/export/a/{kind}/2/7")
                self.assertEqual(r.status_code, 409)
                self.assertIn("4–5、7", r.json["error"])
                self.assertNotIn("Content-Disposition", r.headers)
            for bounds, expected in [("2/3", [2, 3]), ("6/6", [6])]:
                r = cl.get("/export/a/jsonl/" + bounds)
                self.assertEqual(r.status_code, 200, r.data[:200])
                self.assertEqual(
                    [json.loads(line)["n"] for line in r.data.splitlines()], expected
                )
            r = cl.get("/export/a/vertical/2/3?model=1")
            with zipfile.ZipFile(io.BytesIO(r.data)) as bundle:
                self.assertTrue(all("第2-3幅" in name for name in bundle.namelist()))
                doc = next(name for name in bundle.namelist() if name.endswith(".docx"))
                with zipfile.ZipFile(io.BytesIO(bundle.read(doc))) as word:
                    self.assertIn("原书第 2 页", word.read("word/footer1.xml").decode())
                    self.assertNotIn("word/footer3.xml", word.namelist())

    def test_stop_and_resume(self):
        with (
            TemporaryDirectory() as temp,
            patch.object(app, "DATA", Path(temp)),
            patch.object(engine, "cancel", app.threading.Event()),
        ):
            with app.db() as db:
                db.executescript(app.SCHEMA)
                db.execute("insert into books values('a','甲.pdf','auto',3)")
                db.execute("insert into books values('b','乙.pdf','auto',1)")
                db.executescript(
                    """insert into pages(book,n,state,text,checked) values('a',1,'done','校订',1),('a',2,'running','',0),('a',3,'queued','',0),('b',1,'queued','',0);"""
                )
            cl = app.app.test_client()

            def action(book, op):
                return cl.post(
                    f"/recognition/{book}/{op}", headers={"X-Guji": "local"}
                ).json["changed"]

            self.assertEqual(action("b", "stop"), 1)
            self.assertFalse(engine.cancel.is_set())
            self.assertEqual(action("b", "resume"), 1)

            def interrupt(*args):
                self.assertEqual(action("a", "stop"), 2)
                self.assertTrue(engine.cancel.is_set())
                self.assertEqual(action("a", "stop"), 0)
                return "中断文本", {}

            with patch.object(engine, "process_leaf", side_effect=interrupt):
                app.run_page("a", 2, "auto")
            status = {r["id"]: r for r in cl.get("/status").json["books"]}
            self.assertEqual(status["a"]["paused"], 2)
            self.assertEqual(status["b"]["paused"], 0)
            self.assertEqual(action("a", "resume"), 2)
            with app.db() as db:
                self.assertEqual(
                    [
                        tuple(r)
                        for r in db.execute(
                            "select state,text,checked from pages where book='a' order by n"
                        )
                    ],
                    [("done", "校订", 1), ("queued", "", 0), ("queued", "", 0)],
                )

    def test_workflow(self):
        with TemporaryDirectory() as temp, patch.object(app, "DATA", Path(temp)):
            # Clone only the schema, never user records.
            with app.db() as db:
                db.executescript(app.SCHEMA)
            cl = app.app.test_client()
            headers = {"X-Guji": "local"}
            f = io.BytesIO()
            im = Image.new("RGB", (600, 800), "white")
            ImageDraw.Draw(im).rectangle((100, 100, 500, 700), outline="black")
            im.save(f, "PDF", save_all=True, append_images=[im])
            f.seek(0)
            r = cl.post(
                "/upload", data={"mode": "rtl", "pdf": (f, "校样.pdf")}, headers=headers
            )
            self.assertEqual(r.status_code, 200, r.data)
            b = r.json["id"]
            self.assertEqual(cl.get("/status").json["books"][0]["total"], 4)
            self.assertEqual(cl.get(f"/scan/{b}/1").content_type, "image/jpeg")
            self.assertEqual(cl.get(f"/export/{b}/zip").status_code, 409)
            self.assertEqual(len(engine.relations), 24)
            with patch.object(
                engine,
                "recognize",
                return_value=(
                    "天地玄黃宇宙洪荒<left|up>小注<left>日月盈昃辰宿列張□",
                    ["低分词元 玄 · 56% ｜天地玄黃"],
                    "test",
                ),
            ):
                for n in range(1, 5):
                    app.run_page(b, n, "rtl")
            page = cl.get(f"/page/{b}/1").json
            self.assertIn("洪荒\n小注", page["text"])
            self.assertTrue(page["text"].endswith("〓"))
            self.assertAlmostEqual(page["meta"]["blocks"][0]["box"][0], 900, delta=3)
            d = dict(
                checked=True,
                text=page["text"].replace("小注", "【夹注：小注】").replace("〓", ""),
                rev=0,
            )
            self.assertEqual(
                cl.post(f"/save/{b}/1", headers=headers, json=d).status_code, 200
            )
            self.assertEqual(
                cl.post(f"/save/{b}/1", headers=headers, json=d).status_code, 409
            )
            initial = list(
                map(
                    json.loads,
                    cl.get(f"/export/{b}/jsonl?initial=1&lines=flow").data.splitlines(),
                )
            )
            self.assertEqual(len(initial), 4)
            self.assertEqual([x["source_page"] for x in initial], [1, 1, 2, 2])
            self.assertEqual(
                [v["n"] for v in cl.get(f"/page/{b}/3").json["siblings"]], [3, 4]
            )
            self.assertEqual(page["pdf_pages"], 2)
            self.assertEqual(len(initial[2]["paragraphs"]), 3)
            self.assertEqual(initial[2]["paragraphs"][1]["source_page"], 2)
            self.assertEqual(initial[2]["spans"][0]["source_page"], 2)
            self.assertIn(
                "原 PDF 第 2 页 · 右 · 书影 3",
                cl.get(f"/export/{b}/md?lines=flow").data.decode(),
            )
            self.assertEqual(
                initial[0]["text"], "天地玄黃宇宙洪荒小注日月盈昃辰宿列張〓"
            )
            self.assertIn("□", initial[0]["original"])
            self.assertNotIn("\n", initial[0]["body"])
            model = cl.get(f"/export/{b}/model").data
            self.assertEqual(model.count(b"<left|up>"), 4)
            bundle = zipfile.ZipFile(
                io.BytesIO(cl.get(f"/export/{b}/md?model=1&lines=flow").data)
            )
            files = {Path(name).name: bundle.read(name) for name in bundle.namelist()}
            self.assertEqual(
                set(files), {"校本.md", "模型原文.txt", "校勘文字与方向标记.txt"}
            )
            self.assertEqual(files["模型原文.txt"], model)
            corrected = files["校勘文字与方向标记.txt"].decode()
            self.assertIn("洪荒<left|up>小注<left>日月盈昃辰宿列張\n", corrected)
            self.assertEqual(
                engine.rel.findall(corrected), engine.rel.findall(model.decode())
            )
            initial_zip = zipfile.ZipFile(
                io.BytesIO(cl.get("/export/all/zip?model=1&initial=1").data)
            )
            self.assertTrue(
                any(k.endswith("模型原文.txt") for k in initial_zip.namelist())
            )
            self.assertFalse(
                any(
                    k.endswith("校勘文字与方向标记.txt") for k in initial_zip.namelist()
                )
            )
            selected = zipfile.ZipFile(
                io.BytesIO(
                    cl.get(f"/export/{b}/zip?initial=1&orientation=vertical").data
                )
            )
            self.assertEqual(len(selected.namelist()), 4)
            self.assertFalse(any("横排" in k for k in selected.namelist()))
            z = zipfile.ZipFile(io.BytesIO(cl.get("/export/all/zip").data))
            self.assertEqual(len(z.namelist()), 6)
            for p in z.namelist():
                data = z.read(p)
                if p.endswith("docx"):
                    doc = zipfile.ZipFile(io.BytesIO(data))
                    self.assertIn(
                        "原书第 1 页 · 右", doc.read("word/footer1.xml").decode()
                    )
                    self.assertIn(b"PDF_2_Leaf_3_P_2", doc.read("word/document.xml"))
                    self.assertEqual(
                        b"tbRl" in doc.read("word/document.xml"), "竖排" in p
                    )
                    if os.getenv("TEST_OUTPUT"):
                        Path(os.getenv("TEST_OUTPUT"), Path(p).name).write_bytes(data)
                if p.endswith("jsonl"):
                    a, c, *_ = map(json.loads, data.splitlines())
                    self.assertTrue(a["checked"])
                    self.assertEqual(a["spans"][1]["type"], "annotation")
                    self.assertFalse(c["checked"])
                if p.endswith("生僻字报告.txt"):
                    self.assertIn("无法检测收件电脑是否启用嵌入字体", data.decode())
                if p.endswith("待核对.txt"):
                    self.assertNotIn("书影 1：", data.decode())
                    self.assertIn("原 PDF 第 1 页 · 左 · 书影 2", data.decode())


if __name__ == "__main__":
    unittest.main()
