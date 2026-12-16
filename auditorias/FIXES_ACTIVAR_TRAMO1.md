# Activación del tramo 1: las 99 filas `dormant` pasan a `active` (14-12-2026)

Rama de trabajo desde `main` en `d10ca79`. Nada fusionado, nada lanzado en Actions, nada publicado. El PR lo abre el dueño.

**Lo que se publica cambia con este merge**: en el run siguiente, el feed v2 gana **99 símbolos nuevos** (`s/<SYM>/latest.json`, `manifest.json` y `d/<AAAA>.json` de 10 años cada uno), en `index.json` pasan de `dormant` a `active` con `as_of`, y el dashboard los verá en Explorar. A diferencia del tramo 1 «dormant» (que no cambiaba ningún dato), esto sí. Detalle en § 7.

**⚠ Capacidad (criterio del dueño: avisar al 80 %, no pasar del 90 % sin OK).** `MAX_REGISTRY_SYMBOLS` está en **358 de 400 (89,5 %)**: ya lo estaba con las 99 `dormant` (el tope cuenta todas las filas) y **no cambia** con esta activación, pero sigue por encima del aviso del 80 %. **Quedan 42 filas hasta el tope: un tramo 2 NO cabe sin una decisión del dueño** (subir `MAX_REGISTRY_SYMBOLS` y `MAX_BYTES["manifest"]`; § 3). Lo que SÍ cambia con esta activación: `manifest.json` pasa del 51 % al **71 %** de su tope, las peticiones del run diario suben **+37 %** (268 → 367) y los bytes del sitio al **~50 %** de `MAX_SITE_BYTES`. Ninguno de esos pasa del 80 %.

| # | Qué | Dónde |
|---|---|---|
| 1 | 99 × `"status":"dormant"` → `"status":"active"` (nada más cambia en el registro) | `registry.json` |
| 2 | Pruebas nuevas (15): registro, límites, validador, equivalencia, cada una con control negativo | `tests/test_activar_tramo1.py` |
| 3 | Pruebas anteriores adaptadas como `REQUISITO CAMBIADO` (§ 5) | `tests/test_tramo1.py`, `test_activar_F6.py`, `test_feed_v2.py`, `test_nivel_hot_F1.py` |
| 4 | Capacidad con el banco existente | `auditorias/logs_activar_tramo1/` |
| 5 | Docs: fila del historial, estado de § 5 y recuentos del README | `docs/AMPLIAR_UNIVERSO.md`, `README.md` |

No se ha tocado `scripts/`, ningún workflow ni `.github/`, ningún tope, `tests/privacy_guard.py` ni `tests/test_registry_v2.py` (`git diff --stat d10ca79 -- scripts .github tests/privacy_guard.py tests/test_registry_v2.py` vacío).

## 1. Comandos y salidas en bruto

Entorno: venv con `pip install --require-hashes -r requirements.txt -r requirements-dev.txt`. La línea base se corrió en un worktree aparte de `d10ca79`.

### 1.1 Suite completa y ruff

```
$ python -m pytest -q -p no:cacheprovider            # main d10ca79 (worktree aparte)
2656 passed, 1 warning in 285.01s (0:04:45)

$ python -m pytest -q -p no:cacheprovider            # rama, final
2671 passed, 1 warning in 336.16s (0:05:36)
$ ruff check --select F scripts tests
All checks passed!
```

2656 + 15 (tests nuevos de `tests/test_activar_tramo1.py`) = 2671. El aviso es el de siempre (`DeprecationWarning` de `feedparser`). `ruff check --select F auditorias` da 7 hallazgos **ya presentes en `main`** (scripts de logs de revisiones anteriores); no es el comando pedido y no los he tocado.

### 1.2 Registro: comparación fila a fila con `main`

```
$ git show d10ca79:registry.json > main_registry.json   # y comparación con registry.json de la rama
filas main/rama: 358 358 | orden de símbolos igual: True
raíz igual salvo symbols: True
filas que cambian: 99 | campos distintos: {('status',)} | cambios: Counter({('dormant', 'active'): 99})
ROG.SW: dormant
Counter({('yahoo', 'active'): 339, ('crypto', 'active'): 18, ('yahoo', 'dormant'): 1})
sha256 main: 49bb95d33a7be289d3fec7b580599368665689a81f090ea88e714ad15f774cc3

$ git diff --stat HEAD -- registry.json
 registry.json | 198 +++++++++++++++++++++++++++++-----------------------------   (99 líneas cambiadas, 1 por fila)
```

