from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_MODELS: dict[str, str] = {
    "gemini": "gemini-2.5-flash",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-3-5-haiku-latest",
    "openai_compatible": "llama-3.3-70b-versatile",
    "ollama": "gemma4:26b",
}

DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_AI_TIMEOUT = 90
DEFAULT_OLLAMA_TIMEOUT = 600
DEFAULT_OLLAMA_NUM_CTX = 32768
DEFAULT_OLLAMA_NUM_PREDICT = 12288


def _parse_optional_bool(raw: str | None) -> bool | None:
    if raw is None:
        return None
    val = raw.strip().lower()
    if not val:
        return None
    if val in ("1", "true", "yes", "on"):
        return True
    if val in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"Valore booleano non valido: {raw!r} (usa true o false)")


@dataclass(frozen=True)
class SourceLink:
    url: str
    category: str = "Generale"


@dataclass(frozen=True)
class Config:
    gmail_user: str
    gmail_app_password: str
    email_to: list[str]
    ai_provider: str
    ai_api_key: str
    ai_model: str
    ai_base_url: str
    ai_timeout: int
    ollama_num_ctx: int
    ollama_num_predict: int
    ollama_think: bool | None
    ollama_keep_alive: str
    lookback_hours: int
    max_items_per_source: int
    digest_language: str
    links_file: Path


def load_config(links_file_override: str | None = None) -> Config:
    load_dotenv()

    ai_provider = (os.getenv("AI_PROVIDER") or "gemini").strip().lower()
    ai_model = (os.getenv("AI_MODEL") or "").strip() or DEFAULT_MODELS.get(
        ai_provider, ""
    )
    ai_base_url = (os.getenv("AI_BASE_URL") or "").strip().rstrip("/")
    if ai_provider == "ollama" and not ai_base_url:
        ai_base_url = DEFAULT_OLLAMA_BASE_URL

    default_timeout = (
        DEFAULT_OLLAMA_TIMEOUT if ai_provider == "ollama" else DEFAULT_AI_TIMEOUT
    )
    ai_timeout = int(os.getenv("AI_TIMEOUT") or str(default_timeout))

    raw_recipients = os.getenv("EMAIL_TO") or os.getenv("GMAIL_USER") or ""
    email_to = [addr.strip() for addr in raw_recipients.split(",") if addr.strip()]

    links_path = Path(
        links_file_override or os.getenv("LINKS_FILE") or "links.txt"
    )

    return Config(
        gmail_user=(os.getenv("GMAIL_USER") or "").strip(),
        gmail_app_password=(os.getenv("GMAIL_APP_PASSWORD") or "").strip(),
        email_to=email_to,
        ai_provider=ai_provider,
        ai_api_key=(os.getenv("AI_API_KEY") or "").strip(),
        ai_model=ai_model,
        ai_base_url=ai_base_url,
        ai_timeout=ai_timeout,
        ollama_num_ctx=int(
            os.getenv("OLLAMA_NUM_CTX") or str(DEFAULT_OLLAMA_NUM_CTX)
        ),
        ollama_num_predict=int(
            os.getenv("OLLAMA_NUM_PREDICT") or str(DEFAULT_OLLAMA_NUM_PREDICT)
        ),
        ollama_think=_parse_optional_bool(os.getenv("OLLAMA_THINK")),
        ollama_keep_alive=(os.getenv("OLLAMA_KEEP_ALIVE") or "").strip(),
        lookback_hours=int(os.getenv("LOOKBACK_HOURS") or "24"),
        max_items_per_source=int(os.getenv("MAX_ITEMS_PER_SOURCE") or "15"),
        digest_language=(os.getenv("DIGEST_LANGUAGE") or "Italiano").strip(),
        links_file=links_path,
    )


def load_links(path: Path) -> list[SourceLink]:
    if not path.exists():
        raise FileNotFoundError(
            f"File dei link non trovato: {path.resolve()}. "
            "Crea 'links.txt' con un URL per riga."
        )

    sources: list[SourceLink] = []
    seen_urls: set[str] = set()
    current_category = "Generale"

    category_pattern = re.compile(r"^\[(.+)\]$")

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue

        cat_match = category_pattern.match(line)
        if cat_match:
            current_category = cat_match.group(1).strip() or "Generale"
            continue

        # Supporta commenti inline separati da spazio (es. "https://... # nota")
        url = line.split(" #", 1)[0].strip()
        if not url:
            continue
        if not url.startswith(("http://", "https://")):
            url = f"https://{url}"

        if url not in seen_urls:
            seen_urls.add(url)
            sources.append(SourceLink(url=url, category=current_category))

    return sources
