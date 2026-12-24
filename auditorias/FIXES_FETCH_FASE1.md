# FIXES_FETCH_FASE1 — Eficiencia del fetch + auditoría de cobertura (Fase 1 de AUD5)

Rama `claude/blissful-ride-5onemp` sobre `main` b13993e. Lista para PR (no abierto).

**En una frase:** se implementan solo las medidas que dejan **byte a byte igual** lo publicado (caché de zona horaria entre runs, reutilizar la serie `max` de los fondos dentro del run y un contador de peticiones HTTP reales en el log); el resto de AX-07/08/09 no se implementa porque no se puede demostrar salida idéntica sin red, y queda como diseño y preguntas.

| Medida | Estado | Ahorro medido (banco sin red, §1.3) | ¿Cambia algo publicado? |
|---|---|---|---|
| AX-06 caché de zona horaria (`tkr-tz.db`) entre runs, v1 y v2 | **Hecho** | v1 304 → 209 peticiones (−31 %) con caché caliente; v2 727 → 388 (−47 %) | No (probado campo a campo) |
| AX-10 contador de peticiones HTTP reales por clase | **Hecho** (solo log) | — (instrumento) | No: **no** va a health.json (sería cambio de esquema → pregunta P1) |
| Punto 2: no pedir `info` a divisas/futuros/índices | **Ya se cumplía**; añadida guardia de test | 0 (ya no se pedía) | No |
| AX-08 parcial: analytics de fondos reutiliza la serie `max` del mismo run | **Hecho** | v1 −4 peticiones `chart:periodo` por run | No (probado campo a campo) — matiz en P2 |
| AX-07 tabla de valoración solo cuando aporte | **No hecho** | ~29 peticiones/run posibles | **Sí** (`health.profiles.valuation_table*` y aviso de sanity) |
| AX-08 resto: un único history por símbolo, ^GSPC 90d, EURUSD 5d | **No hecho** | ~30-90 peticiones/run posibles | No demostrable sin red (ventanas, barras fantasma) |
| AX-09 quitar ~22 tickers cripto inexistentes | **No hecho** | ~22-46 peticiones/run | Riesgo de ignorar un ticker que vuelva |

Ningún valor ni esquema publicado cambia. `registry.json` intacto. Sin peticiones a Yahoo desde los tests (todo con un Yahoo falso a nivel HTTP, `tests/yf_http_fakes.py`).

---

## 1. Comandos exactos y salidas en bruto

Entorno: venv local (Python 3.13, `requirements.txt` + `requirements-dev.txt` con hashes; yfinance 1.7.0, pandas 3.1.0). Las salidas íntegras están en `auditorias/logs_fetch_fase1/`.

### 1.1 Base (main b13993e, antes de tocar nada)

```
python -m pytest -q -p no:cacheprovider
...
2755 passed in 319.86s (0:05:19)
```

### 1.2 Tras los cambios

```
ruff check --select F scripts tests
All checks passed!

actionlint .github/workflows/*.yml      (actionlint-py 1.7.12)
rc=0   (también rc=0 en la base)

python -m pytest -q -p no:cacheprovider tests/test_fetch_fase1.py tests/test_deploy_reintento.py
49 passed

python -m pytest -q -p no:cacheprovider          (suite completa)
2771 passed, 1 warning in 322.04s (0:05:22)
(2755 de la base + 16 nuevos; el aviso es de feedparser, ya estaba en la base)
```

### 1.3 Banco de peticiones sin red (`python tests/bench_fetch_fase1.py`)

Cada escenario corre en un proceso nuevo (como un run real), con el Yahoo falso a nivel HTTP. «Frío» = primer run (caché vacía, o primer run del mes); «caliente» = runs siguientes con la caché restaurada.

```
| feed | escenario | HTTP Yahoo | de ellas `chart:1d` (zona horaria) | llamadas con ritmo | caché al empezar | caché al acabar | desglose |
|---|---|---|---|---|---|---|---|
| v1 | antes | 304 | 91 | 213 | None | None | chart:1d 91, chart:2d 58, chart:3mo 1, chart:5d 4, chart:8d 86, chart:90d 2, chart:periodo 62 |
| v1 | después, frío | 300 | 91 | 209 | None | 91 | chart:1d 91, chart:2d 58, chart:3mo 1, chart:5d 4, chart:8d 86, chart:90d 2, chart:periodo 58 |
| v1 | después, caliente | 209 | 0 | 209 | 91 | 91 | chart:2d 58, chart:3mo 1, chart:5d 4, chart:8d 86, chart:90d 2, chart:periodo 58 |
| v2 | antes | 727 | 339 | 388 | None | None | chart:1d 339, chart:1mo 339, chart:2d 49 |
| v2 | después, frío | 727 | 339 | 388 | None | 339 | chart:1d 339, chart:1mo 339, chart:2d 49 |
| v2 | después, caliente | 388 | 0 | 388 | 339 | 339 | chart:1mo 339, chart:2d 49 |

v1: salida publicable idéntica en los tres escenarios (campo a campo): SÍ
v2: salida publicable idéntica en los tres escenarios (campo a campo): SÍ
rc=0
```

