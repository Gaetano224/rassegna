from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from typing import Any

import requests

from src.subscribers import AMBITI_NEWS, AMBITI_RICERCA
from src.config import Config
from src.scraper import Article

logger = logging.getLogger(__name__)

MAX_ARTICLES_IN_PROMPT = 80
AI_TIMEOUT = 90

DIGEST_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "executive_summary": {"type": "string"},
        "top_stories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "category": {"type": "string"},
                    "summary": {"type": "string"},
                    "sources": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "url": {"type": "string"},
                            },
                            "required": ["name", "url"],
                        },
                    },
                },
                "required": ["title", "category", "summary", "sources"],
            },
        },
        "research_developments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "topic": {"type": "string"},
                    "summary": {"type": "string"},
                    "why_it_matters": {"type": "string"},
                    "sources": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "url": {"type": "string"},
                            },
                            "required": ["name", "url"],
                        },
                    },
                },
                "required": [
                    "title",
                    "topic",
                    "summary",
                    "why_it_matters",
                    "sources",
                ],
            },
        },
        "open_source_models": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "organization": {"type": "string"},
                    "details": {"type": "string"},
                    "summary": {"type": "string"},
                    "sources": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "url": {"type": "string"},
                            },
                            "required": ["name", "url"],
                        },
                    },
                },
                "required": [
                    "name",
                    "organization",
                    "details",
                    "summary",
                    "sources",
                ],
            },
        },
        "quick_briefs": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "category": {"type": "string"},
                    "summary": {"type": "string"},
                    "url": {"type": "string"},
                },
                "required": ["title", "category", "summary", "url"],
            },
        },
    },
    "required": [
        "headline",
        "executive_summary",
        "top_stories",
        "research_developments",
        "open_source_models",
        "quick_briefs",
    ],
}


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
        "ai nuovi sviluppi di ricerca scientifica e tecnologica e ai nuovi modelli open source / open weights.\n"
        "Regole fondamentali:\n"
        "1. Non inventare mai notizie, dati, specifiche tecniche o URL: usa solo fatti e URL presenti negli articoli forniti.\n"
        "2. Se più fonti parlano dello stesso evento, uniscile in un'unica notizia citando tutte le fonti pertinenti.\n"
        "3. Scrivi tutto in italiano chiaro, asciutto, oggettivo e informativo.\n"
        "4. Non ripetere la stessa notizia tra 'top_stories', 'research_developments' e 'open_source_models': "
        "metti i rilasci di nuovi modelli AI open source / open weights (LLM, visione, audio, video, coding, OCR, embedding, "
        "checkpoint pubblici su Hugging Face, GitHub o Ollama) nella sezione dedicata 'open_source_models'; "
        "metti paper, benchmark, architetture, robotica, scoperte scientifiche e modelli proprietari nella sezione 'research_developments'.\n"
        "5. Per i campi 'category' e 'topic' usa ESCLUSIVAMENTE uno dei valori elencati nello schema (copiato identico); se nessuno si adatta usa 'Altro'.\n"
        "6. Rispondi ESCLUSIVAMENTE con un oggetto JSON valido (senza testo prima o dopo)."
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
        f'      "category": "UNA sola tra: {", ".join(AMBITI_NEWS)}, Altro",\n'
        '      "summary": "Riassunto in italiano di 2-4 frasi con i fatti chiave e perché è rilevante.",\n'
        '      "sources": [{"name": "Nome fonte", "url": "https://..."}]\n'
        "    }\n"
        "  ],\n"
        '  "research_developments": [\n'
        "    {\n"
        '      "title": "Titolo in italiano del nuovo sviluppo di ricerca",\n'
        f'      "topic": "UNO solo tra: {", ".join(AMBITI_RICERCA)}, Altro",\n'
        '      "summary": "Spiegazione chiara in italiano di 2-4 frasi su cosa è stato scoperto, rilasciato o dimostrato.",\n'
        '      "why_it_matters": "Una frase concisa sul perché questo avanzamento è significativo per il settore.",\n'
        '      "sources": [{"name": "Nome fonte", "url": "https://..."}]\n'
        "    }\n"
        "  ],\n"
        '  "open_source_models": [\n'
        "    {\n"
        '      "name": "Nome del modello open source / open weights rilasciato",\n'
        '      "organization": "Azienda, laboratorio o community che lo ha rilasciato",\n'
        '      "details": "Dettagli chiave SOLO se presenti nelle fonti (es. parametri, licenza, modalità/tipo: LLM, Vision, Coding, Audio, ecc.; stringa vuota se non specificati)",\n'
        '      "summary": "Descrizione chiara in italiano di 2-3 frasi sulle capacità, novità e casi d\'uso del modello.",\n'
        '      "sources": [{"name": "Nome fonte", "url": "https://..."}]\n'
        "    }\n"
        "  ],\n"
        '  "quick_briefs": [\n'
        "    {\n"
        '      "title": "Notizia secondaria in italiano ma utile da sapere",\n'
        f'      "category": "UNA sola tra: {", ".join(AMBITI_NEWS)}, Altro",\n'
        '      "summary": "Una frase breve in italiano.",\n'
        '      "url": "https://..."\n'
        "    }\n"
        "  ]\n"
        "}\n\n"
        "Linee guida sulle quantità:\n"
        "- 'top_stories': tra 4 e 7 notizie principali (business, policy, geopolitica tech, grandi annunci di mercato).\n"
        "- 'research_developments': tra 3 e 6 sviluppi di ricerca (nuovi modelli proprietari, paper, benchmark, agenti, robotica, AI per la scienza). Se oggi ci sono meno notizie di ricerca, includi solo quelle reali senza inventare.\n"
        "- 'open_source_models': tutti i nuovi rilasci rilevanti di modelli open source / open weights (fino a 6) presenti negli articoli raccolti. Se nelle fonti di oggi non c'è nessun nuovo modello open source, restituisci una lista vuota [] senza inventare nulla.\n"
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
            timeout=config.ai_timeout,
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
    headers = {"Content-Type": "application/json"}
    if config.ai_api_key:
        headers["Authorization"] = f"Bearer {config.ai_api_key}"
    payload: dict[str, Any] = {
        "model": config.ai_model,
        "temperature": 0.3,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "response_format": {"type": "json_object"},
    }
    resp = requests.post(
        url, headers=headers, json=payload, timeout=config.ai_timeout
    )
    if resp.status_code == 400 and "response_format" in resp.text:
        # Alcuni provider OpenAI-compatible non supportano response_format
        payload.pop("response_format", None)
        resp = requests.post(
            url, headers=headers, json=payload, timeout=config.ai_timeout
        )
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"]


