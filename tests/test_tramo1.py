"""Tramo 1 del escalado del universo (13-12-2026): 99 candidatos de los puestos 51-200 por capitalización entran en el registro SOLO como filas `dormant`.

Nada se activa ni cambia ningún dato de precios publicado: lo único que cambia en lo publicado son las 99 filas `dormant` (as_of null) de `index.json`, sus
entradas de estado en `health.json` y las huellas de esos dos ficheros en los manifiestos (equivalencia acotada; ver
auditorias/logs_tramo1/equivalencia_tramo1.py y auditorias/FIXES_TRAMO1.md). Fuentes, criterio y exclusiones: docs/universo/TRAMO1_MCAP_2026-12-04.md.

Nombres, divisas y símbolos de Yahoo de las 99 NO están verificados: los comprobará la sonda «Symbol probe» antes de activar nada.

REQUISITO CAMBIADO (activación del tramo 1, 14-12-2026, auditorias/FIXES_ACTIVAR_TRAMO1.md): la sonda manual del 14-12 dio las 99 en OK y pasan de `dormant`
a `active` (único cambio del registro; lo fija tests/test_activar_tramo1.py con la huella del registro de `main` d10ca79). Aquí, donde estos tests fijaban
«las 99 son dormant», ahora fijan «las 99 son active»; el mecanismo `dormant` (no se pide, no hay ficheros, la sonda las selecciona) se sigue comprobando con
las 99 devueltas a `dormant` en memoria, igual de estricto. Ninguna otra aserción se relaja."""
import hashlib
import json
import pathlib

import feed_v2_common as c
from registro_base import registro_sin_top800

ROOT = pathlib.Path(__file__).resolve().parent.parent
# REQUISITO CAMBIADO (top 800): se mira el registro sin las tandas top800 (tests/registro_base.py).
REGISTRY = registro_sin_top800()

LID = "tramo1-mcap@2026-12-04"
# Los 99, grafía de Yahoo, en el orden en que los aprobó el dueño (7-12-2026).
TRAMO1 = (
    "ANET 8306.T DELL 0941.HK GILD GEV APH CBA.AX C BHP.AX KLAC WELL 2454.TW 600519.SS RY 0857.HK HDB IBN UBS BTI RIO MFG PDD GSK EQNR BN BAM PBR-A "
    "CB VRTX NET MRVL LOW ETN BMY PGR MO FTNT SCCO SPOT APP IBKR ADP STX MCK PLD SYK PH NEM WDC SNDK MDT CME SO BMO CVS MAR ENB COF ABNB REGN SNOW "
    "DUK MRNA MPC GD BNS EQIX VLO MMM PWR ICE CM HCA PSX GLW WM CSX BX CNQ MSI TT AEM EMR WMB HWM MNST USB CTAS RCL ECL SHW CEG AMT CMCSA JCI MCO "
    "KKR PNC"
).split()
# Divisa del sufijo de la bolsa (sin sufijo = cotiza en EE. UU. en USD). Ninguna en subunidad.
SUFIJOS = {".AX": "AUD", ".T": "JPY", ".HK": "HKD", ".TW": "TWD", ".SS": "CNY"}
FILAS_ANTES = 259
RETIRADA = "ROG.SW"
# sha256 del registro de `main` 9b060be (json canónico: claves ordenadas, sin espacios, UTF-8). Calculado con `git show main:registry.json`.
HUELLA_MAIN = "3f8a1c8e3c800a1241f65e14f0ae8a2cec8c698c3cbfe85bea44cebb5e814292"


def _raw():
    return json.loads(REGISTRY.read_text(encoding="utf-8"))


def _huella(doc):
    return hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _divisa(sym):
    return next((cur for suf, cur in SUFIJOS.items() if sym.endswith(suf)), "USD")


def problemas_tramo1(doc):
    """Qué difiere de «registro de main + las 99 filas del tramo 1, ya activas». Vacío = correcto. Lo usan el test y los controles negativos."""
    out = []
    rows = doc["symbols"]
    nuevas = [r for r in rows if LID in (r.get("lists") or {})]
    if [r["symbol"] for r in nuevas] != TRAMO1:
        out.append("las filas del tramo 1 no son exactamente los 99, en su orden")
    for r in nuevas:
        if (r["kind"], r["currency"], r["unit"], r["tier"], r["status"], r["fail_streak"], r["lists"]) != \
                ("yahoo", _divisa(r["symbol"]), "currency", "warm", "active", 0, {LID: None}):      # REQUISITO CAMBIADO (activación): antes "dormant"
            out.append("%s: no es yahoo/divisa del sufijo/currency/warm/active/0 con rango null" % r["symbol"])
    if "lists" in doc and LID in doc["lists"]:
        out.append("el tramo 1 no debe publicarse como lista en la raíz")
    back = dict(doc, symbols=[r for r in rows if LID not in (r.get("lists") or {})])
    if _huella(back) != HUELLA_MAIN:
        out.append("cambia algo más que las filas del tramo 1")
    if c.registry_problems(doc):
        out.append("el validador rechaza el registro")
    return out


# ------------------------------------------------------------------ el registro
def test_el_registro_es_el_de_main_mas_las_99_del_tramo1_y_nada_mas():
    assert problemas_tramo1(_raw()) == []