Qué excluye el banco (para no inflar el ahorro): perfiles de acciones (`info` + tabla de valoración: no cambian con esta rama), noticias, CoinGecko, FRED, iShares, Lido, CNN. En el run real de v1 la caché también ahorra la zona horaria de los ~68 tickers de altcoin season que existen (~68 peticiones más); los ~23 que no existen siguen pidiéndose (yfinance no guarda una zona horaria vacía).

### 1.4 Controles negativos (cada uno rompe a propósito una pieza y se restaura después)

```
1
### NEG1 configure_yf_cache no apunta yfinance a la carpeta
FAILED tests/test_fetch_fase1.py::test_ax06_con_cache_persistente_el_segundo_run_no_pide_la_zona_horaria_y_los_datos_son_identicos
FAILED tests/test_fetch_fase1.py::test_ax06_un_ticker_sin_datos_no_se_guarda_y_se_sigue_preguntando
FAILED tests/test_fetch_fase1.py::test_configure_yf_cache_conserva_una_base_valida_y_borra_una_ilegible
FAILED tests/test_fetch_fase1.py::test_configure_yf_cache_si_yfinance_falla_sigue_sin_cache
4 failed, 10 passed in 6.99s
1
### NEG2 compute_fund_analytics no reutiliza la serie
FAILED tests/test_fetch_fase1.py::test_ax08_analytics_de_fondos_reutiliza_la_serie_max_y_lo_publicado_es_identico
1 failed, 13 passed in 5.53s
1
### NEG3 YahooHttpCount no restaura
FAILED tests/test_fetch_fase1.py::test_ax10_cuenta_peticiones_reales_por_clase_y_restaura_yfinance
1 failed, 13 passed in 5.57s
0
### NEG4 v1 sin YF_CACHE_DIR
FAILED tests/test_fetch_fase1.py::test_ax06_workflows_conservan_solo_tkr_tz_db_sin_permisos_nuevos[update-data.yml-fetch-Fetch market data-feed1]
1 failed, 13 passed in 5.65s
### NEG5 info usado en v2
FAILED tests/test_fetch_fase1.py::test_info_solo_se_pide_para_las_acciones_de_v1_y_nunca_en_v2
1 failed, 13 passed in 5.66s
### NEG6 cache de toda la carpeta
FAILED tests/test_fetch_fase1.py::test_ax06_workflows_conservan_solo_tkr_tz_db_sin_permisos_nuevos[update-data.yml-fetch-Fetch market data-feed1]
1 failed, 13 passed in 5.18s
### NEG7 publish-feed-v2.yml: otro cambio en el job fetch además de lo añadido (una variable más en el paso de build)
FAILED tests/test_fetch_fase1.py::test_ax06_el_job_fetch_sin_la_cache_es_identico_al_de_antes[publish-feed-v2.yml]
1 failed, 1 passed, 14 deselected in 0.46s
### NEG7 update-data.yml: otro cambio en el job fetch además de lo añadido (una variable más en el paso de build)
FAILED tests/test_fetch_fase1.py::test_ax06_el_job_fetch_sin_la_cache_es_identico_al_de_antes[update-data.yml]
1 failed, 1 passed, 14 deselected in 0.46s
```

Además, el test de huella previa (`test_ax06_el_job_fetch_sin_la_cache_es_identico_al_de_antes`) es en sí un control: quita del job exactamente los pasos y la variable añadidos y exige la huella SHA-256 que tenía en `main` (`b354dbdf…` en v2, `60be0645…` en v1). Si alguien cambia otra cosa del job, falla (NEG7; un comentario no cuenta porque la huella es del YAML parseado, igual que en `test_deploy_reintento.py`).

### 1.5 Datos reales usados para la auditoría (solo lectura, ya públicos)

- Sonda AUD5 (run 50311814294): 15 símbolos, 116 peticiones, sin 429. Verificado en su log: zona horaria = 1 petición/símbolo sin caché; `info` = 3 (quote, quoteSummary, timeseries… según tipo); tabla de valoración = 1 (`timeseries`); intradía = 1. Campos de `info`: EURUSD=X 17, GC=F 16, ^GSPC 18, SWDA.L (ETF) 22 (netExpenseRatio, fundFamily, navPrice…). AAPL `dividendYield=0.33` (escala %, relevante para AX-02).
- Feed v1 publicado (rama `data`, c2d175f): data.json 9,8 MB; 30 acciones con 32 campos de perfil (+ `profile_as_of`, `market_cap_usd`, `fcf_yield`); perfil por acción 583-773 B (mediana 721 B); `health.profiles.valuation_table = 29`.
- Feed v2 publicado (Pages): index 358 símbolos (340 Yahoo, 18 cripto); manifest 3.695 ficheros, `total_bytes` 49.314.901; manifest.json 417.581 B; manifest-root.json 33.947 B; health.run: 318 due, `yahoo_calls` 367, `duration_s` 147,8.
- Runs v2 recientes: descarga del sitio previo 3.696 ficheros / 49,8 MB en 8,7-57,2 s; run completo (318 due) build 149 s; run solo hot (49) 54 s / 99 llamadas; artefacto 15,3 MB.

---

## 2. Qué se hizo, qué demuestra cada prueba y qué NO

### 2.1 AX-06 — caché de zona horaria entre runs