def _normalize_ollama_base_url(base_url: str) -> str:
    clean = (base_url or "http://127.0.0.1:11434").strip().rstrip("/")
    for suffix in ("/api/chat", "/api/generate", "/api", "/v1"):
        if clean.endswith(suffix):
            clean = clean[: -len(suffix)].rstrip("/")
            break
    return clean or "http://127.0.0.1:11434"


def _post_ollama_chat(
    url: str,
    base_url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    config: Config,
) -> dict[str, Any]:
    try:
        resp = requests.post(
            url, headers=headers, json=payload, timeout=config.ai_timeout
        )
    except requests.ConnectionError as exc:
        raise RuntimeError(
            f"Impossibile contattare Ollama su {base_url}. "
            "Verifica che il servizio Ollama sia attivo."
        ) from exc

    if resp.status_code == 400:
        err_lower = resp.text.lower()
        retried = False
        if "think" in payload and "think" in err_lower:
            logger.warning(
                "Il modello %s non supporta il parametro 'think', riprovo senza.",
                config.ai_model,
            )
            payload.pop("think", None)
            retried = True
        if isinstance(payload.get("format"), dict) and "format" in err_lower:
            logger.warning(
                "Schema JSON non supportato da Ollama, riprovo con format='json'."
            )
            payload["format"] = "json"
            retried = True
        if retried:
            resp = requests.post(
                url, headers=headers, json=payload, timeout=config.ai_timeout
            )

    if resp.status_code == 404:
        raise RuntimeError(
            f"Modello Ollama '{config.ai_model}' non trovato su {base_url}. "
            f"Scaricalo con: ollama pull {config.ai_model}"
        )
    if not resp.ok:
        raise RuntimeError(f"Ollama HTTP {resp.status_code}: {resp.text[:300]}")

    return resp.json()


