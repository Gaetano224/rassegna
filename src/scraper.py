from __future__ import annotations

import calendar
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlparse

import feedparser
import requests
from bs4 import BeautifulSoup
from dateutil import parser as date_parser

from src.config import SourceLink

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT = 15
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


@dataclass
class Article:
    title: str
    url: str
    summary: str
    source_name: str
    category: str
    published_at: datetime | None = None


@dataclass
class ScrapeResult:
    articles: list[Article]
    failed_sources: list[tuple[str, str]]


def _clean_text(raw: str, max_len: int = 420) -> str:
    if not raw:
        return ""
    if "<" in raw and ">" in raw:
        raw = BeautifulSoup(raw, "lxml").get_text(" ", strip=True)
    cleaned = re.sub(r"\s+", " ", raw).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1].rsplit(" ", 1)[0] + "…"
    return cleaned


def _domain_name(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host or url


def _parse_entry_date(entry: feedparser.FeedParserDict) -> datetime | None:
    for attr in ("published_parsed", "updated_parsed", "created_parsed"):
        ts = entry.get(attr)
        if ts:
            try:
                return datetime.fromtimestamp(calendar.timegm(ts), tz=timezone.utc)
            except (OverflowError, OSError, ValueError):
                pass

    for attr in ("published", "updated", "created"):
        raw = entry.get(attr)
        if raw:
            try:
                dt = date_parser.parse(raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc)
            except (ValueError, TypeError, OverflowError):
                pass
    return None


def _parse_html_date(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = date_parser.parse(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def _is_xml_feed(content_type: str, text: str) -> bool:
    ct = content_type.lower()
    if any(k in ct for k in ("rss", "atom", "xml")):
        return True
    head = text.lstrip()[:300].lower()
    return head.startswith("<?xml") or "<rss" in head or "<feed" in head


def _parse_feed_content(
    text: str,
    source: SourceLink,
    cutoff: datetime,
    max_items: int,
) -> list[Article]:
    parsed = feedparser.parse(text)
    if not parsed.entries:
        return []

    source_name = _clean_text(
        parsed.feed.get("title") or _domain_name(source.url), max_len=80
    )
    articles: list[Article] = []

    for entry in parsed.entries:
        published_at = _parse_entry_date(entry)
        if published_at is not None and published_at < cutoff:
            continue

        title = _clean_text(entry.get("title") or "", max_len=200)
        link = (entry.get("link") or "").strip()
        if not title or not link:
            continue

        summary_raw = (
            entry.get("summary")
            or entry.get("description")
            or (entry.get("content", [{}])[0].get("value", "") if entry.get("content") else "")
        )
        summary = _clean_text(summary_raw, max_len=420)

        articles.append(
            Article(
                title=title,
                url=urljoin(source.url, link),
                summary=summary,
                source_name=source_name,
                category=source.category,
                published_at=published_at,
            )
        )
        if len(articles) >= max_items:
            break

    return articles


def _discover_feed_url(soup: BeautifulSoup, base_url: str) -> str | None:
    for link_tag in soup.find_all("link", rel=True):
        rels = [r.lower() for r in link_tag.get("rel", [])]
        link_type = (link_tag.get("type") or "").lower()
        href = (link_tag.get("href") or "").strip()
        if (
            "alternate" in rels
            and href
            and any(t in link_type for t in ("rss+xml", "atom+xml", "xml"))
        ):
            return urljoin(base_url, href)
    return None


def _scrape_html_page(
    soup: BeautifulSoup,
    source: SourceLink,
    cutoff: datetime,
    max_items: int,
) -> list[Article]:
    title_tag = soup.find("title")
    source_name = _clean_text(
        title_tag.get_text(" ", strip=True) if title_tag else _domain_name(source.url),
        max_len=80,
    )
    # Rimuovi suffissi lunghi nel nome fonte se presenti
    for sep in (" | ", " - ", " — "):
        if sep in source_name:
            source_name = source_name.split(sep)[0].strip()
            break

    articles: list[Article] = []
    seen_urls: set[str] = set()

    # 1. Prova prima con i tag semantici <article>
    for art_tag in soup.find_all("article"):
        heading = art_tag.find(["h1", "h2", "h3", "h4"])
        anchor = heading.find("a", href=True) if heading else art_tag.find("a", href=True)
        if not anchor:
            continue

        href = urljoin(source.url, anchor["href"].strip())
        if not href.startswith(("http://", "https://")) or href in seen_urls:
            continue

        title = _clean_text(
            (heading.get_text(" ", strip=True) if heading else anchor.get_text(" ", strip=True)),
            max_len=200,
        )
        if len(title) < 20:
            continue

        time_tag = art_tag.find("time")
        published_at = _parse_html_date(
            time_tag.get("datetime") if time_tag else None
        )
        if published_at is not None and published_at < cutoff:
            continue

        p_tag = art_tag.find("p")
        summary = _clean_text(p_tag.get_text(" ", strip=True) if p_tag else "", max_len=420)

        seen_urls.add(href)
        articles.append(
            Article(
                title=title,
                url=href,
                summary=summary,
                source_name=source_name,
                category=source.category,
                published_at=published_at,
            )
        )
        if len(articles) >= max_items:
            return articles

    # 2. Fallback: cerca link dentro titoli h1/h2/h3
    if len(articles) < max_items:
        for heading in soup.find_all(["h1", "h2", "h3"]):
            anchor = heading.find("a", href=True)
            if not anchor and heading.parent and heading.parent.name == "a" and heading.parent.get("href"):
                anchor = heading.parent
            if not anchor:
                continue

            href = urljoin(source.url, anchor["href"].strip())
            if not href.startswith(("http://", "https://")) or href in seen_urls:
                continue

            title = _clean_text(heading.get_text(" ", strip=True), max_len=200)
            if len(title) < 25:
                continue

            seen_urls.add(href)
            articles.append(
                Article(
                    title=title,
                    url=href,
                    summary="",
                    source_name=source_name,
                    category=source.category,
                    published_at=None,
                )
            )
            if len(articles) >= max_items:
                break

    return articles


def _fetch_single_source(
    session: requests.Session,
    source: SourceLink,
    cutoff: datetime,
    max_items: int,
) -> list[Article]:
    resp = session.get(source.url, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    resp.encoding = resp.encoding or resp.apparent_encoding or "utf-8"

    content_type = resp.headers.get("Content-Type", "")
    text = resp.text

    if _is_xml_feed(content_type, text):
        return _parse_feed_content(text, source, cutoff, max_items)

    soup = BeautifulSoup(text, "lxml")

    # Auto-discovery di un feed RSS/Atom dalla pagina HTML
    discovered_feed = _discover_feed_url(soup, source.url)
    if discovered_feed and discovered_feed != source.url:
        try:
            feed_resp = session.get(discovered_feed, timeout=REQUEST_TIMEOUT)
            feed_resp.raise_for_status()
            feed_resp.encoding = feed_resp.encoding or feed_resp.apparent_encoding or "utf-8"
            feed_articles = _parse_feed_content(
                feed_resp.text, source, cutoff, max_items
            )
            if feed_articles:
                logger.info(
                    "Feed RSS rilevato automaticamente per %s -> %s (%d articoli)",
                    source.url,
                    discovered_feed,
                    len(feed_articles),
                )
                return feed_articles
        except Exception as exc:
            logger.debug("Auto-discovery RSS fallita per %s: %s", discovered_feed, exc)

    return _scrape_html_page(soup, source, cutoff, max_items)


def scrape_sources(
    sources: list[SourceLink],
    lookback_hours: int = 24,
    max_items_per_source: int = 15,
) -> ScrapeResult:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "it-IT,it;q=0.9,en-US;q=0.8,en;q=0.7",
        }
    )

    all_articles: list[Article] = []
    failed_sources: list[tuple[str, str]] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()

    for source in sources:
        try:
            items = _fetch_single_source(
                session, source, cutoff, max_items_per_source
            )
            added = 0
            for art in items:
                norm_url = art.url.split("#", 1)[0].rstrip("/")
                norm_title = re.sub(r"\W+", "", art.title.lower())
                if norm_url in seen_urls or norm_title in seen_titles:
                    continue
                seen_urls.add(norm_url)
                seen_titles.add(norm_title)
                all_articles.append(art)
                added += 1
            logger.info("Fonte [%s] %s -> %d notizie raccolte", source.category, source.url, added)
        except Exception as exc:
            logger.warning("Impossibile leggere %s: %s", source.url, exc)
            failed_sources.append((source.url, str(exc)))

    # Ordina prima le notizie con data più recente
    all_articles.sort(
        key=lambda a: a.published_at or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )

    return ScrapeResult(articles=all_articles, failed_sources=failed_sources)
