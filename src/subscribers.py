"""Iscritti alla rassegna: chi la riceve, a che ora e cosa.

Il file (JSON) è scritto da chi gestisce le iscrizioni; qui si legge soltanto.
Lo stato «già inviato oggi» sta in output/sent.json, scritto solo da questo programma.

[{"login": "chi@tailscale", "emails": ["a@b.it", "a@gmail.com"], "active": true, "hour": "07:30",
  "sections": ["top_stories", "research_developments"],   # vuoto = tutte
  "exclude": ["Hardware", "Asia"],                         # ambiti spenti (vuoto/assente = tutti accesi)
  "days": [0, 2, 4],                                       # giorni della settimana, 0 = lunedì (assente = tutti)
  "resume_on": "2026-12-22"}]                              # in pausa fino a questa data (assente = non in pausa)

Ogni mail contiene solo le notizie delle ultime 24 ore (LOOKBACK_HOURS): i giorni saltati non si recuperano.
"""
from __future__ import annotations

import json
import logging
import os
import re
import stat
import tempfile
from datetime import date, datetime
from pathlib import Path

logger = logging.getLogger("rassegna")

# Ambiti: valori ammessi per «category» (top_stories, quick_briefs) e «topic» (research_developments). Il summarizer obbliga l'AI a sceglierne uno,
# così lo spegnimento di un ambito è esatto. Chi gestisce le iscrizioni (la pagina) deve usare lo stesso elenco. «Altro» raccoglie tutto il resto.
AMBITI_NEWS = ["Italia", "Europa", "USA & Global", "Asia", "Mercato & Industria"]
AMBITI_RICERCA = ["Nuovi Modelli", "Ragionamento", "Robotica", "Scienza & Biotech", "Sicurezza AI", "Hardware"]
SECTIONS = ("top_stories", "research_developments", "open_source_models", "quick_briefs")
DEFAULT_FILE = "/var/tmp/rassegna/subscribers.json"


def subscribers_path() -> Path:
    return Path(os.getenv("SUBSCRIBERS_FILE") or DEFAULT_FILE)


_NO = r"@\s,;<>\"\x00-\x1f\x7f"
EMAIL = re.compile(r"^[^" + _NO + r"]{1,64}@[^" + _NO + r"]{1,255}\.[^" + _NO + r"]{2,}$")  # una sola casella per elemento
ORA = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _leggi_file(path: Path) -> str:
    """Legge un file condiviso senza seguire collegamenti e solo se è un file normale (e, se SUBSCRIBERS_OWNER è impostato, di quell'utente)."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"{path} non è un file normale")
        owner = os.getenv("SUBSCRIBERS_OWNER")
        if owner:
            import pwd
            if st.st_uid != pwd.getpwnam(owner).pw_uid:
                raise ValueError(f"{path} non appartiene a {owner}")
        with os.fdopen(fd, "r", encoding="utf-8") as f:
            fd = -1
            return f.read()
    finally:
        if fd >= 0:
            os.close(fd)


def _normalizza(s: object) -> dict | None:
    """Un record valido e con i tipi giusti, oppure None. Un record sbagliato non deve fermare gli altri."""
    if not isinstance(s, dict):
        return None
    emails = s.get("emails", [s["email"]] if s.get("email") else [])
    if not isinstance(emails, list):
        return None
    emails = [e for e in emails if isinstance(e, str) and EMAIL.match(e)]
    if not emails:
        return None
    days = s.get("days", list(range(7)))
    if not isinstance(days, list) or not days or not all(isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6 for d in days):
        return None
    hour = s.get("hour", "07:00")
    resume = s.get("resume_on")
    if not isinstance(hour, str) or not ORA.match(hour):
        return None
    if resume is not None:
        try:
            date.fromisoformat(resume)
        except (TypeError, ValueError):
            return None
    sections = s.get("sections")
    exclude = s.get("exclude") or []
    if (sections is not None and not (isinstance(sections, list) and all(isinstance(x, str) for x in sections))) or \
            not (isinstance(exclude, list) and all(isinstance(x, str) for x in exclude)):
        return None
    login = s.get("login")
    return {"login": login if isinstance(login, str) else None, "emails": emails, "active": s.get("active") is True, "hour": hour,
            "days": days, "resume_on": resume, "sections": sections, "exclude": exclude}


def load_subscribers(path: Path) -> list[dict]:
    """Iscritti validi. File assente = nessuno. File illeggibile o non una lista: ValueError/OSError (chi chiama NON deve spedire)."""
    if not path.exists() and not path.is_symlink():
        return []
    subs = json.loads(_leggi_file(path))
    if not isinstance(subs, list):
        raise ValueError("il file degli iscritti non è una lista")
    out, viste = [], set()
    for i, raw in enumerate(subs):
        s = _normalizza(raw)
        if s is None:
            logger.warning("Iscritto n. %d non valido: ignorato", i + 1)
        elif key(s) in viste:
            logger.warning("Iscritto duplicato (%s): ignorato", key(s))
        else:
            viste.add(key(s))
            out.append(s)
    return out


def key(sub: dict) -> str:
    """Chiave dello stato «già inviato»: l'account, o il primo indirizzo se manca."""
    return sub.get("login") or sub["emails"][0]


def load_sent(path: Path) -> dict[str, str]:
    """Stato «già inviato oggi». Se esiste ma è illeggibile solleva: meglio non spedire che rimandare a tutti."""
    if not path.exists():
        return {}
    sent = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(sent, dict):
        raise ValueError("sent.json non è un dizionario")
    return sent


def save_sent(path: Path, sent: dict[str, str]) -> None:
    """Scrittura atomica: un arresto a metà non lascia un file a pezzi."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".sent-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(sent, f)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def due(subs: list[dict], sent: dict[str, str], now: datetime) -> list[dict]:
    today, hhmm = now.date().isoformat(), now.strftime("%H:%M")
    return [
        s for s in subs
        if s.get("active")
        and now.weekday() in s.get("days", range(7))
        and today >= (s.get("resume_on") or today)
        and hhmm >= s.get("hour", "07:00")
        and sent.get(key(s)) != today
    ]


def ambito(valore: str | None, ammessi: list[str]) -> str:
    """Riporta una categoria/argomento a uno degli ambiti; ciò che non corrisponde è «Altro» («Asia & Pacifico» conta come «Asia»)."""
    v = (valore or "").strip().lower()
    return next((a for a in ammessi if v.startswith(a.lower())), "Altro")


def filter_digest(digest: dict, sub: dict) -> dict:
    wanted = set(sub.get("sections") or SECTIONS)
    off = {a.lower() for a in sub.get("exclude") or []}
    campi = {"top_stories": ("category", AMBITI_NEWS), "quick_briefs": ("category", AMBITI_NEWS),
             "research_developments": ("topic", AMBITI_RICERCA)}  # i modelli open source non hanno ambito: dipendono solo dalla sezione
    out = dict(digest)
    out["hide_open_source"] = "open_source_models" not in wanted  # niente riquadro «nessun nuovo rilascio» a chi ha spento la sezione
    for sec in SECTIONS:
        items = digest.get(sec) or []
        if sec not in wanted:
            items = []
        elif sec in campi:
            campo, ammessi = campi[sec]
            items = [i for i in items if ambito(i.get(campo), ammessi).lower() not in off]
        out[sec] = items
    return out
