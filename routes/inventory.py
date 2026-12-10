import difflib
from datetime import datetime
import io
import os
import unicodedata
from flask import Blueprint, abort, flash, g, jsonify, make_response, redirect, render_template, request, send_file, url_for
from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, letter
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError

from models.usuario import ROLES_CATALOGO, ROLES_ELIMINAR, ROLES_SELECTOR, Usuario
from routes.auth import solo_roles
from routes.comprobantes import MIMETYPES, guardar_comprobante, numero_valido, ruta_comprobante
from routes.compresion import comprimir_comprobantes, estado_almacenamiento, formato_peso
from routes.vale_salida import codigo_verificacion, generar_vale_pdf
from routes.filtros import filtrar_insumos, filtrar_movimientos, hay_filtros
from routes.solicitudes import _query_visibles as _query_solicitudes, marcar_atendida
from models.solicitud import Solicitud
from routes.pdf_utils import (
    EMPRESA_PDF_AUTOR,
    cabecera_pdf_inline,
    nombre_pdf,
    GRIS_BORDE,
    VERDE_OSCURO,
    VERDE_SUAVE,
    construir_encabezado_pdf,
    construir_ficha_insumo,
    construir_firmas,
    dibujar_pie_pagina,
    esc,
    obtener_estilos_pdf,
)

