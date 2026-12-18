# AUD5 — Auditoría del fetch del feed de mercado (v1 y v2)

Fecha: 2026-12-13. Rama: `claude/aud5-fetch` (base `main` 9b060be). Alcance: **solo lectura**; lo único nuevo en el árbol es la sonda
(`scripts/probe_fetch.py`), sus pruebas (`tests/test_probe_fetch.py`), su workflow manual (`.github/workflows/fetch-probe.yml`), este informe y la
evidencia (`auditorias/logs_aud5/`). No se ha tocado ningún script, test, workflow ni `registry.json` existente.

Criterio aplicado (del dueño): **se publica lo que la fuente sirve, tal cual**; nunca se calcula ni se deriva una medida (ni P/E = precio/BPA, ni EV,
ni conversiones de divisa); si un dato no es coherente, «—». Todo gratis; avisar de cualquier límite gratuito por encima del 80 %.

Límites de esta auditoría (dichos claro): desde este entorno **no se alcanza Yahoo** ni GitHub Pages ni el almacenamiento de artefactos (proxy). Las
afirmaciones salen de (a) el código, (b) experimentos **sin red** con yfinance 1.7.0 real y un `YfData.get` falso que cuenta peticiones, (c) logs reales de
Actions y el `data.json` real de la rama `data` (sí alcanzables), (d) la API de Actions. Lo que solo se puede ver con una ejecución real queda como
**SOSPECHA** y tiene su comprobación en la sonda (sección F). No se inventa ningún resultado de Yahoo.

Leyenda de estado: **NUEVO** / **YA CONOCIDO (dónde)** / **REGRESIÓN**; y **CONFIRMADO** (evidencia: código, test, log, experimento) / **SOSPECHA** (qué falta).

---

## 0. Resumen (10 líneas)

1. El fetch funciona y es robusto (ritmo, 429, presupuestos, reutilización del feed anterior), y la valoración desde `info` (PR de valoración) se comporta en el run real como se diseñó: 26 de 30 desde info, 4 ADR bloqueados.
2. Contra el criterio «tal cual», v1 **publica cifras calculadas**: `market_cap_usd` y `fcf_yield` (conversión de divisa) y `dividend_yield` = tasa/precio, con relleno `0.0` cuando Yahoo no da nada (AX-01, AX-02).
3. Hay más derivados menores (analytics de fondos, `vix_50ma`, altcoin season, `fx_usd` invertido, `change_pct` de v2): decisión del dueño, uno a uno (AX-03).
4. El histórico de v1 está **ajustado por dividendos** y el de v2 no; el contrato no lo avisa en la tabla de equivalencias: un cliente que migre verá series distintas (AX-04).
5. Si se ejecuta el corte tal y como lo describe el README, desaparecen fundamentales, altcoin season y staking: **solo existen en v1** (AX-05).
6. Eficiencia: cada run gasta 1 petición HTTP de zona horaria por símbolo porque la caché de yfinance no se conserva (≈ +219 en v2); la tabla de valoración se pide 30 veces y solo aporta en 4 (AX-06, AX-07).
7. v1 pide 3 series por símbolo (`8d`, `max`, intradía `2d`), repite `max` de los fondos, `^GSPC` y EURUSD, y prueba ≈ 22 tickers cripto inexistentes en cada run (AX-08, AX-09).
8. Los contadores de «peticiones a Yahoo» de health no son peticiones HTTP: subestiman ≈ ×1,8 (AX-10). Minutos de Actions ≈ 1.000/mes: gratis (repo público); si fuera privado, 50 % de 2.000.
9. `data.json` = 9,9 MB (49,5 % de 20 MB de jsDelivr): se puede bajar a ≈ 8,3 MB sin cambiar el esquema, y servir aparte un `data-lite.json` de 77 KB sin romper clientes (AX-11).
10. Nada crítico. 0 críticos, 4 altos, 9 medios, 6 bajos. Las sospechas pendientes se resuelven con un solo run manual de la sonda (≈ 110 peticiones, 3-6 min).

---

## 1. Tabla de hallazgos

Severidad: crítico / alto / medio / bajo. Esfuerzo: S (≤ ½ sesión), M (1 sesión), L (> 1 sesión).