La misma huella (`49bb95d3…`, sha256 del JSON canónico del registro de `main`) es la `HUELLA_MAIN` de `tests/test_activar_tramo1.py`. La he calculado aquí con `git show`, independiente del test.

### 1.3 Rojo → verde → mutantes

```
# rojo: tests/test_activar_tramo1.py contra el registry.json de main (las 99 siguen dormant)
12 failed, 2 passed        (pasan los 2 que no dependen del registro: la comparación con sitios mínimos y el control de AAPL)

# verde
15 passed

# mutantes sobre el registry.json REAL (se edita el fichero, se corren los tests de registro de test_activar_tramo1 y test_tramo1, se restaura; cmp final = igual)
M1 ROG.SW activa                      -> 11 failed, 7 passed, 6 deselected
M2 PNC (de las 99) sin activar        -> 12 failed, 6 passed, 6 deselected
M3 GOOGL (otra fila) a dormant        -> 10 failed, 8 passed, 6 deselected
M4 ANET a tier hot                    ->  7 failed, 11 passed, 6 deselected
M5 nombre de KKR cambiado             ->  3 failed, 15 passed, 6 deselected
```

Antes de adaptar los tests antiguos, con el registro nuevo fallaron **10**: los 8 de `tests/test_tramo1.py` que fijaban «las 99 son dormant», `test_activar_F6.py::test_limites_antes_y_despues_con_el_mismo_mundo` y `test_feed_v2.py::test_medicion_de_peticiones_y_tamano_con_el_registro_real`. En la suite completa apareció uno más, `test_nivel_hot_F1.py::test_una_jornada_horaria_…`. Los tres últimos no dependían de «dormant» sino de **cuántos runs de alta hacen falta** (§ 5).

### 1.4 Medición (Yahoo simulado; nada medido en Pages ni en Yahoo real)

```
$ V2_MEASURE=1 pytest -s tests/test_activar_tramo1.py -k limites
  peticiones: antes [268, 268, 268] | después [348, 367, 367] ; largas [80, 19, 0] ; manifest.json 427511 B (71.3 %); sitio 56772012 B; ficheros 4124

$ python auditorias/logs_activar_tramo1/capacidad_activar_tramo1.py --ref HEAD     # banco de escala (tests/bench_escala_v2.py), registro real
  salida completa: auditorias/logs_activar_tramo1/capacidad_activar_tramo1.json
  validador (check_site con EXPECT_PREV): 0 errores en los 3 escenarios
```

## 2. Qué demuestra cada prueba y qué NO

Todas con Yahoo y CoinGecko simulados (`tests/v2_world.py`), reloj del 14-12-2026. El «sitio publicado» simulado se construye con el registro de `main` (las 99 `dormant`): 3 runs de alta (240 activos = 3 × 80). A partir de ahí, tres historias desde el mismo sitio y los mismos relojes: **antes** (registro de `main`), **después** (registro activado: run 1, run 2, run 3) y un control negativo.

