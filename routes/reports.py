import io
import os
from datetime import datetime
from flask import Blueprint, current_app, make_response, render_template, request
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from models.insumo import Insumo, Movimiento

reports_bp = Blueprint('reports', __name__)


@reports_bp.route('/reportes')
def panel_reportes():
    insumos = Insumo.query.order_by(Insumo.nombre.asc()).all()
    return render_template('reportes.html', insumos=insumos)


@reports_bp.route('/descargar_pdf', methods=['POST'])
def generar_pdf():
    tipo_reporte = request.form.get('tipo_reporte', 'inventario')
    categoria = request.form.get('categoria')
    ubicacion = (request.form.get('ubicacion') or '').strip()
    estado = request.form.get('estado')
    solo_criticos = request.form.get('solo_criticos') == '1'

    empresa = current_app.config.get('EMPRESA_NOMBRE', 'CONDES CORPORACIÓN')
    fecha_impresion = datetime.now().strftime('%d/%m/%Y %H:%M')

    buffer = io.BytesIO()
    styles = getSampleStyleSheet()

    estilo_titulo = ParagraphStyle(
        name='TituloCondes',
        parent=styles['Heading1'],
        fontSize=17,
        textColor=colors.HexColor('#14532d'),
        alignment=TA_CENTER,
        spaceAfter=4,
    )
    estilo_sub = ParagraphStyle(
        name='SubCondes',
        parent=styles['Heading3'],
        fontSize=11,
        textColor=colors.HexColor('#166534'),
        alignment=TA_CENTER,
        spaceAfter=10,
    )

    logo_path = os.path.join(current_app.root_path, 'static', 'img', 'logo_condes_verde.png')

    def _build_header(subtitulo):
        cabecera = []
        if os.path.exists(logo_path):
            logo_img = Image(logo_path, width=66, height=76)
            logo_img.hAlign = 'CENTER'
            cabecera.append(logo_img)
            cabecera.append(Spacer(1, 8))
        cabecera.append(Paragraph(f'{empresa} — CONSTRUCTORA', estilo_titulo))
        cabecera.append(Paragraph(subtitulo, estilo_sub))
        return cabecera

    if tipo_reporte == 'kardex':
        doc = SimpleDocTemplate(
            buffer,
            pagesize=landscape(letter),
            rightMargin=28,
            leftMargin=28,
            topMargin=28,
            bottomMargin=28,
        )
        elements = _build_header('REPORTE CONSOLIDADO DE MOVIMIENTOS (KARDEX GENERAL)') + [
            Paragraph(f'Fecha de emisión: {fecha_impresion}', styles['Normal']),
            Spacer(1, 14),
        ]

        query = Movimiento.query.join(Insumo)
        if categoria and categoria != 'Todas':
            query = query.filter(Insumo.categoria == categoria)
        if ubicacion:
            query = query.filter(
                (Insumo.ubicacion.ilike(f'%{ubicacion}%'))
                | (Movimiento.obra_proyecto.ilike(f'%{ubicacion}%'))
            )
        movimientos = query.order_by(Movimiento.fecha.desc(), Movimiento.id.desc()).limit(300).all()

        data = [['FECHA', 'CÓDIGO', 'MATERIAL / EQUIPO', 'DOC / GUÍA', 'OBRA / DESTINO', 'TIPO', 'CANT.', 'SALDO']]
        for mov in movimientos:
            data.append([
                mov.fecha.strftime('%d/%m/%Y %H:%M'),
                mov.insumo.codigo,
                mov.insumo.nombre[:24] + ('...' if len(mov.insumo.nombre) > 24 else ''),
                (mov.documento or '-')[:12],
                (mov.obra_proyecto or '-')[:18],
                mov.tipo,
                f'{mov.cantidad} {mov.insumo.unidad}',
                str(mov.saldo_resultante if mov.saldo_resultante is not None else '-'),
            ])

        if len(data) == 1:
            data.append(['-', '-', 'Sin movimientos con los filtros aplicados', '-', '-', '-', '-', '-'])

        table = Table(data, colWidths=[80, 60, 145, 70, 110, 55, 65, 50])
        style = TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#14532d')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('ALIGN', (2, 1), (2, -1), 'LEFT'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f0fdf4')]),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
        ])
        for i, row in enumerate(data[1:], start=1):
            if row[5] == 'ENTRADA':
                style.add('TEXTCOLOR', (5, i), (5, i), colors.HexColor('#15803d'))
                style.add('FONTNAME', (5, i), (5, i), 'Helvetica-Bold')
            elif row[5] == 'SALIDA':
                style.add('TEXTCOLOR', (5, i), (5, i), colors.HexColor('#b91c1c'))
                style.add('FONTNAME', (5, i), (5, i), 'Helvetica-Bold')

        table.setStyle(style)
        elements.append(table)
        elements.append(Spacer(1, 16))
        elements.append(Paragraph(f'Total de movimientos listados: {len(movimientos)}', styles['Normal']))
        elements.append(Spacer(1, 30))
        elements.append(Paragraph('_' * 40, styles['Normal']))
        elements.append(Paragraph(f'V°B° Jefatura de Almacén y Logística — {empresa}', styles['Normal']))

        doc.build(elements)
        buffer.seek(0)
        response = make_response(buffer.getvalue())
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = 'inline; filename=Kardex_General_Condes_Corporacion.pdf'
        return response

    # --- REPORTE DE EXISTENCIAS DE INVENTARIO ---
    query = Insumo.query
    filtros_texto = ['Reporte General de Existencias']

    if categoria and categoria != 'Todas':
        query = query.filter_by(categoria=categoria)
        filtros_texto.append(f'Categoría: {categoria}')

    if ubicacion:
        query = query.filter(Insumo.ubicacion.ilike(f'%{ubicacion}%'))
        filtros_texto.append(f'Almacén/Obra: {ubicacion}')

    if estado and estado != 'Todos':
        query = query.filter_by(estado=estado)
        filtros_texto.append(f'Estado: {estado}')

    if solo_criticos:
        query = query.filter(Insumo.cantidad_actual <= Insumo.stock_minimo)
        filtros_texto.append('Solo Stock Crítico')

    insumos = query.order_by(Insumo.categoria.asc(), Insumo.nombre.asc()).all()

    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=28,
        leftMargin=28,
        topMargin=28,
        bottomMargin=28,
    )
    elements = _build_header(' | '.join(filtros_texto)) + [
        Paragraph(f'Fecha de corte: {fecha_impresion}', styles['Normal']),
        Spacer(1, 16),
    ]

    data = [['CÓDIGO', 'MATERIAL / EQUIPO', 'CATEGORÍA', 'ALMACÉN / OBRA', 'STOCK (MÍN.)', 'ESTADO']]
    total_unidades = 0
    valor_total = 0.0

    for item in insumos:
        total_unidades += item.cantidad_actual or 0
        valor_total += item.valor_total
        nombre_corto = item.nombre[:24] + '...' if len(item.nombre) > 24 else item.nombre
        stock_fmt = f'{item.cantidad_actual} {item.unidad} ({item.stock_minimo})'
        data.append([
            item.codigo,
            nombre_corto,
            item.categoria[:18],
            (item.ubicacion or 'Almacén Central')[:16],
            stock_fmt,
            item.estado,
        ])

    if len(data) == 1:
        data.append(['-', 'Sin registros con los filtros indicados', '-', '-', '-', '-'])

    table = Table(data, colWidths=[60, 145, 95, 95, 85, 75])
    style = TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#14532d')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('ALIGN', (1, 1), (1, -1), 'LEFT'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
        ('TOPPADDING', (0, 0), (-1, 0), 10),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f0fdf4')]),
    ])

    for i, row in enumerate(data[1:], start=1):
        estado_actual = row[5]
        if estado_actual == 'Dañado':
            style.add('TEXTCOLOR', (5, i), (5, i), colors.red)
            style.add('FONTNAME', (5, i), (5, i), 'Helvetica-Bold')
        elif estado_actual == 'En Mantenimiento':
            style.add('TEXTCOLOR', (5, i), (5, i), colors.orange)
        elif estado_actual == 'Operativo':
            style.add('TEXTCOLOR', (5, i), (5, i), colors.HexColor('#15803d'))
        elif estado_actual == 'Regular':
            style.add('TEXTCOLOR', (5, i), (5, i), colors.darkgoldenrod)

    table.setStyle(style)
    elements.append(table)

    elements.append(Spacer(1, 18))
    resumen = f'Total ítems: {len(insumos)} &nbsp;&nbsp;|&nbsp;&nbsp; Total unidades en stock: {total_unidades}'
    if valor_total > 0:
        resumen += f' &nbsp;&nbsp;|&nbsp;&nbsp; Valorización estimada: S/ {valor_total:,.2f}'
    elements.append(Paragraph(resumen, styles['Normal']))
    elements.append(Spacer(1, 36))
    elements.append(Paragraph('_' * 40, styles['Normal']))
    elements.append(Paragraph(f'V°B° Responsable de Almacén — {empresa}', styles['Normal']))

    doc.build(elements)

    buffer.seek(0)
    response = make_response(buffer.getvalue())
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = 'inline; filename=Reporte_Condes_Corporacion.pdf'
    return response
