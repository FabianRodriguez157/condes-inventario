"""PDF de etiquetas de Patrimonio: código, nombre y un QR que abre la ficha del bien."""
from io import BytesIO

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

# Formatos de hoja: columnas × filas de etiquetas de ancho × alto, con el margen de la hoja
FORMATOS = {
    'a4_24': {'nombre': 'Hoja A4 de 24 stickers (70 × 37 mm)', 'pagina': A4, 'columnas': 3, 'filas': 8,
              'ancho': 70 * mm, 'alto': 37 * mm, 'margen_x': 0, 'margen_y': 0.5 * mm, 'relleno': 2.5 * mm},
    'a4_40': {'nombre': 'Hoja A4 de 40 stickers (52,5 × 29,7 mm)', 'pagina': A4, 'columnas': 4, 'filas': 10,
              'ancho': 52.5 * mm, 'alto': 29.7 * mm, 'margen_x': 0, 'margen_y': 0, 'relleno': 2 * mm},
    'rollo_50x25': {'nombre': 'Rollo de impresora térmica (50 × 25 mm)', 'pagina': (50 * mm, 25 * mm),
                    'columnas': 1, 'filas': 1, 'ancho': 50 * mm, 'alto': 25 * mm, 'margen_x': 0, 'margen_y': 0,
                    'relleno': 1.5 * mm},
}
FORMATO_INICIAL = 'a4_24'
GRIS = HexColor('#555555')


def por_hoja(formato):
    f = FORMATOS[formato]
    return f['columnas'] * f['filas']


def _recortar(texto, fuente, tamano, ancho):
    if stringWidth(texto, fuente, tamano) <= ancho:
        return texto
    while texto and stringWidth(texto + '…', fuente, tamano) > ancho:
        texto = texto[:-1]
    return texto.rstrip() + '…'


def _lineas(texto, fuente, tamano, ancho, maximo):
    """Reparte el texto en líneas que entran en el ancho; la última se corta con «…»."""
    lineas, actual = [], ''
    for palabra in texto.split():
        prueba = f'{actual} {palabra}'.strip()
        if stringWidth(prueba, fuente, tamano) <= ancho or not actual:
            actual = prueba
        else:
            lineas.append(actual)
            actual = palabra
    if actual:
        lineas.append(actual)
    if len(lineas) > maximo:
        lineas = lineas[:maximo - 1] + [' '.join(lineas[maximo - 1:])]
    return [_recortar(x, fuente, tamano, ancho) for x in lineas]


def _qr(c, texto, x, y, lado):
    widget = QrCodeWidget(texto, barLevel='M', barBorder=0)
    x0, y0, x1, y1 = widget.getBounds()
    dibujo = Drawing(lado, lado, transform=[lado / (x1 - x0), 0, 0, lado / (y1 - y0), 0, 0])
    dibujo.add(widget)
    renderPDF.draw(dibujo, c, x, y)


def _etiqueta(c, f, x, y, codigo, nombre, url, empresa):
    p = f['relleno']
    lado = f['alto'] - 2 * p
    _qr(c, url, x + p, y + p, lado)
    tx = x + p + lado + 2 * mm
    ancho = x + f['ancho'] - p - tx
    arriba = y + f['alto'] - p
    escala = f['alto'] / (37 * mm)

    tam = 6.5 * escala  # el nombre de la empresa se achica para entrar entero
    while tam > 4.5 and stringWidth(empresa.upper(), 'Helvetica-Bold', tam) > ancho:
        tam -= 0.25
    c.setFillColor(GRIS)
    c.setFont('Helvetica-Bold', tam)
    c.drawString(tx, arriba - tam, _recortar(empresa.upper(), 'Helvetica-Bold', tam, ancho))
    arriba -= tam + 1.5 * mm * escala

    tam_codigo = 12 * escala
    while tam_codigo > 6 and stringWidth(codigo, 'Helvetica-Bold', tam_codigo) > ancho:
        tam_codigo -= 0.5
    c.setFillColor('black')
    c.setFont('Helvetica-Bold', tam_codigo)
    c.drawString(tx, arriba - tam_codigo, codigo)
    arriba -= tam_codigo + 1.5 * mm * escala

    tam = max(5.5, 7.5 * escala)
    if nombre:
        c.setFont('Helvetica', tam)
        for linea in _lineas(nombre, 'Helvetica', tam, ancho, 3 if f['alto'] > 30 * mm else 2):
            if arriba - tam < y + p:
                break
            c.drawString(tx, arriba - tam, linea)
            arriba -= tam + 0.8 * mm
    c.setFillColor(GRIS)
    c.setFont('Helvetica', max(4.5, 5.5 * escala))
    c.drawString(tx, y + p, 'Bien patrimonial')


def pdf_etiquetas(etiquetas, formato, empresa, inicio=1):
    """etiquetas: [(código, nombre o None, dirección del QR)]. inicio: primera posición libre de la hoja."""
    f = FORMATOS[formato]
    buffer = BytesIO()
    c = canvas.Canvas(buffer, pagesize=f['pagina'])
    c.setTitle('Etiquetas de patrimonio')
    c.setAuthor(empresa)
    _, alto_pagina = f['pagina']
    posicion = max(1, min(inicio, por_hoja(formato))) - 1
    for codigo, nombre, url in etiquetas:
        if posicion == por_hoja(formato):
            c.showPage()
            posicion = 0
        fila, columna = divmod(posicion, f['columnas'])
        x = f['margen_x'] + columna * f['ancho']
        y = alto_pagina - f['margen_y'] - (fila + 1) * f['alto']
        _etiqueta(c, f, x, y, codigo, nombre, url, empresa)
        posicion += 1
    c.showPage()
    c.save()
    return buffer.getvalue()