| Prueba | Demuestra | NO demuestra |
|---|---|---|
| (a) `test_el_registro_real_activa_las_99_…` (huella) | las 99 `active`, `ROG.SW` `dormant` y **ningún otro byte lógico** del registro distinto de `main` (filas, orden, campos, lista de la raíz) | que la huella esté bien calculada si alguien la recalcula sobre un registro ya estropeado (por eso § 1.2, con `git show`, es independiente) |
| (a) `…conservan_tier_divisa_unidad_y_anotacion…`, `…exactamente_99_filas_cambian…`, `…sonda_por_defecto…` | las 99 siguen `warm`/`yahoo`/`currency`/`fail_streak 0`/anotación `{lista: null}`; la única no activa es `ROG.SW`; la sonda por defecto ya solo vería `ROG.SW`; `registry_problems` vacío | — |
| (a) 4 controles negativos en memoria | se ponen en rojo con: `ROG.SW` activa, una de las 99 sin activar, una fila de más, un cambio de tier/divisa/nombre/rango/orden/lista de la raíz, otra fila a `dormant` | — |
| (b) `test_limites_registro_cupo_y_alta_en_dos_runs…` | 358 ≤ 400 (margen **42**); cupo 80 por run → `ceil(99/80)` = 2; **run 1: 80 descargas largas, todas de las 99; run 2: las 19 restantes, ninguna repetida; run 3: ninguna**; `backfilled` = 80/19/0, `deferred` = 19/0/0, `failed` = 0; sin activar no hay ninguna descarga larga; **peticiones extra respecto a no activar: +80, +99, +99**; `ROG.SW` nunca se pide; pico de 367 peticiones × 0,46 s ≈ 169 s < 25 % del presupuesto de 780 s; `budget_exhausted`, `yahoo_abandoned` y 429 a cero; manifest < 80 %, sitio < 80 % | tiempos ni tamaños reales: 0,46 s/petición es el valor medido el 19-11 (estimación, no medida de este test) y la serie sintética lleva 6 decimales (cota superior) |
| (b) `…el_run_1_publica_80_de_las_99_…` | en el índice: hoy las 99 `dormant` / `as_of` null; tras el run 1, 80 `active` con `as_of` y 19 aún sin datos; tras el run 2, las 99; `ROG.SW` sigue `dormant`, sin carpeta | — |
| (b) `…lanzados_dos_veces_seguidas…` | el run 2 lanzado **una hora** después del 1 baja exactamente las 19 aplazadas, no vuelve a pedir ninguna de las 80 (son `warm` y aún no tocan) y el validador lo acepta | que Yahoo no dé 429 con 80 descargas de 10 años seguidas |
| (c) `test_validador_acepta_el_sitio…` | `sanity_check_v2.check_site` da **0 errores** con el registro activado en los 3 momentos: el sitio de hoy visto con el registro nuevo, tras el run 1 (con sitio anterior y `expect_prev=True`) y tras el run 2 (y tras el 3). Los avisos son los esperados (ver § 6) | que el validador del workflow real (job `publish`, con el sitio descargado de Pages) vea lo mismo |
| (d) `test_los_simbolos_anteriores_publican_exactamente_lo_mismo…` | en los 3 runs, para todo lo que **no** es de las 99 (más de 2.000 ficheros `s/**`, `crypto`, `macro`, `news`): mismos ficheros, **mismos bytes**; filas del índice, entradas de `health.json`, huellas de `manifest.json` y de los trozos de `manifest-root.json` de los símbolos anteriores idénticas. Lo único distinto: lo de las 99 y los 4 globales (índice, salud, manifiestos) | que Yahoo real sirva lo mismo; solo que el código no altera lo de los anteriores |
| (d) control negativo con AAPL ×1,3 | la misma comparación **da rojo** (`distinto: s/AAPL/…`, y cambia su huella en `manifest.json`) | — |
| (d) control con sitios mínimos | detecta por separado: un byte distinto, un fichero de más, una fila del índice cambiada, un estado de `health` cambiado, una huella distinta; y deja pasar lo que es de las 99 | — |

**Qué prueba podría repetir el mismo error que el código**: `TRAMO1` (la lista de 99) la importo de `tests/test_tramo1.py`, escrita en el tramo 1 y fijada allí con la huella del registro de entonces. Si un símbolo estuviese mal en los dos sitios, estas pruebas no lo verían. Lo cruza § 1.2: `git show` + comparación fila a fila da exactamente 99 filas con `status` distinto y el mismo conjunto.

**Qué NO se comprueba sin el feed real**: Yahoo real (429, barras repetidas, OTC, símbolos con poco histórico: `SNDK`, `GEV`, `PBR-A`, `BN`/`BAM` tienen el riesgo ya anotado en `FIXES_TRAMO1.md` § 4, aunque la sonda del 14-12 los dio OK); el tiempo real del run; los tamaños reales de Pages; que el validador del workflow acepte el sitio real; el comportamiento del disparador externo cada ~60 min. La sonda del 14-12 **no la he visto**: la información («100 símbolos, 99 OK, 1 EMPTY: `ROG.SW`; nombre, bolsa, EQUITY y divisa coherentes») es la del encargo; desde aquí no hay acceso a Yahoo ni a los logs de Actions.

