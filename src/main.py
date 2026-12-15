from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import tempfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from src.config import load_config, load_links
from src.mailer import render_email, send_gmail
from src.scraper import scrape_sources
from src.subscribers import due, filter_digest, key, load_sent, load_subscribers, save_sent, subscribers_path
from src.summarizer import summarize_articles


def _digest_del_giorno(config, logger, cache: Path, dry_run: bool, no_ai: bool):
    """Digest di oggi: dalla cache se valida, altrimenti raccolto e riassunto una volta sola. None se non si può produrre."""
    if cache.exists():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if isinstance(data, dict) and {"digest", "total_articles", "total_sources", "failed_sources"} <= set(data):
                return data
        except (OSError, ValueError):
            pass
        logger.warning("Cache %s illeggibile: la rigenero.", cache)
    sources = load_links(config.links_file)
    if not sources:
        logger.error("Nessun link trovato in %s", config.links_file)
        return None
    scraped = scrape_sources(sources, config.lookback_hours, config.max_items_per_source)
    data = {
        "digest": summarize_articles(scraped.articles, config, force_no_ai=no_ai),
        "total_articles": len(scraped.articles),
        "total_sources": len(sources),
        "failed_sources": scraped.failed_sources,
    }
    # In cache solo il digest «vero»: non in anteprima, non senza AI (--no-ai) e non se la raccolta non ha trovato niente (si riprova al giro dopo).
    if not dry_run and not no_ai and scraped.articles:
        cache.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=cache.parent, prefix=".digest-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, cache)
    return data


def send_due(config, logger, dry_run: bool = False, no_ai: bool = False) -> int:
    """Invia agli iscritti dovuti. Un solo giro alla volta (lock): se ne è già in corso uno esce subito. Codice 1 se qualcosa è andato storto."""
    out = Path("output")
    out.mkdir(parents=True, exist_ok=True)
    with open(out / ".due.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            logger.info("Un'altra esecuzione è in corso: esco.")
            return 0
        return _send_due(config, logger, out, dry_run, no_ai)


def _send_due(config, logger, out: Path, dry_run: bool, no_ai: bool) -> int:
    now = datetime.now(ZoneInfo("Europe/Rome"))
    sent_file = out / "sent.json"
    try:
        sent = load_sent(sent_file)
        todo = due(load_subscribers(subscribers_path()), sent, now)
    except (OSError, ValueError) as exc:  # file illeggibile: non si spedisce niente
        logger.error("Impossibile leggere iscritti o stato degli invii: %s", exc)
        return 1
    if not todo:
        return 0

    data = _digest_del_giorno(config, logger, out / f"digest-{now.date().isoformat()}.json", dry_run, no_ai)
    if data is None:
        return 1

    problemi = 0
    for iscritto in todo:
        try:
            # Rilegge: una pausa, una cancellazione o un cambio di indirizzo fatti mentre si preparava il digest valgono subito.
            attuali = {key(s): s for s in load_subscribers(subscribers_path())}
            sub = attuali.get(key(iscritto))
            if sub is None or not due([sub], sent, now):
                continue
            subject, html_body, text_body = render_email(
                digest=filter_digest(data["digest"], sub),
                total_articles=data["total_articles"],
                total_sources=data["total_sources"],
                failed_sources=data["failed_sources"],
            )
            if dry_run:  # prova: anteprima su file, nessuna mail e nessun «già inviato»
                anteprima = out / f"preview-{key(sub)}.html"
                anteprima.write_text(html_body, encoding="utf-8")
                logger.info("Dry-run: anteprima per %s in %s (%s)", ", ".join(sub["emails"]), anteprima, subject)
                continue
            send_gmail(replace(config, email_to=sub["emails"]), subject, html_body, text_body)  # tutti rifiutati = eccezione; rifiuti parziali = avviso nel log
            sent[key(sub)] = now.date().isoformat()
            save_sent(sent_file, sent)
        except Exception as exc:  # un destinatario che fallisce non blocca gli altri
            problemi += 1
            logger.error("Invio a %s non riuscito: %s", key(iscritto), exc)
    return 1 if problemi else 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rassegna stampa quotidiana dalle fonti in links.txt"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Non invia la mail; salva un'anteprima HTML in output/ (con --due, una per iscritto)",
    )
    parser.add_argument(
        "--no-ai",
        action="store_true",
        help="Salta la sintesi AI e genera la rassegna diretta dagli articoli raccolti",
    )
    parser.add_argument(
        "--due",
        action="store_true",
        help="Invia solo agli iscritti la cui ora è passata e che non hanno ancora ricevuto la mail oggi",
    )
    parser.add_argument(
        "--links",
        type=str,
        default=None,
        help="Percorso alternativo al file links.txt",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%H:%M:%S",
    )
    logger = logging.getLogger("rassegna")

    config = load_config(links_file_override=args.links)
    if args.due:
        return send_due(config, logger, dry_run=args.dry_run, no_ai=args.no_ai)
    sources = load_links(config.links_file)
    if not sources:
        logger.error("Nessun link trovato in %s", config.links_file)
        return 1

    logger.info(
        "Avvio rassegna: %d fonti da %s (finestra: ultime %d ore)",
        len(sources),
        config.links_file,
        config.lookback_hours,
    )

    scrape_result = scrape_sources(
        sources=sources,
        lookback_hours=config.lookback_hours,
        max_items_per_source=config.max_items_per_source,
    )
    logger.info(
        "Raccolti %d articoli unici (%d fonti fallite)",
        len(scrape_result.articles),
        len(scrape_result.failed_sources),
    )

    digest = summarize_articles(
        articles=scrape_result.articles,
        config=config,
        force_no_ai=args.no_ai,
    )

    subject, html_body, text_body = render_email(
        digest=digest,
        total_articles=len(scrape_result.articles),
        total_sources=len(sources),
        failed_sources=scrape_result.failed_sources,
    )

    if args.dry_run:
        out_dir = Path("output")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / "preview.html"
        out_file.write_text(html_body, encoding="utf-8")
        logger.info("Modalità dry-run: anteprima salvata in %s", out_file.resolve())
        logger.info("Oggetto email: %s", subject)
        return 0

    send_gmail(config, subject, html_body, text_body)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