from models.insumo import (
    Catalogo,
    Existencia,
    Insumo,
    Movimiento,
    db,
    CATEGORIAS_EQUIPO,
    MARCA_GENERICA,
    estados_para_categoria,
    tipo_de_categoria,
    mapa_codigos_categorias,
    obtener_datos_catalogos,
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


IGV = 0.18


def _insumo_activo_o_404(id):
    """Ítem del inventario; los eliminados ya no se pueden abrir ni mover."""
    insumo = Insumo.activos().filter(Insumo.id == _parse_int(id, 0)).first()
    if insumo is None:
        abort(404)
    return insumo


def _resolver_desplegable(form, campo, fallback=''):
    valor = (form.get(campo) or '').strip()
    if valor == '__OTRO__':
        valor = (form.get(f'{campo}_otro') or '').strip()
    return valor or fallback


def _normalizar(texto):
    sin_tildes = unicodedata.normalize('NFKD', texto or '').encode('ascii', 'ignore').decode()
    return ' '.join(sin_tildes.lower().split())


def _valores_columna(columna):
    return [v for (v,) in db.session.query(columna).distinct() if v]


def _valores_catalogo(*tipos):
    return [c.valor for c in Catalogo.query.filter(Catalogo.tipo.in_(tipos))]


FUENTES_SIMILARES = {
    'material': lambda: _valores_columna(Insumo.nombre) + _valores_catalogo('material'),
    'ubicacion': lambda: (
        _valores_columna(Existencia.ubicacion)
        + _valores_columna(Movimiento.obra_proyecto)
        + _valores_catalogo('ubicacion')
    ),
    'unidad': lambda: _valores_columna(Insumo.unidad) + _valores_catalogo('unidad'),
    'responsable': lambda: _valores_columna(Movimiento.responsable) + _valores_catalogo('responsable'),
    'responsable_nombre': lambda: _valores_columna(Movimiento.responsable_nombre),
    'marca': lambda: _valores_columna(Insumo.marca) + _valores_catalogo('marca'),
    'motivo_entrada': lambda: _valores_catalogo('motivo_entrada'),
    'motivo_salida': lambda: _valores_catalogo('motivo_salida'),
}


def buscar_similares(texto, candidatos, limite=3):
    """Valores existentes que probablemente sean lo mismo escrito de otra forma."""
    buscado = _normalizar(texto)
    if len(buscado) < 3:
        return []

    puntuados = {}
    for original in set(candidatos):
        if original.strip() == texto.strip():
            return []  # ya escribió exactamente un valor existente
        norm = _normalizar(original)
        if norm == buscado:
            puntaje = 1.0
        else:
            puntaje = difflib.SequenceMatcher(None, buscado, norm).ratio()
            if len(buscado) >= 4 and (buscado in norm or norm in buscado):
                puntaje = max(puntaje, 0.8)
        if puntaje >= 0.75:
            puntuados[original] = max(puntaje, puntuados.get(original, 0))

    return [v for v, _ in sorted(puntuados.items(), key=lambda x: (-x[1], x[0]))[:limite]]


@inventory_bp.route('/api/similares')
def similares():
    fuente = FUENTES_SIMILARES.get(request.args.get('campo', ''))
    texto = (request.args.get('q') or '')[:120]
    if fuente is None:
        return jsonify([]), 400
    return jsonify(buscar_similares(texto, fuente()))


@inventory_bp.route('/inventario')
def lista():
    q = (request.args.get('q') or '').strip()
    categoria = (request.args.get('categoria') or '').strip()
    ubicacion = (request.args.get('ubicacion') or '').strip()
    estado = (request.args.get('estado') or '').strip()
    solo_bajos = request.args.get('stock_bajo') == '1'
    vista = 'detallada' if request.args.get('vista') == 'detallada' else 'resumen'
    tipo = request.args.get('tipo')
    if tipo not in ('materiales', 'equipos'):
        # Enlaces sin pestaña (dashboard): deducirla de la categoría o del código buscado
        exacto = Insumo.activos().filter_by(codigo=q).first() if q else None
        if categoria and categoria != 'Todas':
            tipo = tipo_de_categoria(categoria)
        elif exacto:
            tipo = exacto.tipo
        else:
            tipo = 'materiales'

    args = request.args.to_dict()
    args['tipo'] = tipo
    query, filtros_aplicados, _meta = filtrar_insumos(args)
    insumos = query.order_by(Insumo.id.desc()).all()
    return render_template(
        'inventario.html',
        insumos=insumos,
        vista=vista,
        hay_filtros=hay_filtros({k: v for k, v in filtros_aplicados.items() if k != 'tipo'}),
        existencias_info=datos_existencias(insumos),
        siguiente_ingreso=siguiente_codigo_movimiento('ENTRADA'),
        siguiente_salida=siguiente_codigo_movimiento('SALIDA'),
        tipo=tipo,
        filtros={
            'tipo': tipo,
            'vista': vista,
            'q': q,
            'categoria': categoria,
            'ubicacion': ubicacion,
            'estado': estado,
            'stock_bajo': solo_bajos,
        },
    )


@inventory_bp.route('/agregar', methods=['GET', 'POST'])
def agregar():
    if request.method == 'POST':
        try:
            categoria = request.form['categoria']
            nombre = _resolver_desplegable(request.form, 'nombre')
            es_equipo = tipo_de_categoria(categoria) == 'equipos'
            unidad = 'Und' if es_equipo else _resolver_desplegable(request.form, 'unidad', 'Und')
            marca = _resolver_desplegable(request.form, 'marca', MARCA_GENERICA)
            estado = request.form.get('estado')
            if estado not in estados_para_categoria(categoria):
                flash(f'El estado "{estado}" no aplica a la categoría {categoria}.', 'danger')
                return redirect(url_for('inventory.agregar'))

            if not nombre:
                flash('Debes seleccionar o especificar un material/equipo.', 'danger')
                return redirect(url_for('inventory.agregar'))

            stock_minimo = 0 if es_equipo else min(99999, max(0, _parse_int(request.form.get('stock_minimo'), 10)))
            codigo_generado = siguiente_codigo_insumo(categoria)

            nuevo = Insumo(
                nombre=nombre,
                codigo=codigo_generado,
                categoria=categoria,
                unidad=unidad,
                ubicacion=None,
                observaciones=(request.form.get('observaciones') or '').strip(),
                estado=estado,
                marca=marca,
                cantidad_actual=0,
                stock_minimo=stock_minimo,
                precio_unitario=0.0,
            )
            db.session.add(nuevo)

            db.session.commit()
            flash(f'Ítem registrado con código {codigo_generado}. Carga su stock con un Ingreso adjuntando el comprobante.', 'success')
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
    insumo = _insumo_activo_o_404(id)

    if request.method == 'POST':
        try:
            nombre = _resolver_desplegable(request.form, 'nombre', insumo.nombre)
            insumo.nombre = nombre
            insumo.categoria = request.form['categoria']
            es_equipo = insumo.es_equipo
            insumo.unidad = 'Und' if es_equipo else _resolver_desplegable(request.form, 'unidad', insumo.unidad)
            insumo.observaciones = (request.form.get('observaciones') or '').strip()
            if request.form.get('estado') not in estados_para_categoria(insumo.categoria):
                flash(f'El estado "{request.form.get("estado")}" no aplica a la categoría {insumo.categoria}.', 'danger')
                return redirect(url_for('inventory.editar', id=insumo.id))
            insumo.estado = request.form['estado']
            insumo.marca = _resolver_desplegable(request.form, 'marca', insumo.marca or MARCA_GENERICA)
            insumo.stock_minimo = 0 if es_equipo else min(99999, max(0, _parse_int(request.form.get('stock_minimo'), insumo.stock_minimo or 10)))

            db.session.commit()
            flash('Datos del ítem actualizados correctamente.', 'info')
            return redirect(url_for('inventory.lista'))
        except Exception as exc:
            db.session.rollback()
            flash(f'Error al actualizar: {exc}', 'danger')

    return render_template('agregar.html', accion='Editar', insumo=insumo, codigos_categoria={})


def _form_movimiento():
    """Copia del formulario; al almacenero se le fija su obra asignada y su nombre como responsable."""
    form = request.form.copy()
    usuario = g.usuario
    if usuario.es_almacenero:
        if not usuario.ubicacion_asignada:
            return form, 'Tu usuario aún no tiene una obra/almacén asignado. Pide al Jefe de Inventario que te asigne uno.'
        form['obra_proyecto'] = usuario.ubicacion_asignada
        form['responsable'] = 'Almacenero'
        form['responsable_nombre'] = usuario.nombre_completo
        form.pop('obra_proyecto_otro', None)
        form.pop('responsable_otro', None)
    if (form.get('tipo') or '').upper() == 'SALIDA' and form.get('solicitud_id'):
        # Salida que atiende una solicitud: cantidad, obra, motivo y receptor salen de la solicitud
        s = (_query_solicitudes(usuario)
             .filter(Solicitud.id == _parse_int(form.get('solicitud_id'), 0), Solicitud.estado == 'aceptada',
                     Solicitud.insumo_id == _parse_int(form.get('insumo_id'), 0))
             .first())
        if s is None:
            return form, 'La solicitud elegida ya no está disponible para atenderse.'
        form['cantidad'] = str(s.cantidad)
        form['obra_proyecto'] = s.obra
        form.pop('obra_proyecto_otro', None)
        if s.motivo:
            form['motivo'] = s.motivo
            form.pop('motivo_otro', None)
        if s.solicitante:
            form['receptor_nombre'] = s.solicitante.nombre_completo
    return form, None


def _datos_salida(form, insumo):
    """Lee y valida los datos comunes de una salida. Devuelve (datos, error)."""
    cantidad = _parse_int(form.get('cantidad'), 0)
    datos = {
        'cantidad': cantidad,
        'motivo': _resolver_desplegable(form, 'motivo', 'Despacho a frente de obra'),
        'obra': _resolver_desplegable(form, 'obra_proyecto', 'Almacén Central'),
        'responsable': _resolver_desplegable(form, 'responsable', 'Jefe de Almacén'),
        'responsable_nombre': ' '.join((form.get('responsable_nombre') or '').split())[:120],
        'receptor_nombre': ' '.join((form.get('receptor_nombre') or '').split())[:120],
    }
    if cantidad <= 0:
        return datos, 'Cantidad inválida.'
    if not datos['responsable_nombre']:
        return datos, 'Indica el nombre de la persona responsable del retiro.'
    if not datos['receptor_nombre']:
        return datos, 'Indica el nombre de la persona que recibe los materiales.'
    existencia = next((e for e in _lineas_permitidas(insumo) if e.id == _parse_int(form.get('existencia_id'), 0)), None)
    datos['existencia'] = existencia
    if cantidad > insumo.max_cantidad:
        return datos, f'La cantidad máxima por movimiento es {insumo.max_cantidad:,}.'
    if existencia is None:
        return datos, 'Elige de qué marca, estado y ubicación salen las unidades.'
    if (existencia.cantidad or 0) < cantidad:
        return datos, (f'Stock insuficiente en {existencia.etiqueta}. '
                       f'Disponible: {existencia.cantidad or 0} {insumo.unidad}.')
    return datos, None


def _lineas_permitidas(insumo):
    """Líneas con stock de las que el usuario puede sacar: el almacenero, solo las de su obra."""
    lineas = insumo.existencias_con_stock
    if g.usuario.es_almacenero:
        lineas = [e for e in lineas if e.ubicacion == g.usuario.ubicacion_asignada]
    return lineas


def datos_existencias(insumos):
    """Datos por ítem para los formularios de ingreso/salida (marca y estado por defecto, líneas con stock)."""
    return {
        it.id: {
            'marca': it.marca or MARCA_GENERICA,
            'estado': it.estado or 'Operativo',
            'equipo': it.es_equipo,
            'max': it.max_cantidad,
            'existencias': [{'id': e.id, 'etiqueta': e.etiqueta, 'cantidad': e.cantidad, 'ubicacion': e.ubicacion}
                            for e in _lineas_permitidas(it)],
        }
        for it in insumos
    }


def _verificacion_salida(numero, insumo, datos):
    return codigo_verificacion(numero, insumo.id, datos['cantidad'], datos['obra'],
                               datos['responsable_nombre'], datos['receptor_nombre'])


@inventory_bp.route('/salida/vale', methods=['POST'])
def vale_salida():
    form, error = _form_movimiento()
    if error:
        return make_response(error, 400, {'Content-Type': 'text/plain; charset=utf-8'})
    insumo = _insumo_activo_o_404(form.get('insumo_id'))
    datos, error = _datos_salida(form, insumo)
    if error:
        return make_response(f'No se pudo generar el vale: {error}', 400, {'Content-Type': 'text/plain; charset=utf-8'})
    numero = siguiente_codigo_movimiento('SALIDA')
    pdf = generar_vale_pdf(
        numero=numero, insumo=insumo, cantidad=datos['cantidad'], obra=datos['obra'], motivo=datos['motivo'],
        responsable_nombre=datos['responsable_nombre'], responsable_cargo=datos['responsable'],
        receptor_nombre=datos['receptor_nombre'], emitido_por=g.usuario.nombre_completo,
        detalle=datos['existencia'].etiqueta,
        verificacion=_verificacion_salida(numero, insumo, datos),
    )
    response = make_response(pdf)
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = cabecera_pdf_inline(f'Vale de salida {numero}.pdf')
    return response


@inventory_bp.route('/movimiento', methods=['POST'])
def movimiento():
    form, error = _form_movimiento()
    if error:
        flash(error, 'danger')
        return redirect(request.form.get('next') or url_for('inventory.lista'))
    insumo_id = form.get('insumo_id')
    tipo = (form.get('tipo') or '').upper()
    cantidad = _parse_int(form.get('cantidad'), 0)
    next_url = form.get('next') or url_for('inventory.lista')

    insumo = _insumo_activo_o_404(insumo_id)

    motivo = _resolver_desplegable(
        form,
        'motivo',
        'Compra a proveedor' if tipo == 'ENTRADA' else 'Despacho a frente de obra',
    )
    obra_proyecto = _resolver_desplegable(
        form,
        'obra_proyecto',
        'Almacén Central',
    )
    responsable = _resolver_desplegable(form, 'responsable', 'Jefe de Almacén')
    responsable_nombre = ' '.join((form.get('responsable_nombre') or '').split())[:120]

    if cantidad > insumo.max_cantidad:
        flash(f'La cantidad máxima por movimiento para {insumo.nombre} es {insumo.max_cantidad:,}.', 'danger')
        return redirect(next_url)
    if tipo not in ('ENTRADA', 'SALIDA') or cantidad <= 0:
        flash('Tipo de movimiento o cantidad inválida.', 'danger')
        return redirect(next_url)
    if not responsable_nombre:
        flash('Indica el nombre de la persona responsable del movimiento.', 'danger')
        return redirect(next_url)

    costo_unitario = None
    comprobante_numero = None
    if tipo == 'ENTRADA':
        comprobante_numero = (form.get('comprobante_numero') or '').strip()
        if not numero_valido(comprobante_numero):
            flash('Ingresa el N° del comprobante o guía con el formato 000-000000.', 'danger')
            return redirect(next_url)
        costo_unitario = _parse_float(form.get('costo_unitario'), -1.0)
        if costo_unitario < 0:
            flash('Ingresa el valor unitario del ítem ingresado.', 'danger')
            return redirect(next_url)
        # El valor se ingresa sin IGV; el costo registrado lo incluye
        costo_unitario = round(costo_unitario * (1 + IGV), 4)
        marca_mov = _resolver_desplegable(form, 'marca_mov', insumo.marca or MARCA_GENERICA)[:80]
        estado_mov = form.get('estado_mov') or insumo.estado or 'Operativo'
        if estado_mov not in estados_para_categoria(insumo.categoria):
            flash(f'El estado "{estado_mov}" no aplica a {insumo.categoria}.', 'danger')
            return redirect(next_url)
    receptor_nombre = None
    verificacion = None
    if tipo == 'SALIDA':
        datos, error = _datos_salida(form, insumo)
        if error:
            flash(error, 'danger')
            return redirect(next_url)
        receptor_nombre = datos['receptor_nombre']
        comprobante_numero = (form.get('comprobante_numero') or '').strip()
        if not comprobante_numero:
            flash('Primero genera el vale de salida, fírmalo y adjúntalo.', 'danger')
            return redirect(next_url)
        if comprobante_numero != siguiente_codigo_movimiento('SALIDA'):
            flash(f'El vale {comprobante_numero} ya no es válido porque se registró otra salida mientras tanto. Genera un vale nuevo.', 'danger')
            return redirect(next_url)
        verificacion = _verificacion_salida(comprobante_numero, insumo, datos)

    archivo = request.files.get('comprobante_archivo')
    if archivo is None or not archivo.filename:
        archivo = request.files.get('comprobante_camara')

    insumo.recalcular_stock()
    saldo_anterior = insumo.cantidad_actual or 0
    saldo_resultante = saldo_anterior - cantidad if tipo == 'SALIDA' else saldo_anterior + cantidad

    if tipo == 'SALIDA' and (archivo is None or not archivo.filename):
        flash('Adjunta el vale de salida firmado (archivo o foto).', 'danger')
        return redirect(next_url)
    comprobante_archivo, error = guardar_comprobante(archivo)
    if error:
        flash(error, 'danger')
        return redirect(next_url)
    if tipo == 'ENTRADA':
        # Costo promedio ponderado: el valor del ítem se actualiza con cada ingreso
        valor_previo = saldo_anterior * (insumo.precio_unitario or 0.0)
        insumo.precio_unitario = round((valor_previo + cantidad * costo_unitario) / saldo_resultante, 4)

    if tipo == 'ENTRADA':
        linea = insumo.existencia(marca_mov, estado_mov, obra_proyecto, crear=True)
        linea.cantidad = (linea.cantidad or 0) + cantidad
    else:
        linea = datos['existencia']
        linea.cantidad = (linea.cantidad or 0) - cantidad
    insumo.recalcular_stock()
    documento_generado = siguiente_codigo_movimiento(tipo)

    nuevo_mov = Movimiento(
        insumo_id=insumo.id,
        tipo=tipo,
        cantidad=cantidad,
        saldo_anterior=saldo_anterior,
        saldo_resultante=saldo_resultante,
        motivo=motivo,
        obra_proyecto=obra_proyecto,
        responsable=responsable,
        responsable_nombre=responsable_nombre,
        documento=documento_generado,
        costo_unitario=costo_unitario,
        comprobante_numero=comprobante_numero,
        comprobante_archivo=comprobante_archivo,
        receptor_nombre=receptor_nombre,
        codigo_verificacion=verificacion,
        marca=linea.marca,
        estado=linea.estado,
    )
    db.session.add(nuevo_mov)
    solicitud_atendida = None
    if tipo == 'SALIDA' and form.get('solicitud_id'):
        solicitud_atendida = marcar_atendida(_parse_int(form.get('solicitud_id'), 0), nuevo_mov, g.usuario)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        ruta = ruta_comprobante(comprobante_archivo)
        if ruta:
            os.remove(ruta)
        flash('No se pudo registrar el movimiento. Intenta nuevamente.', 'danger')
        return redirect(next_url)

    flash(
        f'Kardex actualizado ({documento_generado}): {tipo} de {cantidad} {insumo.unidad} en "{insumo.nombre}". Saldo actual: {saldo_resultante}.',
        'success',
    )
    if solicitud_atendida:
        flash(f'La solicitud {solicitud_atendida.numero} quedó como atendida y se notificó al solicitante.', 'info')
    return redirect(next_url)


@inventory_bp.route('/existencia/<int:id>/estado', methods=['POST'])
def cambiar_estado_existencia(id):
    linea = Existencia.query.get_or_404(id)
    insumo = linea.insumo
    destino = url_for('inventory.ver_kardex', id=insumo.id)
    cantidad = _parse_int(request.form.get('cantidad'), 0)
    nuevo = request.form.get('estado')
    if g.usuario.es_almacenero and linea.ubicacion != g.usuario.ubicacion_asignada:
        flash('Solo puedes cambiar el estado de las unidades de tu obra/almacén.', 'danger')
    elif nuevo not in estados_para_categoria(insumo.categoria) or nuevo == linea.estado:
        flash('Elige un estado distinto al actual.', 'danger')
    elif cantidad <= 0 or cantidad > (linea.cantidad or 0):
        flash(f'Indica una cantidad entre 1 y {linea.cantidad}.', 'danger')
    else:
        linea.cantidad -= cantidad
        insumo.existencia(linea.marca, nuevo, linea.ubicacion, crear=True).cantidad += cantidad
        insumo.recalcular_stock()
        db.session.commit()
        flash(f'{cantidad} {insumo.unidad} de {linea.marca} pasaron de {linea.estado} a {nuevo}.', 'success')
    return redirect(destino)


@inventory_bp.route('/comprobante/<int:mov_id>')
def ver_comprobante(mov_id):
    mov = Movimiento.query.get_or_404(mov_id)
    ruta = ruta_comprobante(mov.comprobante_archivo)
    if not ruta:
        abort(404)
    ext = mov.comprobante_archivo.rsplit('.', 1)[-1].lower()
    nombre = f"Comprobante {mov.comprobante_numero or mov.documento}.{ext}"
    return send_file(ruta, mimetype=MIMETYPES.get(ext, 'application/octet-stream'), download_name=nombre)


@inventory_bp.app_errorhandler(413)
def archivo_muy_grande(_err):
    flash('El archivo adjunto es demasiado grande (máximo 15 MB).', 'danger')
    return redirect(request.referrer or url_for('inventory.lista'))


@inventory_bp.route('/catalogos', methods=['GET', 'POST'])
@solo_roles(*ROLES_CATALOGO)
def catalogos():
    if request.method == 'POST':
        tipo = (request.form.get('tipo') or '').strip()
        valor = (request.form.get('valor') or '').strip()
        categoria = (request.form.get('categoria') or '').strip() if tipo == 'material' else None
        unidad_sugerida = (request.form.get('unidad_sugerida') or '').strip() if tipo == 'material' else None

        tipos_validos = {'material', 'ubicacion', 'unidad', 'motivo_entrada', 'motivo_salida', 'responsable', 'marca'}
        if tipo not in tipos_validos or not valor:
            flash('Completa los datos requeridos para agregar al catálogo.', 'danger')
            return redirect(url_for('inventory.catalogos'))

        existe = Catalogo.query.filter_by(tipo=tipo, categoria=categoria, valor=valor).first()
        if existe:
            flash(f'"{valor}" ya se encuentra registrado en ese catálogo.', 'warning')
        else:
            db.session.add(
                Catalogo(
                    tipo=tipo,
                    categoria=categoria,
                    valor=valor,
                    unidad_sugerida=unidad_sugerida or None,
                )
            )
            db.session.commit()
            flash(f'Se agregó "{valor}" a los desplegables del sistema.', 'success')
        return redirect(url_for('inventory.catalogos'))

    registros = Catalogo.query.order_by(Catalogo.tipo.asc(), Catalogo.categoria.asc(), Catalogo.valor.asc()).all()
    grupos = {
        'material': [r for r in registros if r.tipo == 'material'],
        'ubicacion': [r for r in registros if r.tipo == 'ubicacion'],
        'unidad': [r for r in registros if r.tipo == 'unidad'],
        'motivo_entrada': [r for r in registros if r.tipo == 'motivo_entrada'],
        'motivo_salida': [r for r in registros if r.tipo == 'motivo_salida'],
        'responsable': [r for r in registros if r.tipo == 'responsable'],
        'marca': [r for r in registros if r.tipo == 'marca'],
    }
    almaceneros = Usuario.query.filter_by(rol='logistica_obras').order_by(Usuario.nombre_completo.asc()).all()
    residentes = (Usuario.query.filter_by(rol='residente').order_by(Usuario.nombre_completo.asc()).all()
                  if g.usuario.rol in ROLES_SELECTOR else [])
    # Uso de cada obra/almacén: stock y personas asignadas (no se puede borrar si está en uso)
    stock_por_ub = dict(
        db.session.query(Existencia.ubicacion, db.func.sum(Existencia.cantidad)).join(Insumo)
        .filter(Existencia.cantidad > 0, Insumo.eliminado.isnot(True)).group_by(Existencia.ubicacion).all()
    )
    asignados_por_ub = {}
    for u in Usuario.query.filter(Usuario.ubicacion_asignada.isnot(None)).all():
        asignados_por_ub.setdefault(u.ubicacion_asignada, []).append(u)
    almacenamiento = estado_almacenamiento() if g.usuario.rol in ROLES_SELECTOR else None
    return render_template('catalogos.html', grupos=grupos, almaceneros=almaceneros, residentes=residentes,
                           stock_por_ub=stock_por_ub, asignados_por_ub=asignados_por_ub,
                           almacenamiento=almacenamiento, formato_peso=formato_peso)


@inventory_bp.route('/catalogos/comprimir', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def comprimir_ahora():
    """Compresión manual de las fotos de conformidad (además de la automática cada 2 días)."""
    dias = _parse_int(request.form.get('dias'), 2)
    if dias not in (0, 2, 7, 30):
        dias = 2
    # Tope de tiempo para no cortar la petición: si quedan fotos, se vuelve a pulsar
    r = comprimir_comprobantes(dias, origen=f'manual ({g.usuario.nombre_completo or g.usuario.username})',
                               limite_segundos=20)
    if r['ocupado']:
        flash('Ya hay una compresión en curso. Intenta en unos minutos.', 'warning')
    elif not (r['comprimidos'] or r['sin_ahorro'] or r['errores'] or r['faltantes']):
        flash('No hay fotos pendientes de comprimir con esa antigüedad.', 'info')
    else:
        texto = f"Se comprimieron {r['comprimidos']} foto(s)"
        if r['comprimidos']:
            texto += f": {formato_peso(r['bytes_antes'])} → {formato_peso(r['bytes_despues'])}"
        texto += '.'
        if r['sin_ahorro']:
            texto += f" {r['sin_ahorro']} ya estaban livianas y se dejaron igual."
        if r['errores'] or r['faltantes']:
            texto += f" {r['errores'] + r['faltantes']} no se pudieron procesar."
        if r['quedan']:
            texto += f" Quedan {r['quedan']} pendientes: vuelve a pulsar «Comprimir ahora»."
        flash(texto, 'success')
    return redirect(url_for('inventory.catalogos') + '#almacenamiento')


def _asignar_ubicacion(rol, etiqueta_rol):
    usuario = Usuario.query.filter_by(id=_parse_int(request.form.get('usuario_id'), 0), rol=rol).first()
    if usuario is None:
        flash(f'Selecciona un {etiqueta_rol} válido.', 'danger')
        return redirect(url_for('inventory.catalogos'))
    ubicacion = (request.form.get('ubicacion') or '').strip()
    if ubicacion and ubicacion not in obtener_datos_catalogos()['ubicaciones_lista']:
        flash('Selecciona una obra/almacén de la lista.', 'danger')
        return redirect(url_for('inventory.catalogos'))
    usuario.ubicacion_asignada = ubicacion or None
    db.session.commit()
    if ubicacion:
        flash(f'{usuario.nombre_completo} quedó asignado como {etiqueta_rol} de {ubicacion}.', 'success')
    else:
        flash(f'Se quitó la asignación de {usuario.nombre_completo}.', 'info')
    return redirect(url_for('inventory.catalogos'))


@inventory_bp.route('/catalogos/residente', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def asignar_residente():
    # Solo el administrador y el super administrador asignan residentes
    return _asignar_ubicacion('residente', 'residente')


@inventory_bp.route('/catalogos/almacenero', methods=['POST'])
@solo_roles(*ROLES_CATALOGO)
def asignar_almacenero():
    return _asignar_ubicacion('logistica_obras', 'almacenero')


@inventory_bp.route('/catalogos/eliminar/<int:id>', methods=['POST'])
@solo_roles(*ROLES_CATALOGO)
def eliminar_catalogo(id):
    registro = Catalogo.query.get_or_404(id)
    valor = registro.valor
    if registro.tipo == 'ubicacion':
        con_stock = (Existencia.query.join(Insumo)
                     .filter(Existencia.ubicacion == valor, Existencia.cantidad > 0, Insumo.eliminado.isnot(True)).count())
        asignados = Usuario.query.filter_by(ubicacion_asignada=valor).count()
        if con_stock or asignados:
            flash(f'No se puede eliminar "{valor}": tiene stock o personal asignado. Traslada el stock y reasigna al personal primero.', 'danger')
            return redirect(url_for('inventory.catalogos'))
    db.session.delete(registro)
    db.session.commit()
    flash(f'Se eliminó "{valor}" del catálogo.', 'info')
    return redirect(url_for('inventory.catalogos'))


@inventory_bp.route('/kardex')
def kardex_general():
    query, filtros, _meta = filtrar_movimientos(request.args)
    movimientos = query.order_by(Movimiento.fecha.desc(), Movimiento.id.desc()).limit(200).all()
    insumos = Insumo.query.order_by(Insumo.nombre.asc()).all()
    eliminados = []
    if g.usuario.es_superadmin:
        # Ítems eliminados del inventario que aún conservan su historial en el kardex
        eliminados = [it for it in Insumo.query.filter(Insumo.eliminado.is_(True)).order_by(Insumo.nombre.asc()).all()
                      if it.movimientos]

    return render_template(
        'kardex_general.html',
        movimientos=movimientos,
        insumos=insumos,
        eliminados=eliminados,
        filtros=filtros,
        hay_filtros=hay_filtros(filtros),
    )


@inventory_bp.route('/inventario/item/<int:id>')
def ver_kardex(id):
    insumo = _insumo_activo_o_404(id)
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
        existencias_info=datos_existencias([insumo]),
        movimientos=movimientos,
        total_entradas=total_entradas,
        total_salidas=total_salidas,
        siguiente_ingreso=siguiente_codigo_movimiento('ENTRADA'),
        siguiente_salida=siguiente_codigo_movimiento('SALIDA'),
    )


@inventory_bp.route('/inventario/item/<int:id>/existencias.pdf')
def descargar_existencias_pdf(id):
    insumo = _insumo_activo_o_404(id)
    buffer = io.BytesIO()
    page_size = letter
    margin = 28
    ancho_util = page_size[0] - (margin * 2)  # 556pt
    titulo_pdf, archivo_pdf = nombre_pdf('Existencias')
    doc = SimpleDocTemplate(buffer, title=titulo_pdf, author=EMPRESA_PDF_AUTOR, pagesize=page_size,
                            rightMargin=margin, leftMargin=margin, topMargin=24, bottomMargin=30)
    estilos = obtener_estilos_pdf()
    elements = construir_encabezado_pdf(
        ancho_total=ancho_util,
        titulo='RESUMEN DE EXISTENCIAS DEL ÍTEM',
        subtitulo=f'{insumo.codigo} — {insumo.nombre}',
        detalle_meta=[
            f'<b>Categoría:</b> {esc(insumo.categoria)}',
            f'<b>Stock total:</b> {insumo.cantidad_actual} {esc(insumo.unidad)}',
            f'<b>Valorización:</b> S/ {insumo.valor_total:,.2f}',
        ],
        estilos=estilos,
    )
    data = [[Paragraph(h, estilos['th']) for h in ['MARCA', 'ESTADO', 'UBICACIÓN', 'CANTIDAD', 'COSTO UNIT.', 'VALORIZACIÓN']]]
    for e in insumo.existencias_con_stock:
        data.append([
            Paragraph(esc(e.marca), estilos['td_izq']),
            Paragraph(esc(e.estado), estilos['td_izq']),
            Paragraph(esc(e.ubicacion or 'Sin ubicación'), estilos['td_izq']),
            Paragraph(f'{e.cantidad} {esc(insumo.unidad)}', estilos['td_der']),
            Paragraph(f'S/ {insumo.precio_unitario or 0:,.2f}', estilos['td_der']),
            Paragraph(f'S/ {e.valor_total:,.2f}', estilos['td_der']),
        ])
    if len(data) == 1:
        data.append([Paragraph('Sin existencias', estilos['td_izq']), '', '', '', '', ''])
    data.append([
        Paragraph('<b>TOTAL</b>', estilos['td_izq']), '', '',
        Paragraph(f'<b>{insumo.cantidad_actual} {esc(insumo.unidad)}</b>', estilos['td_der']), '',
        Paragraph(f'<b>S/ {insumo.valor_total:,.2f}</b>', estilos['td_der']),
    ])
    table = Table(data, colWidths=[110, 90, 116, 80, 75, 85], repeatRows=1)
    ult = len(data) - 1
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), VERDE_OSCURO),
        ('GRID', (0, 0), (-1, -1), 0.5, GRIS_BORDE),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('ROWBACKGROUNDS', (0, 1), (-1, ult - 1), [colors.white, VERDE_SUAVE]),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ('BACKGROUND', (0, ult), (-1, ult), VERDE_SUAVE),
        ('LINEABOVE', (0, ult), (-1, ult), 1.2, VERDE_OSCURO),
    ]))
    elements.append(table)
    elements.append(construir_firmas(ancho_util, 'Responsable de Almacén', 'V°B° Jefe de Inventario', estilos))
    doc.build(elements, onFirstPage=dibujar_pie_pagina, onLaterPages=dibujar_pie_pagina)
    response = make_response(buffer.getvalue())
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = cabecera_pdf_inline(archivo_pdf)
    return response


