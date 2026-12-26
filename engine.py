import os
import re
import threading
from functools import lru_cache

import layout
import pypdfium2 as pdf

from download import files, root

os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
os.environ["HF_HUB_OFFLINE"] = "1"
lock = threading.Lock()
# Only the single OCR worker uses this event; the UI sets it for its active book.
cancel = threading.Event()


class RecognitionStopped(Exception):
    pass


x = ["left", "right", "far_left", "far_right"]
y = ["up", "down", "far_up", "far_down"]
relations = {f"<{v}>" for v in x + y + [a + "|" + b for a in x for b in y]}
rel = re.compile("|".join(map(re.escape, relations)))


def ready():
    return all(
        (root / f).is_file() and (root / f).stat().st_size == s
        for f, (s, _) in files.items()
    )


def page_count(path):
    with lock, pdf.PdfDocument(path) as doc:
        return len(doc)


def render(path, n):
    with lock, pdf.PdfDocument(path) as doc:
        page = doc[n - 1]
        w, h = page.get_size()
        if min(w, h) <= 0 or max(w, h) > 30 * min(w, h):
            raise ValueError("异常页面尺寸")
        return page.render(scale=2400 / max(w, h)).to_pil().convert("RGB").copy()


@lru_cache(1)
def runtime():
    import torch
    from transformers import AutoModelForImageTextToText, AutoProcessor

    device = choose_device(torch)
    dtype = torch.float32 if device == "cpu" else torch.bfloat16
    if device in ("cuda", "xpu") and not getattr(torch, device).is_bf16_supported():
        dtype = torch.float16
    p = AutoProcessor.from_pretrained(str(root), local_files_only=True)
    p.image_max_pixels = 1048576
    p.image_min_pixels = 1024
    p.image_do_pan_and_scan = False
    p.crop_to_patches = False
    m = (
        AutoModelForImageTextToText.from_pretrained(
            str(root),
            local_files_only=True,
            dtype=dtype,
            attn_implementation="eager",
        )
        .to(device=device, dtype=dtype)
        .eval()
    )
    return p, m


def recognize(im):
    if cancel.is_set():
        raise RecognitionStopped
    import torch

    p, m = runtime()
    if m.device.type == "mps":
        torch.mps.empty_cache()
    scale = min(
        1, (int(os.getenv("OCR_PIXELS", "660000")) / (im.width * im.height)) ** 0.5
    )
    if scale < 1:
        im = im.resize((int(im.width * scale), int(im.height * scale)))
    prompt = p.apply_chat_template(
        [
            {
                "role": "user",
                "content": [
                    {"type": "image"},
                    {"type": "text", "text": "Text Recognition:"},
                ],
            }
        ],
        tokenize=False,
        add_generation_prompt=True,
    )
    batch = p(text=prompt, images=[im], return_tensors="pt").to(m.device)
    probs = []

    def monitor(input_ids, scores):
        probs.append(scores.float().softmax(-1).amax(-1).detach())
        return scores

    from transformers import StoppingCriteriaList, StoppingCriteria

    class LoopGuard(StoppingCriteria):
        repeated = False

        def __call__(self, input_ids, scores, **kwargs):
            if cancel.is_set():
                return True
            if len(probs) % 64 == 0 and len(probs) >= 128:
                seq = input_ids[0, -128:].tolist()
                self.repeated = any(seq[-4 * k :] == seq[-k:] * 4 for k in range(6, 33))
            return self.repeated

    guard = LoopGuard()
    with torch.inference_mode():
        ids = m.generate(
            **batch,
            max_new_tokens=8192,
            stopping_criteria=StoppingCriteriaList([guard]),
            use_cache=True,
            do_sample=False,
            logits_processor=[monitor],
        )[0, batch.input_ids.shape[1] :].tolist()
    if cancel.is_set():
        raise RecognitionStopped
    confidence = torch.cat(probs).cpu().tolist() if probs else []
    raw = p.decode(ids, skip_special_tokens=False)
    for t in p.tokenizer.all_special_tokens:
        if t not in relations:
            raw = raw.replace(t, "")
    issues = []
    if guard.repeated:
        issues.append("重复生成中止，需检查末尾是否缺文")
    if len(ids) >= 8192:
        issues.append("达到长度上限，检查末尾")
    for i, v in enumerate(confidence):
        if v < 0.70:
            s = p.decode(ids[i : i + 1], skip_special_tokens=False)
            if s not in relations and s.strip():
                issues.append(
                    "低分词元 "
                    + s
                    + " · "
                    + str(round(v * 100))
                    + "% ｜"
                    + p.decode(ids[max(i - 4, 0) : i + 5], skip_special_tokens=True)
                )
    return raw, issues, str(m.device)


