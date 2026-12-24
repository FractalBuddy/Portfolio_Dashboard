# FIXES — la tabla de valoración llega sin «Market Cap» y el parser tira toda la tabla (D-01c)

Rama `claude/valuation-table-no-marketcap-d4lppw`, base `main` en `6d61e4a` (incluye la sesión anterior, `FIXES_TABLA_VALORACION.md`).
Origen: log del run de v1 del 2026-12-07 21:02-21:05 UTC: diagnóstico HTTP 200 con 9 elementos en `result`, «sin Market Cap» en los 30
símbolos, `tabla: 0/30`. No se ha fusionado nada; no se ha tocado `claude/fix-revision-publico`, el registro, Dependabot (yfinance sigue en
1.7.0), el repo privado, Python ni pandas.

| commit | punto |
|---|---|
| `bf065b4` | 1 — diagnóstico por medida (1 por run) y resumen de run por medida |
| `9832059` | 2 — tabla sin cap con medida núcleo: cifras de la tabla + capitalización de `info`; `valuation_table_nocap` |
| `337c0dc` | 3 — el 2.º intento solo tras una respuesta vacía o una excepción (no 429); banco ampliado |
| (este)    | informe, logs y un comentario corregido (§1.5) |

Logs en bruto: `auditorias/logs_tabla_sin_marketcap/`. Entorno: Python 3.13.18 (el CI usa 3.14), `requirements.txt` +
`requirements-dev.txt` con `--require-hashes` (yfinance **1.7.0**). Sin red a Yahoo: **nada de esto se ha probado contra Yahoo real.**

---

## 0. Qué dice ya el log sobre la hipótesis (leyendo yfinance 1.7.0, sin red)

`_fetch_valuation_measures` (yfinance 1.7.0, `scrapers/quote.py` l. 773-800) solo crea una entrada en `trailing` cuando guarda un punto con
`asOfDate` y `reportedValue.raw` no nulos, y devuelve `pd.DataFrame()` si no hay ninguna. Nuestro `_valuation_reason` da «vacía» con un
DataFrame vacío. Por tanto **«sin Market Cap» (y no «vacía») en los 30 símbolos demuestra que, en cada uno, al menos una serie `trailing*`
traía un valor** (salvo el caso rarísimo de una capitalización ≤ 0). Lo que el log **no** dice es cuál: si eran solo P/S y P/B, la hipótesis
es falsa y este cambio no publica nada distinto (ver §4). La línea nueva del punto 1 lo dirá en el próximo run.

Forma reproducida en los fakes (`sin_cap_9_series_200`): 9 elementos en `result`, Market Cap como elemento con solo `meta` (sin puntos), el
resto con un punto. Con el yfinance real da exactamente el DataFrame del encargo: `Market Cap` NaN en `Current`, las otras 8 con valor.

## 1. Comandos y salidas en bruto

### 1.0 Línea base (`origin/main` = `6d61e4a`, worktree aparte sin mis cambios) — `pytest_base_main.log`

```
6d61e4ab6ebf8af5bbc7c55b3296f9570306e822
2502 passed, 1 warning in 308.18s (0:05:08)
exit=0
```
Incidencia: la rama local `main` de este contenedor estaba en `2974656` (atrasada). Un primer intento de línea base y el primer barrido de
privacidad usaron esa `main` vieja (el barrido dio «37 ficheros revisados»). Paré esa línea base, avancé la `main` local a `origin/main`
(fast-forward, solo la referencia local) y repetí ambos; el barrido repetido está al final de `P1_verde.log` («7 ficheros», 0 coincidencias).

### 1.1 Punto 1 — diagnóstico por medida

```
$ python -m pytest -q -p no:cacheprovider tests/test_tabla_sin_marketcap.py   # código de main — P1_rojo.log
6 failed in 0.51s
$ python -m pytest -q -p no:cacheprovider tests/test_tabla_sin_marketcap.py tests/test_tabla_valoracion_D01.py \
    tests/test_tabla_valoracion_D03.py tests/test_fetch_market_data.py                               # P1_verde.log
143 passed in 6.08s
barrido: 7 ficheros revisados, 0 con coincidencias          (repetido con main = 6d61e4a)
```
Honestidad sobre el rojo: los 6 fallaban por lo correcto (no existían `_valuation_present` ni las líneas), pero tras implementar, 2 seguían
fallando por **mi** expectativa: había escrito el orden de las medidas mal (EV/EBITDA va 5.º en `_VALUATION_LABELS`). Corregí el test, no el
código; el resto de afirmaciones no cambió.