| ID | Sev. | Área | Estado / prueba | Evidencia | Impacto | Arreglo | Esf. |
|---|---|---|---|---|---|---|---|
| AX-01 | alto | D · criterio | NUEVO (respecto al criterio «tal cual»). CONFIRMADO (código + data.json real) | `fetch_market_data.py:1316-1335` `attach_usd`: `market_cap_usd = market_cap × tipo XXXUSD=X`; `fcf_yield = free_cashflow / market_cap` (ambos pasados a USD). `fetch_fx_usd` `:1283`. Log del run 49173999584: `fx_usd: CHF, DKK, EUR, TWD` | Se publican dos medidas que la fuente no sirve: conversión de divisa con un tipo de otro instante y un ratio propio. Contradicen el criterio. | Dejar de publicar `market_cap_usd` y `fcf_yield` (aditivo inverso: primero comprobar que el dashboard no los usa o mostrar «—»). Si se quiere comparar capitalizaciones, la comparación la hace el cliente con su etiqueta, no el feed. `fx_usd` (tipos de Yahoo tal cual) puede seguir. | M |
| AX-02 | alto | D · criterio | NUEVO. CONFIRMADO (código + log) | `fetch_market_data.py:660-682`: `dividend_yield = dividendRate / precio × 100`; si no, `trailingAnnualDividendYield×100`; si no, `dividendYield` con heurística de escala (`×100 si ≤ 0,02`); y **`0.0` si Yahoo omite todas las claves**. Log: cobertura `dividend_yield 30, dividend_rate 15` | La cifra publicada es casi siempre un cálculo propio (precio de otro instante que el de Yahoo) y los «0.0» afirman «no paga dividendo» cuando lo que pasa es que Yahoo no lo dice. La heurística de escala falla con rendimientos ≤ 0,02 % reales. | Publicar `dividendYield` de Yahoo tal cual (la sonda confirma su escala actual: AX-S03), y «—» (clave ausente) cuando falte. Mantener `dividend_rate` tal cual. Test de que nunca se publica `0.0` inventado. | S |
| AX-03 | medio | D · criterio | NUEVO (por el criterio). CONFIRMADO (código) | Derivados publicados: `compute_fund_analytics` (`:2026`, rentabilidades y volatilidad de los 4 ETF), `vix_50ma` (`:2488`, media de 50 sesiones), `altcoin_season` (`:2231`, cálculo propio sobre CoinGecko + Yahoo), `fx_usd` de v2 con `1/tasa` para pares USD/XXX (`feed_v2.py:701`), `change_pct`, `change_pct_7d`, `volume_ratio` en `latest` de v2 (`feed_v2.py:496-515`) | No es un error de datos, pero sí contrario al criterio. Algunos tienen equivalente servido por la fuente (ver tabla B: `chartPreviousClose`/`regularMarketChangePercent`, `price_change_percentage_7d/30d` de CoinGecko). | Decisión del dueño por campo: (a) sustituir por el dato servido cuando exista; (b) mantenerlo marcado como «calculado» en el contrato; (c) quitarlo. Recomendación: (a) para altcoin y `change_pct`; (b) para analytics y `vix_50ma`; `fx_usd` invertido → publicar solo los pares tal cual. | M |
| AX-04 | alto | D · contrato | NUEVO. CONFIRMADO (código + data.json real) | v1 usa `history()` con `auto_adjust` por defecto (True: ajustado por dividendos y splits); v2 `auto_adjust=False` (`feed_v2.py:340`). En el `data.json` real la primera barra de AAPL (1980-12-31) cierra en 0,1164 (serie ajustada). `docs/CONTRATO_FEED_V2.md:162` dice que v2 va sin ajustar, pero la tabla de equivalencias §6 no avisa de que v1 sí lo está | El dashboard que pase de v1 a v2 verá cambios en rentabilidades largas y en gráficos (las clases de reparto, varios % al año). Sin aviso parecerá un fallo. | Una línea en §6 del contrato: «v1 `history` = cierre ajustado por dividendos; v2 = sin ajustar; no son comparables». Si el cliente necesita el ajustado, v2 puede publicar además `Adj Close` tal cual (viene en la misma respuesta: B-01). | S |
| AX-05 | alto | Plan de corte | PARCIALMENTE CONOCIDO (FIXES_FEED_V2 §10 y CONTRATO §6 dicen «siguen en v1»; nadie lo cruza con README «Corte» punto 2). CONFIRMADO (documentos) | README «Corte (retirar el feed viejo)» punto 2: «Queda por borrar `update-data.yml`, la rama `data`… y las funciones de v1 que v2 no usa». v2 no tiene fundamentales, altcoin season ni staking | Ejecutado así, el dashboard pierde perfiles y valoración, altcoin season y staking sin sustituto. | Antes del corte: llevar a v2 los perfiles (fichero por acción o `fundamentals.json`), staking y altcoin, o decidir expresamente que se pierden. Condición previa al corte en el README. | L |
| AX-06 | medio | E · peticiones | NUEVO (S-03 de REVISION_COMPLETA hablaba del coste de `history_metadata`, no de la zona horaria). Mecanismo CONFIRMADO (código + experimento); magnitud SOSPECHA (falta run real: AX-S01) | yfinance 1.7.0 pide `/v8/finance/chart?range=1d` para la zona horaria antes del primer `history()` de cada símbolo si no está en `~/.cache/py-yfinance/tkr-tz.db`; los workflows no conservan esa carpeta. Experimento: 2 símbolos con caché vacía = `chart 1d ×2 + chart 1mo ×2`; segunda llamada = solo 2 (`logs_aud5/exp_salida.txt`) | ≈ +219 peticiones por run de v2 y ≈ +58 (+ ≈ 90 de altcoin) por run de v1: más exposición al 429 sin ningún dato a cambio. | `actions/cache` (restore/save) solo de `~/.cache/py-yfinance` (el SHA que ya usa `personal-full.yml`), clave por semana; o `yf.set_tz_cache_location()` a una carpeta del workspace cacheada. Sin cambio de datos. | S |
| AX-07 | medio | E · peticiones | NUEVO. CONFIRMADO (log real) | `fetch_stock_profile` (`:1041-1080`) pide SIEMPRE la tabla (`get_valuation_measures`) tras `info`, con un reintento. Run real: «tabla, medidas con valor: Market Cap 0/30, EV 0/30, P/E 0/30… EV/EBITDA 29/30, EV/Revenue 30/30»; «26 de 30 desde info»; cobertura publicada `ev_ebitda 29 (info 29)`, `ev_revenue 30 (info 30)`: la tabla no rellenó ningún hueco de los 26 | ≈ 26 peticiones (más reintentos) por run sin efecto. | Pedir la tabla solo si es ADR (currency ≠ financialCurrency) o si `info` no trae alguna medida de las que la tabla puede dar. Mantener la línea de diagnóstico con 1 símbolo. | S |
| AX-08 | medio | E · peticiones | NUEVO. CONFIRMADO (código) | v1, por cada uno de los 58 símbolos de lista: `fetch_symbol` pide `8d` (`:360`) y `attach_histories` pide `max` + intradía `2d` (`:534-555`, `:517`). Además `compute_fund_analytics` vuelve a pedir `max` de los 4 ETF; `build_benchmarks` pide `^GSPC` (ya en índices); `fetch_fx_usd` pide `EURUSD=X` (ya en forex) | ≈ 58 + 4 + 1 + 1 peticiones duplicadas por run. | Tomar precio y cambio de la misma serie `max` (es el mismo dato servido, no un cálculo nuevo) y reutilizar las series ya descargadas en analytics, benchmarks y FX (memo por símbolo dentro del run). | M |
| AX-09 | bajo | E · peticiones | NUEVO. CONFIRMADO (log real) | Altcoin season: ≈ 22 tickers `XXX-USD` «No data found, symbol may be delisted» en cada run, y un `HTTP 404 quoteSummary` (el respaldo de zona horaria vía `info`) | ≈ 40-60 peticiones inútiles por run (con la de zona horaria de cada una). | Usar el cambio servido por CoinGecko (`price_change_percentage=30d,90d…` en `/coins/markets`, misma llamada que ya se hace) o, como mínimo, una lista negativa persistente de tickers inexistentes. | S |
| AX-10 | bajo | E · observabilidad | NUEVO. CONFIRMADO (código + experimento) | v2 `health.json` publica `yahoo_calls` y `yahoo_requests` = llamadas con ritmo (`fm._YF_REQS`, `feed_v2.py:767`), no peticiones HTTP. `Ticker.info` = 3 HTTP (quoteSummary + quote + timeseries), primer `history` = 2. Log v2: «269 peticiones a Yahoo (268 llamadas)»; real estimado ≈ 490 | Las decisiones de escalado (400 símbolos, cadencia) se toman con una cifra ≈ ×1,8 menor de la real. | Contador que envuelve `YfData.get` (como hace la sonda) y publicar `yahoo_http` junto a los actuales. Aditivo. | S |
| AX-11 | medio | E · tamaño | YA CONOCIDO (C-01 de REVISION_COMPLETA_NOV2026: 55 % de 18 MB, sin aviso). Plan NUEVO. CONFIRMADO (data.json real) | `data.json` real 9.902.300 B (gzip 2.175.632). El histórico es ≈ 95 %. Simulado sin cambiar el esquema: volumen entero → 9,72 MB; parte mensual (> 5 años) solo con `close` → 8,60 MB; intradía solo de la última sesión → 8,30 MB (gzip 1,83 MB). Un «lite» sin `history`/`intraday` = 76.625 B (gzip 18.696) | 49,5 % del tope de 20 MB de jsDelivr; crece con cada símbolo. El v1 descarga 2,16 MB comprimidos aunque solo quiera precios. | Fase 1 sin romper: publicar además `data-lite.json` (mismo esquema sin `history`/`intraday`) y aviso de sanity al 50 %. Fase 2 (solo si el cliente lo admite): recortes de arriba. No partir `data.json` en sitio: los clientes viejos lo leen entero. | S/M |
| AX-12 | medio | D · intradía | NUEVO. CONFIRMADO (data.json real + código) | `fetch_intraday_history` pide `period="2d", interval="5m", prepost=True` (`:517`). En el feed real, AAPL trae 369 barras desde 2026-12-10 04:00 (2 sesiones con pre y post) | ≈ la mitad del intradía publicado es de la sesión anterior; cuesta tamaño (AX-11) y puede confundir si el cliente supone una sola sesión. | Decidir: si el cliente solo pinta hoy, recortar a la última sesión (la de la última barra, tal cual). Si usa la anterior como referencia, documentarlo en el contrato. | S |
| AX-13 | medio | D · sanity | 5.3 YA CONOCIDO (FIXES_VALORACION_DESDE_INFO); el resto NUEVO. CONFIRMADO (código) | `sanity_check.py`: `VALUATION_TABLE_MIN_FRACTION` mide la tabla, no lo publicado; `PROFILE_COVERAGE_DROP` solo vigila el recuento de `market_cap`; no hay comprobación de la regla ADR sobre lo publicado (que un perfil con currency ≠ financialCurrency no lleve P/E, PEG, P/S, P/B ni EV) | Una regresión que vuelva a publicar P/E de ADR en moneda mezclada, o que pierda P/E en 20 acciones, pasaría «OK». | Añadir en sanity: (1) invariante ADR sobre lo publicado (error); (2) caída de cobertura por campo frente al feed anterior (aviso > 30 %); (3) quitar o recalibrar el aviso de la tabla. | M |
| AX-14 | medio | C · valoración ADR | YA CONOCIDO (5.4 de FIXES_VALORACION_DESDE_INFO). Alternativa NUEVA. SOSPECHA (falta run real: AX-S02) | Para ASML, TSM y NVO la línea local (`ASML.AS`, `2330.TW`, `NOVO-B.CO`) cotiza en la moneda en que reporta: su `info` debería traer P/E, P/E forward, PEG, P/B y EV **en una sola moneda**, servidos tal cual. AMS.SW (cotiza CHF, reporta EUR) no tiene línea en EUR | Hoy los 4 ADR publican «—» en 6 medidas. | Si la sonda lo confirma: publicar, para el ADR, las medidas de la línea local tal cual, con `valuation_source: "<línea local>"` y su divisa. Sin conversión. AMS.SW sigue en «—». Decisión del dueño (es otro listado, aunque mismo emisor). | M |
| AX-15 | medio | Licencias | PARCIALMENTE CONOCIDO (README: riesgos de Yahoo e iShares). CNN, RSS y CoinGecko NUEVO aquí. CONFIRMADO (código); la interpretación legal es SOSPECHA (no soy abogado) | Se redistribuye por Pages y jsDelivr: precios y fundamentales de Yahoo (términos de uso personales), índice Fear & Greed de CNN (endpoint no oficial), titulares RSS de terceros (Yahoo, MarketWatch, CNBC, Investing, CoinDesk, Cointelegraph), CoinGecko (exige atribución en el plan gratuito), alternative.me (pide atribución) | Riesgo de que una fuente bloquee o reclame; el feed es público. | Atribución visible en el contrato y el dashboard (CoinGecko, alternative.me, BCE si se usa); valorar quitar CNN; noticias: publicar solo título + enlace (ya es así: comprobar). Ver tabla C. | S |
| AX-16 | bajo | F · sondas existentes | NUEVO. CONFIRMADO (experimento `logs_aud5/exp_lazy_meta.py`) | En yfinance 1.7.0 `history_metadata` es un `Mapping` perezoso: leer `tradingPeriods` (lo hace `dict(...)`) dispara una petición `chart range=5d` extra. `scripts/symbol_probe.py:102` hace `dict(tk.history_metadata or {})` (su docstring dice «una petición») | +1 petición por símbolo en la sonda de símbolos. `fetch_market_data._tag_currency` usa `.get("currency")`: 0 extra (CONFIRMADO). | En `symbol_probe.py`, leer solo las claves necesarias con `.get`. Nota en el código para que nadie haga `dict(history_metadata)`. | S |
| AX-17 | bajo | Ruido de log | YA CONOCIDO (D-04). CONFIRMADO (log) | 893 líneas de `Pandas4Warning` (inplace) en el job fetch de v1 | Esconde los avisos útiles. yfinance 1.8.0 quita esos `inplace`. | Al subir a 1.8.0 (AX-19) desaparecen; mientras, filtro de warnings acotado a `yfinance`. | S |
| AX-18 | bajo | D · escala GBp | NUEVO. SOSPECHA (AX-S04) | v1 no tiene acciones `.L` (divisas de `stocks` en el feed real: CHF, DKK, EUR, USD), pero el registro de v2 tiene 10 en GBp. Si los perfiles pasan a v2 (AX-05), `marketCap` de Yahoo para `.L` puede venir en GBP mientras el precio va en GBp | Capitalización ×100 o /100 si se etiqueta con la divisa del precio. | La sonda imprime `currency`, `financialCurrency` y `marketCap` de AZN.L. Publicar `cap_currency` tal cual la sirva Yahoo; si no lo dice, «—». | S |
| AX-19 | bajo | E · dependencias | NUEVO. CONFIRMADO (diff de la rama de Dependabot) | Rama `dependabot/pip/yfinance-1.8.0` (+ curl-cffi 0.16.3→0.17.0). Cambios: limpieza de `inplace`, `_fix_unexplained_level_shifts` (solo con `repair=True`: no nos afecta), redondeo de precios, `tz_localize(nonexistent='shift_forward')`, noticias vía GraphQL, módulos nuevos de resultados GAAP. Sin cambios en `quote.py` (tabla) ni en la config | Riesgo bajo; posible cambio en claves de `info`, en `history_metadata` y en el número de peticiones. | Antes de fusionar: lanzar la sonda en la rama con 1.8.0 y comparar con 1.7.0 (claves de info, currency de meta, tabla, conteo HTTP). | S |

