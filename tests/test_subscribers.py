"""Iscritti e invio (--due): validazione dei record, file condiviso, filtri, lock, stato atomico, cache, errori isolati. Tutto offline."""
import fcntl
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src import main as M  # noqa: E402
from src import subscribers as S  # noqa: E402

OGGI = datetime(2026, 12, 14, 8, 0, tzinfo=ZoneInfo("Europe/Rome"))  # lunedì
OK = {"login": "a@x", "emails": ["a@u.it"], "active": True, "hour": "07:00", "days": [0, 1, 2, 3, 4, 5, 6]}


def scrivi(path, subs):
    path.write_text(json.dumps(subs))
    return path


# ---------- lettura del file condiviso ----------

def test_un_record_sbagliato_non_ferma_gli_altri(tmp_path):
    cattivi = [None, 5, {"emails": "a@u.it"}, {**OK, "login": "b", "days": None}, {**OK, "login": "c", "days": [9]}, {**OK, "login": "d", "hour": "25:99"},
               {**OK, "login": "e", "resume_on": "mai"}, {**OK, "login": "f", "emails": [1, ["x"]]}, {**OK, "login": "g", "sections": [{}]}, {**OK, "login": "h", "exclude": [[]]}]
    subs = S.load_subscribers(scrivi(tmp_path / "s.json", cattivi + [OK]))
    assert [s["login"] for s in subs] == ["a@x"]


def test_formato_vecchio_tipi_e_duplicati(tmp_path):
    vecchio = {"login": "v", "email": "v@u.it", "active": True, "hour": "07:00"}
    subs = S.load_subscribers(scrivi(tmp_path / "s.json", [vecchio, OK, {**OK, "emails": ["altro@u.it"]}, {**OK, "login": "z", "active": "false"}]))
    assert [s["login"] for s in subs] == ["v", "a@x", "z"]  # il duplicato di a@x è ignorato
    assert subs[0]["emails"] == ["v@u.it"] and subs[0]["days"] == list(range(7))
    assert subs[2]["active"] is False  # "false" non iscrive nessuno


def test_indirizzi_con_piu_caselle_o_a_capo_si_scartano(tmp_path):
    s = S.load_subscribers(scrivi(tmp_path / "s.json", [{**OK, "emails": ["a@u.it", "x,y@u.it", "a@u.it\nBcc: z@u.it", "b@u.it;c@u.it", "buono@u.it"]}]))
    assert s[0]["emails"] == ["a@u.it", "buono@u.it"]


def test_file_non_fidato_o_rotto_si_rifiuta_senza_spedire(tmp_path):
    assert S.load_subscribers(tmp_path / "manca.json") == []
    vero = scrivi(tmp_path / "vero.json", [OK])
    (tmp_path / "link.json").symlink_to(vero)
    with pytest.raises(OSError):
        S.load_subscribers(tmp_path / "link.json")  # non si segue un collegamento
    with pytest.raises((OSError, ValueError)):
        S.load_subscribers(tmp_path)  # una cartella
    for rotto in ("{", "{}", "null", "5"):
        with pytest.raises(ValueError):
            (tmp_path / "r.json").write_text(rotto)
            S.load_subscribers(tmp_path / "r.json")


def test_stato_illeggibile_solleva_e_la_scrittura_e_atomica(tmp_path):
    f = tmp_path / "sent.json"
    f.write_text("{")
    with pytest.raises(ValueError):
        S.load_sent(f)
    f.write_text("[]")
    with pytest.raises(ValueError):
        S.load_sent(f)
    S.save_sent(f, {"a": "2026-12-14"})
    assert S.load_sent(f) == {"a": "2026-12-14"} and [p.name for p in tmp_path.iterdir()] == ["sent.json"]


# ---------- chi è dovuto e cosa riceve ----------

def test_dovuti_giorni_pausa_ora_e_gia_inviato():
    d = lambda **k: S.due([{**OK, **k}], {}, OGGI)  # noqa: E731
    assert d() and d(days=[0, 2, 4]) and not d(days=[1, 3])
    assert not d(active=False) and not d(hour="08:30")
    assert not d(resume_on="2026-12-16") and d(resume_on="2026-12-14")
    assert not S.due([OK], {"a@x": "2026-12-14"}, OGGI)


DIGEST = {"top_stories": [{"category": "Asia & Pacifico", "title": "a"}, {"category": "Italia", "title": "b"}, {"category": "Politica", "title": "c"}],
          "quick_briefs": [{"category": "USA & Global", "title": "e"}],
          "research_developments": [{"topic": "Robotica", "title": "r1"}, {"topic": "Hardware", "title": "r2"}],
          "open_source_models": [{"name": "m"}], "ai_used": True}


def titoli(d):
    return {k: [i.get("title") or i.get("name") for i in v] for k, v in d.items() if isinstance(v, list)}


def test_filtro_ambiti_sezioni_e_riquadro_open_source():
    assert titoli(S.filter_digest(DIGEST, {}))["top_stories"] == ["a", "b", "c"]  # tutto acceso
    r = titoli(S.filter_digest(DIGEST, {"exclude": ["Asia", "Hardware", "Altro"]}))
    assert r == {"top_stories": ["b"], "quick_briefs": ["e"], "research_developments": ["r1"], "open_source_models": ["m"]}
    solo = S.filter_digest(DIGEST, {"sections": ["research_developments"]})
    assert titoli(solo)["top_stories"] == [] and solo["hide_open_source"] is True
    assert S.filter_digest(DIGEST, {})["hide_open_source"] is False


