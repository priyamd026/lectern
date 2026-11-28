# Lectern

![tests](https://github.com/priyamd026/lectern/actions/workflows/ci.yml/badge.svg)

**[▶ Watch the 74-second demo](docs/lectern-demo.mp4)**

Upload a course syllabus (a PDF, phone photos of the pages, or pasted text). Lectern turns every topic into a
**narrated video lecture with generated diagrams**, plus **study notes, a quiz and exam questions**. It can also join a
whole module into **one long lecture with chapters and a printable cheat sheet**.

![Landing page with a 3D ring of generated lecture slides](docs/landing.jpg)

| A state diagram drawn by the app | A comparison table |
|---|---|
| ![](docs/slide-state-diagram.jpg) | ![](docs/slide-table.jpg) |

![Interactive quiz under each lecture](docs/quiz.jpg)

## Features

- **Any syllabus in.** It reads text PDFs, scanned PDFs and phone photos (the vision model picks itself from what's
  available on your Groq key), and turns them into units and numbered topics.
- **Lectures that teach visually.** Each slide gets a generated visual: a flowchart, state machine, truth table,
  steps, comparison, chart, formula or code. Bullets fade in as the narrator reaches them. Every video has captions,
  speed control and a clickable transcript.
- **Double-checked.** A second AI pass reviews code, tables, formulas and diagrams before recording and fixes mistakes
  (for example an undeclared Verilog `reg`). A safety guard rejects reviews that delete content, and the fixes are shown
  under the video.
- **Study pack per topic.** Notes with the lecture's diagrams, key terms, a worked example and common mistakes. There's
  an interactive 5-question quiz, and university-style 2/5/10-mark questions with model answers. The notes print to PDF.
- **Whole-module videos.** A narrated intro, then every topic joined losslessly, with chapters, shifted captions and a
  one-page cheat sheet.
- **Robust.** Every result is cached. API calls retry, honour rate limits and fall back to a backup model. Narration
  falls back across three engines, and bad visuals are dropped instead of crashing the render. The test suite runs
  offline.

## How it works

1. **Read the syllabus.** Text PDFs are read with pypdf. Photos (JPG/PNG/HEIC, several pages at once) and scanned PDFs are transcribed by a Groq vision model, after fixing photo rotation and resizing. Tesseract is the fallback if it's installed. An LLM (Groq) turns the text into units and topics. A rule-based parser takes over if the AI returns nothing.
2. **Write the lecture.** The LLM writes 5–7 slides. Each bullet has short on-screen text and spoken narration, and each slide includes a structured visual spec (JSON) chosen from 8 types. Every spec is validated before drawing, and a bad one is dropped instead of breaking the video.
3. **Record the narration.** Free Microsoft neural voices via `edge-tts` (Indian, American and British English), 4 clips at a time. If that fails, it falls back to macOS `say`, then to a silent timing track, so a video always renders.
4. **Draw the slides.** Pillow renders 1080p frames with a small layout engine in `app/visuals.py`. Flowcharts use layered layout, state machines are drawn on a ring with curved back-edges and self-loops, and tables size their columns to fit. Eased crossfades are blended between every step.
5. **Make the video.** ffmpeg joins frames and audio with timing exact to the sample, adds `+faststart` for instant playback, and writes WebVTT captions timed to the narration.

6. **Whole modules.** An intro card is narrated, every topic is built (reusing any already made), and the clips are joined losslessly with ffmpeg's concat demuxer. Chapter times come from the real clip durations, and captions are shifted to match.

Generated lectures are cached by topic and voice, so opening the same topic again is instant.

## Run it (macOS)

```bash
./run.sh            # first run creates .venv, installs everything, and creates .env
# put your GROQ_API_KEY in .env (free at console.groq.com), then:
./run.sh
```

Open http://localhost:8000. You don't need to install ffmpeg: it comes with the `imageio-ffmpeg` package.

**Demo without an API key:** set `LLM_PROVIDER=mock` in `.env` to get placeholder lectures.
**Photos and scanned PDFs** use your Groq key, so nothing extra to install. For an offline fallback: `brew install tesseract && .venv/bin/pip install pytesseract`.

## Tests

```bash
.venv/bin/pytest -q
```

The tests run fully offline with the mock model and silent narration. They cover syllabus parsing, upload validation, the full lecture-to-MP4 pipeline, caching and ID/path safety.

## Project layout

```
app/config.py    settings from .env
app/llm.py       Groq client: JSON mode, retries, rate-limit backoff, model fallback
app/syllabus.py  PDF/OCR text extraction, outline parsing
app/script.py    lecture-writing prompt and validation
app/tts.py       narration with edge-tts / say / silent fallbacks
app/render.py    slide drawing (Pillow)
app/visuals.py   diagram / table / chart / steps / compare / formula / code renderers
app/lecture.py   job pipeline, progress, caching, ffmpeg assembly, captions, module videos
app/study.py     accuracy review pass; notes / quiz / exam question generation
app/notes_page.py printable notes and cheat sheets
app/api.py       FastAPI endpoints and the web page
web/index.html   the single-page UI
web/hero.js      3D landing scene (Three.js): slide ring, chalk-dust particles, pointer parallax
```

## Credits

The landing page's 3D slide ring uses Three.js (MIT), bundled in `assets/vendor/` so it works offline. The scene is in `web/hero.js`, and it falls back to a still image if WebGL isn't available.


Fonts: Inter (SIL OFL 1.1) and DejaVu Sans Mono (free license). See `assets/fonts/`.
