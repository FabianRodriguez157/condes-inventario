"""Lectura de la lista de bienes en Excel (.xlsx) para importarla a Patrimonio.

Reconoce las columnas por su título aunque se llamen distinto (p. ej. «Descripción» por «Nombre»)
y convierte cada fila en los mismos datos que envía el formulario de registro, para validarlas igual.
"""
import re
import unicodedata
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

MAX_FILAS = 2000
CONDICION_POR_DEFECTO = 'Bueno'

# campo -> (título en la plantilla, otros títulos que se reconocen)
COLUMNAS = {
    # Sin «item»: en muchas listas es solo el número de fila
    'nombre': ('Nombre', ['nombre del bien', 'descripcion', 'descripcion del bien', 'bien', 'articulo', 'equipo',
                          'producto']),
    'categoria': ('Categoría', ['tipo', 'clase', 'familia', 'grupo', 'tipo de bien']),
    'ubicacion': ('Ubicación', ['lugar', 'sede', 'local', 'obra', 'ubicacion actual']),
    'area': ('Área', ['oficina', 'ambiente', 'departamento']),
    'marca': ('Marca', []),
    'modelo': ('Modelo', []),
    'serie': ('Número de serie', ['serie', 'n serie', 'n de serie', 'no serie', 'nro serie', 'nro de serie',
                                  'numero serie', 's n', 'sn', 'serial']),
    'cantidad': ('Cantidad', ['cant', 'unidades']),
    'condicion': ('Condición', ['estado', 'estado de conservacion', 'condicion fisica', 'conservacion']),
    'fecha_compra': ('Fecha de compra', ['fecha', 'fecha compra', 'fecha de adquisicion', 'fecha adquisicion']),
    'costo': ('Costo sin IGV (S/)', ['costo', 'costo sin igv', 'precio', 'valor', 'importe', 'monto',
                                     'costo unitario', 'precio unitario', 'valor de compra']),
    'proveedor': ('Proveedor', ['razon social']),
    'comprobante_numero': ('N° de comprobante', ['comprobante', 'factura', 'n factura', 'nro factura',
                                                 'n de factura', 'numero de factura', 'documento']),
    'codigo_anterior': ('Código anterior', ['codigo', 'cod', 'codigo patrimonial', 'cod patrimonial',
                                            'codigo de inventario', 'etiqueta']),
    'observaciones': ('Observaciones', ['observacion', 'obs', 'notas', 'comentarios', 'comentario', 'detalle']),
}
OBLIGATORIAS = ('nombre', 'categoria', 'ubicacion')

CONDICIONES_EQUIVALENTES = {
    'Bueno': {'bueno', 'buena', 'b', 'nuevo', 'nueva', 'operativo', 'operativa', 'optimo', 'ok', 'bien'},
    'Regular': {'regular', 'r', 'usado', 'usada'},
    'Malo': {'malo', 'mala', 'm', 'deteriorado', 'deteriorada', 'inoperativo', 'inoperativa', 'averiado',
             'averiada', 'danado', 'danada'},
}


def normalizar(texto):
    """Minúsculas, sin tildes ni espacios sobrantes, con guiones uniformes: para comparar nombres."""
    texto = re.sub(r'\s*[-–—]\s*', ' - ', str(texto or '').lower())  # antes de quitar tildes: el «—» se perdería
    texto = unicodedata.normalize('NFKD', texto).encode('ascii', 'ignore').decode()
    return ' '.join(texto.split())


def _titulo(texto):
    """Título de columna comparable: sin signos (°, *, paréntesis, puntos)."""
    return ' '.join(re.sub(r'[^a-z0-9]+', ' ', normalizar(texto)).split())


# título comparable -> (campo, prioridad): si dos columnas dan el mismo dato, gana la de título más exacto
TITULOS = {}
for _campo, (_plantilla, _otros) in COLUMNAS.items():
    for _prioridad, _t in enumerate([_campo.replace('_', ' '), _plantilla, *_otros]):
        TITULOS.setdefault(_titulo(_t), (_campo, _prioridad))


