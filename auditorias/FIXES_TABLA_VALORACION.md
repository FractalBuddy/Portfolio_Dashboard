# FIXES — tabla de valoración (D-01 / D-01b), aviso honesto (D-03) y fund-lag sin cron (D-06)

Rama `claude/valuation-table-diagnostics-h9fzv4`, base `main` en `2974656`. Origen: `auditorias/REVISION_COMPLETA_DIC2026.md` (rama
`claude/portfolio-dashboard-audit-dic2026-t9e8nw`, commit `3fafbc3`), §3 (recomendaciones 1–3), §2.3 (D-03) y §7 (D-06).
Esta sesión **no intenta arreglar a Yahoo**: da visibilidad del motivo, un reintento que de verdad pide otra vez y un aviso que no mienta.
No se ha fusionado nada; no se ha tocado `claude/fix-revision-publico`, ni la rama `probe-data`, ni Dependabot, ni el repo privado.

Commits (uno por punto, más un arreglo de aislamiento de tests que salió en la suite completa):

| commit | punto |
|---|---|
| `af1d4c8` | 1 — motivo por símbolo, diagnóstico HTTP una vez por run, resumen de run |
| `5576477` | 2 — reintento que pide de verdad; 429 de la tabla contado para el abandono |
| `f2e0d88` | 3 — aviso de la tabla contra perfiles frescos; Info → `/log`, Alert → `/fail` solo cuando toca |
| `2dff769` | 4 — `fund-lag.yml` sin cron (comentado, reversible) |
| `651e609` | tests: estado conocido de `hide_exceptions` (la suite completa falló en el primer intento, ver §1.6) |

Todos los logs en bruto están en `auditorias/logs_tabla_valoracion/`. Entorno: Python 3.13.18 (el CI usa 3.14), dependencias de
`requirements.txt` + `requirements-dev.txt` con `--require-hashes` (yfinance **1.7.0**, ruff 0.17.3). Sin red a Yahoo ni a Healthchecks.

---

## 1. Comandos y salidas en bruto

### 1.0 Línea base (`main` sin cambios) y reproducción de §3.2 de la revisión

```
$ python -m pytest -q -p no:cacheprovider          # log: pytest_base_main.log
2463 passed, 1 warning in 269.65s (0:04:29)
```
Aviso honesto: este run arrancó con el árbol de `main` y yo empecé a editar `scripts/fetch_market_data.py` cuando ya llevaba ~3 min (los
módulos ya estaban importados). Da el mismo número que la revisión de diciembre (2463), pero no es una ejecución «en frío» sobre un
checkout limpio.

Banco sin red con el código **real** de yfinance 1.7.0 (`Ticker`, `Quote`, caché `lru_cache` de `YfData.cache_get`); solo se sustituye
`YfData.get` (la petición HTTP) por un enrutador que cuenta peticiones (`tests/yf_tabla_fakes.py`, `tests/bench_tabla_valoracion.py`).
El tiempo es **virtual** (suma de `time.sleep`, sin latencia de red).

```
$ python tests/bench_tabla_valoracion.py            # ANTES (main) — bench_antes.log
escenario              peticiones_tabla  _valuation  429_contados  espera_s  stderr
ok_200                 1                 True        0             0.21      ['  ~ SYN: capitalización de info (...) != tabla de valoración (...): se usa la tabla']
vacio_200              1                 False       0             1.9       []
sin_marketcap_200      1                 False       0             2.02      []
sin_nucleo_200         1                 False       0             1.34      []
crumb_401_json         1                 False       0             1.99      []
html_200               1                 False       0             1.79      ['Failed to fetch valuation measures: Expecting value: line 1 column 1 (char 0)']
429                    1                 False       0             1.92      ['Failed to fetch valuation measures: Too Many Requests. Rate limited. Try after a while.']
timeout                1                 False       0             1.67      ['Failed to fetch valuation measures: ']
vacio_200 -> ok_200    1                 False       0             1.98      []

30 acciones, tabla OK: peticiones a Yahoo (contador del feed) 60, peticiones reales a la tabla 30, espera virtual 27.9 s
30 acciones, tabla vacía: peticiones a Yahoo (contador del feed) 90, peticiones reales a la tabla 30, espera virtual 69.0 s
    valuation table (...): 0 of 30 fresh profiles  <-- the rest use Ticker.info figures, which can be wrong for ADRs
```
Reproduce D-01b: `peticiones_tabla = 1` en todos los casos; `vacio_200 -> ok_200` no se recupera nunca (el «reintento» no pide nada);
el 429 no se cuenta (`429_contados = 0`). Dato nuevo: el contador del propio feed (`_YF_REQS`, el que alimenta el ritmo) ya contaba
**90** en el caso vacío — el reintento inútil se «pagaba» en ritmo y espera sin hacer ninguna petición.