| mutante (`P1_control_negativo.log`) | resultado |
|---|---|
| línea de medidas en cada símbolo (sin ligarla al diagnóstico HTTP) | CAZADO |
| la línea de medidas imprime la cifra | CAZADO |
| NaN cuenta como valor | CAZADO |
| el marcador `_valuation_measures` no se quita (se publicaría) | CAZADO |
| el resumen divide por los frescos en vez de por las acciones | CAZADO |

Salida nueva (banco, 30 acciones con la forma del log, `bench_P3.log`):
```
  tabla de valoración, medidas (1 por run, SYN): con valor: Enterprise Value, Trailing P/E, Forward P/E, Enterprise Value/EBITDA, PEG Ratio (5yr expected), Price/Sales, Price/Book, Enterprise Value/Revenue; sin valor: Market Cap
  tabla, medidas con valor: Market Cap 0/30, EV 30/30, P/E 30/30, Forward P/E 30/30, EV/EBITDA 30/30, PEG 30/30, P/S 30/30, P/B 30/30, EV/Revenue 30/30
```

### 1.2 Punto 2 — tabla sin cap

```
$ python -m pytest -q -p no:cacheprovider tests/test_tabla_sin_marketcap.py tests/test_tabla_valoracion_D03.py -k "P2 or D01c"   # P2_rojo.log
22 failed, 2 passed, 23 deselected in 1.23s
```
Los 2 que pasan en rojo son controles a propósito: «sin tablas sin cap, la línea `tabla:` es idéntica a la de main» y «lo que emite
`compute_health` pasa el esquema» (en main no emite el campo nuevo, así que pasa; con el campo y sin esquema, el mutante lo caza).

```
$ python -m pytest -q -p no:cacheprovider tests/test_tabla_sin_marketcap.py tests/test_tabla_valoracion_D03.py tests/test_tabla_valoracion_D01.py \
    tests/test_fetch_market_data.py tests/test_sanity_check.py tests/test_extra_D.py tests/test_workflows.py      # P2_verde.log
614 passed in 54.89s
All checks passed!
barrido: 13 ficheros revisados, 0 con coincidencias
```

| mutante (`P2_control_negativo.log`) | resultado |
|---|---|
| (b) sin plausibilidad del EV de la tabla contra la cap de info | CAZADO |
| (b) banda ensanchada (0,01-100) | CAZADO |
| (b) se quita el EV absurdo pero se dejan EV/EBITDA y EV/Revenue de la tabla | CAZADO |
| (a) lo que la tabla sin cap no trae se completa con info | CAZADO |
| tabla sin cap aceptada aunque info no tenga cap | CAZADO |
| (e) tabla sin cap y sin núcleo (P/S, P/B) aceptada | CAZADO |
| (d) con cap en la tabla se prefiere la de info | CAZADO |
| (c) sin filtro de rango (≤ 0 o ≥ 10000) | CAZADO |
| parser tolerante por defecto (contrato de siempre roto) | CAZADO |
| la tabla sin cap no cuenta como tabla | CAZADO |
| `valuation_table_nocap` fuera del esquema del sanity-check | CAZADO |
| el sanity-check resta las tablas sin cap (avisaría de tabla baja) | CAZADO |
| el sanity-check no valida `valuation_table_nocap` | CAZADO |

### 1.3 Punto 3 — reintento

```
$ python -m pytest -q -p no:cacheprovider tests/test_tabla_sin_marketcap.py -k P3   # con P1 y P2 hechos — P3_rojo.log
4 failed, 6 passed, 21 deselected in 0.67s
```
Los 6 que pasan son los controles de «sí se reintenta» (vacía, 401 con JSON, timeout, cuerpo no JSON) y «el 429 no» (ya era así).

```
$ python -m pytest -q -p no:cacheprovider tests/test_tabla_sin_marketcap.py tests/test_tabla_valoracion_D03.py tests/test_tabla_valoracion_D01.py \
    tests/test_fetch_market_data.py tests/test_sanity_check.py                                                   # P3_verde.log
269 passed in 33.31s
```

| mutante (`P3_control_negativo.log`) | resultado |
|---|---|
| se reintenta todo motivo (como antes) | CAZADO |
| no se reintenta nunca | CAZADO |
| se reintenta solo «sin Market Cap» (al revés) | CAZADO |
| un 429 de la tabla se reintenta | CAZADO |

