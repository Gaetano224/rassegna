from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from typing import Any

import requests

from src.config import Config
from src.scraper import Article

logger = logging.getLogger(__name__)

MAX_ARTICLES_IN_PROMPT = 80
AI_TIMEOUT = 90


def _build_articles_payload(articles: list[Article]) -> str:
    # Bilancia le categorie se ci sono moltissimi articoli
    by_category: dict[str, list[Article]] = defaultdict(list)
    for art in articles:
        by_category[art.category].append(art)

    selected: list[Article] = []
    categories = list(by_category.keys())
    per_cat_limit = max(10, MAX_ARTICLES_IN_PROMPT // max(1, len(categories)))
    for cat in categories:
        selected.extend(by_category[cat][:per_cat_limit])
    selected = selected[:MAX_ARTICLES_IN_PROMPT]

    lines: list[str] = []
    for idx, art in enumerate(selected, start=1):
        date_str = (
            art.published_at.strftime("%Y-%m-%d %H:%M UTC")
            if art.published_at
            else "recente"
        )
        lines.append(
            f"[{idx}] Categoria: {art.category} | Fonte: {art.source_name} | Data: {date_str}\n"
            f"Titolo: {art.title}\n"
            f"URL: {art.url}\n"
            f"Estratto: {art.summary or '(nessun estratto)'}"
        )
    return "\n\n".join(lines)


def _build_prompt(articles: list[Article], config: Config) -> tuple[str, str]:
    system_prompt = (
        f"Sei un caporedattore esperto che prepara una rassegna stampa mattutina ESCLUSIVAMENTE in {config.digest_language}. "
        "Anche se le fonti originali sono in inglese, cinese, giapponese, coreano, tedesco, francese, spagnolo o altre lingue, "
        f"devi tradurre e scrivere OGNI titolo, riassunto, nota e categoria in {config.digest_language} naturale e scorrevole.\n"
        "Il tuo compito è filtrare il rumore e selezionare SOLO gli eventi davvero rilevanti delle ultime "
        f"{config.lookback_hours} ore basandoti esclusivamente sugli articoli forniti, dedicando particolare attenzione "
        "ai nuovi sviluppi di ricerca scientifica e tecnologica.\n"
        "Regole fondamentali:\n"
        "1. Non inventare mai notizie, dati o URL: usa solo fatti e URL presenti negli articoli forniti.\n"
        "2. Se più fonti parlano dello stesso evento, uniscile in un'unica notizia citando tutte le fonti pertinenti.\n"
        "3. Scrivi tutto in italiano chiaro, asciutto, oggettivo e informativo.\n"
        "4. Non ripetere la stessa notizia sia in 'top_stories' sia in 'research_developments': metti le novità di ricerca, "
        "paper, nuovi modelli, benchmark, architetture, robotica e scoperte scientifiche nella sezione dedicata 'research_developments'.\n"
        "5. Rispondi ESCLUSIVAMENTE con un oggetto JSON valido (senza testo prima o dopo)."
    )

    articles_text = _build_articles_payload(articles)
    user_prompt = (
        f"Ecco le notizie raccolte nelle ultime {config.lookback_hours} ore dalle fonti scelte dall'utente.\n"
        f"Scrivi TUTTO in {config.digest_language} e restituisci un JSON con questa struttura esatta:\n"
        "{\n"
        '  "headline": "Titolo sintetico in italiano che riassume il tema principale della giornata",\n'
        '  "executive_summary": "Sintesi in 2-3 frasi in italiano di ciò che ha dominato le ultime 24 ore.",\n'
        '  "top_stories": [\n'
        "    {\n"
        '      "title": "Titolo chiaro e diretto in italiano",\n'
        '      "category": "Categoria in italiano (es. USA & Global, Europa, Italia, Asia, Mercato & Industria)",\n'
        '      "summary": "Riassunto in italiano di 2-4 frasi con i fatti chiave e perché è rilevante.",\n'
        '      "sources": [{"name": "Nome fonte", "url": "https://..."}]\n'
        "    }\n"
        "  ],\n"
        '  "research_developments": [\n'
        "    {\n"
        '      "title": "Titolo in italiano del nuovo sviluppo di ricerca",\n'
        '      "topic": "Ambito specifico (es. Nuovi Modelli, Ragionamento, Open Source, Robotica, Scienza & Biotech, Sicurezza AI, Hardware)",\n'
        '      "summary": "Spiegazione chiara in italiano di 2-4 frasi su cosa è stato scoperto, rilasciato o dimostrato.",\n'
        '      "why_it_matters": "Una frase concisa sul perché questo avanzamento è significativo per il settore.",\n'
        '      "sources": [{"name": "Nome fonte", "url": "https://..."}]\n'
        "    }\n"
        "  ],\n"
        '  "quick_briefs": [\n'
        "    {\n"
        '      "title": "Notizia secondaria in italiano ma utile da sapere",\n'
        '      "category": "Categoria in italiano",\n'
        '      "summary": "Una frase breve in italiano.",\n'
        '      "url": "https://..."\n'
        "    }\n"
        "  ]\n"
        "}\n\n"
        "Linee guida sulle quantità:\n"
        "- 'top_stories': tra 4 e 7 notizie principali (business, policy, geopolitica tech, grandi annunci di mercato).\n"
        "- 'research_developments': tra 3 e 6 sviluppi di ricerca (nuovi modelli, paper, benchmark, rilascio pesi open-source, agenti, robotica, AI per la scienza). Se oggi ci sono meno notizie di ricerca, includi solo quelle reali senza inventare.\n"
        "- 'quick_briefs': tra 4 e 8 notizie brevi aggiuntive.\n\n"
        f"ARTICOLI RACCOLTI:\n{articles_text}"
    )
    return system_prompt, user_prompt


def _extract_json(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    # Rimuove eventuali blocchi markdown ```json ... ```
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence_match:
        text = fence_match.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
    return json.loads(text)


def _call_gemini(system_prompt: str, user_prompt: str, config: Config) -> str:
    candidate_models: list[str] = []
    for m in (config.ai_model, "gemini-2.5-flash", "gemini-2.0-flash"):
        if m and m not in candidate_models:
            candidate_models.append(m)

    headers = {
        "x-goog-api-key": config.ai_api_key,
        "Content-Type": "application/json",
    }
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": 0.3,
            "maxOutputTokens": 8192,
            "responseMimeType": "application/json",
        },
    }

    last_error = ""
    for model_name in candidate_models:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent"
        )
        resp = requests.post(
            url,
            headers=headers,
            json=payload,
            timeout=AI_TIMEOUT,
        )
        if resp.status_code in (404, 503):
            last_error = f"HTTP {resp.status_code} su {model_name}: {resp.text[:250]}"
            logger.warning("Modello %s non disponibile (%s), provo fallback...", model_name, resp.status_code)
            continue
        if not resp.ok:
            raise RuntimeError(f"Gemini HTTP {resp.status_code}: {resp.text[:300]}")

        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError(f"Gemini non ha restituito candidati: {str(data)[:300]}")
        parts = candidates[0].get("content", {}).get("parts") or []
        text_chunks = [
            p["text"]
            for p in parts
            if isinstance(p, dict) and "text" in p and not p.get("thought")
        ]
        if not text_chunks:
            raise RuntimeError(f"Risposta Gemini vuota: {str(data)[:300]}")
        return "\n".join(text_chunks)

    raise RuntimeError(last_error or "Nessun modello Gemini disponibile.")


