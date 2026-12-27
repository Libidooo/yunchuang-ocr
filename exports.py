import bookfonts
import scholar
import base64
import io
import json
import re

from docx import Document
from docx.enum.text import WD_COLOR_INDEX
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor


def xml(tag, **attrs):
    el = OxmlElement("w:" + tag)
    for k, v in attrs.items():
        el.set(qn("w:" + k), v)
    return el


tag = re.compile(r"【(夹注|印章)：([^【】\r\n]+)】")
selector = r"[\ufe00-\ufe0f\U000e0100-\U000e01ef]"
rare = re.compile(
    r"(?:[\u3400-\u4dbf\uf900-\ufaff\U00020000-\U00033479\ue000-\uf8ff\U000f0000-\U0010fffd\u9feb-\u9fff]"
    + selector
    + r"?|[\u4e00-\u9fea]"
    + selector
    + r")"
)


# One explicit placeholder per lost character. A variation selector belongs to its box.
BOX_PATTERN = r"(?:[□■▢▣▤▥▦▧▨▩⬜⬛◻◼▫▪◽◾▯▮⧠☐☒⊠⊡◰◱◲◳◫⯐�〓][︎️]?|[【〔［\[](?:缺字|闕字|阙字)[】〕］\]])"
boxes = re.compile(BOX_PATTERN)


def normalize(text, *, ocr=False):
    text = boxes.sub("〓", text)
    if ocr:
        # Only infer ambiguous runs on model output, never rewrite a human correction.
        text = re.sub(
            r"[口○〓]{2,}",
            lambda m: m[0] if len(set(m[0])) == 1 else "〓" * len(m[0]),
            text,
        )
    return text


def valid(text):
    return not re.search("【(?:夹注|印章)：", tag.sub("", text)) and all(
        m[2].strip() for m in tag.finditer(text)
    )


def parts(text):
    spans = []
    last = 0
    for m in tag.finditer(text):
        if m.start() > last:
            spans.append(dict(type="body", text=text[last : m.start()]))
        spans.append(dict(type="annotation" if m[1] == "夹注" else "seal", text=m[2]))
        last = m.end()
    if last < len(text):
        spans.append(dict(type="body", text=text[last:]))
    return spans


def glyphs(text):
    return [
        dict(
            char=m[0],
            code=" ".join(f"U+{ord(c):04X}" for c in m[0]),
            line=text.count("\n", 0, m.start()) + 1,
            context=text[max(0, m.start() - 5) : m.end() + 5].replace("\n", " "),
        )
        for m in rare.finditer(text)
    ]


def position(value):
    return value[::-1] if value in ("上右", "上左", "下右", "下左") else value or "整页"


def label(p):
    return (
        f"原 PDF 第 {p['source_page']} 页 · {position(p['position'])} · 书影 {p['n']}"
    )


def clean(s):
    return re.sub("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", s)


