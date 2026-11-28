"""HTTP API and the web page. Run: uvicorn app.api:app --port 8000"""
import json
import re
import uuid

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import lecture
from . import notes_page as notes_page_mod
from .config import ROOT, VOICES, settings
from .llm import LLMError
from .logic_check import check_study
from .syllabus import SyllabusError, images_to_text, open_image, parse_outline, pdf_to_text

app = FastAPI(title="Lectern", docs_url="/api/docs", redoc_url=None)
ID = re.compile(r"^[0-9a-f]{16,32}$")


def syllabi_dir():
    d = settings.data_dir / "syllabi"
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_syllabus(sid: str) -> dict:
    if not ID.match(sid):
        raise HTTPException(404, "Syllabus not found")
    p = syllabi_dir() / f"{sid}.json"
    if not p.exists():
        raise HTTPException(404, "Syllabus not found. Upload it again.")
    return json.loads(p.read_text())


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html")


@app.get("/api/config")
def config():
    return {"voices": VOICES, "default_voice": settings.default_voice,
            "demo_mode": settings.llm_provider == "mock",
            "has_key": bool(settings.groq_api_key) or settings.llm_provider == "mock"}


IMAGE_MAGIC = (b"\xff\xd8\xff", b"\x89PNG", b"RIFF", b"GIF8")