def test_riquadro_nessun_rilascio_non_compare_se_la_sezione_e_spenta():
    from src.mailer import render_email
    base = {"headline": "H", "executive_summary": "x", "top_stories": [], "research_developments": [], "open_source_models": [], "quick_briefs": [], "ai_used": True}
    assert "open source" in render_email(S.filter_digest(base, {}), 0, 0, [])[2].lower()
    spento = render_email(S.filter_digest(base, {"sections": ["top_stories"]}), 0, 0, [])
    assert "open source" not in spento[2].lower() and "open source" not in spento[1].lower()


# ---------- giro di invio ----------

@pytest.fixture
def giro(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    f = scrivi(tmp_path / "subs.json", [OK, {**OK, "login": "b@x", "emails": ["b@u.it"]}])
    monkeypatch.setenv("SUBSCRIBERS_FILE", str(f))
    (tmp_path / "links.txt").write_text("https://esempio.test/\n")
    cfg = SimpleNamespace(links_file=tmp_path / "links.txt", lookback_hours=24, max_items_per_source=5)
    chiamate = {"invii": [], "scrape": 0, "ai": []}
    articoli = [object()]

    def scrape(sources, ore, massimo):
        chiamate["scrape"] += 1
        return SimpleNamespace(articles=articoli, failed_sources=[])

    def riassunto(articles, config, force_no_ai=False):
        chiamate["ai"].append(force_no_ai)
        return dict(DIGEST)

    monkeypatch.setattr(M, "scrape_sources", scrape)
    monkeypatch.setattr(M, "summarize_articles", riassunto)
    monkeypatch.setattr(M, "send_gmail", lambda c, subj, h, t: chiamate["invii"].append(c["email_to"]) or {})
    monkeypatch.setattr(M, "replace", lambda c, **kw: kw)
    monkeypatch.setattr(M, "datetime", SimpleNamespace(now=lambda tz=None: OGGI))
    return SimpleNamespace(cfg=cfg, ch=chiamate, dir=tmp_path, subs=f, articoli=articoli)


def esegui(g, **kw):
    import logging
    return M.send_due(g.cfg, logging.getLogger("t"), **kw)


def test_invia_una_volta_a_testa_e_riusa_il_digest(giro):
    assert esegui(giro) == 0
    assert giro.ch["invii"] == [["a@u.it"], ["b@u.it"]] and giro.ch["scrape"] == 1
    assert esegui(giro) == 0 and len(giro.ch["invii"]) == 2  # secondo giro: già inviato
    assert json.loads((giro.dir / "output/sent.json").read_text()) == {"a@x": "2026-12-14", "b@x": "2026-12-14"}


def test_un_giro_alla_volta(giro):
    (giro.dir / "output").mkdir()
    with open(giro.dir / "output/.due.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert esegui(giro) == 0
    assert giro.ch["invii"] == []  # l'altro giro è in corso: questo esce senza spedire


def test_un_invio_fallito_non_blocca_gli_altri_e_si_segnala(giro, monkeypatch):
    def invia(c, subj, h, t):
        if c["email_to"] == ["a@u.it"]:
            raise OSError("SMTP giù")
        giro.ch["invii"].append(c["email_to"])
        return {}
    monkeypatch.setattr(M, "send_gmail", invia)
    assert esegui(giro) == 1  # il timer lo vede
    assert giro.ch["invii"] == [["b@u.it"]]
    assert json.loads((giro.dir / "output/sent.json").read_text()) == {"b@x": "2026-12-14"}  # a@x si riprova al giro dopo


def test_una_pausa_salvata_durante_la_preparazione_vale(giro, monkeypatch):
    originale = M.summarize_articles

    def riassunto_lento(articles, config, force_no_ai=False):
        scrivi(giro.subs, [{**OK, "resume_on": "2026-12-20"}, {**OK, "login": "b@x", "emails": ["b@u.it"]}])  # a@x si mette in pausa nel frattempo
        return originale(articles, config, force_no_ai)
    monkeypatch.setattr(M, "summarize_articles", riassunto_lento)
    assert esegui(giro) == 0 and giro.ch["invii"] == [["b@u.it"]]


def test_file_o_stato_illeggibili_non_spediscono_niente(giro):
    giro.subs.write_text("{")
    assert esegui(giro) == 1 and giro.ch["invii"] == []
    scrivi(giro.subs, [OK])
    (giro.dir / "output").mkdir(exist_ok=True)
    (giro.dir / "output/sent.json").write_text("{")
    assert esegui(giro) == 1 and giro.ch["invii"] == []


def test_cache_rotta_si_rigenera_vuota_non_si_salva_e_l_anteprima_non_la_scrive(giro):
    cache = giro.dir / "output/digest-2026-12-14.json"
    (giro.dir / "output").mkdir()
    cache.write_text("{")
    assert esegui(giro, dry_run=True) == 0
    assert cache.read_text() == "{" and not (giro.dir / "output/sent.json").exists()  # anteprima: né cache né «già inviato»
    assert esegui(giro) == 0 and json.loads(cache.read_text())["total_articles"] == 1  # giro vero: cache rigenerata
    cache.unlink(); (giro.dir / "output/sent.json").unlink()
    giro.articoli.clear()  # raccolta fallita: niente articoli
    giro.ch["invii"].clear()
    esegui(giro)
    assert not cache.exists()  # un digest vuoto non resta in cache per tutto il giorno


def test_no_ai_arriva_al_riassunto_e_non_si_mette_in_cache(giro):
    assert esegui(giro, no_ai=True) == 0
    assert giro.ch["ai"] == [True] and not (giro.dir / "output/digest-2026-12-14.json").exists()
