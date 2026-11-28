import html
import os
from datetime import datetime
from flask import current_app
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import (
    HRFlowable,
    Image,
    KeepTogether,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

VERDE_OSCURO = colors.HexColor('#14532d')
VERDE_MEDIO = colors.HexColor('#166534')
VERDE_SUAVE = colors.HexColor('#f0fdf4')
VERDE_BORDE = colors.HexColor('#bbf7d0')
GRIS_TEXTO = colors.HexColor('#334155')
GRIS_BORDE = colors.HexColor('#cbd5e1')
ROJO_TEXTO = colors.HexColor('#b91c1c')
VERDE_TEXTO = colors.HexColor('#15803d')


def esc(texto):
    return html.escape(str(texto if texto is not None else ''))


def obtener_estilos_pdf():
    base = getSampleStyleSheet()
    return {
        'titulo': ParagraphStyle(
            'CondesTitulo',
            parent=base['Normal'],
            fontName='Helvetica-Bold',
            fontSize=13,
            leading=16,
            textColor=VERDE_OSCURO,
            alignment=TA_LEFT,
        ),
        'subtitulo': ParagraphStyle(
            'CondesSubtitulo',
            parent=base['Normal'],
            fontName='Helvetica-Bold',
            fontSize=9,
            leading=12,
            textColor=VERDE_MEDIO,
            alignment=TA_LEFT,
        ),
        'meta_info': ParagraphStyle(
            'CondesMetaInfo',
            parent=base['Normal'],
            fontName='Helvetica',
            fontSize=8,
            leading=11,
            textColor=GRIS_TEXTO,
            alignment=TA_LEFT,
        ),
        'meta_caja': ParagraphStyle(
            'CondesMetaCaja',
            parent=base['Normal'],
            fontName='Helvetica',
            fontSize=8,
            leading=11,
            textColor=GRIS_TEXTO,
            alignment=TA_RIGHT,
        ),
        'ficha_label': ParagraphStyle(
            'CondesFichaLabel',
            parent=base['Normal'],
            fontName='Helvetica-Bold',
            fontSize=7.5,
            leading=10,
            textColor=VERDE_OSCURO,
            alignment=TA_LEFT,
        ),
        'ficha_valor': ParagraphStyle(
            'CondesFichaValor',
            parent=base['Normal'],
            fontName='Helvetica',
            fontSize=8,
            leading=10.5,
            textColor=colors.black,
            alignment=TA_LEFT,
        ),
        'th': ParagraphStyle(
            'CondesTH',
            parent=base['Normal'],
            fontName='Helvetica-Bold',
            fontSize=7.8,
            leading=10,
            textColor=colors.white,
            alignment=TA_CENTER,
        ),
        'td_izq': ParagraphStyle(
            'CondesTDIzq',
            parent=base['Normal'],
            fontName='Helvetica',
            fontSize=8,
            leading=10.5,
            textColor=colors.black,
            alignment=TA_LEFT,
        ),
        'td_centro': ParagraphStyle(
            'CondesTDCentro',
            parent=base['Normal'],
            fontName='Helvetica',
            fontSize=8,
            leading=10.5,
            textColor=colors.black,
            alignment=TA_CENTER,
        ),
        'td_der': ParagraphStyle(
            'CondesTDDer',
            parent=base['Normal'],
            fontName='Helvetica',
            fontSize=8,
            leading=10.5,
            textColor=colors.black,
            alignment=TA_RIGHT,
        ),
        'firma': ParagraphStyle(
            'CondesFirma',
            parent=base['Normal'],
            fontName='Helvetica',
            fontSize=8.5,
            leading=12,
            textColor=GRIS_TEXTO,
            alignment=TA_CENTER,
        ),
    }


def construir_encabezado_pdf(ancho_total, titulo, subtitulo, detalle_meta, estilos):
    empresa = current_app.config.get('EMPRESA_NOMBRE', 'CONDES CORPORACIÓN')
    logo_path = os.path.join(current_app.root_path, 'static', 'img', 'logo_condes_verde.png')

    if os.path.exists(logo_path):
        logo_cell = Image(logo_path, width=52, height=60)
    else:
        logo_cell = Paragraph(f'<b>{esc(empresa)}</b>', estilos['subtitulo'])

    col_logo = 72
    col_meta = 165
    col_centro = ancho_total - col_logo - col_meta

    bloque_centro = [
        Paragraph(esc(titulo), estilos['titulo']),
        Spacer(1, 2),
        Paragraph(f'{esc(empresa)} — {esc(subtitulo)}', estilos['subtitulo']),
    ]

    fecha_emision = datetime.now().strftime('%d/%m/%Y %H:%M')
    lineas_meta = [f'<b>Emisión:</b> {fecha_emision}'] + detalle_meta
    bloque_meta = Paragraph('<br/>'.join(lineas_meta), estilos['meta_caja'])

    tabla_header = Table(
        [[logo_cell, bloque_centro, bloque_meta]],
        colWidths=[col_logo, col_centro, col_meta],
    )
    tabla_header.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('ALIGN', (0, 0), (0, 0), 'CENTER'),
        ('LEFTPADDING', (0, 0), (-1, -1), 4),
        ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ('TOPPADDING', (0, 0), (-1, -1), 2),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('BOX', (2, 0), (2, 0), 0.6, VERDE_BORDE),
        ('BACKGROUND', (2, 0), (2, 0), VERDE_SUAVE),
        ('LEFTPADDING', (2, 0), (2, 0), 8),
        ('RIGHTPADDING', (2, 0), (2, 0), 8),
        ('TOPPADDING', (2, 0), (2, 0), 6),
        ('BOTTOMPADDING', (2, 0), (2, 0), 6),
    ]))

    return [
        tabla_header,
        Spacer(1, 4),
        HRFlowable(width='100%', thickness=1.5, color=VERDE_OSCURO, spaceAfter=10),
    ]


