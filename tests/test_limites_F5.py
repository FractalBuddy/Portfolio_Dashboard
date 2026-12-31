"""F5 punto 4: los topes propios del feed v2 que afectan al crecimiento del registro, fijados a propósito (cambiarlos es una decisión del dueño), y
el aviso al 50 % con el registro real. Números antes/después en auditorias/FIXES_F5_LISTAS_Y_SIMBOLOS.md."""
import pathlib

import feed_v2_common as c

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_topes_fijados():
    # REQUISITO CAMBIADO (ESCALA_V2, bloque 3, auditorias/FIXES_ESCALA_V2.md): MAX_REGISTRY_SYMBOLS 400 -> 1.000 y MAX_BYTES["manifest"] 600 KB -> 1,7 MB
    # (infraestructura para 1.000 sin añadir símbolos; los topes nuevos se fijan en tests/test_limites_escala_v2.py). manifest_root no cambia.
    # REQUISITO CAMBIADO (PREPARAR_1500, 31-12): tope 1.900 y manifest 3,2 MB.
    assert c.MAX_REGISTRY_SYMBOLS == 1900
    assert c.MAX_BYTES["manifest"] == 3_200_000 and c.MAX_BYTES["manifest_root"] == 600_000
    assert c.HEADROOM_WARN_FRACTION == 0.5
    assert c.MAX_LISTS == 10 and c.MAX_LIST_SIZE <= c.MAX_REGISTRY_SYMBOLS


def test_el_registro_real_esta_bajo_el_tope_y_por_encima_del_aviso():
    n = len(c.load_registry(ROOT / "registry.json"))
    # REQUISITO CAMBIADO (ESCALA_V2, bloque 3): con el tope en 1.000, las 358 filas reales son el 36 %: YA NO pasan del aviso del 50 % (antes 90 % de 400).
    # El registro no cambia: se fija su tamaño exacto.
    # REQUISITO CAMBIADO (top 800, tanda 1): 358 -> 438 filas (80 `dormant`, docs/universo/TOP800_MCAP_2026-12-27.md).
    # REQUISITO CAMBIADO (top 800, tanda 2): 757 filas, ya por encima del aviso del 50 %.
    # REQUISITO CAMBIADO (top 800, tanda 8): 944 filas, ya pasada la parada del 90 % (aceptado por el dueño el 27-12; solo avisa). El tope duro sigue en 1.000.
    # REQUISITO CAMBIADO (líneas europeas, 30-12): 965 filas (21 en `dormant`).
    # REQUISITO CAMBIADO (acciones de v1, 31-12): 970 filas.
    # REQUISITO CAMBIADO (PREPARAR_1500): con el tope en 1.900, las 970 filas vuelven a estar por debajo del aviso del 80 %.
    # REQUISITO CAMBIADO (PREPARAR_1500): +499 candidatos en `dormant`.
    assert n == 1469 and n < c.HEADROOM_ALERT_FRACTION * c.MAX_REGISTRY_SYMBOLS


def test_el_aviso_del_50_por_ciento_salta_con_el_tamano_real_del_registro():
    import sanity_check_v2 as sc

    class Ctx:
        def __init__(self):
            self.w = []

        def warn(self, m):
            self.w.append(m)
    ctx = Ctx()
    sc._check_headroom({}, len(c.load_registry(ROOT / "registry.json")), ctx)
    # REQUISITO CAMBIADO (F6, auditorias/FIXES_F6_TOP50.md): F6 añade 8 filas `dormant` (251 -> 259). Antes: "63 % (251 de 400)". El umbral del aviso no cambia.
    # REQUISITO CAMBIADO (tramo 1, auditorias/FIXES_TRAMO1.md): +99 filas `dormant` (259 -> 358). Antes: "65 % (259 de 400)".
    # REQUISITO CAMBIADO (ESCALA_V2, bloque 3): tope 1.000. Antes: "MAX_REGISTRY_SYMBOLS 90 % (358 de 400)". Ahora el registro real NO avisa; el aviso
    # salta igual que antes desde el 50 % (500 filas) y el del 80 % desde 800 (tests/test_limites_escala_v2.py).
    assert ctx.w and "MAX_REGISTRY_SYMBOLS " in ctx.w[0]     # REQUISITO CAMBIADO (top 800: el registro real ya pasa del 50 %)
    ctx = Ctx()
    sc._check_headroom({}, 950, ctx)
    assert ctx.w and "MAX_REGISTRY_SYMBOLS 50 % (950 de 1900)" in ctx.w[0]
    ctx = Ctx()
    sc._check_headroom({}, 949, ctx)                                                         # control negativo: por debajo del 50 %, sin aviso
    assert ctx.w == []
