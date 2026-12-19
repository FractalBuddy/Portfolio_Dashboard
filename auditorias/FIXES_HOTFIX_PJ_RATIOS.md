# FIXES — Hotfix de `p.json`: el generador no publica lo que el validador rechaza

Rama `claude/zen-faraday-s6f5e9`, base `c2fb052` (#32). Fecha: 19-12-2026. Repo público: sin ISIN, ids de ficha, URL del backend ni claves.
No se ha tocado `registry.json`, workflows, `fetch_market_data.py`, v1 ni nada ya publicado. Sin PR.

## 1. Causa (confirmada)

Run real de «Publish feed v2»: `Error: s/BRK-B/p.json: profile: pb: debe ser > 0`. El validador acertó (no se publicó nada).
`parse_info_valuation` y `parse_stock_profile` (v1) filtran `0 < v < 10000` y DESPUÉS hacen `round(v, 2)`. Reproducido con `info` falso:
`priceToBook=0.004` → `pb = 0.0`; `PROFILE_SPEC` exige `positive=True`. Mismo mecanismo en `pe_*`, `peg`, `ps`, `ev_*` y `dividend_5y_avg`
(`fiveYearAvgDividendYield=0.004` → `0.0`). Es la causa probable del enunciado, sin sorpresas. (No he visto el `info` real de BRK-B: no hay red a
Yahoo aquí; la reproducción es con valores sintéticos.)

## 2. Cambio (`scripts/profile_v2.py`)

`drop_invalid_fields(doc, today)`, llamada al final de `build_doc`: valida el documento con `sanity_check_v2.PROFILE_SPEC` (las MISMAS reglas, cero
rangos duplicados; `sanity_check_v2` es solo biblioteca estándar) y, mientras falle, quita el campo que nombra el error (`bloque: campo: motivo`).
Un bloque sin campos, o sin una clave obligatoria (divisa, `market_cap`), no se publica. Nunca se corrige, redondea hacia arriba ni rellena.
Si el validador endurece una regla, el generador la sigue solo (test).

## 3. Tests (`tests/test_hotfix_pj_ratios.py`, 89)

- Reproducción por campo (8 campos): con el filtro desactivado, el generador publica `0.0` y el validador dice `<campo>: debe ser > 0`.
- 0.0, −0.0, negativos, NaN, ±inf por cada razón y `dividend_5y_avg`; un valor válido al lado se conserva; control negativo (sin filtro, falla).
- Tipos/rangos de otros bloques (bool, str, 0, 1e9...), bloque vacío, `market_cap` inválido (se lleva el bloque `valuation`, no los demás).
- Punta a punta con `generate()` + `check_site` completo: pasa con el arreglo; sin él reproduce el mismo mensaje del run real.

## 4. Barrido

Fuzz propio (≈1.500 documentos: cada clave de `info` × 29 valores raros) pasando `check_profile_doc` + `_scan_strings`:
- **Mismo patrón, arreglado:** (a) 52 semanas: el generador solo contrasta con el precio y `PROFILE_SPEC` acota a 1e7; con `fiftyTwoWeekHigh=1e15`
  el filtro quitaba uno y el validador exige la pareja → ahora se van las dos (`_drop_orphan_52w`). (b) `quote_type` `"EQUITY\n"`: `QUOTE_TYPES_RE.match`
  con `$` lo dejaba pasar → `fullmatch`. (c) `sector`/`industry` con `<`, control o >80: ya los cubre el filtro (test).
- **`crypto/h`:** sin hallazgos. Precio (`_price`: 0 < p ≤ 1e10, redondeo a 8 decimales) dentro de `[1e-12, 1e10]`; fechas ordenadas y no futuras,
  ≤ 400 puntos, `as_of` = última, `id` con `fullmatch`.
- **Pregunta (no tocado, otro fichero):** `feed_v2.normalize_coins` valida `id` y `symbol` con `_COIN_*_RE.match` y `$`, que acepta un `\n` final.
  Con `symbol="ab\n"` sale `symbol: "AB\n"` en `crypto.json` (y en `crypto/h` vía `syms`) y el validador lo rechazaría (caracteres de control). Poco
  realista en CoinGecko, pero es el mismo tipo de corte total. Arreglo de una línea (`fullmatch`); ¿lo hago en otro commit?

## 5. Verificación (una vez)

- `ruff check --select F scripts tests`: All checks passed.
- `pytest` completo: **2986 passed** (base 2897 + 89), 363 s (esa pasada fue antes del último commit, que solo cambia la fixture de los tests nuevos;
  el fichero nuevo se re-ejecutó después: 89 passed).
- Barrido de privacidad del diff (`@`, nombres, correos, atribución): sin coincidencias; commits con el autor indicado y sin atribución.

## 6. Commits

`8016352` filtro · `7372ccd` tests · barrido (52 semanas, `quote_type`) · fixture/ruff · este informe.