Banco (`tests/bench_tabla_valoracion.py`, código REAL de yfinance 1.7.0, solo la petición HTTP es falsa; tiempo virtual). `bench_main.log`
= `main` con el banco y los fakes de esta rama copiados encima; `bench_P2.log` = tras el punto 2; `bench_P3.log` = final.

Peticiones **reales** a la tabla, 30 acciones:

| escenario | main | tras P2 | tras P3 (final) |
|---|---|---|---|
| tabla OK | 30 | 30 | 30 |
| tabla sin cap (forma del log: 8 medidas con valor) | **60** | 30 | 30 |
| tabla sin cap ni núcleo (solo P/S, P/B) | 60 | 60 | **30** |
| tabla vacía | 60 | 60 | 60 |
| 429 en la tabla | 6 (Yahoo abandonado a los 6) | 6 | 6 |

Contador del propio feed (`_YF_REQS`, incluye `info`): sin cap 90 → 60; sin cap ni núcleo 90 → 60; resto igual. Espera virtual con «sin cap»:
71,8 s → 27,8 s (el `sleep` de 0,5-1,5 s entre intentos y el ritmo de `_yf_pace` del 2.º intento desaparecen). Por símbolo: `sin_nucleo_200`
2 → 1, `sin_cap_ps_pb_200` 2 → 1; vacía/401/timeout/no-JSON siguen en 2; 429 sigue en 1.

### 1.4 Barrido de privacidad

`auditorias/logs_tabla_valoracion/barrido_privacidad.py` (el de la sesión anterior: `tests/privacy_guard.py` + URL de Supabase/Healthchecks,
JWT, claves `sb_`/rol de servicio, ISIN de cualquier país con dígito de control), sobre los ficheros cambiados respecto a `main`, los no
versionados y las líneas añadidas. 0 coincidencias antes de cada commit (líneas `barrido:` de `P*_verde.log`) y en el final
(`barrido_final.log`). `tests/test_privacidad_isin.py`: 14 passed. Los valores de los fakes son sintéticos (2.01e12, 33.67…), los mismos que
ya estaban en `main`.

### 1.5 Suite completa de la rama — `suite_completa_rama.log` (íntegro)

```
$ git rev-parse HEAD
337c0dc…   (ver el log)
$ python -m py_compile scripts/*.py tests/*.py
exit=0
$ ruff check --select F scripts tests
All checks passed!
exit=0
$ time python -m pytest -q -p no:cacheprovider
2542 passed, 1 warning in 325.34s (0:05:25)
exit=0
```
2542 = 2502 de main + 40 nuevos (31 en `test_tabla_sin_marketcap.py`, 9 en `test_tabla_valoracion_D03.py`). El warning es el
`DeprecationWarning` de feedparser que ya sale en main. El commit del informe cambia además **un comentario** de
`scripts/fetch_market_data.py` (el de `_EV_CAP_BAND` decía que el dashboard usa esa banda; no lo he verificado y lo he quitado); sin
cambio de lógica, la suite completa no se ha repetido tras él (sí los 4 ficheros de la tabla: 177 passed, y ruff).

---

## 2. Qué hace el cambio (y qué demuestra cada prueba, y qué NO)

**Punto 1.** Una línea por run (la imprime solo quien imprimió el diagnóstico HTTP: mismo símbolo, mismo «1 por run»): nombres con y sin
valor en `Current`, sin cifras; si la llamada lanzó, «sin tabla (la llamada lanzó)». Resumen de run `tabla, medidas con valor: Market Cap
n/N, EV n/N, …` (N = todas las acciones, como la línea `tabla: N/M`; solo cuentan perfiles frescos, del último DataFrame obtenido). Sin
peticiones: usa el DataFrame que ya se tiene (test con contador). Marcador `_valuation_measures` quitado en `attach_profiles` (test).
*No demuestra* qué medidas manda Yahoo de verdad: eso lo dirá el próximo run.

**Punto 2.** Flujo en `fetch_stock_profile`:
1. `parse_valuation_measures(df, require_cap=False)` → todas las medidas plausibles (mismos filtros que siempre: EV ≠ 0, ratios en (0, 10000)).
2. Si trae capitalización → exactamente lo de antes (`val` = lo que daba el parser estricto, mismo motivo, misma fusión). Regla (d).
3. Si no trae capitalización (motivo «sin Market Cap») → `_valuation_without_cap(val, cap_de_info)`: vale solo si `info` tiene capitalización
   > 0 y queda alguna medida núcleo (EV, P/E, Forward P/E, EV/EBITDA). Si el EV de la tabla / cap de info cae fuera de (0,25, 4) — la misma
   banda que ya se aplica al EV de `info` sin tabla — se descartan EV, EV/EBITDA y EV/Revenue de la tabla y se dice en el log. Regla (b).
