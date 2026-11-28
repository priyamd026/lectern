"""Printable HTML for a topic's study notes or a module's cheat sheet ("Save as PDF" = the browser's print)."""
from html import escape as e

CSS = """
@font-face { font-family: Inter; src: url(/assets/fonts/Inter-Regular.otf); font-weight: 400; }
@font-face { font-family: Inter; src: url(/assets/fonts/Inter-SemiBold.otf); font-weight: 600; }
@font-face { font-family: "Inter Display"; src: url(/assets/fonts/InterDisplay-Bold.otf); font-weight: 700; }
:root { --ink: #1d2a25; --soft: #4a5c54; --line: #d9dfd9; --accent: #2f5a4b; --mark: #f6e7b0; }
* { box-sizing: border-box; }
body { margin: 0; background: #f4f2ec; color: var(--ink); font: 400 15.5px/1.6 Inter, system-ui, sans-serif; }
main { max-width: 820px; margin: 0 auto; padding: 48px 40px 80px; background: #fffdf8; min-height: 100vh; }
.bar { position: sticky; top: 0; display: flex; gap: 12px; justify-content: flex-end; padding: 12px 24px; background: #1d3029; }
.bar button, .bar a { font: 600 14px Inter, sans-serif; border: 0; border-radius: 999px; padding: 9px 18px; cursor: pointer; text-decoration: none; }
.bar button { background: #f2d378; color: #1c2a24; } .bar a { background: none; color: #efebdf; box-shadow: inset 0 0 0 1.5px #355047; }
.kicker { color: var(--soft); font-size: 13.5px; margin: 0 0 6px; }
h1 { font: 700 34px/1.12 "Inter Display", Inter, sans-serif; margin: 0 0 14px; letter-spacing: -.01em; }
h2 { font: 700 21px/1.25 "Inter Display", Inter, sans-serif; margin: 34px 0 10px; color: var(--accent); }
h3 { font: 600 16px/1.3 Inter, sans-serif; margin: 22px 0 6px; }
.overview { font-size: 17px; color: var(--soft); border-left: 4px solid var(--mark); padding: 2px 0 2px 16px; margin: 0 0 8px; }
ul, ol { padding-left: 22px; margin: 8px 0; } li { margin: 4px 0; }
dl { display: grid; grid-template-columns: minmax(130px, 30%) 1fr; gap: 8px 18px; margin: 10px 0; }
dt { font-weight: 600; } dd { margin: 0; color: var(--soft); }
.box { border: 1px solid var(--line); border-radius: 12px; padding: 16px 20px; margin: 12px 0; background: #fff; }
.answer { background: var(--mark); padding: 2px 8px; border-radius: 6px; font-weight: 600; }
figure { margin: 14px 0; } figure img { width: 100%; border-radius: 10px; display: block; }
figcaption { color: var(--soft); font-size: 13px; margin-top: 6px; }
.figs { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.q { margin: 14px 0; } .q .marks { color: var(--soft); font-size: 13px; }
.formula { font-family: "DejaVu Sans Mono", ui-monospace, monospace; background: #f1efe7; padding: 2px 8px; border-radius: 6px; }
.topic { break-inside: avoid; border-top: 2px solid var(--line); padding-top: 14px; margin-top: 20px; }
.topic h3 { margin-top: 0; font-size: 17px; }
.cols { columns: 2; column-gap: 28px; } .cols > * { break-inside: avoid; }
@media print {
  .bar { display: none; } body { background: #fff; } main { padding: 0; max-width: none; }
  h2 { break-after: avoid; } .box, figure { break-inside: avoid; }
  @page { margin: 16mm 15mm; }
}
"""


