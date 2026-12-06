# Revisión completa del repo público — diciembre 2026

Repo `FractalBuddy/Portfolio_Dashboard`, `main` en `2974656` (2026-11-30). Revisión **de solo lectura**: no se ha cambiado código, tests,
workflows ni `registry.json`; el único fichero nuevo es este. Fecha de la revisión: 2026-12-06 (≈ 19:00 UTC).

Convenciones: cada hallazgo lleva id, severidad (crítico / alto / medio / bajo / info), fichero:línea, evidencia en bruto, escenario de fallo,
recomendación y si es **HECHO** (comprobado con código, ejecución o log real) o **INFERIDO** (deducción no demostrada). Lo no demostrado va en
«Sospechas». Los id de noviembre (`R-`, `W-`, `F-`, `S-`, `C-`, `T-`, `M-`) se mantienen; los nuevos empiezan por `D` (diciembre).

**Fuentes usadas** (todas de solo lectura): el árbol de `main`; las 117 versiones de todas las refs públicas del repo (ramas, `data`,
`probe-data`, Dependabot y las 21 refs `refs/pull/*`); yfinance 1.7.0 y 1.8.0 (ruedas de PyPI, código fuente); y — **a diferencia de lo previsto en
el encargo** — la API de Actions sí respondió desde este entorno para runs, jobs y logs (`gh api`, solo GET): se han leído los logs reales de 11 runs
de `update-data`, 23 de `personal-full` y el último de cada uno de los demás workflows. La API **no** deja leer secretos, variables ni Environments
(HTTP 403 del proxy): eso va en «Datos que debe aportar Alex». No se ha lanzado ningún workflow ni se ha llamado a Yahoo, iShares, Pages, CoinGecko
ni FRED (sin red para esos hosts: `CONNECT tunnel failed, response 403`).

---

## ⚠️ Nota de privacidad (primero)

**No hay fuga CRÍTICA nueva.** Barrido de los 117 commits de todas las refs (incluidas las de PR, que GitHub conserva para siempre aunque se borre
la rama) y de los 35 logs reales descargados: 0 ISIN reales fuera de las listas genéricas públicas y de los tests, 0 `0P…` no permitidos, 0 ids de
ficha no permitidos, 0 URL de Supabase, 0 URL de Healthchecks, 0 claves/JWT/tokens reales. Las coincidencias son las mismas que en noviembre y todas
son valores inventados de tests (claves con «FAKE» en el nombre, un subdominio de Supabase de letras seguidas y un UUID de Healthchecks de dígitos consecutivos: los tres inventados). En los logs los secretos salen como `***`.

**Sigue abierta en `main` la fuga parcial de noviembre (R-01, alto):** `tests/privacy_guard.py:9-21` publica huellas sha256 **sin sal** de textos
muy cortos de la lista privada del dueño (tipo de dato: tickers de los proxies de sus fondos y nombres de su lista cripto), reversibles por
diccionario (4 de 8 en noviembre), y uno de esos textos sigue **en claro** en `tests/test_fund_facts.py:83` y `tests/test_fund_probe_generic.py:134`.
El arreglo existe en la rama `claude/fix-revision-publico` (commit `d617e00`) pero **nunca se fusionó** (ver D-02).

---

## Resumen ejecutivo

1. **El aviso «tabla de valoración 0 de 30» es real y lo causa Yahoo, no `info` ni el código**: en los 11 runs reales de v1 desde el 30-11, `info`
   devuelve siempre 30 perfiles frescos y la tabla alterna 30/30 → 26/30 → 0/30 **sin una sola línea de error ni de 429**. Con yfinance 1.7.0 eso
   solo pasa si el endpoint `fundamentals-timeseries` responde **sin series `trailing*` útiles** (vacío o error con cuerpo JSON). Empezó el **2-12**,
   no el 4-12, y hoy a las 15:43 UTC volvió a 26/30 (D-01).
2. Las líneas `! valuation table attempt …` que se pensaban usar para diagnosticar **no pueden salir** con yfinance 1.7.0 (traga las excepciones), y
   el «reintento» de la tabla **no repite la petición** (caché por `Ticker`): 1 sola petición por símbolo (D-01b, HECHO por reproducción).
3. **Ningún arreglo de la revisión de noviembre está en `main`.** Siete de ellos (R-01, R-02, R-03, R-05, R-06, S-01, F-01) están hechos en la rama
   `claude/fix-revision-publico` desde el 24-11, sin PR; fusiona sin conflictos con `main` (D-02).
4. **El disparador externo sigue sin lanzar nada** (0 `workflow_dispatch` de los workflows de datos en 12,5 días). GitHub ejecuta solo el 30-68 % de
   los cron, con retraso mediano de 2,5-5,8 h: hoy el feed v2 tenía **17,7 h** al arrancar el run de las 18:17 (W-01 sigue abierto).
5. **Escalado**: el primer tope que se rompe es `MAX_REGISTRY_SYMBOLS` (400; hoy 259 = 65 %), a **+142 símbolos**. El siguiente, `manifest.json`
   formato 1 (600 KB), entre ~490 y ~590 símbolos. El tiempo de Yahoo, Pages y los minutos de Actions no limitan antes de ~1 500 (extrapolado).
6. `fund-lag.yml` lleva **desde el 25-11 sin medir** (autolímite) pero sigue corriendo 6 veces al día instalando dependencias (D-06).
7. Pruebas: **2463 passed** (4 min 20 s), ruff limpio. El mutante M05 de noviembre (tolerancia de rebase ×10) **sigue vivo**; los tests de la tabla
   de valoración simulan excepciones que yfinance 1.7.0 nunca lanza (D-09).

---

## Tabla por severidad

