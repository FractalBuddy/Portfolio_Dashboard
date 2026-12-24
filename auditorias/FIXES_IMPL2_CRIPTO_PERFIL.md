# FIXES_IMPL2_CRIPTO_PERFIL — historial cripto propio + altcoin season en sombra + `p.json` de acciones + ajustes de la sonda

Rama `claude/youthful-shannon-yo745s`, base `main` `350fe65`. Sin PR (pedido así). Un commit por punto:

| Commit | Bloque / punto |
|---|---|
| `ca95130` | 1 · P-B: redacción de `yahoo_requests` en el contrato |
| `e71cca7` | 1 · P-D: la sonda compara cada ventana corta también con la `1mo` del fetch v2; tope 64 peticiones |
| `d382f12` | 1 · P-E: `URTH` en la lista por defecto de la sonda (11 símbolos; máximo 16) |
| `c76f018` | 2 · historial diario propio de cripto (`crypto/h/<id>.json`) y altcoin season en sombra (`crypto/altcoin_season.json`) |
| `3e1b3a8` | 3 · estadísticas de acciones `s/<SYM>/p.json` |
| (último) | 4 · fuga de un falso entre tests (ver §4.2), una línea del README e informe |

Nada de lo ya publicado cambia de forma: los ficheros y campos nuevos son aditivos. `registry.json`, P2, P3 y P6 están sin tocar; el registro sigue en 358/400. v1 (`fetch_market_data.py`, `data.json`) sigue intacta: `git diff 350fe65 -- scripts/fetch_market_data.py` sale vacío. No he subido yfinance (sigue en 1.7.0). El único workflow tocado es el de la sonda, y solo en comentarios y en la descripción de la entrada (actionlint OK). `.claude/settings.json` está sin tocar.

---

## 1. Bloque 1 — sonda y contrato

**P-B.** El párrafo de `health.json` dice ahora que `yahoo_requests` cuenta llamadas espaciadas a yfinance, reintentos incluidos, y que **no** son peticiones HTTP (cada llamada hace de 1 a 3). La cifra real de peticiones es `run.yahoo_http.total`.

**P-D.** `scripts/probe_ax08.py` compara cada ventana corta con dos referencias:
- la larga de siempre;
- la `1mo` con `auto_adjust=False`, que es lo que pide hoy `Run.yf` (`period_for_gap(≤20) = "1mo"`).

Detalles:
- Cuando la referencia empieza después que la ventana corta, el veredicto es «no cubre», no «distinto». Es lo que pasa con `1mo` frente a la ventana de 90 d: el informe lo marca «NO APLICA».
- Coste con la lista por defecto: 47 peticiones (36 de histórico y 11 de zona horaria). El tope `MAX_HTTP` pasa de 48 a 64 y está documentado.
- Un 429 sigue parando en seco, igual que antes.

**P-E.** `URTH` entra en `DEFAULT_SYMBOLS` (11 símbolos; `MAX_SYMBOLS` sigue en 16). He actualizado los tests y la descripción del workflow.

Controles negativos (cada uno muta el código, corre los tests de la sonda y lo restaura):

| Control | Resultado |
|---|---|
| NEG-PD1: sin la referencia `1mo` | 4 failed |
| NEG-PD2: `1mo` con el `auto_adjust` por defecto | 2 failed |
| NEG-PD3: sin el veredicto «no cubre» | 2 failed |
| NEG-PE1: sin `URTH` | 3 failed |

`tests/test_probe_ax08.py`: 32 passed.

---

## 2. Bloque 2 — historial diario propio de cripto y altcoin season en sombra

### 2.1 Qué hace

`scripts/crypto_history.py` (nuevo) y `Run.build_crypto_history` / `Run.build_altcoin` en `feed_v2.py`.

**Conjunto seguido.** BTC más las 75 primeras por capitalización que pasan el filtro **estático** de v1 (`_alt_is_excluded` con lista de símbolos y regex de nombre). Unas 10 de esas 75 son fondos o estables que solo excluyen las categorías; el índice las excluye igual que v1, y el margen sobre 50 lo cubre. Lo comprobé con el top real del 19-12-2026: quedan ~65 altcoins válidas.