def word(pages, vertical):
    used = {}

    def runs(paragraph, text, allow_images=True):
        for item in re.split("(" + rare.pattern + r"|<<YC-[a-f0-9]{32}>>)", text):
            if not item:
                continue
            if (
                allow_images
                and item.startswith("<<YC-")
                and item[2:-2] in row.get("inline_images", {})
            ):
                run = paragraph.add_run()
                pic = run.add_picture(
                    io.BytesIO(base64.b64decode(row["inline_images"][item[2:-2]])),
                    width=Pt(12),
                    height=Pt(12),
                )
                key = item[2:-2]
                label_text = row["inline_labels"][key]
                pic._inline.docPr.set("descr", key + " " + clean(label_text))
                # Visible Word text, not just alt text. Reuse the rare-font path.
                for gloss_run in runs(paragraph, clean(label_text), False):
                    gloss_run.font.size = Pt(10)
                    gloss_run.font.color.rgb = RGBColor.from_string("795336")
                continue
            run = paragraph.add_run(item)
            if rare.fullmatch(item) and (name := bookfonts.family(item)):
                used.setdefault(name, set()).add(item)
                run.font.name = name
                fonts = run._r.rPr.rFonts
                fonts.set(qn("w:eastAsia"), name)
                fonts.set(qn("w:cs"), name)
                fonts.set(qn("w:hint"), "eastAsia")
            yield run

    d = Document()
    s = d.sections[0]
    s.page_width = Mm(210)
    s.page_height = Mm(297)
    s.top_margin = s.bottom_margin = Mm(20)
    s.left_margin = s.right_margin = Mm(19)
    if vertical:
        s._sectPr.insert_element_before(xml("textDirection", val="tbRl"), "w:docGrid")
    style = d.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(13)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
    fmt = style.paragraph_format
    fmt.space_after = Pt(0)
    fmt.line_spacing = Pt(21)
    fmt.widow_control = False
    bookmark = 0
    for i, row in enumerate(pages):
        if i:
            # Put the section break on the last paragraph, not an extra blank line.
            s = d.add_section()
            br = d._element.body[-2]
            br.getprevious().get_or_add_pPr().append(br.pPr.sectPr)
            d._element.body.remove(br)
        s.footer.is_linked_to_previous = False
        footer = s.footer.paragraphs[0]
        footer.style = style
        footer.alignment = 1
        footer.paragraph_format.line_spacing = Pt(15)
        pos = position(row["position"])
        source = f"原书第 {row['source_page']} 页"
        r = footer.add_run(source if pos == "整页" else f"{source} · {pos}")
        r.font.size = Pt(10)
        r.font.color.rgb = RGBColor.from_string("785438")
        issues = row["issues"] if not row["checked"] else []
        marks = [a.split(" · ")[0][5:] for a in issues if a.startswith("低分词元 ")]
        pattern = (
            "("
            + rare.pattern
            + r"|<<YC-[a-f0-9]{32}>>|[□�〓?？口○]"
            + "".join("|" + re.escape(v) for v in set(marks) if v)
            + ")"
        )
        for line_no, line in enumerate(row["text"].split("\n"), 1):
            p = d.add_paragraph()
            bookmark += 1
            anchor = f"PDF_{row['source_page']}_Leaf_{row['n']}_P_{line_no}"
            p._p.append(xml("bookmarkStart", id=str(bookmark), name=anchor))
            for span in parts(line):
                if span["type"] == "seal":
                    continue
                note = span["type"] == "annotation"
                for j, v in enumerate(re.split(pattern, clean(span["text"]))):
                    if not v:
                        continue
                    for r in runs(p, v):
                        if note:
                            r.font.size = Pt(9)
                            r.font.color.rgb = RGBColor.from_string("795336")
                        if j % 2 and not row["checked"] and not row["initial"]:
                            r.font.highlight_color = WD_COLOR_INDEX.YELLOW
            p._p.append(xml("bookmarkEnd", id=str(bookmark)))
        if row["seals"]:
            for r in runs(d.add_paragraph(), "印章录 · " + " / ".join(row["seals"])):
                r.font.color.rgb = RGBColor.from_string("A44132")
                r.font.size = Pt(10)
    bookfonts.embed(d, used)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def initial_row(row):
    meta = json.loads(row["meta"])
    draft = meta.get("first_draft")
    if draft is None:
        draft = structure(meta) if meta.get("blocks") else row["original"]
    meta["issues"] = []
    return dict(row) | dict(
        text=normalize(draft, ocr=True), checked=0, initial=True, meta=json.dumps(meta)
    )


def friendly(issue):
    m = re.match(r"低分词元 (.*?) · (\d+)% ｜(.*)", issue)
    if not m:
        return issue
    tier = "重点" if int(m[2]) < 35 else "留意" if int(m[2]) < 55 else "轻微"
    return f"{tier} · {m[1] if m[1] != '�' else '疑字'} ｜{m[3]}"


def aligned_blocks(blocks, text):
    """Transfer edits only inside an unambiguous span, never move a relation."""
    import engine
    from difflib import SequenceMatcher

    target = tag.sub(r"\2", text).replace("\n", "").replace("\r", "")
    if engine.rel.search(target):
        return None
    split = [
        re.split("(" + engine.rel.pattern + r"|\r\n|\n|\r)", block) for block in blocks
    ]
    segments = [line for block in split for line in block[::2]]
    source = "".join(segments)
    if source == target:
        return blocks
    # Bound the cost on unusually dense pages or repeated OCR noise.
    if not source or not target or len(source) * len(target) > 4000000:
        return None
    offsets = {0: 0, len(source): len(target)}
    pos = 0
    for line in segments[:-1]:
        pos += len(line)
        offsets.setdefault(pos, None)
    matches = SequenceMatcher(None, source, target, autojunk=False)
    if matches.ratio() < 0.65:
        return None
    for op, i, j, a, b in matches.get_opcodes():
        if op == "insert" and i in offsets and 0 < i < len(source):
            return None
        if op == "equal":
            for k in range(i, j + 1):
                if k in offsets and 0 < k < len(source):
                    offsets[k] = a + k - i
    if None in offsets.values():
        return None
    pos = 0
    for block in split:
        for i in range(0, len(block), 2):
            end = pos + len(block[i])
            block[i] = target[offsets[pos] : offsets[end]]
            pos = end
    result = ["".join(block) for block in split]
    if any(
        engine.rel.findall(x) != engine.rel.findall(y) for x, y in zip(blocks, result)
    ):
        return None
    return result