| id | sev. | estado | dónde | hallazgo |
|---|---|---|---|---|
| R-01 | alto | abierto (arreglo sin fusionar) | `tests/privacy_guard.py:9-21` | huellas sin sal reversibles de la lista privada + un texto en claro |
| D-01 | alto | **nuevo** | `fetch_market_data.py:766-806`; yfinance `scrapers/quote.py:739-830` | tabla de valoración vacía en silencio desde el 2-12 (Yahoo) |
| D-02 | alto | **nuevo** | rama `claude/fix-revision-publico` | 7 arreglos de noviembre hechos y no fusionados (12 días) |
| W-01 | alto | abierto | crons de 5 workflows | disparador externo sin runs; feed v2 con 17,7 h |
| R-02 | alto (latente) | abierto | `scripts/nav_probe.py:263,288` | imprimiría el valor del NAV en el log público (0 runs) |
| D-01b | medio | **nuevo** | `fetch_market_data.py:771-784` | el reintento de la tabla no pide nada; un 429 de la tabla no se cuenta |
| D-03 | medio | **nuevo** | `sanity_check.py:481-485` | el aviso de la tabla mezcla perfiles frescos y reutilizados y su texto culpa a yfinance |
| D-04 | medio | **nuevo** | `feed_v2_common.py:92`; `feed_v2.py:783-797` | escalado: 400 símbolos a +142; `manifest.json` formato 1 a ~490-590 |
| R-03 | medio | abierto | `nav-probe.yml:31-33` | único job con token sin condición `refs/heads/main` |
| R-04 | medio | abierto | `personal-full.yml:83-93`, `personal-nav.yml:197-210` | código de terceros antes del paso con token, mismo runner |
| R-05 | medio | abierto | 6 workflows (`secrets.X \|\| vars.X`) | la URL de Supabase saldría en claro si algún día fuese variable |
| R-06 | medio | abierto | `tests/privacy_guard.py:41` | guardia solo de ISIN `IE`, solo del árbol de trabajo |
| C-01 | medio | abierto | `sanity_check.py:50` | `data.json` v1 = 9 911 679 B = **55 %** de su tope, sin aviso |
| F-01 | medio | abierto | `feed_v2.py:875` (`round(price, 8)`) | una cripto < 5·10⁻⁹ USD bloquea todo el feed v2 |
| D-05 | medio | **nuevo** | `update-data.yml:252-295`, `publish-feed-v2.yml:311,358` | si v2 no tiene su propio check, su OK tapa el «degraded» de v1 (sin confirmar) |
| D-06 | bajo | **nuevo** | `fund-lag.yml:17-19,49-61` | experimento acabado que sigue corriendo 6×/día |
| D-07 | bajo | **nuevo** | logs de `personal-full` | NAV personal 2-4 días natural de antigüedad en fin de semana; la ficha va ≥ 1 día hábil por detrás |
| S-01 | bajo (antes alto) | parcialmente resuelto solo | `config/yahoo_shadow.json` (`slots_utc`) | la sombra ya ha medido 3 veces (2 de 10 días); a este ritmo, D7 tarda ~2 meses |
| D-08 | bajo | **nuevo** | Dependabot | 4 PR abiertos (yfinance 1.8.0, ruff, PyYAML, soupsieve desde el 13-11), CI en verde |
| D-09 | bajo | **nuevo** | `tests/test_fetch_market_data.py:808-850` | tests de la tabla que no reflejan cómo falla de verdad yfinance 1.7.0 |
| R-07, W-02…W-06, T-01…T-08, M-01…M-04, D-04(pandas) | bajo/info | abiertos | ver §8 | sin cambios desde noviembre |
| D-10 | info | **nuevo** | `fetch_market_data.py:69-82` | la lista de 30 acciones de v1 (pregunta para Alex) |

---

## 1. Privacidad

### 1.1 Guardia del registro público (`tests/privacy_guard.py` y pruebas)

* **HECHO**: `tests/privacy_guard.py` no ha cambiado desde noviembre (`git diff ffe237c main -- tests/privacy_guard.py` vacío). Siguen R-01 (huellas
  sin sal, l. 9-21) y R-06 (solo `IE[0-9A-Z]{10}`, l. 41; solo el árbol de trabajo; formas de secreto solo en `.github/workflows`).
* Barrido del historial con el mismo script de noviembre (`auditorias/logs_revision_nov2026/barrido_historial_git.py`), ahora sobre **todas** las refs:

```
commits: 117 blobs/ruta: 333
tests/privacy_guard.py                ISIN_{AU,DE,GB,US}_valido  commits=1 ej=['52f89a0']   <- rama de arreglos: ISIN públicos de ejemplo del test nuevo
tests/test_fund_facts.py              proxy_dueno                commits=1                   <- R-01 (texto en claro)
tests/test_fund_probe_generic.py      proxy_dueno                commits=2                   <- R-01 (texto en claro)
tests/test_fund_probe_generic_list.py ISIN_{AU,DE,GB,US}_valido  commits=1                   <- lista genérica pública (igual que en noviembre)
tests/test_fund_probe_names.py        IE_no_permitido            commits=1 ej=['82ba65e']    <- igual que en noviembre (sintético)
tests/test_fund_probe_output.py       IE_no_permitido            commits=1 ej=['82ba65e']    <- igual que en noviembre (sintético)
tests/test_personal_*.py              sb_key                     <- claves de prueba con «FAKE» en el nombre
tests/test_workflows*.py              hc_ping_uuid / jwt / supabase_url  <- los mismos valores inventados de noviembre (JWT con rol anon, UUID y subdominio de relleno)
```
  (huellas abreviadas omitidas aquí a propósito). Las 21 refs `refs/pull/N/head` no añaden nada nuevo. **Ojo (INFERIDO, importante para el
  futuro)**: esas refs no se borran al borrar la rama; si algún día un PR lleva un dato privado, reescribir `main` no lo quita (hace falta soporte de GitHub).

### 1.2 Qué publican los feeds (contenido real de hoy)

* **v1** (`data` → `data.json`, 9 911 679 B, generado 2026-12-06T15:46:53Z): claves `benchmarks, commodities, cpi, cpi_meta, forex, funds, fx_usd,
  generated_at, health, heatmap, indices, market_mood, news, rates, sector_heatmap, staking, stocks`. `funds` = los 4 ETF públicos de «Explorar»;
  `news.positions = []`; `health` = solo contadores. Nada del dueño (HECHO por lectura del blob).
* **v2** (Pages): no descargado (sin red a Pages). Del log del run 47684368624: 2 888 ficheros, `index.json`/`lists` solo del registro público,
  `health.json` con estados por símbolo público. El validador exige `index.json.lists == index_lists(registro)` (`sanity_check_v2.py:707-710`): HECHO.
* `personal-full`, `personal-nav`: solo contadores. **R-07 sigue**: el log real de hoy imprime «1 usuarios, 2 fondos con ficha… 7538 barras,
  165911 bytes máx.» (`scripts/personal_v2.py:618`): huella débil (antigüedad del histórico), sin identificar fondos.
* Sombra NAV: el log imprime solo agregados («2 de 10 días hábiles… 4 comparables… dif. máx. … pb»). Correcto.
* `nav_probe.py`: **R-02 sigue** (`scripts/nav_probe.py:263` `"NAV %s = %s" % (r["nav_date"], r["price"])`; l. 288). 0 runs: latente.

