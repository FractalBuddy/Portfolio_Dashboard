# FIXES · Sonda de campos y divisas (GBp, ADR, Q7) + `fullmatch` en ids de CoinGecko

Base: `main` en `b4b8691`. Esta sesión **no cambia lo que publica el feed**: añade una sonda de solo lectura y un arreglo mínimo de validación.
No se ha tocado `registry.json`, `fetch_market_data.py`, v1, `profile_v2.py` ni `publish-feed-v2.yml`.

## 1. Sonda de campos y divisas (Q3, Q4, Q7)

**Qué hace.** `scripts/probe_campos.py` pide `Ticker.info` una vez por símbolo (tres peticiones HTTP cada uno: quoteSummary + quote + timeseries, AX-10) y
escribe en el log, con los valores TAL CUAL (sin redondear):

| Sección | Símbolos | Qué imprime |
|---|---|---|
| Q3 (subunidad `GBp`) | `AZN.L`, `ULVR.L`, `SHEL.L`, `HSBA.L`, y `NPN.JO` solo si está en `registry.json` | `currency`, `financialCurrency`, `marketCap`, `enterpriseValue`, `currentPrice`, `bookValue`, `trailingEps`, `forwardEps`, `dividendRate`, `targetMeanPrice`, `fiftyTwoWeekHigh/Low` + `regularMarketPrice`, `sharesOutstanding`, `priceToBook`, `trailingPE` de apoyo |
| Q4 (ADR) | `TSM`, `NVO`, `ASML`, `NVS` (ADR del registro) y controles `AAPL`, `MSFT` | lo mismo |
| Q7 | `AAPL`, `JPM`, `TSLA` (sin dividendo), `ENPH` (pequeña), `SAP.DE` y `ORSTED.CO` (europeas), `TSM` (ADR), `KO` | los 17 campos pedidos por símbolo y, por campo: presencia `n/N`, tipos, rango y «FALTA en los N símbolos» |

**Diagnóstico (solo en la sonda, nunca en el feed).** Tres factores por símbolo en Q3/Q4:

- `marketCap / (sharesOutstanding × precio)`: ≈1 → la capitalización va en la unidad del precio (peniques si es `GBp`); ≈0,01 → va en la unidad principal (libras) con el precio en subunidad.
- `(precio / bookValue) / priceToBook` y `(precio / trailingEps) / trailingPE`: ≈1 → el dato por acción va en la misma unidad que el precio; ≈100 → en la unidad principal con el precio en subunidad; otro valor (p. ej. un tipo de cambio) → va en otra divisa, la de los estados.
- Si falta algún dato o es ≤ 0, el factor sale «sin dato» (no se inventa nada). También sale la relación `currency` / `financialCurrency` (iguales o distintas).

**Límites** (constantes del script): `MAX_HTTP = 80` (los cuenta la propia sonda envolviendo `YfData.get`, incluidas las internas de yfinance), `GAP_SECONDS = 1.5`. 16 símbolos × 3 = 48 peticiones (51 si hubiera `NPN.JO`). Primer 429 → parada limpia, sin reintentos, e imprime lo ya obtenido (los demás símbolos salen «no consultado»). Un símbolo sin datos sale «Yahoo no devolvió datos». Nunca imprime crumb, cookies ni URL; solo los campos de la lista. No escribe ficheros ni usa secretos.

**Cómo se lanza.** Workflow `Campos probe` (`.github/workflows/campos-probe.yml`), `workflow_dispatch`, **sin entradas**, `contents: read`, sin secretos, sin artefactos ni commits. La salida va al log del paso y, con el paso final `if: always()`, al resumen del job (`$GITHUB_STEP_SUMMARY`). Igual que `fetch-probe.yml`: GitHub solo ofrece «Run workflow» cuando el fichero ya está en la rama por defecto; tras el merge se puede elegir la rama.
En local: `python scripts/probe_campos.py`.

