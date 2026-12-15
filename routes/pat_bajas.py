"""Patrimonio: baja de bienes. Una persona la solicita con sustento y otra la aprueba o la rechaza.

Mientras la solicitud está pendiente el bien no se edita, entrega ni traslada. Al aprobarla sale de los
activos, pero conserva su ficha y su historial.
"""
from datetime import datetime

from flask import abort, flash, g, redirect, render_template, request, url_for

from models.insumo import db
from models.patrimonio import (
    CARPETA_PATRIMONIO, MOTIVOS_BAJA, PatBaja, PatBien, PatDocumento, PatMantenimiento, registrar_evento)
from models.usuario import ROLES_SELECTOR
from routes.auth import solo_roles
from routes.comprobantes import guardar_comprobante
from routes.patrimonio import _borrar_archivos, _texto, patrimonio_bp

FORMATOS_SUSTENTO = ('pdf', 'jpg', 'jpeg', 'png', 'webp')
MIN_SUSTENTO = 10


def _parrafo(campo, maximo):
    """Texto de varias líneas; None si supera el largo permitido."""
    valor = (request.form.get(campo) or '').replace('\r\n', '\n').strip()
    return valor if len(valor) <= maximo else None


@patrimonio_bp.route('/bajas')
def bajas():
    pendientes = PatBaja.query.filter_by(estado='pendiente')
    ver = 'resueltas' if request.args.get('ver') == 'resueltas' else 'pendientes'
    consulta = pendientes.order_by(PatBaja.id) if ver == 'pendientes' else (
        PatBaja.query.filter(PatBaja.estado != 'pendiente').order_by(PatBaja.fecha_resolucion.desc(), PatBaja.id.desc()))
    return render_template(
        'patrimonio/bajas.html', ver=ver, pendientes=pendientes.count(),
        lista=consulta.paginate(page=max(request.args.get('pagina', 1, type=int), 1), per_page=50, error_out=False))


@patrimonio_bp.route('/bienes/<int:id>/baja', methods=['GET', 'POST'])
def solicitar_baja(id):
    consulta = PatBien.query.filter_by(id=id)
    if request.method == 'POST':  # bloqueado: no puede haber dos solicitudes ni un traslado a la vez
        consulta = consulta.with_for_update(of=PatBien)
    bien = consulta.first_or_404()
    if not bien.editable:
        db.session.rollback()
        flash(f'{bien.codigo} ya está dado de baja o tiene una solicitud pendiente.', 'warning')
        return redirect(url_for('patrimonio.ver_bien', id=id))
    if request.method == 'GET':
        return render_template('patrimonio/baja_form.html', b=bien, motivos=MOTIVOS_BAJA, valores={})

    errores, nombre = [], None
    motivo = request.form.get('motivo')
    if motivo not in MOTIVOS_BAJA:
        errores.append('Elige el motivo de la baja.')
    sustento = _parrafo('sustento', 1000)
    if sustento is None or len(sustento) < MIN_SUSTENTO:
        errores.append(f'Explica qué pasó con el bien (de {MIN_SUSTENTO} a 1000 caracteres).')
    archivo = request.files.get('archivo')
    if archivo is None or not archivo.filename:
        errores.append('Adjunta el sustento: informe, denuncia, comprobante de venta o foto del daño.')
    if not errores:
        nombre, error = guardar_comprobante(archivo, CARPETA_PATRIMONIO, FORMATOS_SUSTENTO)
        if error:
            errores.append(error)
    if errores:
        db.session.rollback()
        for e in errores:
            flash(e, 'danger')
        return render_template('patrimonio/baja_form.html', b=bien, motivos=MOTIVOS_BAJA, valores=request.form)
    try:
        documento = PatDocumento(tipo='baja', archivo=nombre, subido_por_id=g.usuario.id)
        baja = PatBaja(bien=bien, motivo=motivo, sustento=sustento, documento=documento,
                       situacion_anterior=bien.situacion, solicitado_por_id=g.usuario.id,
                       solicitado_por_nombre=g.usuario.nombre_completo)
        db.session.add(baja)
        bien.situacion = 'baja_solicitada'
        registrar_evento(bien, 'baja_solicitada', g.usuario, documento=documento,
                         detalle=f'{MOTIVOS_BAJA[motivo]}. {sustento}'[:300])
        db.session.commit()
    except Exception:
        db.session.rollback()
        _borrar_archivos([nombre])
        raise
    flash('Se envió la solicitud de baja. Debe aprobarla otra persona con rol de administrador.', 'success')
    return redirect(url_for('patrimonio.ver_baja', id=baja.id))