@inventory_bp.route('/inventario/item/<int:id>/kardex.pdf')
def descargar_kardex_pdf(id):
    insumo = _insumo_activo_o_404(id)
    movimientos = (
        Movimiento.query
        .filter_by(insumo_id=id)
        .order_by(Movimiento.fecha.asc(), Movimiento.id.asc())
        .all()
    )

    total_entradas = sum(m.cantidad for m in movimientos if m.tipo == 'ENTRADA')
    total_salidas = sum(m.cantidad for m in movimientos if m.tipo == 'SALIDA')

    buffer = io.BytesIO()
    page_size = landscape(letter)
    margin = 28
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
    estilos = obtener_estilos_pdf()

    elements = construir_encabezado_pdf(
        ancho_total=ancho_util,
        titulo='TARJETA KARDEX DE ALMACÉN Y OBRA',
        subtitulo='Control de Entradas, Salidas y Saldos',
        detalle_meta=[
            f'<b>Código Ítem:</b> {esc(insumo.codigo)}',
            f'<b>Movimientos:</b> {len(movimientos)}',
            f'<b>Estado:</b> {esc(insumo.estado)}',
        ],
        estilos=estilos,
    )

    elements.extend(
        construir_ficha_insumo(ancho_util, insumo, total_entradas, total_salidas, estilos)
    )

    headers = ['FECHA', 'DOC / GUÍA', 'OBRA / PROYECTO', 'RESPONSABLE', 'MOTIVO', 'ENTRADA', 'SALIDA', 'SALDO']
    data = [[Paragraph(h, estilos['th']) for h in headers]]

    for mov in movimientos:
        entrada_txt = (
            f'<font color="#15803d"><b>+{mov.cantidad}</b></font>'
            if mov.tipo == 'ENTRADA' else '-'
        )
        salida_txt = (
            f'<font color="#b91c1c"><b>-{mov.cantidad}</b></font>'
            if mov.tipo == 'SALIDA' else '-'
        )
        saldo_txt = f'<b>{mov.saldo_resultante if mov.saldo_resultante is not None else "-"}</b>'

        data.append([
            Paragraph(mov.fecha.strftime('%d/%m/%Y %H:%M'), estilos['td_centro']),
            Paragraph(esc(mov.documento or '-'), estilos['td_centro']),
            Paragraph(esc(mov.obra_proyecto or '-'), estilos['td_izq']),
            Paragraph(esc(mov.responsable_texto or '-'), estilos['td_izq']),
            Paragraph(esc(mov.motivo or '-'), estilos['td_izq']),
            Paragraph(entrada_txt, estilos['td_der']),
            Paragraph(salida_txt, estilos['td_der']),
            Paragraph(saldo_txt, estilos['td_der']),
        ])

    if len(data) == 1:
        data.append([
            Paragraph('-', estilos['td_centro']),
            Paragraph('-', estilos['td_centro']),
            Paragraph('-', estilos['td_izq']),
            Paragraph('-', estilos['td_izq']),
            Paragraph('Sin movimientos registrados en Kardex', estilos['td_izq']),
            Paragraph('-', estilos['td_der']),
            Paragraph('-', estilos['td_der']),
            Paragraph(f'<b>{insumo.cantidad_actual}</b>', estilos['td_der']),
        ])

    # Fila de totales al final de la tabla
    data.append([
        Paragraph('<b>TOTALES</b>', estilos['td_centro']),
        '', '', '', '',
        Paragraph(f'<font color="#15803d"><b>+{total_entradas}</b></font>', estilos['td_der']),
        Paragraph(f'<font color="#b91c1c"><b>-{total_salidas}</b></font>', estilos['td_der']),
        Paragraph(f'<b>{insumo.cantidad_actual}</b>', estilos['td_der']),
    ])

    col_widths = [82, 66, 128, 96, 194, 56, 56, 58]  # Suma = 736pt
    table = Table(data, colWidths=col_widths, repeatRows=1)
    idx_total = len(data) - 1
    ts = TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), VERDE_OSCURO),
        ('GRID', (0, 0), (-1, -1), 0.5, GRIS_BORDE),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('ROWBACKGROUNDS', (0, 1), (-1, idx_total - 1), [colors.white, VERDE_SUAVE]),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        # Estilo de fila de totales
        ('SPAN', (0, idx_total), (4, idx_total)),
        ('BACKGROUND', (0, idx_total), (-1, idx_total), VERDE_SUAVE),
        ('LINEABOVE', (0, idx_total), (-1, idx_total), 1.2, VERDE_OSCURO),
    ])
    table.setStyle(ts)
    elements.append(table)

    elements.append(
        construir_firmas(
            ancho_util,
            'Responsable de Almacén',
            'V°B° Residente de Obra / Logística',
            estilos,
        )
    )

    doc.build(elements, onFirstPage=dibujar_pie_pagina, onLaterPages=dibujar_pie_pagina)
    buffer.seek(0)

    response = make_response(buffer.getvalue())
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = cabecera_pdf_inline(archivo_pdf)
    return response