def _is_valid_json_text(raw_text: str) -> bool:
    if not raw_text.strip():
        return False
    try:
        _extract_json(raw_text)
        return True
    except Exception:
        return False


def _call_ollama(system_prompt: str, user_prompt: str, config: Config) -> str:
    base_url = _normalize_ollama_base_url(config.ai_base_url)
    url = f"{base_url}/api/chat"
    headers = {"Content-Type": "application/json"}
    if config.ai_api_key:
        headers["Authorization"] = f"Bearer {config.ai_api_key}"

    options: dict[str, Any] = {
        "temperature": 0.3,
        "num_ctx": config.ollama_num_ctx,
    }
    if config.ollama_num_predict > 0:
        options["num_predict"] = config.ollama_num_predict

    payload: dict[str, Any] = {
        "model": config.ai_model,
        "stream": False,
        "format": DIGEST_JSON_SCHEMA,
        "options": options,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if config.ollama_think is not None:
        payload["think"] = config.ollama_think
    if config.ollama_keep_alive:
        payload["keep_alive"] = config.ollama_keep_alive

    logger.info(
        "Invio richiesta a Ollama (%s, modello=%s, num_ctx=%d, num_predict=%d, think=%s)...",
        base_url,
        config.ai_model,
        config.ollama_num_ctx,
        config.ollama_num_predict,
        "default" if config.ollama_think is None else config.ollama_think,
    )

    data = _post_ollama_chat(url, base_url, headers, payload, config)
    content = (data.get("message") or {}).get("content") or ""
    done_reason = data.get("done_reason") or ""

    # Se il ragionamento (thinking) ha esaurito il budget lasciando content vuoto o JSON troncato,
    # riprova una volta disabilitando il thinking così il modello scrive subito il JSON completo.
    needs_no_think_retry = (
        not content.strip()
        or (done_reason == "length" and not _is_valid_json_text(content))
    )
    if needs_no_think_retry and payload.get("think") is not False:
        logger.warning(
            "Risposta Ollama %s (done_reason=%s, eval=%d tok): riprovo con think=False...",
            "vuota" if not content.strip() else "troncata",
            done_reason or "n/d",
            data.get("eval_count") or 0,
        )
        retry_payload = {**payload, "think": False}
        data = _post_ollama_chat(url, base_url, headers, retry_payload, config)
        content = (data.get("message") or {}).get("content") or ""

    if not content.strip():
        raise RuntimeError(f"Risposta Ollama vuota: {str(data)[:300]}")

    total_sec = (data.get("total_duration") or 0) / 1e9
    prompt_tokens = data.get("prompt_eval_count") or 0
    eval_tokens = data.get("eval_count") or 0
    if total_sec > 0:
        logger.info(
            "Risposta Ollama ricevuta in %.1fs (prompt=%d tok, output=%d tok)",
            total_sec,
            prompt_tokens,
            eval_tokens,
        )

    return content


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
    resp = requests.post(
        url, headers=headers, json=payload, timeout=config.ai_timeout
    )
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
        "open_source_models": [],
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
            "open_source_models": [],
            "quick_briefs": [],
            "ai_used": False,
        }

    requires_api_key = config.ai_provider not in ("none", "ollama")
    if force_no_ai or config.ai_provider == "none" or (requires_api_key and not config.ai_api_key):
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
        elif config.ai_provider == "ollama":
            raw = _call_ollama(system_prompt, user_prompt, config)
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
        digest.setdefault("open_source_models", [])
        digest.setdefault("quick_briefs", [])
        digest["ai_used"] = True
        logger.info(
            "Sintesi AI completata (%s / %s): %d top stories, %d ricerca, %d modelli open source, %d in breve",
            config.ai_provider,
            config.ai_model,
            len(digest["top_stories"]),
            len(digest["research_developments"]),
            len(digest["open_source_models"]),
            len(digest["quick_briefs"]),
        )
        return digest

    except Exception as exc:
        logger.error("Errore durante la sintesi AI (%s): %s", config.ai_provider, exc)
        return _fallback_digest(
            articles,
            note=f"(Sintesi AI non riuscita: {exc}. Mostrato elenco diretto.)",
        )