### 1.3 Secretos en logs

* 35 logs reales barridos (ISIN con dígito de control, `*.supabase.co`, `hc-ping.com/…`, JWT, `sb_…`, `/products/N`, `0P…`, huellas de la lista
  privada): **todos limpios**; los secretos salen como `***` (3-9 por log). HECHO.

---

## 2. Fiabilidad del feed

### 2.1 Feed v1 (`fetch_market_data.py`) — flujo, reintentos, abandono, presupuesto

* Ritmo: 0,15-0,35 s entre peticiones + 5 s cada 40 (`:163-165`); 429 → pausa 30-60 s; 3 seguidos o 6 en total → `_YF_ABANDONED` (`:300-313`);
  presupuesto Yahoo 14 min y duro 18 min desde la **importación** (`:176,182`), job 20 min. Cada fase devuelve «lo que haya» y el sanity-check decide.
  Correcto y comprobado por los tests (HECHO).
* Un símbolo que cae: fila anterior arrastrada con `stale` hasta 30 días (`:403-425`); perfiles reutilizados hasta 60 días (`:214`).
* Publicación: `data.json` antes que `meta.json` (`:2320-2333`); la rama `data` se sustituye con un único commit validado; si el sanity-check falla, la
  rama no se toca → **el feed viejo se conserva** (`update-data.yml:129-183`). HECHO por lectura.
* **D-01b (medio, HECHO por reproducción)** — ver §3.

### 2.2 Feed v2

* `deferred` por presupuesto/429 conserva `last_ok`, así que el símbolo vuelve a tocar en el run siguiente; el orden es nivel→posición en el registro
  (`feed_v2.py:567-574`). **Sospecha** (INFERIDO): con el presupuesto agotado varios runs seguidos, los últimos `warm/cold` del registro nunca se
  refrescarían (inanición). Hoy irrelevante: 269 peticiones en ~2 min frente a 13 min de presupuesto.
* Run real de hoy (47684368624, 18:17 UTC): `puerta de frescura: feed de hace 1061 min (>= 40 min): se trabaja`; `v2: 259 en el registro, 219 tocaban,
  219 actualizados, 0 fallidos, 0 aplazados, 0 con descarga larga; 269 peticiones a Yahoo (268 llamadas); 35238406 bytes en total`; validación
  `OK v2: 2888 ficheros, 3 avisos` (`MAX_REGISTRY_SYMBOLS 65 % (259 de 400)`, `TON (not_listed)` dos veces). Heartbeat: `ALERTS:` vacío → ping OK.
* **F-01 sigue** (`feed_v2.py:875`, `"price": round(price, 8)`): arreglo en la rama sin fusionar (`3b0e3ce`).
* `ROG.SW` está ahora en `dormant` en el registro (M-04 parcialmente atendido); `TON` sigue `not_listed` en CoinGecko.

### 2.3 `sanity_check.py` (v1): umbrales

* **D-03 (medio, HECHO por reproducción)** `sanity_check.py:481-485`: `fresh_with = with_data - older_than_7d` incluye perfiles **reutilizados** del feed
  anterior (≤ 7 días), mientras que `valuation_table` cuenta solo perfiles **frescos** con tabla (`fetch_market_data.py:871-873,896`). Si `info` falla
  para todos (corte tras 5 fallos seguidos, `:849-866`), el aviso sale idéntico, «0 de 30», y su texto culpa a la tabla/yfinance. Reproducción sin red
  (script en el scratchpad de la sesión, no versionado):

```
[H1 info falla] log: ['profiles: 0 fresh, 30 reused from the previous feed, 0 without data', "valuation table (...): 0 of 0 fresh profiles"]
[H1 info falla] health.profiles={'stocks': 30, 'with_data': 30, 'valuation_table': 0, 'oldest_days': 2, 'older_than_7d': 0} -> aviso: «0 de 30»
  peticiones de perfil hechas: 5 (corta tras max_fail_streak=5)
[H2 info bien, tabla vacia] log: ['profiles: 30 fresh, 0 reused ...', "valuation table (...): 0 of 30 fresh profiles  <-- the rest use Ticker.info ..."]
[H2 info bien, tabla vacia] health.profiles={... 'valuation_table': 0, 'oldest_days': 0, 'older_than_7d': 0} -> aviso: «0 de 30»
[control: todo bien] health.profiles={... 'valuation_table': 30, ...} -> aviso: no
```
  Escenario de fallo: un corte de `info` de < 7 días se diagnostica como «¿cambió yfinance?». Recomendación: publicar en `health.profiles` también
  `fresh` (perfiles frescos) y comparar `valuation_table` con `fresh`; avisar aparte de «perfiles reutilizados».
* Falsos negativos: un símbolo con 26/30 no avisa (umbral 60 %); correcto para el uso.

---

## 3. AVISO DE PRODUCCIÓN: «tabla de valoración de Yahoo (Ticker.valuation) en solo 0 de 30 perfiles»

### 3.1 Qué llamada hace `t.get_valuation_measures(freq="trailing", periods=0)` con yfinance 1.7.0 (HECHO, código fuente)

1. `base.py:290-309` → `Quote.get_valuation_measures` (`scrapers/quote.py:602-644`): valida `periods` (solo lanza `TypeError`/`ValueError` por argumentos;
   aquí no), y **cachea el resultado por `freq` en el objeto `Quote`** (`self._valuation_measures[freq]`, l. 635-637).
2. `_fetch_valuation_measures("trailing")` (l. 739-830): **una** petición
   `GET https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/<SYM>` con
   `type=trailingMarketCap,trailingEnterpriseValue,trailingPeRatio,trailingForwardPeRatio,trailingPegRatio,trailingPsRatio,trailingPbRatio,
   trailingEnterprisesValueRevenueRatio,trailingEnterprisesValueEBITDARatio`, `period1` = 2016-12-31, `period2` = hoy redondeado al día, más `crumb`.
3. La hace `YfData.cache_get` (`data.py:510-513`): `lru_cache` y **sin `raise_for_status()`**. En `_make_request` (`data.py:483-506`) una respuesta
   ≥ 400 se reintenta una vez con la otra estrategia de cookie; **solo un 429** en ese reintento lanza `YFRateLimitError`.
4. Cualquier excepción (429, timeout, JSON inválido) se **traga** porque `YfConfig.debug.hide_exceptions = True` por defecto (`config.py:34`): se
   escribe `Failed to fetch valuation measures: …` (o `Failed to parse …`) en el logger `yfinance` y se devuelve `pd.DataFrame()` vacío. Ese logger
   no tiene manejadores, así que el mensaje sale por `logging.lastResort` a **stderr** → aparece en el log del paso (HECHO: nivel efectivo 30, sin handlers).