**Punto diario.** Sale del lote de `/coins/markets` que el run **ya** pide: cero peticiones nuevas.
- El último run del día UTC sustituye el punto de hoy (idempotente).
- Solo cuenta un precio **fresco** (`last_updated` de hoy).
- Si CoinGecko falla, o la moneda no trae precio fresco, no se escribe nada: nada arrastrado ni inventado, y lo anterior se copia byte a byte.
- Cada punto lleva su origen: `"r"` (run) o `"b"` (relleno).

**Relleno.** `GET /coins/{id}/market_chart?vs_currency=usd&days=365&interval=daily`, **sin clave**, como `_cg_markets` hoy.
- Como mucho 6 monedas por run, con 13 s entre llamadas (sin clave, ~5/min por IP).
- Para en seco con el primer 429, sin reintentos.
- Un 404 marca la moneda como hecha.
- Solo rellena días que faltan, nunca el de hoy, y no sustituye ningún punto.
- La marca de las 00:00 UTC cuenta como cierre del día anterior.

**Entradas y salidas del conjunto.** Una moneda que sale se conserva sin puntos nuevos, con `out_since`, y se retira a los 30 días. El tope es de 160 ficheros. Si vuelve, empieza de nuevo y se rellena.

**Índice.** `crypto/altcoin_season.json` reutiliza `fm.compute_altcoin_season`, con el cambio a 90 d sacado del historial propio (tolera hasta 5 días de hueco en la base, como v1).
- Se calcula **una vez al día**, sobre el día cerrado (`as_of` = ayer); dentro del día se copia el anterior.
- Las 4 llamadas de categorías de v1 se hacen solo en ese cálculo diario.
- Campos: `schema, as_of, window_days: 90, n, status`, y además `beat_btc` e `index` **solo** con `ok`.
- Con menos de `ALT_MIN_COINS` (30): `insufficient_history` y sin `index`.

**Log.** Pone nuestro valor al lado del de v1 si `FEED_V1_PATH` apunta a un `data.json`; si no, escribe «no disponible en este run». Ver pregunta Q5.

**Health.** Gana `crypto_history: {coins, days_min, days_median, index_status}`, aditivo y al final.

**Manifiesto.** Formato 1: `manifest.json` lista `crypto/h/*` como cualquier fichero. Formato 2: van en su propio trozo, `crypto/h-manifest.json`, con `groups: {"crypto/h": huella}` en `manifest-root.json` (aditivo). Así `files` de la raíz no pasa de su tope de 20 y no hay colisión con los símbolos.

**Validador.** Rechaza:
- puntos no finitos o fuera de rango, y orígenes que no sean `r`/`b`;
- fechas repetidas, desordenadas o futuras;
- `as_of` distinto del último punto;
- un id inadmisible o que no coincide con la ruta;
- más de 400 puntos, más de 160 ficheros o un fichero demasiado grande;
- `index`/`beat_btc` sin `ok`, `n < 30` con `ok`, o `index ≠ round(100·beat/n)`.

### 2.2 Decisiones y supuestos

1. **Nombre `crypto/h/<id>.json` por id de CoinGecko.** El id es único y estable; el símbolo no lo es.
2. **«Punto diario» = el del último run del día UTC.** Los runs no caen al cierre, así que el punto de un día no es exactamente el cierre UTC. El de relleno sí es el de CoinGecko a las 00:00. Por eso el índice usa el día **cerrado** de ayer, que tras el relleno es el de CoinGecko.
3. **`market_chart` con `interval=daily`.** Según la documentación, el plan gratuito/Demo da puntos a las 00:00 UTC y como mucho 365 días hacia atrás. **No pude abrir las páginas de CoinGecko** (el proxy de esta sesión no permite el host): las cifras salen de resultados de búsqueda y deben confirmarse (Q8). La forma `{"prices": [[ms, precio], …]}` es la documentada; no se ha visto una respuesta real en esta sesión.
4. **Arreglo durante los tests.** El símbolo del fichero se toma del lote ya normalizado (`normalize_coins`). Antes, una moneda rellenada sin precio fresco perdía el fichero y se volvía a pedir en cada run. Además, una fila que `normalize_coins` descarta ya no entra en el conjunto, para no pedirla en vano.

### 2.3 Viabilidad y coste del relleno

| Concepto | Llamadas |
|---|---|
| Punto diario | 0 (reutiliza `/coins/markets`) |
| Categorías para el índice | 4 por día, unas 120 al mes |
| Relleno inicial | unas 76, una sola vez; a 6 por run, unos 13 runs (1-2 días a la cadencia actual) |
| Relleno de monedas nuevas en el top | estimado, no medido: unas 5-15 al mes |
| **Total** | **unas 200 el primer mes y unas 135 al mes después** |