def analyze(text):
    issues = []
    if not text.strip():
        issues.append("空白或未识别")
    if re.search(r"[□�〓?？]", text):
        issues.append("存在疑字或问号")
    if re.search(r"(.{3,24})\1{3,}", text):
        issues.append("连续重复")
    lines = text.splitlines()
    mx = max(map(len, lines), default=0)
    for i, line in enumerate(lines[1:-1], 2):
        if 0 < len(line.strip()) <= mx * 0.5 and mx >= 8:
            issues.append(f"第 {i} 行偏短，核对夹注或断行")
    return issues


def process(path, n, mode):
    im = render(path, n)
    blocks = []
    issues = []
    rects = [(0, 0, im.width, im.height)]
    if mode != "whole":
        h = im.width // 2
        rects = [(0, 0, h, im.height), (h, 0, im.width, im.height)]
        if mode == "rtl":
            rects.reverse()
        issues.append("对开切分：检查中缝缺字")
    for box in rects:
        raw, notes, device = recognize(im.crop(box))
        issues.extend(notes)
        blocks.append(dict(box=box, raw=raw, device=device))
    text = "\n".join(rel.sub("\n", b["raw"]) for b in blocks)
    return text, dict(blocks=blocks, image_size=im.size, issues=issues + analyze(text))


def choose_device(torch):
    requested = os.getenv("OCR_DEVICE", "auto").lower()
    for d in ("cuda", "xpu", "mps"):
        backend = getattr(torch.backends if d == "mps" else torch, d, None)
        if requested in ("auto", d) and backend and backend.is_available():
            return d
    return "cpu"


def plans(path, count, mode):
    for n in range(1, count + 1):
        if mode == "whole":
            yield dict(source_page=n, position="整页")
            continue
        im = render(path, n)
        for position, box in layout.split(im, mode):
            yield dict(source_page=n, position=position, box=box, source_size=im.size)


def process_leaf(path, n, mode, plan):
    if "source_page" not in plan:
        return process(path, n, mode)
    im = render(path, plan["source_page"])
    box = plan.get("box", [0, 0, *im.size])
    leaf = im.crop(box)

    def bounds(key):
        return tuple(round(f * size) for f, size in zip(plan[key], leaf.size * 2))

    blocks = []
    issues = []
    if plan.get("excluded"):
        leaf.paste("white", bounds("excluded"))
        issues.append("本次识别已跳过框选区域，请核对边界")
    if plan.get("first_zone"):
        zone = bounds("first_zone")
        raw, notes, device = recognize(leaf.crop(zone))
        if not raw.strip():
            raise ValueError("单独识别区没有识别出文字，请调整框选")
        blocks.append(
            dict(
                box=[a + b for a, b in zip(zone, tuple(box[:2]) * 2)],
                raw=raw,
                device=device,
            )
        )
        issues.extend(notes)
        issues.append("框选释文排在正文之前，请核对顺序")
        leaf.paste("white", zone)
    raw, notes, device = recognize(leaf)
    issues.extend(notes)
    blocks.append(dict(box=box, raw=raw, device=device))
    text = "\n".join(rel.sub("\n", b["raw"]) for b in blocks)
    if plan["position"] != "整页":
        issues.append("核对中缝、版心和外侧边界，可切换原 PDF 全页")
    return text, dict(
        **plan, blocks=blocks, image_size=leaf.size, issues=issues + analyze(text)
    )