5. Una respuesta JSON válida sin `timeseries.result` útil (vacía, error JSON de un 401/403/404/5xx, series renombradas, sin `reportedValue.raw`) da
   `pd.DataFrame()` o una tabla sin «Market Cap» **sin ningún mensaje**.
6. Nuestro código (`fetch_market_data.py:766-806`): `parse_valuation_measures` devuelve `{}` sin «Current» o sin «Market Cap» > 0; `_val_usable` exige
   capitalización + una medida núcleo. Sin excepción no se imprime nada; con `{}` se usa `info` y `_valuation = False`.
7. yfinance **1.8.0** (PR #21 de Dependabot): `diff` del código: `_fetch_valuation_measures`, `get_valuation_measures` y `cache_get` **no cambian**
   (solo `inplace` en `upgrades_downgrades` y cabeceras opcionales en `post`). Actualizar **no** arregla esto (HECHO).

### 3.2 Reproducción sin red de cómo trata cada respuesta el código (HECHO; `YfData.get` sustituido)

```
escenario de la tabla (query2)   peticiones_tabla  _valuation  stderr
ok_200                           1                 True        []
vacio_200                        1                 False       []
tipos_renombrados_200            1                 False       []
sin_marketcap_200                1                 False       []
crumb_401_json                   1                 False       []
http_404_json                    1                 False       []
html_403 / html_200              1                 False       ['Failed to fetch valuation measures: Expecting value: line 1 column 1 (char 0)']
raise_YFRateLimitError (429)     1                 False       ['Failed to fetch valuation measures: Too Many Requests. Rate limited. Try after a while.']   429_contados_por_el_feed=0
raise_timeout                    1                 False       ['Failed to fetch valuation measures: read timed out']                                       429_contados_por_el_feed=0
```
**D-01b (medio, HECHO)**: (a) `peticiones_tabla = 1` en todos los casos: el bucle de 2 intentos (`:771-784`) reutiliza el mismo `t` y la caché de
`Quote` devuelve la tabla vacía sin pedir nada; el «reintento» y su `sleep` no sirven. (b) La rama `except Exception` (`:779-783`) es **código muerto**
con yfinance 1.7.0 (salvo argumentos inválidos): la línea `! valuation table attempt …` no aparecerá nunca por un fallo de red. (c) Un 429 de la tabla no
llega a `_yf_rate_limited`: no cuenta para el abandono de Yahoo.

### 3.3 Lo que dicen los logs reales (HECHO; job `fetch` de cada run, API de Actions)

```
run           inicio (UTC)          profiles                                    tabla     errores yfinance/429/crumb
46342699320   2026-11-30T02:44      30 fresh, 0 reused, 0 without data          30/30     0
46494388571   2026-11-30T19:21      30 fresh, 0 reused, 0 without data          30/30     0
46621791964   2026-12-01T09:57      30 fresh, 0 reused, 0 without data          26/30     0
46847381539   2026-12-02T09:04      30 fresh, 0 reused, 0 without data           0/30     0
47116622658   2026-12-03T13:31      30 fresh, 0 reused, 0 without data           0/30     0
47300222242   2026-12-04T08:44      30 fresh, 0 reused, 0 without data          26/30     0
47411466702   2026-12-04T19:44      30 fresh, 0 reused, 0 without data           0/30     0
47470318570   2026-12-05T02:55      30 fresh, 0 reused, 0 without data           0/30     0
47537686844   2026-12-05T15:41      30 fresh, 0 reused, 0 without data           0/30     0
47597898337   2026-12-06T02:22      30 fresh, 0 reused, 0 without data           0/30     0
47668657378   2026-12-06T15:43      30 fresh, 0 reused, 0 without data          26/30     0
```
«errores» = nº de líneas `Failed to (fetch|parse) valuation`, `valuation table attempt`, `YFRateLimit`, `Too Many Requests`, `Invalid Crumb`,
`Unauthorized` en el log. Todos los runs con el mismo commit de código y las mismas dependencias (hashes). El `data.json` publicado hoy dice
`"valuation_table": 26, "with_data": 30, "oldest_days": 0` → el run de las 15:43 mandó OK a Healthchecks (salvo otros avisos).

### 3.4 Hipótesis, por probabilidad

| # | hipótesis | a favor | en contra | qué haría falta para confirmarla |
|---|---|---|---|---|
| **H1** (la más probable) | `query2…/fundamentals-timeseries` responde **200 con `timeseries.result` vacío o sin series `trailing*`** de forma intermitente (problema/cambio en el lado de Yahoo, por servidor o por momento) | 0 líneas de error (descarta 429, timeout, HTML); todo-o-nada por run (0 o 26), no por símbolo; `info` (otro endpoint) siempre bien; el 26/30 «bueno» es el mismo que el 1-12 | nada | log de depuración de yfinance (`response code=200`) y el cuerpo en un run 0/30 (paso exacto abajo) |
| H2 | **4xx/5xx con cuerpo JSON** (p. ej. 401 «Invalid Crumb», 403, 404) solo en ese endpoint de `query2` | igual de silencioso que H1 (no hay `raise_for_status`); el crumb se reutiliza en todo el run → todo-o-nada | `quoteSummary` (también `query2`, mismo crumb) funciona en los mismos runs | `response code=4xx` en el log de depuración |
| H3 | Yahoo cambió la **forma** (nombres de tipo, `reportedValue.raw`, o quitó `trailingMarketCap`) | silencioso | alterna con 26/30 en runs posteriores: un cambio de formato sería estable | cuerpo de la respuesta en un run 0/30 |
| H4 | 429 / timeout / HTML de consentimiento | — | dejaría `Failed to fetch valuation measures: …` en stderr: 0 líneas en 11 runs | descartada (HECHO) |
| H5 | Falla `info` y se reutilizan perfiles (D-03) | da el mismo texto de aviso | los logs dicen «30 fresh, 0 reused» en todos los runs | descartada (HECHO) |
| H6 | Algo del código o de las dependencias | — | sin commits de código desde el 30-11; mismos hashes; el 30-11 y el 1-12 funcionó con el mismo commit | descartada (HECHO) |

Los 4 símbolos sin tabla en los runs 26/30 no se pueden identificar con el log actual (no se imprime por símbolo). **Sospecha**: son las 4 cotizaciones
europeas no ADR (sin series `trailing*` en Yahoo).

### 3.5 Propuestas de arreglo (no implementadas), por valor/coste

1. **Diagnóstico (XS)**: en `fetch_stock_profile`, cuando la tabla sale vacía, imprimir por símbolo una línea con el motivo en clase cerrada
   (`vacía`, `sin Market Cap`, `sin medida núcleo`) y, una vez por run, el código HTTP y las claves de primer nivel de la respuesta del primer símbolo
   (sin cuerpo). Ejemplo de cómo obtenerlo sin tocar yfinance: `yf.config.debug.hide_exceptions = False` en un paso de diagnóstico, o leer
   `t._data.cache_get(url, params=…)` a mano.
2. **Reintento de verdad (XS)**: el 2.º intento con un `yf.Ticker(symbol)` nuevo **y** `YfData.cache_get.cache_clear()` (o con `freq="quarterly"`,
   que es otra URL), y contar un 429 de la tabla con `_yf_rate_limited` (poner `hide_exceptions=False` alrededor de esa llamada).
3. **Rebajar el aviso (XS)**: si `info` está fresco y solo falta la tabla, el dato publicado sigue siendo el de `info` (con el filtro de EV de ADR,
   `:791-797`): cambiar el aviso a `/log` informativo en vez de `/fail`, o exigir 2 runs seguidos < 60 % antes de avisar. Y corregir el texto (D-03).
4. **Respaldo de la tabla (S)**: si `trailing` viene vacío, intentar `freq="quarterly", periods=1` (otra URL) y usar su columna «Current».
5. No actualizar yfinance por este motivo (1.8.0 no cambia nada aquí); sí por mantenimiento (D-08).

---

## 4. Límites gratuitos y escalado

### 4.1 Medido hoy (HECHO)

| tope | dónde | valor hoy | % |
|---|---|---|---|
| `MAX_REGISTRY_SYMBOLS` 400 | `feed_v2_common.py:92` | 259 filas (258 activas, 1 `dormant`) | **65 %** (aviso en el log de hoy) |
| `MAX_SITE_FILES` 12 000 | `feed_v2_common.py:366` | 2 888 | 24 % |
| `MAX_SITE_BYTES` 120 MB | `feed_v2_common.py:365` | 35 238 406 B | 29 % |
| `MAX_BYTES[manifest]` 600 KB (formato 1) | `feed_v2_common.py:361` | < 300 KB (no salta el aviso del 50 %) | < 50 % |
| `MAX_DATA_BYTES` v1 18 MB (jsDelivr 20 MB) | `sanity_check.py:50` | 9 911 679 B | **55 %** (50 % del límite de jsDelivr), sin aviso (C-01) |
| Presupuesto Yahoo v2 13 min | `feed_v2.py:61` | fetch completo 2 min 48 s (incl. 19 s de descarga del sitio) | ~15 % |
| Job `fetch` v2 25 min / v1 20 min | workflows | 2 min 48 s / ~4 min | < 20 % |
| Pages: sitio 1 GB, ancho de banda 100 GB/mes (blando), despliegue 10 min | docs de GitHub (ver nota) | sitio ~35 MB (3,5 %); `fetch` baja el sitio entero (35,6 MB) en cada run: ~2/día → ~2 GB/mes (2 %), más el cliente | bajo |
| Actions | docs de GitHub | repo público: runners estándar gratuitos; caché 10 GB | — |

Nota sobre los límites de GitHub: `docs.github.com` no es alcanzable desde este entorno (`getaddrinfo ENOTFOUND`). Las cifras salen de los
fragmentos del buscador (consulta del 2026-12-06) de las páginas oficiales
[GitHub Pages limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits) («soft bandwidth limit of 100 GB per month»,
«soft limit of 10 builds per hour… does not apply if you build and publish your site with a custom GitHub Actions workflow», «timeout if they take longer
than 10 minutes», «may be no larger than 1 GB») y [Actions limits](https://docs.github.com/en/actions/reference/limits) (6 h por job, 35 días por run,
uso gratuito de runners estándar en repos públicos, 10 GB de caché). No se ha visto la fecha de actualización de las páginas. **Alex debería abrirlas
y confirmar las cifras** (ver «Datos»).

### 4.2 Coste por símbolo (desde el código; HECHO con el log real)

* Yahoo, feed v2: **1 petición por símbolo `yahoo` que toca** (`Run.yf`, `feed_v2.py:338-340`) **+ 1 de intradía si es `hot`** (`:520-527`); + 1 si
  hay rebase o alta (10 años; tope 80/run); hasta 3 intentos si Yahoo devuelve vacío (`fetch_market_data.yf_history`). Real hoy: 219 que tocaban + 50 hot
  = **269** (coincide con el log). Tocan: `hot` cada run, `warm` cada 20 h, `cold` cada 6 días (`feed_v2_common.py:108`). CoinGecko: 1 lote de 250
  por run, independiente del registro. Noticias: ≤ 25 RSS de símbolos hot + 6 generales.
* Feed v1: ~2 peticiones por símbolo (8 d + histórico/intradía) + 2 por acción para el perfil (`info` hace 3 peticiones internas: `quoteSummary`,
  `v7/quote`, `timeseries` de `query1`) + 1 de tabla (INFERIDO del código de yfinance).

### 4.3 +100, +250, +500 símbolos (banco `tests/bench_manifest_escala.py --no-download`, mismo reparto que el registro; Yahoo simulado)

```
n     site2 bytes   ficheros  index.json  manifest.json(f1)  manifest-root  health.json  llamadas Yahoo run diario  topes rotos (validador)
259   41 994 202    2 957     42 989      315 406            25 102         31 202       282                        —            (avisos: MAX_REGISTRY 65 %, manifest 53 %)
359   57 979 114    4 080     59 588      435 217            34 438         42 911       384                        —            (avisos: MAX_REGISTRY 90 %, manifest 73 %)
509   82 349 524    5 789     84 528      617 568            48 647         60 731       537                        MAX_REGISTRY_SYMBOLS, MAX_BYTES[manifest] (+ index/health/manifest-root: longitud de `symbols`)
759  122 697 928    8 624    126 063      920 077            72 195         90 258       804                        + MAX_BYTES[index], MAX_SITE_BYTES
```
* Calibración: a n=259 el banco da 42,0 MB y el sitio real 35,2 MB (el banco sobrestima ~19 %: supone 10 años para todos). Medido vs. extrapolado:
  las filas 359-759 son **medidas del banco** (sintético); su traslado a la realidad es **INFERIDO**.
* **Qué se rompe primero**: `MAX_REGISTRY_SYMBOLS` a **401 filas (+142)** → el registro deja de cargar y el run falla entero (`load_registry_doc`).
  Con +100 (359): todo pasa, avisos al 90 % y 73 %. Con +250 (509): rompe el registro **y** `manifest.json` formato 1 (~1,3 KB/símbolo yahoo; banco:
  rotura a ~490; con la sobrestimación del banco, real **~490-590**). Con +500 (759): además `index.json` (120 KB) y el tamaño del sitio (120 MB).
* El tiempo no limita: ~0,45 s por petición real → 13 min ≈ 1 700 peticiones; a 759 símbolos el peor run diario son ~804 (INFERIDO). Pages 1 GB y
  12 000 ficheros tampoco antes de ~1 000 símbolos.
* **D-04 (medio)**: subir `MAX_REGISTRY_SYMBOLS` sin más traslada la rotura a `manifest.json` formato 1, que es el que lee el cliente hoy (según el
  comentario de `feed_v2_common.py:314`; el cliente no se ha visto). Antes de pasar de ~450 símbolos hay que mover el cliente a
  `manifest-root.json` + `s/<SYM>/manifest.json` y dejar de emitir (o de limitar) el formato 1.

---

## 5. Workflows y secretos

| workflow | permisos | SHA | concurrencia | rama `main` | secretos (paso) | estado |
|---|---|---|---|---|---|---|
| `ci.yml` | `contents: read` | sí | — | n/a | ninguno | OK; `actionlint` nunca corre (W-04) |
| `update-data.yml` | `contents: read`; `publish`: `contents: write` | sí | sí | **no** en `publish` (W-02) | `FRED_API_KEY` (fetch, con yfinance), `HC_UPDATE_URL` | — |
| `publish-feed-v2.yml` | `{}`; `fetch` read; `publish` `pages`/`id-token` | sí | sí | sí | `FRED_API_KEY`, `HC_UPDATE_V2_URL \|\| HC_UPDATE_URL` | nota BE-19 desfasada (W-06) |
| `personal-full.yml` | `{}`; job read | sí | sí | sí | `SUPABASE_*` (`\|\| vars`), `PERSONAL_FEED_TOKEN` | R-04, R-05, sin latido |
| `personal-nav.yml` | `{}`; job read | sí | sí | sí | ídem + `HEALTHCHECK_PERSONAL_NAV_URL` | R-04, R-05, M-03 |
| `nav-probe.yml` | `{}`; job read | sí | sí | **no** (R-03) | ídem | R-02 latente |
| `fund-probe.yml` | `{}`; job read | sí | sí | sí | `PROBE_ISINS` (paso con yfinance) | R-08 |
| `symbol-probe.yml` | `{}`; job read | sí | sí | sí | ninguno | OK |
| `fund-lag.yml` | `{}`; `publish` write a `probe-data` | sí | sí | sí | ninguno | D-06 |
| `keepalive.yml` | `contents`/`actions: write` | sí | sí | n/a | `github.token` | W-03; solo reactiva `update-data.yml` |
| `supabase-keepalive.yml` | `contents: read` | — | sí | n/a | `SUPABASE_*` (`\|\| vars`), `HC_SUPABASE_URL` | R-05 |

* Ningún workflow ha cambiado desde noviembre (`git diff ffe237c main -- .github` vacío). Ningún secreto sale a un log en los 35 logs leídos.
  Ninguno usa `pull_request_target` ni `workflow_run`; entradas de `workflow_dispatch` siempre por `env:`.
* Environments: solo `github-pages` en el YAML; sus reglas de protección no se han podido leer (403).
* Avisos de Node en las acciones (`DEP0005 Buffer()`, `DEP0040 punycode`) en el log del job `publish`: deprecaciones de las propias acciones, sin efecto hoy.

### 5.1 Cadencia real (AU-01 / W-01), 24-11 → 06-12 (HECHO, API de Actions; 126 runs)

```
Update market data   crons en ventana=51  runs schedule=23 (45%)  retraso h: min=0.3 mediana=3.7 max=7.0
Publish feed v2      crons en ventana=34  runs schedule=23 (68%)  retraso h: min=2.3 mediana=5.8 max=8.7
Personal full        crons en ventana=38  runs schedule=23 (61%)  retraso h: min=2.2 mediana=5.0 max=8.0
Personal NAV         crons en ventana=27  runs schedule=10 (37%)  retraso h: min=1.1 mediana=4.0 max=14.9
Fund lag             crons en ventana=77  runs schedule=23 (30%)  retraso h: min=0.3 mediana=2.5 max=5.3
workflow_dispatch: solo 4 de symbol-probe (27-11 y 29-11). 0 de Publish feed v2, Personal full y Personal NAV.
```
(«retraso» = desde el cron anterior más cercano: cota inferior, porque con crons descartados no se sabe a cuál corresponde cada run.)
**W-01 sigue (alto)**: el disparador externo no lanza nada; el feed v2 tenía 17,7 h al arrancar hoy a las 18:17; `personal-nav` corrió 0 veces el viernes 5-12.

* **D-05 (medio, sin confirmar)**: `publish-feed-v2.yml:311,358` usa `HC_UPDATE_V2_URL || HC_UPDATE_URL`. Si `HC_UPDATE_V2_URL` no existe, v2 manda su OK
  (hoy 18:21, `ALERTS:` vacío) **al mismo check** que v1, y tapa el «degraded» de v1 hasta su siguiente run. No se puede saber desde aquí (403 en la API
  de secretos; el log solo dice `HC: ***`). Que el check «Generate reports» siga en `degraded` desde el 4-12 sugiere que hay check propio (INFERIDO).

---

## 6. Pruebas y calidad

### 6.1 Ejecución (Python 3.13.18 local; CI usa 3.14; dependencias de `requirements*.txt` con `--require-hashes`)

```
$ python -m pytest -q -p no:cacheprovider
...
tests/test_backend_fixes2.py::test_BE14_source_y_published_tambien_son_texto_plano
  .../feedparser/util.py:80: DeprecationWarning: To avoid breaking existing software while fixing issue 310, a temporary mapping has been created
  from `updated` to `published` if `updated` doesn't exist. This fallback will be removed in a future version of feedparser.
2463 passed, 1 warning in 260.24s (0:04:20)
exit=0
real 4m20.827s

$ ruff check --select F scripts tests      # ruff 0.17.3 (el de requirements-dev.txt)
All checks passed!
exit=0
```
(2358 en noviembre → 2463: +105 de F5/F6, sonda con nombres y activación.)

### 6.2 Mutantes y huecos

* **M05 sigue vivo (HECHO)**: `REBASE_TOLERANCE = 0.02 → 0.20` en `feed_v2.py:52` sobre una copia; `pytest -x tests/test_feed_v2.py tests/test_feed_v2_neg.py
  tests/test_sanity_check_v2.py tests/test_manifest_escala.py` → `210 passed in 76.74s`. T-07 sigue abierto.
* T-01…T-08 de noviembre: ninguno añadido a `main` (T-01, T-02, T-03, T-04 y T-06 están en la rama sin fusionar).
* **D-09 (bajo, HECHO)**: `tests/test_fetch_market_data.py:808-850` simulan la tabla con un `_FakeTicker` que **lanza** excepciones
  (`RuntimeError("429")`) y comprueban `"valuation table attempt 2 failed"`; yfinance 1.7.0 no lanza nunca en ese camino (§3.2). Prueba tolerante: verde
  aunque el comportamiento real (silencio, 1 sola petición, 429 sin contar) sea otro. Recomendación: un test contra el `Quote` real de yfinance con
  `YfData.get` sustituido (como la reproducción de §3.2).
* Cobertura de zonas críticas: privacidad (guardia + controles negativos, pero R-06); publicación v2 (validador, continuidad, sha256, manifiestos 1 y 2
  byte a byte: bien); tope del manifest (avisos al 50 % probados en `test_limites_F5.py`).
* Contrato v2: `tests/test_contract_docs_v2.py` liga `docs/CONTRATO_FEED_V2.md` con el código; `index.json.lists` validado contra el registro. **No
  revisado** frente al cliente privado (no está en este repo).

---

## 7. Código muerto y mantenimiento

* **D-06 (bajo, HECHO)**: `fund-lag.yml` — `probe-data` tiene 160 líneas, la primera de 2026-11-18 y el último commit el 2026-11-25. El log de hoy:
  `##[notice]Registro con más de 7 días: el experimento ha terminado, no se mide (la primera línea tiene 17 días (> 7)).` Aun así corre (23 runs en la
  ventana) e instala yfinance **antes** de decidir (`fund-lag.yml:49-61`). Recomendación: desactivar o borrar el workflow (y su caché).
* Rama `claude/fix-revision-publico` (**D-02**, alto): 8 commits del 24-11 (R-01, R-02, R-03, R-05, R-06, S-01, F-01 e informe), sin PR
  (`pulls?state=all&head=…` vacío). `git merge-tree` contra `main`: **sin conflictos**. Pytest sobre la fusión: **2529 passed, 1 skipped** (ver «Anexo»). Recomendación: revisarla y
  abrir el PR (o rehacerla); cada día que pasa, R-01 sigue publicado.
* **D-08 (bajo)**: PR de Dependabot abiertos: #3 soupsieve 4.0 (desde el 13-11), #19 PyYAML 6.0.4, #20 ruff 0.17.6, #21 yfinance 1.8.0 (sube también
  `curl-cffi` 0.16.3 → 0.17.0 y quita `multitasking`). CI en verde en los cuatro. 1.8.0 no toca la tabla de valoración (§3.1).
