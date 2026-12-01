"""Vale de salida de almacén: PDF simple tipo boleta con firmas y código de verificación."""
import hashlib
import hmac
import io
from datetime import datetime

from flask import current_app
from reportlab.lib import colors
from reportlab.lib.pagesizes import A5
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas


def codigo_verificacion(numero, insumo_id, cantidad, obra, responsable_nombre, receptor_nombre):
    """Código corto que liga el vale impreso con los datos registrados en el sistema."""
    datos = '|'.join(str(x) for x in (numero, insumo_id, cantidad, obra, responsable_nombre, receptor_nombre))
    clave = current_app.config['SECRET_KEY'].encode()
    firma = hmac.new(clave, datos.encode(), hashlib.sha256).hexdigest().upper()
    return f'{firma[:4]}-{firma[4:8]}-{firma[8:12]}'


def generar_vale_pdf(numero, insumo, cantidad, obra, motivo, responsable_nombre, responsable_cargo,
                     receptor_nombre, emitido_por, verificacion, detalle=''):
    buffer = io.BytesIO()
    ancho, alto = A5
    c = canvas.Canvas(buffer, pagesize=A5)
    c.setTitle(f'Vale de salida {numero}')
    c.setAuthor(current_app.config.get('EMPRESA_NOMBRE', ''))
    m = 14 * mm
    y = alto - m

    empresa = current_app.config.get('EMPRESA_NOMBRE', '')
    c.setFont('Helvetica-Bold', 11)
    c.drawString(m, y, empresa)
    c.setFont('Helvetica', 7.5)
    c.drawString(m, y - 11, 'Almacén de obra')

    # Recuadro de número (estilo boleta)
    bw, bh = 55 * mm, 18 * mm
    bx, by = ancho - m - bw, y - bh + 8
    c.setStrokeColor(colors.black)
    c.setLineWidth(1)
    c.rect(bx, by, bw, bh)
    c.setFont('Helvetica-Bold', 8)
    c.drawCentredString(bx + bw / 2, by + bh - 10, 'VALE DE SALIDA')
    c.setFont('Helvetica-Bold', 11)
    c.drawCentredString(bx + bw / 2, by + 6, f'N° {numero}')

    y -= 30 * mm
    ahora = datetime.now()
    filas = [
        ('Fecha', ahora.strftime('%d/%m/%Y  %H:%M')),
        ('Destino (obra)', obra),
        ('Motivo', motivo),
        ('Retira', f'{responsable_nombre} ({responsable_cargo})' if responsable_cargo else responsable_nombre),
        ('Recibe', receptor_nombre),
    ]
    for etiqueta, valor in filas:
        c.setFont('Helvetica-Bold', 8.5)
        c.drawString(m, y, f'{etiqueta}:')
        c.setFont('Helvetica', 8.5)
        c.drawString(m + 30 * mm, y, (valor or '-')[:70])
        y -= 13

    # Detalle
    y -= 6
    col = [m, m + 26 * mm, ancho - m - 38 * mm, ancho - m - 18 * mm, ancho - m]
    c.setFillColor(colors.HexColor('#e5e7eb'))
    c.rect(m, y - 4, ancho - 2 * m, 14, stroke=0, fill=1)
    c.setFillColor(colors.black)
    c.setFont('Helvetica-Bold', 8)
    for x, t in zip(col, ['Código', 'Descripción', 'Unidad', 'Cant.']):
        c.drawString(x + 2, y, t)
    y -= 16
    c.setFont('Helvetica', 8.5)
    c.drawString(col[0] + 2, y, insumo.codigo or '')
    c.drawString(col[1] + 2, y, (insumo.nombre or '')[:42])
    c.drawString(col[2] + 2, y, (insumo.unidad or '')[:10])
    c.drawRightString(col[4] - 2, y, str(cantidad))
    if detalle:
        y -= 11
        c.setFont('Helvetica', 7.5)
        c.drawString(col[1] + 2, y, detalle[:60])
    y -= 6
    c.setLineWidth(0.5)
    c.line(m, y, ancho - m, y)

    # Firmas
    y -= 34 * mm
    w = (ancho - 2 * m - 12 * mm) / 2
    for i, (titulo, nombre) in enumerate([('Entrega / Responsable del retiro', responsable_nombre),
                                           ('Recibe conforme', receptor_nombre)]):
        x = m + i * (w + 12 * mm)
        c.line(x, y, x + w, y)
        c.setFont('Helvetica-Bold', 7.5)
        c.drawCentredString(x + w / 2, y - 10, titulo)
        c.setFont('Helvetica', 7.5)
        c.drawCentredString(x + w / 2, y - 20, nombre[:40])
        c.drawCentredString(x + w / 2, y - 30, 'DNI: ____________________')

    # Pie de verificación
    c.setFont('Helvetica', 7)
    c.setFillColor(colors.HexColor('#475569'))
    c.drawString(m, m, f'Código de verificación: {verificacion}')
    c.drawRightString(ancho - m, m, f'Emitido por: {emitido_por}')
    c.drawString(m, m - 9, 'Este vale debe firmarse y adjuntarse al sistema para registrar la salida.')

    c.showPage()
    c.save()
    return buffer.getvalue()
