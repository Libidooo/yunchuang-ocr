"""Local Hanazono fonts for proofreading and document-specific Word subsets."""

from functools import lru_cache
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn
from fontTools import subset
from fontTools.ttLib import TTFont
from lxml import etree

FONTS = {
    name: Path(__file__).parent / "fonts" / (name + ".ttf")
    for name in ("HanaMinB", "HanaMinA")
}


@lru_cache(maxsize=2)
def coverage(name):
    with TTFont(FONTS[name], lazy=True) as font:
        return frozenset(font.getBestCmap())


def family(ch):
    return next((name for name in FONTS if ord(ch) in coverage(name)), None)


@lru_cache(maxsize=6)
def font_subset(name, chars):
    options = subset.Options()
    options.drop_tables += ["FFTM", "prop"]
    options.name_IDs = ["*"]
    options.name_languages = ["*"]
    buf = BytesIO()
    with TTFont(FONTS[name], recalcTimestamp=False) as font:
        cutter = subset.Subsetter(options=options)
        cutter.populate(text=chars)
        cutter.subset(font)
        font.save(buf)
    return buf.getvalue()


def embed(document, used):
    if not used:
        return
    table = document.part.part_related_by(RT.FONT_TABLE)
    root = parse_xml(table.blob)
    for name, chars in used.items():
        data = bytearray(font_subset(name, "".join(sorted(chars))))
        # Word's ODTTF format applies the reversed font key twice to the header.
        key = uuid4()
        for i, value in enumerate(key.bytes[::-1] * 2):
            data[i] ^= value
        part = Part(
            PackURI(f"/word/fonts/{name}.odttf"),
            "application/vnd.openxmlformats-officedocument.obfuscatedFont",
            bytes(data),
            table.package,
        )
        entry = OxmlElement("w:font")
        entry.set(qn("w:name"), name)
        link = OxmlElement("w:embedRegular")
        link.set(qn("r:id"), table.relate_to(part, RT.FONT))
        link.set(qn("w:fontKey"), "{" + str(key).upper() + "}")
        link.set(qn("w:subsetted"), "true")
        entry.append(link)
        root.append(entry)
    table._blob = etree.tostring(
        root, encoding="UTF-8", xml_declaration=True, standalone=True
    )
    settings = document.settings.element
    for prop in ("w:embedTrueTypeFonts", "w:saveSubsetFonts"):
        settings.insert_element_before(
            OxmlElement(prop), "w:proofState", "w:defaultTabStop", "w:compat"
        )
