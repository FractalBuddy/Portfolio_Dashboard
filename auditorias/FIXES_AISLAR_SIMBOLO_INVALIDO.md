# AT-04: un símbolo con un dato inválido ya no bloquea todo el feed v2

Rama `claude/aislar-simbolo-invalido`, desde `main` en `898ad92`. No depende de `claude/fix-revision-publico` (las dos tocan `scripts/feed_v2.py`, en zonas distintas).
Sin PR, sin fusionar y sin lanzar ningún workflow.

## Problema
Cualquier error de un fichero de símbolo hacía fallar `sanity_check_v2.py` y no se publicaba nada. Ocurrió el 19-12 en los runs `50527392782` y `50543363130`
(`s/BRK-B/p.json: profile: pb: debe ser > 0`). El hotfix #33 quitaba esa causa concreta en los perfiles, no la clase de fallo.

## Qué cambia
El generador (`feed_v2.py`) pasa a los ficheros por símbolo las **mismas** reglas que el job `publish` (`sanity_check_v2.check_symbol_doc`, una sola copia):

| Fichero inválido | Qué se hace |
|---|---|
| `latest.json` o un año del diario | El símbolo entero vuelve a lo publicado antes, con `stale`, y cuenta como fallo del día (`failed: parse`). Si lo anterior no valida o no existe, no se publica |
| `p.json`, `crypto/h/<id>.json` | Se repone solo ese fichero; si no hay anterior válido, se omite |
| `i.json` | Se omite |

* **Visible en `health.json`**, aditivo y solo si hay casos: `counts.isolated` y `problems.invalid_files` (`{ruta: restored|excluded}`), más un `::warning::` del validador.
* **Tope**: 3 % de los símbolos de Yahoo del registro, mínimo 2 (`c.isolate_limit`), sumando precios, perfiles e historial cripto. Por encima no se aparta ninguno más y el validador
  bloquea como siempre. El job `publish` vuelve a exigir el tope leyendo `counts.isolated`.
* **Ningún dato se corrige ni se rellena**: se conserva lo ya publicado o se omite.
* El validador de `publish` sigue igual de estricto con el sitio que recibe.

## Pruebas
* Rojo (tests nuevos con los scripts de `main`): 13 fallan, 5 pasan. Entre los fallos, `s/AAPL/p.json: profile: pb: debe ser > 0`, el mismo mensaje del 19-12.
* Verde: 18 pasan (`tests/test_aislar_simbolo_invalido_AT04.py`).
* Controles negativos: 3 símbolos malos con tope 2 bloquean; el tope suma clases distintas; un fichero global inválido bloquea; el validador rechaza el mismo fichero si le llega.
* REQUISITO CAMBIADO: `test_punta_a_punta_control_negativo_sin_el_filtro_el_validador_corta` apaga también el aislamiento, porque ahora ese caso se publica sin el perfil malo.
* Coste: unos 2 s por run para 4.300 ficheros (extrapolado de 112 ficheros sintéticos).

## Lo que sigue bloqueando con un solo símbolo (decide Alex)
1. **Reglas de continuidad** (precio ×2 o ÷2, serie rescalada más del 5 %, año cerrado reescrito, pico). Un split normal entra aquí y hoy exige `allow_regression`. No se ha tocado: el job
   `fetch` no recibe `allow_regression`, así que apartarlo sin más dejaría fuera el dato nuevo también cuando se autoriza.
2. **`crypto/latest.json`**, que es un fichero global: una moneda fuera de rango lo invalida entero. El caso conocido (precio < 5e-9) lo arregla F-01 en `claude/fix-revision-publico`.

## No probado
Actions y Yahoo reales. Los datos inválidos de los tests son inyectados.
