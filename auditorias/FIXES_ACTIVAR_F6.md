# Activación F6: 10 filas a `active` y retirada de `ROG.SW`

Rama `claude/activar-f6` desde `main` en `a3009dd`. Nada fusionado, nada lanzado, nada publicado. El PR lo abre el dueño tras la revisión.

**Límites (criterio del dueño: avisar al 80 %, no pasar del 90 % sin OK): ninguno pasa del 80 %.** El más alto es `MAX_REGISTRY_SYMBOLS` con el **64,75 %**
(259 de 400; no cambia). Le sigue `MAX_BYTES["manifest"]`, que pasa del **48,8 % al 50,9 %** (cota superior simulada). Al cruzar el 50 %, el validador
**sacará su `::warning::` propio** (`HEADROOM_WARN_FRACTION` = 0,5, código sin tocar; avisa, no bloquea). Tabla en § 1.4.

| # | Commit | Qué |
|---|---|---|
| 1 | `Activar F6: las 10 filas de la sonda del 29-11 a active y ROG.SW a dormant` | `registry.json` (11 estados) + `tests/test_activar_F6.py` (11 tests) + 6 tests anteriores cambiados a propósito |
| 2 | `Activar F6: guia y documento del top 50 al dia` | `docs/AMPLIAR_UNIVERSO.md` (historial, excepción decidida, cómo retirar) y nota de estado en `docs/universo/TOP50_MCAP_2026-11-27.md` |
| 3 | este informe | — |

## 1. Comandos y salidas en bruto

Entorno: venv con `pip install --require-hashes -r requirements.txt -r requirements-dev.txt`. La línea base se corrió en un worktree aparte de `a3009dd`
(así no lee el `registry.json` que se está editando).

### 1.1 Suite completa y ruff

```
$ python -m pytest -q -p no:cacheprovider            # main a3009dd (worktree aparte)
2452 passed, 1 warning in 256.28s (0:04:16)

$ python -m pytest -q -p no:cacheprovider            # rama, final
2463 passed, 1 warning in 301.51s (0:05:01)
$ ruff check --select F scripts tests
All checks passed!
```

2452 + 11 (los de `tests/test_activar_F6.py`) = 2463. El aviso es el de siempre: `DeprecationWarning` de `feedparser` en `test_backend_fixes2.py`.

### 1.2 Rojo → verde → control negativo

```
# rojo: tests/test_activar_F6.py contra el registry.json de main
FAILED tests/test_activar_F6.py::test_el_registro_real_activa_las_10_retira_rog_sw_y_no_cambia_nada_mas
FAILED tests/test_activar_F6.py::test_las_10_activas_conservan_tier_divisa_y_unidad_y_no_queda_ninguna_otra_dormant
FAILED tests/test_activar_F6.py::test_las_parejas_que_se_mantienen_quedan_con_las_dos_lineas_activas
FAILED tests/test_activar_F6.py::test_la_sonda_por_defecto_ya_solo_veria_rog_sw
FAILED tests/test_activar_F6.py::test_control_negativo_rog_sw_sigue_activa
FAILED tests/test_activar_F6.py::test_control_negativo_una_de_las_10_sin_activar
FAILED tests/test_activar_F6.py::test_control_negativo_una_fila_de_mas_activada_o_cambiada
FAILED tests/test_activar_F6.py::test_control_la_huella_es_la_del_registro_de_main_con_los_estados_de_main
FAILED tests/test_activar_F6.py::test_e2e_el_siguiente_run_pide_y_publica_las_10_no_pide_rog_sw_y_el_validador_acepta
FAILED tests/test_activar_F6.py::test_limites_antes_y_despues_con_el_mismo_mundo
10 failed, 1 passed in 32.57s        (pasa test_roche_se_queda_con_ro_sw_en_el_puesto_33_y_la_lista_sigue_valida: ya era cierto en main)

# verde, primer intento tras cambiar registry.json
2 failed, 9 passed                    (los dos controles negativos: error en MI expectativa, ver § 4)
# verde, tras corregir la expectativa
11 passed in 45.59s

# suite completa con el registro nuevo y los tests antiguos sin adaptar
12 failed, 275 passed                (los 9 ficheros que tocan registro/sonda; los 12 que exigían `dormant`, ver § 3)
```

