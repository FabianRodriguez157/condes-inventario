"""Lectura de la lista de trabajadores en CSV. Reconoce las columnas por su título, el separador y la codificación."""
import csv
import io

from routes.importar_excel import MAX_FILAS, ErrorArchivo, _titulo

# campo -> (título en la plantilla, otros títulos que se reconocen)
COLUMNAS = {
    'nombres': ('Nombres', ['nombre', 'primer nombre']),
    'apellidos': ('Apellidos', ['apellido', 'apellidos completos']),
    'paterno': ('Apellido paterno', ['ap paterno', 'paterno', 'primer apellido']),
    'materno': ('Apellido materno', ['ap materno', 'materno', 'segundo apellido']),
    'dni': ('DNI', ['documento', 'n documento', 'nro documento', 'numero de documento', 'doc identidad',
                    'documento de identidad', 'nro dni', 'n dni', 'numero de dni', 'dni ce']),
    'cargo': ('Cargo', ['puesto', 'ocupacion', 'cargo actual']),
    'area': ('Área', ['departamento', 'oficina', 'gerencia']),
    'correo': ('Correo electrónico', ['correo', 'correos', 'correos electronico', 'correos electronicos', 'email',
                                      'e mail', 'mail', 'correo corporativo']),
    'telefono': ('Teléfono', ['telefonos', 'celular', 'movil', 'telefono celular', 'nro telefono', 'nro celular',
                              'numero de telefono', 'numero de celular', 'n telefono', 'n celular']),
}
PLANTILLA = ('nombres', 'apellidos', 'dni', 'cargo', 'area', 'correo', 'telefono')

TITULOS = {}
for _campo, (_plantilla, _otros) in COLUMNAS.items():
    for _prioridad, _t in enumerate([_plantilla, *_otros]):
        TITULOS[_titulo(_t)] = (_campo, _prioridad)


def _decodificar(contenido):
    if contenido.startswith((b'PK', b'\xd0\xcf\x11\xe0')):
        raise ErrorArchivo('Ese archivo es de Excel. Ábrelo en Excel y usa «Guardar como» → «CSV UTF-8».')
    if contenido.startswith((b'\xff\xfe', b'\xfe\xff')):
        codificaciones = ('utf-16',)
    else:
        codificaciones = ('utf-8-sig', 'cp1252')  # Excel en español guarda el CSV simple en cp1252
    for codificacion in codificaciones:
        try:
            texto = contenido.decode(codificacion)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ErrorArchivo('No se pudo leer el archivo. Guárdalo en Excel como «CSV UTF-8».')
    if '\x00' in texto:
        raise ErrorArchivo('El archivo no es un CSV válido. Guárdalo en Excel como «CSV UTF-8».')
    return texto


def _columnas(fila):
    elegidas = {}  # campo -> (prioridad, índice): si dos columnas dan el mismo dato, gana la más exacta
    for i, valor in enumerate(fila):
        campo, prioridad = TITULOS.get(_titulo(valor), (None, 0))
        if campo and (campo not in elegidas or prioridad < elegidas[campo][0]):
            elegidas[campo] = (prioridad, i)
    return {campo: i for campo, (_, i) in elegidas.items()}


def leer_csv(contenido):
    """Devuelve (info, filas). Cada fila: {'numero', 'valores' (los del formulario), 'avisos'}."""
    texto = _decodificar(contenido)
    mejor = None
    try:
        for separador in (';', ',', '\t'):
            lector = csv.reader(io.StringIO(texto, newline=''), delimiter=separador)
            for indice, fila in zip(range(15), lector):
                columnas = _columnas(fila)
                if mejor is None or len(columnas) > len(mejor[2]):
                    mejor = (separador, indice, columnas)
        separador, indice, columnas = mejor or (';', 0, {})
        if 'nombres' not in columnas or not {'apellidos', 'paterno'} & set(columnas):
            raise ErrorArchivo('No encontré los títulos. La primera fila debe tener al menos las columnas «Nombres» '
                               'y «Apellidos». Puedes usar la plantilla.')
        registros = list(csv.reader(io.StringIO(texto, newline=''), delimiter=separador))
    except csv.Error:
        raise ErrorArchivo('El archivo no es un CSV válido. Guárdalo en Excel como «CSV UTF-8».')

    titulos = registros[indice]
    filas = []
    for numero, registro in enumerate(registros[indice + 1:], start=indice + 2):
        celdas = {c: ' '.join(registro[i].split()) if i < len(registro) else '' for c, i in columnas.items()}
        if not any(celdas.values()):
            continue
        if len(filas) == MAX_FILAS:
            raise ErrorArchivo(f'La lista tiene más de {MAX_FILAS} filas. Divídela en varios archivos.')
        avisos = []
        valores = {c: celdas.get(c, '') for c in PLANTILLA}
        if not valores['apellidos']:
            valores['apellidos'] = ' '.join(x for x in (celdas.get('paterno'), celdas.get('materno')) if x)
        if len(valores['dni']) == 7 and valores['dni'].isascii() and valores['dni'].isdigit():
            valores['dni'] = '0' + valores['dni']
            avisos.append(f'Se completó el DNI con el cero inicial que Excel suele quitar: {valores["dni"]}.')
        filas.append({'numero': numero, 'valores': valores, 'avisos': avisos})
    if not filas:
        raise ErrorArchivo('La lista no tiene filas con datos debajo de los títulos.')
    info = {'columnas': [(COLUMNAS[c][0], titulos[columnas[c]].strip()) for c in COLUMNAS if c in columnas],
            'ignoradas': [t.strip() for i, t in enumerate(titulos) if t.strip() and i not in columnas.values()]}
    return info, filas


def plantilla_csv():
    """Solo los títulos. Con «;» y BOM para que Excel en español la abra en columnas y con tildes."""
    return ('﻿' + ';'.join(COLUMNAS[c][0] for c in PLANTILLA) + '\r\n').encode('utf-8')
