"""Tiny JSON-returning LLM client for Groq (OpenAI-compatible API), with retries."""
import json
import re
import time

import httpx

from .config import settings

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


class LLMError(RuntimeError):
    pass


def parse_json(text: str) -> dict:
    """Parse a JSON object out of a model reply, tolerating code fences or chatter."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start : end + 1])
        raise


def _retry_after(r: httpx.Response) -> float:
    if r.headers.get("retry-after"):
        try:
            return min(float(r.headers["retry-after"]), 30)
        except ValueError:
            pass
    m = re.search(r"try again in ([\d.]+)s", r.text)
    return min(float(m.group(1)) + 0.5, 30) if m else 0


def chat_json(system: str, user: str, temperature: float = 0.4, on_status=None) -> dict:
    """Ask for a JSON object. on_status(msg) reports waits (rate limits, retries) to the UI."""
    say = on_status or (lambda msg: None)
    if not settings.groq_api_key:
        raise LLMError("GROQ_API_KEY is not set. Add it to the .env file, or set LLM_PROVIDER=mock for a demo.")
    models = [settings.llm_model]
    if settings.llm_fallback_model and settings.llm_fallback_model != settings.llm_model:
        models.append(settings.llm_fallback_model)

    last_error = ""
    for model in models:
        use_json_mode = True
        use_reasoning = "gpt-oss" in model  # these think before answering; keep it short
        for attempt in range(settings.llm_retries + 1):
            body = {
                "model": model,
                "temperature": temperature,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            }
            if use_json_mode:
                body["response_format"] = {"type": "json_object"}
            if use_reasoning:
                body["reasoning_effort"] = settings.reasoning_effort
            started = time.time()
            try:
                r = httpx.post(
                    GROQ_URL,
                    json=body,
                    headers={"Authorization": f"Bearer {settings.groq_api_key}"},
                    timeout=settings.llm_timeout,
                )
            except httpx.HTTPError as e:
                last_error = f"network error: {e}"
                say("Network hiccup, retrying")
                time.sleep(2 ** attempt)
                continue
            if r.is_success:
                try:
                    data = r.json()
                    usage = data.get("usage", {})
                    print(f"[llm] {model} answered in {time.time() - started:.1f}s "
                          f"({usage.get('completion_tokens', '?')} tokens out)", flush=True)
                    return parse_json(data["choices"][0]["message"]["content"])
                except (KeyError, ValueError, json.JSONDecodeError) as e:
                    last_error = f"model returned invalid JSON ({e})"
                    continue
            last_error = f"{model}: HTTP {r.status_code} {r.text[:200]}"
            if r.status_code in (404, 401, 403):
                break  # model unavailable or bad key: try the next model / give up
            if r.status_code == 400 and use_reasoning and "reasoning" in r.text.lower():
                use_reasoning = False
                continue
            if r.status_code == 400 and use_json_mode and "json" in r.text.lower():
                use_json_mode = False  # JSON mode failed to validate; retry asking in plain text
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                wait = _retry_after(r) or 2 ** attempt
                print(f"[llm] {model}: HTTP {r.status_code}, waiting {wait:.0f}s", flush=True)
                say(f"Groq's free tier is busy, retrying in {wait:.0f}s" if r.status_code == 429
                    else f"Groq had an error, retrying in {wait:.0f}s")
                time.sleep(wait)
                continue
            break
        if model != models[-1]:
            say(f"Trying the backup model ({models[-1]})")
        if "401" in last_error or "403" in last_error:
            break
    raise LLMError(f"The AI model call failed: {last_error}")


# Vision models to try, newest first. Groq renames/retires these often, so we also ask
# the API which models this key can use and pick a vision-capable one automatically.
VISION_CANDIDATES = [
    "qwen/qwen3.8-27b",
    "meta-models/muse-spark-open",
    "qwen/qwen3.6-27b",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
    "meta-llama/llama-4-scout-17b-16e-instruct",
]
VISION_HINTS = ("vision", "scout", "maverick", "muse", "qwen3.", "-vl", "llava")
_vision_ok: str | None = None


def _available_models() -> list[str]:
    try:
        r = httpx.get("https://api.groq.com/openai/v1/models",
                      headers={"Authorization": f"Bearer {settings.groq_api_key}"}, timeout=20)
        return [m["id"] for m in r.json().get("data", [])] if r.is_success else []
    except (httpx.HTTPError, ValueError, KeyError):
        return []


def _vision_models() -> list[str]:
    order = ([_vision_ok] if _vision_ok else []) + [settings.vision_model] + VISION_CANDIDATES
    available = _available_models()
    if available:
        known = [m for m in order if m in available]
        guessed = [m for m in available if any(h in m.lower() for h in VISION_HINTS)
                   and not any(x in m.lower() for x in ("guard", "whisper", "tts", "orpheus"))]
        order = known + guessed
    return list(dict.fromkeys(m for m in order if m))


def read_image_text(jpeg: bytes, prompt: str) -> str:
    """Transcribe the text in one image with a Groq vision model (auto-selected)."""
    global _vision_ok
    import base64

    if not settings.groq_api_key:
        raise LLMError("GROQ_API_KEY is not set, so photos can't be read.")
    url = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
    last = "no vision model is available for this API key"
    for model in _vision_models():
        body = {
            "model": model,
            "temperature": 0,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": url}},
            ]}],
        }
        for attempt in range(settings.llm_retries + 1):
            try:
                r = httpx.post(GROQ_URL, json=body, headers={"Authorization": f"Bearer {settings.groq_api_key}"},
                               timeout=settings.llm_timeout)
            except httpx.HTTPError as e:
                last = f"network error: {e}"
                time.sleep(2 ** attempt)
                continue
            if r.is_success:
                _vision_ok = model
                text = r.json()["choices"][0]["message"]["content"] or ""
                return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
            last = f"{model}: HTTP {r.status_code} {r.text[:160]}"
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(_retry_after(r) or 2 ** attempt)
                continue
            break  # 400/404 etc: this model can't do it, try the next one
        if "401" in last:
            break
    raise LLMError(f"Reading the image failed: {last}")