**Qué es.** yfinance pide la zona horaria de cada símbolo (una petición `chart?range=1d`) la primera vez que lo ve en un proceso y la guarda en una base sqlite `tkr-tz.db`. En Actions cada run empieza vacío, así que paga 1 petición/símbolo siempre. Ahora:

- `scripts/fetch_market_data.py`: `configure_yf_cache()` — solo si existe la variable `YF_CACHE_DIR` (sin ella no toca yfinance: local y tests igual que antes). Crea la carpeta, comprueba la base con `PRAGMA quick_check`; si está corrupta la borra (con `-wal`/`-shm`) y yfinance la rehace; si yfinance falla al configurarse, sigue sin caché con un aviso. Nunca rompe el run.
- `scripts/feed_v2.py`: llama a lo mismo al empezar.
- Workflows `update-data.yml` (job fetch) y `publish-feed-v2.yml` (job fetch): `actions/cache/restore` antes y `actions/cache/save` después (mismo SHA v6.1.0 ya usado en `personal-full.yml`), `continue-on-error: true`, `timeout-minutes: 2`, save con `if: ${{ !cancelled() }}`. Clave `yf-tz-v1-<feed>-<AAAA-MM>-<run_id>-<intento>`, restaura la última del mes. Así la caché caduca sola cada mes (si Yahoo cambiara la zona de un símbolo, como mucho dura hasta fin de mes; la zona solo se usa para localizar las fechas de las barras).

**Seguridad (pedida explícitamente).**
- Solo se guarda `tkr-tz.db` (y su `-wal`): pares símbolo → zona IANA (p. ej. `AAPL → America/New_York`) de símbolos públicos. **No** `cookies.db` (cookie/crumb de Yahoo) ni `isin-tkr.db` (que viven en la misma carpeta): el test exige que `path` contenga exactamente esas dos rutas (control NEG6: cachear la carpeta entera hace fallar el test).
- La carpeta está en `runner.temp`, fuera del árbol que se publica (`site/`, `data/`): test `test_ax06_la_cache_vive_fuera_del_arbol_publicado`.
- Permisos sin cambios (`contents: read` en el job). La caché de Actions de un repo público la puede leer un PR desde un fork (restaura de la rama por defecto): por eso solo contiene datos públicos. Un fork no puede escribir en la caché de `main`.
- Si alguien envenenara la caché (no puede sin escribir en `main`), lo peor sería una zona horaria errónea → fechas desplazadas; la base corrupta se borra; y caduca cada mes.

**Pruebas.**
- `test_ax06_con_cache_persistente_el_segundo_run_no_pide_la_zona_horaria_y_los_datos_son_identicos`: dos procesos nuevos seguidos con la misma carpeta. Frío: `chart:1d` = n símbolos. Caliente: 0. Las series descargadas (huella de cada DataFrame) son idénticas. Control dentro del test: sin `YF_CACHE_DIR` se paga siempre.
- `test_ax06_un_ticker_sin_datos_no_se_guarda_y_se_sigue_preguntando`: un símbolo muerto no envenena la caché.
- `test_configure_yf_cache_*`: sin variable no hace nada; base válida se conserva; base ilegible se borra; fallo de yfinance → sin caché, sin excepción.
- `test_ax06_workflows_*`: orden de pasos, SHA fijado, solo `tkr-tz.db(+wal)`, claves, `continue-on-error`, `if`, `env` en el paso correcto, permisos.
- `test_ax10_v2_lo_cuenta_pero_health_json_no_cambia_de_esquema`: health.json de v2 con las mismas claves de `run` que antes y `check_site` sin errores.

**Qué NO demuestra.** Que Yahoo real se comporte como el falso: el falso imita la API a nivel HTTP (`YfData.get/post`), pero el ahorro real se confirmará con la nueva línea del log (`Yahoo HTTP: … caché de zona horaria: a -> b símbolos`) en los primeros runs tras fusionar. Tampoco prueba el comportamiento de `actions/cache` en GitHub (solo su configuración). **Qué lo haría incorrecto:** que yfinance usara la zona horaria cacheada para algo más que localizar fechas, o que una zona cambiara a mitad de mes (ninguna de las dos se ha visto; la primera la he comprobado leyendo yfinance 1.7.0 `base.py`/`cache.py`).

**Desde cuándo ahorra.** El primer run tras fusionar (y el primero de cada mes) es frío. Los siguientes, calientes. Estimación de tiempo en v2 completo: ~0,4 s/petición × ~340 ≈ 40-70 s menos de 149 s; a confirmar con `duration_s`.

### 2.2 AX-10 — contador de peticiones reales

`YahooHttpCount` envuelve `YfData.get/post` (el único sitio por donde yfinance sale a Yahoo) mientras dura el run y cuenta por clase (`chart:<rango>`, `chart:periodo`, `quoteSummary`, `timeseries`, `quote`, `search`, `otro`). Se imprime al final del log de v1 y v2. **No se publica**: `health.json` no cambia (P1). `test_ax10_*`: cuenta bien y restaura yfinance incluso si el bloque lanza (NEG3).

El `yahoo_requests` que ya publica v2 cuenta llamadas con ritmo, no HTTP reales; por eso salen ~367 y no ~727. El contador nuevo es el dato fino.

### 2.3 Punto 2 — `info` solo donde se publica algo de `info`

