"""Patrimonio: mantenimientos (preventivos y correctivos) y vencimientos de los bienes.

Un servicio se registra ya hecho, o el bien queda «En mantenimiento» hasta registrar su retorno. Mientras tanto
conserva su responsable, pero no se entrega, devuelve ni traslada.
"""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from flask import abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy.orm import joinedload

from models.insumo import db
from models.patrimonio import (
    CARPETA_PATRIMONIO, CONDICIONES, DIAS_AVISO_VENCIMIENTO, TIPOS_MANTENIMIENTO, TIPOS_VENCIMIENTO, PatBien,
    PatDocumento, PatMantenimiento, PatVencimiento, registrar_evento, vencimientos_por_avisar)
from routes.comprobantes import guardar_comprobante
from routes.patrimonio import COSTO_MAXIMO, _borrar_archivos, _texto, patrimonio_bp

FORMATOS_SERVICIO = ('pdf', 'jpg', 'jpeg', 'png', 'webp')
FECHA_MINIMA = date(2000, 1, 1)
FECHA_MAXIMA = date(2100, 1, 1)


def _leer_fecha(campo, errores, que, minimo=FECHA_MINIMA, maximo=None):
    """Fecha del formulario; None si está vacía o no sirve (en ese caso agrega el error)."""
    texto = (request.form.get(campo) or '').strip()
    if not texto:
        return None
    try:
        valor = date.fromisoformat(texto)
    except ValueError:
        errores.append(f'{que}: la fecha no es válida.')
        return None
    if maximo and valor > maximo:
        errores.append(f'{que}: la fecha no puede ser futura.')
    elif valor < minimo:
        errores.append(f'{que}: la fecha no puede ser anterior al {minimo:%d/%m/%Y}.')
    elif valor > FECHA_MAXIMA:
        errores.append(f'{que}: revisa el año.')
    return valor


def _leer_costo(errores):
    texto = (request.form.get('costo') or '').strip()
    if not texto:
        return None
    try:
        costo = Decimal(texto)
        if not costo.is_finite() or not 0 <= costo <= COSTO_MAXIMO:
            raise InvalidOperation
        return costo.quantize(Decimal('0.01'))
    except InvalidOperation:
        errores.append('El costo no es válido. Usa solo números y punto decimal. Ej: 350.50')
        return None


def _leer_texto(campo, maximo, errores, que, obligatorio=False):
    valor = (request.form.get(campo) or '').replace('\r\n', '\n').strip()
    if len(valor) > maximo:
        errores.append(f'{que}: admite hasta {maximo} caracteres.')
    elif obligatorio and len(valor) < 3:
        errores.append(f'{que}: escribe una breve descripción.')
    return valor


def _leer_proveedor(errores):
    proveedor = _texto('proveedor', 120)
    if proveedor is None:
        errores.append('El proveedor admite hasta 120 caracteres.')
    return proveedor or None


def _leer_archivo(errores):
    """Guarda el informe o la factura (opcional) solo si lo demás está bien. Devuelve el nombre del archivo."""
    archivo = request.files.get('archivo')
    if errores or archivo is None or not archivo.filename:
        return None
    nombre, error = guardar_comprobante(archivo, CARPETA_PATRIMONIO, FORMATOS_SERVICIO)
    if error:
        errores.append(error)
        return None
    return nombre


def _documento(nombre):
    return PatDocumento(tipo='mantenimiento', archivo=nombre, subido_por_id=g.usuario.id) if nombre else None


def _confirmar(nombre):
    """Commit; si falla, no deja el archivo suelto en el disco."""
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        _borrar_archivos([nombre] if nombre else [])
        raise


def _bien_bloqueado(id):
    return PatBien.query.filter_by(id=id).with_for_update(of=PatBien).populate_existing().first_or_404()


