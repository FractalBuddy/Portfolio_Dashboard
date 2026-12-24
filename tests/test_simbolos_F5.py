"""F5: símbolos nuevos del registro público, en `dormant` hasta pasar la sonda `symbol-probe.yml`.

De los 11 pedidos solo entran 2 (ENPH, ORSTED.CO). Los demás no, por privacidad (repo público) o porque ya estaban; el motivo está en
auditorias/FIXES_F5_LISTAS_Y_SIMBOLOS.md y lo vigilan los guardias de tests/test_registry_v2.py (sin repetir aquí ningún dato del dueño)."""
import json
import pathlib

import feed_v2_common as c

ROOT = pathlib.Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "registry.json"
# símbolo -> (divisa, unidad) derivadas del sufijo: sin sufijo = EE. UU. (USD); `.CO` = Nasdaq Copenhague (DKK). Ninguna cotiza en subunidad.
NUEVAS_F5 = {"ENPH": ("USD", "currency"), "ORSTED.CO": ("DKK", "currency")}
FILAS_ANTES = 249


def _rows():
    return c.load_registry(REGISTRY)


def test_las_filas_f5_estan_en_dormant_con_divisa_y_unidad_del_sufijo():
    by = {r["symbol"]: r for r in _rows()}
    for sym, (cur, unit) in NUEVAS_F5.items():
        r = by[sym]
        # REQUISITO CAMBIADO (activación F6, auditorias/FIXES_ACTIVAR_F6.md): OK en la sonda del 29-11, pasan a `active`. Antes: "dormant".
        assert (r["kind"], r["currency"], r["unit"], r["tier"], r["status"], r["fail_streak"]) == ("yahoo", cur, unit, "warm", "active", 0), sym
        assert "lists" not in r and "country" not in r, sym
        assert 1 <= len(r["name"]) <= c.MAX_NAME_LEN and r["name"].isascii(), sym


def test_tamano_del_registro_y_solo_estas_filas_estan_en_dormant():
    # REQUISITO CAMBIADO (F6, auditorias/FIXES_F6_TOP50.md): F6 añade 8 filas `dormant` del top 50. Antes: el registro tenía exactamente 249 + 2 filas y las
    # únicas `dormant` eran las 2 de F5. Ahora se comprueba que las de F5 siguen ahí y `dormant`; el tamaño exacto y el conjunto completo de `dormant`
    # los fija tests/test_top50_F6.py::test_tamano_del_registro_y_filas_dormant.
    rows = _rows()
    assert len(rows) >= FILAS_ANTES + len(NUEVAS_F5)
    # REQUISITO CAMBIADO (activación F6, auditorias/FIXES_ACTIVAR_F6.md): antes `set(NUEVAS_F5) <= dormant`; ahora las dos están `active`.
    assert set(NUEVAS_F5) <= {r["symbol"] for r in rows if r["status"] == "active"}
    assert not set(NUEVAS_F5) & {r["symbol"] for r in rows if r["status"] == "dormant"}


def test_la_sonda_por_defecto_prueba_exactamente_las_filas_f5():
    # REQUISITO CAMBIADO (F6): antes `== set(NUEVAS_F5)` (eran las únicas `dormant`). Con las 8 de F6 la sonda por defecto prueba las 10; la igualdad
    # exacta la fija tests/test_top50_F6.py::test_la_sonda_por_defecto_prueba_las_dormant_f5_y_f6.
    import symbol_probe as sp
    # REQUISITO CAMBIADO (activación F6, auditorias/FIXES_ACTIVAR_F6.md): ya están `active`: la sonda por defecto no las prueba; devueltas a `dormant`, sí.
    # Antes: `set(NUEVAS_F5) <= select(registro real)`.
    rows = _rows()
    assert not set(NUEVAS_F5) & {e["symbol"] for e in sp.select(rows)}
    assert set(NUEVAS_F5) <= {e["symbol"] for e in sp.select([dict(e, status="dormant") if e["symbol"] in NUEVAS_F5 else e for e in rows])}