* D-04 de noviembre (pandas 4): siguen los `Pandas4Warning` de yfinance en cada log; `requirements.in` sin `pandas<4`. feedparser avisa de que quitará
  el respaldo `updated→published` del que depende `fetch_market_data.py` (aviso de pytest arriba).
* Feed v1 vs v2: v1 sigue publicando 2 veces al día (`data.json` 9,9 MB) y es el único que trae perfiles/tabla de valoración, fondos de «Explorar» con
  *facts* y `staking`. Para retirarlo, el v2 tendría que cubrir esos bloques (INFERIDO: no se ha comparado con el cliente).
* Constantes que caducan: ninguna con fecha fija (festivos TARGET calculados). `personal_v2.nav_expected_date` (`:495`) no conoce festivos (aceptado).
* **D-07 (bajo, HECHO)**: fecha del NAV leído de la ficha en los 23 runs de `personal-full`: antigüedad de 1-2 días en días laborables y de **3-4 días**
  los fines de semana (p. ej. el NAV del jueves 3-12 sigue siendo el último el domingo 6-12 a las 15:56; el del viernes 28-11 no aparece hasta el lunes).
  Coherente con el desfase de la ficha que `nav-probe` quería diagnosticar (nunca ejecutado). El latido de `personal-nav` solo avisa a > 6 días.