def _poner_vencimiento(bien, tipo, fecha):
    """Crea, cambia o quita (fecha None) un vencimiento. Devuelve el cambio para el historial, o None."""
    actual = next((v for v in bien.vencimientos if v.tipo == tipo), None)
    antes = actual.fecha if actual else None
    if antes == fecha:
        return None
    if fecha is None:
        bien.vencimientos.remove(actual)
    elif actual:
        actual.fecha = fecha
    else:
        bien.vencimientos.append(PatVencimiento(tipo=tipo, fecha=fecha))
    return {'campo': TIPOS_VENCIMIENTO[tipo], 'antes': antes.strftime('%d/%m/%Y') if antes else '',
            'despues': fecha.strftime('%d/%m/%Y') if fecha else ''}


def _programado(bien):
    return next((v.fecha for v in bien.vencimientos if v.tipo == 'mantenimiento'), None)


def _mostrar(modo, bien, servicio=None, valores=None):
    programado = _programado(bien)
    return render_template(
        'patrimonio/mantenimiento_form.html', modo=modo, b=bien, m=servicio, valores=valores, tipos=TIPOS_MANTENIMIENTO,
        condiciones=CONDICIONES, hoy=date.today(), programado=programado)


# ---------- Lista ----------

@patrimonio_bp.route('/mantenimientos')
def mantenimientos():
    ver = request.args.get('ver')
    ver = ver if ver in ('realizados', 'vencimientos') else 'en_curso'
    pagina = max(request.args.get('pagina', 1, type=int), 1)
    en_curso = PatMantenimiento.query.filter_by(estado='en_curso')
    if ver == 'vencimientos':
        consulta = (PatVencimiento.query.join(PatVencimiento.bien).options(joinedload(PatVencimiento.bien))
                    .filter(PatBien.situacion != 'baja').order_by(PatVencimiento.fecha, PatVencimiento.id))
    elif ver == 'realizados':
        consulta = PatMantenimiento.query.filter_by(estado='terminado').order_by(
            PatMantenimiento.fecha_fin.desc(), PatMantenimiento.id.desc())
    else:
        consulta = en_curso.order_by(PatMantenimiento.fecha_inicio, PatMantenimiento.id)
    return render_template(
        'patrimonio/mantenimientos.html', ver=ver, en_curso=en_curso.count(), por_avisar=vencimientos_por_avisar().count(),
        dias=DIAS_AVISO_VENCIMIENTO, hoy=date.today(),
        lista=consulta.paginate(page=pagina, per_page=50, error_out=False))


# ---------- Servicios ----------

