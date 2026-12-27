import numpy as np


def runs(mask):
    return np.flatnonzero(np.diff(np.r_[0, mask, 0])).reshape(-1, 2).tolist()


def bounds(a):
    ix = np.flatnonzero(a > 0.022)
    return (int(ix[0]), int(ix[-1]) + 1) if ix.size else (0, len(a))


def split(im, mode="auto"):
    ink = np.array(im.convert("L")) < 155
    h, w = ink.shape
    if mode == "whole":
        return [("整页", [0, 0, w, h])]
    rows = ink.mean(1)
    gaps = [
        (b - a, (a + b) // 2)
        for a, b in runs(rows < 0.012)
        if 0.31 * h < (a + b) / 2 < 0.69 * h
        and b - a > 0.026 * h
        and rows[:a].mean() > 0.035
        and rows[b:].mean() > 0.035
    ]
    mid = max(gaps, default=(0, h // 2))[1]
    bands = (
        [(0, mid, "上"), (mid, h, "下")]
        if mode == "quad" or mode == "auto" and gaps
        else [(0, h, "")]
    )
    result = []
    for t, b, prefix in bands:
        top, bot = bounds(rows[t:b])
        area = ink[t + top : t + bot]
        cols = area.mean(0)
        l, r = bounds(cols)
        # Outer rules are better anchors than running titles in the margin.
        rules = np.flatnonzero(cols > 0.57)
        if rules.size and rules[0] < w * 0.18 and rules[-1] > w * 0.82:
            l, r = int(rules[0]), int(rules[-1]) + 1
        if mode == "auto" and (r - l) < 1.17 * (bot - top):
            result.append((prefix or "整页", [0, t, w, b]))
            continue
        center = (l + r) // 2
        radius = int((r - l) * 0.09)
        head = area[: max(1, len(area) // 6)].mean(0)
        panels = [
            (y - x, x, y)
            for x, y in runs(np.convolve(head, np.ones(11) / 11, "same") > 0.5)
            if abs((x + y) / 2 - center) < radius
            and 0.012 * w < y - x < 0.055 * w
            and cols[x:y].mean() > 0.26
        ]
        a = z = center
        if panels:
            _, x, y = max(panels)
            a = x + int(w * 0.002)
            z = y - int(w * 0.002)
        else:
            spaces = [
                (y - x, (x + y) // 2)
                for x, y in runs(cols < 0.008)
                if abs((x + y) / 2 - center) < radius and y - x > 0.012 * w
            ]
            if spaces:
                a = z = max(spaces)[1]
        start, end = 0, w
        if panels and rules.size and r == int(rules[-1]) + 1:
            start, end = max(0, l - int(0.012 * w)), min(w, r + int(0.012 * w))
        pair = [(prefix + "右", [z, t, end, b]), (prefix + "左", [start, t, a, b])]
        result.extend(pair[::-1] if mode == "ltr" else pair)
    if mode == "auto" and len(result) == 3:
        return [("整页", [0, 0, w, h])]
    return result


def framed_gaps(im, text):
    """Check OCR candidates against repeated hollow rectangles on a regular ruled leaf."""
    from collections import Counter

    lines = text.split("\n")
    if len(lines) < 5 or text.count("口") + text.count("○") < 2:
        return text
    height, count = Counter(map(len, lines)).most_common(1)[0]
    if count < len(lines) * 0.65 or height < 10:
        return text
    ink = np.asarray(im.convert("L")) < 150
    rules = runs(ink.mean(1) > 0.5)
    if len(rules) != 2:
        return text
    top, bottom = rules[0][1], rules[1][0]
    dy = (bottom - top) / height
    dx = im.width / len(lines)
    if dy < 14 or not 0.7 < dx / dy < 2.2:
        return text
    hits = []
    for col, line in enumerate(lines):
        if len(line) != height:
            continue
        x = round(im.width - (col + 0.5) * dx)
        for row, ch in enumerate(line):
            if ch not in "口○":
                continue
            y = round(top + (row + 0.5) * dy)
            r = round(dy * 0.66)
            patch = ink[
                max(0, y - r) : y + r, max(0, x - round(dx * 0.5)) : x + round(dx * 0.5)
            ]
            # A pale centre bounded by four nearly straight strokes.
            for left, right in runs(~patch[r]):
                if not 0.32 * dy < right - left < 0.65 * dy:
                    continue
                mid = (left + right) // 2
                holes = [(a, b) for a, b in runs(~patch[:, mid]) if a <= r < b]
                if not holes:
                    continue
                a, b = holes[0]
                if (
                    not 0.32 * dy < b - a < 0.65 * dy
                    or min(a, left, len(patch) - b, patch.shape[1] - right) < 3
                ):
                    continue
                if patch[a + 1 : b - 1, left + 1 : right - 1].mean() > 0.06:
                    continue
                sides = [
                    patch[a - 3 : a + 1, left:right].any(0),
                    patch[b - 1 : b + 3, left:right].any(0),
                    patch[a:b, left - 3 : left + 1].any(1),
                    patch[a:b, right - 1 : right + 3].any(1),
                ]
                if min(side.mean() for side in sides) > 0.83:
                    hits.append((col, row, right - left, b - a))
                    break
    for i, j, w, h in hits:
        if (
            sum(
                abs(w - u) <= dy * 0.11 and abs(h - v) <= dy * 0.11
                for _, _, u, v in hits
            )
            >= 2
        ):
            lines[i] = lines[i][:j] + "〓" + lines[i][j + 1 :]
    return "\n".join(lines)


def _column_cells(profile, count, width):
    # A single character can be several islands of ink (一、二、三), or touch
    # the next. Fit a repeated pitch to the whitespace, not to stroke count.
    ink = np.flatnonzero(profile > 1)
    if not ink.size or count < 3:
        return {}
    lo, hi = int(ink[0]), int(ink[-1]) + 1
    pitch = (hi - lo) / count
    if count >= 10 and 0.72 * width <= pitch <= 1.45 * width:
        # Search for an inset at each end; short first/last glyphs may be centered.
        pad = round(pitch * 0.44)
        ends = np.linspace(0, pad, 12)
        a, b = np.meshgrid(ends, ends)
        cuts = (
            np.linspace(lo - a.ravel(), hi + b.ravel(), count + 1, axis=1)
            .round()
            .astype(int)
        )
        cuts = cuts[(cuts[:, 0] >= 0) & (cuts[:, -1] <= len(profile))]
        if len(cuts):
            cost = profile[cuts[:, 1:-1]]
            score = np.minimum(cost, 6).sum(1)
            best = cuts[score.argmin()]
            radius = max(2, round(pitch * 0.10))
            edges = [lo]
            for y in best[1:-1]:
                j = np.arange(y - radius, y + radius + 1)
                k = j[np.argmin(profile[j] * pitch + abs(j - y))]
                edges.append(int(k) if profile[k] <= 1 else None)
            edges.append(hi)
            if edges.count(None) > count * 0.15:
                return {}
            cells = {}
            for i, (a, b) in enumerate(zip(edges, edges[1:])):
                if a is None or b is None:
                    continue
                pixels = ink[(ink >= a) & (ink < b)]
                if not pixels.size:
                    return {}
                cells[i] = (int(pixels[0]), int(pixels[-1]) + 1)
            return cells
    cells = runs(profile > 1)
    if len(cells) != count:
        return {}
    centers = np.array([a + b for a, b in cells]) / 2
    gaps = np.diff(centers)
    if gaps.min() < 0.55 * np.median(gaps) or gaps.max() > 1.5 * np.median(gaps):
        return {}
    return dict(enumerate(cells))


def vertical_glyph_boxes(im, lines, targets):
    """Suggest crops only on ruled, right-to-left leaves with matching projections."""
    ink = np.asarray(im.convert("L")) < 150
    h, w = ink.shape
    rules = np.flatnonzero(ink.mean(1) > 0.5)
    if not rules.size or rules[-1] - rules[0] < h * 0.4:
        return {}
    middle = (rules[0] + rules[-1]) // 2
    pad = max(3, w // 150)
    top = int(rules[rules < middle][-1]) + pad
    bottom = int(rules[rules > middle][0]) - pad
    area = ink[top:bottom]
    if not area.size:
        return {}
    columns = runs(area.sum(0) > max(5, h // 240))
    if len(columns) != len(lines) + 2 or len(lines) < 4:
        return {}
    for x, y in (columns[0], columns[-1]):
        if area[:, x:y].mean(0).max() < 0.5:
            return {}
    boxes = {}
    cache = {}
    for offset, col, index in targets:
        left, right = columns[-2 - col]
        width = right - left
        if width < 10:
            continue
        if col not in cache:
            cache[col] = _column_cells(
                area[:, left:right].sum(1), len(lines[col]), width
            )
        cells = cache[col]
        if index not in cells:
            continue
        a, b = cells[index]
        if not 0.08 * width <= b - a <= 1.5 * width:
            continue
        margin = max(1, width // 16)
        # Never borrow ink from a neighbouring character.
        rows = area[:, left:right].sum(1)
        while a > 0 and rows[a - 1] <= 1 and a > cells[index][0] - margin:
            a -= 1
        while b < len(rows) and rows[b] <= 1 and b < cells[index][1] + margin:
            b += 1
        boxes[offset] = [
            max(0, left - margin) / w,
            (top + a) / h,
            min(w, right + margin) / w,
            (top + b) / h,
        ]
    return boxes