* **S-01** (sombra): ya ha leído 3 veces (24-11 05:28, 30-11 19:41, 4-12 21:37 UTC); «puerta D7: EN CURSO · 2 de 10 días hábiles». A ~1 lectura cada 4
  días hábiles, D7 tardaría ~2 meses (INFERIDO). Arreglo en la rama sin fusionar (`e89cc62`).
* Documentación: README (l. 93, 98, 150, 293) sigue describiendo el disparador cada ~60 min y «hot cada 45 min, 98 peticiones»; la realidad son ~2
  runs/día y 269 peticiones (M-01 sigue).
* **D-10 (info)**: `fetch_market_data.py:69-82` publica una lista fija de 30 acciones («Explore tab universe»). Si coincidiese con posiciones del dueño
  sería una lista del dueño en un repo público. Pregunta para Alex; no se comenta su contenido aquí.

---

## 8. Estado de los hallazgos de noviembre

| id | estado en `main` | arreglo en la rama sin fusionar |
|---|---|---|
| R-01 huellas reversibles + texto en claro | **abierto** | sí (`d617e00`) |
| R-02 nav-probe imprime NAV | **abierto** (latente) | sí (`e7f346f`) |
| R-03 nav-probe sin `main` | **abierto** | sí (`af40b19`) |
| R-04 terceros antes del token | abierto | no |
| R-05 `\|\| vars.*` | **abierto** | sí (`ede3195`) |
| R-06 guardia solo `IE` | **abierto** | sí (`58f0f5d`) |
| R-07 barras/bytes en el log | abierto (visto hoy) | no |
| R-08…R-11 | sin cambios | no |
| W-01 disparador externo | **abierto** (re-medido arriba) | no |
| W-02…W-07 | sin cambios (W-07: ahora 4 PR de Dependabot, D-08) | no |
| F-01 cripto diminuta | **abierto** | sí (`3b0e3ce`) |
| F-03 `ROG.SW`, `TON` | `ROG.SW` pasado a `dormant`; `TON` sigue `not_listed` | — |
| S-01 franjas de la sombra | parcial (mide a veces) | sí (`e89cc62`) |
| S-03 | sin cambios | no |
| C-01 `data.json` v1 al 55 % | abierto (9,91 MB) | no |
| C-07 avisos al 50 % solo en log | abierto | no |
| T-01…T-08 | abiertos (M05 sigue vivo) | T-01…T-04, T-06 en la rama |
| M-01…M-04 | M-01, M-02, M-03 abiertos; M-04 parcial | no |
| D-04 pandas 4 / feedparser | abierto | no |

