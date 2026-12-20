"""`$` de una regex con `match` acepta un «\\n» final: `symbol="ab\\n"` llegaba a crypto.json y el validador cortaba todo el feed.
Las validaciones de feed_v2 con el mismo patrón (`^...$` + `match`) usan `fullmatch`. Controles negativos: lo válido sigue pasando."""
import types
from datetime import date

import feed_v2 as f2

TODAY = date(2026, 10, 26)


def row(**kw):
    d = {"id": "bitcoin", "symbol": "btc", "name": "Bitcoin", "current_price": 100.0, "market_cap": 1e9, "total_volume": 1e6,
         "market_cap_rank": 1, "last_updated": "2026-10-26T10:00:00Z"}
    d.update(kw)
    return d


def test_normalize_coins_descarta_simbolo_e_id_con_salto_de_linea_final():
    out = f2.normalize_coins([row(symbol="ab\n"), row(id="bitcoin\n"), row(symbol="ab\n\n"), row(id="\nbitcoin")], TODAY)
    assert out == []


def test_normalize_coins_control_negativo_lo_valido_sigue_pasando():
    out = f2.normalize_coins([row(), row(id="wrapped-bitcoin_2.0", symbol="WBTC.e")], TODAY)
    assert [(c["id"], c["symbol"]) for c in out] == [("bitcoin", "BTC"), ("wrapped-bitcoin_2.0", "WBTC.E")]


def test_el_resto_de_validaciones_del_mismo_patron():
    assert f2.clean_items([{"link": "https://a.example/x\n", "title": "t"}]) == []
    assert len(f2.clean_items([{"link": "https://a.example/x", "title": "t"}])) == 1
    assert f2._FX_PAIR_RE.fullmatch("EURUSD=X\n") is None and f2._FX_PAIR_RE.fullmatch("EURUSD=X")
    doc = f2.yahoo_http_doc(types.SimpleNamespace(by={"quote\n": 2, "quote": 3, "chart:1d": 1}))
    assert doc is not None and "quote\n" not in str(doc)
