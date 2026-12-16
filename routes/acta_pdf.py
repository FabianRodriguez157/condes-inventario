"""Actas de entrega, devolución y traslado en PDF (A4), para imprimir y firmar.

Siguen el formato «Recepción / Entrega / Devolución de activo» del área de Logística y Gestión Patrimonial.
"""
import hashlib
import hmac
import io
from decimal import Decimal
from xml.sax.saxutils import escape

from flask import current_app
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

AREA = 'Logística y Gestión Patrimonial'
GRIS = colors.HexColor('#475569')
LINEA = colors.HexColor('#94a3b8')
FONDO = colors.HexColor('#e5e7eb')

_normal = ParagraphStyle('normal', fontName='Helvetica', fontSize=9, leading=12)
_celda = ParagraphStyle('celda', parent=_normal, fontSize=8, leading=10)
_negrita = ParagraphStyle('negrita', parent=_celda, fontName='Helvetica-Bold')
_centro = ParagraphStyle('centro', parent=_celda, alignment=TA_CENTER)
_centro_negrita = ParagraphStyle('centro_negrita', parent=_negrita, alignment=TA_CENTER)
_titulo = ParagraphStyle('titulo', parent=_centro_negrita, fontSize=13, leading=16)
_derecha = ParagraphStyle('derecha', parent=_celda, alignment=TA_RIGHT)


def _p(texto, estilo=_celda):
    return Paragraph(escape(str(texto or '—')), estilo)


def _soles(valor):
    return f'S/ {valor:,.2f}' if valor is not None else ''


def codigo_verificacion(acta):
    """Código corto que liga el acta impresa con lo registrado en el sistema."""
    datos = '|'.join([str(acta.numero), acta.fecha.isoformat(), acta.trabajador_nombre, acta.trabajador_dni or '']
                     + [f'{d.bien.codigo}:{d.condicion}' for d in acta.detalle]
                     # Lo agregado después solo cuenta si existe: las actas ya impresas conservan su código
                     + ([acta.tipo, acta.origen_nombre or ''] if acta.tipo != 'entrega' else [])
                     + ([acta.autoriza_nombre] if acta.autoriza_nombre else []))
    firma = hmac.new(current_app.config['SECRET_KEY'].encode(), datos.encode(), hashlib.sha256).hexdigest().upper()
    return f'{firma[:4]}-{firma[4:8]}-{firma[8:12]}'


def _conformidad(acta):
    total = len(acta.detalle)
    bienes = 'el bien detallado' if total == 1 else f'los {total} bienes detallados'
    persona = f'Yo, <b>{escape(acta.trabajador_nombre)}</b>' + (
        f', identificado(a) con documento N° <b>{escape(acta.trabajador_dni)}</b>' if acta.trabajador_dni else '')
    if acta.tipo == 'devolucion':
        return (f'{persona}, dejo constancia de que devuelvo {bienes}. Quien autoriza por la empresa declara '
                f'{"haberlo" if total == 1 else "haberlos"} revisado y estar conforme con la condición indicada. '
                f'Desde esta fecha {"deja" if total == 1 else "dejan"} de estar a mi cargo.')
    lo = 'lo' if total == 1 else 'los'
    de = f' de <b>{escape(acta.origen_nombre)}</b>' if acta.origen_nombre else ''
    return (f'{persona}, declaro recibir{de} {bienes} en la condición indicada. '
            f'Me comprometo a usar{lo} solo para las labores de la empresa, cuidar{lo}, no ceder{lo} a terceros '
            f'sin autorización, comunicar de inmediato cualquier pérdida, robo o daño, y devolver{lo} cuando la empresa '
            'lo solicite o al término de mi vínculo laboral.')


def _firmantes(acta):
    """[(título, nombre, dni, cargo)]. Sin quien autoriza, sus datos quedan en blanco para llenarlos a mano."""
    responsable = (acta.trabajador_nombre, acta.trabajador_dni, acta.trabajador_cargo)
    autoriza = ('Firma de quien autoriza', acta.autoriza_nombre, acta.autoriza_dni, acta.autoriza_cargo)
    if acta.origen_nombre:
        return [('Firma de quien entrega', acta.origen_nombre, acta.origen_dni, acta.origen_cargo),
                ('Firma del nuevo responsable', *responsable), autoriza]
    return [('Firma del solicitante / responsable', *responsable), autoriza]