def test_tamano_y_conjunto_exacto_de_dormant():
    rows = c.load_registry(REGISTRY)
    assert len(rows) == FILAS_ANTES + len(TRAMO1) == 358 <= c.MAX_REGISTRY_SYMBOLS
    # REQUISITO CAMBIADO (activación): antes `no activas == sorted(TRAMO1 + [RETIRADA])`; ahora la única no activa es ROG.SW (retirada) y las 99 están activas.
    assert sorted(r["symbol"] for r in rows if r["status"] != "active") == [RETIRADA]
    assert sorted(r["symbol"] for r in rows if r["symbol"] in TRAMO1 and r["status"] == "active") == sorted(TRAMO1)


def test_la_sonda_por_defecto_prueba_las_99_y_rog_sw():
    import symbol_probe as sp
    rows = c.load_registry(REGISTRY)
    # REQUISITO CAMBIADO (activación): antes `select(real) == [ROG.SW] + las 99`. Ahora, con el registro real, solo ROG.SW; con las 99 devueltas a `dormant`
    # (el estado en que se sondearon), exactamente lo de antes.
    assert [e["symbol"] for e in sp.select(rows)] == [RETIRADA]
    devueltas = [dict(e, status="dormant") if e["symbol"] in TRAMO1 else e for e in rows]
    assert [e["symbol"] for e in sp.select(devueltas)] == [RETIRADA] + TRAMO1


def test_ningun_nombre_ni_simbolo_duplicado_y_nombres_validos():
    rows = c.load_registry(REGISTRY)
    nuevas = [r for r in rows if r["symbol"] in TRAMO1]
    assert len({r["symbol"].upper() for r in rows}) == len(rows)
    assert all(1 <= len(r["name"]) <= c.MAX_NAME_LEN and r["name"].isascii() for r in nuevas)
    viejos = {r["name"].lower() for r in rows if r["symbol"] not in TRAMO1}
    assert not [r["symbol"] for r in nuevas if r["name"].lower() in viejos]


# ------------------------------------------------------------------ controles negativos (mutantes del registro, en memoria)
def _mut(fn):
    doc = _raw()
    fn({r["symbol"]: r for r in doc["symbols"]}, doc)
    return problemas_tramo1(doc)


def test_control_negativo_una_fila_sin_activar():
    # REQUISITO CAMBIADO (activación): antes el control era «una fila activada» (ANET pasaba a active). Ahora, «una fila que se queda dormant».
    assert _mut(lambda by, d: by["ANET"].update(status="dormant")) == ["ANET: no es yahoo/divisa del sufijo/currency/warm/active/0 con rango null"]


def test_control_negativo_divisa_tier_o_rango_distintos():
    assert _mut(lambda by, d: by["CBA.AX"].update(currency="USD")) != []
    assert _mut(lambda by, d: by["GILD"].update(tier="hot")) != []
    assert _mut(lambda by, d: by["KKR"].update(lists={LID: 99})) != []


def test_control_negativo_falta_una_o_sobra_una():
    assert _mut(lambda by, d: d["symbols"].remove(by["PNC"])) == ["las filas del tramo 1 no son exactamente los 99, en su orden"]
    extra = dict(_raw()["symbols"][0], symbol="ZZZ", name="Fila de mas")
    assert _mut(lambda by, d: d["symbols"].append(extra)) == ["cambia algo más que las filas del tramo 1"]


def test_control_negativo_cambia_una_fila_existente_o_la_lista_de_la_raiz():
    assert _mut(lambda by, d: by[RETIRADA].update(status="active")) == ["cambia algo más que las filas del tramo 1"]
    assert _mut(lambda by, d: by["AAPL"].update(name="Apple Inc.")) == ["cambia algo más que las filas del tramo 1"]
    assert _mut(lambda by, d: d["lists"]["top50-mcap@2026-11-27"].update(source="https://example.com/")) == ["cambia algo más que las filas del tramo 1"]


# ------------------------------------------------------------------ de extremo a extremo (Yahoo simulado)
def test_e2e_las_99_no_se_piden_ni_tienen_ficheros_y_el_indice_las_lista_dormant(world, tmp_path):
    from v2_world import REG, gen, jl
    # REQUISITO CAMBIADO (activación): las 99 ya están `active`; el mecanismo `dormant` se comprueba con ellas devueltas a `dormant` (antes: filas tal cual).
    nuevas = [dict(e, status="dormant") for e in c.load_registry(REGISTRY) if e["symbol"] in TRAMO1]
    reg = [dict(e) for e in REG] + nuevas
    world.decl = {e["symbol"]: e for e in reg}
    out, _ = gen(tmp_path, "s1", registry=reg)
    assert not ({s for s, _p, _i in world.calls} & set(TRAMO1))
    idx = {r["s"]: r for r in jl(out, "index.json")["symbols"]}
    assert all(idx[s]["status"] == "dormant" and idx[s]["as_of"] is None for s in TRAMO1)
    assert not any((out / "v2" / "s" / s).exists() for s in TRAMO1)


def test_control_negativo_una_de_las_99_activa_si_se_pediria(world, tmp_path):
    from v2_world import REG, gen
    # REQUISITO CAMBIADO (activación): las 99 vuelven a `dormant` salvo ANET, que se queda `active` (antes: las filas tal cual y ANET forzada a `active`).
    reg = [dict(e) for e in REG] + [dict(e, status="active" if e["symbol"] == "ANET" else "dormant") for e in c.load_registry(REGISTRY)
                                    if e["symbol"] in TRAMO1]
    world.decl = {e["symbol"]: e for e in reg}
    gen(tmp_path, "s1", registry=reg)
    assert {s for s, _p, _i in world.calls} & set(TRAMO1) == {"ANET"}
