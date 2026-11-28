"""The pipeline: script -> narration -> slides -> MP4, with progress, caching and whole-module videos."""
import hashlib
import json
import re
import shutil
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from . import render, tts
from .config import VOICES, settings
from .script import write_lecture
from .study import make_study_pack, review_lecture

RENDER_VERSION = "3"  # bump when slides/voice change, so old cached videos are remade
PAD_AFTER = 0.3       # pause after each spoken bullet
LEAD_IN = 0.4         # pause before the intro
FPS = 25
FADE_FRAMES = 9       # ~0.36 s crossfade between steps (bullets fade in, slides dissolve)

_jobs: dict[str, dict] = {}
_lock = threading.Lock()
_pool = ThreadPoolExecutor(max_workers=2)
_pool_tts = ThreadPoolExecutor(max_workers=4)
_pool_study = ThreadPoolExecutor(max_workers=2)


def lectures_dir() -> Path:
    d = settings.data_dir / "lectures"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _key(*parts) -> str:
    key = "|".join(map(str, parts + (settings.llm_provider, settings.llm_model, RENDER_VERSION, settings.tts_rate)))
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def lecture_id(course: str, unit: str, topic: str, voice: str) -> str:
    return _key(course, unit, topic, voice)


def unit_id(course: str, unit: str, topics: list[str], voice: str) -> str:
    return _key("unit", course, unit, "\n".join(topics), voice)


def is_built(lid: str) -> bool:
    return (lectures_dir() / lid / "lecture.mp4").exists()


def get_job(job_id: str) -> dict | None:
    with _lock:
        job = _jobs.get(job_id)
        return dict(job) if job else None


def _update(job_id: str, **kw) -> None:
    with _lock:
        _jobs[job_id].update(kw)


def _new_job(lid: str, title: str, regenerate: bool) -> tuple[dict, bool]:
    job = {"id": uuid.uuid4().hex, "lecture_id": lid, "status": "queued", "stage": "Waiting to start",
           "progress": 0, "error": "", "warning": "", "topic": title}
    done = is_built(lid) and not regenerate
    if done:
        job.update(status="done", stage="Ready", progress=100)
    with _lock:
        if not done:  # don't build the same thing twice at once: reuse a running job
            for other in _jobs.values():
                if other["lecture_id"] == lid and other["status"] in ("queued", "running"):
                    return dict(other), False
        _jobs[job["id"]] = job
    return job, not done


# ---------------------------------------------------------------- single topic
def start(course: str, unit: str, topic: str, unit_topics: list[str], voice: str, regenerate: bool = False) -> dict:
    voice = voice if voice in VOICES else settings.default_voice
    job, run = _new_job(lecture_id(course, unit, topic, voice), topic, regenerate)
    if run:
        _pool.submit(_run_topic_job, job["id"], course, unit, topic, unit_topics, voice)
    return dict(job)


def _run_topic_job(job_id, course, unit, topic, unit_topics, voice):
    _update(job_id, status="running")

    def report(stage, frac, warning=None):
        _update(job_id, stage=stage, progress=int(2 + 96 * frac), **({"warning": warning} if warning else {}))

    try:
        build_topic(course, unit, topic, unit_topics, voice, report, force=True)
        _update(job_id, status="done", stage="Ready", progress=100)
    except Exception as e:  # noqa: BLE001
        _update(job_id, status="error", stage="Failed", error=str(e)[:500])


