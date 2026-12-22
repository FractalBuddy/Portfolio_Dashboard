# FIXES — yfinance 1.8.0

Rama `feed/yfinance-180`, apilada sobre `feed/warm-escalonado`. Sin PR. Sustituye a la rama de Dependabot (#21). No se toca v1 (`fetch_market_data.py`) ni ningún workflow, pero **`requirements.txt` es
común**: al fusionar, también v1, los datos propios y las sondas pasan a 1.8.0.

## 1. Dependencias

| Paquete | Antes | Ahora |
|---|---|---|
| `yfinance` | 1.7.0 | 1.8.0 |
| `curl-cffi` | 0.16.3 | 0.17.0 |
| `multitasking` | 0.0.13 | se va (yfinance ya no lo usa; el repo tampoco) |

`requirements.txt` sale del comando que documenta el repo (`uv pip compile … --generate-hashes`) partiendo del de Dependabot: mismas versiones y hashes. Solo difieren un marcador de `pycparser` y un
comentario, que aquí quedan como en `main`. Se instala con `--require-hashes` en Python 3.14.

## 2. Qué cambia en yfinance (leído en la diferencia entre los dos paquetes)

| Zona | Cambio | ¿Nos afecta? |
|---|---|---|
| Tabla de valoración | `_fetch_valuation_measures`, sus etiquetas y su URL son idénticos | no |
| `Ticker.info` | `_fetch_info` es idéntico | no |
| Caché de zona horaria | sin cambios: vale la guardada | no |
| `YfData.post` | parámetro nuevo `headers` (solo lo usa para noticias) | solo a un doble de los tests |
| `history()` | intenta poner `freq` al índice; reparación nueva de saltos de nivel, solo con `repair=True`, que no usamos | no en los dobles |
| `history()`, unión de la barra viva | con precios ×100 ahora divide entre 100 en vez de multiplicar por 0,01; caso nuevo para KWF | como mucho, el último decimal del `float` |
| `download()` | hilos propios en lugar de `multitasking` | no lo usamos |
| curl-cffi | el navegador que imita pasa de Chrome 150 a Chrome 152 | **solo se ve con Yahoo real** |

## 3. Qué he probado

- **Mismo guion con 1.7.0 y 1.8.0, salida idéntica byte a byte:** la tabla y `fetch_stock_profile` en 17 escenarios × 5 `info` (valores, log y número de peticiones), 50 llamadas a `history()` (5 símbolos,
  5 periodos, con y sin ajuste) y el recuento de peticiones por clase.
- **Dobles:** `fake_post` admite `headers`. `tests/test_yfinance_dobles.py` (5, nuevo) compara las firmas de los dobles, la posición de `params` que usa el contador HTTP y las filas de la tabla con el yfinance
  instalado. Control negativo: con 1.7.0 instalado, falla el de `post`.
- Los comentarios de tests y de `probe_valuation.py` dicen 1.8.0. En `fetch_market_data.py` quedan tres que dicen 1.7.0: es v1 y no se toca.

```
ruff check --select F scripts tests            -> All checks passed!
pytest -q (completo, Python 3.14, 1.8.0)       -> 3180 passed, 5 skipped
```

## 4. Qué NO se puede verificar sin red real

1. Que Yahoo acepte la conexión de curl-cffi 0.17.0 (huella de Chrome 152), la cookie y el crumb: un rechazo se vería como 401 o 429.
2. Que la tabla y `info` sigan trayendo los mismos campos: los dobles repiten la forma de Yahoo vista en diciembre.
3. Que el número real de peticiones por símbolo no suba.
4. Que las barras reales de días especiales (festivos, barra viva, `GBp`) salgan iguales.

## 5. Sondas que habría que lanzar (no he lanzado ninguna)

Las dos existen, son manuales, no publican y usan el `requirements.txt` de la rama elegida:

1. **`valuation-probe.yml` desde `feed/yfinance-180`**, y justo después **desde `main`**, con los símbolos por defecto. Tiene que coincidir qué medidas traen valor en la tabla y en `info`; los precios pueden
   moverse.
2. **`fetch-probe.yml` desde las dos ramas**, por defecto (AAPL, JPM, SAN.MC, AZN.L…). Tiene que haber las mismas peticiones por llamada, las mismas columnas y 0 respuestas 429. De paso confirma la escala de
   `dividendYield` (`FIXES_DIVIDEND_YIELD.md`, D2).

Entre una y otra, unos minutos: suman peticiones desde Actions. Si las dos cuadran, se puede fusionar; en el primer run real, mirar `yahoo_rate_limited = 0` y que `run.yahoo_http` se parezca al de la víspera.
Vuelta atrás: revertir el commit de dependencias.

## 6. Preguntas

- **Y1.** ¿Lanzas tú las sondas o doy yo ese paso en otra sesión, con tu visto bueno?
- **Y2.** ¿Fusionamos esta rama aparte de las otras tres? Es la única que cambia el run de v1; si algo falla, así se revierte sola.