Comprobado en el código: `Ticker.info` solo se pide en `fetch_stock_profile`, que solo se llama para las 30 acciones de v1 (`STOCKS`). v2 no pide `info` nunca. Divisas, futuros e índices ya no lo piden. No había nada que quitar; se añade `test_info_solo_se_pide_para_las_acciones_de_v1_y_nunca_en_v2` (guardia por AST) para que no se cuele en el futuro (NEG5).

### 2.4 AX-08 (parcial) — analytics de fondos reutiliza la serie `max`

v1 descargaba dos veces la serie `max` de los 4 fondos (`SWDA.L`, `EIMI.L`, `IMEU.L`, `SGLN.L`): una para su histórico y otra, segundos después, para `compute_fund_analytics`. Ahora la primera se guarda en memoria (`_FULL_SERIES`, solo `period="max"` y no vacía) y analytics la usa; si no está, descarga como siempre. Ahorro: 4 peticiones/run.

`test_ax08_*`: pipeline de fondos con y sin memoria → `facts`/`analytics` idénticos campo a campo; peticiones `max` por fondo 1 vs 2; sin memoria pide como siempre; solo guarda `max` no vacío (NEG2).

**Qué NO demuestra:** que la segunda descarga de Yahoo fuera idéntica a la primera. No lo es necesariamente: si Yahoo actualiza la barra del día entre las dos, antes analytics usaba una barra unos segundos más nueva. Ahora usa exactamente la misma serie que el histórico publicado (coherencia interna mayor). Lo planteo en P2 porque, estrictamente, «el mismo dato» depende de cómo se mire.

### 2.5 Huella del job y `test_deploy_reintento.py` — REQUISITO CAMBIADO

`tests/test_deploy_reintento.py` fija una huella SHA-256 del job fetch de v2 para impedir cambios accidentales. Este trabajo cambia ese job a propósito (3 pasos + 1 variable), así que la huella **tenía** que cambiar: nueva `1ea98f2b…`, con comentario **REQUISITO CAMBIADO (FIXES_FETCH_FASE1, AX-06)**. Para no debilitar la comprobación, el test nuevo `test_ax06_el_job_fetch_sin_la_cache_es_identico_al_de_antes` exige que, quitando exactamente lo añadido, el job dé la huella antigua (`b354dbdf…`), y lo mismo para v1 (`60be0645…`). Revísalo: es una prueba antigua modificada.

---

## 3. Decisiones y supuestos (Alex decide)

- **D1. Caché mensual, no permanente.** A favor: caduca sola, sin mantenimiento. En contra: el primer run del mes paga las ~340 peticiones. Alternativa: clave sin mes (ahorra 12 runs fríos/año) — riesgo de arrastrar una zona errónea indefinidamente. Me quedo con mensual.
- **D2. Contador solo en el log.** A favor: no toca el esquema. En contra: el log caduca (90 días) y no se puede graficar. → **P1**.
- **D3. Memo de fondos (§2.4).** Postura contraria: «dos descargas son dos observaciones independientes; si una falla, la otra cubre». Respuesta: si la primera falla, no se guarda nada y analytics descarga como siempre. → **P2**.
- **D4. AX-07 no se implementa.** `health.profiles.valuation_table` (29 hoy) y `valuation_table_nocap` se publican y `sanity_check.py` avisa si `valuation_table < 0.6 × acciones`. Pedir la tabla solo cuando aporte bajaría esa cifra → cambia un valor publicado y dispara un aviso. Postura contraria: «la cifra es de salud, no de mercado». Pero la regla dice no cambiar ningún valor publicado. → **P3**.
- **D5. AX-09 no se implementa.** Una lista negativa de ~22 cripto sin ticker en Yahoo ahorra ~22-46 peticiones/run, pero si Yahoo lista una de ellas mañana, la ignoraríamos y `altcoin_season` cambiaría respecto a hoy. Postura contraria: «son tickers que no existen; quitarlos no cambia nada hoy». Cierto hoy; no demostrable mañana. → **P4** (lista con caducidad).
- **D6. AX-08 resto no se implementa** (un único history por símbolo; ^GSPC 90d y EURUSD 5d reutilizados). Los argumentos de las llamadas difieren (`8d` vs `max`, `90d` vs `max`, `5d` vs `1y`) y Yahoo no garantiza que el recorte de una serie larga dé lo mismo que la corta (borde de ventana, barra del día en curso, barras fantasma de fin de semana, `auto_adjust`). Sin red no puedo demostrar identidad → **P5** (sonda propuesta).
- **Supuesto S1.** Lo que el dashboard consume se ha deducido de este repo (feeds, contrato v2, sanity, README). El HTML del dashboard vive en el repo privado: todo lo marcado «pendiente de cruzar» hay que confirmarlo allí.
- **Supuesto S2.** Conteos por tipo en el registro v2 (≈222 acciones, ≈55 ETF/ETC) son aproximados: el registro no tiene campo de tipo y los he separado por nombre.

---

## 4. Desviaciones (listadas de entrada)