---

## Lo NO revisado y por qué

* Contenido servido por Pages y jsDelivr, llamadas reales a Yahoo/iShares/CoinGecko/FRED: sin red a esos hosts desde aquí.
* Secretos, variables, Environments, rulesets, aprobación de PR de forks, secret scanning: la API los niega (`HTTP 403 … not permitted through this proxy`).
* El cliente privado (dashboard) y qué formato de manifiesto consume: no está en este repo.
* El Worker del disparador externo: repo privado.
* Logs completos de todos los runs: solo los indicados (11 de v1, 23 de `personal-full`, el último de cada uno de los demás). Artefactos y
  `GITHUB_STEP_SUMMARY`: no.
* Python 3.14 local: la suite se ha pasado en 3.13 (CI, en 3.14, está en verde en todos los runs de la ventana).
* Páginas de docs.github.com: no alcanzables; cifras tomadas de los fragmentos del buscador (§4.1).
* Mutantes: solo se ha repetido M05 (sobre un subconjunto de 4 ficheros de tests), no una tanda nueva.

## Datos que debe aportar Alex

1. **Cuerpo y código HTTP de la tabla en un run 0/30** (confirma H1/H2/H3). En local, con las dependencias de `requirements.txt`:
   `python -c "import logging,yfinance as yf; logging.basicConfig(level=logging.DEBUG); yf.config.debug.logging=True; t=yf.Ticker('AAPL'); print(t.get_valuation_measures(freq='trailing', periods=0))"`
   y anotar la línea `response code=…` de la URL `fundamentals-timeseries` y si la tabla sale vacía. Repetirlo hasta pillar un momento 0/30 (el run
   de v1 de las ~02:30 UTC ha fallado 2 de 2 veces).