@patrimonio_bp.route('/bajas/<int:id>')
def ver_baja(id):
    return render_template('patrimonio/baja.html', baja=db.get_or_404(PatBaja, id),
                           puede_resolver=g.usuario.rol in ROLES_SELECTOR)


def _pendiente_bloqueada(id):
    """La solicitud y su bien, bloqueados hasta el commit; None si ya se resolvió."""
    baja = PatBaja.query.filter_by(id=id).with_for_update(of=PatBaja).first_or_404()
    if baja.estado != 'pendiente':
        db.session.rollback()
        flash('Esta solicitud ya se resolvió.', 'warning')
        return None
    PatBien.query.filter_by(id=baja.bien_id).with_for_update(of=PatBien).populate_existing().one()
    return baja


def _cerrar(baja, estado, comentario):
    baja.estado = estado
    baja.comentario = comentario or None
    baja.fecha_resolucion = datetime.now()
    baja.resuelto_por_id, baja.resuelto_por_nombre = g.usuario.id, g.usuario.nombre_completo
    detalle = f'{MOTIVOS_BAJA.get(baja.motivo, baja.motivo)}.' + (f' {comentario}' if comentario else '')
    cambios = None
    if estado == 'aprobada':
        baja.bien.situacion = 'baja'
        for m in PatMantenimiento.query.filter_by(bien_id=baja.bien_id, estado='en_curso'):  # ya no va a volver
            m.estado, m.fecha_fin, m.trabajo = 'terminado', datetime.now().date(), 'El bien se dio de baja sin volver.'
            m.cerrado_por_id, m.cerrado_por_nombre = g.usuario.id, g.usuario.nombre_completo
        if baja.bien.responsable:  # deja de estar a cargo de alguien; queda en el historial quién lo tenía
            cambios = [{'campo': 'Responsable', 'antes': baja.bien.responsable.nombre, 'despues': ''}]
            baja.bien.responsable = None
    else:
        baja.bien.situacion = baja.situacion_anterior
    registrar_evento(baja.bien, f'baja_{estado}', g.usuario, detalle=detalle, cambios=cambios)
    db.session.commit()


@patrimonio_bp.route('/bajas/<int:id>/resolver', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def resolver_baja(id):
    volver = redirect(url_for('patrimonio.ver_baja', id=id))
    decision = request.form.get('decision')
    if decision not in ('aprobada', 'rechazada'):
        abort(400)
    baja = _pendiente_bloqueada(id)
    if baja is None:
        return volver
    comentario = _texto('comentario', 200)
    error = None
    if baja.solicitado_por_id == g.usuario.id:
        error = 'No puedes resolver tu propia solicitud: debe hacerlo otra persona.'
    elif comentario is None:
        error = 'El comentario admite hasta 200 caracteres.'
    elif decision == 'rechazada' and not comentario:
        error = 'Escribe por qué se rechaza.'
    if error:
        db.session.rollback()
        flash(error, 'danger')
        return volver
    _cerrar(baja, decision, comentario)
    if decision == 'aprobada':
        flash(f'{baja.bien.codigo} quedó dado de baja. Su ficha y su historial se conservan.', 'success')
    else:
        flash(f'Se rechazó la baja: {baja.bien.codigo} volvió a «{baja.bien.situacion_etiqueta}».', 'info')
    return volver


@patrimonio_bp.route('/bajas/<int:id>/anular', methods=['POST'])
def anular_baja(id):
    """Quien la pidió puede retirarla mientras nadie la resuelva."""
    baja = _pendiente_bloqueada(id)
    if baja is not None:
        if baja.solicitado_por_id != g.usuario.id:
            db.session.rollback()
            abort(403)
        _cerrar(baja, 'anulada', 'La retiró quien la solicitó.')
        flash(f'Se retiró la solicitud: {baja.bien.codigo} volvió a «{baja.bien.situacion_etiqueta}».', 'info')
    return redirect(url_for('patrimonio.ver_baja', id=id))