Recuento: **crítico 0 · alto 4 · medio 9 · bajo 6** (19 hallazgos). Regresiones: ninguna.

---

## 2. Lo que SÍ está bien

- **Valoración desde `info`** (PR de valoración, fusionado el 13-12): en el run real, 26 de 30 desde info y los 4 ADR (AMS.SW, ASML, TSM, NVO) sin P/E, PEG, P/S, P/B ni EV mezclando monedas. La regla ADR distingue mayúsculas y minúsculas (GBp ≠ GBP). Cobertura publicada coherente con la regla (`pe_trailing 24 (info 28)` = 28 − 4).
- **PEG**: la sospecha de que `info` no traía PEG queda **REFUTADA**: `pegRatio` llega (25 de 30 en info; 22 publicados tras quitar ADR).
- **Ritmo y 429**: hueco 0,15-0,35 s, pausa cada 40, pausa larga ante 429 y abandono a los 3 seguidos / 6 totales; presupuestos de 14 y 18 min; el job de v1 tarda 3 min 20 s y el de v2 2 min 44 s: margen amplio frente a los timeouts (20 y 25 min).
- **Reutilización segura**: si Yahoo no da histórico, v1 reutiliza el anterior marcándolo (`history_stale`) y nunca reutiliza el intradía; perfiles con antigüedad máxima (60 días) y aviso a los 7.
- **`history_metadata` para la divisa**: `_tag_currency` usa `.get("currency")` tras `history()`: 0 peticiones extra (CONFIRMADO por experimento; resuelve la duda S-03).
- **v2**: un fichero por símbolo, niveles hot/warm/cold, rebase por mediana, ventana de 10 años con recorte por año (crecimiento acotado), puerta de frescura, sanity estricto con avisos desde el 50 % de cada tope.
- **Seguridad de workflows**: acciones fijadas por SHA, `pip --require-hashes`, inputs por variable de entorno (nunca interpolados en `run:`), permisos mínimos, tests que lo vigilan.
- **Tests**: la red real está bloqueada en la suite (`tests/conftest.py`); la suite completa pasa (ver sección G).
- **Minutos de Actions**: ≈ 1.000/mes; repo público → gratis. Sin límite gratuito por encima del 80 % en ninguna parte (ver E).

