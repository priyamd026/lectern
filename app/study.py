"""Second-pass accuracy review of a lecture, and the study pack (notes, quiz, exam questions)."""
import json
import re

from .config import settings
from .llm import LLMError, chat_json
from .logic_check import check_study, check_text

# ---------------------------------------------------------------- accuracy review
REVIEW_SYSTEM = """You are a strict technical reviewer for university lecture videos. You receive a lecture as JSON.
Check every detail and FIX anything wrong. Check in particular:
- Code: it must compile/run in its language. Verilog: anything assigned in an always block must be declared reg;
  declare each port's direction; no SystemVerilog-only syntax unless the topic is SystemVerilog. C/Java/Python: valid syntax.
- Tables (truth tables, excitation tables, worked numbers): recompute EVERY row and value yourself.
- Formulas and numeric examples: recompute; make units and symbols consistent.
- Diagrams: state machines and flowcharts must match the described behaviour (correct transitions and labels).
- Consistency: each bullet and its visual must agree with what the narration ("say") explains. If a bullet
  mentions something the visual does not show, reword the bullet or fix the visual.
- Facts and definitions must be correct for an undergraduate engineering course.
Keep everything that is already correct exactly as it is (same wording, same number of slides and bullets).
Do not shorten the narration.
Return JSON: {"lecture": <the complete corrected lecture, same shape as the input>, "fixes": ["<one short line per change you made>"]}
If nothing is wrong, return the lecture unchanged and "fixes": []."""


def review_lecture(script: dict, on_status=None) -> tuple[dict, list[str]]:
    """Return (checked lecture, list of fixes). Falls back to the original if the review looks broken."""
    from .script import sanitize_lecture

    if settings.llm_provider == "mock" or not settings.review:
        return script, []
    try:
        out = chat_json(REVIEW_SYSTEM, json.dumps(script, ensure_ascii=False), temperature=0.1, on_status=on_status)
        fixed = sanitize_lecture(out.get("lecture") or {})
    except (LLMError, ValueError, KeyError, TypeError) as e:
        print(f"[review] skipped: {e}", flush=True)
        return script, []

    # Guard against a reviewer that "fixes" by deleting content.
    words = lambda lec: sum(len(b["say"].split()) for s in lec["slides"] for b in s["bullets"])
    if len(fixed["slides"]) < len(script["slides"]) - 1 or words(fixed) < 0.75 * words(script):
        print("[review] rejected: the reviewed lecture lost too much content", flush=True)
        return script, []
    # keep visuals the reviewer dropped by mistake
    for old, new in zip(script["slides"], fixed["slides"]):
        if new.get("visual") is None and old.get("visual") is not None:
            new["visual"] = old["visual"]
    fixes = [re.sub(r"\s+", " ", str(f)).strip()[:200] for f in (out.get("fixes") or []) if str(f).strip()][:12]

    # Boolean answers are verified by code; if one is wrong, tell the AI exactly what and let it fix it.
    problems = lecture_logic_problems(fixed)
    if problems:
        print(f"[review] code check found: {problems}", flush=True)
        try:
            again = chat_json(REVIEW_SYSTEM, json.dumps(fixed, ensure_ascii=False) +
                              "\n\nA program evaluated the Boolean answers and found these errors. Fix them:\n- " +
                              "\n- ".join(problems), temperature=0.1, on_status=on_status)
            candidate = sanitize_lecture(again.get("lecture") or {})
            if len(lecture_logic_problems(candidate)) < len(problems) and words(candidate) >= 0.75 * words(script):
                fixed = candidate
                fixes.append(f"Corrected {len(problems)} Boolean answer(s) found wrong by the code check")
        except (LLMError, ValueError, KeyError, TypeError) as e:
            print(f"[review] fix round skipped: {e}", flush=True)
    print(f"[review] {len(fixes)} fix(es): {fixes}", flush=True)
    return fixed, fixes


def lecture_logic_problems(lec: dict) -> list[str]:
    """Code-check Σm problems on each slide against any 'F = ...' answer on the same slide."""
    problems = []
    for s in lec["slides"]:
        text = " ".join([s["title"]] + [b["text"] + " " + b["say"] for b in s["bullets"]])
        v = s.get("visual") or {}
        answers = [b["text"] for b in s["bullets"] if "=" in b["text"]]
        if v.get("type") == "formula":
            answers += v["lines"]
            text += " " + v.get("caption", "")
        for a in answers:
            if "Σ" in a or "∑" in a:
                text += " " + a
                continue
            err = check_text(text, a)
            if err:
                problems.append(f"Slide '{s['title']}': {err}")
    return problems


