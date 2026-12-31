# Cómo ampliar el universo público (registry.json)

Ampliar = **añadir filas** a `registry.json`. El código no cambia mientras no se pase de los techos de abajo. El registro manda: lo que no está en él no se
pide ni se publica, y una fila mal formada hace fallar la CI antes del merge (y, si llegara a `main`, el generador y el validador se niegan a correr: no se
publica nada a medias).

## 1. Formato de una fila

```json
{"symbol":"PM","kind":"yahoo","name":"Philip Morris International","currency":"USD","unit":"currency","tier":"warm","status":"active","fail_streak":0,"country":"US","lists":{"top50-mcap@2026-11-27":49}}
```

(Es la fila real de `PM` **después** de activarla; una fila nueva se escribe igual pero con `"status":"dormant"`, ver § 2.)

| Campo | Obligatorio | Regla (la hace cumplir `feed_v2_common.registry_problems`) |
|---|---|---|
| `symbol` | sí | Símbolo de **Yahoo**, regex `^[A-Za-z0-9.^=\-]{1,15}$`, sin punto inicial ni `..`; único sin distinguir mayúsculas. |
| `kind` | sí | `yahoo` (ficheros propios) o `crypto` (sale del lote de CoinGecko). |
| `name` | sí | 1-80 caracteres, sin `<`, `>` ni controles. Se publica. |
| `currency` | sí | Divisa de cotización **tal cual** la da Yahoo, 3-4 letras, distingue mayúsculas: `GBp` (peniques) ≠ `GBP` (libras); `ZAc`, `ILA`, `USd` son subunidades. |
| `unit` | sí | `currency` · `subunit` (obligatoria si y solo si la divisa es una subunidad: `GBp`/`GBX`, `ZAc`/`ZAC`, `ILA`/`ILa`, `USd`/`USX`) · `points` (índices `^…`) · `rate` (pares `…=X`). |
| `tier` | sí | `hot` (cada run + intradía), `warm` y `cold` (una vez tras cada cierre de su mercado; solo publican sesiones cerradas). |
| `status` | sí | Una fila **nueva** entra `dormant` (no se pide ni se publica) y pasa a `active` tras la sonda. `invalid`/`delisted` no se escriben a mano: los pone el generador en `health.json`. |
| `fail_streak` | sí | `0` (el contador real vive en `health.json`). |
| `country` | no | ISO 3166-1 alfa-2 en mayúsculas (`US`, `SA`, `KR`, `CN`). No se publica. |
| `lists` | no | `{"<lista>@<AAAA-MM-DD de corte>": rango o null}`. `null` = miembro de la lista con rango no confirmado. No se publica. |

Cualquier otro campo es un error (a propósito: nada de ISIN, URL, ids de ficha ni datos del dueño en el registro público).

**Qué tier elegir**: el más barato que cumpla. `warm` para acciones y ETF de un dashboard (1 petición al día). `hot` solo si hace falta intradía o
refresco en cada run (≥ 2 peticiones por run). `cold` hoy se comporta igual que `warm` (se conserva por compatibilidad del registro).

**Divisa y unidad**: compruébalas en la ficha de Yahoo del símbolo. En Londres (`.L`), Johannesburgo (`.JO`) y Tel Aviv (`.TA`) casi todo cotiza en
subunidad (`GBp`, `ZAc`, `ILA`) — pero no todo: algunos ETF de Londres cotizan en `USD` o `GBP`. Nunca se adivina: si la sonda no ve la divisa, no se activa.

**Varias líneas de la misma empresa**: una sola fila por empresa. Se usa la línea que la fuente de la lista trate como principal; si la empresa ya está en el
registro (aunque sea por otra línea o por un ADR), no se añade otra.
**Excepción decidida por el dueño (29-11-2026)**: una lista publicada exige que sus símbolos estén en el registro **con la misma grafía**, así que
el top 50 del 27-11 añadió `GOOG`, `RO.SW`, `TCEHY`, `NVS` y `AZN` aunque ya existían `GOOGL`, `ROG.SW`, `0700.HK`, `NOVN.SW` y `AZN.L`. Decisión: las parejas
`GOOGL`+`GOOG`, `0700.HK`+`TCEHY`, `NOVN.SW`+`NVS` y `AZN.L`+`AZN` se quedan con **las dos filas activas**; Roche se queda con `RO.SW` y `ROG.SW` (404 en Yahoo
desde el 19-11) pasa a `dormant`. Ver `auditorias/FIXES_ACTIVAR_F6.md`.