```
$ python tests/bench_tabla_valoracion.py            # DESPUÉS (rama) — bench_despues.log (líneas del diagnóstico abreviadas)
escenario              peticiones_tabla  _valuation  429_contados  espera_s  stderr
ok_200                 1                 True        0             0.22      ["  tabla de valoración (diagnóstico, 1 por run, SYN): HTTP 200; claves ['timeseries']; timeseries: claves ['error', 'result'], result: 9 elementos; caché: sí", ...]
vacio_200              2                 False       0             2.01      [diagnóstico "... result: 0 elementos; caché: sí", '  ! tabla de valoración SYN: vacía / vacía: se usan las cifras de info']
sin_marketcap_200      2                 False       0             2.04      [..., '  ! tabla de valoración SYN: sin Market Cap / sin Market Cap: se usan las cifras de info']
sin_nucleo_200         2                 False       0             1.93      [..., '  ! tabla de valoración SYN: sin medida núcleo / sin medida núcleo: se usan las cifras de info', ...]
crumb_401_json         2                 False       0             1.97      ["  ... HTTP 401; claves ['finance']; finance: claves ['error', 'result'], result: NoneType; caché: sí", '  ! tabla de valoración SYN: vacía / vacía: ...']
html_200               2                 False       0             1.82      ['  ... HTTP 200; cuerpo no JSON; caché: sí', '  ! tabla de valoración SYN: excepción:JSONDecodeError / excepción:JSONDecodeError: ...']
429                    1                 False       1             0.49      ['  ... sin respuesta (excepción:YFRateLimitError)', '  ! tabla de valoración SYN: excepción:YFRateLimitError: se usan las cifras de info']
timeout                2                 False       0             2.12      ['  ... sin respuesta (excepción:TimeoutError)', '  ! tabla de valoración SYN: excepción:TimeoutError / excepción:TimeoutError: ...']
vacio_200 -> ok_200    2                 True        0             1.23      [diagnóstico "... result: 0 elementos; caché: sí", ...]

30 acciones, tabla OK: peticiones a Yahoo (contador del feed) 60, peticiones reales a la tabla 30, espera virtual 28.3 s
    tabla: 30/30 (vacías 0, sin cap 0, sin núcleo 0, excepciones 0)
30 acciones, tabla vacía: peticiones a Yahoo (contador del feed) 90, peticiones reales a la tabla 60, espera virtual 68.8 s
    tabla: 0/30 (vacías 30, sin cap 0, sin núcleo 0, excepciones 0)
```

### 1.1 Punto 1 — rojo → verde → control negativo

```
$ python -m pytest -q -p no:cacheprovider tests/test_tabla_valoracion_D01.py         # P1_rojo.log (código de main)
14 failed, 1 passed in 0.47s      (el que pasa es el caso negativo «tabla buena no imprime motivo»)

$ python -m pytest -q -p no:cacheprovider tests/test_tabla_valoracion_D01.py tests/test_fetch_market_data.py tests/test_privacidad_isin.py   # P1_verde.log
127 passed in 4.35s
barrido: 10 ficheros revisados, 0 con coincidencias
```
Control negativo (`P1_control_negativo.log`; cada mutante se aplica, se pasa D01 + test_fetch_market_data y se restaura):

| mutante | resultado |
|---|---|
| `hide_exceptions` sin `finally` (no se restaura) | 1 failed + 15 errors (teardown) |
| sin `hide_exceptions = False` (excepciones tragadas, como antes) | 6 failed |
| diagnóstico en cada símbolo | 4 failed |
| diagnóstico con parámetros distintos (petición extra) | 2 failed |
| diagnóstico imprime el cuerpo | 5 failed |
| «sin Market Cap» y «sin medida núcleo» confundidos | 3 failed |