## 3. Capacidad (con el banco `tests/bench_escala_v2.py`, registro real)

Método: `auditorias/logs_activar_tramo1/capacidad_activar_tramo1.py` (el de `logs_tramo1`, con tres escenarios: sin las 99, `main` con las 99 `dormant` y la rama con las 99 `active`). Yahoo simulado con todos los decimales (cota superior en bytes), red bloqueada, run de alta + run diario con el cupo real de 80 + validador real.

| Medida | Tope | Antes del tramo 1 (259) | `main` hoy: 99 `dormant` (358) | **Con las 99 activas (358)** | Medido / inferido |
|---|---|---|---|---|---|
| Filas del registro | 400 (`MAX_REGISTRY_SYMBOLS`) | 259 (65 %) | 358 (89,5 %) ⚠ | **358 (89,5 %) ⚠ > 80 %**; **margen: 42 filas** | medido |
| Yahoo activos | — | 240 | 240 | **339** | medido |
| `manifest.json` | 600.000 B | 305.421 (51 %) | 305.421 (51 %) | **427.609 (71 %)**; ×1,40 | medido (banco) |
| `manifest-root.json` | 600.000 B | 24.313 (4 %) | 24.313 (4 %) | 33.954 (6 %) | medido (banco) |
| `index.json` | 120.000 B | 36.877 (31 %) | 50.015 (42 %) | 50.708 (42 %) | medido (banco) |
| `health.json` | 200.000 B | 30.455 (15 %) | 36.037 (18 %) | 42.670 (21 %) | medido (banco) |
| Ficheros del sitio | 12.000 | 2.936 (24 %) | 2.936 (24 %) | 4.124 (34 %) | medido (banco); en real ≈ +1.030 (~10,4 por símbolo `warm`): inferido |
| Bytes del sitio | 120 MB | 42,4 MB (35 %) | 42,4 MB (35 %) | 59,5 MB (**50 %**) | medido (banco, cota superior); en el test de límites 56,8 MB (47 %); en real ≈ 48 MB (~40 %): inferido |
| Peticiones a Yahoo, run diario (hot + warm) | sin cuota publicada | 268 | 268 | **367 (+37 %)** | medido (llamadas del generador) |
| Peticiones, run 1 de alta (80 largas) | — | — | — | 348 (+80) | medido (test de límites) |
| Duración del paso «Build feed v2», run diario | presupuesto Yahoo 780 s | ~123 s | ~123 s | **~170 s (+37-40 %)**, ~22 % del presupuesto | inferido: +99 × 0,46 s/petición (medido en real el 19-11) |
| Alta de las 99 | 80 descargas largas por run | — | — | 2 runs (80 + 19) | medido en simulación |
| Aviso propio del validador (≥ 50 % de un tope) | — | manifest 51 % | manifest 51 % | manifest **71 %** y registro 90 % | medido; salta ya hoy |

**Lo que hay que tener presente:**

* **El registro queda a 42 filas del tope (400).** Un tramo 2 de tamaño parecido (~99 filas) **no cabe**. Requiere antes una decisión de código del dueño (ya estudiada en `FIXES_FEED_REINTENTO_ESCALA.md`): `MAX_REGISTRY_SYMBOLS` 400 → 600 y `MAX_BYTES["manifest"]` 600 → 900 KB. Con 358 filas activas el manifest va al 71 %; con ~457, ya pasaría del 90 % del suyo y del 100 % en filas. En esta sesión no se ha tocado ningún tope.
* El validador seguirá sacando su `::warning::` de «topes por encima del 50 %» con la recomendación de pasar el cliente al manifiesto por trozos (formato 2). No bloquea.
* Lo que sube más es el **manifest** (+40 %), no el registro: cada símbolo añade ~1,3 KB al `manifest.json` de formato 1.

## 4. Ficheros tocados

Sin cambios de código de producción: solo registro, tests, docs y un script de medición.

```
$ git diff --stat d10ca79      # (más los ficheros nuevos: tests/test_activar_tramo1.py, auditorias/logs_activar_tramo1/*, este informe)
 README.md                  |   6 +-
 docs/AMPLIAR_UNIVERSO.md   |   7 +-
 registry.json              | 198 ++++++++++++++++++++++-----------------------
 tests/test_activar_F6.py   |   3 +
 tests/test_feed_v2.py      |  10 ++-
 tests/test_nivel_hot_F1.py |   4 +-
 tests/test_tramo1.py       |  37 ++++++---
 7 files changed, 147 insertions(+), 118 deletions(-)
```

