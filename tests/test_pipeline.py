"""End-to-end tests that run offline: mock AI model + silent narration."""
import os
import time

os.environ.update(LLM_PROVIDER="mock", TTS_ENGINE="silent")

import pytest
from fastapi.testclient import TestClient

SYLLABUS = """Operating Systems
Unit 1: Introduction
Operating system concepts, system calls, OS structure.
Unit 2: CPU Scheduling
Scheduling criteria; FCFS, SJF, round robin scheduling.
Text Books: Silberschatz.
"""


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from app import config
    monkeypatch.setattr(config.settings, "data_dir", tmp_path)
    from app.api import app
    return TestClient(app)


def test_outline_from_text(client):
    r = client.post("/api/syllabus", data={"text": SYLLABUS})
    assert r.status_code == 200
    units = r.json()["units"]
    assert [u["title"] for u in units] == ["Unit 1: Introduction", "Unit 2: CPU Scheduling"]
    assert "SJF" in units[1]["topics"] and "Silberschatz" not in str(units)


def test_rejects_empty_and_bad_files(client):
    assert client.post("/api/syllabus", data={"text": "  "}).status_code == 400
    bad = client.post("/api/syllabus", files={"files": ("x.bin", b"\x00\xff\xfe\x81", "application/octet-stream")})
    assert bad.status_code == 415
    broken_photo = client.post("/api/syllabus", files={"files": ("x.jpg", b"\xff\xd8\xff garbage", "image/jpeg")})
    assert broken_photo.status_code == 422


def test_lecture_end_to_end(client):
    sid = client.post("/api/syllabus", data={"text": SYLLABUS}).json()["id"]
    job = client.post("/api/lectures", json={"syllabus_id": sid, "unit": 1, "topic": 2}).json()
    for _ in range(120):
        job = client.get(f"/api/jobs/{job['id']}").json()
        if job["status"] in ("done", "error"):
            break
        time.sleep(0.25)
    assert job["status"] == "done", job["error"]
    lid = job["lecture_id"]
    assert client.get(f"/media/{lid}/lecture.mp4").content[4:8] == b"ftyp"
    assert client.get(f"/media/{lid}/lecture.vtt").text.startswith("WEBVTT")
    assert client.get("/api/lectures").json()[0]["topic"] == "SJF"
    # asking again is instant (cached)
    again = client.post("/api/lectures", json={"syllabus_id": sid, "unit": 1, "topic": 2}).json()
    assert again["status"] == "done" and again["lecture_id"] == lid


def test_bad_ids(client):
    assert client.get("/api/syllabus/../../etc").status_code == 404
    assert client.get("/api/jobs/nothex").status_code == 404
    assert client.post("/api/lectures", json={"syllabus_id": "0" * 32, "unit": 0, "topic": 0}).status_code == 404


def test_lecture_sanitizer_strips_markdown():
    from app.script import sanitize_lecture
    lec = sanitize_lecture({"slides": [{"title": "**Bold**", "bullets": ["`x` is $y$"]}]})
    assert lec["slides"][0]["title"] == "Bold" and lec["slides"][0]["bullets"][0]["text"] == "x is y"


def test_photos_are_read_in_order(client, monkeypatch):
    """Two JPG pages of a syllabus -> text from both, via the (mocked) vision model."""
    import io
    from PIL import Image
    from app import config, syllabus

    pages = iter(["Operating Systems\nUnit 1: Introduction\nSystem calls, OS structure",
                  "Unit 2: CPU Scheduling\nFCFS, SJF, round robin"])
    monkeypatch.setattr(config.settings, "llm_provider", "groq")
    monkeypatch.setattr(syllabus, "read_image_text", lambda jpeg, prompt: next(pages))
    monkeypatch.setattr(syllabus, "chat_json", lambda system, user, **k: syllabus.heuristic_outline(user.split("\n\n", 1)[1]))

    def jpg():
        buf = io.BytesIO()
        Image.new("RGB", (400, 300), "white").save(buf, "JPEG")
        return buf.getvalue()

    r = client.post("/api/syllabus", files=[("files", ("p1.jpg", jpg(), "image/jpeg")),
                                            ("files", ("p2.jpg", jpg(), "image/jpeg"))])
    assert r.status_code == 200, r.text
    assert [u["title"] for u in r.json()["units"]] == ["Unit 1: Introduction", "Unit 2: CPU Scheduling"]


