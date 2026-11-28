"""Settings, read from environment variables (and a .env file if present)."""
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = re.sub(r"\s+#.*$", "", value).strip().strip('"').strip("'")  # drop "  # comment"
        os.environ.setdefault(key.strip(), value)


_load_dotenv()


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass
class Settings:
    # LLM: "groq" (needs GROQ_API_KEY) or "mock" (offline, for tests and demos)
    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "groq"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", "openai/gpt-oss-120b"))
    llm_fallback_model: str = field(default_factory=lambda: _env("LLM_FALLBACK_MODEL", "openai/gpt-oss-20b"))
    groq_api_key: str = field(default_factory=lambda: _env("GROQ_API_KEY", ""))
    vision_model: str = field(default_factory=lambda: _env("VISION_MODEL", ""))
    review: bool = field(default_factory=lambda: _env("REVIEW", "on").lower() not in ("off", "0", "false", "no"))
    reasoning_effort: str = field(default_factory=lambda: _env("REASONING_EFFORT", "low"))
    llm_timeout: float = field(default_factory=lambda: float(_env("LLM_TIMEOUT", "90")))
    llm_retries: int = field(default_factory=lambda: int(_env("LLM_RETRIES", "2")))

    # Voice: "edge" (free Microsoft neural voices, needs internet), "say" (macOS built-in), "silent"
    tts_engine: str = field(default_factory=lambda: _env("TTS_ENGINE", "edge"))
    tts_rate: str = field(default_factory=lambda: _env("TTS_RATE", "+12%"))  # narration speed, e.g. +0%, +20%
    default_voice: str = field(default_factory=lambda: _env("TTS_VOICE", "en-IN-NeerjaNeural"))

    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", str(ROOT / "data"))))
    max_upload_mb: int = field(default_factory=lambda: int(_env("MAX_UPLOAD_MB", "15")))
    width: int = 1920
    height: int = 1080


settings = Settings()

VOICES = {
    "en-IN-NeerjaNeural": "Neerja (Indian English, female)",
    "en-IN-PrabhatNeural": "Prabhat (Indian English, male)",
    "en-US-AriaNeural": "Aria (American, female)",
    "en-US-GuyNeural": "Guy (American, male)",
    "en-GB-SoniaNeural": "Sonia (British, female)",
}