1. `tests/test_deploy_reintento.py`: huella del job fetch v2 cambiada (REQUISITO CAMBIADO, §2.5).
2. `tests/conftest.py`: añadida `_FULL_SERIES` a la lista de estado global que se limpia entre tests (si no, la memoria de fondos se filtraría de un test a otro).
3. Punto 2 del prompt: no hay cambio de código, solo guardia de test (ya se cumplía).
4. Medición «antes/después en health.json/log»: el contador va **solo al log** (P1).
5. AX-07, AX-08 (resto) y AX-09 no implementados (§3).
6. `tests/bench_fetch_fase1.py` es un script, no un test (pytest no lo recoge: no empieza por `test_`). Repetible: `python tests/bench_fetch_fase1.py`.

---

## 5. Pendiente / sin probar

- El ahorro real en GitHub: confirmar en los 2-3 primeros runs tras fusionar con la línea `Yahoo HTTP: …` (1.º frío, 2.º caliente) y `duration_s`.
- Que `actions/cache` restaure/guarde como se espera (solo comprobada la configuración y actionlint).
- Consumo real del dashboard (repo privado).
- AX-07/08/09 y las preguntas P1-P6.

### Preguntas para Alex

- **P1.** ¿Publico el contador de peticiones reales en `health.json` (v1 `health.fetch_http`, v2 `run.yahoo_http`)? Sería aditivo, pero es un cambio de esquema y no lo he hecho sin permiso.
- **P2.** ¿Te vale que analytics de fondos use la misma serie `max` del run en vez de una segunda descarga segundos después (§2.4)? Si no, se revierte en 3 líneas.
- **P3.** AX-07: ¿opción a) dejarlo; b) pedir la tabla solo cuando aporte y redefinir `valuation_table` como «acciones con valoración (de info o tabla)» (cambia su significado → versión); c) pedirla cada N runs y reutilizarla entretanto (mantendría la cifra igual)? Mi recomendación: c), que no cambia el valor publicado salvo que caduque.
- **P4.** AX-09: ¿lista negativa con caducidad (p. ej. reintentar cada 7 días cada ticker que dio vacío)? `altcoin_season` podría tardar hasta 7 días en ver un ticker nuevo.
- **P5.** ¿Lanzo una sonda nueva de solo lectura (propuesta abajo) para medir si `8d`, `90d` y `5d` coinciden con el recorte de `max`/`1y`? Solo con eso se puede decidir AX-08.
- **P6.** Límite del registro: `MAX_REGISTRY_SYMBOLS = 400` y hay **358 (89,5 %)**: ya pasó el 80 % y está a una sola alta del 90 %. Cualquier alta más necesita tu OK explícito, y crecer exige subir el tope (Parte 3).

**Sonda propuesta (NO lanzada).** `workflow_dispatch` solo-lectura, `contents: read`, sin secretos, 10 símbolos (2 acciones EE. UU., 2 europeas, 1 ADR, ^GSPC, EURUSD=X, GC=F, 2 fondos .L): para cada uno pide `history(period=X)` y `history(period="max")` y compara el recorte de los últimos N días (fechas, OHLC, volumen, dividendos) en dos momentos (mercado abierto y cerrado). Coste ≈ 40 peticiones/run. Salida: tabla «idéntico / difiere en …» en el log.

---

## 6. Parte 1 — Auditoría de cobertura

Leyenda: **v1** = `data.json` (rama `data`, update-data.yml, 4 runs/día). **v2** = Pages (publish-feed-v2.yml). «Consumo» = evidencia en este repo; si no hay, «pendiente de cruzar con el repo privado». Peticiones = HTTP reales por símbolo y run (sin caché de zona horaria / con ella).

### 6.1 Tabla por dato