def model_text(book, rows, corrected=False):
    lines = [
        book["name"] + " · " + ("校勘文字与模型方向标记" if corrected else "模型原文")
    ]
    for row in rows:
        meta = json.loads(row["meta"])
        lines.extend(
            [
                "",
                label(
                    dict(
                        n=row["n"],
                        source_page=meta.get("source_page", row["n"]),
                        position=meta.get("position"),
                    )
                ),
            ]
        )
        blocks = [block["raw"] for block in meta.get("blocks", [])]
        if not blocks:
            lines.append("【未保存模型原文】")
            continue
        if corrected:
            aligned = aligned_blocks(blocks, row["text"])
            if aligned is None:
                lines.append("【无法可靠对齐，本幅保留模型原文，请对照校勘稿】")
            else:
                blocks = aligned
        lines.append("\n——\n".join(blocks))
    return ("\n".join(lines) + "\n").encode("utf-8-sig")


def export(book, rows, kind, lines="keep", linked=False):
    pages = []
    for row in rows:
        meta = json.loads(row["meta"])
        meta.pop("first_draft", None)
        text = row["text"]  # Already prepared by the same path as the editor.
        records = dict(row).get("readings", [])
        if kind == "jsonl":
            meta["original_text"] = text
            meta["search_text"] = scholar.search_text(text, records)
            meta["readings"] = records
            meta["vector_text"] = scholar.replace(text, records, scholar.vector_value)
        if kind in ("vertical", "horizontal", "md"):
            images = {
                r["id"]: r["png"] for r in records if r.get("inline") and r.get("png")
            }

            def visual(r):
                key = r["id"]
                if key not in images:
                    return r["raw"]
                if kind == "md":
                    src = (
                        "glyphs/" + key + ".png"
                        if linked
                        else "data:image/png;base64," + images[key]
                    )
                    return f"![{key}]({src})" + scholar.gloss_label(r)
                return f"<<{key}>>"

            text = scholar.replace(text, records, visual)
            if kind != "md":
                meta["inline_images"] = images
                meta["inline_labels"] = {
                    r["id"]: scholar.gloss_label(r)
                    for r in records
                    if r["id"] in images
                }
        meta.setdefault("source_page", row["n"])
        meta.setdefault("position", "整页")
        ref = dict(
            source_page=meta["source_page"], position=meta["position"], leaf=row["n"]
        )
        if kind == "jsonl":
            meta["paragraphs"] = [
                dict(**ref, source=book["name"], line=i, text=line)
                for i, line in enumerate(text.split("\n"), 1)
                if line.strip()
            ]
        if lines == "flow" and kind != "glyphs":
            text = text.replace("\n", "").replace("\r", "")
        spans = parts(text)
        if kind == "jsonl":
            for span in spans:
                span.update(ref)
        chars = glyphs(text)
        meta["issues"] = meta.get("issues", []) + [
            f"生僻字 第 {g['line']} 行 · {g['char']} {g['code']} ｜{g['context']}"
            for g in chars
        ]
        if dict(row).get("initial"):
            meta["issues"] = []
        pages.append(
            dict(
                initial=dict(row).get("initial", False),
                book_id=book["id"],
                source=book["name"],
                n=row["n"],
                checked=bool(row["checked"]),
                text=text,
                spans=spans,
                body="".join(x["text"] for x in spans if x["type"] == "body"),
                seals=[x["text"] for x in spans if x["type"] == "seal"],
                rare_chars=chars,
                original=row["original"],
                mode=book["mode"],
                model="jzzh2004/TongGuOCR",
                **meta,
            )
        )
    if kind in ("horizontal", "vertical"):
        return word(pages, kind == "vertical")
    if kind == "jsonl":
        return "".join(json.dumps(p, ensure_ascii=False) + "\n" for p in pages).encode()
    if kind == "md":
        return (
            "# "
            + book["name"]
            + "\n\n"
            + "\n\n".join(
                "## %s\n\n%s" % (label(p), p["text"].replace("\n", "  \n"))
                for p in pages
            )
            + "\n"
        ).encode()
    if kind == "glyphs":
        records = [
            f"{label(p)} · 第 {g['line']} 行 | {g['char']} | {g['code']} | {'私用码，通用字库未覆盖，请核查原图与考释' if scholar.PRIVATE.fullmatch(g['char']) else bookfonts.family(g['char']) or '字库未覆盖，需核查'} | {g['context']}"
            for p in pages
            for g in p["rare_chars"]
        ]
        return "\n".join(
            [
                book["name"] + " · 生僻字报告",
                "按幅内原分行定位，包含已核定和未核定书影。",
                "字库栏标明 Word 导出时嵌入的字体；未覆盖的字保留原码位。无法检测收件电脑是否启用嵌入字体。",
                "Word 显示空框时请勿直接改为 〓。请对照原图及码位，换用支持该字的字体。",
                "若仍有问题，请将下列对应记录、系统、Word 版本、字体和截图交给项目负责人。",
                f"共 {len(records)} 处候选；未列出不代表一定能显示。",
                "",
                *records,
            ]
        ).encode("utf-8-sig")
    if kind == "review":
        return "\n".join(
            "%s：%s" % (label(p), "；".join(map(friendly, p["issues"])) or "请通读核对")
            for p in pages
            if not p["checked"]
        ).encode("utf-8-sig")
    raise ValueError(kind)