**Mutantes sobre el `registry.json` real** (se edita el fichero, se corren `test_activar_F6`, `test_top50_F6`, `test_universo_top50`, `test_symbol_probe` y
`test_simbolos_F5`, y se restaura; al final `cmp` con la copia buena dio igual):

```
== M1: ROG.SW sigue activa                                  -> 13 failed, 99 passed
     (test_activar_F6: registro, 10_activas, sonda, e2e, limites, 2 controles; test_top50_F6: tamano, variantes, sonda, e2e indice;
      test_universo_top50: solo_las_filas_nuevas; test_symbol_probe: seleccion_por_defecto)
== M2: una fila de más activada (fila nueva activa)         -> 8 failed, 104 passed
     (test_activar_F6: registro, 10_activas, 3 controles; test_top50_F6: tamano, lista_real_pasa_list_problems, limites_80)
== M3: una fila ajena cambiada (GOOGL a dormant)            -> 12 failed, 100 passed
== M4: solo 9 activadas (TCEHY sigue dormant)               -> 14 failed, 98 passed
registro restaurado
```

«Una fila de más activada» no se puede hacer literalmente: tras la activación **no queda ninguna otra fila `dormant`** en el registro (en `main` solo había esas 10).
Como equivalentes he usado una fila nueva activa (M2) y un estado cambiado en otra fila (M3). Además, en memoria (`test_control_negativo_una_fila_de_mas_activada_o_cambiada`),
un cambio de `tier` al activar (`ANT` → `hot`) y un cambio de `name` (`ENPH`).

### 1.3 Validador del registro y de las listas, y comparación fila a fila con `main`

```
$ git show a3009dd:registry.json > main_registry.json   # y comparación con registry.json de la rama
filas main/rama: 259 259 | orden de símbolos igual: True
raíz igual salvo symbols: True
filas que cambian: 11
   ('ROG.SW', {'status': ('active', 'dormant')})
   ('ENPH', {'status': ('dormant', 'active')})
   ('ORSTED.CO', {'status': ('dormant', 'active')})
   ('GOOG', {'status': ('dormant', 'active')})
   ('ANT', {'status': ('dormant', 'active')})
   ('601939.SS', {'status': ('dormant', 'active')})
   ('RO.SW', {'status': ('dormant', 'active')})
   ('TCEHY', {'status': ('dormant', 'active')})
   ('688825.SS', {'status': ('dormant', 'active')})
   ('NVS', {'status': ('dormant', 'active')})
   ('AZN', {'status': ('dormant', 'active')})
registry_problems: []
list_problems: [] | puesto 33: RO.SW
Counter({('yahoo', 'active'): 240, ('crypto', 'active'): 18, ('yahoo', 'dormant'): 1})
yahoo activos: 240 | filas %: 64.75

$ git diff --stat a3009dd -- tests/privacy_guard.py tests/test_registry_v2.py scripts .github
(vacío: sin cambios)
```

La misma comparación vive como test, sin depender de git: `HUELLA_MAIN` es el sha256 del registro de `main` en JSON canónico. El test devuelve los 11 estados a
los de `main` y exige esa huella, así que cualquier otro cambio (campo, fila, orden, lista de la raíz) lo rompe.

### 1.4 Medición (Yahoo simulado; nada medido en Pages ni en Yahoo real)

