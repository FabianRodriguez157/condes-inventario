"""Actas de entrega, devolución y traslado de bienes en PDF (A4), para imprimir y firmar."""
import hashlib
import hmac
import io
from xml.sax.saxutils import escape

from flask import current_app
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

GRIS = colors.HexColor('#475569')
FONDO = colors.HexColor('#e5e7eb')

_normal = ParagraphStyle('normal', fontName='Helvetica', fontSize=9, leading=12)
_celda = ParagraphStyle('celda', parent=_normal, fontSize=8.5, leading=10.5)
_negrita = ParagraphStyle('negrita', parent=_celda, fontName='Helvetica-Bold')
_centro = ParagraphStyle('centro', parent=_celda, alignment=TA_CENTER)


def _p(texto, estilo=_celda):
    return Paragraph(escape(str(texto or '—')), estilo)


def codigo_verificacion(acta):
    """Código corto que liga el acta impresa con lo registrado en el sistema."""
    datos = '|'.join([str(acta.numero), acta.fecha.isoformat(), acta.trabajador_nombre, acta.trabajador_dni or '']
                     + [f'{d.bien.codigo}:{d.condicion}' for d in acta.detalle]
                     # Las de entrega no llevan el tipo: conservan el código con que ya se imprimieron
                     + ([acta.tipo, acta.origen_nombre or ''] if acta.tipo != 'entrega' else []))
    firma = hmac.new(current_app.config['SECRET_KEY'].encode(), datos.encode(), hashlib.sha256).hexdigest().upper()
    return f'{firma[:4]}-{firma[4:8]}-{firma[8:12]}'


def _conformidad(acta):
    total = len(acta.detalle)
    bienes = 'el bien detallado' if total == 1 else f'los {total} bienes detallados'
    persona = f'Yo, <b>{escape(acta.trabajador_nombre)}</b>' + (
        f', identificado(a) con documento N° <b>{escape(acta.trabajador_dni)}</b>' if acta.trabajador_dni else '')
    if acta.tipo == 'devolucion':
        return (f'{persona}, dejo constancia de que devuelvo {bienes}. Quien recibe por la empresa declara {"haberlo" if total == 1 else "haberlos"} '
                f'revisado y estar conforme con la condición indicada. Desde esta fecha {"deja" if total == 1 else "dejan"} '
                'de estar a mi cargo.')
    de = f' de <b>{escape(acta.origen_nombre)}</b>' if acta.origen_nombre else ''
    return (f'{persona}, declaro recibir{de} {bienes} en la condición indicada. '
            'Me comprometo a usarlos solo para las labores de la empresa, cuidarlos, no cederlos a terceros '
            'sin autorización, comunicar de inmediato cualquier pérdida, robo o daño, y devolverlos cuando la empresa '
            'lo solicite o al término de mi vínculo laboral.')


def _firmantes(acta):
    """((nombre, dni) de quien entrega, (nombre, dni) de quien recibe)."""
    persona, empresa = (acta.trabajador_nombre, acta.trabajador_dni), (acta.creado_por_nombre, None)
    if acta.tipo == 'devolucion':
        return persona, empresa
    return ((acta.origen_nombre, acta.origen_dni) if acta.origen_nombre else empresa), persona


