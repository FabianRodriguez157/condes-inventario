import io
import os
from flask import Blueprint, current_app, flash, make_response, redirect, render_template, request, url_for
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import letter, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError

from models.insumo import (
    Insumo,
    Movimiento,
    db,
    mapa_codigos_categorias,
    siguiente_codigo_insumo,
    siguiente_codigo_movimiento,
)

inventory_bp = Blueprint('inventory', __name__)


def _parse_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


@inventory_bp.route('/inventario')
def lista():
    q = (request.args.get('q') or '').strip()
    categoria = (request.args.get('categoria') or '').strip()
    estado = (request.args.get('estado') or '').strip()
    solo_bajos = request.args.get('stock_bajo') == '1'

    query = Insumo.query
    if q:
        patron = f'%{q}%'
        query = query.filter(
            or_(
                Insumo.nombre.ilike(patron),
                Insumo.codigo.ilike(patron),
                Insumo.ubicacion.ilike(patron),
            )
        )
    if categoria and categoria != 'Todas':
        query = query.filter_by(categoria=categoria)
    if estado and estado != 'Todos':
        query = query.filter_by(estado=estado)
    if solo_bajos:
        query = query.filter(Insumo.cantidad_actual <= Insumo.stock_minimo)

    insumos = query.order_by(Insumo.id.desc()).all()
    return render_template(
        'inventario.html',
        insumos=insumos,
        siguiente_ingreso=siguiente_codigo_movimiento('ENTRADA'),
        siguiente_salida=siguiente_codigo_movimiento('SALIDA'),
        filtros={
            'q': q,
            'categoria': categoria,
            'estado': estado,
            'stock_bajo': solo_bajos,
        },
    )


@inventory_bp.route('/agregar', methods=['GET', 'POST'])
def agregar():
    if request.method == 'POST':
        try:
            categoria = request.form['categoria']
            cantidad_inicial = max(0, _parse_int(request.form.get('cantidad_inicial'), 0))
            stock_minimo = max(0, _parse_int(request.form.get('stock_minimo'), 10))
            precio_unitario = max(0.0, _parse_float(request.form.get('precio_unitario'), 0.0))
            codigo_generado = siguiente_codigo_insumo(categoria)

            nuevo = Insumo(
                nombre=request.form['nombre'].strip(),
                codigo=codigo_generado,
                categoria=categoria,
                unidad=request.form['unidad'].strip(),
                ubicacion=(request.form.get('ubicacion') or '').strip(),
                observaciones=(request.form.get('observaciones') or '').strip(),
                estado=request.form['estado'],
                cantidad_actual=cantidad_inicial,
                stock_minimo=stock_minimo,
                precio_unitario=precio_unitario,
            )
            db.session.add(nuevo)
            db.session.flush()

            if cantidad_inicial > 0:
                mov_inicial = Movimiento(
                    insumo_id=nuevo.id,
                    tipo='ENTRADA',
                    cantidad=cantidad_inicial,
                    saldo_anterior=0,
                    saldo_resultante=cantidad_inicial,
                    motivo='Stock inicial de apertura',
                    obra_proyecto=nuevo.ubicacion or 'Almacén Central',
                    responsable='Almacén',
                    documento=siguiente_codigo_movimiento('ENTRADA'),
                )
                db.session.add(mov_inicial)

            db.session.commit()
            flash(f'Ítem registrado con código {codigo_generado} en el inventario de Condes Corporación.', 'success')
            return redirect(url_for('inventory.lista'))
        except IntegrityError:
            db.session.rollback()
            flash('No se pudo generar un código único. Intenta nuevamente.', 'danger')
        except Exception as exc:
            db.session.rollback()
            flash(f'Error al registrar el ítem: {exc}', 'danger')

    return render_template(
        'agregar.html',
        accion='Agregar',
        insumo=None,
        codigos_categoria=mapa_codigos_categorias(),
    )


@inventory_bp.route('/editar/<int:id>', methods=['GET', 'POST'])
def editar(id):
    insumo = Insumo.query.get_or_404(id)

    if request.method == 'POST':
        try:
            insumo.nombre = request.form['nombre'].strip()
            insumo.categoria = request.form['categoria']
            insumo.unidad = request.form['unidad'].strip()
            insumo.ubicacion = (request.form.get('ubicacion') or '').strip()
            insumo.observaciones = (request.form.get('observaciones') or '').strip()
            insumo.estado = request.form['estado']
            insumo.stock_minimo = max(0, _parse_int(request.form.get('stock_minimo'), insumo.stock_minimo or 10))
            insumo.precio_unitario = max(0.0, _parse_float(request.form.get('precio_unitario'), insumo.precio_unitario or 0.0))

            db.session.commit()
            flash('Datos del ítem actualizados correctamente.', 'info')
            return redirect(url_for('inventory.lista'))
        except Exception as exc:
            db.session.rollback()
            flash(f'Error al actualizar: {exc}', 'danger')

    return render_template('agregar.html', accion='Editar', insumo=insumo, codigos_categoria={})


