"""Read a syllabus (PDF or pasted text) and turn it into units and topics."""
import io
import re

from .config import settings
from .llm import LLMError, chat_json, read_image_text

MAX_UNITS, MAX_TOPICS = 20, 40


class SyllabusError(ValueError):
    pass


def pdf_to_text(data: bytes) -> str:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join((page.extract_text() or "") for page in reader.pages[:40])
    except Exception as e:  # noqa: BLE001
        raise SyllabusError(f"Couldn't read that PDF ({e}).") from e
    if len(text.strip()) >= 200:
        return text
    # Probably a scanned PDF: read the pages like photos.
    try:
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(data)
        pages = [pdf[i].render(scale=2.2).to_pil() for i in range(min(len(pdf), 12))]
    except Exception as e:  # noqa: BLE001
        raise SyllabusError(f"This PDF looks scanned and couldn't be opened as images ({e}).") from e
    return images_to_text(pages)


IMAGE_PROMPT = (
    "This is a photo or scan of a page from a university course syllabus. Transcribe ALL the text exactly, "
    "in reading order, keeping unit/module headings on their own lines. For tables, write each row on one line "
    "with cells separated by ' | '. Output only the transcribed text, nothing else."
)


def open_image(data: bytes):
    """Open a JPG/PNG/WEBP/HEIC upload as an upright RGB PIL image."""
    from PIL import Image, ImageOps

    try:
        import pillow_heif  # iPhone photos

        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    try:
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img)  # phone photos are often stored sideways
        return img.convert("RGB")
    except Exception as e:  # noqa: BLE001
        raise SyllabusError("Couldn't open that image. Use a JPG or PNG photo of the syllabus.") from e


def images_to_text(images: list) -> str:
    """Read text from page images: Groq vision model first, Tesseract as a fallback."""
    if not images:
        raise SyllabusError("No pages to read.")
    texts, errors = [], []
    for img in images[:12]:
        text = ""
        if settings.llm_provider != "mock":
            small = img.copy()
            small.thumbnail((1800, 1800))
            buf = io.BytesIO()
            small.save(buf, "JPEG", quality=88)
            try:
                text = read_image_text(buf.getvalue(), IMAGE_PROMPT)
            except LLMError as e:
                errors.append(str(e))
        if len(text.strip()) < 20:
            try:
                import pytesseract

                text = pytesseract.image_to_string(img)
            except Exception as e:  # noqa: BLE001  (not installed, or binary missing)
                errors.append(f"Tesseract unavailable: {e}")
        texts.append(text)
    text = "\n\n".join(texts)
    if len(text.strip()) < 40:
        detail = f" ({errors[0]})" if errors else ""
        raise SyllabusError("Couldn't read any text from that image. Try a sharper, well-lit photo, "
                            "or paste the text instead." + detail)
    return text


def clean_text(text: str) -> str:
    text = text.replace(" ", " ").replace(" ", " ").replace(" ", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


OUTLINE_SYSTEM = """You turn university course syllabi into a clean outline.
Return JSON: {"course": "<course name, or best guess>", "units": [{"title": "<unit title>", "topics": ["<topic>", ...]}]}
Rules:
- Use the syllabus's own units/modules/chapters, in order. Title them like "Unit 1: Process Management".
- Topics are the individual teachable items listed under each unit, each short (2-10 words), in order.
- Split long comma-separated lists into separate topics. Merge tiny fragments that belong together.
- Skip textbooks, references, marks/credit tables, course outcomes and lab lists unless they are the only content.
- If the text contains several courses, use only the first full course.
- Never invent topics that are not in the text."""


def parse_outline(text: str) -> dict:
    text = clean_text(text)
    quick = quick_topics(text)
    if quick:
        return quick
    if len(text) < 30:
        raise SyllabusError("Type a topic (like “Deadlocks”) or paste the full list of units and topics.")
    if settings.llm_provider == "mock":
        outline = heuristic_outline(text)
    else:
        outline = chat_json(OUTLINE_SYSTEM, "Syllabus text:\n\n" + text[:14000], temperature=0.1)
    outline = sanitize_outline(outline)
    if not outline["units"]:
        outline = sanitize_outline(heuristic_outline(text))
    if not outline["units"]:
        raise SyllabusError("Couldn't find any units or topics in that syllabus.")
    return outline


def sanitize_outline(outline: dict) -> dict:
    def s(x, n):
        return re.sub(r"\s+", " ", str(x or "")).strip(" .;,-–")[:n]

    units = []
    for u in (outline.get("units") or [])[:MAX_UNITS]:
        if not isinstance(u, dict):
            continue
        topics = [s(t, 120) for t in (u.get("topics") or [])[:MAX_TOPICS]]
        topics = [t for t in topics if len(t) > 1]
        title = s(u.get("title"), 120)
        if title and topics:
            units.append({"title": title, "topics": topics})
    return {"course": s(outline.get("course"), 120) or "Your course", "units": units}


def quick_topics(text: str) -> dict | None:
    """One short line like "Deadlocks" or "K-maps, flip-flops" = topics to lecture on, no syllabus needed."""
    if "\n" in text or len(text) > 120 or UNIT_RE.match(text):
        return None
    topics = [t.strip(" .") for t in re.split(r"[,;]", text) if len(t.strip(" .")) > 1]
    if not topics or len(topics) > 8:
        return None
    return {"course": "Quick lectures", "units": [{"title": "Your topics", "topics": topics}]}


UNIT_RE = re.compile(r"^\s*(unit|module|chapter|part)\s*[-–:.]?\s*([ivxlc\d]+)\b[\s:.–-]*(.*)$", re.I)


def heuristic_outline(text: str) -> dict:
    """Offline fallback: split on 'Unit 1 / Module II' headings, topics on commas and semicolons."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    course = lines[0][:120] if lines and not UNIT_RE.match(lines[0]) else "Your course"
    units, cur = [], None
    for line in lines:
        m = UNIT_RE.match(line)
        if m:
            name = m.group(3).strip()
            title = f"Unit {m.group(2).upper()}" + (f": {name.split(':')[0][:80]}" if name else "")
            cur = {"title": title, "topics": []}
            units.append(cur)
            rest = name.split(":", 1)[1] if ":" in name else ""
            line = rest
        if cur is None or not line:
            continue
        if re.match(r"(text ?books?|reference ?books?|references?|suggested readings?|course outcomes?)\b", line, re.I):
            cur = None
            continue
        for part in re.split(r"[;,]|\.\s", line):
            part = part.strip(" .-–•*")
            if 2 < len(part) < 120 and not re.fullmatch(r"[\d\s()hrsL]+", part):
                cur["topics"].append(part)
    return {"course": course, "units": units}