- Con el plan Demo (clave) el límite es de 10.000 al mes: el coste es menos del 2 %.
- Sin clave no hay cupo mensual publicado, pero el límite por minuto es bajo y compartido por IP en los runners de GitHub. Por eso el relleno va a 13 s y para con el 429.
- Tiempo añadido por run mientras rellena: unos 65 s (5 huecos de 13 s) más unos 10 s de las categorías una vez al día.

**Conclusión: viable sin clave y sin pagar.** El índice puede salir `ok` en cuanto estén rellenadas al menos 30 altcoins válidas del top-50, es decir en uno o dos días, si CoinGecko no limita. Si limita, se reanuda en el run siguiente sin inventar nada. Sin relleno (por ejemplo, con 429 sostenidos), harían falta 90 días de acumulación.

La clave **no** se usa ni aparece en el código ni en los logs. Las URLs no se imprimen: los errores se registran solo por tipo de excepción.

### 2.4 Tests y controles negativos

`tests/test_impl2_crypto_history.py`: 43 tests con CoinGecko falso. Cubren:
- historial continuo con relleno;
- día repetido (idempotente, gana el último run);
- hueco sin run, y precio no fresco;
- moneda que deja de tener precio fresco;
- entrada y salida del top, retirada a los 30 días y vuelta;
- fallo de CoinGecko (todo byte a byte, cero llamadas);
- 429 en el relleno (unidad y run completo);
- índice suficiente (igual que `compute_altcoin_season` con nuestro cambio), insuficiente y sin BTC;
- log con v1;
- validador (12 rechazos);
- que el resto del sitio no cambia: mismo run con y sin el bloque, todo fichero previo idéntico byte a byte salvo manifiestos y `health.json`, y en esos ningún campo previo cambia.

| Control negativo | Resultado |
|---|---|
| NEG-B2-1: idempotencia rota (gana el primer run del día) | 1 failed |
| NEG-B2-2: el relleno escribe el día de hoy | 1 failed |
| NEG-B2-3: un precio no fresco cuenta | 1 failed |
| NEG-B2-4: se arrastra el último punto | primero **3 passed**: hueco en los tests. Añadí `test_moneda_que_deja_de_tener_precio_fresco_no_arrastra_el_de_ayer`; ahora 1 failed |
| NEG-B2-5: `ALT_MIN_COINS = 1` | 1 failed |
| NEG-B2-6: el validador sin el mínimo de 30 | 1 failed |
| NEG-B2-7: el 429 sigue con la siguiente moneda | 2 failed |
| NEG-B2-8: con CoinGecko caído no se copia lo anterior | 1 failed |

Tests existentes que tuve que adaptar (marcados `REQUISITO CAMBIADO` en el código):
- `test_feed_v2`: hay 4 llamadas de categorías y `crypto_history` al final de `health`;
- `test_sanity_check_v2`, `test_manifest_escala`, `test_site_download`: el trozo `crypto/h-manifest.json` y `groups`;
- `test_contract_docs_v2`: los ejemplos nuevos.

---

## 3. Bloque 3 — `s/<SYM>/p.json`

### 3.1 Qué hace

`scripts/profile_v2.py` (nuevo, funciones puras) y `Run.build_profiles` en `feed_v2.py`.

**Candidatas.** Símbolos `kind: yahoo` activos con `unit` `currency`/`subunit`, sin `^…`, `…=X` ni `…=F`: hoy son 276.
- El registro **no** dice qué es una acción (no tiene campo de tipo): lo dice Yahoo con `quoteType`.
- Lo que no es acción (unos 55 ETF) recibe un `p.json` de 65 B, `{schema, s, as_of, quote_type}`, para que el run no lo vuelva a pedir hasta 90 días después.

**Una sola `fetch_stock_profile` por acción**, la de v1 sin tocar.
- Para las estadísticas B-05…B-07 hace falta el `info` crudo, que la función no devuelve.
- Lo recojo envolviendo `fm.parse_stock_profile` **durante la llamada**: la envoltura solo guarda el `info` que recibe y llama a la original. Se restaura en `finally`.
- Así v1 queda byte a byte igual.

**Bloques por divisa.** Cada bloque con importes lleva su `currency` tal cual (`GBp` ≠ `GBP`); sin divisa conocida, no sale.