@inventory_bp.route('/movimiento', methods=['POST'])
def movimiento():
    insumo_id = request.form.get('insumo_id')
    tipo = (request.form.get('tipo') or '').upper()
    cantidad = _parse_int(request.form.get('cantidad'), 0)
    motivo = (request.form.get('motivo') or '').strip()
    obra_proyecto = (request.form.get('obra_proyecto') or '').strip()
    responsable = (request.form.get('responsable') or '').strip()
    next_url = request.form.get('next') or url_for('inventory.lista')

    insumo = Insumo.query.get_or_404(insumo_id)

    if tipo not in ('ENTRADA', 'SALIDA') or cantidad <= 0:
        flash('Tipo de movimiento o cantidad inválida.', 'danger')
        return redirect(next_url)

    saldo_anterior = insumo.cantidad_actual or 0

    if tipo == 'SALIDA':
        if saldo_anterior < cantidad:
            flash(f'Stock insuficiente para {insumo.nombre}. Disponible: {saldo_anterior} {insumo.unidad}.', 'danger')
            return redirect(next_url)
        saldo_resultante = saldo_anterior - cantidad
    else:
        saldo_resultante = saldo_anterior + cantidad

    insumo.cantidad_actual = saldo_resultante
    documento_generado = siguiente_codigo_movimiento(tipo)

    nuevo_mov = Movimiento(
        insumo_id=insumo.id,
        tipo=tipo,
        cantidad=cantidad,
        saldo_anterior=saldo_anterior,
        saldo_resultante=saldo_resultante,
        motivo=motivo or ('Ingreso a almacén' if tipo == 'ENTRADA' else 'Despacho a obra'),
        obra_proyecto=obra_proyecto or insumo.ubicacion or 'Almacén Central',
        responsable=responsable or 'No especificado',
        documento=documento_generado,
    )
    db.session.add(nuevo_mov)
    db.session.commit()

    flash(
        f'Kardex actualizado ({documento_generado}): {tipo} de {cantidad} {insumo.unidad} en "{insumo.nombre}". Saldo actual: {saldo_resultante}.',
        'success',
    )
    return redirect(next_url)


@inventory_bp.route('/kardex')
def kardex_general():
    tipo = (request.args.get('tipo') or '').strip().upper()
    insumo_id = _parse_int(request.args.get('insumo_id'), 0)
    q = (request.args.get('q') or '').strip()

    query = Movimiento.query.join(Insumo)
    if tipo in ('ENTRADA', 'SALIDA'):
        query = query.filter(Movimiento.tipo == tipo)
    if insumo_id > 0:
        query = query.filter(Movimiento.insumo_id == insumo_id)
    if q:
        patron = f'%{q}%'
        query = query.filter(
            or_(
                Insumo.nombre.ilike(patron),
                Insumo.codigo.ilike(patron),
                Movimiento.motivo.ilike(patron),
                Movimiento.obra_proyecto.ilike(patron),
                Movimiento.responsable.ilike(patron),
                Movimiento.documento.ilike(patron),
            )
        )

    movimientos = query.order_by(Movimiento.fecha.desc(), Movimiento.id.desc()).limit(200).all()
    insumos = Insumo.query.order_by(Insumo.nombre.asc()).all()

    return render_template(
        'kardex_general.html',
        movimientos=movimientos,
        insumos=insumos,
        filtros={'tipo': tipo, 'insumo_id': insumo_id, 'q': q},
    )


@inventory_bp.route('/kardex/<int:id>')
def ver_kardex(id):
    insumo = Insumo.query.get_or_404(id)
    movimientos = (
        Movimiento.query
        .filter_by(insumo_id=id)
        .order_by(Movimiento.fecha.desc(), Movimiento.id.desc())
        .all()
    )
    total_entradas = sum(m.cantidad for m in movimientos if m.tipo == 'ENTRADA')
    total_salidas = sum(m.cantidad for m in movimientos if m.tipo == 'SALIDA')
    return render_template(
        'kardex.html',
        insumo=insumo,
        movimientos=movimientos,
        total_entradas=total_entradas,
        total_salidas=total_salidas,
        siguiente_ingreso=siguiente_codigo_movimiento('ENTRADA'),
        siguiente_salida=siguiente_codigo_movimiento('SALIDA'),
    )