### 1.2 Punto 2 — rojo → verde → control negativo

```
$ python -m pytest -q -p no:cacheprovider tests/test_tabla_valoracion_D01.py -k P2      # P2_rojo.log (con P1 ya hecho)
6 failed, 1 passed, 15 deselected in 0.44s
$ python -m pytest -q -p no:cacheprovider tests/test_tabla_valoracion_D01.py tests/test_fetch_market_data.py      # P2_verde.log
120 passed in 4.31s
barrido: 15 ficheros revisados, 0 con coincidencias
```

| mutante (`P2_control_negativo.log`) | resultado |
|---|---|
| solo `Ticker` nuevo, sin vaciar la lru | 5 failed (la petición no se repite) |
| solo vaciar la lru, mismo `Ticker` | 4 failed (la caché del `Quote` devuelve la vacía) |
| un 429 de la tabla no se cuenta | 4 failed |
| un 429 de la tabla se reintenta | 2 failed |
| `hide_exceptions` sigue a `True` (rama `except` muerta) | 11 failed |

### 1.3 Punto 3 — rojo → verde → control negativo

```
$ python -m pytest -q -p no:cacheprovider tests/test_tabla_valoracion_D03.py           # P3_rojo.log (sanity_check de main)
9 failed in 0.99s
### rojo: workflow de main (sin --info-out / Collect info / /log)
5 failed, 2 passed, 10 deselected in 0.58s
$ python -m pytest -q -p no:cacheprovider tests/test_tabla_valoracion_D03.py tests/test_tabla_valoracion_D01.py tests/test_sanity_check.py \
    tests/test_fetch_market_data.py tests/test_workflows.py tests/test_extra_D.py tests/test_nav_chain.py                # P3_verde.log
660 passed in 44.55s
barrido: 22 ficheros revisados, 0 con coincidencias
```

| mutante (`P3_control_negativo.log`, cada uno con D03 + sanity_check + workflows + extra_D) | resultado |
|---|---|
| comparar con todas las acciones (incluye reutilizados), como antes | 1 failed |
| el 1.er run con tabla baja ya es Alert (correo) | 6 failed |
| no mirar el run anterior (nunca «2 seguidos») | 2 failed |
| perfiles reutilizados no avisan por correo | 2 failed |
| `--info-out` no se escribe | 2 failed |
| el latido manda el informativo a `/fail` | 3 failed |
| el latido sin `\|\|` (un fallo de `/log` lo tumba) | 1 failed |
| `health.profiles` sin `fresh`/`reused` | 1 failed |

### 1.4 Punto 4 — rojo → verde → control negativo

```
$ python -m pytest -q -p no:cacheprovider tests/test_fund_lag_workflow.py      # P4_rojo.log (fund-lag.yml de main)
2 failed, 25 passed in 1.11s
$ python -m pytest -q -p no:cacheprovider tests/test_fund_lag_workflow.py tests/test_workflows.py tests/test_workflows_F1.py \
    tests/test_workflows_H4.py tests/test_extra_D.py tests/test_fund_lag_run.py tests/test_fund_lag_git.py
509 passed in 37.82s
$ python -m pytest -q -p no:cacheprovider tests/test_fund_lag_workflow.py      # P4_verde.log
27 passed in 0.71s
barrido: 27 ficheros revisados, 0 con coincidencias
```
Controles negativos (`P4_control_negativo.log`): cron descomentado → 2 failed; cron borrado en vez de comentado → 1 failed; sin el
porqué → 1 failed. `ci.yml` no exige el cron de fund-lag (ningún test de `test_workflows*` ni `test_extra_D` lo pedía; D45 solo mira
permisos y timeouts, que no cambian).

### 1.5 Barrido de privacidad (antes de cada commit)