---

## 3. A) Inventario: de dónde sale cada dato

### 3.1 Feed v1 (`data.json` en la rama `data`, servido por jsDelivr)

Cadencia: cron `17 6,11,15,21 * * *`; real ≈ 1,7 runs/día (26 en 14,9 días; W-01 YA CONOCIDO). Si falla una fuente, se reutiliza el valor del feed anterior
cuando el código lo prevé (indicado abajo); si no, la clave falta.

| Sección / campo | Fuente | Petición | Si falta | Unidad · divisa · hora | ¿Tal cual? |
|---|---|---|---|---|---|
| `stocks/indices/commodities/forex/funds[].price`, `change_pct` | Yahoo chart `8d` | 1 por símbolo (+ zona horaria) | símbolo con precio antiguo (health) | divisa de Yahoo (`_tag_currency` desde meta) | precio sí; `change_pct` calculado entre dos cierres |
| `…[].history` | Yahoo chart `max`, `auto_adjust=True` | 1 por símbolo | reutiliza la anterior (`history_stale`) | cierre **ajustado** por dividendos; diario 5 años y mensual antes (`downsample_history`) | ajustado por Yahoo; el muestreo mensual es nuestro |
| `…[].intraday`, `intraday_tz` | Yahoo chart `2d` 5m con pre/post | 1 por símbolo | vacío (nunca reutilizado) | hora local del mercado sin zona + `intraday_tz` IANA | sí (2 sesiones: AX-12) |
| `stocks[]` perfil (sector, márgenes, deuda, analistas…) | Yahoo `info` | 3 HTTP | perfil del feed anterior ≤ 60 días | fracciones pasadas a % (×100) | escala cambiada; valor sí |
| `stocks[]` valoración | `info` + tabla `get_valuation_measures` | 3 + 1 HTTP | ídem | `cap_currency` = divisa de cotización | sí (regla ADR); tabla solo para huecos y ADR |
| `stocks[].dividend_yield` | calculado | — | `0.0` | % | **no** (AX-02) |
| `stocks[].market_cap_usd`, `fcf_yield` | calculado con `fx_usd` | 1 por divisa | se quita | USD | **no** (AX-01) |
| `fx_usd` | Yahoo `XXXUSD=X` | 1 por divisa | reutiliza el anterior | USD por unidad | sí |
| `funds[]` analytics | calculado sobre `max` | 1 por ETF (duplicada) | — | % | **no** (AX-03) |
| `funds[]` ficha | iShares (página pública del producto) | 1 por ETF | anterior | divisa del fondo | sí |
| `rates`, `cpi`, `cpi_meta` | FRED (API con clave) | pocas | reutiliza anterior | % ; IPC índice | sí |
| `market_mood` (VIX, Fear & Greed, altcoin) | Yahoo `^VIX` 3mo; CNN (no oficial); alternative.me; CoinGecko + Yahoo | 1 + 1 + 1 + ≈ 91 | anterior | — | VIX sí; `vix_50ma` y altcoin **no** |
| `benchmarks` | Yahoo `^GSPC` 90d, `URTH` | 2 (1 duplicada) | — | — | sí |
| `heatmap`, `sector_heatmap` | de `stocks` | 0 | — | — | agregación propia |
| `news` | RSS (6 fuentes) | 6+ | anterior | UTC | título + enlace |
| `staking` | API pública de Lido | 1 | anterior | % | sí |
| `health` | propio | 0 | — | — | — |