```
$ V2_MEASURE=1 pytest -s tests/test_activar_F6.py -k limites
  # mismo sitio previo (3 runs de alta con el registro de main; ROG.SW falla siempre, como en real) y mismo run diario hot+warm,
  # con el registro de main frente al de la rama
  peticiones 259 -> 268 (+10 de las 10, -1 de ROG.SW); ficheros 2816 -> 2936 (+120); bytes 38388939 -> 40053835; manifest.json 292759 -> 305323 B (tope 600000: 48.8 % -> 50.9 %)
  nuevos por símbolo: ENPH 12, ORSTED.CO 12, GOOG 12, ANT 12, 601939.SS 12, RO.SW 12, TCEHY 12, 688825.SS 12, NVS 12, AZN 12

$ V2_MEASURE=1 pytest -s tests/test_feed_v2.py -k medicion          # 6 runs, registro real; aquí ROG.SW SÍ tiene datos simulados en main
main:  hot + warm (+21 h)   258 llamadas   38179773 B   2828 ficheros
       solo hot (+6 h)       98 llamadas
       index 36203, health 31118
       total del sitio: 38179770 bytes en 2595 ficheros (+ manifest.json de 294022 bytes); símbolos hot 49, warm 170, cold 22
rama:  hot + warm (+21 h)   268 llamadas   39672038 B   2936 ficheros
       solo hot (+6 h)       98 llamadas
       index 36266, health 31721
       total del sitio: 39672035 bytes en 2694 ficheros (+ manifest.json de 305323 bytes); símbolos hot 49, warm 170, cold 22
```

Ficheros por símbolo nuevo (listado del sitio simulado): `s/ENPH/latest.json`, `s/ENPH/manifest.json` y `s/ENPH/d/2017.json` … `s/ENPH/d/2026.json` (10 años,
`HISTORY_YEARS`). Son 12 ficheros, 11 de ellos en `manifest.json`; el `manifest.json` por símbolo va en `manifest-root.json`. Sin `i.json`, porque el intradía es solo de `hot`.
`s/ROG.SW/` no existe.

| Medida | Antes (`main`) | Después (rama) | Tope (80 %) | % antes → después | Fuente |
|---|---|---|---|---|---|
| Filas del registro | 259 | 259 | 400 (320) | 64,75 % → **64,75 %** | `registry.json` |
| Yahoo activos / `dormant` | 231 / 10 | **240 / 1** (`ROG.SW`) | — | — | idem |
| `manifest.json` | 292 759 B | **305 323 B** | 600 000 (480 000) | 48,8 % → **50,9 %** ⚠ (el aviso propio del 50 %) | test `limites` (simulado) |
| Ficheros del sitio | 2 816 | 2 936 (**+120**) | 12 000 (9 600) | 23,5 % → 24,5 % | idem |
| Ficheros, referencia real | 2 786 (run `45249393927`, `REVISION_COMPLETA_NOV2026.md` F-03) | ≈ 2 906 (estimado: +120) | 12 000 | 23 % → ≈ 24 % | log real + delta simulado |
| Bytes del sitio, referencia real | 33,9 MB (mismo run) | ≈ 35,6 MB (estimado: +1,66 MB simulados, cota superior) | 120 MB (96 MB) | 28 % → ≈ 30 % | idem |
| `index.json` | 36 203 B | 36 266 B | 120 000 | 30 % → 30 % | `medicion` |
| Peticiones, run diario hot + warm | 259 (258 si `ROG.SW` no se pide ese día) | **268** | sin cuota publicada | +10 por las 10; −1 por `ROG.SW` **solo** el día que le tocaba | `limites` y `medicion` |
| Peticiones, run solo hot | 98 | 98 | — | sin cambio | `medicion` |
| Paso «Build feed v2» del run diario | 118 s (real, run 46, 255 peticiones) | ≈ 123 s (estimado: +10 × 0,46 s) | presupuesto Yahoo 780 s (624 s) | 15,1 % → ≈ 15,8 % | `AMPLIAR_UNIVERSO.md` § 4 |
| Job `fetch` | ~3 min | ≈ 3 min | `timeout-minutes` 25 | ~12 % → ~12 % | idem |