class ErrorArchivo(Exception):
    """El archivo no se puede leer o no tiene el formato esperado."""


def _hoja_y_titulos(libro):
    """Primera hoja con una fila de títulos reconocible entre las 15 primeras filas."""
    for hoja in libro.worksheets:
        for numero, fila in enumerate(hoja.iter_rows(max_row=15, values_only=True), start=1):
            elegidas = {}  # campo -> (prioridad, índice de columna)
            for i, valor in enumerate(fila):
                campo, prioridad = TITULOS.get(_titulo(valor), (None, 0)) if valor is not None else (None, 0)
                if campo and (campo not in elegidas or prioridad < elegidas[campo][0]):
                    elegidas[campo] = (prioridad, i)
            columnas = {i: campo for campo, (_, i) in elegidas.items()}
            if 'nombre' in columnas.values() and len(columnas) >= 2:
                ignoradas = [str(v).strip() for i, v in enumerate(fila) if v not in (None, '') and i not in columnas]
                originales = {campo: str(fila[i]).strip() for i, campo in columnas.items()}
                return hoja, numero, columnas, originales, ignoradas
    raise ErrorArchivo('No encontré la fila de títulos. La lista debe tener al menos una columna «Nombre» '
                       'y otra más, como «Categoría» o «Ubicación». Puedes usar la plantilla.')


def _texto(valor):
    if valor is None:
        return ''
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)  # una serie 12345 no debe quedar como «12345.0»
    if isinstance(valor, (datetime, date)):
        return valor.strftime('%d/%m/%Y')
    return ' '.join(str(valor).split())


def _fecha(valor):
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    if isinstance(valor, (int, float)) and 20000 < valor < 80000:  # número de serie de fecha de Excel
        return date(1899, 12, 30) + timedelta(days=int(valor))
    texto = _texto(valor)
    for formato in ('%d/%m/%Y', '%d-%m-%Y', '%Y-%m-%d', '%d/%m/%y', '%d.%m.%Y'):
        try:
            return datetime.strptime(texto, formato).date()
        except ValueError:
            pass
    raise ValueError


def _costo(valor):
    if isinstance(valor, (int, float)):
        return Decimal(str(valor))
    texto = re.sub(r'(?i)s/\.?|soles|pen|\s', '', _texto(valor))
    if ',' in texto and '.' in texto:  # el último separador es el de decimales
        decimal = ',' if texto.rfind(',') > texto.rfind('.') else '.'
        texto = texto.replace('.' if decimal == ',' else ',', '').replace(',', '.')
    elif ',' in texto:  # «1,250» son miles; «1250,5» son decimales
        texto = texto.replace(',', '') if re.fullmatch(r'\d{1,3}(,\d{3})+', texto) else texto.replace(',', '.')
    return Decimal(texto)


