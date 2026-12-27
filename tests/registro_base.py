"""Registro real SIN las filas de las tandas «top800-mcap» (27-12-2026 en adelante): las pruebas de las listas y tramos anteriores siguen comprobando
exactamente lo mismo que antes, y las tandas nuevas las comprueba tests/test_top800.py. Se quita por texto, sin reformatear el resto del fichero."""
import atexit
import pathlib
import shutil
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
MARCA = '"top800-mcap@'


def registro_sin_top800():
    lineas = (ROOT / "registry.json").read_text(encoding="utf-8").split("\n")
    texto = "\n".join(x for x in lineas if not (x.startswith('{"symbol"') and MARCA in x)).replace(",\n],", "\n],")
    d = pathlib.Path(tempfile.mkdtemp(prefix="registro_base_"))
    atexit.register(shutil.rmtree, d, ignore_errors=True)
    f = d / "registry.json"
    f.write_text(texto, encoding="utf-8")
    return f