def _page(title: str, body: str, back: str) -> str:
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><link rel="icon" href="data:,">
<title>{e(title)}</title><style>{CSS}</style></head><body>
<div class="bar"><a href="{back}">Back to Lectern</a><button onclick="print()">Save as PDF</button></div>
<main>{body}</main></body></html>"""


def topic_notes(meta: dict, study: dict) -> str:
    n, lid = study["notes"], meta["id"]
    parts = [f'<p class="kicker">{e(meta["course"])} · {e(meta["unit"])}</p>',
             f'<h1>{e(meta["topic"])}</h1>', f'<p class="overview">{e(n["overview"])}</p>']
    for s in n["sections"]:
        parts.append(f'<h2>{e(s["heading"])}</h2><p>{e(s["body"])}</p>')
        if s["points"]:
            parts.append("<ul>" + "".join(f"<li>{e(p)}</li>" for p in s["points"]) + "</ul>")
    if study.get("images"):
        parts.append("<h2>Diagrams from the lecture</h2><div class=\"figs\">" + "".join(
            f'<figure><img src="/media/{lid}/{e(im["file"])}" alt="{e(im["title"])}"><figcaption>{e(im["title"])}</figcaption></figure>'
            for im in study["images"]) + "</div>")
    if n["key_terms"]:
        parts.append("<h2>Key terms</h2><dl>" + "".join(f"<dt>{e(k['term'])}</dt><dd>{e(k['meaning'])}</dd>" for k in n["key_terms"]) + "</dl>")
    we = n.get("worked_example")
    if we:
        parts.append(f'<h2>Worked example</h2><div class="box"><p><b>Problem.</b> {e(we["problem"])}</p><ol>'
                     + "".join(f"<li>{e(s)}</li>" for s in we["steps"]) + f'</ol><p>Answer: <span class="answer">{e(we["answer"])}</span></p></div>')
    if n["mistakes"]:
        parts.append("<h2>Common mistakes</h2><ul>" + "".join(f"<li>{e(m)}</li>" for m in n["mistakes"]) + "</ul>")
    if study["exam"]:
        parts.append("<h2>Exam questions</h2>" + "".join(
            f'<div class="q"><b>Q{i}.</b> {e(q["question"])} <span class="marks">({q["marks"]} marks)</span>'
            + "<ul>" + "".join(f"<li>{e(a)}</li>" for a in q["answer"]) + "</ul></div>"
            for i, q in enumerate(study["exam"], 1)))
    if study["quiz"]:
        parts.append("<h2>Quick quiz</h2><ol>" + "".join(
            f'<li class="q">{e(q["question"])}<ol type="A">' + "".join(f"<li>{e(o)}</li>" for o in q["options"])
            + "</ol></li>" for q in study["quiz"]) + "</ol>"
            + "<p class=\"kicker\">Answers: " + ", ".join(f"{i}{'ABCD'[q['answer']]}" for i, q in enumerate(study["quiz"], 1)) + "</p>")
    return _page(f"{meta['topic']} notes", "".join(parts), "/")


def cheatsheet(sheet: dict) -> str:
    parts = [f'<p class="kicker">{e(sheet["course"])}</p>', f'<h1>{e(sheet["unit"])}: cheat sheet</h1>',
             '<p class="overview">One page per module for last-minute revision: the key idea, the main points, '
             'terms and formulas for every topic.</p>']
    for i, t in enumerate(sheet["topics"], 1):
        block = [f'<div class="topic"><h3>{i}. {e(t["topic"])}</h3><p>{e(t["overview"])}</p>']
        if t["key_points"]:
            block.append("<ul>" + "".join(f"<li>{e(p)}</li>" for p in t["key_points"]) + "</ul>")
        if t["formulas"]:
            block.append("<p>" + " &nbsp; ".join(f'<span class="formula">{e(f)}</span>' for f in t["formulas"]) + "</p>")
        if t["terms"]:
            block.append("<dl>" + "".join(f"<dt>{e(k['term'])}</dt><dd>{e(k['meaning'])}</dd>" for k in t["terms"]) + "</dl>")
        parts.append("".join(block) + "</div>")
    return _page(f"{sheet['unit']} cheat sheet", "".join(parts), "/")