def construir_ficha_insumo(ancho_total, insumo, total_entradas, total_salidas, estilos):
    # 6 columnas: Etiqueta / Valor x 3 (total = 736pt en landscape)
    w_lbl = 86
    w_val = (ancho_total - (w_lbl * 3)) / 3.0

    rows = [
        [
            Paragraph('CÓDIGO:', estilos['ficha_label']),
            Paragraph(f'<b>{esc(insumo.codigo)}</b>', estilos['ficha_valor']),
            Paragraph('MATERIAL / EQUIPO:', estilos['ficha_label']),
            Paragraph(f'<b>{esc(insumo.nombre)}</b>', estilos['ficha_valor']),
            Paragraph('CATEGORÍA:', estilos['ficha_label']),
            Paragraph(esc(insumo.categoria), estilos['ficha_valor']),
        ],
        [
            Paragraph('ALMACÉN / OBRA:', estilos['ficha_label']),
            Paragraph(esc(insumo.ubicacion or 'Almacén Central'), estilos['ficha_valor']),
            Paragraph('UNIDAD / ESTADO:', estilos['ficha_label']),
            Paragraph(f'{esc(insumo.unidad)} — <b>{esc(insumo.estado)}</b>', estilos['ficha_valor']),
            Paragraph('STOCK ACTUAL / MÍN.:', estilos['ficha_label']),
            Paragraph(
                f'<b>{insumo.cantidad_actual}</b> / {insumo.stock_minimo} {esc(insumo.unidad)}',
                estilos['ficha_valor'],
            ),
        ],
    ]

    if insumo.observaciones:
        rows.append([
            Paragraph('OBSERVACIONES:', estilos['ficha_label']),
            Paragraph(esc(insumo.observaciones), estilos['ficha_valor']),
            '', '', '', '',
        ])

    ficha = Table(rows, colWidths=[w_lbl, w_val, w_lbl, w_val, w_lbl, w_val])
    ts = TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.5, GRIS_BORDE),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BACKGROUND', (0, 0), (0, -1), VERDE_SUAVE),
        ('BACKGROUND', (2, 0), (2, 1), VERDE_SUAVE),
        ('BACKGROUND', (4, 0), (4, 1), VERDE_SUAVE),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
    ])
    if insumo.observaciones:
        ts.add('SPAN', (1, 2), (5, 2))
    ficha.setStyle(ts)

    # Barra resumen de totales arriba de la tabla
    resumen = Table(
        [[
            Paragraph(
                f'<b>TOTAL ENTRADAS:</b> <font color="#15803d">+{total_entradas} {esc(insumo.unidad)}</font>',
                estilos['td_centro'],
            ),
            Paragraph(
                f'<b>TOTAL SALIDAS:</b> <font color="#b91c1c">-{total_salidas} {esc(insumo.unidad)}</font>',
                estilos['td_centro'],
            ),
            Paragraph(
                f'<b>SALDO ACTUAL:</b> <font color="#14532d">{insumo.cantidad_actual} {esc(insumo.unidad)}</font>',
                estilos['td_centro'],
            ),
        ]],
        colWidths=[ancho_total / 3.0] * 3,
    )
    resumen.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.6, VERDE_BORDE),
        ('INNERGRID', (0, 0), (-1, -1), 0.5, VERDE_BORDE),
        ('BACKGROUND', (0, 0), (-1, -1), VERDE_SUAVE),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))

    return [ficha, Spacer(1, 8), resumen, Spacer(1, 10)]


def construir_firmas(ancho_total, cargo_izq, cargo_der, estilos):
    empresa = current_app.config.get('EMPRESA_NOMBRE', 'CONDES CORPORACIÓN')
    col = ancho_total / 2.0
    tabla = Table(
        [[
            Paragraph(
                f'________________________________________<br/><b>{esc(cargo_izq)}</b><br/>{esc(empresa)}',
                estilos['firma'],
            ),
            Paragraph(
                f'________________________________________<br/><b>{esc(cargo_der)}</b><br/>{esc(empresa)}',
                estilos['firma'],
            ),
        ]],
        colWidths=[col, col],
    )
    tabla.setStyle(TableStyle([
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 18),
    ]))
    return KeepTogether([Spacer(1, 12), tabla])


def dibujar_pie_pagina(canvas_obj, doc):
    canvas_obj.saveState()
    canvas_obj.setFont('Helvetica', 7.5)
    canvas_obj.setFillColor(GRIS_TEXTO)
    empresa = current_app.config.get('EMPRESA_NOMBRE', 'CONDES CORPORACIÓN')
    canvas_obj.drawString(doc.leftMargin, 16, f'{empresa} — Sistema de Inventario y Kardex')
    canvas_obj.drawRightString(
        doc.pagesize[0] - doc.rightMargin,
        16,
        f'Página {doc.page}',
    )
    canvas_obj.restoreState()


def nombre_pdf(prefijo):
    """Devuelve (titulo, nombre_archivo) con fecha y hora actuales."""
    ahora = datetime.now()
    titulo = f"{prefijo} fecha {ahora.strftime('%d/%m/%Y')} hora {ahora.strftime('%H:%M')}"
    archivo = f"{prefijo} fecha {ahora.strftime('%d-%m-%Y')} hora {ahora.strftime('%H-%M')}.pdf"
    return titulo, archivo


def cabecera_pdf_inline(archivo):
    from urllib.parse import quote
    ascii_name = archivo.encode('ascii', 'ignore').decode()
    return f'inline; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(archivo)}'
EMPRESA_PDF_AUTOR = 'Condes Corporación'