def build_topic(course, unit, topic, unit_topics, voice, report, force=False) -> str:
    """Build (or reuse) one topic's lecture. report(stage, fraction 0..1, warning=None)."""
    lid = lecture_id(course, unit, topic, voice)
    out = lectures_dir() / lid
    if is_built(lid) and not force:
        report("Already made", 1.0)
        return lid
    work = out / "work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)

    report("Writing the lecture script", 0.02)
    t0 = time.time()
    script = write_lecture(course, unit, topic, unit_topics, on_status=lambda msg: report(msg, 0.04))
    print(f"[lecture] script for '{topic}' took {time.time() - t0:.1f}s", flush=True)

    report("Checking the lecture for mistakes", 0.12)
    t0 = time.time()
    script, fixes = review_lecture(script, on_status=lambda msg: report(msg, 0.14))
    print(f"[lecture] review took {time.time() - t0:.1f}s", flush=True)
    meta = {
        "id": lid, "kind": "topic", "course": course, "unit": unit, "topic": topic, "voice": voice,
        "title": script["title"], "created": int(time.time()), "script": script,
        "checked": settings.review and settings.llm_provider != "mock", "fixes": fixes,
    }
    # Notes, quiz and exam questions are written while the narration records.
    study_future = _pool_study.submit(make_study_pack, meta)

    # One "step" = one picture on screen + the narration spoken over it.
    steps = [{"kind": "title", "say": script["intro"]}]
    for si, slide in enumerate(script["slides"]):
        for bi, b in enumerate(slide["bullets"]):
            steps.append({"kind": "content", "slide": si, "bullet": bi, "say": b["say"]})
    recap = "Let's recap. " + ". ".join(script["summary"]) + ". " + script["outro"]
    steps.append({"kind": "summary", "say": recap})

    report("Recording the narration", 0.22)
    engines = _speak_all(steps, voice, work, lambda n: report(f"Recording the narration ({n}/{len(steps)})",
                                                             0.2 + 0.5 * n / len(steps)))
    warning = None
    if engines == {"silent"}:
        warning = ("No voice engine was reachable, so this video has no narration "
                   "(check your internet connection; the free voices are online).")

    report("Drawing the slides and animating", 0.72, warning)
    foot = f"{course}  ·  {unit}"
    n_slides = len(script["slides"])
    agenda = [s["title"] for s in script["slides"]]

    def picture(i, st):
        progress = i / max(1, len(steps) - 1)
        if st["kind"] == "title":
            return render.title_slide(course, unit, script["title"], progress, agenda)
        if st["kind"] == "summary":
            return render.summary_slide(script["summary"], foot, progress)
        slide = script["slides"][st["slide"]]
        return render.content_slide(slide, st["bullet"], f"{st['slide'] + 1} / {n_slides}", foot, progress)

    report("Putting the video together", 0.8, warning)
    _assemble(steps, picture, work, out)

    meta["duration"] = round(sum(s["length"] for s in steps), 1)
    (out / "lecture.json").write_text(json.dumps(meta, indent=2))
    report("Writing the notes and quiz", 0.97, warning)
    try:
        _save_study(out, meta, study_future.result(timeout=300))
    except Exception as e:  # noqa: BLE001  (the video is still fine without notes)
        print(f"[study] failed for '{topic}': {e}", flush=True)
        report("Ready (notes can be made later)", 0.99, "The video is ready, but the notes and quiz couldn't be made. "
                                                         "Open the Notes tab to try again.")
    (out / "transcript.txt").write_text(f"{script['title']}\n\n" + "\n\n".join(s["say"] for s in steps))
    shutil.rmtree(work, ignore_errors=True)
    return lid


def _speak_all(steps, voice, work, on_progress) -> set:
    futures = [_pool_tts.submit(tts.synthesize, st["say"], voice, work / f"say{i:03d}.wav")
               for i, st in enumerate(steps)]
    engines = set()
    for i, fut in enumerate(futures):
        duration, engine = fut.result()
        steps[i]["speech"] = duration
        engines.add(engine)
        on_progress(i + 1)
    return engines


