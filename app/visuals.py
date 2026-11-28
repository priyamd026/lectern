"""Draw a slide's visual (diagram, table, chart, ...) into a box, chalkboard style.

Every visual is a small JSON object chosen by the AI; `sanitize_visual` makes sure it's
safe to draw, and `draw_visual` renders it inside (x0, y0, x1, y1).
"""
import math
import re

from PIL import ImageDraw

from . import render as R

TYPES = ("diagram", "table", "steps", "compare", "chart", "formula", "code")


# ---------------------------------------------------------------- validation
def _s(x, n=60):
    return re.sub(r"\s+", " ", re.sub(r"[*#`_$]", "", str(x if x is not None else ""))).strip()[:n]


def sanitize_visual(v) -> dict | None:
    if not isinstance(v, dict):
        return None
    t = str(v.get("type", "")).lower()
    try:
        if t == "diagram":
            nodes, ids = [], set()
            for n in (v.get("nodes") or [])[:9]:
                if isinstance(n, str):
                    n = {"id": n, "label": n}
                nid, label = _s(n.get("id"), 40), _s(n.get("label") or n.get("id"), 40)
                if nid and nid not in ids:
                    ids.add(nid)
                    nodes.append({"id": nid, "label": label})
            edges = []
            for e in (v.get("edges") or [])[:14]:
                a, b = _s(e.get("from"), 40), _s(e.get("to"), 40)
                if a in ids and b in ids:
                    edges.append({"from": a, "to": b, "label": _s(e.get("label"), 24)})
            style = "states" if str(v.get("style", "")).lower().startswith("state") else "flow"
            # A "diagram" with no arrows is just loose boxes (e.g. K-map labels): not worth drawing.
            return {"type": t, "style": style, "nodes": nodes, "edges": edges} if len(nodes) >= 2 and edges else None
        if t == "table":
            headers = [_s(h, 28) for h in (v.get("headers") or [])[:6]]
            rows = [[_s(c, 28) for c in r[: len(headers) or 6]] for r in (v.get("rows") or [])[:9] if isinstance(r, list)]
            if not headers and rows:
                headers, rows = rows[0], rows[1:]
            rows = [r + [""] * (len(headers) - len(r)) for r in rows]
            return {"type": t, "headers": headers, "rows": rows} if headers and rows else None
        if t == "steps":
            items = [_s(i, 70) for i in (v.get("items") or [])[:6] if _s(i)]
            return {"type": t, "items": items} if len(items) >= 2 else None
        if t == "compare":
            sides = []
            for key in ("left", "right"):
                side = v.get(key) or {}
                pts = [_s(p, 50) for p in (side.get("points") or [])[:5] if _s(p)]
                sides.append({"title": _s(side.get("title"), 30) or key.title(), "points": pts})
            return {"type": t, "left": sides[0], "right": sides[1]} if sides[0]["points"] and sides[1]["points"] else None
        if t == "chart":
            labels = [_s(l, 16) for l in (v.get("labels") or [])[:8]]
            values = []
            for x in (v.get("values") or [])[: len(labels)]:
                values.append(float(x))
            if len(values) >= 2 and len(values) == len(labels) and max(values) > 0:
                return {"type": t, "labels": labels, "values": values, "unit": _s(v.get("unit"), 16),
                        "title": _s(v.get("title"), 40)}
            return None
        if t == "formula":
            lines = v.get("lines") or ([v["text"]] if v.get("text") else [])
            lines = [_s(l, 60) for l in lines[:4] if _s(l)]
            return {"type": t, "lines": lines, "caption": _s(v.get("caption"), 70)} if lines else None
        if t == "code":
            text = str(v.get("text") or v.get("code") or "")
            if "\n" not in text and "\\n" in text:
                text = text.replace("\\n", "\n").replace("\\t", "    ")
            text = "\n".join(l.rstrip()[:200] for l in text.strip("\n").splitlines()[:14])
            return {"type": t, "text": text} if text.strip() else None
    except (TypeError, ValueError, AttributeError):
        return None
    return None


# ---------------------------------------------------------------- helpers
def _fit(text, style, max_size, min_size, width, max_lines=3):
    size = max_size
    while True:
        f = R.font(style, size)
        lines = R.wrap(text, f, width)
        if (len(lines) <= max_lines and all(f.getlength(l) <= width for l in lines)) or size <= min_size:
            return f, lines[:max_lines], size
        size -= 2


