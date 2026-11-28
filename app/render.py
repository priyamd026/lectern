"""Draw lecture slides as PNG frames with Pillow, chalkboard style."""
import math
import random
import zlib
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .config import ROOT, settings

W, H = settings.width, settings.height
M = 140  # side margin

BOARD = (35, 56, 49)
PANEL = (24, 39, 34)
CHALK = (238, 234, 222)
CHALK_SOFT = (200, 207, 198)
CHALK_DIM = (140, 160, 150)
YELLOW = (242, 211, 120)
TRACK = (48, 68, 61)

FONTS = ROOT / "assets" / "fonts"


@lru_cache(maxsize=64)
def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    files = {
        "display": "InterDisplay-Bold.otf",
        "regular": "Inter-Regular.otf",
        "medium": "Inter-Medium.otf",
        "semibold": "Inter-SemiBold.otf",
        "mono": "DejaVuSansMono.ttf",
    }
    return ImageFont.truetype(str(FONTS / files[name]), size)


@lru_cache(maxsize=1)
def background() -> Image.Image:
    """Board green with faint chalk dust and a soft vignette, generated once."""
    rnd = random.Random(7)
    img = Image.new("RGB", (W, H), BOARD)
    dust = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(dust)
    for _ in range(9000):
        x, y = rnd.randrange(W), rnd.randrange(H)
        d.point((x, y), fill=rnd.randrange(10, 40))
    for _ in range(26):  # a few old eraser smudges
        x, y, r = rnd.randrange(W), rnd.randrange(H), rnd.randrange(80, 260)
        d.ellipse((x - r, y - r // 3, x + r, y + r // 3), fill=rnd.randrange(2, 5))
    dust = dust.filter(ImageFilter.GaussianBlur(1.2))
    img.paste(Image.new("RGB", (W, H), CHALK), mask=dust)
    vignette = Image.new("L", (W, H), 0)
    ImageDraw.Draw(vignette).rectangle((0, 0, W, H), outline=0)
    v = Image.radial_gradient("L").resize((W, H)).point(lambda p: int(p * 0.22))
    img.paste(Image.new("RGB", (W, H), (12, 20, 18)), mask=v)
    return img


def wrap(text: str, f: ImageFont.FreeTypeFont, width: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if f.getlength(trial) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def chalk_line(d: ImageDraw.ImageDraw, x0: int, y: int, length: int, seed: int = 0, width: int = 6) -> None:
    """A slightly wobbly hand-drawn underline."""
    rnd = random.Random(seed)
    phase = rnd.random() * 6
    pts = [(x0 + i, y + 2.2 * math.sin(i / 37 + phase) + rnd.uniform(-0.6, 0.6)) for i in range(0, length, 6)]
    d.line(pts, fill=YELLOW, width=width, joint="curve")


def footer(d: ImageDraw.ImageDraw, left: str, right: str, progress: float) -> None:
    f = font("regular", 28)
    d.text((M, H - 92), left, font=f, fill=CHALK_DIM)
    d.text((W - M - f.getlength(right), H - 92), right, font=f, fill=CHALK_DIM)
    d.rectangle((0, H - 10, W, H), fill=TRACK)
    d.rectangle((0, H - 10, int(W * max(0.0, min(1.0, progress))), H), fill=YELLOW)


def title_slide(course: str, unit: str, title: str, progress: float, agenda: list[str] | None = None,
                label: str = "Video lecture") -> Image.Image:
    """Opening card: course, unit, big title, and an 'In this lecture' agenda on the right."""
    img = background().copy()
    d = ImageDraw.Draw(img)
    d.text((M, 150), course, font=font("medium", 40), fill=CHALK_DIM)
    d.text((M, 205), unit, font=font("regular", 36), fill=CHALK_DIM)
    width = (W - 2 * M) * (0.52 if agenda else 1)
    size = 112
    while size > 60:
        f = font("display", size)
        lines = wrap(title, f, width)
        if len(lines) <= 3 and all(f.getlength(l) <= width for l in lines):
            break
        size -= 6
    y = 500 - (len(lines) - 1) * size * 0.56
    for line in lines:
        d.text((M, y), line, font=f, fill=CHALK)
        y += size * 1.12
    chalk_line(d, M, int(y + 30), 420, seed=len(title))
    if agenda:
        x0 = int(W * 0.6)
        d.rounded_rectangle((x0, 300, W - M + 40, 880), radius=24, fill=PANEL)
        d.text((x0 + 48, 340), "In this lecture", font=font("semibold", 34), fill=YELLOW)
        items = agenda[:8]
        step = min(78, 440 / max(1, len(items)))
        af = font("medium", int(min(34, step * 0.5)))
        for k, item in enumerate(items):
            yy = 420 + k * step
            num = f"{k + 1:>2}"
            d.text((x0 + 48, yy), num, font=af, fill=CHALK_DIM)
            text = item
            while af.getlength(text) > (W - M - x0 - 150) and len(text) > 3:
                text = text[:-2] + "…"
            d.text((x0 + 110, yy), text, font=af, fill=CHALK)
    footer(d, label, "", progress)
    return img


def content_slide(slide: dict, upto: int, number: str, foot: str, progress: float, done: bool = False) -> Image.Image:
    """Draw a slide with bullets 0..upto visible; bullet `upto` is the one being spoken."""
    from .visuals import draw_visual

    img = background().copy()
    d = ImageDraw.Draw(img)
    tf = font("display", 68)
    d.text((M, 108), slide["title"], font=tf, fill=CHALK)
    chalk_line(d, M, 208, int(min(tf.getlength(slide["title"]), 560)), seed=zlib.crc32(slide["title"].encode()))

    visual = slide.get("visual")
    col_w = (W - 2 * M) * (0.44 if visual else 0.86)
    top, bottom = 290, H - 150
    bullets = slide["bullets"]

    size = 50 if not visual else 42
    while size > 30:
        f = font("medium", size)
        wrapped = [wrap(b["text"], f, col_w - 70) for b in bullets]
        total = sum(len(w) * size * 1.3 for w in wrapped) + (len(bullets) - 1) * size * 0.9
        if top + total <= bottom:
            break
        size -= 2

    y = top
    for i, (b, lines) in enumerate(zip(bullets, wrapped)):
        if i > upto:
            break
        current = i == upto or done
        cy = y + size * 0.62
        if done:
            d.line([(M + 2, cy), (M + 12, cy + 11), (M + 30, cy - 13)], fill=YELLOW, width=6, joint="curve")
        elif current:
            d.ellipse((M + 4, cy - 11, M + 26, cy + 11), fill=YELLOW)
        else:
            d.ellipse((M + 7, cy - 8, M + 23, cy + 8), outline=CHALK_DIM, width=3)
        for line in lines:
            d.text((M + 62, y), line, font=f, fill=CHALK if current else CHALK_SOFT)
            y += size * 1.3
        y += size * 0.9

    if visual:
        draw_visual(d, (int(W * 0.5), top - 10, W - M + 40, bottom - 10), visual)

    footer(d, foot, number, progress)
    return img


def summary_slide(items: list[str], foot: str, progress: float) -> Image.Image:
    slide = {"title": "Key takeaways", "bullets": [{"text": t} for t in items], "visual": None}
    return content_slide(slide, len(items) - 1, "", foot, progress, done=True)


def visual_card(visual: dict) -> Image.Image:
    """A slide's visual on its own, for the study notes."""
    from .visuals import draw_visual

    img = background().crop((0, 0, 1240, 720)).copy()
    draw_visual(ImageDraw.Draw(img), (60, 50, 1180, 670), visual)
    return img