### 3.2 Feed v2 (GitHub Pages, un fichero por símbolo; `registry.json` 259 símbolos)

Registro: yahoo 240 (hot 49, warm 170, cold 21 activos + 1 dormido) y crypto 18. Divisas: USD 171, EUR 21, GBp 10, CHF 7, CNY 6, USd 6, GBP 4…
Unidades: currency 197, points 24, rate 22, subunit 16. Cadencia: cron `47 7,13,21 * * 1-5` y `47 9,18 * * 0,6` + disparador externo; real ≈ 1,5 runs/día
en la ventana medida.

| Fichero | Fuente | Refresco | Si falta | Unidad · divisa | ¿Tal cual? |
|---|---|---|---|---|---|
| historia por año | Yahoo chart diario `auto_adjust=False` (OHLCV; se descartan Adj Close, Dividends, Splits) | hot ≥ 0,75 h, warm ≥ 20 h, cold ≥ 144 h; huecos con `period_for_gap` | símbolo aplazado/fallido en health | `currency` y `unit` del registro (`price_unit_divisor` para GBp/USd) | sí (sin ajustar) |
| `latest` | de la historia | cada run | `stale` | ídem | precio sí; `change_pct`, `change_pct_7d`, `volume_ratio` calculados |
| intradía | Yahoo 5m (solo hot) | cada run | — | hora local + zona | sí |
| cripto | CoinGecko `/coins/markets` top 250 | cada run | `not_listed` (TON) | USD, `round(price, 8)` (F-01 YA CONOCIDO) | sí |
| `macro.json` | FRED + mood (sin altcoin) + calendario FRED | cada run | anterior | — | `fx_usd` con pares invertidos (AX-03) |
| noticias | RSS de Yahoo por símbolo (25 hot) | cada run | — | UTC | título + enlace |
| `health.json` | propio | cada run | — | `yahoo_calls` no son HTTP (AX-10) | — |

---

## 4. B) Datos disponibles que no capturamos (yfinance 1.7.0)

Coste: **0** = ya viene en una respuesta que pagamos; **+1/símbolo** = petición nueva por símbolo. Riesgo: de escala/coherencia o de licencia.
Nada de esto está implementado. Lo marcado SOSPECHA lo confirma la sonda (AX-S…).