`auditorias/logs_tabla_valoracion/barrido_privacidad.py`: usa las funciones de `tests/privacy_guard.py` (ISIN `IE`, id de ficha, `0P`,
huellas de la lista privada) y añade URL de Supabase/Healthchecks, JWT, claves `sb_`/rol de servicio e ISIN de cualquier país con dígito de
control válido, sobre cada fichero cambiado respecto a `main` y las líneas añadidas. Imprime solo fichero y número. Resultados: 0
coincidencias en los 5 commits (líneas `barrido:` de los logs `P*_verde.log`). Control negativo del propio barrido: un fichero temporal
con un subdominio `*.supabase.co` inventado → `COINCIDENCIAS ...: {'supabase_url': 1}`, `exit=1` (no versionado). El primer intento casaba
consigo mismo (la clave del diccionario); se renombró. Más `tests/test_privacidad_isin.py` en verde (14 passed).

### 1.6 Suite completa de la rama

Primer intento (HEAD `2dff769`, log `suite_completa_rama_intento1_fallido.log`):
```
1 failed, 2501 passed, 1 warning, 22 errors in 254.46s (0:04:14)
exit=1
```
Causa: `tests/test_fund_probe_core.py` (sonda de fondos) deja `yf.config.debug.hide_exceptions = False` **a propósito** en el proceso
(`scripts/fund_probe.py:186`) y mi fixture exigía `True` al acabar. No es un fallo del código (cada script corre en su proceso), sí de
aislamiento de mis tests. Arreglo `651e609`: el fixture fija `True`, lo devuelve como estaba y sigue exigiendo que `fetch_market_data` no lo
deje cambiado. Rojo/verde/control en `fix_aislamiento_hide_exceptions.log`:
```
### rojo: versión commiteada (HEAD) del test, tras test_fund_probe_core en el mismo proceso
1 failed, 66 passed, 22 errors in 0.72s
### verde: fixture que fija el estado conocido y lo devuelve
67 passed in 0.53s
### control negativo: sigue cazando que fetch_market_data deje hide_exceptions cambiado (finally quitado)
1 failed, 66 passed, 20 errors in 0.60s
```
Segundo intento (log íntegro `suite_completa_rama.log`; 2463 de `main` + 39 nuevos: 22 de D01 y 17 de D03; los 2 de fund-lag sustituyen a 2):
```
$ git rev-parse HEAD
651e60905fb304cbf1f7142b508fa9f210f3d18c
$ python -m py_compile scripts/*.py tests/*.py
exit=0
$ ruff check --select F scripts tests
All checks passed!
exit=0
$ time python -m pytest -q -p no:cacheprovider
2502 passed, 1 warning in 262.28s (0:04:22)
real	4m22.894s
exit=0
```

---

## 2. Qué demuestra cada prueba y qué NO

**Punto 1.** Demuestra: con yfinance 1.7.0 real (Quote y lru reales), cada símbolo sin tabla deja UNA línea con el motivo en clase cerrada,
sin cuerpo ni el mensaje que yfinance tragaba; `hide_exceptions` vuelve a su valor aunque la llamada lance; el diagnóstico sale una vez
por run, sin valores (ni crumb, cookies, cabeceras, `asOfDate`, `reportedValue`) y **sin petición extra** (el contador de peticiones no
sube: es un acierto de la lru). NO demuestra: qué devuelve Yahoo de verdad (el banco fabrica las respuestas); que el `_make_request` real
no haga una 2.ª petición interna ante un ≥ 400 (el banco sustituye `YfData.get` entero, así que «peticiones» = llamadas a `get`, no
peticiones HTTP: con un 401 real yfinance hace **2** HTTP por llamada, la normal y la de la otra estrategia de cookie).

**Punto 2.** Demuestra: el 2.º intento hace una petición real (`peticiones_tabla` 1 → 2) y recupera la tabla si la 2.ª respuesta es buena;
hacen falta **las dos cosas** (Ticker nuevo y lru vacía): con una sola, la petición no se repite (mutantes). Un 429 de la tabla llega a la
rama `except`, se cuenta y, a los 6 (tope total), Yahoo se abandona para el resto del run; sin 429 no se abandona nada. NO demuestra que
un reintento ~1 s después sirva contra Yahoo real: si el vacío de Yahoo dura todo el run (H1 de la revisión: «todo o nada por run»), el
reintento cuesta 30 peticiones y no recupera nada. Eso solo lo dirá el log de los próximos runs (línea `tabla: N/30` y el diagnóstico).