def test_env_inline_comments(tmp_path, monkeypatch):
    import re
    line = "LLM_PROVIDER=groq            # groq, or mock"
    assert re.sub(r"\s+#.*$", "", line.split("=", 1)[1]).strip() == "groq"


def _wait(client, job):
    for _ in range(400):
        job = client.get(f"/api/jobs/{job['id']}").json()
        if job["status"] in ("done", "error"):
            return job
        time.sleep(0.25)
    return job


def test_whole_unit_video(client):
    """A unit video = intro + every topic, joined, with chapters and shifted captions."""
    sid = client.post("/api/syllabus", data={"text": SYLLABUS}).json()["id"]
    job = _wait(client, client.post("/api/units", json={"syllabus_id": sid, "unit": 0}).json())
    assert job["status"] == "done", job["error"]
    meta = client.get(f"/api/lectures/{job['lecture_id']}").json()
    assert meta["kind"] == "unit" and [c.get("topic") for c in meta["chapters"][1:]] == \
        ["Operating system concepts", "system calls", "OS structure"]
    starts = [c["start"] for c in meta["chapters"]]
    assert starts == sorted(starts) and starts[1] > 3
    assert abs(meta["duration"] - starts[-1]) > 5
    vtt = client.get(f"/media/{job['lecture_id']}/lecture.vtt").text
    assert vtt.count("-->") > 10
    status = client.get(f"/api/syllabus/{sid}/status").json()
    assert status["units"][0] and all(status["topics"][0])


def test_every_visual_type_renders():
    from app.script import mock_lecture, sanitize_lecture
    from app import render
    lec = sanitize_lecture(mock_lecture("C", "U", "T"))
    kinds = {s["visual"]["type"] for s in lec["slides"]}
    assert kinds >= {"diagram", "table", "steps", "compare", "chart", "formula"}
    for s in lec["slides"]:
        assert render.content_slide(s, 0, "1 / 7", "f", 0.5).size == (1920, 1080)


def _topic(client):
    sid = client.post("/api/syllabus", data={"text": SYLLABUS}).json()["id"]
    job = _wait(client, client.post("/api/lectures", json={"syllabus_id": sid, "unit": 1, "topic": 1}).json())
    assert job["status"] == "done", job["error"]
    return sid, job["lecture_id"]


def test_study_pack_made_with_the_lecture(client):
    _, lid = _topic(client)
    st = client.get(f"/api/lectures/{lid}/study").json()
    assert st["notes"]["sections"] and st["quiz"] and st["exam"]
    assert all(0 <= q["answer"] < 4 and len(q["options"]) == 4 for q in st["quiz"])
    assert st["images"] and client.get(f"/media/{lid}/{st['images'][0]['file']}").headers["content-type"] == "image/png"
    page = client.get(f"/notes/{lid}")
    assert page.status_code == 200 and "Save as PDF" in page.text and "Worked example" in page.text
    assert client.get(f"/media/{lid}/../lecture.json").status_code == 404


def test_study_pack_for_older_lectures_and_cheatsheet(client):
    from app import config
    sid, lid = _topic(client)
    (config.settings.data_dir / "lectures" / lid / "study.json").unlink()   # pretend it predates study packs
    assert client.get(f"/api/lectures/{lid}/study").status_code == 404
    job = _wait(client, client.post(f"/api/lectures/{lid}/study").json())
    assert job["status"] == "done", job["error"]
    assert client.get(f"/api/lectures/{lid}/study").status_code == 200

    unit = _wait(client, client.post("/api/units", json={"syllabus_id": sid, "unit": 0}).json())
    uid = unit["lecture_id"]
    sheet = client.get(f"/api/lectures/{uid}/cheatsheet").json()   # topics made by the unit job have notes
    assert [t["topic"] for t in sheet["topics"]] == ["Operating system concepts", "system calls", "OS structure"]
    assert "cheat sheet" in client.get(f"/notes/{uid}").text