Salidas en bruto guardadas en `auditorias/logs_activar_tramo1/`: `comparacion_registro.txt` (§ 1.2), `rojo_y_mutantes.txt` (§ 1.3), `suite_y_ruff.txt` (§ 1.1) y `capacidad_activar_tramo1.json` (§ 3; la genera `capacidad_activar_tramo1.py`).

## 5. Tests anteriores cambiados a propósito (`REQUISITO CAMBIADO`)

Todos llevan la marca y el valor anterior anotado. Ninguna otra aserción se relaja.

| Test | Antes | Ahora |
|---|---|---|
| `test_tramo1.py::problemas_tramo1` | las 99 `dormant` | las 99 `active` (mismo resto: `yahoo`/divisa del sufijo/`currency`/`warm`/0/rango `null`); el registro de `main` + las 99 sigue fijado con la huella anterior |
| `test_tramo1.py::test_tamano_y_conjunto_exacto_de_dormant` | no activas == las 99 + `ROG.SW` | no activas == `[ROG.SW]` **y** las 99 `active` |
| `test_tramo1.py::test_la_sonda_por_defecto_prueba_las_99_y_rog_sw` | `select(real) == [ROG.SW] + 99` | `select(real) == [ROG.SW]` y, **con las 99 devueltas a `dormant`, exactamente `[ROG.SW] + 99`** (igual de estricto) |
| `test_tramo1.py::test_control_negativo_una_fila_activada` → `…_una_fila_sin_activar` | ANET a `active` falla | ANET sigue `dormant` falla (mismo mutante, invertido) |
| `test_tramo1.py` e2e (2 tests) | filas tal cual (eran `dormant`) | las 99 devueltas a `dormant` en memoria: el mecanismo `dormant` se sigue comprobando igual; el control negativo deja `ANET` `active` y el resto `dormant` |
| `test_activar_F6.py::_sitio_de_main` | `rows` tal cual | las 99 devueltas a `dormant` en los dos lados, para que el test siga midiendo **solo** la activación F6 (+10 peticiones, −1 de `ROG.SW`, +12 ficheros por símbolo) |
| `test_feed_v2.py::test_medicion_de_peticiones_…` | 3 runs de alta | **5** (339 activos / 80 = 5 runs: 80+80+80+80+19); los índices de los runs «solo hot» pasan de 3/5 a 5/7; se añade una aserción: la última alta es el resto (19) |
| `test_nivel_hot_F1.py::test_una_jornada_horaria_…` | 3 runs de alta | **5**; con 3, el primer run de la jornada seguía dando de alta los 19 últimos (369 peticiones > 367) y no medía el régimen |

Los dos últimos cambios no son «filas que eran `dormant`»: son consecuencia directa y buscada del cupo de 80 con 99 símbolos más. No se ha relajado ninguna cota (`≤ 2 × hot + warm`, `solo hot` sin descargas largas, el cupo reparte el alta).

## 6. Decisiones y supuestos (con su postura contraria)

| Decisión / supuesto | Por qué | Postura contraria |
|---|---|---|
| Activar las **99 de una vez** | lo pide el encargo; la sonda dio las 99 OK; el cupo ya reparte el alta en 2 runs | activar por mitades (80 + 19) en dos PR: no aporta nada, el cupo ya lo hace solo y cada PR cuesta un merge |
| **`ROG.SW` no se toca** (sigue `dormant`) | la sonda dio `EMPTY` y la fila ya estaba retirada | borrarla (decisión pendiente desde F6, sin cambios) |
| **`warm` para las 99, sin cambiar** | lo pide el encargo; cada una cuesta 1 petición al día | `cold` ahorraría ~99 peticiones diarias a costa de precios con hasta una semana de retraso en acciones grandes |
| La lista `TRAMO1` de los tests sale de `test_tramo1.py` | una sola fuente de verdad dentro de los tests | duplicarla: más a prueba de un error común, pero dos listas de 99 que mantener. Lo cruza § 1.2 |
| 0,46 s/petición para estimar duración | valor medido en real el 19-11 | el run 1 baja 80 series de **10 años** (más bytes y más tiempo por petición que una diaria de 1 mes): puede tardar más de los ~160 s de la cuenta |
| **Umbral de alerta del 10 %** (`UNPUBLISHED_ALERT_FRACTION`) | tras el run 1 quedan 19 sin publicar de 357 activos = 5,3 %, solo `::warning::`. En el simulador sale 35 de 357 (9,8 %) por 16 criptos que el CoinGecko falso no lista; en real están listadas | si en el run 1 fallasen ~17 símbolos más (429 sostenido, símbolos con 404), se cruzaría el 10 % y saltaría la **alerta a Healthchecks** (`/fail` con «degraded»); el sitio se publica igual. No es un error: es el aviso funcionando |