def test_ninguna_fila_f5_duplica_una_empresa_ya_presente():
    names = [r["name"].lower() for r in _rows()]
    for frag in ("enphase", "orsted"):
        assert sum(frag in n for n in names) == 1, frag


def test_e2e_las_filas_f5_no_se_piden_a_yahoo_ni_tienen_ficheros(world, tmp_path):
    from v2_world import REG, gen, jl
    # REQUISITO CAMBIADO (activación F6, auditorias/FIXES_ACTIVAR_F6.md): ya están `active`; el mecanismo `dormant` se comprueba con ellas devueltas a
    # `dormant` (antes: `dict(e)` tal cual).
    nuevas = [dict(e, status="dormant") for e in _rows() if e["symbol"] in NUEVAS_F5]
    reg = [dict(e) for e in REG] + nuevas
    world.decl = {e["symbol"]: e for e in reg}
    out, _ = gen(tmp_path, "s1", registry=reg)
    assert not ({s for s, _p, _i in world.calls} & set(NUEVAS_F5))
    idx = {r["s"]: r for r in jl(out, "index.json")["symbols"]}
    for sym in NUEVAS_F5:
        assert idx[sym]["status"] == "dormant" and idx[sym]["as_of"] is None, sym
        assert not (out / "v2" / "s" / sym).exists(), sym


def test_control_negativo_una_fila_f5_activa_si_se_pediria(world, tmp_path):
    """Contraprueba del test anterior: el estado `dormant` es lo único que las mantiene fuera (activadas sin sonda, se piden a Yahoo)."""
    from v2_world import REG, gen
    reg = [dict(e) for e in REG] + [dict(e, status="active") for e in _rows() if e["symbol"] in NUEVAS_F5]
    world.decl = {e["symbol"]: e for e in reg}
    gen(tmp_path, "s1", registry=reg)
    assert set(NUEVAS_F5) <= {s for s, _p, _i in world.calls}


def test_el_texto_del_registro_sigue_sin_isin_ni_urls():
    text = REGISTRY.read_text(encoding="utf-8")
    raw = json.loads(text)
    # REQUISITO CAMBIADO (F6, auditorias/FIXES_F6_TOP50.md). Antes: `"lists" not in raw` y ninguna aparición de "http" en todo el texto. F6 define a
    # propósito la lista top50-mcap@2026-11-27 en la raíz, con su fuente https obligatoria. Ahora: la única lista es esa, la única URL es su fuente
    # exacta (una sola aparición) y, quitada esa fuente, el texto sigue sin "http" ni el resto de cadenas prohibidas.
    assert list(raw["lists"]) == ["top50-mcap@2026-11-27"]
    src = raw["lists"]["top50-mcap@2026-11-27"]["source"]
    assert src == "https://companiesmarketcap.com/" and text.count("http") == 1
    rest = text.replace(src, "")
    for bad in ("http", "supabase", "/products/", "sb_", "token"):
        assert bad not in rest.lower(), bad


# ------------------------------------------------------------------ punto 3: ETF de referencia del benchmark (en EUR)
def test_la_referencia_sp500_en_eur_es_una_sola_fila_activa_y_ya_existia():
    """SXR8.DE ya estaba en el registro (activa, warm, EUR) antes de F5: no se duplica ni se pasa a `dormant` (dejaría de publicarse un símbolo que
    ya se publica). El otro ETF de referencia pedido no se añade por la regla de privacidad del registro público (guardia por huella en
    tests/test_registry_v2.py); no se nombra en el árbol."""
    rows = [r for r in _rows() if r["symbol"].upper() == "SXR8.DE"]
    assert len(rows) == 1
    assert (rows[0]["currency"], rows[0]["unit"], rows[0]["status"], rows[0]["tier"]) == ("EUR", "currency", "active", "warm")