def leer_filas(contenido, categorias, ubicaciones):
    """Lee el Excel. Devuelve (info, filas).

    categorias, ubicaciones: listas de objetos con id, y nombre/prefijo o nombre/area/etiqueta.
    Cada fila: {'numero', 'valores' (para el formulario), 'errores'}. Los valores todavía se validan
    con las mismas reglas del formulario de registro.
    """
    try:
        libro = load_workbook(BytesIO(contenido), read_only=True, data_only=True)
    except Exception:
        raise ErrorArchivo('No se pudo leer el archivo. Debe ser un Excel .xlsx; si es .xls o .csv, '
                           'ábrelo en Excel y guárdalo como «Libro de Excel (.xlsx)».')
    try:
        hoja, fila_titulos, columnas, originales, ignoradas = _hoja_y_titulos(libro)
        faltan = [COLUMNAS[c][0] for c in OBLIGATORIAS if c not in columnas.values()]
        if faltan:
            raise ErrorArchivo(f'Falta la columna {", ".join(faltan)}. Agrégala al Excel y vuelve a subirlo.')

        por_categoria = {}
        for c in categorias:
            por_categoria[normalizar(c.nombre)] = c
            por_categoria[normalizar(c.prefijo)] = c
        por_ubicacion, por_nombre = {}, {}
        for u in ubicaciones:
            por_ubicacion[normalizar(u.etiqueta)] = u
            por_nombre.setdefault(normalizar(u.nombre), []).append(u)
        for nombre, lista in por_nombre.items():  # «Sede Norte» sola, si no hay dudas
            sin_area = [u for u in lista if not u.area]
            if len(lista) == 1 or len(sin_area) == 1:
                por_ubicacion.setdefault(nombre, (sin_area or lista)[0])

        filas = []
        for numero, fila in enumerate(hoja.iter_rows(min_row=fila_titulos + 1, values_only=True),
                                      start=fila_titulos + 1):
            celdas = {campo: fila[i] if i < len(fila) else None for i, campo in columnas.items()}
            if all(_texto(v) == '' for v in celdas.values()):
                continue
            if len(filas) == MAX_FILAS:
                raise ErrorArchivo(f'La lista tiene más de {MAX_FILAS} filas. Divídela en varios archivos.')
            filas.append(_convertir(numero, celdas, por_categoria, por_ubicacion))
    finally:
        libro.close()
    if not filas:
        raise ErrorArchivo('La lista no tiene filas con datos debajo de los títulos.')
    info = {'hoja': hoja.title, 'columnas': [(COLUMNAS[c][0], originales[c]) for c in COLUMNAS if c in originales],
            'ignoradas': ignoradas}
    return info, filas


def _convertir(numero, celdas, por_categoria, por_ubicacion):
    errores, avisos = [], []
    valores = {campo: _texto(celdas.get(campo)) for campo in (
        'nombre', 'marca', 'modelo', 'serie', 'proveedor', 'comprobante_numero', 'codigo_anterior', 'observaciones')}

    categoria = por_categoria.get(normalizar(celdas.get('categoria')))
    if not _texto(celdas.get('categoria')):
        errores.append('Falta la categoría.')
    elif categoria is None:
        errores.append(f'La categoría «{_texto(celdas.get("categoria"))}» no existe en Patrimonio.')
    valores['categoria_id'] = str(categoria.id) if categoria else ''

    lugar = _texto(celdas.get('ubicacion'))
    if _texto(celdas.get('area')):
        lugar = f'{lugar} — {_texto(celdas.get("area"))}'
    ubicacion = por_ubicacion.get(normalizar(lugar))
    if not _texto(celdas.get('ubicacion')):
        errores.append('Falta la ubicación.')
    elif ubicacion is None:
        errores.append(f'La ubicación «{lugar}» no existe en Patrimonio.')
    valores['ubicacion_id'] = str(ubicacion.id) if ubicacion else ''

    condicion = normalizar(celdas.get('condicion'))
    valores['condicion'] = next((c for c, equivalentes in CONDICIONES_EQUIVALENTES.items()
                                 if condicion in equivalentes), None)
    if not condicion:
        valores['condicion'] = CONDICION_POR_DEFECTO
        avisos.append(f'Sin condición: se registra como {CONDICION_POR_DEFECTO}.')
    elif valores['condicion'] is None:
        errores.append(f'La condición «{_texto(celdas.get("condicion"))}» no se reconoce: usa Bueno, Regular o Malo.')
        valores['condicion'] = CONDICION_POR_DEFECTO

    valores['fecha_compra'] = ''
    if _texto(celdas.get('fecha_compra')):
        try:
            valores['fecha_compra'] = _fecha(celdas['fecha_compra']).isoformat()
        except (ValueError, OverflowError):
            errores.append(f'La fecha «{_texto(celdas["fecha_compra"])}» no se reconoce. Usa día/mes/año.')

    valores['costo'] = ''
    if _texto(celdas.get('costo')):
        try:
            valores['costo'] = str(_costo(celdas['costo']))
        except (InvalidOperation, ValueError):
            errores.append(f'El costo «{_texto(celdas["costo"])}» no es un número.')

    cantidad = 1
    if _texto(celdas.get('cantidad')):
        try:
            cantidad = int(Decimal(_texto(celdas['cantidad'])))
            if not 1 <= cantidad <= 100:
                raise ValueError
        except (InvalidOperation, ValueError):
            errores.append('La cantidad debe ser un número entero de 1 a 100.')
            cantidad = 1
        if cantidad > 1 and valores['serie']:
            errores.append('Una fila con número de serie es un solo bien: usa una fila por cada serie.')
        if cantidad > 1 and valores['codigo_anterior']:
            errores.append('Una fila con código anterior es un solo bien: usa una fila por cada código.')
    return {'numero': numero, 'valores': valores, 'cantidad': cantidad, 'errores': errores, 'avisos': avisos,
            'categoria': categoria, 'ubicacion': ubicacion}