4. Si vale: `merge_valuation(prof, val, cap_from_info=True)`: la capitalización publicada es la de `info` (la que ya estaba); todo lo demás
   es de la tabla, y lo que la tabla no trae **se quita** (no se completa con `info`). Regla (a). Línea por símbolo:
   `~ tabla de valoración SYM: tabla sin cap: EV/P-E de la tabla + cap de info`. Marcador `_valuation_nocap` (nunca publicado).
5. Si no vale → camino de `info` de hoy, mismo motivo y misma línea «! … se usan las cifras de info». Regla (e).

Cada caso pedido tiene su test con lo que NO debe publicarse: tabla completa (cap de la tabla, no la de info); sin cap con EV + P/E (sin
forward P/E ni EV/EBITDA de info); forma del log (las 8 medidas de la tabla); sin cap con solo P/S y P/B (perfil **idéntico** al de info,
sin P/S ni P/B); EV absurdo (ni EV ni EV/EBITDA ni EV/Revenue, ni de la tabla ni de info; P/E de la tabla conservado); fuera de rango (ni el
de la tabla ni el de info); vacía / timeout / no JSON (perfil **idéntico** al de info); `info` sin capitalización (perfil idéntico al de info).

Recuentos: `valuation_table` cuenta también las tablas sin cap (sus cifras sí se publican) y `health.profiles.valuation_table_nocap` dice
cuántas lo son. `sanity_check`: el campo entra en `_DICT_SCHEMA` (si no, el feed sería **error** de esquema y no se publicaría: hay un test
que une `compute_health` con el esquema); es opcional (los feeds anteriores no lo traen: test); si está y no es un entero entre 0 y
`valuation_table`, no se juzga la tabla y queda un aviso de log (no correo ni `/log`); con la tabla sin cap usada no hay aviso de «tabla
baja» (test, con el run anterior igual); si la tabla sí está baja, el texto añade «N de ellas sin cap en la tabla (cap de info)».

*No demuestra*: que Yahoo mande EV/P-E (ver §0); que el EV de la tabla sea correcto para los ADR (la sesión anterior lo dio por bueno porque
coincide con la web; aquí no se ha podido comprobar); que el cliente privado tolere `valuation_table_nocap` (ver §5).

**Punto 3.** El 2.º intento se hace solo con motivo «vacía» o una excepción que no sea 429; con «sin Market Cap» o «sin medida núcleo» la
respuesta era válida y repetirla da lo mismo. *No demuestra* que un vacío de Yahoo real se recupere en el 2.º intento (eso ya estaba
pendiente de la sesión anterior).

**Qué prueba podría repetir el mismo error que el código.** Los fakes construyen la respuesta según mi lectura de `_fetch_valuation_measures`;
el banco usa el parser real de yfinance (solo la respuesta HTTP es falsa), así que si Yahoo manda otra forma, el DataFrame real lo reflejaría
igual en producción y la línea del punto 1 lo diría. La suposición de que «Market Cap sin puntos» es como llega (elemento con solo `meta`)
no cambia el resultado: un elemento ausente da el mismo DataFrame.

## 3. Decisiones y supuestos (Alex decide; en cada una, la postura contraria)

1. **Parser: parámetro `require_cap` en vez de función hermana.** Un único parser garantiza que la tabla sin cap pasa exactamente los mismos
   filtros (regla c) y el valor por defecto mantiene el contrato y los tests de siempre (`parse_valuation_measures(df) == {}` sin cap). Igual
   con `_val_usable(val, cap=None)` y `merge_valuation(prof, val, cap_from_info=False)`: sin el argumento nuevo, idénticos a main (hay tests de
   ello). *Contraria:* una función hermana deja el parser antiguo intacto byte a byte.
2. **Con el EV de la tabla descartado se van también EV/EBITDA y EV/Revenue de la tabla.** Yahoo los calcula con ese EV; si el EV es absurdo
   frente a la cap de info, uno de los dos está mal y no sé cuál. Conservador. *Contraria:* si la mala es la cap de info, se pierden dos
   ratios buenos. Si la tabla trae EV/EBITDA pero no EV, se publica (es un ratio de Yahoo, sin mezcla) — no hay contra qué comprobarlo.