def _identificacion(acta):
    """Filas de «Identificación y control»: (título, dato, título, dato)."""
    detalle = acta.detalle
    if len(detalle) == 1:
        d, b = detalle[0], detalle[0].bien
        codigo, descripcion, marca, serie = b.codigo, b.nombre, b.marca_modelo, b.serie
        estado, ubicacion = d.condicion, d.ubicacion
    else:
        codigo = descripcion = marca = serie = estado = f'Ver detalle ({len(detalle)} bienes)'
        lugares = {d.ubicacion for d in detalle}
        ubicacion = lugares.pop() if len(lugares) == 1 else 'Ver detalle'
    valores = [d.valor for d in detalle if d.valor is not None]
    notas = ' · '.join(x for x in (acta.motivo and f'Motivo: {acta.motivo}', acta.observaciones) if x)
    filas = [
        ('Código de seguridad', codigo_verificacion(acta), 'Fecha de registro', acta.fecha_creacion.strftime('%d/%m/%Y %H:%M')),
        ('N.° / correlativo', acta.numero_texto, 'Registrado por', acta.creado_por_nombre),
        ('Tipo de operación', acta.tipo_etiqueta.upper(), 'Fecha', acta.fecha.strftime('%d/%m/%Y')),
        ('Código patrimonial / interno', codigo, 'Descripción del activo', descripcion),
        ('Marca / modelo', marca, 'Serie / placa', serie),
        ('Estado físico', estado, 'Valor referencial', _soles(sum(valores, Decimal(0)) if valores else None)),
        ('Ubicación', ubicacion or (acta.ubicacion.etiqueta if acta.ubicacion else ''),
         'Responsable custodio', acta.trabajador_nombre),
        ('Área', acta.trabajador_area, 'Documento relacionado', acta.documento_relacionado),
    ]
    if acta.origen_nombre:
        filas.append(('Custodio anterior', acta.origen_nombre, 'DNI', acta.origen_dni))
    return filas, notas


def _seccion(titulo, util):
    banda = Table([[_p(titulo.upper(), _negrita)]], colWidths=[util])
    banda.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), FONDO), ('BOX', (0, 0), (-1, -1), 0.5, LINEA),
                               ('TOPPADDING', (0, 0), (-1, -1), 2.5), ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5)]))
    return banda


def _firmas(acta, util):
    """Un bloque por firmante: espacio para la firma y sus datos."""
    firmantes = _firmantes(acta)
    raya = '_' * (24 if len(firmantes) == 3 else 34)

    def dato(nombre, valor):
        return Paragraph(f'<b>{nombre}:</b> {escape(valor) if valor else raya}', _celda)

    tabla = Table([
        [_p(titulo, _centro_negrita) for titulo, *_ in firmantes],
        [''] * len(firmantes),
        [dato('Nombre', nombre) for _, nombre, _, _ in firmantes],
        [dato('DNI', dni) for _, _, dni, _ in firmantes],
        [dato('Cargo', cargo) for _, _, _, cargo in firmantes],
    ], colWidths=[util / len(firmantes)] * len(firmantes), rowHeights=[None, 22 * mm, None, None, None])
    tabla.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.5, LINEA), ('LINEBEFORE', (1, 0), (-1, -1), 0.5, LINEA),
        ('LINEBELOW', (0, 0), (-1, 0), 0.5, LINEA), ('LINEABOVE', (0, 2), (-1, 2), 0.5, LINEA),
        ('TOPPADDING', (0, 2), (-1, -1), 2), ('BOTTOMPADDING', (0, 2), (-1, -1), 2)]))
    return tabla


