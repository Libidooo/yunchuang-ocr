"""Local WenJin and Hanazono fonts for proofreading and document-specific Word subsets."""

from functools import lru_cache
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from unicodedata import normalize

from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn
from fontTools import subset
from fontTools.ttLib import TTFont
from lxml import etree

DIR = Path(__file__).parent / "fonts"
FONTS = {
    f"WenJin Mincho Plane {i}": DIR / f"WenJinMinchoP{i}-Regular.ttf"
    for i in (0, 2, 3)
    if (DIR / f"WenJinMinchoP{i}-Regular.ttf").is_file()
} | {
    name: Path(__file__).parent / "fonts" / (name + ".ttf")
    for name in ("HanaMinB", "HanaMinA")
}


@lru_cache(maxsize=None)
def coverage(name):
    with TTFont(FONTS[name], lazy=True) as font:
        return frozenset(font.getBestCmap())


@lru_cache(maxsize=None)
def variants(name):
    with TTFont(FONTS[name], lazy=True) as font:
        return {
            (base, vs)
            for t in font["cmap"].tables
            if t.format == 14
            for vs, pairs in t.uvsDict.items()
            for base, _ in pairs
        }


def family(ch):
    base = ord(ch[0])
    if 0xE000 <= base <= 0xF8FF or base >= 0xF0000:
        return None  # Private-use glyphs have no portable meaning.
    return next(
        (
            name
            for name in FONTS
            if base in coverage(name)
            and (len(ch) == 1 or (base, ord(ch[1])) in variants(name))
        ),
        None,
    )


@lru_cache(maxsize=6)
def font_subset(name, chars):
    options = subset.Options()
    options.drop_tables += ["FFTM", "prop"]
    options.name_IDs = ["*"]
    options.name_languages = ["*"]
    buf = BytesIO()
    with TTFont(FONTS[name], recalcTimestamp=False) as font:
        cutter = subset.Subsetter(options=options)
        # Some renderers normalize compatibility ideographs during shaping.
        # Include both mappings in the font, never normalize the document text.
        cutter.populate(text=chars + normalize("NFC", chars))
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
            PackURI(f"/word/fonts/{FONTS[name].stem}.odttf"),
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


def _register_windows(path):
    import ctypes
    import winreg

    key = r"Software\Microsoft\Windows NT\CurrentVersion\Fonts"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as fonts:
        title = path.stem + " (TrueType)"
        try:
            existing = winreg.QueryValueEx(fonts, title)[0]
        except FileNotFoundError:
            winreg.SetValueEx(fonts, title, 0, winreg.REG_SZ, str(path))
        else:
            if Path(existing) != path:
                raise FileExistsError(f"已注册其他字体：{existing}")
            return
    if not ctypes.windll.gdi32.AddFontResourceW(str(path)):
        raise OSError("请注销并重新登录以加载字体")
    ctypes.windll.user32.SendNotifyMessageW(0xFFFF, 0x001D, 0, 0)


def install_user_fonts():
    import os
    import sys

    if os.getenv("GUJI_SKIP_FONTS") == "1":
        return
    if sys.platform == "darwin":
        folder = Path.home() / "Library/Fonts"
    elif sys.platform == "win32":
        folder = (
            Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
            / "Microsoft/Windows/Fonts"
        )
    else:
        folder = (
            Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share") / "fonts"
        )
    for source in FONTS.values():
        try:
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / source.name
            if not target.exists():
                import shutil

                print(f"为当前用户安装字体：{source.name}", flush=True)
                with source.open("rb") as src, target.open("xb") as dst:
                    try:
                        shutil.copyfileobj(src, dst)
                    except BaseException:
                        dst.close()
                        target.unlink()
                        raise
            if sys.platform == "win32":
                _register_windows(target)
        except OSError as exc:
            print(f"请手动安装 {source}：{exc}", flush=True)