Cómo se lee lo de las peticiones: cada una de las 10 es `warm` y suma **1 petición al día** (en el run hot + warm). El **primer** run tras fusionar las pide todas,
sea del tipo que sea, porque no tienen `last_ok`. Esa vez es una descarga larga de 10 años por símbolo: 10 de las 80 de `BACKFILL_MAX_PER_RUN`. `ROG.SW` era `cold`
y fallaba. Con 5 fallos seguidos pasa a `invalid` y se reintenta una vez por semana, así que deja de costar **~1 petición fallida a la semana**, no una por run. El
estado real de `ROG.SW` en `health.json` no lo he visto.

## 2. Qué demostró cada prueba y qué NO

| Prueba | Demuestra | NO demuestra |
|---|---|---|
| `test_el_registro_real_activa_las_10_retira_rog_sw_y_no_cambia_nada_mas` (huella de `main`) | las 10 `active`, `ROG.SW` `dormant` y **ningún otro byte lógico** del registro distinto de `main` (filas, orden, campos, lista de la raíz) | que la huella esté bien calculada si alguien la recalcula sobre un registro ya estropeado (por eso el control `…la_huella_es_la_del_registro_de_main…` y la comparación con `git show` del § 1.3, que son independientes) |
| `…conservan_tier_divisa_y_unidad…` | las 10 siguen `warm`, `fail_streak` 0; la única no activa es `ROG.SW` (`cold`, sin `lists`); 259 filas | — |
| `…roche_se_queda_con_ro_sw…` | `RO.SW` en el puesto 33 y con su anotación; `ROG.SW` fuera de la lista; `list_problems` y `registry_problems` vacíos | — |
| `…parejas…` | las 4 parejas con las dos líneas activas | que tener las dos sea buena idea (decisión del dueño) |
| `…sonda_por_defecto…` | la sonda por defecto ya solo vería `ROG.SW` | — |
| `test_e2e_el_siguiente_run…` | con un sitio previo hecho con el registro de `main`, el **siguiente** run con el de la rama pide las 10, publica su `latest.json`, las marca `active` con `as_of`, no pide `ROG.SW`, no le crea carpeta, la deja `dormant` / `as_of: null` en `index.json`, y `check_site` (con el sitio previo, reglas de continuidad incluidas) da `[]` | **Yahoo real**: las series son sintéticas, siempre con 10 años y sin 429. `ANT` real tiene días de historia y `TCEHY` cotiza en OTC |
| `test_limites_antes_y_despues…` | solo aparecen ficheros de las 10 (12 cada una), no desaparece ninguno, +10 peticiones (una larga por símbolo) y −1 de `ROG.SW`, manifest < 80 % | tamaños reales (la serie sintética lleva 6 decimales: es cota superior) |
| Tests antiguos adaptados (§ 3) | el mecanismo `dormant` (no se pide, no tiene ficheros, la sonda lo selecciona) se sigue comprobando, ahora con las filas devueltas a `dormant` en un registro temporal | — |

**Qué prueba podría repetir el mismo error que el código**: la lista `ACTIVADAS` del test la he escrito yo desde el encargo, igual que el cambio del registro. Si
hubiera copiado mal un símbolo en los dos sitios, el test no lo vería. Lo que lo cruza es independiente: el `F5_DORMANT` de `test_symbol_probe.py` y el `NUEVAS_F6` de
`test_top50_F6.py` (escritos en F5/F6) coinciden con las 10, y la comparación con `git show a3009dd` del § 1.3 enseña exactamente esas 11 filas.

**Qué tendría que cumplirse para que el cambio fuese incorrecto**: que alguna de las 10 no fuese la empresa que cree el registro (la sonda solo da nombre y bolsa;
la comparación a ojo es del dueño y de su sonda), o que `ROG.SW` tuviera ficheros publicados. En ese caso, en `dormant` se copiarían tal cual en cada run, sin
marca `stale` (`Run.carry(..., failed=False)`). Lo descarto por inferencia, sin verlo en Pages: en el run 46 (19-11) `ROG.SW` dio 404 e intentó «1 con descarga
larga», que es lo que hace un símbolo sin datos previos, y desde entonces sigue en 404.