# ---------------------------------------------------------------- study pack
STUDY_SYSTEM = """You write study material for university students, based on a lecture they just watched.
Return JSON in exactly this shape:
{
  "notes": {
    "overview": "<2-3 sentences: what this topic is and why it matters>",
    "sections": [{"heading": "<short>", "body": "<1-2 short paragraphs of clear explanation>", "points": ["<key point>", "..."]}],
    "key_terms": [{"term": "<term>", "meaning": "<one-line definition>"}],
    "worked_example": {"problem": "<a typical exam-style problem>", "steps": ["<step>", "..."], "answer": "<final answer>"},
    "mistakes": ["<a common mistake students make, and how to avoid it>"]
  },
  "quiz": [{"question": "<...>", "options": ["<A>", "<B>", "<C>", "<D>"], "answer": <index 0-3 of the correct option>,
            "why": "<one or two sentences explaining the correct answer>"}],
  "exam": [{"question": "<exam question>", "marks": <2, 5 or 10>, "answer": ["<model answer point>", "..."]}]
}
Rules:
- Notes: 3 to 6 sections, 4 to 8 key terms, 2 to 4 mistakes. Plain text, no markdown symbols. Formulas in plain text.
- If the topic has no natural numeric/problem example, use a short conceptual example for worked_example.
- Quiz: exactly 5 questions testing understanding, not trivia. Exactly one option is correct; vary its position.
  "answer" is the NUMBER 0, 1, 2 or 3 (index of the correct option), not a letter.
- Boolean simplification: double-check by evaluating your final expression for every minterm.
- Exam: 4 questions in Indian university exam style: two 2-mark, one 5-mark, one 10-mark. Model answers as the
  points an examiner expects (more points for more marks).
- Everything must be factually correct and consistent with the lecture. Recompute any numbers."""


def make_study_pack(lecture_meta: dict, on_status=None) -> dict:
    script = lecture_meta["script"]
    if settings.llm_provider == "mock":
        return review_study(sanitize_study(mock_study(lecture_meta["topic"])))
    context = {
        "course": lecture_meta["course"], "unit": lecture_meta["unit"], "topic": lecture_meta["topic"],
        "lecture": {"title": script["title"], "summary": script["summary"],
                    "slides": [{"title": s["title"], "bullets": [b["text"] for b in s["bullets"]],
                                "explained": " ".join(b["say"] for b in s["bullets"]), "visual": s.get("visual")}
                               for s in script["slides"]]},
    }
    out = chat_json(STUDY_SYSTEM, json.dumps(context, ensure_ascii=False), temperature=0.3, on_status=on_status)
    return review_study(sanitize_study(out), on_status)


STUDY_REVIEW = """You are a strict examiner checking study material before students see it. You get JSON with notes,
a quiz and exam questions. Recompute every worked example step by step, check that each quiz question has exactly
one correct option and that "answer" is that option's index (0-3), and check every exam model answer.
Fix anything wrong; keep everything correct unchanged. Return JSON: {"study": <the full corrected JSON, same shape>,
"fixes": ["<one short line per change>"]}"""


def review_study(study: dict, on_status=None) -> dict:
    fixes = []
    if settings.review and settings.llm_provider != "mock":
        try:
            out = chat_json(STUDY_REVIEW, json.dumps(study, ensure_ascii=False), temperature=0.1, on_status=on_status)
            checked = sanitize_study(out.get("study") or {})
            if checked["notes"]["sections"] and len(checked["quiz"]) >= len(study["quiz"]) - 1:
                study = checked
                fixes += [_t(f, 200) for f in (out.get("fixes") or []) if _t(f)][:8]
        except (LLMError, ValueError, KeyError, TypeError) as e:
            print(f"[study review] skipped: {e}", flush=True)

    # Code check, one fix round with the exact errors, then drop anything still wrong.
    problems = check_study(study)
    if problems and settings.llm_provider != "mock":
        print(f"[study] code check found: {problems}", flush=True)
        try:
            out = chat_json(STUDY_REVIEW, json.dumps(study, ensure_ascii=False) +
                            "\n\nA program evaluated the Boolean answers and found these errors. Fix them:\n- " +
                            "\n- ".join(problems), temperature=0.1, on_status=on_status)
            candidate = sanitize_study(out.get("study") or {})
            if candidate["notes"]["sections"] and len(check_study(candidate)) < len(problems):
                study = candidate
                fixes.append(f"Corrected {len(problems) - len(check_study(candidate))} answer(s) the code check found wrong")
        except (LLMError, ValueError, KeyError, TypeError) as e:
            print(f"[study] fix round skipped: {e}", flush=True)
    still = check_study(study) if problems else []
    if still:  # still wrong after the fix round: better no example than a wrong one
        if study["notes"].get("worked_example") and any(p.startswith("Worked example") for p in still):
            study["notes"]["worked_example"] = None
            fixes.append("Removed a worked example whose answer couldn't be verified")
        bad = {int(re.search(r"Quiz question (\d+)", p).group(1)) - 1 for p in still if p.startswith("Quiz question")}
        if bad:
            study["quiz"] = [q for i, q in enumerate(study["quiz"]) if i not in bad]
            fixes.append(f"Removed {len(bad)} quiz question(s) with an answer that couldn't be verified")
    study["fixes"] = fixes
    return study