| Bloque | Contenido |
|---|---|
| `profile` (sin divisa) | campos de `parse_stock_profile`/`fetch_stock_profile` con sus nombres y convenciones de v1. **Sin `dividend_yield`** (Q1) |
| `valuation` | `market_cap`, `enterprise_value` en la divisa de cotización. No sale si se cotiza en subunidad (Q3) |
| `price` | `target_mean` (de v1), `targetHigh/Low/MedianPrice` (banda 0,2-5× del precio, como v1, y ordenados entre sí), `fiftyTwoWeekHigh/Low` (de Yahoo, los dos o ninguno, coherentes con el precio). No sale si la divisa de Yahoo no casa con la del registro |
| `per_share` | `trailingEps`, `forwardEps`, `bookValue`, `dividend_rate`, **solo** si cotización y estados van en la misma divisa. En un ADR no se publica (Q4) |
| `financials` | `ebitda`, `total_cash`, `total_debt`, `free_cashflow` en `financialCurrency` |
| `stats` | nombres y **fracciones** de Yahoo tal cual: `heldPercentInstitutions`, `shortPercentOfFloat`, `payoutRatio`, `52WeekChange`; recuentos `sharesShort`, `floatShares`, `sharesOutstanding`; y `recommendationKey` |
| `calendar` | epoch de Yahoo: `earningsTimestamp`, `earningsTimestampStart/End`, `exDividendDate`, `dividendDate` |

`source` vale `info` o `table` según las marcas internas de `fetch_stock_profile`.

**Incoherente = ausente.** Se descartan:
- precios objetivo desordenados o fuera de banda;
- 52 semanas al revés o lejos del precio;
- `floatShares` mayor que 1,5 × `sharesOutstanding`;
- inicio de resultados posterior al fin;
- fracciones fuera de rango;
- `recommendationKey` desconocido o `none`;
- fechas a más de 3 años vista.

**Cadencia** (`pf.plan`).
- Nuevas primero; después las vencidas (7 días o más; las que no son acción, 90), de la más antigua a la más nueva.
- Cupo **diario** de ⌈N/7⌉, contando las ya refrescadas ese día. Lo interpreté así porque el feed corre cada ~60 min: un «1/7 por run» refrescaría todo varias veces al día.
- Tope duro de 60 por run (`PROFILE_MAX_PER_RUN`).
- Se aplaza sin fallar si `yahoo_dead()` (presupuesto de 13 min agotado o Yahoo abandonado por 429), o tras 5 fallos seguidos (como `attach_profiles`).

**Nunca peor.** Si Yahoo falla, o trae menos de la mitad de los campos de un `p.json` anterior que tenía 8 o más, se conserva el anterior tal cual. Lo que no toca refrescar se copia del sitio anterior.

**Peticiones.** Cuentan en `run.yahoo_http` con las clases que ya existían (`quoteSummary`, `quote`, `timeseries`, dentro de la lista cerrada del validador). No hace falta ninguna clase nueva.

**Manifiesto.** `p.json` entra en `manifest.json` y en el trozo `s/<SYM>/manifest.json` como cualquier fichero del símbolo.

**`index.json` no cambia.** **No** he añadido `has_profile`: el cliente de formato 2 ya ve `p.json` en el trozo del símbolo, y así `index.json` queda idéntico.

**Validador.** Esquema cerrado con rangos, y además:
- `s` igual que la ruta;
- lo que no es acción solo lleva el tipo;
- una acción lleva `source` y algún bloque, y ningún bloque vacío;
- `per_share` en la misma divisa que los demás bloques con importes;
- objetivos ordenados, 52 semanas por parejas y ordenadas;
- calendario como mucho 3 años vista;
- sin marcado; tamaño ≤ 6 KB; solo para símbolos de Yahoo del registro.

### 3.2 Nombres de campo comprobados