## 3. Tests anteriores cambiados a propósito (`REQUISITO CAMBIADO`)

Todos daban por hecho que las 10 estaban `dormant` (o `ROG.SW` `active`). Ninguno pierde aserciones: donde comprobaban el mecanismo `dormant`, ahora lo hacen con las
filas devueltas a `dormant` en un registro temporal.

| Test | Antes | Ahora |
|---|---|---|
| `test_top50_F6.py::test_las_filas_nuevas_estan_en_dormant_warm…` | `status == "dormant"` | `"active"` (el nombre del test queda histórico) |
| `test_top50_F6.py::test_tamano_del_registro_y_filas_dormant` | `dormant == F5 ∪ F6` | `dormant == {ROG.SW}`; el tamaño sigue en 259 |
| `test_top50_F6.py::test_las_variantes_existentes_siguen_tal_cual_y_activas` | las 6 variantes `active` | `ROG.SW` `dormant`, las otras 5 `active` |
| `test_top50_F6.py::test_la_sonda_por_defecto_prueba_las_dormant_f5_y_f6` | `select(real) == las 10` | `select(real) == [ROG.SW]` y, con el estado sondeado, `== las 10` |
| `test_top50_F6.py::test_e2e_las_filas_nuevas_no_se_piden…` | filas tal cual (eran `dormant`) | las 8 forzadas a `dormant` |
| `test_top50_F6.py::test_e2e_el_indice_generado…` | las 8 `dormant` con `as_of: null` | las 8 `active` y `ROG.SW` `dormant` con `as_of: null`. **Afloja una cosa**: `as_of` no se exige aquí, porque es un primer run desde cero y pueden quedar aplazadas por el cupo de 80; lo exige `test_activar_F6` con sitio previo |
| `test_simbolos_F5.py` (4 tests: filas, tamaño, sonda, e2e) | ENPH y ORSTED.CO `dormant` | `active`; la sonda no las ve, devueltas a `dormant` sí; e2e con ellas forzadas a `dormant` |
| `test_symbol_probe.py::test_seleccion_por_defecto…` | `select(real) == F5_DORMANT` | `== [ROG.SW]`; con el estado sondeado, `== F5_DORMANT`; «nada que probar» con las 11 activadas |
| `test_universo_top50.py::test_solo_las_filas_nuevas_llevan_metadatos_y_estan_en_dormant` | F6 `dormant`; ENPH/ORSTED.CO `dormant`, resto `active` | F6 `active`; solo `ROG.SW` `dormant` |

Un test que **no** ha fallado pero ha perdido fuerza: `test_top50_F6.py::test_limites_las_filas_dormant_y_la_lista_no_anaden_ficheros…` compara el registro sin las 8 de
F6 con el real. Sigue en verde porque en su único run desde cero las 8 (ya activas) quedan aplazadas por el cupo de descargas largas, así que no generan ficheros. Ya no
mide lo que dice su nombre; no lo he tocado. Lo que mide hoy el efecto real es `test_limites_antes_y_despues_con_el_mismo_mundo`. Propuesta: borrarlo o reescribirlo
en otro PR.

**Guardia de privacidad sin tocar**: `tests/privacy_guard.py` y `tests/test_registry_v2.py` (con `test_el_registro_publico_no_lleva_nada_del_dueno`) no están en el diff
(§ 1.3) y pasan. Barrido de las 263 líneas añadidas (`git diff a3009dd`, ficheros nuevos incluidos) con las funciones del guardia y expresiones regulares:
`isin_leaks` 0, `product_id_leaks` 0, `zero_p_leaks` 0, ISIN genérico 0, huellas `PROXY_HASHES`/`CRYPTO_HASHES` 0, claves (`sb_`, `eyJ`, `ghp_`, `sk-`) 0,
«supabase» 0, correos 0, URLs 0. El barrido se hizo antes de escribir este informe. El informe solo nombra esas etiquetas, sin valores.

