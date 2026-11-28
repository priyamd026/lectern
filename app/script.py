"""Write the lecture: slides with short on-screen bullets and the spoken narration for each."""
import re

from .config import settings
from .llm import chat_json
from .visuals import sanitize_visual

LECTURE_SYSTEM = """You are an excellent university lecturer who records short, visual video lectures.
Write a lecture on ONE syllabus topic for undergraduate engineering students.
Return JSON exactly in this shape:
{
  "title": "<lecture title>",
  "intro": "<2-3 spoken sentences: greet, say what we'll learn and why it matters>",
  "slides": [
    {
      "title": "<slide heading, max 6 words>",
      "bullets": [
        {"text": "<what appears on screen, max 10 words, no full stop>",
         "say": "<what the teacher says while this bullet appears: 2-3 natural spoken sentences that EXPLAIN, with an example or analogy>"}
      ],
      "visual": <ONE visual object, see below>
    }
  ],
  "summary": ["<key takeaway, max 10 words>", "..."],
  "outro": "<1-2 spoken sentences wrapping up>"
}

Every slide MUST have a "visual" that teaches the slide's idea at a glance. Pick the best type:
- {"type": "diagram", "style": "flow", "nodes": [{"id": "a", "label": "Input"}, ...], "edges": [{"from": "a", "to": "b", "label": "optional"}]}
    flowcharts, block diagrams, pipelines, hierarchies, data paths. 3-7 nodes, labels max 4 words.
- {"type": "diagram", "style": "states", ...same nodes/edges...}  state machines / automata; edge labels like "1/0".
- {"type": "table", "headers": ["A", "B", "A AND B"], "rows": [["0", "0", "0"], ...]}
    truth tables, excitation tables, worked numbers, feature comparisons. Max 5 columns, 8 rows. Must be correct.
- {"type": "steps", "items": ["...", "..."]}  an ordered procedure or algorithm, 3-5 items, max 8 words each.
- {"type": "compare", "left": {"title": "...", "points": ["..."]}, "right": {"title": "...", "points": ["..."]}}  X vs Y.
- {"type": "chart", "title": "...", "labels": ["..."], "values": [numbers], "unit": "ms"}  real numeric comparisons only.
- {"type": "formula", "lines": ["Y = A'B + AB'"], "caption": "what it means"}  key equations, max 3 short lines.
- {"type": "code", "text": "line1\nline2"}  programs or pseudo-code, max 12 lines.
Use a variety of types across the lecture. Visuals must be factually correct and match what is said.
A diagram must have arrows (edges); never use it for loose labels. Draw a K-map as a table whose row and column
headers are in Gray-code order (00, 01, 11, 10) with the 0/1 values in the cells.

Rules:
- 5 to 7 slides, each with 2 to 3 bullets. Build from basics to deeper ideas, then an example or application.
- Narration is spoken aloud: plain words, no markdown, no symbols like *, #, or LaTeX. Spell out formulas in words.
- 3 to 5 summary points. Be accurate. Stay within the topic; mention prerequisites only briefly."""


def write_lecture(course: str, unit: str, topic: str, unit_topics: list[str], minutes: int = 5, on_status=None) -> dict:
    if settings.llm_provider == "mock":
        return sanitize_lecture(mock_lecture(course, unit, topic))
    user = (
        f"Course: {course}\nUnit: {unit}\nOther topics in this unit (for context, don't teach them): "
        f"{', '.join(t for t in unit_topics if t != topic)[:1500]}\n\n"
        f"Topic to teach: {topic}\nTarget length: about {minutes} minutes of speech."
    )
    return sanitize_lecture(chat_json(LECTURE_SYSTEM, user, temperature=0.5, on_status=on_status))


def _clean(text, n):
    text = str(text or "")
    text = re.sub(r"[*#`_]{1,3}|\$+|\\\(|\\\)", "", text)
    return re.sub(r"\s+", " ", text).strip()[:n]


