from __future__ import annotations

import html
import logging
import os
import smtplib
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any
from zoneinfo import ZoneInfo

from src.config import Config

logger = logging.getLogger(__name__)

ITALIAN_DAYS = [
    "Lunedì",
    "Martedì",
    "Mercoledì",
    "Giovedì",
    "Venerdì",
    "Sabato",
    "Domenica",
]
ITALIAN_MONTHS = [
    "",
    "Gennaio",
    "Febbraio",
    "Marzo",
    "Aprile",
    "Maggio",
    "Giugno",
    "Luglio",
    "Agosto",
    "Settembre",
    "Ottobre",
    "Novembre",
    "Dicembre",
]


def _format_italian_date(dt: datetime) -> str:
    day_name = ITALIAN_DAYS[dt.weekday()]
    month_name = ITALIAN_MONTHS[dt.month]
    return f"{day_name} {dt.day} {month_name} {dt.year}"


SUBJECT_MAX = 78  # oltre, i client di posta troncano l'oggetto


def _fit_subject(prefix: str, headline: str) -> str:
    """Oggetto entro SUBJECT_MAX caratteri: il titolo si accorcia a fine parola con «…», mai a metà."""
    headline = " ".join(headline.split())
    room = SUBJECT_MAX - len(prefix)
    if len(headline) <= room:
        return prefix + headline
    cut = headline[: max(room - 1, 0)].rsplit(" ", 1)[0].rstrip(" ,;:.-–—")
    return prefix + cut + "…"