## 4. Decisiones y supuestos (con su postura contraria)

| Decisión / supuesto | Por qué | Postura contraria |
|---|---|---|
| **`ROG.SW` → `dormant`** (no `invalid`, no borrar la fila) | Es el camino documentado para que el dueño pare un símbolo: el contrato (`CONTRATO_FEED_V2.md` § 2: «`dormant` (el dueño del registro lo pausó…)») y el código (`status_of`: lo que fija el registro manda; `dormant` no se pide nunca). La guía prohíbe escribir `invalid` a mano y, además, `invalid` en el registro **se seguiría pidiendo cada semana** (`is_due`) y fallaría. Es reversible y cambia un solo campo | **Borrar la fila** sería más limpio: `ROG.SW` desaparecería de `index.json` y la sonda por defecto no la volvería a probar. El validador lo admite (si tuviera `latest.json` publicado, contaría como 1 «desaparecido», dentro de la tolerancia `max(2, 3 % de los publicados)` ≈ 6: aviso, no error) y quitaría el riesgo de copiar datos viejos sin `stale` del § 2. En contra: no hay procedimiento documentado de borrado, cambia el número de filas y los tests de variantes, y se pierde el rastro. **Decide el dueño**; el cambio a borrado es pequeño |
| Consecuencia de `dormant`: la sonda por defecto (`select=dormant`) probará `ROG.SW` en cada lanzamiento y dará `EMPTY` (salida 1) | efecto del punto anterior | lo he documentado en `AMPLIAR_UNIVERSO.md` («para sondear solo altas nuevas, pásale `symbols`»). Alternativa: borrar la fila, o un estado `retired` nuevo (cambio de código y de contrato: fuera de alcance) |
| `ROG.SW` en `index.json` sigue con `name: "Roche"` y `status: "dormant"` | no se borra la fila | un cliente que liste las `dormant` vería dos Roche. Con el borrado no pasaría |
| Tier de las 10: `warm`, sin cambio | lo pedía el encargo, y la guía dice «`warm` para acciones y ETF de un dashboard». Nada en el documento manda otro tier | `GOOG` y `AZN` tienen su pareja en `hot`/`warm` y podrían ir a `cold` (1 petición a la semana) para ahorrar, puesto que duplican información. No lo he hecho: la decisión A fue «las dos activas», no «una barata» |
| Nombres del registro sin cambiar (p. ej. «Roche (bearer)» frente a «Roche Holding AG» en Yahoo) | el encargo pide solo el cambio de estado; los nombres de Yahoo son coherentes con los del registro | el nombre se publica: «Alphabet (C)», «Tencent (ADR)» o «AstraZeneca (US)» son más claros que los de Yahoo para distinguir parejas, pero «(US)» en `AZN` sigue sin comprobar (Yahoo dice NYSE, sin decir si es ADR) |
| `TCEHY` (OTC) se activa igualmente | decisión del dueño | más riesgo de barras sin volumen o congeladas (`FROZEN` → `delisted` a los 45 días) que la línea de Hong Kong |
| La activación **no** añade la fila al historial como «sonda en `main`» del workflow, sino como «lanzada a mano por el dueño» | así fue (log del 29-11 que dio el dueño) | — |

**Error mío durante el trabajo** (no afecta al resultado): en dos controles negativos en memoria esperaba también el mensaje «cambia algo más que esos 11 estados».
Pero la comprobación devuelve esos 11 estados a los de `main` antes de calcular la huella, así que un mutante que solo toca el estado de una de esas 11 filas dispara
**solo** la regla de estado. Corregí la expectativa del test, no la lógica. Los mutantes sobre el fichero real (§ 1.2) fallan como deben.

## 5. Desviaciones