**Punto 3.** Demuestra los cuatro casos pedidos, cada uno con lo que NO debe pasar: reutilizados → Alert con lo medido y sin culpar a
yfinance; fresco con tabla vacía en 1 run → Info y **ningún** Alert (ni con feed anterior sano ni sin anterior); 2 runs seguidos → Alert,
y no si el anterior estaba bien o es de antes del cambio; sano → nada. Y que el Info llega a `--info-out` y no a `--alerts-out`, que el
latido lo manda a `/log` y luego hace el ping OK (no `/fail`), y que un fallo del `/log` no tumba el latido. NO demuestra cómo pinta
Healthchecks un `/log` real (no hay red); ni que el cliente privado tolere las dos claves nuevas de `health.profiles` (no está en este repo).

**Punto 4.** Demuestra que ya no hay disparador automático y que el cron queda comentado tal cual con el porqué. NO demuestra que GitHub
deje de programar runs (lo hace al leer el YAML de `main` tras fusionar; se verá en Actions).

**Qué prueba podría repetir el mismo error que el código.** `tests/yf_tabla_fakes.py` construye las respuestas a partir de mi lectura de
`_fetch_valuation_measures`; si mi lectura de la forma de Yahoo fuese errónea, el banco y el código fallarían igual. Mitigación: el banco usa
el parser real de yfinance (solo la respuesta es falsa) y reproduce exactamente la tabla de §3.2 de la revisión (hecha por otra sesión).
`_valuation_request()` copia cómo yfinance construye URL y parámetros (`_VALUATION_MEASURE_LABELS`, `_BASE_URL_`, `period1/period2`):
si yfinance lo cambia, el diagnóstico lo dirá («caché: NO (se hizo 1 petición más)») en vez de mentir; el test de «sin petición extra» lo
fija para 1.7.0.

**Qué tendría que cumplirse para que el cambio fuese incorrecto.** (a) Que otro hilo use yfinance mientras dura la llamada a la tabla
(`hide_exceptions` es global): en `fetch_market_data` la fase de perfiles es secuencial y el único hilo es el de los RSS (no usa
yfinance). (b) Que vaciar la lru rompa algo que dependa de ella: dentro de la fase de perfiles cada símbolo usa otro `Ticker` y otra URL; lo
peor es que se repita alguna consulta ya hecha (p. ej. la zona horaria), no un dato incorrecto. (c) Que Yahoo responda al vacío con un
429 en cuanto se le repite: entonces el 429 se cuenta y Yahoo se abandona antes, que es lo que se quiere.

---

## 3. Decisiones y supuestos (Alex decide; en cada una, la postura contraria)

1. **Cómo leer el código HTTP (punto 1): de la misma caché lru de yfinance**, además de `hide_exceptions=False` acotado. Motivo:
   `hide_exceptions=False` solo convierte en excepción lo que ya era error (429, timeout, cuerpo no JSON); el caso más probable según la
   revisión (H1: **200 con `result` vacío**) y el H2 (401/404 con cuerpo JSON) **no lanzan nada**, así que con eso solo el diagnóstico
   seguiría ciego justo donde hace falta. La lectura de la lru con los mismos argumentos es un acierto de caché (0 peticiones,
   comprobado con `cache_info()` y con el contador del banco). *Contraria:* depende de detalles privados de yfinance (`t._data`,
   `_VALUATION_MEASURE_LABELS`); lo más simple sería solo `hide_exceptions=False`. Si yfinance cambia, la línea dice «caché: NO» o
   «no disponible» y nunca rompe el run.
2. **El diagnóstico imprime también las claves del objeto `timeseries`/`finance` y el nº de elementos de `result`** (no solo las de primer
   nivel). Es lo que distingue H1 («result: 0 elementos») de H3 (elementos con otros tipos). Sigue sin valores. *Contraria:* ceñirse a la
   letra («claves de primer nivel»).
