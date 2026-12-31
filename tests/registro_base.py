"""Registro real SIN las filas de las tandas «top800-mcap» (27-12-2026 en adelante): las pruebas de las listas y tramos anteriores siguen comprobando
exactamente lo mismo que antes, y las tandas nuevas las comprueba tests/test_top800.py. Se quita por texto, sin reformatear el resto del fichero."""
import atexit
import pathlib
import shutil
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
MARCA = '"top800-mcap@'
MARCA_1500 = '"top1318-mcap@'   # candidatos del 31-12-2026 hacia ~1.500 filas
# Líneas de origen añadidas el 30-12-2026 (sustituyen a ADR en USD): tampoco estaban en las listas y tramos anteriores.
EUROPEAS = tuple('{"symbol":"%s",' % s for s in (
    "ASML.AS", "NOVO-B.CO", "GSK.L", "RIO.L", "ABI.BR", "DGE.L", "BATS.L", "INGA.AS", "UBSG.SW", "REL.L", "NG.L",
    "RACE.MI", "ENI.MI", "EQNR.OL", "ERIC-B.ST", "NOKIA.HE", "LLOY.L", "BARC.L", "NWG.L", "ALC.SW", "VUSA.AS"))


# ADR en USD dormidos al activar esas líneas (30-12-2026): las pruebas de tandas anteriores los siguen viendo como estaban.
ADR = tuple('{"symbol":"%s",' % s for s in "ASML NVO GSK RIO BUD DEO BTI ING UBS RELX NGG RACE E EQNR ERIC NOK LYG BCS NWG ALC".split())

# Acciones de v1 añadidas el 31-12-2026 para conservar su histórico sin el feed v1: tampoco estaban.
SOLO_V1 = tuple('{"symbol":"%s",' % s for s in ("IPGP", "NOVT", "AMS.SW", "AMP.MC", "NXT.MC"))


def registro_sin_top800():
    lineas = (ROOT / "registry.json").read_text(encoding="utf-8").split("\n")
    lineas = [x.replace('"status":"dormant"', '"status":"active"') if x.lstrip().startswith(ADR) else x for x in lineas]
    texto = "\n".join(x for x in lineas if not (x.lstrip().startswith(EUROPEAS + SOLO_V1) or (x.startswith('{"symbol"') and (MARCA in x or MARCA_1500 in x)))).replace(",\n],", "\n],")
    d = pathlib.Path(tempfile.mkdtemp(prefix="registro_base_"))
    atexit.register(shutil.rmtree, d, ignore_errors=True)
    f = d / "registry.json"
    f.write_text(texto, encoding="utf-8")
    return f
