"""Un 404 no se arregla reintentando (en enero el diario del año nuevo aún no existe)."""
import urllib.error

import pytest

import contrast


@pytest.mark.parametrize("code,calls", [(404, 1), (503, contrast.FETCH_TRIES), (429, contrast.FETCH_TRIES)])
def test_reintentos_segun_el_codigo(monkeypatch, code, calls):
    seen = []

    def urlopen(req, timeout):
        seen.append(1)
        raise urllib.error.HTTPError("u", code, "x", {}, None)
    monkeypatch.setattr(contrast.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(contrast.time, "sleep", lambda s: None)
    with pytest.raises(urllib.error.HTTPError):
        contrast.fetch_json("https://example.test/x.json")
    assert len(seen) == calls