| Dato | Dónde se obtiene hoy | v1 | v2 | Símbolos | Peticiones/símbolo·run | Consumo (evidencia) | Hueco |
|---|---|---|---|---|---|---|---|
| Precio, % día, % 7d, ratio volumen, sparkline 30 | Yahoo `chart` (history) | Sí (`price`, `change_pct`, `change_pct_7d`, `volume_ratio`, `sparkline`) | Sí (`latest.json`, mismos campos) | v1 86 (índices 10, acciones 30, fondos 4, materias 8, divisas 6, heatmaps 17 + 11) · v2 340 | v1: tz 1/0 + `8d` 1; v2: tz 1/0 + `1mo` 1 | Contrato v2 §3; sanity v1 | — |
| Histórico diario | Yahoo `chart` `max` (v1) · 10 años por año (v2) | Sí, ajustado (`auto_adjust=True`), reducido (~1.700 puntos AAPL desde 1980) | Sí, sin ajustar, `d/<AAAA>.json` 10 años | v1 ~58 · v2 340 | v1 1 (`chart:periodo`) · v2 backfill 1 una vez, luego incremental | Contrato v2 | v1 y v2 no son comparables (ajuste); OHLC completo solo v2 |
| Intradía 5 min 2 días | Yahoo `chart` `2d`/`5m` | Sí (`intraday`, `intraday_tz`) | Solo tier hot (`i.json`) | v1 58 · v2 49 | 1 | Contrato v2 | warm/cold sin intradía en v2 |
| Divisa, unidad, divisor de precio | Yahoo `history_metadata` + reglas | Sí | Sí | todos | 0 (viene con el chart) | Contrato | — |
| Perfil: sector, industria, empleados | Yahoo `info` | Sí | **No** | v1 30 acciones | `info` 3 | pendiente de cruzar | ~199 acciones v2 sin ellos |
| Capitalización, EV, `cap_currency`, `market_cap_usd` | `info` + fx | Sí | **No** | 30 | (incl. arriba) + fx compartido | pendiente de cruzar | ídem |
| Múltiplos: PER, PER fwd, EV/EBITDA, PEG, P/S, P/B, EV/ventas | `info`; tabla de valoración si faltan (ADR) | Sí | **No** | 30 (tabla útil en 29) | tabla 1 (`timeseries`) | sanity (`valuation_table`) | ídem |
| Márgenes, ROE, crecimiento, beta, insiders | `info` | Sí | **No** | 30 | — | pendiente de cruzar | ídem |
| Dividendos (yield, rate, media 5 años) | `info` (+ Dividends del chart) | Sí | **No** (los Dividends del chart se descartan) | 30 | 0 extra | pendiente de cruzar | AX-02: escala de `dividendYield` (0,33 = %) |
| Caja, deuda, EBITDA, FCF, `fcf_yield`, `financial_currency` | `info` | Sí | **No** | 30 | — | pendiente de cruzar | ADR mezclan divisas (4 con `valuation_currency_mismatch`) |
| Consenso: objetivo medio, nº analistas, recomendación | `info` | Sí | **No** | 30 | — | pendiente de cruzar | ídem |
| Fondos: facts (TER, AUM, benchmark, domicilio, holdings…) | iShares (ficha) | Sí | **No** | 4 | 1 ficha iShares | pendiente de cruzar | ETF v2 sin facts; Yahoo `info` daría ~22 campos (sonda) |
| Fondos: analytics (rentabilidades anuales/periodo, volatilidad) | calculado de Yahoo `max` | Sí | **No** (calculable desde `d/`) | 4 | 0 tras esta rama (antes 1) | pendiente de cruzar | — |
| Índices | Yahoo chart | 10 | 24 | — | como precio | — | sin `info` (no aporta: 18 campos) |
| Divisas | Yahoo chart | 6 (+ `fx_usd` 5) | 22 | — | como precio | — | — |
| Materias primas (futuros) | Yahoo chart | 8 | 17 | — | como precio | — | sin `info` (16 campos, no aporta) |
| Cripto | CoinGecko | No (solo altcoin season) | Sí (top 250 por lote, 18 en índice) | v2 18 | 1 petición por lote de 250 | Contrato | — |
| Altcoin season | CoinGecko + Yahoo (~91 tickers, ~23 inexistentes) | Sí (`market_mood.altcoin_season`) | No | — | ~91 | pendiente de cruzar | AX-09 |
| Macro: tipos (FRED 5 series), IPC (371 meses) | FRED | Sí | Sí (`macro.json`) | — | 6 a FRED | — | — |
| Market mood (VIX, Fear & Greed, put/call…) | Yahoo ^VIX + CNN + alternative.me | Sí | Sí | — | 1-3 | — | — |
| Staking (Lido APR) | Lido | Sí | No | — | 1 | pendiente de cruzar | — |
| Benchmarks (S&P 500, MSCI World) | Yahoo (^GSPC, URTH) | Sí | Sí (como símbolos) | 2 | 1 (repetido: AX-08) | — | — |
| Calendario macro | fijo/calculado | No | Sí | — | 0 | — | — |
| Noticias | RSS | Sí | Sí | — | ~8 feeds | — | — |
| Salud del run | interno | `health` | `health.json` | — | 0 | sanity | sin peticiones HTTP reales (P1) |

### 6.2 Huecos por tipo de activo

- **Acciones (~222 en v2).** Precio, histórico e intradía (si hot): bien. **Estadísticas solo para 30 en v1**; 23 de esas 30 están en v2; las ~199 restantes de v2 no tienen ninguna estadística en ningún feed. 7 acciones de v1 **no están en v2**: COHR, LITE, IPGP, NOVT, AMS.SW, AMP.MC, NXT.MC.
- **ETF/fondos (~55 en v2).** Precio e histórico: bien. Facts y analytics solo para los 4 fondos de v1 (iShares). 11 ETF del heatmap de países de v1 **no están en v2**: EWC, EWZ, EWW, EWQ, EWL, EWI, EWP, EWH, EWT, EWY, EWA (SPY, EWU, EWG, MCHI, EWJ, INDA sí). URTH (benchmark MSCI World) sí está.
- **Índices (24).** Sin hueco de datos; `info` no aporta (18 campos de metadatos).
- **Divisas (22).** Sin hueco.
- **Materias primas (17 futuros).** Sin hueco. Nota: el futuro continuo salta en cada vencimiento (no es un hueco del feed).
- **Cripto (18 en índice v2).** Sin hueco en v2; v1 no tiene precios cripto (solo altcoin season, que v2 no tiene).

### 6.3 Peticiones por clase (lo que paga cada run hoy, del banco)

v1 (antes): `chart:1d` 91 (zona horaria), `8d` 86 (precio), `2d` 58 (intradía), `chart:periodo` 62 (`max`), `5d` 4, `90d` 2, `3mo` 1 = 304, más perfiles (30 × 3 `info` + ~30 tabla), altcoin (~91 × 2), FRED/CNN/RSS/iShares. v2 (antes, run completo): `chart:1d` 339 + `1mo` 339 + `2d` 49 = 727.

---

## 7. Parte 3 — Diseño (NO implementado)

