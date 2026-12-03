"""Solicitudes de material: el residente de obra pide, logística de obras responde y atiende."""
from datetime import datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy import or_

from models.insumo import Insumo, db
from models.solicitud import ESTADOS_ABIERTOS, ESTADOS_RESPUESTA, ESTADOS_SOLICITUD, Solicitud

solicitudes_bp = Blueprint('solicitudes', __name__)

ROLES_ATIENDEN = {'superadmin', 'administrador', 'jefe_inventario_obras', 'logistica_obras'}


def _query_visibles(usuario):
    """Solicitudes que le corresponden al usuario."""
    q = Solicitud.query
    if usuario.es_residente:
        return q.filter(Solicitud.solicitante_id == usuario.id)
    if usuario.es_almacenero:
        return q.filter(Solicitud.obra == (usuario.ubicacion_asignada or '__ninguna__'))
    return q


def contar_pendientes(usuario):
    """Para logística: pendientes. Para el residente: respuestas nuevas sin ver."""
    if usuario is None:
        return 0
    if usuario.es_residente:
        return _query_visibles(usuario).filter_by(visto_solicitante=False).count()
    if usuario.rol not in ROLES_ATIENDEN:
        return 0
    return _query_visibles(usuario).filter(Solicitud.estado == 'pendiente').count()


def solicitudes_para_salida(usuario):
    """Solicitudes aceptadas que se pueden importar en el formulario de salida."""
    if usuario is None or usuario.rol not in ROLES_ATIENDEN:
        return []
    filas = _query_visibles(usuario).filter_by(estado='aceptada').order_by(Solicitud.fecha.asc()).all()
    return [{
        'id': s.id,
        'numero': s.numero,
        'insumo_id': s.insumo_id,
        'insumo': s.insumo.nombre if s.insumo else '',
        'cantidad': s.cantidad,
        'obra': s.obra,
        'solicitante': s.solicitante.nombre_completo if s.solicitante else '',
        'mensaje': s.mensaje or '',
        'motivo': s.motivo or '',
    } for s in filas]


def marcar_atendida(solicitud_id, movimiento, usuario):
    """Se llama al registrar la salida importada desde una solicitud."""
    s = db.session.get(Solicitud, solicitud_id) if solicitud_id else None
    if s is None or s.estado != 'aceptada' or s.insumo_id != movimiento.insumo_id:
        return None
    s.estado = 'atendida'
    s.movimiento = movimiento
    s.respondido_por_id = usuario.id
    s.fecha_respuesta = datetime.now()
    nota = f'Entregado con vale {movimiento.documento}: {movimiento.cantidad} {s.insumo.unidad if s.insumo else ""}.'
    s.respuesta = f'{s.respuesta}\n{nota}' if s.respuesta else nota
    s.visto_solicitante = False
    return s


@solicitudes_bp.route('/solicitudes', methods=['GET', 'POST'])
def bandeja():
    usuario = g.usuario
    es_solicitante = usuario.es_residente
    if not es_solicitante and usuario.rol not in ROLES_ATIENDEN:
        abort(403)

    if request.method == 'POST':
        if not es_solicitante:
            abort(403)
        insumo = Insumo.activos().filter(Insumo.id == int(request.form.get('insumo_id') or 0)).first()
        try:
            cantidad = int(request.form.get('cantidad') or 0)
        except ValueError:
            cantidad = 0
        # El residente siempre pide para la obra a la que está asignado
        obra = usuario.ubicacion_asignada or ''
        mensaje = (request.form.get('mensaje') or '').strip()[:1000]
        motivo = (request.form.get('motivo') or '').strip()
        from models.insumo import obtener_datos_catalogos
        cats = obtener_datos_catalogos()
        if insumo is None:
            flash('Selecciona el material o equipo que necesitas.', 'danger')
        elif cantidad <= 0:
            flash('Indica una cantidad mayor a cero.', 'danger')
        elif cantidad > insumo.max_cantidad:
            flash(f'La cantidad máxima por solicitud para {insumo.nombre} es {insumo.max_cantidad:,}.', 'danger')
        elif not obra:
            flash('No tienes una obra asignada; pide al administrador que te asigne una.', 'danger')
        elif motivo not in cats['motivos_salida']:
            flash('Selecciona el motivo de la solicitud.', 'danger')
        else:
            s = Solicitud(solicitante_id=usuario.id, insumo_id=insumo.id, cantidad=cantidad, obra=obra,
                          motivo=motivo, mensaje=mensaje)
            db.session.add(s)
            db.session.commit()
            flash(f'Solicitud {s.numero} enviada: {cantidad} {insumo.unidad} de {insumo.nombre} para {obra}.', 'success')
        return redirect(url_for('solicitudes.bandeja'))

    estado = request.args.get('estado') or ''
    q = (request.args.get('q') or '').strip()
    consulta = _query_visibles(usuario).join(Insumo)
    if estado in ESTADOS_SOLICITUD:
        consulta = consulta.filter(Solicitud.estado == estado)
    if q:
        patron = f'%{q}%'
        consulta = consulta.filter(or_(Insumo.nombre.ilike(patron), Insumo.codigo.ilike(patron), Solicitud.obra.ilike(patron)))
    todas = consulta.order_by(Solicitud.fecha.desc()).limit(300).all()
    if es_solicitante:
        pendientes, solicitudes = [], todas
    else:
        # Las nuevas (pendientes) van arriba; las ya gestionadas pasan a la lista inferior
        pendientes = [s for s in todas if s.estado == 'pendiente']
        solicitudes = [s for s in todas if s.estado != 'pendiente']
    nuevas = set()
    if es_solicitante:
        nuevas = {s.id for s in solicitudes if not s.visto_solicitante}
        if nuevas:
            Solicitud.query.filter(Solicitud.id.in_(nuevas)).update({'visto_solicitante': True}, synchronize_session=False)
            db.session.commit()

    insumos = Insumo.activos().order_by(Insumo.categoria.asc(), Insumo.nombre.asc()).all() if es_solicitante else []
    return render_template(
        'solicitudes.html',
        solicitudes=solicitudes,
        pendientes=pendientes,
        nuevas=nuevas,
        es_solicitante=es_solicitante,
        insumos=insumos,
        estados=ESTADOS_SOLICITUD,
        filtro_estado=estado,
        filtro_q=q,
        preseleccion=request.args.get('insumo', type=int),
    )


@solicitudes_bp.route('/solicitudes/<int:id>/responder', methods=['POST'])
def responder(id):
    usuario = g.usuario
    if usuario.rol not in ROLES_ATIENDEN:
        abort(403)
    s = _query_visibles(usuario).filter(Solicitud.id == id).first_or_404()
    estado = request.form.get('estado')
    if s.estado not in ESTADOS_ABIERTOS:
        flash(f'La solicitud {s.numero} ya está {s.estado_etiqueta.lower()} y no se puede cambiar.', 'warning')
    elif estado not in ESTADOS_RESPUESTA:
        flash('Elige si la solicitud queda aceptada, en espera o negada.', 'danger')
    else:
        s.estado = estado
        s.respuesta = (request.form.get('respuesta') or '').strip()[:1000] or None
        s.respondido_por_id = usuario.id
        s.fecha_respuesta = datetime.now()
        s.visto_solicitante = False
        db.session.commit()
        flash(f'Solicitud {s.numero} marcada como {s.estado_etiqueta.lower()}.', 'success')
    return redirect(request.form.get('next') or url_for('solicitudes.bandeja'))