def _center_text(d, cx, cy, lines, f, size, fill):
    lh = size * 1.18
    y = cy - lh * len(lines) / 2 + (lh - size) / 2 - size * 0.08
    for line in lines:
        d.text((cx - f.getlength(line) / 2, y), line, font=f, fill=fill)
        y += lh


def _arrow(d, p, q, color=R.CHALK_SOFT, width=4, head=16):
    d.line([p, q], fill=color, width=width)
    ang = math.atan2(q[1] - p[1], q[0] - p[0])
    a1, a2 = ang + math.pi - 0.42, ang + math.pi + 0.42
    d.polygon([q, (q[0] + head * math.cos(a1), q[1] + head * math.sin(a1)),
               (q[0] + head * math.cos(a2), q[1] + head * math.sin(a2))], fill=color)


def _bezier(p0, p1, p2, n=28):
    return [((1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * p1[0] + t * t * p2[0],
             (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * p1[1] + t * t * p2[1]) for t in (i / n for i in range(n + 1))]


_pending_labels = []


def _label(d, x, y, text):
    if text:
        _pending_labels.append((x, y, text))


def _flush_labels(d):
    for x, y, text in _pending_labels:
        _draw_label(d, x, y, text)
    _pending_labels.clear()


def _draw_label(d, x, y, text):
    f = R.font("medium", 24)
    w = f.getlength(text)
    d.rounded_rectangle((x - w / 2 - 10, y - 18, x + w / 2 + 10, y + 18), radius=10, fill=R.PANEL)
    d.text((x - w / 2, y - 15), text, font=f, fill=R.YELLOW)


# ---------------------------------------------------------------- renderers
def _diagram(d, box, v):
    x0, y0, x1, y1 = box
    nodes, edges = v["nodes"], v["edges"]
    ids = [n["id"] for n in nodes]
    # Layer nodes by BFS distance from the first node / sources, so flows read in order.
    incoming = {i: 0 for i in ids}
    for e in edges:
        if e["from"] != e["to"]:
            incoming[e["to"]] += 1
    level = {}
    frontier = [i for i in ids if incoming[i] == 0] or [ids[0]]
    for i in frontier:
        level[i] = 0
    while frontier:
        nxt = []
        for a in frontier:
            for e in edges:
                if e["from"] == a and e["to"] not in level:
                    level[e["to"]] = level[a] + 1
                    nxt.append(e["to"])
        frontier = nxt
    for i in ids:  # unreachable nodes go at the end
        level.setdefault(i, max(level.values(), default=-1) + 1)
    layers = {}
    for i in ids:
        layers.setdefault(level[i], []).append(i)
    n_layers = len(layers)
    states = v["style"] == "states"
    horizontal = n_layers <= 4 and max(len(l) for l in layers.values()) <= 3
    circular = states and len(ids) >= 3

    pos, size = {}, {}
    W, H = x1 - x0, y1 - y0
    for li, members in sorted(layers.items()):
        for k, nid in enumerate(members):
            if horizontal:
                cx = x0 + W * (li + 0.5) / n_layers
                cy = y0 + H * (k + 0.5) / len(members)
            else:
                cx = x0 + W * (k + 0.5) / len(members)
                cy = y0 + H * (li + 0.5) / n_layers
            pos[nid] = (cx, cy)
    slot_w = (W / n_layers if horizontal else W / max(len(l) for l in layers.values())) - 50
    slot_h = (H / max(len(l) for l in layers.values()) if horizontal else H / n_layers) - 56
    center = (x0 + W / 2, y0 + H / 2)
    if circular:  # textbook state-diagram layout: states around a ring, in visiting order
        order = sorted(ids, key=lambda i: (level[i], ids.index(i)))
        rx, ry = W / 2 - 110, H / 2 - 110
        for k, nid in enumerate(order):
            ang = -math.pi / 2 + 2 * math.pi * k / len(order) - (math.pi / len(order) if len(order) % 2 == 0 else 0)
            pos[nid] = (center[0] + rx * math.cos(ang), center[1] + ry * math.sin(ang))
        slot_w = slot_h = min(rx, ry) * 2 * math.sin(math.pi / len(order)) - 30
        level = {nid: k for k, nid in enumerate(order)}
    labels = {n["id"]: n["label"] for n in nodes}

    for nid in ids:
        if states:
            r = max(46, min(80, slot_h / 2, slot_w / 2))
            size[nid] = ("circle", r)
        else:
            f, lines, s = _fit(labels[nid], "semibold", 32, 20, min(340, slot_w) - 36)
            bw = min(min(360, slot_w), max(230, max(f.getlength(l) for l in lines) + 56))
            bh = min(max(60, slot_h), max(78, len(lines) * s * 1.18 + 40))
            size[nid] = ("box", bw, bh)

    def border(nid, toward):
        cx, cy = pos[nid]
        dx, dy = toward[0] - cx, toward[1] - cy
        dist = math.hypot(dx, dy) or 1
        if size[nid][0] == "circle":
            r = size[nid][1] + 4
            return (cx + dx / dist * r, cy + dy / dist * r)
        _, bw, bh = size[nid]
        sx = (bw / 2 + 4) / abs(dx) if dx else 1e9
        sy = (bh / 2 + 4) / abs(dy) if dy else 1e9
        s = min(sx, sy)
        return (cx + dx * s, cy + dy * s)

    pairs = {(e["from"], e["to"]) for e in edges}
    for e in edges:
        a, b = e["from"], e["to"]
        if a == b:  # self loop, pointing away from the diagram's centre
            cx, cy = pos[a]
            ux, uy = cx - center[0], cy - center[1]
            L = math.hypot(ux, uy)
            ux, uy = (ux / L, uy / L) if L > 1 else (0, -1)
            px, py = -uy, ux
            r = size[a][1] if size[a][0] == "circle" else max(size[a][1], size[a][2]) / 2
            p0 = (cx + ux * r + px * 24, cy + uy * r + py * 24)
            p2 = (cx + ux * r - px * 24, cy + uy * r - py * 24)
            ctrl = (cx + ux * (r + 120), cy + uy * (r + 120))
            pts = _bezier(p0, ctrl, p2)
            d.line(pts, fill=R.CHALK_SOFT, width=4)
            _arrow(d, pts[-4], pts[-1])
            _label(d, cx + ux * (r + 78), cy + uy * (r + 78), e["label"])
            continue
        pa, pb = pos[a], pos[b]
        backward = (b, a) in pairs or (not circular and level[b] <= level[a])
        if backward:  # curve it so two-way / back edges don't overlap
            mx, my = (pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2
            dx, dy = pb[0] - pa[0], pb[1] - pa[1]
            L = math.hypot(dx, dy) or 1
            bend = max(70, (0.22 if circular else 0.42) * L)
            ctrl = (mx - dy / L * bend, my + dx / L * bend)
            s, t = border(a, ctrl), border(b, ctrl)
            pts = _bezier(s, ctrl, t)
            d.line(pts, fill=R.CHALK_SOFT, width=4)
            _arrow(d, pts[-4], pts[-1])
            _label(d, (pts[14][0]), (pts[14][1]), e["label"])
        else:
            s, t = border(a, pb), border(b, pa)
            _arrow(d, s, t)
            k = 0.5 if not circular else 0.38  # off-centre so crossing edges don't stack labels
            _label(d, s[0] + (t[0] - s[0]) * k, s[1] + (t[1] - s[1]) * k, e["label"])

    for i, nid in enumerate(ids):
        cx, cy = pos[nid]
        first = i == 0
        if size[nid][0] == "circle":
            r = size[nid][1]
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=R.PANEL, outline=R.YELLOW if first else R.CHALK, width=5)
            f, lines, s = _fit(labels[nid], "semibold", 30, 18, r * 1.6, 2)
        else:
            _, bw, bh = size[nid]
            d.rounded_rectangle((cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2), radius=16, fill=R.PANEL,
                                outline=R.YELLOW if first else R.CHALK, width=4)
            f, lines, s = _fit(labels[nid], "semibold", 30, 20, bw - 30)
        _center_text(d, cx, cy, lines, f, s, R.CHALK)
    _flush_labels(d)


def _table(d, box, v):
    x0, y0, x1, y1 = box
    headers, rows = v["headers"], v["rows"]
    ncol, nrow = len(headers), len(rows) + 1
    W = x1 - x0
    rh = min(78, (y1 - y0) / nrow)
    size = int(min(32, rh * 0.48))
    # column widths from content
    def need(c):
        f = R.font("medium", size)
        return max([f.getlength(headers[c])] + [f.getlength(r[c]) for r in rows]) + 40
    widths = [need(c) for c in range(ncol)]
    scale = min(1.0, W / sum(widths))
    if scale < 1:
        size = max(18, int(size * scale))
    widths = [w * W / sum(widths) for w in widths]
    total_h = rh * nrow
    ty = y0 + ((y1 - y0) - total_h) / 2
    d.rounded_rectangle((x0, ty, x1, ty + rh), radius=12, fill=R.PANEL)
    for r in range(nrow):
        y = ty + r * rh
        cells = headers if r == 0 else rows[r - 1]
        f = R.font("semibold" if r == 0 else "regular", size)
        x = x0
        for c, cell in enumerate(cells):
            text = cell
            while f.getlength(text) > widths[c] - 24 and len(text) > 2:
                text = text[:-2] + "…"
            d.text((x + widths[c] / 2 - f.getlength(text) / 2, y + rh / 2 - size * 0.62), text, font=f,
                   fill=R.YELLOW if r == 0 else R.CHALK)
            x += widths[c]
        if r > 0:
            d.line([(x0 + 8, y), (x1 - 8, y)], fill=R.TRACK, width=2)
    x = x0
    for w in widths[:-1]:
        x += w
        d.line([(x, ty + 10), (x, ty + total_h - 10)], fill=R.TRACK, width=2)


def _steps(d, box, v):
    x0, y0, x1, y1 = box
    items = v["items"]
    n = len(items)
    gap = (y1 - y0) / n
    r = min(34, gap * 0.32)
    for i, text in enumerate(items):
        cy = y0 + gap * (i + 0.5)
        cx = x0 + r + 6
        if i < n - 1:
            d.line([(cx, cy + r + 8), (cx, cy + gap - r - 8)], fill=R.CHALK_DIM, width=4)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=R.YELLOW)
        nf = R.font("display", int(r * 1.05))
        num = str(i + 1)
        d.text((cx - nf.getlength(num) / 2, cy - r * 0.62), num, font=nf, fill=R.PANEL)
        f, lines, s = _fit(text, "medium", 34, 22, x1 - (cx + r + 30), 2)
        ty = cy - len(lines) * s * 1.2 / 2
        for line in lines:
            d.text((cx + r + 28, ty), line, font=f, fill=R.CHALK)
            ty += s * 1.2


def _compare(d, box, v):
    x0, y0, x1, y1 = box
    mid = (x0 + x1) / 2
    cols = [(v["left"], x0, mid - 14), (v["right"], mid + 14, x1)]

    def layout(side, a, b):
        f, tl, ts = _fit(side["title"], "display", 38, 26, b - a - 56, 2)
        pts = [_fit(p, "medium", 30, 22, b - a - 96, 3) for p in side["points"]]
        h = 36 + len(tl) * ts * 1.15 + 22 + sum(len(pl) * ps * 1.25 + 18 for _, pl, ps in pts) + 22
        return f, tl, ts, pts, h

    laid = [layout(side, a, b) for side, a, b in cols]
    h = min(y1 - y0, max(l[4] for l in laid))
    top = y0 + ((y1 - y0) - h) / 2
    for (side, a, b), (f, tl, ts, pts, _) in zip(cols, laid):
        d.rounded_rectangle((a, top, b, top + h), radius=18, fill=R.PANEL)
        y = top + 32
        for line in tl:
            d.text((a + 30, y), line, font=f, fill=R.YELLOW)
            y += ts * 1.15
        y += 22
        for pf, plines, ps in pts:
            d.ellipse((a + 32, y + ps * 0.4, a + 44, y + ps * 0.4 + 12), fill=R.CHALK_SOFT)
            for line in plines:
                d.text((a + 62, y), line, font=pf, fill=R.CHALK)
                y += ps * 1.25
            y += 18


def _chart(d, box, v):
    x0, y0, x1, y1 = box
    labels, values = v["labels"], v["values"]
    top = y0 + (60 if v["title"] else 20)
    if v["title"]:
        tf = R.font("semibold", 30)
        d.text((x0, y0), v["title"], font=tf, fill=R.CHALK_SOFT)
    base = y1 - 60
    vmax = max(values)
    n = len(values)
    slot = (x1 - x0) / n
    bw = min(110, slot * 0.6)
    vf, lf = R.font("semibold", 28), R.font("regular", 24)
    for i, (lab, val) in enumerate(zip(labels, values)):
        cx = x0 + slot * (i + 0.5)
        h = (base - top - 40) * max(0, val) / vmax
        d.rounded_rectangle((cx - bw / 2, base - h, cx + bw / 2, base), radius=8,
                            fill=R.YELLOW if val == vmax else R.CHALK_DIM)
        txt = (f"{val:g}" + (f" {v['unit']}" if v["unit"] else ""))
        d.text((cx - vf.getlength(txt) / 2, base - h - 38), txt, font=vf, fill=R.CHALK)
        lab = lab if lf.getlength(lab) < slot - 6 else lab[: max(3, int(len(lab) * (slot - 6) / lf.getlength(lab))) - 1] + "…"
        d.text((cx - lf.getlength(lab) / 2, base + 14), lab, font=lf, fill=R.CHALK_SOFT)
    d.line([(x0, base), (x1, base)], fill=R.CHALK_DIM, width=3)


def _formula(d, box, v):
    x0, y0, x1, y1 = box
    lines = v["lines"]
    size = 64
    while size > 28:
        f = R.font("mono", size)
        if max(f.getlength(l) for l in lines) <= (x1 - x0 - 60) and len(lines) * size * 1.6 <= (y1 - y0 - 120):
            break
        size -= 4
    f = R.font("mono", size)
    total = len(lines) * size * 1.6
    y = y0 + (y1 - y0 - total) / 2 - (30 if v["caption"] else 0)
    for i, l in enumerate(lines):
        d.text(((x0 + x1) / 2 - f.getlength(l) / 2, y), l, font=f, fill=R.YELLOW if i == 0 else R.CHALK)
        y += size * 1.6
    if v["caption"]:
        cf, clines, cs = _fit(v["caption"], "regular", 28, 20, x1 - x0 - 60, 2)
        y += 20
        for l in clines:
            d.text(((x0 + x1) / 2 - cf.getlength(l) / 2, y), l, font=cf, fill=R.CHALK_SOFT)
            y += cs * 1.25


def _code(d, box, v):
    x0, y0, x1, y1 = box
    raw = v["text"].splitlines() or [""]
    inner_w, inner_h = x1 - x0 - 80, y1 - y0 - 70
    cs = 34
    while True:
        cf = R.font("mono", cs)
        per_line = max(10, int(inner_w // cf.getlength("M")))
        lines = []
        for line in raw:
            indent = len(line) - len(line.lstrip())
            while len(line) > per_line:
                cut = line.rfind(" ", indent + 1, per_line)
                cut = cut if cut > indent else per_line
                lines.append(line[:cut])
                line = " " * (indent + 2) + line[cut:].lstrip()
            lines.append(line)
        if len(lines) * cs * 1.45 <= inner_h or cs <= 22:
            break
        cs -= 2
    lines = lines[: int(inner_h // (cs * 1.45))]
    y1 = min(y1, int(y0 + 80 + len(lines) * cs * 1.45))
    d.rounded_rectangle((x0, y0, x1, y1), radius=22, fill=R.PANEL)
    y = y0 + 40
    for line in lines:
        d.text((x0 + 40, y), line, font=cf, fill=R.YELLOW if line.lstrip().startswith(("#", "//")) else R.CHALK)
        y += cs * 1.45


DRAW = {"diagram": _diagram, "table": _table, "steps": _steps, "compare": _compare,
        "chart": _chart, "formula": _formula, "code": _code}


def draw_visual(d: ImageDraw.ImageDraw, box, visual: dict) -> None:
    try:
        DRAW[visual["type"]](d, box, visual)
    except Exception as e:  # noqa: BLE001  (a bad visual must never break the video)
        print(f"[visual] couldn't draw {visual.get('type')}: {e}", flush=True)