Corrección durante el trabajo: mi primera expectativa del validador esperaba la frase «99 de N … sin publicar» en el run 1 y no en el sitio de hoy; el simulador tiene una base de 16 criptos `not_listed` que cuenta como «sin publicar». Reescribí el test para medir **lo que añade el tramo 1 sobre esa base** (n₀−n₂ = 99, n₁−n₂ = 19), no el valor absoluto.

## 7. Qué cambiará en lo publicado (tras fusionar, en los runs siguientes)

**Cambiará** (GitHub Pages, feed v2):

* **Ficheros nuevos**: hasta ~1.190 en el banco (~10-12 por símbolo): `s/<SYM>/latest.json`, `s/<SYM>/manifest.json` y `s/<SYM>/d/<AAAA>.json` para cada año con barras (10 años, `HISTORY_YEARS`). Habrá menos en los que cotizan desde hace poco (`SNDK`, `GEV`). Ninguno lleva `i.json`: son `warm`.
* **Modificados**: `index.json` (las 99 pasan de `dormant`/`as_of: null` a `active` con `as_of`, según el run: 80 tras el primero, 99 tras el segundo), `health.json`, `manifest.json` y `manifest-root.json`.
* **El dashboard** los verá en Explorar (vienen del índice y de su `latest.json`).
* Avisos esperables en el log del validador: «topes por encima del 50 %» (manifest ≈ 71 %, registro 90 %) y, tras el run 1, «19 símbolos sin publicar en este run (detalle en health.json)».
* Coste: +99 peticiones al día en el run diario (+37 %) y +99 × ~150 KB (~15 MB) de sitio.

**NO cambiará**: ningún dato de ningún símbolo anterior (§ 2 (d): byte a byte en el simulador); `index.json.lists` (la lista del top 50 no cambia; el tramo 1 no se publica como lista); `crypto/latest.json`, `macro.json`, `news.json`; el feed v1 (rama `data`, `data.json`); el payload personal (Supabase).

## 8. Pasos de Alex

1. **Fusionar** la rama (squash, **sin** `Co-authored-by`).
2. **Run 1** — Actions → «Publish feed v2» → Run workflow en `main` (todas las casillas sin marcar). Lanzar el run solo cuando no haya otro en curso (el workflow ya serializa: no hay dos a la vez).
   * Esperar a que termine **y se despliegue** (jobs `fetch`, `publish` y despliegue en verde).
   * Log, paso «Build feed v2» (la última línea `v2:`): esperado **`358 en el registro, N tocaban, N actualizados, 0 fallidos, 19 aplazados, 80 con descarga larga; ~348 peticiones a Yahoo`** (N depende de la hora y de cuántos `warm` tocan). Si «aplazados» es mayor que 19, o «fallidos» ≠ 0, mirar qué símbolos (el log lista los `!`).
   * `health.json` (`run`): `yahoo_rate_limited` = **0**, `yahoo_abandoned` = **false**, `budget_exhausted` = **false**, `duration_s` (esperado ~170-250 s); `counts.backfilled` = 80, `counts.deferred` = 19, `counts.failed` = 0; `problems.unit_mismatch` = `{}` y `problems.suspect` vacío. `counts.published` ≈ 320.