def is_image(data: bytes) -> bool:
    return data.startswith(IMAGE_MAGIC) or data[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftyphevc")


@app.post("/api/syllabus")
async def upload_syllabus(files: list[UploadFile] = File(default=[]), file: UploadFile | None = File(None),
                          text: str = Form("")):
    uploads = [f for f in ([file] if file else []) + files if f is not None and f.filename][:12]
    limit = settings.max_upload_mb * 1024 * 1024
    texts, images = [], []
    for up in uploads:
        data = await up.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(413, f"{up.filename} is over {settings.max_upload_mb} MB.")
        try:
            if data[:5] == b"%PDF-":
                texts.append(pdf_to_text(data))
            elif is_image(data):
                images.append(open_image(data))
            else:
                try:
                    texts.append(data.decode("utf-8"))
                except UnicodeDecodeError:
                    raise HTTPException(415, f"{up.filename}: upload a PDF, a photo (JPG/PNG) or a .txt file.")
        except SyllabusError as e:
            raise HTTPException(422, str(e))
    if images:  # several photos = several pages of one syllabus, in upload order
        try:
            texts.append(images_to_text(images))
        except SyllabusError as e:
            raise HTTPException(422, str(e))
    if texts:
        text = "\n\n".join(texts)
    if not text.strip():
        raise HTTPException(400, "Upload a syllabus PDF or paste its text.")
    try:
        outline = parse_outline(text[:60000])
    except SyllabusError as e:
        raise HTTPException(422, str(e))
    except LLMError as e:
        raise HTTPException(502, str(e))
    sid = uuid.uuid4().hex
    (syllabi_dir() / f"{sid}.json").write_text(json.dumps({"id": sid, **outline}))
    return {"id": sid, **outline}


@app.get("/api/syllabus/{sid}")
def get_syllabus(sid: str):
    return load_syllabus(sid)


class LectureRequest(BaseModel):
    syllabus_id: str
    unit: int
    topic: int
    voice: str = ""
    regenerate: bool = False


@app.post("/api/lectures")
def make_lecture(req: LectureRequest):
    syl = load_syllabus(req.syllabus_id)
    try:
        unit = syl["units"][req.unit]
        topic = unit["topics"][req.topic]
    except (IndexError, KeyError):
        raise HTTPException(404, "That topic isn't in the syllabus.")
    return lecture.start(syl["course"], unit["title"], topic, unit["topics"],
                         req.voice or settings.default_voice, req.regenerate)


class UnitRequest(BaseModel):
    syllabus_id: str
    unit: int
    voice: str = ""
    regenerate: bool = False


@app.post("/api/units")
def make_unit(req: UnitRequest):
    """One combined video for a whole unit/module: intro card + every topic, with chapters."""
    syl = load_syllabus(req.syllabus_id)
    try:
        unit = syl["units"][req.unit]
    except IndexError:
        raise HTTPException(404, "That unit isn't in the syllabus.")
    return lecture.start_unit(syl["course"], unit["title"], unit["topics"],
                              req.voice or settings.default_voice, req.regenerate)


@app.get("/api/syllabus/{sid}/status")
def syllabus_status(sid: str, voice: str = ""):
    """Which topics/units of this syllabus already have a finished video (for the ✓ marks)."""
    syl = load_syllabus(sid)
    voice = voice if voice in VOICES else settings.default_voice
    topics = [[lecture.is_built(lecture.lecture_id(syl["course"], u["title"], t, voice)) for t in u["topics"]]
              for u in syl["units"]]
    units = [lecture.is_built(lecture.unit_id(syl["course"], u["title"], u["topics"], voice)) for u in syl["units"]]
    return {"topics": topics, "units": units}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = lecture.get_job(job_id) if ID.match(job_id) else None
    if not job:
        raise HTTPException(404, "Job not found")
    return job


@app.get("/api/lectures")
def list_lectures():
    return lecture.library()


@app.get("/api/lectures/{lid}")
def lecture_meta(lid: str):
    p = lecture.lectures_dir() / lid / "lecture.json"
    if not ID.match(lid) or not p.exists():
        raise HTTPException(404, "Lecture not found")
    return json.loads(p.read_text())


app.mount("/assets", StaticFiles(directory=ROOT / "assets"), name="assets")
app.mount("/web", StaticFiles(directory=ROOT / "web"), name="web")
MEDIA = {"lecture.mp4": "video/mp4", "lecture.vtt": "text/vtt", "transcript.txt": "text/plain; charset=utf-8"}
VISUAL = re.compile(r"^visual-\d{1,2}\.png$")


@app.get("/media/{lid}/{name}")
def media(lid: str, name: str):
    path = lecture.lectures_dir() / lid / name
    if not ID.match(lid) or not (name in MEDIA or VISUAL.match(name)) or not path.exists():
        raise HTTPException(404, "Not found")
    return FileResponse(path, media_type=MEDIA.get(name, "image/png"))


def lecture_meta_or_404(lid: str) -> dict:
    p = lecture.lectures_dir() / lid / "lecture.json"
    if not ID.match(lid) or not p.exists():
        raise HTTPException(404, "Lecture not found")
    return json.loads(p.read_text())


@app.get("/api/lectures/{lid}/study")
def get_study(lid: str):
    """Notes, quiz and exam questions for a topic lecture (404 if not made yet)."""
    lecture_meta_or_404(lid)
    study = lecture.load_study(lid)
    if not study:
        raise HTTPException(404, "No notes yet")
    study["problems"] = check_study(study)   # code-check even notes made before the checker existed
    return study


@app.post("/api/lectures/{lid}/study")
def make_study(lid: str, redo: bool = False):
    meta = lecture_meta_or_404(lid)
    if redo:
        (lecture.lectures_dir() / lid / "study.json").unlink(missing_ok=True)
    if meta.get("kind") == "unit":
        raise HTTPException(400, "Use the cheat sheet for whole-module videos.")
    return lecture.start_task(f"study:{lid}", meta["topic"], lambda report: lecture.ensure_study(lid, report))


@app.get("/api/lectures/{lid}/cheatsheet")
def get_cheatsheet(lid: str):
    meta = lecture_meta_or_404(lid)
    missing = [c for c in meta.get("chapters", []) if c.get("lecture_id") and not lecture.load_study(c["lecture_id"])]
    if missing:
        raise HTTPException(409, f"{len(missing)} topic(s) still need notes.")
    return lecture.unit_cheatsheet(lid)


@app.post("/api/lectures/{lid}/cheatsheet")
def make_cheatsheet(lid: str):
    meta = lecture_meta_or_404(lid)
    return lecture.start_task(f"sheet:{lid}", meta["unit"], lambda report: lecture.unit_cheatsheet(lid, report))


@app.get("/notes/{lid}")
def notes_page(lid: str):
    """Printable notes (topic) or cheat sheet (module). The page's button saves it as a PDF."""
    meta = lecture_meta_or_404(lid)
    if meta.get("kind") == "unit":
        html = notes_page_mod.cheatsheet(get_cheatsheet(lid))
    else:
        study = lecture.load_study(lid)
        if not study:
            raise HTTPException(404, "Make the notes first, from the Notes tab.")
        html = notes_page_mod.topic_notes(meta, study)
    return HTMLResponse(html)