* **Rama**: el entorno de la sesión proponía `claude/activar-f6-0k7j6z`; he trabajado y empujado en **`claude/activar-f6`**, la que pide el encargo.
* «Una fila de más activada» se ha sustituido por equivalentes (§ 1.2), porque ya no quedan filas `dormant` que activar.
* He tocado dos documentos (`AMPLIAR_UNIVERSO.md` y la nota de estado en `TOP50_MCAP_2026-11-27.md`). El encargo no lo pedía de forma explícita, pero el paso 5 de la
  guía pide añadir la fila al historial, y la «excepción abierta» ya está decidida. La tabla del documento del top 50 no la he reescrito: queda como foto del 27-11.
* No he tocado `scripts/`, workflows ni `fetch_market_data.py` (§ 1.3).

## 6. Qué cambiará en lo publicado (tras fusionar, en el siguiente run programado)

**Cambiará** (GitHub Pages, feed v2):
* **Ficheros nuevos**: hasta **120**, 12 por símbolo, para `ENPH`, `ORSTED.CO`, `GOOG`, `ANT`, `601939.SS`, `RO.SW`, `TCEHY`, `688825.SS`, `NVS` y `AZN`:
  `s/<SYM>/latest.json`, `s/<SYM>/manifest.json` y `s/<SYM>/d/<AAAA>.json` para cada año de 2017 a 2026 **en que Yahoo tenga barras**. Habrá menos en los que
  cotizan desde hace poco: `ANT` cotiza desde el 19-11-2026 (según `TOP50_MCAP_2026-11-13.md`), así que solo tendrá `d/2026.json` (3 ficheros). La fecha de salida a bolsa de `688825.SS` no la he
  comprobado. Ninguno lleva `i.json`, porque son `warm`.
* **Ficheros modificados**: `index.json` (las 10 pasan a `status: "active"` con `as_of`; `ROG.SW` a `status: "dormant"`, `as_of: null`), `health.json`,
  `manifest.json` (+11 entradas por símbolo con datos completos) y `manifest-root.json`.
* Avisos esperables en el log del validador: `MAX_BYTES[manifest]` por encima del 50 % (si el real cruza, como en la simulación). El aviso de «símbolos activos del
  registro sin publicar» debería perder a `ROG.SW`.

**NO cambiará**: `index.json.lists` (la lista del top 50 es la misma, byte a byte); ningún otro símbolo; no se borra ningún fichero (`ROG.SW` no tiene, por inferencia,
§ 2); `crypto/latest.json`, `macro.json`, `news.json`; el feed v1 (rama `data`, `data.json`); el payload personal (Supabase).

## 7. Lo no probado y pendiente

* **Comportamiento real de Yahoo en el run programado**: si las 10 descargas largas salen bien, cuánto tardan, si alguna devuelve 429 y si el run sigue en
  `yahoo_rate_limited = 0`. En especial `TCEHY` (OTC: volumen bajo, riesgo de barras repetidas o `FROZEN`), `ANT` (pocas barras: hay que ver si el validador o el
  cliente piden un mínimo de historia) y `688825.SS`. Tras 2-3 runs, mirar en `health.json` `problems.failed`, `problems.unit_mismatch` y `run.duration_s`, y en el
  log `v2: … peticiones a Yahoo` (esperado: unas 10 más en el run diario).
* **Tamaños reales**: el `manifest.json` publicado no lo he medido (Pages no es accesible desde aquí). La simulación da 305 KB (50,9 %), cota superior.
* **Que `ROG.SW` no tenga ficheros en Pages** (inferido del log del 19-11, no comprobado).
* La duración del run (+~5 s) es una estimación lineal con 0,46 s por petición; el primer run tras fusionar baja 10 años por símbolo y puede tardar algo más.
* Pendiente de decisión: borrar la fila `ROG.SW` en lugar de dejarla `dormant` (§ 4), y el test de límites de F6 que ya no mide lo que dice (§ 3).
