"""Exercise real inference on a generated Chinese test scan, outside the library."""

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from engine import ready, recognize, rel


def run():
    if not ready():
        raise RuntimeError("权重尚未就绪")
    font = next(
        (
            p
            for p in [
                "/System/Library/Fonts/Supplemental/Songti.ttc",
                "/System/Library/Fonts/PingFang.ttc",
                "C:/Windows/Fonts/simsun.ttc",
                str(Path(__file__).resolve().parent / "fonts/HanaMinA.ttf"),
            ]
            if Path(p).exists()
        ),
        None,
    )
    if not font:
        raise RuntimeError("未找到中文字体")
    image = Image.new("RGB", (400, 600), "white")
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(
        ["天地玄黃宇宙洪荒", "日月盈昃辰宿列張", "寒來暑往秋收冬藏"]
    ):
        for j, ch in enumerate(line):
            draw.text(
                (282 - 106 * i, 36 + 65 * j),
                ch,
                font=ImageFont.truetype(
                    font, 51, index=7 if font.endswith("Songti.ttc") else 0
                ),
                fill="black",
            )
    raw, issues, device = recognize(image)
    ok = "天地玄黃" in rel.sub("", raw) and "秋收冬藏" in rel.sub("", raw)
    print(
        json.dumps(
            dict(device=device, raw=raw, issues=issues, passed=ok), ensure_ascii=False
        ),
        flush=True,
    )
    if not ok:
        raise RuntimeError("校样首尾未匹配，请检查推理输出")


if __name__ == "__main__":
    run()