def _assemble(steps: list[dict], picture, work: Path, out: Path) -> None:
    """Narration track + frames (with crossfades) -> lecture.mp4, plus captions."""
    parts, t, cues = [], 0.0, []
    lead, pad = work / "lead.wav", work / "pad.wav"
    tts.silence(lead, LEAD_IN)
    tts.silence(pad, PAD_AFTER)
    for i, st in enumerate(steps):
        pre = LEAD_IN if i == 0 else 0.0
        if pre:
            parts.append(lead)
        parts += [work / f"say{i:03d}.wav", pad]
        cues += _cues(st["say"], t + pre, st["speech"])
        st["length"] = pre + st["speech"] + PAD_AFTER
        t += st["length"]
    tts.join_wavs(parts, work / "audio.wav")

    # Frames: a short crossfade from the previous picture, then the new picture held.
    lines, prev, n = [], None, 0
    fade_t = FADE_FRAMES / FPS
    for i, st in enumerate(steps):
        img = picture(i, st)
        hold = st["length"]
        if prev is not None and hold > fade_t + 0.3:
            for k in range(1, FADE_FRAMES + 1):
                a = k / (FADE_FRAMES + 1)
                a = a * a * (3 - 2 * a)  # ease in-out
                name = f"f{n:05d}.jpg"
                Image.blend(prev, img, a).save(work / name, quality=93)
                lines += [f"file '{name}'", f"duration {1 / FPS:.4f}"]
                n += 1
            hold -= fade_t
        name = f"f{n:05d}.jpg"
        img.save(work / name, quality=95)
        lines += [f"file '{name}'", f"duration {hold:.4f}"]
        n += 1
        prev = img
    lines.append(lines[-2])  # concat demuxer needs the last frame repeated
    (work / "frames.txt").write_text("\n".join(lines) + "\n")

    (out / "lecture.vtt").write_text(_vtt(cues))
    _encode(["-f", "concat", "-safe", "0", "-i", str(work / "frames.txt"), "-i", str(work / "audio.wav")],
            out / "lecture.mp4")


def _encode(inputs: list[str], dest: Path) -> None:
    tmp = dest.with_name(dest.stem + ".part.mp4")
    r = subprocess.run([
        tts.ffmpeg_exe(), "-v", "error", "-y", *inputs,
        "-vf", f"fps={FPS},format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage",
        "-crf", "20", "-c:a", "aac", "-b:a", "128k", "-ar", "24000", "-ac", "1",
        "-shortest", "-movflags", "+faststart", str(tmp),
    ], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"Video encoding failed: {r.stderr[-400:]}")
    tmp.replace(dest)


def _cues(text: str, start: float, duration: float) -> list[tuple[float, float, str]]:
    """Split narration into caption-sized chunks, timed in proportion to their length."""
    chunks = []
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        words = sentence.split()
        while words:
            chunks.append(" ".join(words[:14]))
            words = words[14:]
    total = sum(len(c) for c in chunks) or 1
    cues, t = [], start
    for c in chunks:
        d = duration * len(c) / total
        cues.append((t, t + d, c))
        t += d
    return cues


def _vtt(cues) -> str:
    return "WEBVTT\n\n" + "\n".join(f"{_ts(a)} --> {_ts(b)}\n{text}\n" for a, b, text in cues)


def _ts(s: float) -> str:
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{int(h):02d}:{int(m):02d}:{sec:06.3f}"


def _parse_vtt(text: str) -> list[tuple[float, float, str]]:
    def secs(ts):
        h, m, s = ts.split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    cues = []
    for block in text.split("\n\n"):
        lines = block.strip().splitlines()
        if lines and "-->" in lines[0]:
            a, b = [x.strip() for x in lines[0].split("-->")]
            cues.append((secs(a), secs(b), " ".join(lines[1:])))
    return cues


def _media_duration(path: Path) -> float:
    r = subprocess.run([tts.ffmpeg_exe(), "-i", str(path)], capture_output=True, text=True)
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0


# ---------------------------------------------------------------- whole module
def start_unit(course: str, unit: str, topics: list[str], voice: str, regenerate: bool = False) -> dict:
    voice = voice if voice in VOICES else settings.default_voice
    job, run = _new_job(unit_id(course, unit, topics, voice), unit, regenerate)
    if run:
        job["topics_total"] = len(topics)
        _pool.submit(_run_unit_job, job["id"], course, unit, topics, voice)
    return dict(job)