def _borrar_definitivo(insumo):
    """Borra el ítem con todo su historial de kardex y sus comprobantes (solo superadmin)."""
    archivos = [ruta_comprobante(m.comprobante_archivo) for m in insumo.movimientos]
    Solicitud.query.filter_by(insumo_id=insumo.id).delete()
    db.session.delete(insumo)
    db.session.commit()
    for ruta in archivos:
        if ruta and os.path.exists(ruta):
            os.remove(ruta)


@inventory_bp.route('/eliminar/<int:id>', methods=['POST'])
@solo_roles(*ROLES_ELIMINAR)
def eliminar(id):
    insumo = _insumo_activo_o_404(id)
    nombre = f'{insumo.codigo} — {insumo.nombre}'
    if request.form.get('confirmar') != '1':
        flash('Confirma la eliminación en la ventana de aviso.', 'warning')
        return redirect(url_for('inventory.editar', id=insumo.id))
    if request.form.get('borrar_kardex') == '1' and g.usuario.es_superadmin:
        _borrar_definitivo(insumo)
        flash(f'Registro "{nombre}" eliminado junto con todo su historial de kardex.', 'warning')
        return redirect(url_for('inventory.lista'))
    # Borrado lógico: deja de estar en el inventario, pero sus entradas y salidas siguen en el kardex
    insumo.eliminado = True
    insumo.fecha_eliminacion = datetime.now()
    for s in Solicitud.query.filter(Solicitud.insumo_id == insumo.id, Solicitud.estado.in_(('pendiente', 'en_espera', 'aceptada'))):
        s.estado = 'negada'
        s.respuesta = 'El ítem fue eliminado del inventario.'
        s.respondido_por_id = g.usuario.id
        s.fecha_respuesta = datetime.now()
        s.visto_solicitante = False
    db.session.commit()
    flash(f'Registro "{nombre}" eliminado del inventario. Sus entradas y salidas se conservan en el kardex.', 'warning')
    return redirect(url_for('inventory.lista'))


@inventory_bp.route('/eliminar/<int:id>/kardex', methods=['POST'])
@solo_roles('superadmin')
def eliminar_kardex(id):
    """Borra el historial de kardex de un ítem ya eliminado del inventario."""
    insumo = Insumo.query.filter(Insumo.id == id, Insumo.eliminado.is_(True)).first_or_404()
    nombre = f'{insumo.codigo} — {insumo.nombre}'
    total = len(insumo.movimientos)
    _borrar_definitivo(insumo)
    flash(f'Se borraron del kardex los {total} movimientos de "{nombre}".', 'warning')
    return redirect(url_for('inventory.kardex_general'))