def _t(x, n=600):
    x = re.sub(r"[*#`_]{1,3}", "", str(x if x is not None else ""))
    return re.sub(r"\s+", " ", x).strip()[:n]


def sanitize_study(d: dict) -> dict:
    n = d.get("notes") or {}
    sections = []
    for s in (n.get("sections") or [])[:7]:
        if isinstance(s, dict) and _t(s.get("heading"), 80):
            sections.append({"heading": _t(s["heading"], 80), "body": _t(s.get("body"), 1400),
                             "points": [_t(p, 220) for p in (s.get("points") or [])[:7] if _t(p)]})
    terms = [{"term": _t(k.get("term"), 60), "meaning": _t(k.get("meaning"), 240)}
             for k in (n.get("key_terms") or [])[:10] if isinstance(k, dict) and _t(k.get("term"))]
    we = n.get("worked_example") or {}
    example = None
    if isinstance(we, dict) and _t(we.get("problem")):
        example = {"problem": _t(we["problem"], 600), "steps": [_t(s, 300) for s in (we.get("steps") or [])[:10] if _t(s)],
                   "answer": _t(we.get("answer"), 300)}
    quiz = []
    for q in (d.get("quiz") or [])[:8]:
        try:
            raw = q["options"]
            if isinstance(raw, dict):  # {"A": "...", "B": "..."}
                raw = [raw[k] for k in sorted(raw)]
            opts = [re.sub(r"^\(?[A-Da-d1-4][).:]\s+", "", _t(o, 200)) for o in raw][:4]
            ans = _answer_index(q.get("answer", q.get("correct")), opts)
            if len(opts) == 4 and ans is not None and _t(q.get("question")) and all(opts):
                quiz.append({"question": _t(q["question"], 400), "options": opts, "answer": ans, "why": _t(q.get("why"), 400)})
        except (KeyError, TypeError, ValueError):
            continue
    exam = []
    for q in (d.get("exam") or [])[:6]:
        if not isinstance(q, dict) or not _t(q.get("question")):
            continue
        ans = q.get("answer")
        points = [_t(p, 400) for p in (ans if isinstance(ans, list) else [ans]) if _t(p)]
        try:
            marks = int(q.get("marks") or 5)
        except (TypeError, ValueError):
            marks = 5
        exam.append({"question": _t(q["question"], 500), "marks": marks, "answer": points[:12]})
    return {
        "notes": {"overview": _t(n.get("overview"), 700), "sections": sections, "key_terms": terms,
                  "worked_example": example, "mistakes": [_t(m, 300) for m in (n.get("mistakes") or [])[:5] if _t(m)]},
        "quiz": quiz, "exam": exam, "fixes": [_t(f, 200) for f in (d.get("fixes") or []) if _t(f)][:10],
    }


def _answer_index(a, opts: list[str]) -> int | None:
    """The AI may give the answer as 2, "2", "C", "C) 8", or the option text itself."""
    if isinstance(a, bool):
        return None
    if isinstance(a, (int, float)):
        return int(a) if 0 <= int(a) < 4 else None
    a = _t(a, 200)
    if re.fullmatch(r"[0-3]", a):
        return int(a)
    m = re.match(r"^\(?([A-Da-d])(?:[).:]|\s|$)", a)
    if m:
        return "abcd".index(m.group(1).lower())
    low = [o.lower() for o in opts]
    return low.index(a.lower()) if a.lower() in low else None


def mock_study(topic: str) -> dict:
    return {
        "notes": {
            "overview": f"{topic} is a core idea in this unit. These are placeholder notes for the offline demo.",
            "sections": [{"heading": "The idea", "body": f"What {topic} means, in plain words.", "points": ["First key point", "Second key point"]},
                         {"heading": "How it works", "body": "Step by step, with an example.", "points": ["Inputs are combined", "Outputs follow"]}],
            "key_terms": [{"term": "Truth table", "meaning": "A list of outputs for every input combination"},
                          {"term": "State", "meaning": "What a circuit remembers"}],
            "worked_example": {"problem": "Simplify A·B + A·B'", "steps": ["Factor out A: A·(B + B')", "B + B' = 1"], "answer": "A"},
            "mistakes": ["Forgetting a row in the truth table: always list 2^n rows."],
        },
        "quiz": [
            {"question": "How many rows does a truth table with 3 inputs have?", "options": ["3", "6", "8", "9"], "answer": 2,
             "why": "Each input doubles the combinations: 2 × 2 × 2 = 8."},
            {"question": "Which circuit has memory?", "options": ["Combinational", "Sequential", "Both", "Neither"], "answer": 1,
             "why": "Sequential circuits store state in flip-flops."},
        ],
        "exam": [
            {"question": f"Define {topic}.", "marks": 2, "answer": ["Definition", "One example"]},
            {"question": f"Explain {topic} with a diagram.", "marks": 5, "answer": ["Diagram", "Explanation of each part", "Example"]},
        ],
    }