def _run_unit_job(job_id, course, unit, topics, voice):
    lid = _jobs[job_id]["lecture_id"]
    out = lectures_dir() / lid
    work = out / "work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    n = len(topics)
    _update(job_id, status="running")
    try:
        # 1) a narrated opening card listing the topics
        _update(job_id, stage="Recording the module introduction", progress=1)
        title = re.sub(r"^(unit|module|chapter)\s*\w+\s*:\s*", "", unit, flags=re.I) or unit
        intro = [{"kind": "title", "say": (
            f"Welcome to the complete lecture on {title}, "
            f"from {course}. We will go through {n} topic{'s' if n != 1 else ''}, one after another. "
            f"Use the chapter list to jump to any topic. Let's begin.")}]
        _speak_all(intro, voice, work, lambda k: None)
        _assemble(intro, lambda i, st: render.title_slide(course, unit, title, 0, topics, "Full module lecture"),
                  work, work)
        (work / "lecture.mp4").rename(work / "intro.mp4")

        # 2) every topic (already-made ones are reused instantly)
        parts, warnings = [work / "intro.mp4"], set()
        for i, topic in enumerate(topics):
            def report(stage, frac, warning=None, i=i, topic=topic):
                if warning:
                    warnings.add(warning)
                _update(job_id, stage=f"Topic {i + 1} of {n}: {topic} · {stage}",
                        progress=int(3 + 90 * (i + frac) / n))
            tid = build_topic(course, unit, topic, topics, voice, report)
            parts.append(lectures_dir() / tid / "lecture.mp4")

        # 3) join them, with chapters and shifted captions
        _update(job_id, stage="Joining everything into one video", progress=95)
        (work / "parts.txt").write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
        r = subprocess.run([tts.ffmpeg_exe(), "-v", "error", "-y", "-f", "concat", "-safe", "0",
                            "-i", str(work / "parts.txt"), "-c", "copy", "-movflags", "+faststart",
                            str(out / "lecture.part.mp4")], capture_output=True, text=True)
        if r.returncode:  # streams didn't match exactly: re-encode instead
            _encode(["-f", "concat", "-safe", "0", "-i", str(work / "parts.txt")], out / "lecture.mp4")
        else:
            (out / "lecture.part.mp4").replace(out / "lecture.mp4")

        chapters, cues, transcript, offset = [], [], [], 0.0
        intro_len = _media_duration(parts[0])
        chapters.append({"title": "Introduction", "start": 0.0})
        offset = intro_len
        for topic, part in zip(topics, parts[1:]):
            folder = part.parent
            meta = json.loads((folder / "lecture.json").read_text())
            chapters.append({"title": meta["script"]["title"], "topic": topic, "start": round(offset, 2),
                             "lecture_id": meta["id"]})
            cues += [(a + offset, b + offset, t) for a, b, t in _parse_vtt((folder / "lecture.vtt").read_text())]
            transcript.append((folder / "transcript.txt").read_text())
            offset += _media_duration(part)
        cues = _parse_vtt_safe(intro[0]["say"], intro_len) + cues
        (out / "lecture.vtt").write_text(_vtt(cues))
        (out / "transcript.txt").write_text(f"{unit}\n{course}\n\n" + "\n\n\n".join(transcript))
        meta = {
            "id": lid, "kind": "unit", "course": course, "unit": unit, "topic": unit, "voice": voice,
            "title": f"{title}: full module lecture", "duration": round(offset, 1), "created": int(time.time()),
            "chapters": chapters, "script": {"title": f"{title}: full module lecture", "slides": []},
        }
        (out / "lecture.json").write_text(json.dumps(meta, indent=2))
        shutil.rmtree(work, ignore_errors=True)
        _update(job_id, status="done", stage="Ready", progress=100,
                warning=next(iter(warnings), ""))
    except Exception as e:  # noqa: BLE001
        _update(job_id, status="error", stage="Failed", error=str(e)[:500])


