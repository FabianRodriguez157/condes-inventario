import io
from flask import Blueprint, make_response, render_template, request
from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, letter
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from models.insumo import Insumo, Movimiento
from routes.pdf_utils import (
    EMPRESA_PDF_AUTOR,
    cabecera_pdf_inline,
    nombre_pdf,
    GRIS_BORDE,
    VERDE_BORDE,
    VERDE_OSCURO,
    VERDE_SUAVE,
    construir_encabezado_pdf,
    construir_firmas,
    dibujar_pie_pagina,
    esc,
    obtener_estilos_pdf,
)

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

    buffer = io.BytesIO()
    estilos = obtener_estilos_pdf()
    margin = 28

    if tipo_reporte == 'kardex':
        page_size = landscape(letter)
        ancho_util = page_size[0] - (margin * 2)  # 736pt
        titulo_pdf, archivo_pdf = nombre_pdf('Kardex')
        doc = SimpleDocTemplate(
            buffer,
            title=titulo_pdf,
            author=EMPRESA_PDF_AUTOR,
            pagesize=page_size,
            rightMargin=margin,
            leftMargin=margin,
            topMargin=24,
            bottomMargin=30,
        )

        query = Movimiento.query.join(Insumo)
        filtros_meta = []
        if categoria and categoria != 'Todas':
            query = query.filter(Insumo.categoria == categoria)
            filtros_meta.append(f'<b>Categoría:</b> {esc(categoria)}')
        if ubicacion and ubicacion != 'Todas':
            query = query.filter(
                (Insumo.ubicacion.ilike(f'%{ubicacion}%'))
                | (Movimiento.obra_proyecto.ilike(f'%{ubicacion}%'))
            )
            filtros_meta.append(f'<b>Obra/Almacén:</b> {esc(ubicacion)}')

        movimientos = query.order_by(Movimiento.fecha.desc(), Movimiento.id.desc()).limit(500).all()
        filtros_meta.append(f'<b>Movimientos:</b> {len(movimientos)}')

        elements = construir_encabezado_pdf(
            ancho_total=ancho_util,
            titulo='REPORTE CONSOLIDADO DE KARDEX',
            subtitulo='Historial General de Movimientos de Almacén y Obra',
            detalle_meta=filtros_meta,
            estilos=estilos,
        )

        headers = ['FECHA', 'CÓDIGO', 'MATERIAL / EQUIPO', 'DOC.', 'OBRA / DESTINO', 'RESPONSABLE', 'TIPO', 'CANT.', 'SALDO']
        data = [[Paragraph(h, estilos['th']) for h in headers]]

        for mov in movimientos:
            color_tipo = '#15803d' if mov.tipo == 'ENTRADA' else '#b91c1c'
            signo = '+' if mov.tipo == 'ENTRADA' else '-'
            data.append([
                Paragraph(mov.fecha.strftime('%d/%m/%Y %H:%M'), estilos['td_centro']),
                Paragraph(f'<b>{esc(mov.insumo.codigo)}</b>', estilos['td_centro']),
                Paragraph(esc(mov.insumo.nombre), estilos['td_izq']),
                Paragraph(esc(mov.documento or '-'), estilos['td_centro']),
                Paragraph(esc(mov.obra_proyecto or '-'), estilos['td_izq']),
                Paragraph(esc(mov.responsable_texto or '-'), estilos['td_izq']),
                Paragraph(f'<font color="{color_tipo}"><b>{esc(mov.tipo)}</b></font>', estilos['td_centro']),
                Paragraph(
                    f'<font color="{color_tipo}"><b>{signo}{mov.cantidad}</b></font> {esc(mov.insumo.unidad)}',
                    estilos['td_der'],
                ),
                Paragraph(
                    f'<b>{mov.saldo_resultante if mov.saldo_resultante is not None else "-"}</b>',
                    estilos['td_der'],
                ),
            ])

        if len(data) == 1:
            data.append([
                Paragraph('-', estilos['td_centro']),
                Paragraph('-', estilos['td_centro']),
                Paragraph('Sin movimientos con los filtros aplicados', estilos['td_izq']),
                Paragraph('-', estilos['td_centro']),
                Paragraph('-', estilos['td_izq']),
                Paragraph('-', estilos['td_izq']),
                Paragraph('-', estilos['td_centro']),
                Paragraph('-', estilos['td_der']),
                Paragraph('-', estilos['td_der']),
            ])

        col_widths = [80, 62, 162, 64, 120, 90, 52, 56, 50]  # Suma = 736pt
        table = Table(data, colWidths=col_widths, repeatRows=1)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), VERDE_OSCURO),
            ('GRID', (0, 0), (-1, -1), 0.5, GRIS_BORDE),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, VERDE_SUAVE]),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ]))
        elements.append(table)
        elements.append(
            construir_firmas(ancho_util, 'Jefatura de Almacén', 'V°B° Gerencia / Logística', estilos)
        )

        doc.build(elements, onFirstPage=dibujar_pie_pagina, onLaterPages=dibujar_pie_pagina)
        buffer.seek(0)
        response = make_response(buffer.getvalue())
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = cabecera_pdf_inline(archivo_pdf)
        return response

    # --- REPORTE DE EXISTENCIAS DE INVENTARIO ---
    query = Insumo.query
    filtros_meta = []

    if categoria and categoria != 'Todas':
        query = query.filter_by(categoria=categoria)
        filtros_meta.append(f'<b>Categoría:</b> {esc(categoria)}')

    if ubicacion and ubicacion != 'Todas':
        query = query.filter(Insumo.ubicacion.ilike(f'%{ubicacion}%'))
        filtros_meta.append(f'<b>Obra/Almacén:</b> {esc(ubicacion)}')

    if estado and estado != 'Todos':
        query = query.filter_by(estado=estado)
        filtros_meta.append(f'<b>Estado:</b> {esc(estado)}')

    if solo_criticos:
        query = query.filter(Insumo.cantidad_actual <= Insumo.stock_minimo)
        filtros_meta.append('<b>Filtro:</b> Solo Stock Crítico')

    insumos = query.order_by(Insumo.categoria.asc(), Insumo.nombre.asc()).all()
    filtros_meta.append(f'<b>Total Ítems:</b> {len(insumos)}')

    page_size = letter
    ancho_util = page_size[0] - (margin * 2)  # 556pt
    titulo_pdf, archivo_pdf = nombre_pdf('Inventario')
    doc = SimpleDocTemplate(
        buffer,
        title=titulo_pdf,
        author=EMPRESA_PDF_AUTOR,
        pagesize=page_size,
        rightMargin=margin,
        leftMargin=margin,
        topMargin=24,
        bottomMargin=30,
    )

    elements = construir_encabezado_pdf(
        ancho_total=ancho_util,
        titulo='REPORTE GENERAL DE EXISTENCIAS',
        subtitulo='Inventario de Materiales, Herramientas y Equipos',
        detalle_meta=filtros_meta,
        estilos=estilos,
    )

    headers = ['CÓDIGO', 'MATERIAL / EQUIPO', 'CATEGORÍA', 'ALMACÉN / OBRA', 'STOCK (MÍN.)', 'ESTADO']
    data = [[Paragraph(h, estilos['th']) for h in headers]]
    total_unidades = 0
    valor_total = 0.0

    colores_estado = {
        'Operativo': '#15803d',
        'Regular': '#b45309',
        'En Mantenimiento': '#0369a1',
        'Dañado': '#b91c1c',
    }

    for item in insumos:
        total_unidades += item.cantidad_actual or 0
        valor_total += item.valor_total
        color_est = colores_estado.get(item.estado, '#334155')
        color_stock = '#b91c1c' if item.stock_bajo else '#14532d'
        stock_html = (
            f'<font color="{color_stock}"><b>{item.cantidad_actual}</b></font> '
            f'{esc(item.unidad)}<br/><font size="7" color="#64748b">Mín: {item.stock_minimo}</font>'
        )
        data.append([
            Paragraph(f'<b>{esc(item.codigo)}</b>', estilos['td_centro']),
            Paragraph(esc(item.nombre), estilos['td_izq']),
            Paragraph(esc(item.categoria), estilos['td_izq']),
            Paragraph(esc(item.ubicacion or 'Almacén Central'), estilos['td_izq']),
            Paragraph(stock_html, estilos['td_centro']),
            Paragraph(f'<font color="{color_est}"><b>{esc(item.estado)}</b></font>', estilos['td_centro']),
        ])

    if len(data) == 1:
        data.append([
            Paragraph('-', estilos['td_centro']),
            Paragraph('Sin registros con los filtros indicados', estilos['td_izq']),
            Paragraph('-', estilos['td_izq']),
            Paragraph('-', estilos['td_izq']),
            Paragraph('-', estilos['td_centro']),
            Paragraph('-', estilos['td_centro']),
        ])

    col_widths = [58, 152, 102, 98, 76, 70]  # Suma = 556pt
    table = Table(data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), VERDE_OSCURO),
        ('GRID', (0, 0), (-1, -1), 0.5, GRIS_BORDE),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, VERDE_SUAVE]),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
    ]))
    elements.append(table)
    elements.append(Spacer(1, 10))

    resumen_celdas = [
        Paragraph(f'<b>ÍTEMS LISTADOS:</b> {len(insumos)}', estilos['td_centro']),
        Paragraph(f'<b>TOTAL UNIDADES:</b> {total_unidades}', estilos['td_centro']),
    ]
    if valor_total > 0:
        resumen_celdas.append(
            Paragraph(f'<b>VALORIZACIÓN REF.:</b> S/ {valor_total:,.2f}', estilos['td_centro'])
        )
    resumen = Table([resumen_celdas], colWidths=[ancho_util / len(resumen_celdas)] * len(resumen_celdas))
    resumen.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.6, VERDE_BORDE),
        ('INNERGRID', (0, 0), (-1, -1), 0.5, VERDE_BORDE),
        ('BACKGROUND', (0, 0), (-1, -1), VERDE_SUAVE),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))
    elements.append(resumen)
    elements.append(
        construir_firmas(ancho_util, 'Responsable de Almacén', 'V°B° Jefatura de Obra / Logística', estilos)
    )

    doc.build(elements, onFirstPage=dibujar_pie_pagina, onLaterPages=dibujar_pie_pagina)
    buffer.seek(0)

    response = make_response(buffer.getvalue())
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = cabecera_pdf_inline(archivo_pdf)
    return response