@patrimonio_bp.route('/bienes/<int:id>/mantenimiento', methods=['GET', 'POST'])
def nuevo_mantenimiento(id):
    """Registra un servicio ya hecho, o deja el bien en mantenimiento hasta su retorno."""
    bien = _bien_bloqueado(id) if request.method == 'POST' else db.get_or_404(PatBien, id)
    volver = redirect(url_for('patrimonio.ver_bien', id=id))
    if bien.situacion == 'mantenimiento':
        db.session.rollback()
        abierto = PatMantenimiento.query.filter_by(bien_id=id, estado='en_curso').first()
        flash('Este bien ya está en mantenimiento: primero registra su retorno.', 'warning')
        return redirect(url_for('patrimonio.retorno_mantenimiento', id=abierto.id)) if abierto else volver
    if not bien.editable:
        db.session.rollback()
        flash('Este bien está dado de baja o tiene una baja por resolver.', 'warning')
        return volver
    if request.method == 'GET':
        return _mostrar('nuevo', bien)

    errores = []
    en_curso = request.form.get('estado') == 'en_curso'
    tipo = request.form.get('tipo')
    if tipo not in TIPOS_MANTENIMIENTO:
        errores.append('Elige si es preventivo o correctivo.')
    fecha = _leer_fecha('fecha', errores, 'Fecha', maximo=date.today())
    if fecha is None and not errores:
        errores.append('Indica la fecha.')
    descripcion = _leer_texto('descripcion', 1000, errores, 'Descripción', obligatorio=True)
    proveedor = _leer_proveedor(errores)
    costo, proximo, nombre = None, None, None
    if not en_curso:
        costo = _leer_costo(errores)
        proximo = _leer_fecha('proximo', errores, 'Próximo mantenimiento', minimo=date.today() + timedelta(days=1))
        nombre = _leer_archivo(errores)
    if errores:
        db.session.rollback()
        for e in errores:
            flash(e, 'danger')
        return _mostrar('nuevo', bien, valores=request.form)

    documento = _documento(nombre)
    servicio = PatMantenimiento(
        bien=bien, tipo=tipo, estado='en_curso' if en_curso else 'terminado', fecha_inicio=fecha,
        fecha_fin=None if en_curso else fecha, descripcion=descripcion, proveedor=proveedor, costo=costo,
        documento=documento, creado_por_id=g.usuario.id, creado_por_nombre=g.usuario.nombre_completo)
    db.session.add(servicio)
    quien = f' con {proveedor}' if proveedor else ''
    if en_curso:
        cambios = [{'campo': 'Situación', 'antes': bien.situacion_etiqueta, 'despues': 'En mantenimiento'}]
        bien.situacion = 'mantenimiento'
        registrar_evento(bien, 'mantenimiento_envio', g.usuario, cambios=cambios,
                         detalle=f'{servicio.tipo_etiqueta}{quien}, desde el {fecha:%d/%m/%Y}. {descripcion}'[:300])
        mensaje = f'{bien.codigo} quedó en mantenimiento. Cuando vuelva, registra su retorno.'
    else:
        cambio = _poner_vencimiento(bien, 'mantenimiento', proximo)
        registrar_evento(bien, 'servicio', g.usuario, cambios=[cambio] if cambio else None, documento=documento,
                         detalle=f'{servicio.tipo_etiqueta}{quien}, del {fecha:%d/%m/%Y}'
                                 f'{servicio.costo_texto}. {descripcion}'[:300])
        mensaje = 'Se registró el servicio.'
    _confirmar(nombre)
    flash(mensaje, 'success')
    return volver


@patrimonio_bp.route('/mantenimientos/<int:id>/retorno', methods=['GET', 'POST'])
def retorno_mantenimiento(id):
    servicio = db.get_or_404(PatMantenimiento, id)
    volver = redirect(url_for('patrimonio.ver_bien', id=servicio.bien_id))
    if request.method == 'POST':
        _bien_bloqueado(servicio.bien_id)
        db.session.refresh(servicio)
    bien = servicio.bien
    if servicio.estado != 'en_curso' or bien.situacion != 'mantenimiento':
        db.session.rollback()
        flash('Este bien tiene una baja por resolver: primero hay que resolverla.' if servicio.estado == 'en_curso'
              else 'Este mantenimiento ya se cerró.', 'warning')
        return volver
    if request.method == 'GET':
        return _mostrar('retorno', bien, servicio)

    errores = []
    fecha = _leer_fecha('fecha', errores, 'Fecha de retorno', minimo=servicio.fecha_inicio, maximo=date.today())
    if fecha is None and not errores:
        errores.append('Indica la fecha de retorno.')
    trabajo = _leer_texto('trabajo', 1000, errores, 'Trabajo realizado', obligatorio=True)
    proveedor = _leer_proveedor(errores)
    condicion = request.form.get('condicion')
    if condicion not in CONDICIONES:
        errores.append('Elige la condición en que regresa.')
    costo = _leer_costo(errores)
    proximo = _leer_fecha('proximo', errores, 'Próximo mantenimiento', minimo=date.today() + timedelta(days=1))
    nombre = _leer_archivo(errores)
    if errores:
        db.session.rollback()
        for e in errores:
            flash(e, 'danger')
        return _mostrar('retorno', bien, servicio, request.form)

    servicio.estado, servicio.fecha_fin, servicio.trabajo = 'terminado', fecha, trabajo
    servicio.proveedor, servicio.costo, servicio.documento = proveedor, costo, _documento(nombre)
    servicio.cerrado_por_id, servicio.cerrado_por_nombre = g.usuario.id, g.usuario.nombre_completo
    bien.situacion = 'asignado' if bien.responsable_id else 'disponible'
    cambios = [{'campo': 'Situación', 'antes': 'En mantenimiento', 'despues': bien.situacion_etiqueta}]
    if condicion != bien.condicion:
        cambios.append({'campo': 'Condición', 'antes': bien.condicion, 'despues': condicion})
        bien.condicion = condicion
    cambio = _poner_vencimiento(bien, 'mantenimiento', proximo)
    if cambio:
        cambios.append(cambio)
    registrar_evento(bien, 'mantenimiento_fin', g.usuario, cambios=cambios, documento=servicio.documento,
                     detalle=f'Volvió el {fecha:%d/%m/%Y}{servicio.costo_texto}. {trabajo}'[:300])
    _confirmar(nombre)
    flash(f'{bien.codigo} volvió de mantenimiento y quedó «{bien.situacion_etiqueta}».', 'success')
    return volver


