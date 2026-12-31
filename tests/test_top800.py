"""Tandas hacia las 800 mayores empresas (docs/universo/TOP800_MCAP_2026-12-27.md): las filas nuevas son coherentes y sin duplicados."""
import pathlib
import re

import feed_v2_common as c
from registro_base import registro_sin_top800, EUROPEAS, SOLO_V1

ROOT = pathlib.Path(__file__).resolve().parent.parent
LID = "top800-mcap@2026-12-27"
DIVISA = {".SS": "CNY", ".SZ": "CNY", ".HK": "HKD", ".T": "JPY", ".PA": "EUR", ".DE": "EUR", ".MI": "EUR", ".AS": "EUR", ".MC": "EUR", ".SW": "CHF",
          ".L": "GBp", ".ST": "SEK", ".NS": "INR", ".SI": "SGD", ".TW": "TWD", ".SR": "SAR", ".AE": "AED", ".HE": "EUR", ".BR": "EUR", ".OL": "NOK", ".VI": "EUR", ".CO": "DKK", ".KW": "KWD", ".QA": "QAR", ".TO": "CAD", ".AD": "AED", ".MX": "MXN",
          ".AX": "AUD", ".BK": "THB", ".VN": "VND", ".KS": "KRW", ".BO": "INR", ".SA": "BRL", ".JK": "IDR", ".WA": "PLN", ".IS": "TRY", ".TA": "ILA"}


def _nuevas():
    return [r for r in c.load_registry(ROOT / "registry.json") if LID in (r.get("lists") or {})]


def _candidatos():
    return [r for r in c.load_registry(ROOT / "registry.json") if "top1318-mcap@2026-12-31" in (r.get("lists") or {})]


def test_candidatos_de_1500_entran_en_dormant():
    filas = _candidatos()
    assert len(filas) == 499 and all(r["status"] == "dormant" and r["tier"] == "warm" and r["kind"] == "yahoo" for r in filas)
    assert len({r["name"].lower() for r in filas}) == len(filas)


def test_filas_nuevas_coherentes():
    filas = _nuevas()
    assert len(filas) == 586
    for r in filas:
        sufijo = re.search(r"\.[A-Z]+$", r["symbol"])
        assert r["currency"] == ("USD" if r["symbol"] in ("CPG.L", "J36.SI") else DIVISA[sufijo.group()] if sufijo else "USD"), r["symbol"]   # Compass cotiza en USD en Londres desde abril de 2026
        assert (r["kind"], r["tier"], r["unit"]) == ("yahoo", "warm", "subunit" if r["currency"] in ("GBp", "ILA") else "currency"), r["symbol"]
        assert r["status"] in ("dormant", "active") and re.fullmatch("[A-Z]{2}", r["country"]), r["symbol"]


def test_sin_duplicados_de_simbolo_nombre_ni_puesto():
    todas = c.load_registry(ROOT / "registry.json")
    filas = _nuevas()
    assert len({r["symbol"].upper() for r in todas}) == len(todas)
    europeas = {x.split('"')[3] for x in EUROPEAS}   # repiten a propósito el nombre de su ADR, que pasa a dormant
    viejos = {r["name"].lower() for r in todas if LID not in (r.get("lists") or {}) and r["symbol"] not in europeas}
    assert not [r["symbol"] for r in filas if r["name"].lower() in viejos]
    puestos = [r["lists"][LID] for r in filas]
    assert puestos == sorted(set(puestos)) and 1 <= puestos[0] and puestos[-1] <= 900


def test_quitando_las_tandas_queda_el_registro_anterior():
    base = c.load_registry(registro_sin_top800())
    assert len(base) == 358 and len(c.load_registry(ROOT / "registry.json")) == 358 + len(_nuevas()) + len(EUROPEAS) + len(SOLO_V1) + len(_candidatos())
