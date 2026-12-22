# FIXES — `stats.dividend_yield` en `s/<SYM>/p.json`

Rama `feed/dividend-yield`, base `main` `585f495`. Sin PR. No se toca v1 (`fetch_market_data.py`), `registry.json` ni ningún workflow.

## 1. Qué cambia

`stats` gana un campo opcional, `dividend_yield`: el `dividendYield` de `Ticker.info` **tal cual, en %** (`0.52` = 0,52 %). No se calcula, escala, redondea ni
rellena. Ausente o incoherente = no aparece. Es aditivo: los `p.json` publicados siguen valiendo y el campo va entrando con el refresco semanal de cada acción.

- `scripts/profile_v2.py`: `yahoo_dividend_yield(info, misma_divisa)`.
- `scripts/sanity_check_v2.py`: `dividend_yield` admitido en `stats`, número finito de 0 a 100.
- `docs/CONTRATO_FEED_V2.md`: el campo, su unidad (es el único porcentaje de `stats`; el resto son fracciones) y qué significa que falte.

## 2. Hallazgo: el mismo nombre llega con dos escalas

yfinance monta `info` con `quoteSummary` y, encima, `/v7/quote`; si los dos traen la clave, manda `/v7/quote` (leído en `scrapers/quote.py`, `_fetch_info`).
`/v7/quote` da `dividendYield` en **%** (0,33 en el log de la sonda AX-02); el módulo `summaryDetail` lo da en **fracción** (0,0033). Si `/v7/quote` falla o no lo
trae, en `info` queda la fracción: publicada como % sería un error de ×100, y el rango 0-100 no lo ve. Por eso el campo solo sale si:

1. `info` trae `regularMarketPrice`, señal de que `/v7/quote` respondió; y
2. con cotización y estados en la misma divisa, no se aleja más de 20 veces de `dividendRate` / precio. Ese cociente solo sirve para descartar; nunca se publica.

En un ADR o en `GBp` la tasa y el precio no son comparables: ahí solo se aplica la regla 1 y el rango.

## 3. Decisiones y supuestos

- **Nombre `dividend_yield`** (el del encargo) y no `dividendYield`, aunque el resto de `stats` usa los nombres de Yahoo.
- **Un `0` solo sale si lo sirve Yahoo.** Una acción que no paga normalmente no lleva el campo: el cliente pinta «—», no «0 %».
- **Supuestos sin verificar** (sin red a Yahoo): que `summaryDetail` da la fracción y que ninguno de los cinco módulos de `quoteSummary` que pide yfinance trae
  `regularMarketPrice`. Si el segundo fallase, la regla 1 no protegería y quedaría la 2.

## 4. Pruebas

`tests/test_dividend_yield.py` (23): tal cual y sin redondear, distinto del de v1, ausente, cero servido, fuera de rango o de tipo, fracción, dos divisas, validador, ETF
y runs completos. En `test_impl2_profiles.py`, el `info` sintético gana `dividendYield` y `regularMarketPrice`, y el test que prohibía el campo ahora prohíbe solo el
derivado o rellenado (marcado «REQUISITO CAMBIADO»).

| Control negativo (se muta el código) | Resultado |
|---|---|
| sin exigir `/v7/quote` | 1 falla |
| sin el contraste de escala | 1 falla |
| multiplicado por 100 | 6 fallan |
| redondeado a 2 decimales | 1 falla |
| publica el de v1 (derivado) | 3 fallan |
| relleno `0.0` | 14 fallan |
| validador sin rango | 3 fallan |

```
ruff check --select F scripts tests   -> All checks passed!
pytest -q (completo, Python 3.14)     -> 3121 passed, 5 skipped   (main: 3098 passed, 5 skipped)
```

## 5. Cómo comprobarlo tras el primer run

En `s/AAPL/p.json` (o la primera acción refrescada), `stats.dividend_yield` debe parecerse a `per_share.dividend_rate` / precio × 100. En uno o dos ADR
(donde no hay contraste automático), mirar que no salga ~100 veces menor que en la web de Yahoo.

## 6. Preguntas

- **D1.** ¿Te vale que en un ADR o en `GBp` salga sin contraste de escala, o prefieres que ahí no aparezca hasta verlo con una sonda?
- **D2.** ¿Lanzamos la sonda `fetch-probe` para confirmar la escala de `dividendYield` (JPM, SAN.MC, AZN.L; AX-S03 sigue abierta)?