No pude pedir nada a Yahoo desde aquí (el host no está en la lista del proxy). Lo comprobado:
- `Ticker.info` de yfinance 1.7.0 se monta con los módulos `financialData`, `quoteType`, `defaultKeyStatistics`, `assetProfile` y `summaryDetail` de quoteSummary, más `/v7/quote` (`scrapers/quote.py`, `_fetch_info`).
- La lista `info_retired_keys_price` (que incluye `fiftyTwoWeekHigh/Low` y `52WeekChange`) **solo** alimenta `fast_info`; no borra nada de `info`.
- Todos los campos pedidos figuran en la lista de candidatos de `scripts/probe_fetch.py` (`CANDIDATES`), **salvo `heldPercentInstitutions` y `sharesShort`**. Esos dos son de `defaultKeyStatistics`, el mismo módulo que `heldPercentInsiders`, que v1 ya publica. No los he visto en una respuesta real: Q7.
- `numberOfAnalystOpinions` ya sale como `profile.analyst_count`; no se repite.
- `forwardEps`, `trailingEps` y `bookValue` sí existen, pero se publican solo en misma divisa (Q4).
- Ningún campo pedido quedó fuera por no existir.

### 3.3 Medidas (base: sitio real publicado, descargado de GitHub Pages el 19-12-2026)

| | Hoy | + bloque 2 | + bloque 2 + `p.json` (las 277 candidatas) |
|---|---|---|---|
| `manifest.json` (tope 600 KB) | 417.586 B = **69,6 %** | 426.864 B = **71,1 %** | 456.471 B = **76,1 %** |
| Ficheros del sitio (tope 12.000) | 3.695 = 30,8 % | 3.773 | 4.050 = 33,8 % |
| `total_bytes` (tope 120 MB) | 49.437.307 | 50.396.457 (+1,9 %) | 50.676.644 (+2,5 %) = 42,2 % |

- `p.json` con todos los campos: 1.246 B; ADR: 1.142 B; no acción: 65 B. Queda algo por debajo de los 1,5-3 KB previstos porque los bloques no repiten divisas ni nombres.
- Trozo de símbolo más grande (AAPL, 12 ficheros): 1.401 → 1.508 B de 4.000; 13 de los 16 ficheros permitidos.
- `manifest-root.json`: unos 100 B más, por `groups`.

**Por debajo del 80 %: no hay aviso que dar ni pregunta que hacer.** Con todo dentro, el `manifest.json` de formato 1 se queda en un 76 %, cerca de ese umbral; el validador ya avisa (por encima del 50 %) de que el cliente debería pasar al formato 2.

**Tiempo** (estimado, no medido contra Yahoo):
- unos 2-4 s por acción (2 peticiones espaciadas de 0,15-0,35 s más la latencia);
- con 60 por run, unos 2-4 min, que se suman a los ~2,5 min del run real de hoy (149 s);
- en total, dentro del presupuesto de 13 min de Yahoo;
- el arranque completo (276 candidatas) lleva unos 5 runs.

### 3.4 Tests y controles negativos

`tests/test_impl2_profiles.py`: 31 tests con `info` sintético en la forma de Yahoo (ninguna petición real). Cubren:
- todos los campos (documento exacto);
- ningún relleno ni derivado (`dividend_yield` nunca);
- campos ausentes, ADR con dos divisas, subunidad (`GBp`), incoherentes;
- `info` vacío, lo que no es acción, origen de la valoración;
- `plan` (nuevas primero, cupo diario, 90 días, tope);
- run completo (`p.json` en ambos manifiestos con sha256 correcto, validador en verde);
- **`latest.json` y todo lo demás idénticos byte a byte con y sin `p.json`** (salvo manifiestos, que solo ganan las entradas nuevas, y `health.json`, que solo difiere en `duration_s`);
- 429 a mitad de lote (aplaza y conserva);
- escalonado y tope;
- nunca vacío ni peor;
- `p.json` anterior inválido;
- validador (12 rechazos más símbolo no Yahoo y tamaño).

| Control negativo | Resultado |
|---|---|
| NEG-B3-1: relleno 0.0 (`dividend_yield` publicado) | 2 failed |
| NEG-B3-2: el validador admite `dividend_yield` | 1 failed |
| NEG-B3-3: mezcla de divisas (`per_share` en un ADR) | 1 failed |
| NEG-B3-4: capitalización en subunidad | 1 failed |
| NEG-B3-5: el validador sin la regla de divisas | 2 failed |
| NEG-B3-6: sin tope por run | 2 failed |
| NEG-B3-7: sin cupo diario | 1 failed |
| NEG-B3-8: sustituye por uno peor | 1 failed |
| NEG-B3-9: no copia el anterior | 2 failed |
| NEG-B3-10: publica objetivos incoherentes | 1 failed |
| NEG-B3-11: sigue pidiendo tras abandonar Yahoo | ver abajo; finalmente 1 failed |

