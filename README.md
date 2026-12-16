# Rassegna Stampa Quotidiana

Sistema automatico che ogni mattina raccoglie le notizie delle **ultime 24 ore** dai link che inserisci in [`links.txt`](links.txt), le filtra e riassume tramite AI (a tua scelta) e ti invia un'email HTML pulita tramite **Gmail** usando **GitHub Actions** (gratuito, funziona anche a PC spento).

---

## Struttura del progetto

- [`links.txt`](links.txt) — **Il file con i tuoi link** (un URL per riga, opzionalmente divisi in `[Categorie]`).
- [`src/scraper.py`](src/scraper.py) — Scarica le fonti: supporta feed RSS/Atom, rileva automaticamente i feed RSS dalle normali pagine web e, se non ci sono, fa scraping dell'HTML filtrando le ultime 24 ore.
- [`src/summarizer.py`](src/summarizer.py) — Seleziona e riassume gli eventi più rilevanti usando il provider AI che preferisci (`ollama` in locale, `gemini`, `openai`, `anthropic`, `openai_compatible` come Groq/OpenRouter/DeepSeek, oppure `none` senza AI).
- [`src/mailer.py`](src/mailer.py) — Compone l'email HTML + testo semplice e la invia tramite Gmail SMTP.
- [`.github/workflows/daily_digest.yml`](.github/workflows/daily_digest.yml) — Pianificazione automatica ogni mattina su GitHub Actions + avvio manuale.

---

## Configurazione passo-passo (5 minuti)

### 1. Inserisci i tuoi link in `links.txt`
Apri [`links.txt`](links.txt) e incolla i siti o i feed RSS che vuoi monitorare, uno per riga:

```txt
[Mondo]
https://feeds.bbci.co.uk/news/world/rss.xml
https://www.reuters.com/world/

[Italia]
https://www.ansa.it/sito/ansait_rss.xml
https://www.ilpost.it/feed/
```

Puoi aggiungere o rimuovere link in qualsiasi momento (anche modificando `links.txt` direttamente dal sito web di GitHub).

### 2. Crea una Password per le app di Gmail
1. Vai su [myaccount.google.com/security](https://myaccount.google.com/security) e verifica che la **Verifica in due passaggi** sia attiva.
2. Vai su [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords).
3. Inserisci un nome (es. `Rassegna Stampa`) e clicca **Crea**.
4. Copia la password di 16 caratteri generata (ti servirà come `GMAIL_APP_PASSWORD`).

### 3. Ottieni una chiave API AI (qualsiasi provider)
Scegli il servizio che preferisci:
- **Google Gemini (consigliato, piano gratuito)**: crea una chiave su [aistudio.google.com/apikey](https://aistudio.google.com/apikey).
- **OpenAI**: [platform.openai.com/api-keys](https://platform.openai.com/api-keys)
- **Anthropic (Claude)**: [console.anthropic.com](https://console.anthropic.com/)
- **Groq / OpenRouter / DeepSeek** (compatibili OpenAI): imposta `AI_PROVIDER=openai_compatible` e `AI_BASE_URL` (es. `https://api.groq.com/openai/v1`).
- **Senza AI**: imposta `AI_PROVIDER=none` (riceverai comunque l'email con i titoli e i link delle ultime 24 ore).

### 4. Carica su GitHub e imposta i Secrets
1. Crea un nuovo repository su GitHub (anche **privato**) e fai push di questa cartella:
   ```bash
   git init
   git add .
   git commit -m "Prima versione rassegna stampa"
   git branch -M main
   git remote add origin https://github.com/TUO-UTENTE/rassegna.git
   git push -u origin main
   ```
2. Su GitHub, vai in **Settings → Secrets and variables → Actions → Secrets** e aggiungi questi 4 **Repository secrets**:
   - `GMAIL_USER` → il tuo indirizzo Gmail (es. `nome@gmail.com`)
   - `GMAIL_APP_PASSWORD` → la password di 16 caratteri creata al punto 2
   - `EMAIL_TO` → email destinatario (anche la stessa di `GMAIL_USER`, o più indirizzi separati da virgola)
   - `AI_API_KEY` → la chiave API del punto 3
3. *(Opzionale)* Se usi un provider diverso da Gemini, vai nella tab **Variables** (accanto a Secrets) e imposta:
   - `AI_PROVIDER` (`gemini`, `openai`, `anthropic`, `openai_compatible`, `none`)
   - `AI_MODEL` (es. `gpt-4o-mini`, `claude-3-5-haiku-latest`, `llama-3.3-70b-versatile`)
   - `AI_BASE_URL` (solo per `openai_compatible`)

### 5. Fai subito un test manuale
1. Su GitHub, apri la tab **Actions**.
2. Clicca su **Rassegna Stampa Mattutina** a sinistra.
3. Clicca **Run workflow → Run workflow**.
4. In circa 20–30 secondi riceverai la prima email!

---

## Cambiare l'orario di invio
Modifica la riga `cron` in [`.github/workflows/daily_digest.yml`](.github/workflows/daily_digest.yml):
- `"0 6 * * *"` → 07:00 ora solare / 08:00 ora legale (Italia)
- `"30 5 * * *"` → 06:30 ora solare / 07:30 ora legale
- `"0 7 * * *"` → 08:00 ora solare / 09:00 ora legale

---

## Esecuzione in locale con Ollama (es. `gemma4:26b`)

Per eseguire tutto in locale senza API cloud, usando Ollama e il modello `gemma4:26b`:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
# Compila GMAIL_USER, GMAIL_APP_PASSWORD, EMAIL_TO in .env
# (AI_PROVIDER=ollama e AI_MODEL=gemma4:26b sono già impostati)
```

Test senza inviare email (genera `output/preview.html`):
```bash
./scripts/run_local.sh --dry-run
```

Invio reale manuale:
```bash
./scripts/run_local.sh
```

### Pianificazione automatica giornaliera (systemd user timer)
I comandi utili per gestire il timer locale (`rassegna.timer`, impostato alle 07:00 ora locale con `Persistent=true`):
```bash
systemctl --user status rassegna.timer
systemctl --user list-timers rassegna.timer
systemctl --user start rassegna.service          # avvio manuale immediato
journalctl --user -u rassegna.service -n 100     # visualizza i log
```

---

## Iscritti con orario e sezioni proprie

`python -m src.main --due` invia solo agli iscritti di `SUBSCRIBERS_FILE` (default `/var/tmp/rassegna/subscribers.json`) la cui ora è passata e che non hanno ancora ricevuto la mail oggi. Raccolta e sintesi si fanno una volta al giorno (cache in `output/`); ogni mail è filtrata per le sezioni e le parole chiave dell'iscritto. Va lanciato da un timer ogni 15 minuti al posto del lancio unico mattutino. Formato del file: vedi `src/subscribers.py`.