3. **Banda (0,25, 4)**, la misma del EV de info sin tabla y la del aviso `_profile_warnings` (constante `_EV_CAP_BAND`, solo la usa el camino
   nuevo; los otros dos sitios siguen con sus literales para no tocarlos).
4. **Lo que la tabla sin cap no trae se quita, no se completa con info** (como con la tabla completa). Consecuencia: si un día Yahoo manda solo
   P/E, se pierde el EV de info para todos (el dashboard muestra «—»). *Contraria:* completar con info lo que falte; lo descarto porque
   mezclaría el EV de info (malo en ADR) con ratios de la tabla.
5. **La capitalización publicada con tabla sin cap es la de info** (y `cap_currency` de info). Los ratios de la tabla y la cap de info pueden
   ser de momentos distintos (horas); no se calcula ninguna razón entre ellos en el backend. Si el dashboard calcula alguna (p. ej.
   EV/cap), mezclaría fuentes: no lo he comprobado (el frontend no está en este repo).
6. **`valuation_table` incluye las tablas sin cap** (recomendado en el encargo) y el desglose va aparte (`valuation_table_nocap`, siempre
   presente en lo que emite este código, opcional para el validador).
7. **«sin medida núcleo» tampoco se reintenta.** El encargo nombraba solo «falta la capitalización»; el razonamiento (respuesta válida) es el
   mismo. *Contraria:* reintentarlo como antes.
8. **Ruido de log**: con la hipótesis cierta salen 30 líneas `~ tabla de valoración SYM: tabla sin cap…` por run (una por símbolo, como las
   líneas `!` de hoy). La línea `tabla: N/M (…)` solo gana el sufijo «; K de ellas sin cap…» si K > 0: si la hipótesis es falsa, la línea es
   idéntica a la de main (test).
9. **Presencia por medida = número finito en `Current`**, sin plausibilidad (un P/E negativo «trae valor» aunque no se publique): es lo que se
   pidió diagnosticar (qué manda Yahoo), no lo que se publica.

## 4. Si la hipótesis es falsa

* Yahoo manda solo P/S/P/B (u otras no núcleo) sin cap: motivo «sin Market Cap», perfil idéntico al de info (test), y ahora **una** petición
  por símbolo en vez de dos (punto 3). Recuentos y avisos iguales que hoy; `valuation_table_nocap` = 0.
* Yahoo vuelve a mandar la capitalización: todo como en main (regla d; los mutantes (d) y «parser tolerante por defecto» lo cazan).
* Vacía o excepción: igual que en main, incluido el reintento.
Lo único que cambia siempre: dos líneas nuevas en el log (diagnóstico por medida y resumen por medida) y el campo `valuation_table_nocap: 0`
en `health.profiles` del `data.json` público.

## 5. Pendiente, sin probar o hallado

* **Nada contra Yahoo real.** Lo que cierra D-01c es el próximo run de v1: buscar `tabla de valoración, medidas (1 por run, …)`,
  `tabla, medidas con valor:` y `tabla: N/30 (…); K de ellas sin cap…`.
* **Cliente privado**: que tolere `health.profiles.valuation_table_nocap` (no está en este repo). Si valida claves de forma estricta, hay que
  añadirla allí antes de fusionar.
* **Frontend**: si calcula razones con `enterprise_value` y `market_cap` publicados (ahora, con tabla sin cap, de fuentes distintas).
* **Hallazgo PREEXISTENTE, no corregido** (`hallazgo_sin_nucleo_ev_info.log`, reproducido en main `6d61e4a` y en la rama): con una tabla que
  trae capitalización pero **ninguna** medida núcleo (motivo «sin medida núcleo»), `val` no está vacío y `fetch_stock_profile` entra en la
  rama de comparación en vez de en la de «sin tabla», así que **no** se comprueba el EV de info contra la capitalización: un EV de info 54,8x
  y su EV/EBITDA se publican (con datos sintéticos). El aviso `_profile_warnings` sí lo anota en el log. No lo he tocado porque el encargo
  pide que «sin núcleo» siga siendo el comportamiento actual; el arreglo sería una línea (`if _val_usable(val, …):` en vez de `if val:`) con
  su test. Alex decide.
* **Python 3.14** (CI): la suite se ha pasado en 3.13.18. pandas instalado por los requisitos: 3.1.0 (no se ha tocado).
* El número de peticiones del banco es por llamada a `YfData.get`, no HTTP (con un 401 real yfinance hace 2 HTTP; ver el informe anterior).
