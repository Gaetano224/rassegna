"""Test offline per _call_ollama: num_predict, retry automatico con think=False su content vuoto o JSON troncato."""
from pathlib import Path
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import Config, DEFAULT_OLLAMA_NUM_CTX, DEFAULT_OLLAMA_NUM_PREDICT  # noqa: E402
from src import summarizer as S  # noqa: E402


def _cfg(**overrides) -> Config:
    base = dict(
        gmail_user="",
        gmail_app_password="",
        email_to=[],
        ai_provider="ollama",
        ai_api_key="",
        ai_model="gemma4:26b",
        ai_base_url="http://127.0.0.1:11434",
        ai_timeout=600,
        ollama_num_ctx=DEFAULT_OLLAMA_NUM_CTX,
        ollama_num_predict=DEFAULT_OLLAMA_NUM_PREDICT,
        ollama_think=None,
        ollama_keep_alive="",
        lookback_hours=24,
        max_items_per_source=15,
        digest_language="Italiano",
        links_file=Path("links.txt"),
    )
    base.update(overrides)
    return Config(**base)


def _mock_resp(payload: dict, status_code: int = 200, text: str = ""):
    resp = MagicMock()
    resp.status_code = status_code
    resp.ok = 200 <= status_code < 300
    resp.text = text
    resp.json.return_value = payload
    return resp


VALID_JSON = '{"headline":"Titolo","executive_summary":"Ok","top_stories":[],"research_developments":[],"open_source_models":[],"quick_briefs":[]}'


def test_ollama_invia_num_predict_e_restituisce_contenuto(monkeypatch):
    sent_payloads = []

    def fake_post(url, headers, json, timeout):
        sent_payloads.append(dict(json))
        return _mock_resp({"message": {"content": VALID_JSON}, "done_reason": "stop", "total_duration": 1_000_000_000})

    monkeypatch.setattr(S.requests, "post", fake_post)
    out = S._call_ollama("sys", "usr", _cfg())
    assert out == VALID_JSON
    assert len(sent_payloads) == 1
    assert sent_payloads[0]["options"]["num_predict"] == DEFAULT_OLLAMA_NUM_PREDICT
    assert sent_payloads[0]["options"]["num_ctx"] == DEFAULT_OLLAMA_NUM_CTX
    assert "think" not in sent_payloads[0]


def test_ollama_ritenta_con_think_false_se_content_vuoto(monkeypatch):
    sent_payloads = []
    responses = [
        _mock_resp({"message": {"content": "", "thinking": "ragionamento infinito..."}, "done_reason": "length", "eval_count": 12288}),
        _mock_resp({"message": {"content": VALID_JSON}, "done_reason": "stop", "eval_count": 1500, "total_duration": 20_000_000_000}),
    ]

    def fake_post(url, headers, json, timeout):
        sent_payloads.append(dict(json))
        return responses.pop(0)

    monkeypatch.setattr(S.requests, "post", fake_post)
    out = S._call_ollama("sys", "usr", _cfg())
    assert out == VALID_JSON
    assert len(sent_payloads) == 2
    assert "think" not in sent_payloads[0]
    assert sent_payloads[1]["think"] is False


def test_ollama_ritenta_con_think_false_se_json_troncato_per_length(monkeypatch):
    sent_payloads = []
    responses = [
        _mock_resp({"message": {"content": '{"headline": "Tagliat'}, "done_reason": "length", "eval_count": 12288}),
        _mock_resp({"message": {"content": VALID_JSON}, "done_reason": "stop", "eval_count": 1400}),
    ]

    def fake_post(url, headers, json, timeout):
        sent_payloads.append(dict(json))
        return responses.pop(0)

    monkeypatch.setattr(S.requests, "post", fake_post)
    out = S._call_ollama("sys", "usr", _cfg(ollama_think=True))
    assert out == VALID_JSON
    assert len(sent_payloads) == 2
    assert sent_payloads[0]["think"] is True
    assert sent_payloads[1]["think"] is False


def test_ollama_non_ritenta_all_infinito_se_think_e_gia_false(monkeypatch):
    calls = 0

    def fake_post(url, headers, json, timeout):
        nonlocal calls
        calls += 1
        return _mock_resp({"message": {"content": ""}, "done_reason": "stop"})

    monkeypatch.setattr(S.requests, "post", fake_post)
    with pytest.raises(RuntimeError, match="Risposta Ollama vuota"):
        S._call_ollama("sys", "usr", _cfg(ollama_think=False))
    assert calls == 1


def test_ollama_rimuove_think_se_modello_restituisce_400(monkeypatch):
    sent_payloads = []
    responses = [
        _mock_resp({}, status_code=400, text="model does not support think"),
        _mock_resp({"message": {"content": VALID_JSON}, "done_reason": "stop"}),
    ]

    def fake_post(url, headers, json, timeout):
        sent_payloads.append(dict(json))
        return responses.pop(0)

    monkeypatch.setattr(S.requests, "post", fake_post)
    out = S._call_ollama("sys", "usr", _cfg(ollama_think=False))
    assert out == VALID_JSON
    assert len(sent_payloads) == 2
    assert sent_payloads[0]["think"] is False
    assert "think" not in sent_payloads[1]