@inventory_bp.route('/kardex/<int:id>/pdf')
def descargar_kardex_pdf(id):
    insumo = Insumo.query.get_or_404(id)
    movimientos = (
        Movimiento.query
        .filter_by(insumo_id=id)
        .order_by(Movimiento.fecha.asc(), Movimiento.id.asc())
        .all()
    )

    empresa = current_app.config.get('EMPRESA_NOMBRE', 'CONDES CORPORACIÓN')
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(letter),
        rightMargin=30,
        leftMargin=30,
        topMargin=30,
        bottomMargin=30,
    )
    elements = []
    styles = getSampleStyleSheet()

    estilo_titulo = ParagraphStyle(
        name='TituloCondes',
        parent=styles['Title'],
        fontSize=16,
        textColor=colors.HexColor('#14532d'),
        alignment=TA_CENTER,
        spaceAfter=4,
    )
    estilo_sub = ParagraphStyle(
        name='SubCondes',
        parent=styles['Heading2'],
        fontSize=11,
        textColor=colors.HexColor('#166534'),
        alignment=TA_CENTER,
        spaceAfter=14,
    )

    logo_path = os.path.join(current_app.root_path, 'static', 'img', 'logo_condes_verde.png')
    if os.path.exists(logo_path):
        logo_img = Image(logo_path, width=66, height=76)
        logo_img.hAlign = 'CENTER'
        elements.append(logo_img)
        elements.append(Spacer(1, 8))

    elements.append(Paragraph(f'{empresa} — CONSTRUCTORA', estilo_titulo))
    elements.append(Paragraph(f'TARJETA KARDEX DE ALMACÉN Y OBRA ({insumo.estado.upper()})', estilo_sub))

    info_texto = (
        f'<b>CÓDIGO:</b> {insumo.codigo} &nbsp;&nbsp;|&nbsp;&nbsp; '
        f'<b>MATERIAL / EQUIPO:</b> {insumo.nombre} &nbsp;&nbsp;|&nbsp;&nbsp; '
        f'<b>CATEGORÍA:</b> {insumo.categoria}<br/>'
        f'<b>UBICACIÓN / ALMACÉN:</b> {insumo.ubicacion or "Almacén Central"} &nbsp;&nbsp;|&nbsp;&nbsp; '
        f'<b>STOCK ACTUAL:</b> {insumo.cantidad_actual} {insumo.unidad} &nbsp;&nbsp;|&nbsp;&nbsp; '
        f'<b>STOCK MÍNIMO:</b> {insumo.stock_minimo} {insumo.unidad}'
    )
    elements.append(Paragraph(info_texto, styles['Normal']))
    elements.append(Spacer(1, 14))

    data = [['FECHA', 'DOC / GUÍA', 'OBRA / PROYECTO', 'RESPONSABLE', 'MOTIVO', 'ENTRADA', 'SALIDA', 'SALDO']]
    for mov in movimientos:
        entrada_txt = str(mov.cantidad) if mov.tipo == 'ENTRADA' else '-'
        salida_txt = str(mov.cantidad) if mov.tipo == 'SALIDA' else '-'
        saldo_txt = str(mov.saldo_resultante) if mov.saldo_resultante is not None else '-'
        data.append([
            mov.fecha.strftime('%d/%m/%Y %H:%M'),
            (mov.documento or '-')[:14],
            (mov.obra_proyecto or '-')[:20],
            (mov.responsable or '-')[:16],
            (mov.motivo or '-')[:28],
            entrada_txt,
            salida_txt,
            saldo_txt,
        ])

    if len(data) == 1:
        data.append(['-', '-', '-', '-', 'Sin movimientos registrados', '-', '-', str(insumo.cantidad_actual)])

    table = Table(data, colWidths=[85, 65, 110, 85, 155, 55, 55, 55])
    ts = TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#14532d')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 8),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('ALIGN', (4, 1), (4, -1), 'LEFT'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f0fdf4')]),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
        ('TOPPADDING', (0, 0), (-1, 0), 8),
    ])
    table.setStyle(ts)
    elements.append(table)

    elements.append(Spacer(1, 28))
    elements.append(Paragraph('_' * 38 + '&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;' + '_' * 38, styles['Normal']))
    elements.append(Paragraph('Responsable de Almacén — Condes Corporación &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; V°B° Residente / Logística', styles['Normal']))

    doc.build(elements)
    buffer.seek(0)

    response = make_response(buffer.getvalue())
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = f'inline; filename=Kardex_Condes_{insumo.codigo}.pdf'
    return response


@inventory_bp.route('/eliminar/<int:id>', methods=['POST', 'GET'])
def eliminar(id):
    insumo = Insumo.query.get_or_404(id)
    nombre = insumo.nombre
    db.session.delete(insumo)
    db.session.commit()
    flash(f'Ítem "{nombre}" eliminado junto con su historial de kardex.', 'warning')
    return redirect(url_for('inventory.lista'))