3. **Run 2** — **dentro de los 40 min del run 1 hay que marcar `force`** (input «force»; **no** `force_all`, que cuesta 1,5× las peticiones). Si no, la **puerta de frescura** (`freshness_gate.py`) ve un feed de menos de 40 min y el run termina en verde en segundos sin hacer nada. Alternativa: esperar a que pasen 40 min (o a que el disparador externo cada ~60 min lo lance solo).
   * Log: `19 con descarga larga`, `0 aplazados`, `0 fallidos`, `~367 peticiones` (en un run lanzado enseguida, menos: solo tocan las 19 más los `hot`).
   * `health.json`: `counts.backfilled` = 19, `deferred` = 0, `failed` = 0, `counts.published` = el total de Yahoo activos (339) y `yahoo_rate_limited` = 0.
4. **Después, 2-3 runs programados** sin intervención. Mirar en `health.json`: `run.duration_s` (~170 s en el run diario), `yahoo_rate_limited` = 0, `problems.failed`, `problems.unit_mismatch`, `problems.suspect` y `frozen` de los 99 (especialmente los que tienen poco histórico), y que el aviso de holgura del manifest siga en ≈ 71 %.
5. **La activación se considera cerrada cuando**: (i) tras el run 2, `counts.published` = 339 y `deferred` = 0; (ii) `index.json` lista las 99 `active` con `as_of` y `ROG.SW` `dormant`; (iii) 2-3 runs programados seguidos con `yahoo_rate_limited` = 0, sin `failed`/`unit_mismatch`/`suspect` nuevos de las 99; (iv) el dashboard las muestra en Explorar; (v) el manifest sigue ≤ ~71 % y la duración ≈ 170 s.
6. **Si algo sale mal**: una fila concreta con problemas se devuelve a `"status":"dormant"` en otro PR (como `ROG.SW`): deja de pedirse y de publicarse; los ficheros ya publicados no se borran solos. Si fuese un 429 sostenido, el generador abandona Yahoo, arrastra lo pendiente y el siguiente run continúa.
7. **Antes de un tramo 2**: decidir la subida de topes (§ 3). No se puede añadir sin ella.

## 9. Barrido de privacidad

Sobre todo el diff `d10ca79..HEAD` (líneas añadidas del registro, tests, docs y README) más los ficheros nuevos (tests, logs de medición y este informe), con las funciones de `tests/privacy_guard.py` y expresiones regulares (1.010 líneas), y sobre los mensajes de commit:

* ISIN con la ventana `IE…` del guardián: **0**; ISIN genérico (2 letras + 9 alfanuméricos + dígito): **0**; ids de ficha (`/products/<n>`): **0**.
* Claves y tokens (`sb_`, `eyJ…`, `ghp_`, `sk-`, `api_key`, `secret`, `token`, `Bearer`): **0**. URL de Supabase: **0** (la palabra «Supabase» aparece solo en la frase «el payload personal (Supabase) no cambia», como en informes anteriores). Correos: **0**.
* Huellas de los proxies y de la lista cripto del dueño (`PROXY_HASHES`, `CRYPTO_HASHES`): **0**.
* Atribuciones automáticas a herramientas o modelos: **0** (solo la palabra «Co-authored-by» del paso de fusión, que es la instrucción del dueño).
* La única URL es `https://example.com/` de un mutante de test (ya en los tests de F6 y del tramo 1). Los 99 símbolos son los ya públicos en `main`; no se añade ningún símbolo ni nombre nuevo al registro.
* `tests/privacy_guard.py` y `tests/test_registry_v2.py::test_el_registro_publico_no_lleva_nada_del_dueno` sin tocar y en verde (suite completa: 2671 passed).

## 10. Lo no probado y pendiente

* **Yahoo real**: que las 80 descargas de 10 años del run 1 salgan sin 429; cuánto tardan; que ninguna de las 99 salga `FROZEN` o con barras repetidas.
* **Duración real** del run 1 (el cálculo de ~170 s es del run diario, no del de alta).
* **Tamaños reales** en Pages: el banco da cota superior; el real debería ser algo menor.
* **El cliente** (dashboard) con 339 símbolos de Yahoo en `manifest.json` (formato 1, ~428 KB): la recomendación del validador de pasar al formato 2 sigue en pie.
* Pendiente de decisión del dueño (sin cambios): borrar la fila `ROG.SW`; subir topes antes de un tramo 2.
