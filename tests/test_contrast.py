"""Contraste con fuentes independientes: sin red, con un `fetch` simulado."""
import os
import sys
import urllib.parse
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import contrast as k  # noqa: E402

TODAY = date(2026, 12, 24)
DAYS = ["2026-12-21", "2026-12-22", "2026-12-23"]


def fake(feed, ecb=0.93, fred=("100", "100", "100"), ecb_down=False, ref_days=DAYS):
    def fetch(url):
        if url.endswith("/index.json"):
            return {"symbols": [{"s": s, "kind": "yahoo", "status": "active"} for s in feed]}
        if "frankfurter" in url:
            if ecb_down:
                raise OSError("x")
            return {"rates": {d: {"EUR": ecb} for d in ref_days}}
        if "stlouisfed" in url:
            return {"observations": [{"date": d, "value": v} for d, v in zip(DAYS, fred)]}
        sym = urllib.parse.unquote(url.split("/s/")[1].split("/")[0])
        return {"d": DAYS, "c": feed[sym]}
    return fetch


def check(feed, key="k", **kw):
    lines = []
    return k.run("https://x/v2", TODAY, key, fetch=fake(feed, **kw), log=lines.append), "\n".join(lines)


def test_todo_cuadra():
    rc, out = check({"USDEUR=X": [0.93, 0.931, 0.929], "^GSPC": [100.1, 100, 99.9]})
    assert rc == 0 and "2 símbolos comparados, 0 problemas" in out


def test_un_par_invertido_o_un_indice_desviado_fallan():
    rc, out = check({"USDEUR=X": [1.075, 1.074, 1.076], "^GSPC": [100, 101, 101]})
    assert rc == 1 and "USDEUR=X 2026-12-21" in out and "^GSPC 2026-12-23" in out and "2 símbolos comparados" in out


def test_feed_atrasado():
    rc, out = check({"USDEUR=X": [0.93, 0.93, 0.93]}, ref_days=DAYS + ["2026-12-30"])
    assert rc == 1 and "atrasado" in out


def test_una_fuente_caida_avisa_pero_no_falla_si_la_otra_compara():
    rc, out = check({"USDEUR=X": [0.93] * 3, "^GSPC": [100] * 3}, ecb_down=True)
    assert rc == 0 and "Sin contrastar: BCE (OSError)" in out


def test_no_comparar_nada_es_un_fallo():
    rc, out = check({"USDEUR=X": [0.93] * 3}, ecb_down=True, key="")
    assert rc == 1 and "sin FRED_API_KEY" in out


def test_la_clave_no_sale_en_los_mensajes():
    def boom(url):
        if "stlouisfed" in url:
            raise OSError(url)
        return fake({"^GSPC": [100] * 3, "USDEUR=X": [0.93] * 3})(url)
    lines = []
    k.run("https://x/v2", TODAY, "SECRETA123", fetch=boom, log=lines.append)
    assert "SECRETA123" not in "\n".join(lines)


def test_un_desvio_suelto_avisa_pero_no_falla():
    rc, out = check({"^GSPC": [100, 100, 101], "USDEUR=X": [0.93] * 3})
    assert rc == 0 and "::warning::Desvío suelto (no falla): ^GSPC 2026-12-23" in out


def test_un_desvio_enorme_falla_a_la_primera():
    rc, out = check({"USDEUR=X": [0.93, 0.93, 93.0]})
    assert rc == 1 and "::error::No cuadra: USDEUR=X 2026-12-23" in out


def test_un_corte_puntual_de_red_se_reintenta(monkeypatch):
    calls = []

    class Res:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            return b'{"ok": 1}'

    def urlopen(req, timeout):
        calls.append(1)
        if len(calls) < 3:
            raise OSError("x")
        return Res()

    monkeypatch.setattr(k.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(k.time, "sleep", lambda s: None)
    assert k.fetch_json("https://x/y") == {"ok": 1} and len(calls) == 3
