from __future__ import annotations

import argparse
import logging
from pathlib import Path

from src.config import load_config, load_links
from src.mailer import render_email, send_gmail
from src.scraper import scrape_sources
from src.summarizer import summarize_articles


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rassegna stampa quotidiana dalle fonti in links.txt"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Non invia la mail; salva un'anteprima HTML in output/preview.html",
    )
    parser.add_argument(
        "--no-ai",
        action="store_true",
        help="Salta la sintesi AI e genera la rassegna diretta dagli articoli raccolti",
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