def plantilla(categorias, ubicaciones, condiciones):
    """Excel vacío con los títulos y listas desplegables de categoría, ubicación y condición."""
    libro = Workbook()
    hoja = libro.active
    hoja.title = 'Bienes'
    titulos = [COLUMNAS[c][0] for c in COLUMNAS if c != 'area']
    hoja.append(titulos)
    for i, titulo in enumerate(titulos, start=1):
        celda = hoja.cell(row=1, column=i)
        celda.font = Font(bold=True, color='FFFFFF')
        celda.fill = PatternFill('solid', fgColor='1F2A24')
        celda.alignment = Alignment(vertical='center', wrap_text=True)
        hoja.column_dimensions[celda.column_letter].width = max(14, len(titulo) + 4)
    hoja.column_dimensions['A'].width = 32
    hoja.column_dimensions['C'].width = 36
    hoja.freeze_panes = 'A2'

    listas = libro.create_sheet('Listas')
    for columna, (titulo, valores) in enumerate((
        ('Categorías', [c.nombre for c in categorias]),
        ('Ubicaciones', [u.etiqueta for u in ubicaciones]),
        ('Condiciones', list(condiciones)),
    ), start=1):
        listas.cell(row=1, column=columna, value=titulo).font = Font(bold=True)
        for fila, valor in enumerate(valores, start=2):
            listas.cell(row=fila, column=columna, value=valor)
        letra = listas.cell(row=1, column=columna).column_letter
        listas.column_dimensions[letra].width = 40
        destino = hoja.cell(row=1, column=titulos.index(
            {1: COLUMNAS['categoria'][0], 2: COLUMNAS['ubicacion'][0], 3: COLUMNAS['condicion'][0]}[columna]) + 1)
        if valores:
            validacion = DataValidation(type='list', formula1=f"=Listas!${letra}$2:${letra}${len(valores) + 1}",
                                        allow_blank=True, showErrorMessage=False)
            hoja.add_data_validation(validacion)
            validacion.add(f'{destino.column_letter}2:{destino.column_letter}{MAX_FILAS + 1}')

    ayuda = libro.create_sheet('Instrucciones')
    for linea in (
        'Una fila por cada bien. Obligatorios: Nombre, Categoría y Ubicación.',
        'Categoría, Ubicación y Condición se eligen de la lista desplegable (hoja «Listas»).',
        'Cantidad: para varios bienes iguales sin número de serie. Si tienen serie, usa una fila por cada uno.',
        'Condición: Bueno, Regular o Malo. Si se deja vacía, se registra como Bueno.',
        'Fecha de compra: día/mes/año. Costo: en soles, sin IGV, solo el número.',
        'Código anterior: la etiqueta o código que el bien ya tenía, si tenía uno.',
        'El sistema asigna el código nuevo (PAT-...) al importar. Antes de guardar, muestra una revisión.',
    ):
        ayuda.append([linea])
    ayuda.column_dimensions['A'].width = 110

    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()