2. **¿Existe el secreto `HC_UPDATE_V2_URL`?** (Settings → Secrets and variables → Actions; solo el nombre). Si no existe, D-05 es real.
3. Qué check de Healthchecks es «Generate reports» (¿`HC_UPDATE_URL`?) y si su historial muestra el `degraded` desde el **2-12** (los logs lo dicen).
4. Estado del disparador externo (Worker): último lanzamiento correcto y respuesta de la API de GitHub (token, permiso `actions:write`, ref `main`).
5. Settings: protección de `main` y de `data`, aprobación de workflows de forks, Environment `github-pages` (ramas permitidas), secret scanning.
6. Confirmar las cifras de las dos páginas oficiales de límites (Pages y Actions) y su fecha.
7. ¿El cliente lee hoy `manifest.json` (formato 1) o ya `manifest-root.json`? (decide cuándo se rompe D-04).
8. R-10 y D-10: ¿el canario de `config/yahoo_shadow.json:13` o alguna de las 30 acciones de v1 es una posición tuya?

## Propuestas ordenadas por valor/coste

| # | propuesta | valor | coste |
|---|---|---|---|
| 1 | Revisar y fusionar `claude/fix-revision-publico` (R-01, R-02, R-03, R-05, R-06, S-01, F-01 + tests) — tras pasarle la suite completa (ver anexo) | alto (privacidad) | S |
| 2 | Tabla de valoración: motivo por símbolo en el log + reintento real (Ticker nuevo + `cache_clear`) + 429 contado (§3.5 puntos 1-2) | alto (cierra el diagnóstico) | XS |
| 3 | D-03: comparar la tabla con perfiles **frescos**, aviso a `/log` si `info` está bien, texto sin culpar a yfinance | medio (evita falsas alarmas) | XS |
| 4 | Confirmar D-05 (secreto `HC_UPDATE_V2_URL`) y, si falta, crear el check propio | medio | XS |
| 5 | Desactivar `fund-lag.yml` (D-06) | bajo, gratis | XS |
| 6 | W-01: revisar el Worker; mientras, README con la cadencia medida (M-01) y latido de `personal-full` | alto (frescura) | S |
| 7 | D-04: mover el cliente a `manifest-root.json` antes de pasar de ~450 símbolos; luego subir `MAX_REGISTRY_SYMBOLS` | medio (escalado) | M |
| 8 | T-07 (test de rebase al 5 % y al 1 %) y D-09 (test contra el `Quote` real) | medio | XS |
| 9 | Dependabot: fusionar ruff/PyYAML; yfinance 1.8.0 y soupsieve 4.0 tras un run manual de v1 y v2 | bajo | XS |
| 10 | C-01/C-07: aviso v1 al 50 % de `data.json` y avisos de topes como `/log` de Healthchecks | medio | S |
| 11 | R-04 (comprobar el hash de `scripts/` antes del paso con token) y R-07 (quitar barras/bytes del log) | medio | XS |

---

## Anexo: pytest sobre la fusión `main` + `claude/fix-revision-publico`

Árbol de `git merge-tree --write-tree main origin/claude/fix-revision-publico` (sin conflictos), extraído a una carpeta temporal; misma venv:

```
$ python -m pytest -q -p no:cacheprovider
2529 passed, 1 skipped, 1 warning in 248.71s (0:04:08)
exit=0

$ python -m pytest -q -rs tests/test_privacidad_lista_privada.py
SKIPPED [1] tests/test_privacidad_lista_privada.py:38: NO EJECUTADO: falta la lista privada (secreto de CI o variable de entorno local
PRIVATE_DENYLIST); la comprobación de la lista del dueño NO se ha hecho en este run
6 passed, 1 skipped
```
Lectura: la fusión es limpia y la suite pasa. El único test saltado es el que comprueba la lista privada; en CI solo se ejecutará si se crea el
secreto `PRIVATE_DENYLIST` y se pasa al paso de tests (revisar el `ci.yml` de la rama antes de fusionar: en PR de forks los secretos no llegan, así que
ahí seguirá saliendo «NO EJECUTADO»). No se ha revisado línea a línea el contenido de la rama: solo que fusiona, que pasa la suite y que el barrido de
privacidad de §1.1 no encuentra nada en sus commits.