NEG-B3-11 necesitó dos correcciones:
- **Hueco en el test.** En el test original solo tocaba una acción, así que el control pasaba. Puse dos acciones y cadencia de 1 día.
- **Mutación en el sitio equivocado.** La mutación del primer intento cayó en **otro** `yahoo_dead()` (el de `run_symbols`). La rehice anclada al bucle de perfiles; ahora falla como debe.

---

## 4. Bloque 4 — verificación final

### 4.1 Comandos y salidas

```
# base: main 350fe65 en un worktree aparte (scratchpad/base)
python -m pytest -q -p no:cacheprovider tests        -> 2821 passed, 1 warning in 447 s

# tras los cambios
ruff check --select F scripts tests                   -> All checks passed!
actionlint                                            -> rc=0, sin salida
python -m pytest -q -p no:cacheprovider tests         -> 1.ª pasada: 68 failed, 2829 passed (ver 4.2)
python -m pytest -q -p no:cacheprovider tests         -> 2.ª pasada, tras el arreglo: 2897 passed, 1 warning in 494 s
```

**2.897 = 2.821 de la base + 76 nuevos**:
- 43 del historial cripto;
- 31 de `p.json`;
- 2 de la sonda.

El aviso es el mismo que en la base.

### 4.2 Lo que falló en la primera pasada completa

Lo introduje yo en el bloque 3. `tests/bench_escala_v2.install_fakes` sustituye `fm.fetch_stock_profile` sin restaurarlo, y `tests/test_bench_escala_v2.py` lo llama dentro del mismo proceso. Los tests de valoración que corrían después (`test_valoracion_desde_info`, `test_tabla_valoracion_D01`, `test_tabla_sin_marketcap`) heredaban el falso.

Arreglo: el fixture del bench restaura también `fetch_stock_profile` y, por higiene, `crypto_history.fetch_market_chart` (bloque 2). Repetí la batería completa una vez más por eso.

### 4.3 Run simulado de punta a punta

Script en el scratchpad de la sesión (no está en el repo). Usa el registro **real** (358 símbolos) con Yahoo, CoinGecko (250 monedas) y perfiles falsos, sin red; hace dos runs seguidos (18 y 19-12-2026) y valida por CLI.

| | run1 | run2 (con el sitio anterior) |
|---|---|---|
| Entradas en `manifest.json` | 3.920 (442.776 B) | 3.980 (449.293 B) |
| `p.json` listados | 60 | 120 |
| `crypto/h/*` listados | 76 | 76 |
| `altcoin_season.json` listado | sí | sí |
| sha/bytes erróneos | **0** | **0** |
| `manifest-root.json` | `groups: ["crypto/h"]` | `groups: ["crypto/h"]` |
| `health.run.yahoo_http` | presente (0: los falsos no hacen HTTP) | presente |
| `health.crypto_history` | `coins: 76`, `days 1/1` | `coins: 76`, `days 2/2` |
| Índice | `insufficient_history` (n=5) | `insufficient_history` (n=11; relleno a 6 monedas/run) |
| `sanity_check_v2.py` | rc=0 | rc=0 |

Avisos del validador: los topes por encima del 50 % (manifiesto 74-75 % en este sitio sintético; registro 90 %, que ya avisaba antes) y «sin sitio anterior» en run1.

Llamadas en los dos runs:
- `market_chart`: 6 + 6;
- categorías: 4 + 4;
- perfiles: 60 + 60.

### 4.4 Sin peticiones reales en los tests

El `conftest.py` (autouse) bloquea DNS, `connect` y curl_cffi para todo host no local. Cualquier petición real haría fallar el test, y los 2.897 pasan. Los tests nuevos sustituyen `fetch_market_chart`, `_cg_markets` y `fetch_stock_profile` por falsos (`tests/v2_world.py`). La única URL en ellos es el texto de una excepción simulada.

---

## 5. Barrido de privacidad (diff completo `350fe65..HEAD`, líneas añadidas)

- **Sin ISIN** (patrón `[A-Z]{2}[A-Z0-9]{9}[0-9]`): 0 coincidencias.
- **Sin ids de ficha** (`products/<n>`): 0.
- **Sin URL de Supabase, claves, tokens ni correos** (`supabase.co`, `service_role`, `api_key=`, `x-cg-*-api-key`, `Bearer …`, `ghp_`, `github_pat`, correos): 0.
- **Sin atribución** («claude», «anthropic», «co-authored»): 0 en el diff.
- **Autor de los 6 commits:** «Alex Martinez <65519527+FractalBuddy@users.noreply.github.com>».
- **`.claude/settings.json`:** sin cambios.

