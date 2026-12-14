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
}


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
        ai_base_url=(os.getenv("AI_BASE_URL") or "").strip().rstrip("/"),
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
