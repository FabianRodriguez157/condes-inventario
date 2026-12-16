"""Fabricante de un equipo de red a partir de su MAC, con la lista pública de IEEE. No consulta internet.

Los datos están en datos/fabricantes_mac.txt, una versión reducida de oui.csv. Para crearla o actualizarla,
descarga https://standards-oui.ieee.org/oui/oui.csv con el navegador y ejecuta desde la raíz del proyecto:

    python -m routes.fabricantes ruta/al/oui.csv
"""
import csv
import os
import re
import sys
from functools import lru_cache

ARCHIVO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'datos', 'fabricantes_mac.txt')


@lru_cache(maxsize=1)
def _lista():
    """{'A4BF01': 'Nombre'}. Vacía si el archivo no está: la bandeja funciona igual, sin fabricante."""
    try:
        with open(ARCHIVO, encoding='utf-8') as f:
            return dict(linea.rstrip('\n').split('\t', 1) for linea in f if '\t' in linea)
    except OSError:
        return {}


def hay_lista():
    return bool(_lista())


def fabricante(mac):
    return _lista().get(mac.replace(':', '')[:6].upper(), '')


def reducir(origen, destino=ARCHIVO):
    """Convierte el oui.csv de IEEE en la lista reducida. Devuelve cuántos prefijos tiene."""
    prefijos = {}
    with open(origen, encoding='utf-8', errors='replace', newline='') as f:
        for fila in csv.DictReader(f):
            prefijo = (fila.get('Assignment') or '').strip().upper()
            nombre = ' '.join((fila.get('Organization Name') or '').split())[:80]
            if re.fullmatch(r'[0-9A-F]{6}', prefijo) and nombre:
                prefijos[prefijo] = nombre
    if len(prefijos) < 1000:
        raise SystemExit('El archivo no parece el oui.csv de IEEE: no se cambió nada.')
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    with open(destino, 'w', encoding='utf-8', newline='\n') as f:
        f.writelines(f'{p}\t{n}\n' for p, n in sorted(prefijos.items()))
    return len(prefijos)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(f'{reducir(sys.argv[1])} prefijos guardados en {ARCHIVO}')
