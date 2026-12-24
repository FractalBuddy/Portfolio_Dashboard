# Los `i.json` desaparecían en un run sin nada que refrescar

Rama `claude/conservar-intradia`, desde `main` en `898ad92`. Sin PR, sin fusionar y sin lanzar ningún workflow.

## Qué pasó (logs de «Publish feed v2», 22-12-2026)

| Run | Hora UTC | Tocaban | Ficheros del sitio nuevo |
|---|---|---|---|
| `51093500683` | 15:17 | 49 | 4393 |
| `51100783698` | 15:49 | **0** | **4344** (−49) |
| `51105294640` | 16:09 | 49 | 4393 |

El registro tiene 49 símbolos `hot`, los únicos con intradía. Duró hasta el run siguiente, unos 20 minutos.

## Causa
Fallo del generador, no de la caché ni de la publicación. En el run de las 15:49 la caché dio 4051 aciertos y 0 ausentes: los 49 ficheros llegaron al generador. `Run.carry()`, que conserva lo de
un símbolo que no toca, copiaba `latest.json` y el diario pero no `i.json`. Es así desde el primer commit del repo. Solo se ve si un run trabaja con los `hot` refrescados hace menos de 45 min: con
`force`, o cuando el feed tiene entre 40 min (puerta de frescura) y 45 min (intervalo de los `hot`).
El contrato solo manda quitar el fichero si el símbolo **falla**.

## Arreglo
`carry_intraday()` copia el `i.json` byte a byte solo si el símbolo es `hot`, no ha fallado, se refrescó hace menos de 45 min y conserva divisa y unidad. En los demás casos (fallo, aplazado
por límite de Yahoo, pausado, ya no `hot`) se sigue quitando, porque el cliente pinta solo la hora y un intradía viejo pasaría por el de hoy.

## Pruebas (`tests/test_conservar_intradia.py`)
* Rojo con el código de `main`: 2 fallan, 7 pasan. Verde: 9 pasan.
* Mutante sin el límite de 45 min: fallan los controles de «aplazado» y «pausado».

## No probado
Actions y Yahoo reales.
