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

    @patch("scholar.publish")
    def test_scoped_publication(self, publish):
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
        publish.assert_called_once_with(preview["payload"])
        with app.db() as c:
            c.execute("update pages set checked=0")
        self.assertEqual(self.post("preview", **fields).status_code, 400)

    @patch("scholar.github")
    def test_upload_uses_new_branch_and_one_json(self, github):
        text = "测试"
        key = scholar.digest(text)
        path = "contributions/records/" + key + ".json"
        github.side_effect = [
            dict(login="tester"),
            dict(permissions=dict(push=True)),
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
