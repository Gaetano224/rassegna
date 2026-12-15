#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

PYTHON="$REPO_DIR/.venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then
  echo "Errore: ambiente virtuale non trovato in $REPO_DIR/.venv" >&2
  echo "Crea il venv con: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  exit 1
fi

# Attende brevemente rete e Ollama (utile se il timer parte subito al boot dopo PC spento)
"$PYTHON" - <<'PY'
import socket
import sys
import time
import requests

from src.config import load_config
from src.summarizer import _normalize_ollama_base_url

cfg = load_config()

# 1. Attesa connettivita' DNS/rete (max 60s)
deadline = time.monotonic() + 60
while True:
    try:
        socket.getaddrinfo("smtp.gmail.com", 465)
        break
    except OSError:
        if time.monotonic() >= deadline:
            print("Avviso: rete non ancora raggiungibile dopo 60s, proseguo comunque.", file=sys.stderr)
            break
        time.sleep(3)

# 2. Se provider=ollama, attesa servizio Ollama locale (max 60s)
if cfg.ai_provider == "ollama":
    base_url = _normalize_ollama_base_url(cfg.ai_base_url)
    tags_url = f"{base_url}/api/tags"
    deadline = time.monotonic() + 60
    while True:
        try:
            resp = requests.get(tags_url, timeout=5)
            if resp.ok:
                break
        except requests.RequestException:
            pass
        if time.monotonic() >= deadline:
            print(f"Avviso: Ollama su {base_url} non risponde dopo 60s, proseguo comunque.", file=sys.stderr)
            break
        time.sleep(3)
PY

exec "$PYTHON" -m src.main "$@"