def sanitize_lecture(lec: dict) -> dict:
    slides = []
    for s in (lec.get("slides") or [])[:10]:
        if not isinstance(s, dict):
            continue
        bullets = []
        for b in (s.get("bullets") or [])[:5]:
            if isinstance(b, str):
                b = {"text": b, "say": b}
            text, say = _clean(b.get("text"), 110).rstrip("."), _clean(b.get("say"), 900)
            if text:
                bullets.append({"text": text, "say": say or text})
        visual = sanitize_visual(s.get("visual"))
        if visual is None and s.get("code"):  # older/alternative shape
            visual = sanitize_visual({"type": "code", "text": s.get("code")})
        if bullets:
            slides.append({"title": _clean(s.get("title"), 60) or "Key idea", "bullets": bullets, "visual": visual})
    if not slides:
        raise ValueError("The AI returned an empty lecture. Try again.")
    summary = [_clean(x, 110).rstrip(".") for x in (lec.get("summary") or [])[:5] if _clean(x, 110)]
    if not summary:
        summary = [s["title"] for s in slides[:4]]
    return {
        "title": _clean(lec.get("title"), 90) or slides[0]["title"],
        "intro": _clean(lec.get("intro"), 600) or "Let's get started.",
        "slides": slides,
        "summary": summary,
        "outro": _clean(lec.get("outro"), 400) or "That's it for this lecture. Thanks for watching.",
    }


def mock_lecture(course: str, unit: str, topic: str) -> dict:
    """Offline placeholder lecture (with one of each visual) so the pipeline runs without an API key."""
    say = lambda t: f"{t}. This is placeholder narration for the offline demo."
    return {
        "title": topic,
        "intro": f"Hello everyone. In this lecture from {unit}, we will learn about {topic}.",
        "slides": [
            {"title": "The big picture", "bullets": [{"text": "Inputs flow through a process", "say": say("Inputs")},
                                                     {"text": "Feedback keeps it stable", "say": say("Feedback")}],
             "visual": {"type": "diagram", "style": "flow", "nodes": [
                 {"id": "in", "label": "Input"}, {"id": "p", "label": "Process"}, {"id": "out", "label": "Output"},
                 {"id": "fb", "label": "Feedback"}],
                 "edges": [{"from": "in", "to": "p"}, {"from": "p", "to": "out"}, {"from": "out", "to": "fb"},
                           {"from": "fb", "to": "p", "label": "adjust"}]}},
            {"title": "A truth table", "bullets": [{"text": "List every input combination", "say": say("Inputs")},
                                                    {"text": "Read the output column", "say": say("Output")}],
             "visual": {"type": "table", "headers": ["A", "B", "A AND B", "A OR B"],
                        "rows": [["0", "0", "0", "0"], ["0", "1", "0", "1"], ["1", "0", "0", "1"], ["1", "1", "1", "1"]]}},
            {"title": "A state machine", "bullets": [{"text": "States remember the past", "say": say("States")},
                                                      {"text": "Inputs move between states", "say": say("Inputs")}],
             "visual": {"type": "diagram", "style": "states", "nodes": ["S0", "S1", "S2"],
                        "edges": [{"from": "S0", "to": "S1", "label": "1"}, {"from": "S1", "to": "S2", "label": "1"},
                                  {"from": "S2", "to": "S0", "label": "0"}, {"from": "S0", "to": "S0", "label": "0"}]}},
            {"title": "How to solve it", "bullets": [{"text": "Follow the method in order", "say": say("Method")},
                                                      {"text": "Check the result at the end", "say": say("Check")}],
             "visual": {"type": "steps", "items": ["Write the truth table", "Draw the K-map", "Group the ones",
                                                   "Write the simplified expression"]}},
            {"title": "Two approaches", "bullets": [{"text": "Each has trade-offs", "say": say("Trade-offs")}],
             "visual": {"type": "compare", "left": {"title": "Combinational", "points": ["No memory", "Output from inputs only"]},
                        "right": {"title": "Sequential", "points": ["Has memory", "Depends on past inputs", "Needs a clock"]}}},
            {"title": "Numbers and formulas", "bullets": [{"text": "Measure average waiting time", "say": say("Measure")},
                                                           {"text": "De Morgan's law", "say": say("Law")}],
             "visual": {"type": "chart", "title": "Average waiting time", "labels": ["FCFS", "SJF", "RR"],
                        "values": [10.25, 7, 8.5], "unit": "ms"}},
            {"title": "The key law", "bullets": [{"text": "Complement swaps AND and OR", "say": say("Law")}],
             "visual": {"type": "formula", "lines": ["(A · B)' = A' + B'", "(A + B)' = A' · B'"],
                        "caption": "De Morgan's theorems"}},
        ],
        "summary": [f"{topic} defined", "Read a truth table", "Traced a state machine"],
        "outro": "That's all for this lecture. Thanks for watching.",
    }