@patrimonio_bp.route('/mantenimientos/<int:id>/editar', methods=['GET', 'POST'])
def editar_mantenimiento(id):
    """Completa o corrige proveedor, costo y archivo: muchas veces la factura llega después."""
    consulta = PatMantenimiento.query.filter_by(id=id)
    if request.method == 'POST':
        consulta = consulta.with_for_update(of=PatMantenimiento)
    servicio = consulta.first_or_404()
    if servicio.estado != 'terminado':
        abort(404)
    if request.method == 'GET':
        return _mostrar('editar', servicio.bien, servicio)
    errores = []
    proveedor, costo = _leer_proveedor(errores), _leer_costo(errores)
    nombre = _leer_archivo(errores)
    if errores:
        bien = servicio.bien
        db.session.rollback()
        for e in errores:
            flash(e, 'danger')
        return _mostrar('editar', bien, servicio, request.form)
    cambios = []
    if proveedor != servicio.proveedor:
        cambios.append({'campo': 'Proveedor', 'antes': servicio.proveedor or '', 'despues': proveedor or ''})
        servicio.proveedor = proveedor
    if costo != servicio.costo:
        cambios.append({'campo': 'Costo sin IGV', 'antes': '' if servicio.costo is None else f'S/ {servicio.costo:,.2f}',
                        'despues': '' if costo is None else f'S/ {costo:,.2f}'})
        servicio.costo = costo
    documento = _documento(nombre)
    if documento:
        servicio.documento = documento  # el anterior sigue en el historial
    if cambios or documento:
        registrar_evento(servicio.bien, 'servicio_editado', g.usuario, cambios=cambios or None, documento=documento,
                         detalle=f'{servicio.tipo_etiqueta} del {servicio.fecha_fin:%d/%m/%Y}.')
        flash('Se guardaron los datos del servicio.', 'success')
    else:
        flash('No había cambios que guardar.', 'info')
    _confirmar(nombre)
    return redirect(url_for('patrimonio.ver_bien', id=servicio.bien_id) + '#mantenimiento')


# ---------- Vencimientos ----------

@patrimonio_bp.route('/bienes/<int:id>/vencimientos', methods=['POST'])
def guardar_vencimientos(id):
    bien = _bien_bloqueado(id)
    volver = redirect(url_for('patrimonio.ver_bien', id=id) + '#vencimientos')
    if not bien.editable:
        db.session.rollback()
        abort(403)
    errores = []
    fechas = {tipo: _leer_fecha(tipo, errores, nombre) for tipo, nombre in TIPOS_VENCIMIENTO.items()}
    if errores:
        db.session.rollback()
        for e in errores:
            flash(e, 'danger')
        return volver
    cambios = [c for c in (_poner_vencimiento(bien, tipo, fecha) for tipo, fecha in fechas.items()) if c]
    if cambios:
        registrar_evento(bien, 'vencimientos', g.usuario, cambios=cambios)
        flash('Se guardaron los vencimientos.', 'success')
    db.session.commit()
    return volver