| ID | Dato | De dónde | Coste | Valor | Riesgo | Notas |
|---|---|---|---|---|---|---|
| B-01 | `Adj Close` | misma respuesta de `history(auto_adjust=False)` (CONFIRMADO, experimento) | 0 | alto (resuelve AX-04 sin recalcular) | bajo | v2 lo descarta hoy |
| B-02 | `Dividends`, `Stock Splits` (y `Capital Gains` en ETF/fondos) | misma respuesta (CONFIRMADO) | 0 | alto: splits explícitos en lugar de deducirlos con la mediana del rebase; calendario de dividendos tal cual | bajo | en v2 solo los eventos (pocas filas) |
| B-03 | meta del chart: `regularMarketPrice`, `regularMarketTime`, `chartPreviousClose`, `fiftyTwoWeekHigh/Low`, `regularMarketDayHigh/Low`, `regularMarketVolume`, `longName`, `instrumentType`, `firstTradeDate`, `exchangeTimezoneName` | `history_metadata` tras `history()` (claves CONFIRMADAS en la respuesta falsa; presencia real SOSPECHA: AX-S01) | 0 (no leer `tradingPeriods`: AX-16) | alto: precio y cierre anterior **servidos** (sustituye `change_pct` calculado) y hora del dato | bajo | |
| B-04 | `earningsTimestamp` (próximos resultados), `exDividendDate`, `dividendDate`, `lastSplitFactor/Date` | `info` (ya pagado en v1) | 0 en v1 | alto para el dashboard (calendario) | bajo (fechas en epoch UTC) | SOSPECHA de cobertura fuera de EE. UU. (AX-S03) |
| B-05 | `sharesOutstanding`, `floatShares`, `bookValue`, `trailingEps`, `forwardEps` | `info` | 0 en v1 | medio | medio: publicar solo tal cual, nunca recombinar | |
| B-06 | `fiftyTwoWeekHigh/Low`, `52WeekChange`, `averageVolume`, `targetHigh/Low/MedianPrice`, `recommendationKey` | `info` | 0 en v1 | medio | bajo | hoy solo `target_mean` y `recommendation_mean` |
| B-07 | ETF: `netExpenseRatio`, `totalAssets`, `ytdReturn`, `category`, `fundFamily` | `info` del ETF | +3 HTTP por ETF | medio (sustituye analytics calculados: AX-03) | bajo | hoy los 4 ETF usan la ficha de iShares |
| B-08 | `Ticker.calendar` (resultados y dividendos) | quoteSummary `calendarEvents` | +1/símbolo | medio (B-04 ya cubre casi todo) | bajo | |
| B-09 | estados financieros (`income_stmt`, `balance_sheet`, `cashflow`) | fundamentals-timeseries | +1 por estado y símbolo | medio-bajo | medio (volumen, escala) | cifras declaradas, sin ratios |
| B-10 | `funds_data` (top holdings, pesos por sector) | quoteSummary `topHoldings` | +1/ETF | medio | medio (licencia del proveedor de datos del fondo) | |
| B-11 | recomendaciones, cambios de rating, insiders, holders | quoteSummary | +1 por módulo | bajo | alto (licencia, volumen) | no recomendado |
| B-12 | opciones | `/v7/finance/options` | +1 por vencimiento | bajo | alto | no recomendado |
| B-13 | ESG (`sustainability`) | quoteSummary | +1 | bajo | alto (licencia de Sustainalytics) | no recomendado |

Prioridad por valor/coste: B-01, B-02, B-03 (gratis y resuelven AX-03/AX-04) → B-04 → B-06 → B-05 → B-07 → resto.

---

## 5. C) Lo que no podemos coger bien: fuentes alternativas gratuitas y legales

Ordenadas por valor/esfuerzo. Ninguna implica scraping de páginas que lo prohíban. Licencias según lo que publica cada fuente; la lectura legal fina
es del dueño (**riesgo de redistribuir por Pages/jsDelivr**: el feed es público).

| # | Necesidad | Fuente | Cobertura | Límite gratis | Licencia / redistribución | Fiabilidad | Esfuerzo | Integración sin calcular |
|---|---|---|---|---|---|---|---|---|
| C-01 | P/E, PEG, P/B, EV de ADR | Yahoo, `info` de la **línea local** (ASML.AS, 2330.TW, NOVO-B.CO) | 3 de 4 ADR; AMS.SW sin alternativa | sin cambio | la misma de hoy (Yahoo) | la de Yahoo | S | publicar tal cual con `valuation_source` (AX-14) |
| C-02 | tipos de cambio de referencia | **Frankfurter** (tipos del BCE) o la API del portal de datos del BCE | ≈ 30 divisas, diario ≈ 16:00 CET | sin clave; uso razonable | datos del BCE: reutilización libre citando la fuente | alta (oficial) | S | publicar los pares tal cual (base EUR), sin invertir; la sonda prueba 1 petición |
| C-03 | IPC de España / zona euro | **Eurostat** (HICP) o **INE** (API Tempus) | completa | sin clave | Eurostat: reutilización con atribución (CC BY 4.0); INE: con cita | alta | S | sustituye la serie de FRED (que es copia de Eurostat) por la original |
| C-04 | cifras declaradas de emisoras de EE. UU. (y 20-F) | **SEC EDGAR** `companyfacts` (XBRL) | emisoras registradas en la SEC | 10 peticiones/s; exige un User-Agent con contacto (**no** usar el correo del dueño sin preguntarle) | dominio público (gobierno de EE. UU.) | muy alta | M | solo cifras declaradas (ingresos, BPA declarado, acciones); **no** sirve ratios → no resuelve P/E sin calcular |
| C-05 | cifras declaradas de emisoras UE | **filings.xbrl.org** (informes ESEF) | emisoras de la UE con ESEF | API pública | condiciones del sitio; datos del emisor | media-alta (cobertura irregular) | M | igual que C-04 |
| C-06 | ficha de ETF (TER, patrimonio, cartera) | páginas de producto y KID de la gestora | por gestora | — | iShares: términos de uso del sitio (YA CONOCIDO en README) | alta | ya hecho | ya integrado |
| C-07 | cripto | **CoinGecko** (ya en uso) | top 250 | plan Demo ≈ 30 llamadas/min y 10.000/mes: hoy ≈ 3-5 al día, **muy por debajo del 80 %** | exige atribución visible | alta | S | usar `price_change_percentage` servido para altcoin (AX-09) |
| C-08 | sentimiento | **alternative.me** (ya en uso) | cripto | sin clave | pide atribución | media | S | — |
| C-09 | tipos y macro EE. UU. | FRED (ya en uso) | amplia | clave gratuita | **algunas series tienen copyright de terceros** (p. ej. índices S&P, ICE): revisar cada serie antes de redistribuir | alta | S | — |
| — | No recomendadas | Stooq (condiciones poco claras), Alpha Vantage (25/día, términos restrictivos), Financial Modeling Prep (250/día, prohíbe redistribuir), CNN Fear & Greed (endpoint no oficial: ya en uso, valorar quitarlo) | | | | | | |

Límites gratuitos por encima del 80 %: **ninguno** (CoinGecko < 1 %, Actions 0 % por ser público, jsDelivr 49,5 % del tamaño máximo de fichero, Pages 30 %
del tope propio de 120 MB).

---

## 6. D) Corrección: fallos silenciosos y contrato