def pdf_acta(acta):
    titulo = f'Acta de {acta.tipo_etiqueta.lower()}'
    empresa = current_app.config.get('EMPRESA_NOMBRE', '')
    verificacion = codigo_verificacion(acta)
    buffer = io.BytesIO()
    ancho, alto = A4
    m = 16 * mm

    def pie(c, doc):
        c.saveState()
        c.setFont('Helvetica', 7)
        c.setFillColor(GRIS)
        c.drawString(m, 10 * mm, f'{titulo} N° {acta.numero_texto} · Código de verificación: {verificacion}')
        c.drawRightString(ancho - m, 10 * mm, f'Página {doc.page}')
        c.restoreState()

    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=m, rightMargin=m, topMargin=m, bottomMargin=18 * mm,
                            title=f'{titulo} {acta.numero_texto}', author=empresa)
    util = ancho - 2 * m

    # Encabezado: empresa a la izquierda, recuadro con el número a la derecha (estilo de los vales)
    recuadro = Table([[Paragraph(f'<b>{titulo.upper()}</b>', _centro)],
                      [Paragraph(f'<font size="12"><b>N° {acta.numero_texto}</b></font>', _centro)]],
                     colWidths=[55 * mm], rowHeights=[6 * mm, 8 * mm])
    recuadro.setStyle(TableStyle([('BOX', (0, 0), (-1, -1), 1, colors.black),
                                  ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')]))
    encabezado = Table([[Paragraph(f'<font size="12"><b>{escape(empresa)}</b></font><br/>'
                                   '<font size="8" color="#475569">Control de bienes patrimoniales</font>', _normal),
                         recuadro]], colWidths=[util - 55 * mm, 55 * mm])
    encabezado.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LEFTPADDING', (0, 0), (0, 0), 0),
                                    ('RIGHTPADDING', (-1, 0), (-1, 0), 0)]))

    datos = [
        ('Fecha', acta.fecha.strftime('%d/%m/%Y'), 'DNI', acta.trabajador_dni),
        ('Devuelve' if acta.tipo == 'devolucion' else 'Responsable', acta.trabajador_nombre, 'Cargo', acta.trabajador_cargo),
        ('Ubicación', acta.ubicacion.etiqueta if acta.ubicacion else 'La de cada bien', 'Área', acta.trabajador_area),
    ]
    if acta.origen_nombre:
        datos.append(('Lo tenía', acta.origen_nombre, 'DNI', acta.origen_dni))
    tabla_datos = Table([[_p(a, _negrita), _p(b), _p(c, _negrita), _p(d)] for a, b, c, d in datos],
                        colWidths=[30 * mm, util - 30 * mm - 18 * mm - 45 * mm, 18 * mm, 45 * mm])
    tabla_datos.setStyle(TableStyle([('GRID', (0, 0), (-1, -1), 0.4, colors.grey),
                                     ('BACKGROUND', (0, 0), (0, -1), FONDO), ('BACKGROUND', (2, 0), (2, -1), FONDO),
                                     ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')]))

    filas = [[_p(t, _negrita) for t in ('N°', 'Código', 'Descripción', 'Serie', 'Condición')]]
    for i, d in enumerate(acta.detalle, 1):
        b = d.bien
        descripcion = escape(b.nombre) + (f'<br/><font color="#475569">{escape(" ".join(x for x in (b.marca, b.modelo) if x))}</font>'
                                          if b.marca or b.modelo else '')
        filas.append([_p(i, _centro), _p(b.codigo), Paragraph(descripcion, _celda), _p(b.serie), _p(d.condicion, _centro)])
    tabla_bienes = Table(filas, colWidths=[9 * mm, 30 * mm, util - 9 * mm - 30 * mm - 38 * mm - 20 * mm, 38 * mm, 20 * mm],
                         repeatRows=1)
    tabla_bienes.setStyle(TableStyle([('GRID', (0, 0), (-1, -1), 0.4, colors.grey), ('BACKGROUND', (0, 0), (-1, 0), FONDO),
                                      ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')]))

    conformidad = Paragraph(_conformidad(acta), _normal)

    def linea_dni(dni):
        return _p(f'DNI: {dni}' if dni else 'DNI: ____________________', _centro)

    entrega, recibe = _firmantes(acta)
    firmas = Table([
        ['', '', ''],
        [Paragraph('<b>Entrega</b>', _centro), '', Paragraph('<b>Recibe conforme</b>', _centro)],
        [_p(entrega[0], _centro), '', _p(recibe[0], _centro)],
        [linea_dni(entrega[1]), '', linea_dni(recibe[1])],
    ], colWidths=[(util - 16 * mm) / 2, 16 * mm, (util - 16 * mm) / 2], rowHeights=[22 * mm, None, None, None])
    firmas.setStyle(TableStyle([('LINEBELOW', (0, 0), (0, 0), 0.7, colors.black),
                                ('LINEBELOW', (2, 0), (2, 0), 0.7, colors.black)]))

    historia = [encabezado, Spacer(1, 8 * mm), tabla_datos, Spacer(1, 6 * mm), tabla_bienes, Spacer(1, 6 * mm)]
    if acta.motivo:
        historia += [Paragraph('<b>Motivo:</b> ' + escape(acta.motivo), _normal), Spacer(1, 4 * mm)]
    if acta.observaciones:
        historia += [Paragraph('<b>Observaciones:</b> ' + escape(acta.observaciones).replace('\n', '<br/>'), _normal),
                     Spacer(1, 4 * mm)]
    historia.append(KeepTogether([conformidad, Spacer(1, 4 * mm), firmas]))
    doc.build(historia, onFirstPage=pie, onLaterPages=pie)
    return buffer.getvalue()