def _call_openai_like(
    base_url: str, system_prompt: str, user_prompt: str, config: Config
) -> str:
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {config.ai_api_key}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": config.ai_model,
        "temperature": 0.3,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "response_format": {"type": "json_object"},
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=AI_TIMEOUT)
    if resp.status_code == 400 and "response_format" in resp.text:
        # Alcuni provider OpenAI-compatible non supportano response_format
        payload.pop("response_format", None)
        resp = requests.post(url, headers=headers, json=payload, timeout=AI_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"]


def _call_anthropic(system_prompt: str, user_prompt: str, config: Config) -> str:
    url = "https://api.anthropic.com/v1/messages"
    headers = {
        "x-api-key": config.ai_api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    payload = {
        "model": config.ai_model,
        "max_tokens": 4096,
        "temperature": 0.3,
        "system": system_prompt,
        "messages": [{"role": "user", "content": user_prompt}],
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=AI_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    return data["content"][0]["text"]


def _fallback_digest(articles: list[Article], note: str = "") -> dict[str, Any]:
    top_stories = []
    for art in articles[:10]:
        top_stories.append(
            {
                "title": art.title,
                "category": art.category,
                "summary": art.summary or "Apri il link per leggere l'articolo completo.",
                "sources": [{"name": art.source_name, "url": art.url}],
            }
        )

    quick_briefs = []
    for art in articles[10:20]:
        quick_briefs.append(
            {
                "title": art.title,
                "category": art.category,
                "summary": art.summary[:160] if art.summary else art.source_name,
                "url": art.url,
            }
        )

    summary_text = (
        f"Ecco le notizie più recenti raccolte dalle tue fonti ({len(articles)} articoli trovati)."
    )
    if note:
        summary_text = f"{summary_text} {note}"

    return {
        "headline": "Rassegna delle ultime 24 ore",
        "executive_summary": summary_text,
        "top_stories": top_stories,
        "research_developments": [],
        "quick_briefs": quick_briefs,
        "ai_used": False,
    }


def summarize_articles(
    articles: list[Article],
    config: Config,
    force_no_ai: bool = False,
) -> dict[str, Any]:
    if not articles:
        return {
            "headline": "Nessuna nuova notizia rilevata",
            "executive_summary": (
                f"Nelle ultime {config.lookback_hours} ore non sono stati trovati "
                "nuovi articoli dalle fonti configurate in links.txt."
            ),
            "top_stories": [],
            "research_developments": [],
            "quick_briefs": [],
            "ai_used": False,
        }

    if force_no_ai or config.ai_provider == "none" or not config.ai_api_key:
        reason = (
            ""
            if (force_no_ai or config.ai_provider == "none")
            else "(AI_API_KEY non configurata: mostrato elenco diretto senza sintesi AI.)"
        )
        return _fallback_digest(articles, note=reason)

    system_prompt, user_prompt = _build_prompt(articles, config)

    try:
        if config.ai_provider == "gemini":
            raw = _call_gemini(system_prompt, user_prompt, config)
        elif config.ai_provider == "openai":
            raw = _call_openai_like(
                "https://api.openai.com/v1", system_prompt, user_prompt, config
            )
        elif config.ai_provider == "anthropic":
            raw = _call_anthropic(system_prompt, user_prompt, config)
        elif config.ai_provider == "openai_compatible":
            if not config.ai_base_url:
                raise ValueError(
                    "AI_BASE_URL è obbligatorio quando AI_PROVIDER=openai_compatible."
                )
            raw = _call_openai_like(
                config.ai_base_url, system_prompt, user_prompt, config
            )
        else:
            raise ValueError(f"AI_PROVIDER non supportato: {config.ai_provider}")

        digest = _extract_json(raw)
        digest.setdefault("headline", "Rassegna delle ultime 24 ore")
        digest.setdefault("executive_summary", "")
        digest.setdefault("top_stories", [])
        digest.setdefault("research_developments", [])
        digest.setdefault("quick_briefs", [])
        digest["ai_used"] = True
        logger.info(
            "Sintesi AI completata (%s / %s): %d top stories, %d ricerca, %d in breve",
            config.ai_provider,
            config.ai_model,
            len(digest["top_stories"]),
            len(digest["research_developments"]),
            len(digest["quick_briefs"]),
        )
        return digest

    except Exception as exc:
        logger.error("Errore durante la sintesi AI (%s): %s", config.ai_provider, exc)
        return _fallback_digest(
            articles,
            note=f"(Sintesi AI non riuscita: {exc}. Mostrato elenco diretto.)",
        )