Los símbolos (AAPL, URTH…) sí aparecen, como se permite. El ejemplo de `p.json` del contrato lleva valores **sintéticos** bajo el símbolo AAPL.

---

## 6. Lo que NO hice y preguntas para el dueño

**No hecho:**
- No he verificado contra una respuesta real ni Yahoo (campos de `p.json`) ni CoinGecko (`market_chart`, límites del plan): esta sesión no llega a esos hosts.
- No he cambiado el workflow de producción (ver Q5).
- No he actualizado la estimación de tiempo y tamaño de descarga del README (línea «~37 MB… unos 3 minutos»): con todo, el sitio crece un ~2,5 % en bytes y un ~10 % en ficheros.
- No he añadido `has_profile` a `index.json`.

**Preguntas:**

**Q1. `dividend_yield`.** El prompt pide reutilizar `parse_stock_profile` sin cambiarla, y también «ni 0.0, sin derivar». Pero esa función **rellena** `dividend_yield = 0.0` en las que no pagan y lo **deriva** de tasa/precio en las que sí.
- Lo que hice: en `p.json` no publico `dividend_yield` (v1 no cambia). Sí van `dividend_rate`, `dividend_5y_avg`, `payoutRatio` y las fechas de dividendo.
- ¿Lo dejo así, o publico el `dividendYield` crudo de Yahoo? Ojo: su escala ha cambiado en el pasado (AX-S03).

**Q2. Porcentajes de `profile`.** `parse_stock_profile` multiplica por 100 márgenes, crecimientos, ROE e insiders (convención de v1), y lo mantuve al reutilizarla. Lo nuevo (`stats`) va en fracciones de Yahoo tal cual. ¿Te vale la mezcla de convenciones por bloque, que está documentada en el contrato?

**Q3. Capitalización en subunidad (`GBp`).** No publico `valuation` para lo que cotiza en peniques: no sé si Yahoo da la capitalización en libras o en peniques, y v1 la etiqueta `GBP` tras pasarla a mayúsculas. ¿Lo comprobamos con la sonda de valoración (`AZN.L`, `ULVR.L`) antes de publicarla?

**Q4. BPA, valor contable y dividendo por acción en ADR.** No se publican, porque en un ADR no se sabe si vienen en la divisa de cotización o en la de los estados. ¿Sonda específica, o lo dejamos así?

**Q5. Comparación con v1 en el log.** Necesita que el workflow `publish-feed-v2.yml` deje el `data.json` de v1 en disco y fije `FEED_V1_PATH`. Es un cambio de workflow de producción: no lo he hecho. Mientras tanto el log dice «v1: no disponible en este run».

**Q6. Contadores de health.** Con el bloque 2, `http_requests["api.coingecko.com"]` pasa de 1 a hasta 11 por run (6 de relleno y 4 de categorías una vez al día). Con el bloque 3 suben `yahoo_requests` y `run.yahoo_http`. La forma no cambia, solo los valores. ¿Algo los vigila con umbrales?

**Q7. `heldPercentInstitutions` y `sharesShort`.** No están en la lista de `probe_fetch.py`, así que no los he visto en una respuesta real. ¿Añadirlos a la sonda (sesión aparte)?

**Q8. CoinGecko sin clave.** El coste (~135 llamadas al mes) cabe de sobra en el plan Demo gratuito (10.000 al mes), pero hoy no se usa clave. Con 429 frecuentes en los runners, una clave Demo (secreto y cambio de workflow, gratis) haría el relleno más fiable. Confirma también los límites contra la documentación oficial, que no pude abrir.

**Q9. Vuelta atrás.** Un `site_download.py` **anterior** a este cambio rechaza las rutas nuevas («ruta fuera del contrato»). Si alguna vez hay que volver a una versión anterior del código con el sitio ya publicado, hay que tenerlo en cuenta.

**Q10. Detección de ETF.** La primera vez se pide a Yahoo cada candidata, ETF incluidos (unos 55, y hasta 2 intentos si `parse_stock_profile` devuelve vacío). Después, los ETF solo cada 90 días. ¿Prefieres marcar el tipo en el registro (P6 congelado: sería otra sesión)?