### 7.1 Estadísticas de acción en v2: `s/<SYM>/p.json`

- **Contenido.** Los campos de Yahoo tal cual (sin escalar, sin rellenar: ausente = no aparece; incoherente → no aparece, el dashboard pinta «—»), con `as_of`, `source` (`info`/`table`) y la divisa de cada bloque (cotización vs estados financieros: los ADR las mezclan). Reutiliza el parser de v1 (`parse_stock_profile`) para que v1 y v2 den lo mismo.
- **Tamaño.** Con los 32 campos de v1: ~0,6-0,8 KB/acción (medido: mediana 721 B). Con B-04…B-07: ~1,5-3 KB.
- **Peticiones.** `info` 3 + tabla 1 cuando falten múltiplos (o cada N runs, P3) + fx compartido = **~3-4 por acción y refresco**.
- **Cadencia propia**, independiente del precio: estas cifras cambian con cada informe trimestral. Propuesta: diaria para hot, semanal para warm/cold, **escalonada** (cada run refresca 1/7 de las acciones por orden de antigüedad del `as_of`). 222 acciones semanales ≈ 32/día ≈ 125 peticiones/día. Sin repetir `info`: un único `fetch_stock_profile` por acción y refresco; v1 podría leer `p.json` de v2 en vez de pedirlo (paso posterior).
- **Esquema.** Aditivo y versionado (`p.json` nuevo; `latest.json` no cambia). Requiere OK de Alex y fila en `CONTRATO_FEED_V2.md`.

### 7.2 Presupuesto a 1.000 / 2.000 / 5.000 símbolos

Supuestos (medidos hoy): ~145 KB y ~11,9 ficheros publicados por símbolo; ~1.232 B de manifest por símbolo; ~100 B de manifest-root; ~0,41 s por llamada Yahoo; ~1 HTTP/símbolo con caché caliente + 1 intradía por hot; 65 % acciones; tier hot ~15 %.

| | Hoy (358) | 1.000 | 2.000 | 5.000 |
|---|---|---|---|---|
| HTTP Yahoo / run completo (caché caliente) | ~390 | ~1.150 | ~2.300 | ~5.750 |
| Tiempo Yahoo / run completo | ~2,5 min | ~7 min | ~14-16 min (**> presupuesto 13 min**) | ~35-40 min (**> timeout 25 min**) |
| p.json (semanal escalonado) HTTP/día | — | ~370 | ~740 | ~1.860 |
| Ficheros (tope 12.000) | 3.695 (31 %) | ~11.900 (**99 %**) | ~23.800 (**rompe**) | ~59.500 (**rompe**) |
| Bytes del sitio (tope 120 MB) | 49,3 MB (41 %) | ~145 MB (**rompe**) | ~290 MB | ~725 MB |
| manifest.json (tope 600 KB) | 417 KB (**69,6 %**) | ~1,23 MB (**rompe**) | ~2,5 MB | ~6,2 MB |
| index.json (tope 120 KB) | 50,7 KB (42 %) | ~142 KB (**rompe**) | ~283 KB | ~708 KB |
| health.json (tope 200 KB) | 43 KB (22 %) | ~120 KB (60 %) | ~240 KB (**rompe**) | ~600 KB |
| manifest-root (tope 600 KB) | 34 KB (6 %) | ~100 KB | ~200 KB | ~500 KB (**83 %**) |
| Registro (tope 400) | 358 (**89,5 %**) | rompe | rompe | rompe |
| Pages publicado (límite 1 GB) | 5 % | 15 % | 29 % | ~73 % (**~80 % con p.json**) |
| Descarga del sitio previo (`site_download.py`, ~65-420 ficheros/s) | 9-57 s | ~0,5-3 min | ~1-6 min | ~2,5-15 min |
| Minutos Actions/mes (hoy ≈1.000) | ≈1.000 | ≈1.700 | ≈2.800 | ≈6.000 |

Avisos de la regla 80/90 %:
- **Registro: 89,5 % hoy** (P6). Es el primer techo.
- **manifest.json: 69,6 % hoy**; llega al 80 % a ~410 símbolos y al 90 % a ~440.
- Ficheros y bytes del sitio pasan el 80 % hacia ~800-830 símbolos.
- Minutos de Actions: en repo público con runners estándar son gratuitos sin cupo (verificar en la documentación vigente de GitHub antes de decidir); el límite práctico es el tiempo por job (timeout propio 25 min; máximo de GitHub 6 h) y el presupuesto Yahoo (13 min). Pages: 1 GB publicado y ~100 GB/mes de tráfico (límite blando), y ~10 builds/hora. Caché de Actions: 10 GB por repo (la nuestra ocupa KB).
- Tiempo de `site_download.py`: hoy ya varía ×6 (8,7-57 s) según CDN; a 5.000 símbolos puede comerse la mitad del job.

### 7.3 Alternativas para escalar