- Derivados contra el criterio: AX-01, AX-02, AX-03.
- `dividend_yield = 0.0` cuando Yahoo no dice nada (AX-02) es el único caso en que el feed **afirma** algo que la fuente no dijo.
- Filtros que descartan en silencio (correctos, pero sin rastro en health): precio objetivo fuera de 0,2-5× el precio; `dividend_yield` > 30 %. Recomendado: contarlos en la línea de cobertura.
- Contrato: AX-04 (ajustado frente a sin ajustar) y AX-12 (2 sesiones de intradía) no están en `docs/CONTRATO_FEED_V2.md`.
- `sanity_check.py` (v1) **sí** comprueba: lista blanca de claves, cotas numéricas de perfiles, tamaño 3-18 MB, regresión frente al feed anterior, frescura y aviso de tabla. **No** comprueba: regla ADR sobre lo publicado, cobertura por campo, aviso al 50 % de tamaño, coherencia `cap_currency` frente a `currency` (AX-13).
- `sanity_check_v2.py`: esquema estricto, continuidad y avisos desde el 50 % de cada tope (CONFIRMADO en el log: aviso de `MAX_REGISTRY_SYMBOLS` 65 %).

---

## 7. E) Eficiencia y robustez

### 7.1 Peticiones por run (estimación por código + experimento; el total real lo da AX-10 / la sonda)

| Feed | Concepto | Llamadas | HTTP reales |
|---|---|---|---|
| v1 | 58 símbolos × (`8d` + `max` + `2d`) | 174 | 174 + 58 zona horaria |
| v1 | 30 perfiles × (`info` + tabla) | 60 | 90 + 30 (+ reintentos) |
| v1 | FX, ETF analytics, benchmarks, VIX | ≈ 11 | ≈ 11 |
| v1 | altcoin (≈ 91 tickers) | ≈ 91 | ≈ 180 (zona horaria de cada uno) |
| v1 | **total Yahoo** | ≈ 336 | **≈ 545** |
| v2 | 219 historias + 49 intradía hot | 268 (log: 269) | ≈ 219 + 219 zona horaria + 49 ≈ **490** |

Con AX-06 + AX-07 + AX-08 + AX-09: v1 ≈ 300 HTTP y v2 ≈ 270 HTTP por run (−45 %).

### 7.2 Tiempos, concurrencia, 429

Sin concurrencia (secuencial con ritmo). Job fetch v1: 3 min 20 s; v2: 2 min 44 s. Reintentos: `yf_history` hasta 3 (también con respuesta vacía);
429 con pausa y abandono. Ningún 429 en los logs revisados.

### 7.3 Minutos de Actions (API de Actions, 29-11 → 13-12, 14,9 días; `logs_aud5/minutos_actions.txt`)

Facturables (redondeo por job): ≈ 496 en la ventana → **≈ 996 min/mes**. v1 387, v2 303, CI 183, personal-full 44, fund-lag 28, resto < 25.
Repo público: **gratis**. Si fuera privado (plan Free, 2.000 min): 50 %, por debajo del 80 %.

### 7.4 Tamaño de `data.json` y cómo partirlo sin romper clientes

Por secciones: stocks 51,7 %, indices 20,2 %, commodities 11,9 %, forex 10 %, funds 5,8 %; el histórico ≈ 95 %. Plan (AX-11):
1. **Aditivo, sin riesgo**: `data-lite.json` = `data.json` sin `history` ni `intraday` (77 KB; 19 KB comprimido). El cliente nuevo lee el lite cada pocos minutos y el completo solo al abrir un gráfico. `data.json` sigue igual para el cliente viejo.
2. **Recortes compatibles** (si el cliente lo admite, verificándolo): volumen como entero, tramo mensual (> 5 años) solo con `close`, intradía de la última sesión → 8,3 MB (gzip 1,83 MB).
3. **No** partir `data.json` en varios ficheros en su sitio (rompe el v1).
4. Aviso de sanity al 50 % del tope (hoy no lo hay).

### 7.5 Escalado

- **400 símbolos en v2** (tope del registro): ≈ 340 historias por run → ≈ 680 HTTP sin caché de zona horaria, ≈ 390 con ella. Tiempo ≈ 4-5 min (lejos de 25). Pages: 35 MB → ≈ 55 MB (46 % de 120 MB); ficheros 2.888 → ≈ 4.460 (37 % de 12.000).
- **12-24 meses**: v2 recorta a 10 años por año → crecimiento acotado (≈ +1 fichero por símbolo y año, y se borra el más viejo). v1 crece ≈ 252 barras diarias por símbolo y año dentro de la ventana de 5 años diaria (la parte vieja pasa a mensual): ≈ +3-5 % al año.
- **Plan B si Yahoo bloquea**: (1) la caché de zona horaria y AX-07/08/09 reducen la exposición a la mitad; (2) bajar la cadencia warm; (3) para FX e IPC hay fuentes oficiales (C-02, C-03); (4) para precios de acciones **no hay** sustituto gratuito y redistribuible equivalente: el feed tendría que publicar «—» y la fecha del último dato (ya lo hace con `stale`).
- **yfinance 1.8.0** (AX-19): volver a sondear claves de `info`, `history_metadata.currency`, tabla de valoración y conteo HTTP con `fetch-probe.yml` en la rama de Dependabot.

---

## 8. F) Sondas (escritas y probadas con datos falsos; NO ejecutadas, nada programado)