3. **Reintento (punto 2): Ticker nuevo + `YfData.cache_get.cache_clear()`**, no `freq="quarterly"`. Motivos: (a) `quarterly` es la misma
   URL con otro `type=` y la columna «Current» que usamos **sale igualmente de las series `trailing*`** (`quote.py`: `prefixes = {prefix,
   "trailing"}`), así que si Yahoo devuelve `trailing*` vacío, `quarterly` da «Current» vacío también; (b) el reintento pide exactamente lo
   mismo que el 1.er intento, que es lo que se quiere medir. *Contraria:* `cache_clear()` vacía la lru entera (no se puede quitar una sola
   clave) y `quarterly` no la toca.
4. **Un 429 de la tabla no se reintenta** (se cuenta, sin la pausa de 30-60 s, y se usa `info`). Coherente con BE-08 («un 429 no se arregla
   reintentando en 1-4 s»); la pausa larga por una tabla que tiene respaldo no compensa en un presupuesto de 14 min. *Contraria:* hacer la
   pausa y reintentar, como en el histórico de precios.
5. **Coste medido del reintento (banco):** peticiones **reales** a la tabla con las 30 vacías: 30 → **60** (+30, +1 por símbolo sin tabla;
   en un run 26/30, +4). El contador del feed (`_YF_REQS`, 90) y la espera virtual (~69 s) **no cambian**: el reintento ya se pagaba en
   ritmo y `sleep` sin pedir nada. Tiempo añadido = latencia de red de esas peticiones: ~0,45 s × 30 ≈ **+14 s** en el peor caso
   (INFERIDO: 0,45 s es la latencia medida en los logs de v2, §4.4 de la revisión; no se ha medido en v1). Con un 429 hay **menos**
   peticiones que antes (1 en vez de 2). El diagnóstico: 0 peticiones. **Ojo con la cifra del encargo («~269 peticiones/run, presupuesto
   ~13 min»): es la del feed v2** (`publish-feed-v2.yml`), que no pide la tabla (`grep` de `valuation` en `scripts/`: solo
   `fetch_market_data.py` y `sanity_check.py`). La tabla es del feed v1 (`update-data.yml`), cuyo presupuesto de Yahoo es de **14 min**
   (`_DEADLINE`) y su job dura ~4 min; +14 s no lo acerca al tope.
6. **Aviso «informativo» = Healthchecks `/log`.** Hasta ahora lo que no era `Alert` solo quedaba en el log de Actions. Se añade la clase
   `Info`, `--info-out`, el paso «Collect info» (separado de «Collect alerts» para no romper su contrato de una sola línea, D40/D41) y el
   latido manda `/log` antes del ping de estado. *Contraria:* dejarlo como `::warning::` sin tocar el workflow (menos superficie), pero
   entonces nadie lo ve fuera de Actions.
7. **Umbrales:** «faltan perfiles» = perfiles frescos < 60 % de las acciones → Alert directo (lo publicado es en parte del feed anterior);
   tabla baja = < 60 % **de los frescos**. Mismo 60 % para ambos (`VALUATION_TABLE_MIN_FRACTION`). Con < 5 acciones no se juzga (como antes).
8. **«2 runs seguidos»** se lee del feed anterior publicado (`prev.json`, que el workflow ya baja). Supuesto: si el anterior es de **antes**
   de este cambio (sin `fresh`), no se sabe → cuenta como «no bajo» → el primer run tras fusionar como mucho manda Info, y el correo llega,
   si sigue, en el siguiente. Si un run falla el sanity-check, `prev` es el último publicado (no el último intentado). *Contraria:* usar
   `with_data − older_than_7d` como antes para el anterior antiguo (es justo el cálculo que la revisión señaló como erróneo).
9. **Feed actual sin `fresh`/`reused`** (no debería ocurrir: productor y consumidor van en el mismo commit): no se juzga la tabla y queda un
   aviso de log («no se juzga la tabla de valoración»), sin correo.
10. **`health.profiles` gana `fresh` y `reused`** (dos enteros) en el `data.json` **público** y en la lista blanca del esquema. Son
    recuentos, no identifican nada. No he podido comprobar el cliente privado (ver §5).
11. **Resumen `tabla: N/M (...)`**: M = todas las acciones; quien no tuvo perfil fresco no entra en ningún grupo (la tabla no se pide), así
    que la suma puede ser < M; la diferencia ya sale en la línea `profiles:` anterior. Se conserva la línea vieja `valuation table ...: X of
    Y fresh profiles` (la usan los greps de la revisión).