def test_review_fixes_and_guard(monkeypatch):
    from app import config, study
    from app.script import mock_lecture, sanitize_lecture
    lec = sanitize_lecture(mock_lecture("C", "U", "T"))
    monkeypatch.setattr(config.settings, "llm_provider", "groq")
    monkeypatch.setattr(config.settings, "review", True)

    fixed = {**lec, "title": "Fixed title"}
    monkeypatch.setattr(study, "chat_json", lambda *a, **k: {"lecture": fixed, "fixes": ["Declared Q as reg"]})
    out, fixes = study.review_lecture(lec)
    assert out["title"] == "Fixed title" and fixes == ["Declared Q as reg"]

    gutted = {**lec, "slides": lec["slides"][:2]}   # a "review" that deletes content is rejected
    monkeypatch.setattr(study, "chat_json", lambda *a, **k: {"lecture": gutted, "fixes": ["trimmed"]})
    out, fixes = study.review_lecture(lec)
    assert len(out["slides"]) == len(lec["slides"]) and fixes == []

    def boom(*a, **k):
        raise study.LLMError("rate limited")
    monkeypatch.setattr(study, "chat_json", boom)   # review failing never blocks the lecture
    assert study.review_lecture(lec) == (lec, [])


def test_boolean_checker_catches_wrong_answers():
    from app.logic_check import check_text
    p = "Simplify F(A,B,C)=Σm(1,2,4,5,7) using a Karnaugh map."
    assert check_text(p, "F = A·B + A'·C + B·C'")              # the wrong answer from the demo
    assert check_text(p, "F = A'BC' + B'C + AB' + AC") is None
    assert check_text("F(A,B,C) = Σm(0,2,3,5,7)", "A'·C' + B·C + A·C") is None
    assert check_text("F(A,B,C,D)=Σm(1,3,7,11,15)+d(0,2,5)", "F = CD + A'B'") is None
    assert check_text("no sigma here", "F = A") is None        # can't check -> no false alarm


def test_quiz_answers_in_any_format():
    from app.study import sanitize_study
    q = lambda a: {"question": "Rows for 3 inputs?", "options": ["A) 3", "B) 6", "C) 8", "D) 9"], "answer": a}
    for a in (2, "2", "C", "c", "C) 8", "8"):
        st = sanitize_study({"notes": {}, "quiz": [q(a)], "exam": []})
        assert st["quiz"] and st["quiz"][0]["answer"] == 2 and st["quiz"][0]["options"][2] == "8", a


def test_study_review_fixes_or_removes_wrong_example(monkeypatch):
    from app import config, study
    monkeypatch.setattr(config.settings, "llm_provider", "groq")
    monkeypatch.setattr(config.settings, "review", True)
    base = study.sanitize_study(study.mock_study("K-maps"))
    base["notes"]["worked_example"] = {"problem": "Simplify F(A,B,C)=Σm(1,2,4,5,7)", "steps": ["Group"],
                                       "answer": "F = A·B + A'·C + B·C'"}
    right = {**base, "notes": {**base["notes"], "worked_example": {**base["notes"]["worked_example"],
                                                                   "answer": "F = A'BC' + B'C + AB' + AC"}}}
    calls = []

    def fake(system, user, **k):   # 1st call: review misses it; 2nd call (with code-check errors): fixes it
        calls.append(user)
        return {"study": base if len(calls) == 1 else right, "fixes": []}
    monkeypatch.setattr(study, "chat_json", fake)
    out = study.review_study(base)
    assert out["notes"]["worked_example"]["answer"] == "F = A'BC' + B'C + AB' + AC"
    assert "minterm" in calls[1] and any("code check" in f for f in out["fixes"])

    monkeypatch.setattr(study, "chat_json", lambda *a, **k: {"study": base, "fixes": []})   # never fixed
    out = study.review_study(base)
    assert out["notes"]["worked_example"] is None and any("Removed" in f for f in out["fixes"])


def test_diagram_without_arrows_is_dropped():
    from app.visuals import sanitize_visual
    assert sanitize_visual({"type": "diagram", "nodes": ["00", "01", "11", "10"], "edges": []}) is None


def test_old_wrong_notes_are_flagged_and_remade(client):
    import json
    from app import config
    _, lid = _topic(client)
    p = config.settings.data_dir / "lectures" / lid / "study.json"
    st = json.loads(p.read_text())
    st["notes"]["worked_example"] = {"problem": "Simplify F(A,B,C)=Σm(1,2,4,5,7)", "steps": [], "answer": "F = A·B + A'·C + B·C'"}
    p.write_text(json.dumps(st))
    assert client.get(f"/api/lectures/{lid}/study").json()["problems"]
    job = _wait(client, client.post(f"/api/lectures/{lid}/study?redo=true").json())
    assert job["status"] == "done" and client.get(f"/api/lectures/{lid}/study").json()["problems"] == []