def _parse_vtt_safe(text: str, duration: float):
    return _cues(text, LEAD_IN, max(0.5, duration - LEAD_IN - PAD_AFTER))


def library() -> list[dict]:
    items = []
    for meta in lectures_dir().glob("*/lecture.json"):
        try:
            m = json.loads(meta.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if (meta.parent / "lecture.mp4").exists():
            item = {k: m.get(k) for k in ("id", "course", "unit", "topic", "title", "duration", "created", "voice")}
            item["kind"] = m.get("kind", "topic")
            items.append(item)
    return sorted(items, key=lambda m: -m["created"])


# ---------------------------------------------------------------- study pack & cheat sheet
def _save_study(folder: Path, meta: dict, study: dict) -> None:
    images = []
    for i, slide in enumerate(meta["script"]["slides"]):
        if slide.get("visual"):
            name = f"visual-{i + 1}.png"
            render.visual_card(slide["visual"]).save(folder / name)
            images.append({"file": name, "title": slide["title"], "type": slide["visual"]["type"]})
    study["images"] = images
    (folder / "study.json").write_text(json.dumps(study, indent=2, ensure_ascii=False))


def load_study(lid: str) -> dict | None:
    p = lectures_dir() / lid / "study.json"
    return json.loads(p.read_text()) if p.exists() else None


def ensure_study(lid: str, report=lambda *a, **k: None) -> dict:
    """Make the notes/quiz/exam for a lecture that was built before study packs existed."""
    have = load_study(lid)
    if have:
        return have
    folder = lectures_dir() / lid
    meta = json.loads((folder / "lecture.json").read_text())
    study = make_study_pack(meta, on_status=lambda msg: report(msg, 0.3))
    _save_study(folder, meta, study)
    return load_study(lid)


def start_task(key: str, title: str, fn) -> dict:
    """Run fn(report) in the background as a pollable job (report(stage, fraction))."""
    job = {"id": uuid.uuid4().hex, "lecture_id": key, "status": "running", "stage": "Starting", "progress": 1,
           "error": "", "warning": "", "topic": title}
    with _lock:
        for other in _jobs.values():
            if other["lecture_id"] == key and other["status"] == "running":
                return dict(other)
        _jobs[job["id"]] = job

    def run():
        try:
            fn(lambda stage, frac, *a, **k: _update(job["id"], stage=stage, progress=int(2 + 96 * frac)))
            _update(job["id"], status="done", stage="Ready", progress=100)
        except Exception as e:  # noqa: BLE001
            _update(job["id"], status="error", stage="Failed", error=str(e)[:500])
    _pool.submit(run)
    return dict(job)


def unit_cheatsheet(lid: str, report=lambda *a, **k: None) -> dict:
    """Build (making any missing topic notes first) a one-page revision sheet for a whole-module video."""
    meta = json.loads((lectures_dir() / lid / "lecture.json").read_text())
    chapters = [c for c in meta["chapters"] if c.get("lecture_id")]
    topics = []
    for i, c in enumerate(chapters):
        report(f"Notes for topic {i + 1} of {len(chapters)}: {c['topic']}", i / max(1, len(chapters)))
        study = ensure_study(c["lecture_id"])
        script = json.loads((lectures_dir() / c["lecture_id"] / "lecture.json").read_text())["script"]
        formulas = [l for s in script["slides"] if (s.get("visual") or {}).get("type") == "formula"
                    for l in s["visual"]["lines"]]
        n = study["notes"]
        topics.append({
            "topic": c["topic"], "title": c["title"], "start": c["start"], "lecture_id": c["lecture_id"],
            "overview": n["overview"], "key_points": script["summary"],
            "terms": n["key_terms"][:5], "formulas": formulas[:4],
        })
    return {"course": meta["course"], "unit": meta["unit"], "topics": topics}
