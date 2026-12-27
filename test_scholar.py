import base64
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image
from fontTools.ttLib import TTFont

import app
import bookfonts
import exports
import scholar


class Readings(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        context = patch.object(app, "DATA", Path(tmp.name))
        context.start()
        self.addCleanup(context.stop)
        self.b = "a" * 32
        self.text = "𨯳〓【夹注：峯】\n原文"
        self.client = app.app.test_client()
        with app.db() as c:
            c.executescript(app.SCHEMA)
            c.execute(
                "insert into books values(?,?,?,1)", (self.b, "PRIVATE.pdf", "auto")
            )
            c.execute(
                "insert into pages(book,n,state,text,original,checked,meta) values(?,1,'done',?,?,1,?)",
                (
                    self.b,
                    self.text,
                    "RAW",
                    json.dumps(
                        dict(gap_version=1, source_page=16, blocks=[dict(raw="SECRET")])
                    ),
                ),
            )

    def post(self, action, **data):
        return self.client.post(
            f"/readings/{self.b}/1",
            json=dict(action=action, rev=0, **data),
            headers={"X-Guji": "local"},
        )

    def add(self):
        with patch.object(
            app.engine, "render", return_value=Image.new("RGB", (500, 500))
        ):
            res = self.post(
                "add",
                kind="未编码字",
                start=1,
                raw="〓",
                reading="世",
                box=[0.1, 0.1, 0.2, 0.2],
                inline=True,
            )
            self.assertEqual(res.status_code, 200, res.json)
            return res.json["items"][0]["id"]

    def test_private_char_preserved_with_inline_evidence(self):
        text = "𠛬\ue830聖漢\ue830"
        with app.db() as c:
            c.execute("update pages set text=?,original=?", (text, text))
        with patch.object(
            app.engine, "render", return_value=Image.new("L", (200, 200))
        ):
            added = self.post(
                "add",
                kind="未编码字",
                start=1,
                raw="\ue830",
                box=[0.1, 0.1, 0.2, 0.2],
                inline=True,
            )
        self.assertEqual(added.status_code, 200)
        page = self.client.get(f"/page/{self.b}/1").json
        self.assertEqual([g["start"] for g in page["private_glyphs"]], [1])
        self.assertTrue(page["private_glyphs"][0]["saved"])
        url = f"/export/{self.b}/"
        self.assertEqual(
            json.loads(self.client.get(url + "jsonl").data)["original_text"], text
        )
        md = self.client.get(url + "md").data.decode()
        self.assertIn("data:image/png", md)
        self.assertIn("聖漢\ue830", md)
        with zipfile.ZipFile(BytesIO(self.client.get(url + "vertical").data)) as doc:
            self.assertIn("word/media/image1.png", doc.namelist())
        self.assertIn("私用码", self.client.get(url + "glyphs").data.decode())

    def test_private_preview_requires_matching_layout(self):
        from PIL import ImageDraw
        import layout

        image = Image.new("L", (200, 300), 255)
        pen = ImageDraw.Draw(image)
        pen.rectangle((5, 10, 195, 285), outline=0, width=3)
        for x in (25, 65, 105, 145):
            for y in (30, 70, 110):
                pen.rectangle((x, y, x + 19, y + 19), fill=0)
        lines = ["甲乙丙"] * 4
        boxes = layout.vertical_glyph_boxes(image, lines, [(4, 1, 1)])
        l, t, r, b = boxes[4]
        self.assertTrue(l < 115 / 200 < r and t < 80 / 300 < b)
        lines[1] = "甲乙"
        self.assertFalse(layout.vertical_glyph_boxes(image, lines, [(4, 1, 1)]))

    def test_multiple_glyphs_round_trip(self):
        # Different shapes at known locations, repeated PUA, both supplementary
        # planes, and an ordinary character explicitly selected by the editor.
        from PIL import ImageDraw
        import re
        from docx import Document

        text = "甲\ue011丙\n\U000f0022乙丙\n甲乙\U00100033\n甲\ue011丙"
        image = Image.new("RGB", (200, 300), "white")
        pen = ImageDraw.Draw(image)
        pen.rectangle((5, 10, 195, 285), outline="black", width=3)
        for i, x in enumerate((145, 105, 65, 25)):
            for j, y in enumerate((30, 70, 110)):
                pen.rectangle((x, y, x + 19, y + 19), fill=(i * 30, j * 35, 0))
        with app.db() as c:
            c.execute(
                "update pages set text=?,original=?,meta=?",
                (
                    text,
                    text,
                    json.dumps(dict(gap_version=1, blocks=[dict(raw="<left|far_up>")])),
                ),
            )
        path = f"/page/{self.b}/1"
        with patch.object(app.engine, "render", return_value=image):
            auto = self.client.get(path).json["private_glyphs"]
            self.assertEqual([g["start"] for g in auto], [1, 4, 10, 13])
            gs = self.client.get(path + "?glyph=5").json["private_glyphs"]
            self.assertEqual([g["start"] for g in gs], [1, 4, 5, 10, 13])
            expected = []
            for g in gs:
                pos = g["start"]
                col, row = divmod(pos, 4)
                png = base64.b64decode(g["png"])
                expected.append(png)
                with Image.open(BytesIO(png)) as im:
                    self.assertEqual(
                        im.getpixel((im.width // 2, im.height // 2)),
                        (col * 30, row * 35, 0),
                    )
                response = self.post(
                    "add",
                    kind="俗字" if pos == 5 else "未编码字",
                    start=pos,
                    raw=text[pos],
                    box=g["box"],
                    inline=True,
                )
                self.assertEqual(response.status_code, 200)
            saved = self.client.get(path).json["private_glyphs"]
            self.assertEqual(len(saved), 5)
            self.assertTrue(all(g["saved"] and g["inline"] for g in saved))
        url = f"/export/{self.b}/"
        for kind in ("vertical", "horizontal"):
            doc = Document(BytesIO(self.client.get(url + kind).data))
            blobs = [
                doc.part.related_parts[
                    shape._inline.graphic.graphicData.pic.blipFill.blip.embed
                ].blob
                for shape in doc.inline_shapes
            ]
            self.assertEqual(blobs, expected)
        md = self.client.get(url + "md").data
        self.assertEqual(
            [
                base64.b64decode(x)
                for x in re.findall(rb"data:image/png;base64,([^)]*)", md)
            ],
            expected,
        )
        self.assertEqual(
            json.loads(self.client.get(url + "jsonl").data)["original_text"], text
        )

    def test_uncovered_variant_and_manual_placeholder(self):
        text = "甲\U00020000乙\n甲〓乙\n甲乙丙\n甲乙丙"
        meta = dict(blocks=[dict(raw="<left|up>")])
        page = dict(text=text, original=text, book=self.b, n=1)
        with (
            app.db() as c,
            patch("bookfonts.family", return_value=None),
            patch("layout.vertical_glyph_boxes", return_value={}) as locate,
        ):
            scholar.private_previews(c, page, meta, lambda: None)
            self.assertEqual(locate.call_args.args[2], [(1, 0, 1)])
            scholar.private_previews(c, page, meta, lambda: None, 5)
            self.assertEqual(locate.call_args.args[2], [(1, 0, 1), (5, 1, 1)])

    def test_grid_disconnected_strokes_and_unsafe_layout(self):
        import layout
        import numpy as np

        profile = np.zeros(260, dtype=int)
        for i in range(12):
            y = 12 + i * 20
            profile[y : y + 16] = 12
            if i % 3 == 1:
                profile[y + 4 : y + 12] = 0
        cells = layout._column_cells(profile, 12, 20)
        self.assertEqual(cells, {i: (12 + i * 20, 28 + i * 20) for i in range(12)})
        self.assertFalse(layout._column_cells(profile, 11, 20))
        with app.db() as c:
            for text, original, blocks in [
                ("甲\ue011", "甲乙", [{"raw": "<left|up>"}]),
                ("甲\ue011", "甲\ue011", [{"raw": "<left|up>"}] * 2),
                ("甲\ue011", "甲\ue011", [{"raw": "<right|down>"}]),
            ]:
                result = scholar.private_previews(
                    c,
                    dict(text=text, original=original, book=self.b, n=1),
                    dict(blocks=blocks),
                    lambda: self.fail("unsafe layout"),
                )
                self.assertEqual(result, [])

    def test_gloss_in_export_and_vector_input(self):
        import pipeline
        from docx import Document

        text = "缺\ue830聖漢有莒有荊君缺\n銘詞〓在聖漢有莒有荆"
        with app.db() as c:
            c.execute("update pages set text=?,original=?", (text, text))
        with patch.object(
            app.engine, "render", return_value=Image.new("RGB", (200, 200))
        ):
            res = self.post(
                "add",
                kind="未编码字",
                start=1,
                raw="\ue830",
                box=[0.1, 0.1, 0.2, 0.2],
                inline=True,
            )
            self.assertEqual(res.status_code, 200)
        url = f"/export/{self.b}/"
        for kind in ("vertical", "horizontal"):
            doc = Document(BytesIO(self.client.get(url + kind).data))
            self.assertEqual(len(doc.inline_shapes), 1)
            p = doc.paragraphs[0]
            self.assertEqual(p.text, "缺〔拟释：在〕聖漢有莒有荊君缺")
            self.assertLess(
                p._p.xml.index("<w:drawing>"), p._p.xml.index("〔拟释：在〕")
            )
        self.assertIn(")〔拟释：在〕聖漢", self.client.get(url + "md").data.decode())
        page = json.loads(self.client.get(url + "jsonl").data)
        self.assertEqual(page["search_text"], text)
        self.assertEqual(page["original_text"], text)
        self.assertEqual(page["vector_text"], text.replace("\ue830", "在"))
        page.update(page_id="test", text_sha256=scholar.digest(text))
        first = next(pipeline.segments(page))
        self.assertEqual(first["vector_text"], "缺在聖漢有莒有荊君缺")
        self.assertEqual(first["glyph_readings"][0]["source"], "parallel")
        self.assertNotIn("png", json.dumps(first))

    def test_gloss_precedence_and_ambiguity(self):
        rows = [
            dict(
                n=1,
                text="〓甲乙丙丁",
                readings=[dict(raw="〓", start=0, reading="", inline=True, png="a")],
            ),
            dict(n=2, text="在甲乙丙丁\n有甲乙丙丁", readings=[]),
        ]
        item = rows[0]["readings"][0]
        scholar.annotate_images(rows)
        self.assertEqual(scholar.gloss_label(item), "〔拟释：未详〕")
        self.assertEqual(scholar.vector_value(item), "〓")
        rows[1]["readings"].append(dict(raw="在", reading="在", png="a"))
        scholar.annotate_images(rows)
        self.assertEqual(item["gloss"], dict(text="在", source="same_crop"))
        item["reading"] = "有"
        scholar.annotate_images(rows)
        self.assertEqual(scholar.gloss_label(item), "〔释字：有〕")
        self.assertEqual(scholar.vector_value(item), "有")

    def test_export_and_stale(self):
        key = self.add()
        self.assertEqual(
            self.post(
                "add", kind="校勘记", start=1, raw="〓", reading="甲"
            ).status_code,
            409,
        )

        def get(kind):
            return self.client.get(f"/export/{self.b}/" + kind).data

        data = json.loads(get("jsonl"))
        self.assertEqual(data["original_text"], self.text)
        self.assertEqual(data["search_text"], self.text.replace("〓", "世"))
        self.assertIn(b"data:image/png;base64,", get("md"))
        self.assertIn("〔释字：世〕", get("md").decode())
        with zipfile.ZipFile(BytesIO(get("zip"))) as z:
            self.assertTrue(
                any(n.endswith("/glyphs/" + key + ".png") for n in z.namelist())
            )
            for name in z.namelist():
                if name.endswith(".docx"):
                    with zipfile.ZipFile(BytesIO(z.read(name))) as d:
                        self.assertIn(key.encode(), d.read("word/document.xml"))
                        self.assertIn("word/media/image1.png", d.namelist())
        with app.db() as c:
            c.execute("update pages set text='甲'||text")
        self.assertFalse(json.loads(get("jsonl"))["readings"])
        self.assertTrue(
            self.client.get(f"/readings/{self.b}/1").json["items"][0]["stale"]
        )

    @patch("scholar.github")
    def test_private_access_only(self, gh):
        for private, push in [(False, True), (True, False)]:
            gh.side_effect = [
                dict(login="reader"),
                dict(
                    private=private,
                    permissions=dict(push=push),
                    id=scholar.REPO_ID,
                    full_name=scholar.REPO,
                ),
            ]
            self.assertEqual(
                self.post("preview", scope="page", title="卷").status_code, 403
            )
        self.assertTrue(all(len(call.args) == 1 for call in gh.call_args_list))

    @patch("scholar.collaborator", return_value="tester")
    @patch("scholar.publish")
    def test_whole_book(self, publish, account):
        publish.return_value = "review"
        fields = dict(
            scope="book",
            title="示例",
            author="未知",
            publisher="未知",
            year="清光緒二十三年",
        )
        for key in ["title", "author", "publisher", "year"]:
            self.assertEqual(
                self.post("preview", **(fields | {key: " "})).status_code, 400
            )
        with app.db() as c:
            c.execute("update books set total=2")
            c.execute("update pages set checked=0")
        self.assertEqual(self.post("preview", **fields).status_code, 409)
        with app.db() as c:
            c.execute("update books set total=1")
        preview = self.post("preview", **fields).json
        info = json.loads(preview["payload"])
        self.assertEqual(info["year"], fields["year"])
        self.assertEqual(info["checked"], 0)
        fields.update(token=preview["token"])
        data = self.post("inspect", **fields).data
        with zipfile.ZipFile(BytesIO(data)) as z:
            self.assertEqual(len(z.namelist()), 9)
            self.assertEqual(z.namelist(), info["files"])
            self.assertNotIn("PRIVATE", z.read("语料.jsonl").decode())
            self.assertIn("SECRET", z.read("模型原文.txt").decode())
        self.assertEqual(self.post("publish", **fields).status_code, 409)
        publish.assert_not_called()
        self.assertEqual(
            self.post("publish", **fields, confirmed=True).status_code, 200
        )
        publish.assert_called_once_with(preview["payload"], data, "tester")
        with app.db() as c:
            c.execute("update pages set text='改动'")
        self.assertEqual(
            self.post("publish", **fields, confirmed=True).status_code, 409
        )
        self.assertEqual(publish.call_count, 1)

    @patch("scholar.github")
    @patch("scholar.subprocess.run")
    def test_bundle_upload_verifies_remote_bytes(self, run, gh):
        archive = b"example"
        sha = scholar.hashlib.sha256(archive).hexdigest()
        record = dict(title="示例", sha256=sha)
        run.return_value.returncode = 0
        gh.side_effect = [
            [],
            dict(assets=[dict(name="book.zip", digest="sha256:" + sha)]),
        ]
        scholar.upload_bundle(record, archive)
        self.assertIn("github.com/" + scholar.REPO, run.call_args.args[0])
        gh.side_effect = [[dict(ref="refs/tags/book-" + sha)], dict(assets=[])]
        with self.assertRaises(Exception) as err:
            scholar.upload_bundle(record, archive)
        self.assertEqual(err.exception.code, 409)
        self.assertEqual(run.call_count, 1)

    @patch("scholar.collaborator", return_value="tester")
    @patch("scholar.publish")
    def test_scoped_publication(self, publish, account):
        publish.return_value = "mock"
        fields = dict(title="示例", scope=self.add())
        preview = self.post("preview", **fields).json
        for private in ["PRIVATE", "SECRET", "RAW", "原文", "png", "box", self.b]:
            self.assertNotIn(private, preview["payload"])
        approval = dict(token=preview["token"], confirmed=True)
        self.assertEqual(
            self.post("publish", **fields, **approval, images=True).status_code, 409
        )
        self.assertEqual(
            self.post("publish", **fields, token=preview["token"]).status_code, 409
        )
        publish.assert_not_called()
        self.assertEqual(self.post("publish", **fields, **approval).status_code, 200)
        publish.assert_called_once_with(preview["payload"], None, "tester")
        with app.db() as c:
            c.execute("update pages set checked=0")
        self.assertEqual(self.post("preview", **fields).status_code, 400)

    @patch("scholar.github")
    def test_upload_uses_new_branch_and_one_json(self, github):
        text = json.dumps(dict(category="pages", source="测试"))
        key = scholar.digest(text)
        path = "pages/" + key + ".json"
        github.side_effect = [
            dict(login="tester"),
            dict(
                permissions=dict(push=True),
                private=True,
                id=scholar.REPO_ID,
                full_name=scholar.REPO,
            ),
            [],
            [],
            dict(object=dict(sha="abcd")),
            {},
            dict(tree=[]),
            {},
            dict(files=[dict(filename=path, status="added")]),
            dict(content=base64.b64encode(text.encode()).decode()),
            dict(html_url="review"),
        ]
        self.assertEqual(scholar.publish(text), "review")
        writes = [c.args for c in github.call_args_list if len(c.args) > 1]
        self.assertEqual(len(writes), 3)
        self.assertTrue(writes[1][0].endswith(path))
        self.assertNotEqual(writes[1][1]["branch"], "main")
        self.assertEqual(writes[2][1]["base"], "main")

    def test_font_coverage_and_variants(self):
        char = "\u9fac\U000e0100"
        name = bookfonts.family(char)
        self.assertEqual(len(exports.glyphs(char + "\U00033479\U000f0001")), 3)
        self.assertIsNone(bookfonts.family("\U000f0001"))
        self.assertIsNotNone(bookfonts.family("\U00033479"))
        with TTFont(BytesIO(bookfonts.font_subset(name, char))) as font:
            self.assertTrue(
                any(
                    t.format == 14 and t.uvsDict.get(0xE0100)
                    for t in font["cmap"].tables
                )
            )