class _ConTotalDePaginas(Canvas):
    """Escribe el pie al final, cuando ya se sabe cuántas páginas hay."""

    pie = ''

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._paginas = []

    def showPage(self):
        self._paginas.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        for pagina in self._paginas:
            self.__dict__.update(pagina)
            self.setFont('Helvetica', 7)
            self.setFillColor(GRIS)
            self.drawCentredString(A4[0] / 2, 9 * mm, f'{self.pie} | Página {self._pageNumber} de {len(self._paginas)}')
            super().showPage()
        super().save()


def pdf_acta(acta):
    empresa = current_app.config.get('EMPRESA_NOMBRE', '')
    buffer = io.BytesIO()
    m = 14 * mm
    util = A4[0] - 2 * m
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=m, rightMargin=m, topMargin=12 * mm, bottomMargin=16 * mm,
                            title=f'Acta de {acta.tipo_etiqueta.lower()} {acta.numero_texto}', author=empresa)

    margen_cero = [('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0)]
    cabecera = Table([[_p(' · '.join(x for x in (empresa, AREA.upper()) if x), _negrita),
                       Paragraph('<b>CONTROLADO</b>', _derecha)]], colWidths=[util - 35 * mm, 35 * mm])
    cabecera.setStyle(TableStyle(margen_cero))
    titulo = Table([[Paragraph('RECEPCIÓN / ENTREGA / DEVOLUCIÓN DE ACTIVO', _titulo)]],
                   colWidths=[util], rowHeights=[10 * mm])
    titulo.setStyle(TableStyle([('BOX', (0, 0), (-1, -1), 1.2, colors.black), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                                ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 3)]))

    filas, notas = _identificacion(acta)
    datos = [[_p(a, _negrita), _p(b), _p(c, _negrita), _p(d)] for a, b, c, d in filas]
    datos.append([_p('Observaciones', _negrita), Paragraph(escape(notas).replace('\n', '<br/>') or '—', _celda), '', ''])
    tabla_datos = Table(datos, colWidths=[30 * mm, util / 2 - 30 * mm, 34 * mm, util / 2 - 34 * mm])
    tabla_datos.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.5, LINEA), ('SPAN', (1, -1), (3, -1)), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 2.5), ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5)]))

    detalle = [[_p(t, _centro_negrita) for t in ('Ítem', 'Código activo', 'Descripción', 'Serie / placa', 'Estado',
                                                  'Ubicación', 'Responsable', 'Valor')]]
    for i, d in enumerate(acta.detalle, 1):
        b = d.bien
        descripcion = escape(b.nombre) + (f'<br/><font color="#475569">{escape(b.marca_modelo)}</font>' if b.marca_modelo else '')
        detalle.append([_p(f'{i:02d}', _centro), _p(b.codigo), Paragraph(descripcion, _celda), _p(b.serie),
                        _p(d.condicion, _centro), _p(d.ubicacion or (acta.ubicacion.etiqueta if acta.ubicacion else '')),
                        _p(acta.trabajador_nombre), _p(_soles(d.valor), _derecha)])
    anchos = [10, 25, 0, 26, 16, 28, 26, 21]
    anchos[2] = util / mm - sum(anchos)
    tabla_detalle = Table(detalle, colWidths=[a * mm for a in anchos], repeatRows=1)
    tabla_detalle.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.5, LINEA), ('BOX', (0, 0), (-1, 0), 1, colors.black), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 3), ('RIGHTPADDING', (0, 0), (-1, -1), 3),
        ('TOPPADDING', (0, 0), (-1, -1), 2.5), ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5)]))

    historia = [
        cabecera, titulo, Spacer(1, 5 * mm),
        _seccion('Identificación y control', util), tabla_datos, Spacer(1, 5 * mm),
        _seccion('Detalle', util), tabla_detalle, Spacer(1, 5 * mm),
        KeepTogether([_seccion('Firmas y responsabilidades', util), Spacer(1, 2 * mm),
                      Paragraph(_conformidad(acta), _normal), Spacer(1, 3 * mm), _firmas(acta, util)]),
    ]
    lienzo = type('LienzoActa', (_ConTotalDePaginas,), {'pie': f'Área de {AREA} | Acta N° {acta.numero_texto}'})
    doc.build(historia, canvasmaker=lienzo)
    return buffer.getvalue()