- `scripts/probe_fetch.py` — sonda de solo lectura. Por símbolo: `history` 1y `auto_adjust=False` (peticiones HTTP de datos —sin contar cookie y crumb, 1-3 por proceso— con la caché de zona horaria vacía, columnas, eventos, claves y valores de una lista blanca de `history_metadata`, sin tocar `tradingPeriods`); segunda `history` (ahorro de la caché); `info` (peticiones, qué campos candidatos trae, valores de una lista blanca); tabla de valoración (solo `EQUITY`); intradía 5m `2d` (sesiones). Opcional `--frankfurter` (1 petición). Ritmo ≥ 1,5 s, tope de 140 peticiones HTTP, para ante un 429; salida 0/1/2. Nunca imprime crumb, cookies ni URL.
- `tests/test_probe_fetch.py` — 19 pruebas sin red: conteo por endpoint, lista blanca (no salen crumb, URL ni claves fuera de lista), parada por 429, tope, símbolos inválidos (salida 2 sin peticiones), que no escribe ficheros, que restaura `YfData.get`, Frankfurter con respuesta falsa, y estructura del workflow (solo `workflow_dispatch`, `contents: read`, sin secretos ni artefactos, timeout ≤ 15, mismos SHA que `valuation-probe.yml`, inputs por env).
- `.github/workflows/fetch-probe.yml` — solo `workflow_dispatch`, inputs `symbols` y `frankfurter`, sin secretos. **GitHub solo ofrece «Run workflow» para ficheros que existen en la rama por defecto**: hay que fusionarlo antes de lanzarlo (después se puede elegir rama, p. ej. la de yfinance 1.8.0).

Qué confirma cada sospecha (lanzar con la lista por defecto, 15 símbolos, ≈ 110 peticiones, 3-6 min):

| Sonda | Sospecha | Qué mirar en el log | Resultado que confirma / refuta |
|---|---|---|---|
| AX-S01 | AX-06, B-03 | «history 1y … (1.ª llamada, caché tz vacía): peticiones HTTP» y «(2.ª llamada…)»; «history_metadata, claves» | `chart:1d 1` en la primera y no en la segunda → confirma AX-06; lista de claves de meta reales |
| AX-S02 | AX-14 / C-01 | `info, valores` de ASML frente a ASML.AS, TSM frente a 2330.TW, NVO frente a NOVO-B.CO, AMS.SW | la línea local con `currency = financialCurrency` y `trailingPE`/`pegRatio`/`enterpriseValue` presentes → confirma |
| AX-S03 | AX-02, B-04 | `dividendYield`, `trailingAnnualDividendYield`, `dividendRate`, `exDividendDate`, `earningsTimestamp` en JPM, SAN.MC, AZN.L | escala de `dividendYield` (¿0,0x o x?) y cobertura de fechas fuera de EE. UU. |
| AX-S04 | AX-18 | `currency`, `financialCurrency`, `marketCap` y `currentPrice` de AZN.L | si `marketCap / sharesOutstanding` ≈ precio/100 → la cap viene en GBP (solo para diagnosticar; nunca se publica el cociente) |
| AX-S05 | AX-07 | «tabla, medidas con valor» en acciones no ADR | si sigue sin aportar nada que `info` no tenga → confirma el ahorro |
| AX-S06 | AX-12 | «intradía: N barras, M sesiones» | M = 2 → confirma |
| AX-S07 | AX-10 | «RESUMEN: … peticiones HTTP a Yahoo» | ratio HTTP / llamadas |
| AX-S08 | B-01/B-02 | «columnas» y «eventos en 1 año» (SWDA.L, AAPL) | presencia de `Adj Close`, `Dividends`, `Stock Splits`, `Capital Gains` |
| AX-S09 | C-02 | `--frankfurter` | respuesta con fecha y tipos → fuente viable (si el host cambió, la sonda lo dirá: no se ha podido comprobar desde aquí) |

---

## 9. Plan de implementación por fases

Cada fase es una sesión con su rama y su PR (el PR lo abre Alex). «Modelo recomendado»: **gama alta** para cambios que tocan contrato, criterio o varios
módulos; **gama media** para cambios acotados con tests claros.

| Fase | Contenido | Hallazgos | Riesgo | Modelo recomendado |
|---|---|---|---|---|
| 0 | Fusionar la sonda; lanzarla una vez en `main` y otra en la rama de yfinance 1.8.0; anotar resultados en este informe | AX-S01…S09, AX-19 | nulo (solo lectura) | gama media |
| 1 | Eficiencia sin cambio de datos: caché de zona horaria en ambos workflows, tabla solo cuando aporte, reutilizar series dentro del run v1, altcoin sin tickers muertos, contador HTTP en health, arreglo de `symbol_probe.py` | AX-06, 07, 08, 09, 10, 16, 17 | bajo (mismos datos; tests de igualdad de salida) | gama media |
| 2 | Criterio «tal cual» en v1: `dividend_yield` servido y «—» en lugar de 0.0; retirar `market_cap_usd` y `fcf_yield` (coordinado con el dashboard) | AX-01, 02 | medio (cambia lo publicado) | gama alta |
| 3 | Contrato y sanity: avisos de ajustado/sin ajustar e intradía; invariante ADR y cobertura por campo en sanity; aviso de tamaño al 50 %; atribuciones | AX-04, 12, 13, 15 | bajo | gama media |
| 4 | Datos gratis de la misma respuesta en v2: `Adj Close`, eventos, meta servida (precio/cierre anterior) y decisión campo a campo de los derivados | B-01, 02, 03; AX-03 | medio (esquema aditivo) | gama alta |
| 5 | Tamaño: `data-lite.json` aditivo y, si el cliente lo admite, recortes | AX-11 | bajo-medio | gama media |
| 6 | Valoración de ADR desde la línea local (si la sonda lo confirma) y fuentes oficiales de FX/IPC | AX-14; C-02, C-03 | medio | gama alta |
| 7 | Antes del corte: llevar perfiles, staking y altcoin a v2 (o decidir perderlos) | AX-05, AX-18 | alto (migración) | gama alta, en 2 sesiones |

---

## G. Verificación de lo entregado en esta rama

- Suite completa (`python -m pytest -q`) con yfinance 1.7.0 / pandas 3.1.0 en un entorno local de pruebas: **2668 passed** (incluidas las 19 nuevas y los guardias de privacidad y de workflows sobre todo el árbol).
- `ruff check --select F scripts tests`: sin errores.
- `py_compile scripts/*.py tests/*.py`: sin errores.
- Evidencia: `auditorias/logs_aud5/` (extractos de logs sin datos del dueño, minutos de Actions, experimentos sin red y su salida).