def render_email(
    digest: dict[str, Any],
    total_articles: int,
    total_sources: int,
    failed_sources: list[tuple[str, str]],
) -> tuple[str, str, str]:
    try:
        now = datetime.now(ZoneInfo("Europe/Rome"))
    except Exception:
        now = datetime.now()

    date_label = _format_italian_date(now)
    headline = digest.get("headline") or "Rassegna delle ultime 24 ore"
    executive_summary = digest.get("executive_summary") or ""
    top_stories = digest.get("top_stories") or []
    research_developments = digest.get("research_developments") or []
    open_source_models = digest.get("open_source_models") or []
    quick_briefs = digest.get("quick_briefs") or []
    ai_used = bool(digest.get("ai_used", True))

    # Link per modificare o cancellare l'iscrizione (opzionale: solo se DIGEST_MANAGE_URL è impostato).
    manage_url = (os.getenv("DIGEST_MANAGE_URL") or "").strip()
    manage_html = (
        f'<p style="margin:8px 0 0 0;">Per cambiare orario, ambiti o cancellare l\'iscrizione: '
        f'<a href="{html.escape(manage_url, quote=True)}" style="color:#2563eb;">{html.escape(manage_url)}</a> '
        f'(raggiungibile solo dalla rete Tailscale).</p>'
        if manage_url
        else ""
    )

    subject = _fit_subject(f"Rassegna Stampa · {date_label} — ", headline)

    # --- HTML ---
    top_stories_html: list[str] = []
    for story in top_stories:
        cat = html.escape(str(story.get("category") or "Generale"))
        title = html.escape(str(story.get("title") or ""))
        summary = html.escape(str(story.get("summary") or ""))

        sources_links = []
        for src in story.get("sources") or []:
            src_name = html.escape(str(src.get("name") or "Fonte"))
            src_url = html.escape(str(src.get("url") or "#"), quote=True)
            sources_links.append(
                f'<a href="{src_url}" style="color:#2563eb;text-decoration:none;font-weight:500;">{src_name} ↗</a>'
            )
        sources_row = (
            f'<div style="margin-top:8px;font-size:12px;color:#64748b;">Fonti: {" · ".join(sources_links)}</div>'
            if sources_links
            else ""
        )

        top_stories_html.append(
            f"""
            <div style="padding:18px 0;border-bottom:1px solid #e2e8f0;">
              <span style="display:inline-block;background:#eff6ff;color:#1d4ed8;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.5px;padding:3px 9px;border-radius:999px;margin-bottom:8px;">{cat}</span>
              <h2 style="margin:4px 0 8px 0;font-size:18px;line-height:1.35;color:#0f172a;">{title}</h2>
              <p style="margin:0;font-size:15px;line-height:1.6;color:#334155;">{summary}</p>
              {sources_row}
            </div>
            """
        )

    research_cards_html: list[str] = []
    for item in research_developments:
        topic = html.escape(str(item.get("topic") or "Ricerca"))
        title = html.escape(str(item.get("title") or ""))
        summary = html.escape(str(item.get("summary") or ""))
        why_it_matters = html.escape(str(item.get("why_it_matters") or ""))

        sources_links = []
        for src in item.get("sources") or []:
            src_name = html.escape(str(src.get("name") or "Fonte"))
            src_url = html.escape(str(src.get("url") or "#"), quote=True)
            sources_links.append(
                f'<a href="{src_url}" style="color:#4f46e5;text-decoration:none;font-weight:500;">{src_name} ↗</a>'
            )
        sources_row = (
            f'<div style="margin-top:8px;font-size:12px;color:#64748b;">Fonti: {" · ".join(sources_links)}</div>'
            if sources_links
            else ""
        )
        impact_row = (
            f'<p style="margin:8px 0 0 0;font-size:13px;line-height:1.5;color:#3730a3;background:#eef2ff;padding:8px 12px;border-radius:6px;"><strong>Perché conta:</strong> {why_it_matters}</p>'
            if why_it_matters
            else ""
        )

        research_cards_html.append(
            f"""
            <div style="background:#ffffff;border:1px solid #e0e7ff;border-radius:8px;padding:16px;margin-bottom:12px;">
              <span style="display:inline-block;background:#eef2ff;color:#4338ca;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.5px;padding:3px 9px;border-radius:999px;margin-bottom:8px;">{topic}</span>
              <h3 style="margin:2px 0 8px 0;font-size:16px;line-height:1.35;color:#1e1b4b;">{title}</h3>
              <p style="margin:0;font-size:14px;line-height:1.6;color:#334155;">{summary}</p>
              {impact_row}
              {sources_row}
            </div>
            """
        )

    research_section = (
        f"""
        <div style="margin-top:28px;background:#f5f3ff;border:1px solid #ddd6fe;border-radius:10px;padding:20px;">
          <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.8px;color:#4f46e5;margin-bottom:4px;">Focus Scientifico &amp; Tecnico</div>
          <h2 style="margin:0 0 14px 0;font-size:19px;color:#1e1b4b;">Nuovi Sviluppi di Ricerca</h2>
          {"".join(research_cards_html)}
        </div>
        """
        if research_cards_html
        else ""
    )

    oss_cards_html: list[str] = []
    for model in open_source_models:
        org = html.escape(str(model.get("organization") or "Open Source"))
        name = html.escape(str(model.get("name") or ""))
        details = html.escape(str(model.get("details") or ""))
        summary = html.escape(str(model.get("summary") or ""))

        sources_links = []
        for src in model.get("sources") or []:
            src_name = html.escape(str(src.get("name") or "Fonte"))
            src_url = html.escape(str(src.get("url") or "#"), quote=True)
            sources_links.append(
                f'<a href="{src_url}" style="color:#059669;text-decoration:none;font-weight:500;">{src_name} ↗</a>'
            )
        sources_row = (
            f'<div style="margin-top:8px;font-size:12px;color:#64748b;">Fonti: {" · ".join(sources_links)}</div>'
            if sources_links
            else ""
        )
        details_row = (
            f'<p style="margin:6px 0 8px 0;font-size:12px;line-height:1.45;color:#065f46;background:#ecfdf5;padding:6px 10px;border-radius:6px;"><strong>Specifiche:</strong> {details}</p>'
            if details
            else ""
        )

        oss_cards_html.append(
            f"""
            <div style="background:#ffffff;border:1px solid #a7f3d0;border-radius:8px;padding:16px;margin-bottom:12px;">
              <span style="display:inline-block;background:#d1fae5;color:#065f46;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.5px;padding:3px 9px;border-radius:999px;margin-bottom:8px;">{org}</span>
              <h3 style="margin:2px 0 6px 0;font-size:16px;line-height:1.35;color:#064e3b;">{name}</h3>
              {details_row}
              <p style="margin:0;font-size:14px;line-height:1.6;color:#334155;">{summary}</p>
              {sources_row}
            </div>
            """
        )

    if oss_cards_html:
        open_source_section = f"""
        <div style="margin-top:28px;background:#ecfdf5;border:1px solid #a7f3d0;border-radius:10px;padding:20px;">
          <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.8px;color:#059669;margin-bottom:4px;">Open Weights &amp; AI Locale</div>
          <h2 style="margin:0 0 14px 0;font-size:19px;color:#064e3b;">Nuovi Modelli Open Source</h2>
          {"".join(oss_cards_html)}
        </div>
        """
    elif ai_used and not digest.get("hide_open_source"):
        open_source_section = """
        <div style="margin-top:28px;background:#ecfdf5;border:1px solid #a7f3d0;border-radius:10px;padding:18px 20px;">
          <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.8px;color:#059669;margin-bottom:4px;">Open Weights &amp; AI Locale</div>
          <h2 style="margin:0 0 8px 0;font-size:19px;color:#064e3b;">Nuovi Modelli Open Source</h2>
          <p style="margin:0;font-size:14px;line-height:1.5;color:#047857;">Nessun nuovo rilascio di modelli open source rilevato nelle fonti delle ultime 24 ore.</p>
        </div>
        """
    else:
        open_source_section = ""

    quick_briefs_html: list[str] = []
    for brief in quick_briefs:
        cat = html.escape(str(brief.get("category") or "Altro"))
        title = html.escape(str(brief.get("title") or ""))
        summary = html.escape(str(brief.get("summary") or ""))
        url = html.escape(str(brief.get("url") or "#"), quote=True)
        quick_briefs_html.append(
            f"""
            <li style="margin-bottom:12px;font-size:14px;line-height:1.5;color:#334155;">
              <span style="color:#64748b;font-weight:600;">[{cat}]</span>
              <a href="{url}" style="color:#0f172a;font-weight:600;text-decoration:none;">{title}</a>
              {f" — {summary}" if summary else ""}
              <a href="{url}" style="color:#2563eb;text-decoration:none;font-size:12px;"> ↗</a>
            </li>
            """
        )

    briefs_section = (
        f"""
        <div style="margin-top:26px;">
          <h3 style="margin:0 0 12px 0;font-size:15px;text-transform:uppercase;letter-spacing:0.6px;color:#475569;">In Breve</h3>
          <ul style="margin:0;padding-left:18px;">
            {"".join(quick_briefs_html)}
          </ul>
        </div>
        """
        if quick_briefs_html
        else ""
    )

    failed_note = ""
    if failed_sources:
        failed_items = ", ".join(html.escape(url) for url, _ in failed_sources[:5])
        failed_note = f'<p style="margin:6px 0 0 0;color:#b45309;">Fonti non raggiungibili oggi: {failed_items}</p>'

    html_body = f"""<!DOCTYPE html>
<html lang="it">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background-color:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#0f172a;">
  <div style="max-width:680px;margin:24px auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;overflow:hidden;">
    <div style="background:#0f172a;color:#ffffff;padding:28px 32px;">
      <div style="font-size:12px;text-transform:uppercase;letter-spacing:1.2px;color:#94a3b8;margin-bottom:6px;">Rassegna Stampa · {html.escape(date_label)}</div>
      <h1 style="margin:0;font-size:24px;line-height:1.3;font-weight:700;">{html.escape(headline)}</h1>
    </div>

    <div style="padding:24px 32px;">
      <div style="background:#f1f5f9;border-left:4px solid #2563eb;padding:14px 18px;border-radius:0 8px 8px 0;margin-bottom:18px;">
        <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.6px;color:#475569;margin-bottom:4px;">Il punto delle ultime 24 ore</div>
        <p style="margin:0;font-size:15px;line-height:1.6;color:#1e293b;">{html.escape(executive_summary)}</p>
      </div>

      {"".join(top_stories_html)}
      {research_section}
      {open_source_section}
      {briefs_section}
    </div>

    <div style="background:#f8fafc;border-top:1px solid #e2e8f0;padding:16px 32px;font-size:12px;color:#64748b;">
      <p style="margin:0;">Analizzati <strong>{total_articles}</strong> articoli da <strong>{total_sources}</strong> fonti configurate in <code>links.txt</code>.</p>
      {failed_note}
      {manage_html}
    </div>
  </div>
</body>
</html>
"""

    # --- Plain text fallback ---
    text_lines = [
        f"RASSEGNA STAMPA - {date_label}",
        headline,
        "=" * 60,
        "",
        executive_summary,
        "",
        "NOTIZIE PRINCIPALI",
        "-" * 40,
    ]
    for story in top_stories:
        text_lines.append(f"[{story.get('category', 'Generale')}] {story.get('title', '')}")
        text_lines.append(story.get("summary", ""))
        for src in story.get("sources") or []:
            text_lines.append(f"  - {src.get('name', 'Fonte')}: {src.get('url', '')}")
        text_lines.append("")

    if research_developments:
        text_lines.append("NUOVI SVILUPPI DI RICERCA")
        text_lines.append("-" * 40)
        for item in research_developments:
            text_lines.append(f"[{item.get('topic', 'Ricerca')}] {item.get('title', '')}")
            text_lines.append(item.get("summary", ""))
            if item.get("why_it_matters"):
                text_lines.append(f"  Perché conta: {item.get('why_it_matters')}")
            for src in item.get("sources") or []:
                text_lines.append(f"  - {src.get('name', 'Fonte')}: {src.get('url', '')}")
            text_lines.append("")

    if open_source_models or (ai_used and not digest.get("hide_open_source")):
        text_lines.append("NUOVI MODELLI OPEN SOURCE")
        text_lines.append("-" * 40)
        if open_source_models:
            for model in open_source_models:
                text_lines.append(
                    f"[{model.get('organization', 'Open Source')}] {model.get('name', '')}"
                )
                if model.get("details"):
                    text_lines.append(f"  Specifiche: {model.get('details')}")
                text_lines.append(model.get("summary", ""))
                for src in model.get("sources") or []:
                    text_lines.append(f"  - {src.get('name', 'Fonte')}: {src.get('url', '')}")
                text_lines.append("")
        else:
            text_lines.append(
                "Nessun nuovo rilascio di modelli open source rilevato nelle fonti delle ultime 24 ore."
            )
            text_lines.append("")

    if quick_briefs:
        text_lines.append("IN BREVE")
        text_lines.append("-" * 40)
        for brief in quick_briefs:
            text_lines.append(
                f"* [{brief.get('category', 'Altro')}] {brief.get('title', '')} - "
                f"{brief.get('summary', '')} ({brief.get('url', '')})"
            )

    if manage_url:
        text_lines += ["", f"Per cambiare orario, ambiti o cancellare l'iscrizione (solo da rete Tailscale): {manage_url}"]
    text_body = "\n".join(text_lines)
    return subject, html_body, text_body


def send_gmail(
    config: Config,
    subject: str,
    html_body: str,
    text_body: str,
) -> dict[str, tuple[int, bytes]]:
    """Invia la mail. Restituisce i destinatari rifiutati dal server ({} se nessuno): se li rifiuta TUTTI, smtplib solleva un'eccezione."""
    if not config.gmail_user or not config.gmail_app_password:
        raise ValueError(
            "GMAIL_USER e GMAIL_APP_PASSWORD sono obbligatori per inviare la mail."
        )
    if not config.email_to:
        raise ValueError("EMAIL_TO non configurato: specifica almeno un destinatario.")

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = f"Rassegna Stampa <{config.gmail_user}>"
    msg["To"] = ", ".join(config.email_to)

    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    # Rimuove eventuali spazi dalla App Password di Google (es. "abcd efgh ...")
    app_password = config.gmail_app_password.replace(" ", "")

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as server:
        server.login(config.gmail_user, app_password)
        refused = server.sendmail(config.gmail_user, config.email_to, msg.as_string())

    if refused:
        logger.warning("Destinatari rifiutati dal server: %s", ", ".join(refused))
    logger.info("Email inviata a: %s", ", ".join(a for a in config.email_to if a not in refused))
    return refused