12. **`test_tabla_valoracion_D03.py` lleva su propio fixture `sandbox`** (copia de 8 líneas del de `test_workflows.py`): importarlo de ese
    módulo lo marcaba ruff (F811).

## 4. Desviaciones y REQUISITO CAMBIADO

Cambios en tests antiguos (todos marcados en el código con `REQUISITO CAMBIADO`):

* `tests/test_fetch_market_data.py`
  * `test_fetch_stock_profile_si_la_tabla_falla_usa_info`: (punto 1) la línea `valuation table attempt 2 failed` pasa a ser **una** línea
    por símbolo con los motivos de los dos intentos; se sigue exigiendo ver los dos. (punto 2) el fallo simulado pasa de `RuntimeError("429")`
    a `RuntimeError("down")`, porque un 429 ya no se reintenta (lo prueba `test_P2_un_429_...`).
  * `test_la_tabla_se_reintenta_una_vez`: el primer fallo pasa de «429» a «timeout» por lo mismo; sigue exigiendo 2 llamadas.
  * `test_compute_health_resume_filas_antiguas_y_edad_de_perfiles`: el diccionario exacto gana `fresh` y `reused`.
* `tests/test_sanity_check.py`
  * helper `_feed_with_profiles`: `health.profiles.stocks` = n (antes 31 fijo) y añade `fresh = n`, `reused = 0`.
  * `test_aviso_si_la_tabla_de_valoracion_cubre_pocas_acciones`: «2 de 10» sigue avisando, pero ahora como Info; se añade que **no** es Alert.
  * `test_yahoo_info_y_tabla_degradados_son_alerta`: la tabla baja es Alert solo con el run anterior también bajo (se le da `prev`).
  * `test_main_escribe_alerts_out_en_una_linea`: la tabla de un solo run va a `--info-out`, no a `--alerts-out`; se comprueban ambos.
* `tests/test_fund_lag_workflow.py`: `test_solo_schedule_y_workflow_dispatch` y `test_seis_ejecuciones_al_dia_en_horas_no_en_punto`
  sustituidos por `test_D06_sin_schedule_solo_ruta_manual` y `test_D06_el_cron_queda_comentado_tal_cual_y_con_el_porque` (el horario
  sigue comprobado, sobre la línea comentada).

Ninguna prueba se ha relajado para que pase: en cada una se mantiene o se endurece lo comprobado y se añade lo que NO debe ocurrir.

Otras desviaciones: decisión 2 (diagnóstico con claves de 2.º nivel); decisión 6 (cambio en `update-data.yml`, que el encargo no
nombraba pero exige «/log»); el comentario «AUTOLÍMITE … No hay que desactivar el workflow a mano» de `fund-lag.yml` se ha matizado para
no contradecir el bloque «DESACTIVADO».

## 5. Pendiente o sin probar

* **Nada contra Yahoo real.** Lo que de verdad cierra D-01 es el primer run de v1 con este código: buscar en el log del job `fetch` la línea
  `tabla de valoración (diagnóstico, 1 por run, …)` (código HTTP + forma) y `tabla: N/30 (…)`. Con eso se elige entre H1/H2/H3 de la revisión.
* **Healthchecks real**: que el `/log` aparezca en el historial del check sin cambiar su estado (documentado por Healthchecks; no probado).
* **Cliente privado**: que tolere `health.profiles.fresh`/`reused` (si valida claves de forma estricta, habría que añadirlas allí).
* **Latencia real** del reintento (§3, decisión 5: +14 s es una estimación).
* **Python 3.14** (CI): la suite se ha pasado en 3.13.18; `actionlint` no está en este entorno (el CI tampoco lo garantiza).
* El primer run tras fusionar no puede mandar correo por la tabla aunque esté a 0 (decisión 8): como mucho Info.
* `fund-lag.yml`: la caché de Actions que usaba (si la hay) no se ha borrado; la rama `probe-data` sigue intacta.
* Mutantes: solo los de este cambio (listas de §1); no se ha repetido la tanda general de la revisión.