def structure(meta):
    import engine

    lines = []
    for block in meta["blocks"]:
        raw = re.sub(
            r"<right\|down>([上下])<left>([闕阙缺])(?=<)",
            r"<left>【印章：\1\2】",
            block["raw"],
        )

        # Two side-by-side single characters embedded in one vertical column.
        # Require main text on both sides. A true column shift or seal stays separate.
        han = r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U00033479]"
        raw = re.sub(
            rf"(?<={han})<right\|down>({han})<left>({han})<right\|down>(?={han})",
            r"【夹注：\1\2】",
            raw,
        )

        # Rejoin a short interlinear excursion that may straddle a column break.
        def interlinear(m):
            content = engine.rel.sub("", m[1])
            if 2 <= len(content) <= 24 and re.search(
                r"(同此|亦同|同上|作[一-鿿]{1,3}|見[一-鿿]{1,6})$", content
            ):
                return (
                    ("\n" if "<left|far_up>" in m[1] else "")
                    + "【夹注："
                    + content
                    + "】"
                )
            return m[0]

        raw = re.sub(
            r"<right\|down>((?:[^<>【】\n]{1,10}<left(?:\|(?:far_)?up)?>){1,5}[^<>【】\n]{1,10})<right\|down>",
            interlinear,
            raw,
        )
        # A note at the foot of a column: retain the following column break.
        raw = re.sub(
            rf"(?<={han})<right\|down>({han})<left>({han})(?=<left\|(?:far_)?up>{han})",
            r"【夹注：\1\2】",
            raw,
        )

        a = engine.rel.sub("\n", raw).splitlines()
        for i, v in enumerate(a):
            if (
                i + 1 < len(a)
                and re.match("^(碑高|碑廣|碑广|石高|石廣)", v)
                and abs(len(v) - len(a[i + 1])) <= 2
                and len(v) >= 8
                and "【" not in a[i + 1]
            ):
                for k in [i, i + 1]:
                    a[k] = "【夹注：" + a[k] + "】"
        lines.extend(a)
    draft = normalize("\n".join(lines), ocr=True)
    if re.search("[口○]", draft):
        meta["issues"].append("检查「口」「○」是否为缺字框 〓，保留识别原字")
    if "【印章：" in draft:
        meta["issues"].append("疑似印章或缺文标记，须核对类别与印文")
    if "【夹注：" in draft:
        meta["issues"].append("自动夹注候选，核对起止及阅读顺序")
    return draft