| Alternativa | Ventaja | Riesgo | Esfuerzo |
|---|---|---|---|
| A. **Manifest troceado** (manifest-root + un manifest por símbolo o por letra; ya existe manifest-root) | Quita el techo de 600 KB; el cliente baja solo lo que usa | Cambio de contrato del cliente (aditivo si se mantiene el manifest viejo un tiempo) | Medio |
| B. **Publicar solo cambios** (descargar y subir solo los ficheros que cambian; años cerrados inmutables) | Elimina el coste de bajar 50-700 MB cada run | Pages despliega el sitio entero: hay que reconstruirlo igualmente → caché del sitio previo en Actions cache (10 GB) en vez de bajarlo del CDN | Medio |
| C. **Varios workflows / escalonado** por bolsa o por letra (cada uno su presupuesto Yahoo y su trozo) | Escala el tiempo de Yahoo linealmente; respeta horarios de cierre | Un solo despliegue de Pages: hay que serializar la publicación (concurrency) o juntar artefactos | Medio-alto |
| D. **Tiers hot/warm/cold** más agresivos (cold semanal, warm diario, hot horario; ya existe) | Ya está hecho; solo parámetros | Datos cold con hasta 6 días de retraso | Bajo |
| E. **Sacar los años cerrados del sitio por run** (servirlos desde una rama/otro repo Pages inmutable) | Divide bytes y ficheros por ~10 | Dos orígenes en el cliente | Alto |

**Recomendación.** Para 1.000: D (ya está) + A + B (caché del sitio previo en Actions cache) y subir topes del registro/manifest/ficheros/bytes con su aviso al 80 %. Para 2.000: añadir C (dos workflows: Europa/Asia y América, cada uno con su presupuesto) — la publicación serializada. Para 5.000: E es casi obligatorio (725 MB rozan el límite de Pages y la descarga domina el job). Lo que no recomiendo: subir el timeout y el presupuesto Yahoo a lo bruto (más runs largos = más 429).

### 7.4 Campos de `info` candidatos (B-04…B-07), con coste — SIN decidir

Todos salen de la misma respuesta de `info` (3 peticiones ya pagadas si se piden estadísticas): **coste HTTP extra 0**, solo bytes (~20-40 B por campo y acción).

- **B-04 (fondos/ETF):** `netExpenseRatio`, `fundFamily`, `navPrice`, `totalAssets`, `yield`, `ytdReturn`, `threeYearAverageReturn`, `fiveYearAverageReturn`, `legalType`, `category`. Daría facts básicos a los ~55 ETF de v2 sin depender de iShares. Coste: 3 peticiones por ETF y refresco (semanal: ~24/día para 55).
- **B-05 (acciones, riesgo/propiedad):** `heldPercentInstitutions`, `shortPercentOfFloat`, `sharesShort`, `floatShares`, `sharesOutstanding`, `bookValue`, `payoutRatio`, `exDividendDate`, `52WeekChange`, `fiftyTwoWeekHigh/Low`. Algunos (52 semanas) se pueden calcular de `d/` sin pedir nada.
- **B-06 (calendario corporativo):** `earningsTimestamp`, `earningsTimestampStart/End`, `dividendDate`. Útil para el calendario; caduca rápido (requiere cadencia ≥ semanal).
- **B-07 (consenso ampliado):** `targetHighPrice`, `targetLowPrice`, `targetMedianPrice`, `recommendationKey`, `numberOfAnalystOpinions` (ya), `forwardEps`, `trailingEps`.

Riesgos comunes: ADR con divisas mezcladas (precio en USD, estados en divisa local), escalas inconsistentes (AX-02: `dividendYield` en %), campos que Yahoo quita sin aviso. Regla propuesta: publicar tal cual + divisa del bloque, nunca convertir en el feed.

---

## 8. Ficheros tocados

- `scripts/fetch_market_data.py` — `configure_yf_cache`, `tz_cache_size`, `yahoo_http_kind`, `YahooHttpCount`, `_FULL_SERIES`; `main()` → `_main()` envuelto con el contador.
- `scripts/feed_v2.py` — caché y contador (solo log).
- `.github/workflows/update-data.yml`, `.github/workflows/publish-feed-v2.yml` — restaurar/guardar `tkr-tz.db`.
- `tests/test_fetch_fase1.py` (nuevo, 16 tests), `tests/yf_http_fakes.py` (nuevo), `tests/bench_fetch_fase1.py` (nuevo, script).
- `tests/conftest.py`, `tests/test_deploy_reintento.py` (§4).
- `auditorias/FIXES_FETCH_FASE1.md`, `auditorias/logs_fetch_fase1/`.

Barrido de privacidad del diff: ver §9.

## 9. Barrido de privacidad

Sobre el diff completo preparado (`git diff --cached`, 14 ficheros), buscando: patrón de ISIN (`[A-Z]{2}[0-9A-Z]{9}[0-9]`), `supabase.co`, `sb_secret`, `service_role`, JWT (`eyJ…`), tokens (`ghp_`, `sk-`), correos, `isin`, `ficha`, `posici`/`position`, y cualquier atribución (`claude`, `anthropic`, `co-authored`).

Resultado: ningún ISIN, id de ficha, URL de Supabase, clave, correo ni posición. Las únicas coincidencias son el nombre del fichero de caché de yfinance `isin-tkr.db` (que precisamente **no** se guarda), la palabra «posición» de un argumento en un comentario de código, `isinstance(...)`, y el nombre de la rama en la cabecera de este informe. Los datos reales consultados (data.json, health/index/manifest de v2, log de la sonda) se quedaron fuera del repo; aquí solo van cifras agregadas y símbolos públicos. Commits con autor `Alex Martinez`, sin atribución.