**Retirar un símbolo que ya no sirve**: se pone su fila en `"status":"dormant"` (el dueño lo pausa: no se pide ni se publican datos; sigue en `index.json` con
`status: "dormant"` y `as_of: null`). No se escribe `invalid` a mano: el generador lo seguiría reintentando cada semana. Ojo: la sonda por defecto prueba **todas** las
`dormant`, también las retiradas (dará `EMPTY`); para sondear solo altas nuevas, pásale `symbols`.

**Listas publicadas (F5)**: la anotación `lists` de una fila **no se publica**. Para publicar una lista en `index.json.lists` se añade en la **raíz** del registro
`"lists": {"<lista>@<AAAA-MM-DD>": {"source": "https://…", "as_of": "AAAA-MM-DD", "size": N, "symbols": [N símbolos, en orden de rango]}}`. El validador
(`feed_v2_common.list_problems`) rechaza el registro entero si la lista está incompleta (`len(symbols) != size`) o vacía, si falta la fuente o no es `https`, si
`as_of` no es la fecha del id, si un símbolo no está en el registro o se repite, o si la anotación de las filas no coincide (cada miembro lleva la clave en su
`lists`, ninguna fila ajena la lleva y un rango no nulo es su posición). Desde F6 hay **una** lista en la raíz: `top50-mcap@2026-11-27` (50 símbolos, fuente
https://companiesmarketcap.com/, consultada el 27-11-2026; ver `docs/universo/TOP50_MCAP_2026-11-27.md` y `auditorias/FIXES_F6_TOP50.md`). Sustituye a la del
13-nov-2026, que estaba incompleta (7 filas) y nunca se publicó.

## 2. Pasos para añadir N símbolos

1. Añadir las filas en `dormant`, con `tier`, `currency` y `unit` decididos según lo de arriba. Si salen de una lista, anotar `lists` y dejar el documento de la
   lista en `docs/universo/` (fuentes con URL y fecha de consulta).
2. `python -m pytest -q` y `ruff check --select F scripts tests` en verde (el test del registro real valida todas las filas).
3. PR, revisión y merge. Al estar en `dormant`, **el merge no cambia ningún dato publicado** (solo aparecen en `index.json` con `status: "dormant"` y `as_of: null`).
4. **Sonda** (`.github/workflows/symbol-probe.yml`; Actions → «Symbol probe» → Run workflow, en `main`): por defecto prueba todas las filas `dormant`. No publica nada. Para cada símbolo da el veredicto
   y el nombre/bolsa/tipo/divisa que informa Yahoo:
   * `OK`: hay datos recientes, la divisa de Yahoo coincide con la declarada (misma escala) y el precio es plausible para la `unit`.
   * `UNIT`: Yahoo informa otra divisa o escala (p. ej. `GBP` frente a `GBp`): corregir la fila o descartarla.
   * `CURRENCY_MISSING`: Yahoo no informa la divisa: no se activa (el riesgo ×100 es justo este).
   * `EMPTY` / `FROZEN` / `PRICE_RANGE` / `HTTP_ERROR` / `NOT_TRIED`: sin datos, congelado, precio absurdo, fallo de red o no se llegó a probar (429, tope).
   **Antes de activar un OK, compara a ojo «nombre en el registro» con «nombre en Yahoo»**: la sonda no sabe si el ticker es la empresa correcta.
5. PR que cambia `"status":"dormant"` → `"status":"active"` de los OK. El siguiente run los baja (como mucho `BACKFILL_MAX_PER_RUN` = 80 descargas largas de
   10 años por run; el resto, en los runs siguientes) y los publica.
6. Tras 2-3 runs, mirar `health.json`: `run.yahoo_rate_limited` (debe seguir en 0), `problems.failed` y `problems.unit_mismatch` de los nuevos.

**Historial de activaciones**

| Fecha | Sonda | Activados | Pendientes |
|---|---|---|---|
| 2026-11-20 | «Symbol probe» en `main`, 17:21 UTC: 7 de 7 `OK`, nombre de Yahoo = empresa esperada, divisa = la declarada, última barra del 19 o 20-11 | `SPCX`, `2222.SR`, `000660.KS`, `601288.SS`, `1398.HK`, `601988.SS`, `PM` (top 50, `warm`; ver `docs/universo/TOP50_MCAP_2026-11-13.md`) | ninguna fila `dormant` en el registro |
| 2026-11-26 (F5) | **pendiente**: no lanzada todavía | — | `ENPH`, `ORSTED.CO` entran `dormant` (`warm`; divisa del sufijo, sin verificar en Yahoo). Ver `auditorias/FIXES_F5_LISTAS_Y_SIMBOLOS.md` |
| 2026-11-27 (F6) | **pendiente**: no lanzada todavía | — | `GOOG`, `ANT`, `601939.SS`, `RO.SW`, `TCEHY`, `688825.SS`, `NVS`, `AZN` entran `dormant` (`warm`; divisa del sufijo y nombre sin verificar en Yahoo; top 50 del 27-11). Ver `docs/universo/TOP50_MCAP_2026-11-27.md` y `auditorias/FIXES_F6_TOP50.md` |
| 2026-11-29 | «Symbol probe» lanzada a mano por el dueño sobre `main` a3009dd: 10 de 10 `OK`, nombre de Yahoo = empresa esperada, divisa = la declarada, último cierre del 27-11 (`TCEHY` cotiza en OTC) | `ENPH`, `ORSTED.CO`, `GOOG`, `ANT`, `601939.SS`, `RO.SW`, `TCEHY`, `688825.SS`, `NVS`, `AZN` (`warm`, tier sin cambios). **Retirada**: `ROG.SW` → `dormant` (`EMPTY`, 404 «Quote not found», también el 20-11). Ver `auditorias/FIXES_ACTIVAR_F6.md` | ninguna alta pendiente (la única `dormant` es `ROG.SW`, retirada) |
| 2026-12-13 (tramo 1) | sonda lanzada el 14-12 (ver fila siguiente) | — | 99 candidatos de los puestos 51-200 por capitalización entran `dormant` (`warm`; divisa del sufijo, nombre y símbolo sin verificar en Yahoo; anotación `tramo1-mcap@2026-12-04`, sin lista en la raíz). El registro pasa a **358 filas (90 % de `MAX_REGISTRY_SYMBOLS`)**, por encima del techo propuesto de ~350 filas (§ 5). La sonda con `select: dormant` probará las 99 **y** `ROG.SW` (dará `EMPTY`, ya retirada): hay que lanzarla con `max_symbols: 100` (por defecto, 60). Son más que un cupo de descargas largas (80): la activación de las 99 tardará 2 runs en dar de alta todas. Ver `docs/universo/TRAMO1_MCAP_2026-12-04.md` y `auditorias/FIXES_TRAMO1.md` |
| 2026-12-14 (tramo 1) | «Symbol probe» lanzada a mano por el dueño sobre `main` d10ca79, `select: dormant`, `max_symbols: 100`: 100 símbolos, **99 `OK`** (nombre, bolsa, tipo `EQUITY` y divisa coherentes con el registro) y 1 `EMPTY` (`ROG.SW`, retirada, sigue `dormant`) | Las 99 de `tramo1-mcap@2026-12-04` (`warm`, tier sin cambios; solo cambia `status`). El registro queda en **358 filas, 357 activas** (339 de Yahoo y 18 cripto), a **42 filas del tope** de 400 (89,5 %: por encima del aviso del 80 %) | Alta en **2 runs** (cupo de 80 descargas largas: 80 + 19). **Un tramo 2 no cabe** sin decisión del dueño: hay que subir antes `MAX_REGISTRY_SYMBOLS` y `MAX_BYTES["manifest"]` (§ 5). `manifest.json` ≈ 71 % de su tope, +37 % de peticiones en el run diario (≈ 367), ≈ 170 s de 780 s. Lo que se publica cambia: 99 símbolos nuevos en el feed v2. Ver `auditorias/FIXES_ACTIVAR_TRAMO1.md` |
| 2026-12-27 (top 800, tanda 1) | 78 OK de 80; `IHC.AE` y `TAQA.AE` dan `EMPTY` | 78 | 2 (`dormant`) |
| 2026-12-27 (top 800, tanda 2) | 79 OK de 80; `ADNOCGAS.AE`, `IHC.AD` y `TAQA.AD` dan `EMPTY` | 79 | 3 (`dormant`: Abu Dabi) |
| 2026-12-27 (top 800, tanda 3) | 76 OK de 79; `CPG.L` en USD (`UNIT`); `FAB.AE` y `EAND.AE` `EMPTY` | 77 | 5 (`dormant`: Abu Dabi) |
| 2026-12-27 (top 800, tanda 4) | 80 OK de 81; `KFH.KW` en `KWF` (`UNIT`) | 79 (`CTVA` no: ya no está entre las 800) | 7 (`dormant`) |
| 2026-12-28 (top 800, tanda 5) | 77 OK de 79; `J36.SI` en USD (`UNIT`); `ADCB.AE` `EMPTY` | 78 | 8 (`dormant`) |
| 2026-12-28 (top 800, tanda 6) | 80 OK de 80 | 80 | 8 (`dormant`) |
| 2026-12-28 (top 800, tanda 7) | 80 OK de 80 | 80 | 8 (`dormant`) |
| 2026-12-28 (top 800, tanda 8 y última) | 27 OK de 27 | 27 | 8 (`dormant`) |

## 3. Qué pasa si un símbolo muere después

No bloquea la publicación del resto (código: `feed_v2.Run.run_symbols/carry`; tests: `test_un_simbolo_que_falla_conserva_lo_anterior_marcado_stale_y_no_bloquea`,
`test_cinco_fallos_seguidos_dejan_el_simbolo_invalid_y_se_reintenta_cada_semana`; visto en real el 19-nov-2026 con `ROG.SW`):

* fallo puntual → se sirve el último dato marcado `stale` (como máximo 30 días); el histórico no se borra;
* 5 fallos seguidos → `invalid` en `health.json`/`index.json`, se reintenta una vez por semana y vuelve solo a `active` si Yahoo lo vuelve a servir;
* última barra de hace > 45 días → `delisted`;
* si fallan más de la mitad a la vez es Yahoo, no los símbolos: no se penaliza a nadie.

**Un salto de precio ≥ ×2 o ≤ ×0,5, un rescalado del histórico o años cerrados reescritos** ya no bloquean la publicación entera si son pocos símbolos: un **split** confirmado por Yahoo y
coherente con las series se publica solo, y lo que no tiene explicación deja retenido solo ese símbolo (ver `auditorias/FIXES_SPLITS_AUTO.md`). Por encima del 3 % de los símbolos
(mínimo 2) se sigue bloqueando todo.

## 4. Cómo se mide el coste (y cuánto cuesta hoy)

Fuentes de la medida: la línea `v2: … peticiones a Yahoo … bytes en total` del paso «Build feed v2» de cada run (log de Actions), `health.json` (`run.yahoo_requests`,
`run.duration_s`) y `manifest.json` (`total_bytes`). En local, sin red: `V2_MEASURE=1 pytest -s tests/test_feed_v2.py -k medicion` (registro real, Yahoo
simulado) y `python tests/bench_escala_v2.py run --n … --work … --out …` (registros sintéticos de N filas).

**Medido en real (runs 45 y 46 de «Publish feed v2», 19-nov-2026, registro de 242 filas, 224 de Yahoo activas):**

| Run | Símbolos que tocaban | Peticiones a Yahoo | Paso «Build feed v2» | Sitio | Ficheros | Artefacto (zip) |
|---|---|---|---|---|---|---|
| solo hot (02:48 UTC) | 49 | 99 | 57 s | 33,25 MB | 2.489 | 10,1 MB |
| hot + warm (16:47 UTC) | 203 | 255 | 118 s | 33,20 MB | 2.489 | 10,1 MB |

Hoy hay ~2 runs al día (cron de respaldo; el disparador externo no se ha visto en esa muestra). Coste marginal de un símbolo `warm`: **+1 petición al día**, ~150 KB
de sitio (10 años diarios) y ~10,4 ficheros; una sola vez, 1 descarga larga (10 años) al darlo de alta.

## 5. Techos (no pagar infraestructura; quedarse lejos de los límites gratuitos)

Regla del dueño: nada de pago y **avisar cuando una estimación pase del ~50 % de un límite**. Estimaciones para añadir N símbolos `warm` a lo medido el 19-nov (224 activos de Yahoo; desde la activación del 20-nov son **231**; con F5 el registro pasa de 249 a 251 filas (2 `dormant`), 63 % de `MAX_REGISTRY_SYMBOLS`; con F6, a **259** filas (10 `dormant`), **65 %**; los activos de Yahoo siguen siendo 231; tras la activación del 29-11, 259 filas (1 `dormant`: `ROG.SW`) y **240** activos de Yahoo):

| Límite | Valor | Hoy | +50 | +250 | Fuente del límite |
|---|---|---|---|---|---|
| Tamaño publicado de Pages | 1 GB | 33 MB (3 %) | ~41 MB (4 %) | ~70 MB (7 %) | docs.github.com «GitHub Pages limits» |
| Despliegue de Pages | 10 min | ~5 s | ~5 s | ~10 s | idem |
| Ancho de banda de Pages (blando) | 100 GB/mes | **no medido** (depende de cuánto lee el dashboard, no del run) | igual | igual | idem |
| Minutos de Actions (repo público, runner estándar) | gratis e ilimitados | — | — | — | docs.github.com «About billing for GitHub Actions» |
| `timeout-minutes` del job `fetch` | 25 min | ~3 min (12 %) | ~3,5 min (14 %) | ~5-6 min (≤ 24 %) | `publish-feed-v2.yml` |
| Presupuesto de Yahoo por run | 13 min | 118 s (15 %) | ~2,3 min (18 %) | ~4 min (31 %) | `feed_v2.V2_YAHOO_BUDGET_SECONDS` |
| `MAX_SITE_BYTES` (tope propio) | 120 MB | 28 % | ~34 % | **~58 %** ⚠ | `feed_v2_common` |
| `MAX_SITE_FILES` (tope propio) | 12.000 | 21 % | ~25 % | ~42 % | idem |
| `MAX_BYTES["manifest"]` (tope propio) | 600 KB | ~285 KB (48 %) | ~364 KB (**61 %** ⚠) | ~575-605 KB (**96-101 %**, se rompe) | idem; banco: 605 KB con 500 filas |
| `MAX_REGISTRY_SYMBOLS` (tope propio) | 400 filas | 249 (62 %) ⚠ | ~299 (**75 %** ⚠) | ~499 (**se rompe**) | idem |
| Yahoo (sin SLA ni cuota publicada) | desconocido | 255 pet./run diario; 0 × 429 en los runs vistos | ~305 | ~505 | — |

⚠ = pasa del 50 % de su límite. **Todos los que lo pasan son topes propios del repo**, no límites de GitHub (que quedan por debajo del 10 %). Los topes propios son
alarmas contra un generador desbocado: subirlos es una decisión del dueño, no un efecto de añadir filas.

**Techo propuesto (sin tocar código):** hasta **~350 filas** en el registro (≤ 87 % de `MAX_REGISTRY_SYMBOLS`, manifest ≈ 420 KB ≈ 70 % de su tope) y
**≤ 450 peticiones a Yahoo en el run diario** (≈ 3,5 min, 27 % del presupuesto de 13 min a ~0,46 s por petición medido). Crecer en tandas de **≤ 80 símbolos**
(un cupo de descargas largas), con 2-3 runs de observación entre tandas (`yahoo_rate_limited = 0`).

**Estado tras el tramo 1 (14-12-2026):** 358 filas (89,5 % de `MAX_REGISTRY_SYMBOLS`, por encima del aviso del 80 % y del techo de ~350 de arriba), **339 símbolos de
Yahoo activos**, `manifest.json` ≈ 71 % de su tope (banco, cota superior), ≈ 367 peticiones en el run diario (+37 %), ≈ 170 s de los 780 s del presupuesto y ≈ 50 % de
`MAX_SITE_BYTES`. **Quedan 42 filas hasta el tope: un tramo 2 no cabe sin la decisión de código de abajo.** Cifras y método: `auditorias/FIXES_ACTIVAR_TRAMO1.md` § 3.

**Para ir a +250 (≈ 500 filas)** hace falta un cambio de código decidido por el dueño, ya estudiado en `auditorias/FIXES_FEED_REINTENTO_ESCALA.md`:
`MAX_REGISTRY_SYMBOLS` 400 → 600 y `MAX_BYTES["manifest"]` 600 KB → 900 KB (con 500 filas: sitio 80 MB, 5.207 ficheros, index 83 KB, health 60 KB caben). A 1.000
filas el sitio (160 MB) ya no cabe en `MAX_SITE_BYTES` y habría que recortar histórico de warm/cold o partir `index.json`.

**ESCALA_V2 (21-12-2026): topes para 1.000 filas, sin añadir ninguna.** Infraestructura medida en `auditorias/DISENO_ESCALA_V2.md` (banco con la composición
del registro real) y cambiada en `auditorias/FIXES_ESCALA_V2.md`. El registro sigue en 358 filas: ahora es el **36 %** de su tope.

| Tope propio | Antes | Ahora | Medido a 1.000 filas (banco) | A 2.000 |
|---|---|---|---|---|
| `MAX_REGISTRY_SYMBOLS` | 400 | **1.000** | 100 % (parada al 90 %: 900 filas) | no cabe |
| `MAX_BYTES["manifest"]` | 600 KB | **1,7 MB** | 1,31 MB (77 %) | 2,6 MB: no cabe; la descarga pasa sola al formato 2 |
| `MAX_BYTES["index"]` | 120 KB | **180 KB** | 140 KB (78 %) | 282 KB: no cabe (trocearlo, P6) |
| `MAX_BYTES["health"]` | 200 KB | 200 KB | 120 KB (60 %) | 238 KB: no cabe (P6) |
| `MAX_SITE_FILES` | 12.000 | **16.000** | 12.444 (78 %) | 24.804: no cabe |
| `MAX_SITE_BYTES` | 120 MB | **215 MB** | 166 MB (77 %) | 332 MB: no cabe |

**Regla de crecimiento (del dueño), con el validador:**
* **50 %** de cualquier tope: `::warning::` «topes por encima del 50 %» (como siempre).
* **80 %**: segundo `::warning::` «NO ampliar el registro sin decisión del dueño (parada al 90 %)». Se puede seguir publicando; no se añade ninguna tanda sin
  revisar antes las cifras de los runs reales (Yahoo, descarga, `health.json`).
* **90 %**: **PARADA**. El mismo aviso añade «PARADA ya alcanzada en …». No se añade ni una fila más, aunque quepa, hasta una decisión nueva (subir el tope
  con mediciones nuevas, o partir lo que crece).
* **100 %**: error del validador o del registro: no se publica.

**Excepción decidida por el dueño (27-12-2026)**: se amplía hasta las 800 mayores empresas por capitalización (~944 filas, por encima de la parada del 90 %),
en tandas de 80 y revisando los runs reales entre tandas. El aviso «PARADA» del validador es esperado desde la fila 900. Antes de la 5ª tanda (~745 filas) se añade una cuarta franja de lunes a viernes (17:47 UTC);
para el largo plazo queda pendiente el disparador externo. Ver `docs/universo/TOP800_MCAP_2026-12-27.md`.

**PREPARAR_1500 (31-12-2026): topes para ~1.500 filas, sin activar ninguna.** Todos son topes propios; los límites de GitHub Pages quedan lejos (1 GB publicado,
10 min de despliegue, 100 GB/mes blando; no documenta tope de ficheros) y el dashboard admite 2.000 símbolos y ficheros de hasta 4 MB.

| Tope propio | Antes | Ahora | Real a 965 filas | Banco a 1.500 | Banco a 1.900 |
|---|---|---|---|---|---|
| `MAX_REGISTRY_SYMBOLS` | 1.000 | **1.900** | 965 | 79 % | 100 % |
| `MAX_SITE_FILES` | 16.000 | **30.000** | 11.898 | 18.632 (62 %) | 23.578 (79 %) |
| `MAX_SITE_BYTES` | 215 MB | **400 MB** | 135 MB | 249 MB (62 %) | 316 MB (79 %) |
| `MAX_BYTES["manifest"]` | 1,7 MB | **3,2 MB** | 1,24 MB | 1,95 MB (61 %) | 2,47 MB (77 %) |
| `MAX_BYTES["index"]` | 180 KB | **340 KB** | 136 KB | 211 KB (62 %) | 268 KB (79 %) |
| `MAX_BYTES["health"]` | 200 KB | **400 KB** (peor caso, todos con barras descartadas: 351 KB a 1.900) | 119 KB | 179 KB (45 %) | 227 KB (57 %) |

El banco es `tests/bench_escala_v2.py run --mix real --n 1500 1900` (cota superior: todos los símbolos con 10 años). Con ~1.500 filas lo que manda es el tiempo de
Yahoo: el run mayor real (30-12, 709 símbolos) fue de 765 peticiones y ~5 min de generación; a ~1.500 filas se estiman ~1.300 peticiones y ~9 min de los 13 de
presupuesto. El **primer run de cada mes** (caché de zona horaria vacía, +1 petición por símbolo) no cabrá: aplaza símbolos al run siguiente (no se pierde nada).
Candidatos hasta ~1.470 filas: `docs/universo/CANDIDATOS_1500_2026-12-31.md` (en `dormant`).

**`index.json` y `health.json` por trozos** (`auditorias/FIXES_INDEX_HEALTH_TROZOS.md`): ya se publican los trozos, además de los enteros. Para pasar de ~1.300 filas
faltan tres decisiones: que el cliente lea los trozos (contrato § 3), `MONOLITH_REQUIRED = False` y subir `MAX_REGISTRY_SYMBOLS`, `MAX_SITE_FILES` y `MAX_SITE_BYTES`.

**Reparto en el día.** No hace falta escalonar: cada mercado cierra a una hora distinta y sus símbolos se piden después.

Con los topes nuevos lo que manda a 1.000 ya no es un tope propio sino **el tiempo de Yahoo** (~9,3 min del presupuesto de 13 en el run diario y ~16 min
el primer run de cada mes, que aplaza símbolos): ver `DISENO_ESCALA_V2.md` § 4 antes de pasar de ~600 filas.
| 2026-12-30 (líneas europeas) | 21 de 21 `OK` | 21; sus 20 ADR pasan a `dormant` | Antes del cambio: 21 en `dormant`: la línea de origen de 20 empresas que solo estaban como ADR en USD, y `VUSA.AS`. Al activarlas, su ADR pasa a `dormant` (decisión del dueño, 30-12: una fila activa por empresa) |
| 2026-12-31 (acciones de v1) | «Fetch probe» sobre `main` fc072eb (la «Symbol probe» solo corre sobre `main` y las filas aún no estaban): 5 de 5 con divisa, nombre y tipo `EQUITY` esperados | `IPGP`, `NOVT`, `AMS.SW`, `AMP.MC`, `NXT.MC` (`warm`): conservan histórico de detalle sin el feed v1; dejan de salir en `extras.json` `stocks` | — |