**NPN.JO.** No está en `registry.json` (comprobado), así que hoy se omite y el log lo dice. Si se añade al registro, entra solo.
**Elección de símbolos.** `BABA`, `SAP` (ADR) y `NPN.JO` no están en el registro; los ADR salen de los que sí están. Los cuatro cotizan en USD en EE. UU. Se espera (SIN verificar, no llego a Yahoo; lo dirá la sonda) que `ASML`, `NVO` y `TSM` declaren en otra divisa (EUR, DKK, TWD) y que `NVS` declare en USD: si es así, `NVS` actuará de segundo control de misma divisa y no de ADR con divisa distinta.

**Tests** (`tests/test_probe_campos.py`, 24, con Yahoo falso): formato y valores tal cual; marketCap en libras frente a peniques; ADR con `bookValue` en otra divisa frente a control de misma divisa; resumen Q7 (presencia, tipos, rango, «faltan en todos»); parada en el primer 429 sin más peticiones; tope de peticiones; plan completo dentro del presupuesto; símbolo ausente, excepción de un símbolo, todos ausentes; `NPN.JO` solo si está en el registro; diagnósticos sin datos; no escribe nada y ningún módulo del feed la usa; workflow manual sin permisos ni secretos.

## 2. `fullmatch` en las validaciones con `^…$`

**Fallo (confirmado antes de arreglar).** `_COIN_SYM_RE.match("ab\n")` y `_COIN_ID_RE.match("bitcoin\n")` daban verdadero, porque `$` admite un `\n` final: `normalize_coins` lo dejaba pasar a `crypto.json` y el validador cortaba el feed entero.

**Cambio** (`scripts/feed_v2.py`, 5 usos): `normalize_coins` (id y symbol), y las otras tres validaciones con el mismo patrón `^…$` + `match`: `clean_items` (`_LINK_OK_RE`, un enlace RSS con `\n` final), `fx_usd` (`_FX_PAIR_RE`) y `yahoo_http_doc` (`YAHOO_HTTP_KIND_RE`). Las expresiones no se tocan; solo `match` → `fullmatch`.
Revisado y **sin cambio**: `crypto_history.py` (no usa regex), `profile_v2.py` (solo se lee: `_CUR_RE.match(v.strip())` ya va con `strip()` y `QUOTE_TYPES_RE` ya usa `fullmatch`), `CAL_PATTERNS` (`re.search`, sin `$`).

**Tests** (`tests/test_fullmatch_ids.py`, 3): `symbol="ab\n"`, `id="bitcoin\n"` y variantes se descartan; control negativo con ids y símbolos válidos; enlace, par FX y clase HTTP con `\n`. Sin el arreglo fallan 2 de los 3 (comprobado).

## 3. Cierre

- `ruff check --select F scripts tests`: sin avisos.
- `actionlint .github/workflows/*.yml` (todos, no solo el nuevo): sin avisos.
- `python -m pytest -q`: **3.016 pasan, 0 fallos** (base recolectada en `b4b8691`: 2.989, no 2.986; +24 de la sonda y +3 de `fullmatch`). La suite entera tarda más de 10 min en serie en este contenedor; la corrí en 4 trozos por fichero de test (828 + 781 + 559 + 848).
- Barrido de privacidad del diff `b4b8691..HEAD` (líneas añadidas): sin correos, nombres, rutas locales, claves ni atribución. Los aciertos de la búsqueda son palabras como «secretos» y una crumb falsa de los tests (`CRUMB-SECRETA`), que sirve para comprobar que la sonda NUNCA la imprime.

Comandos exactos:

```
ruff check --select F scripts tests
actionlint .github/workflows/*.yml
python -m pytest -q
python -m pytest -q tests/test_probe_campos.py tests/test_fullmatch_ids.py   # solo lo nuevo (27)
python scripts/probe_campos.py                                                 # sonda real (en local o vía el workflow Campos probe)
```

## 4. Qué NO hice / límites

- Esta sesión no llega a Yahoo: la sonda se ha probado solo con Yahoo falso. **Faltan los datos reales**: tras el merge, lanzar `Campos probe` a mano y pegar el log en el chat.
- Con los datos reales se decidirá Q3/Q4/Q7; nada de lo publicado cambia hasta entonces.
- `actionlint` y `ruff` se instalaron en el contenedor para la comprobación (no están en el repo).
