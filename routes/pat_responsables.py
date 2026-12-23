"""Patrimonio: entrega, devolución y traslado de bienes con acta en PDF.

Las rutas van en el mismo blueprint de Patrimonio, así que comparten su control de acceso.
"""
from datetime import date, timedelta

from flask import abort, flash, g, jsonify, make_response, redirect, render_template, request, url_for
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from models.insumo import db
from models.patrimonio import (
    CARPETA_PATRIMONIO, CONDICIONES, SITUACIONES, PatActa, PatActaBien, PatBien, PatDocumento, PatEvento, PatTrabajador,
    PatUbicacion, registrar_evento)
from routes.acta_pdf import pdf_acta
from routes.comprobantes import guardar_comprobante
from routes.patrimonio import _borrar_archivos, _codigo_leido, _texto, patrimonio_bp

MAX_BIENES_POR_ACTA = 100
DIAS_ATRAS_PERMITIDOS = 366  # entregas antiguas que se registran tarde
FORMATOS_ACTA = ('pdf', 'jpg', 'jpeg', 'png', 'webp')


# ---------- Entregas ----------

def _resumen_bien(bien):
    """Datos para la lista de la entrega; error si no se puede entregar."""
    error = None
    if bien.situacion == 'baja':
        error = 'está dado de baja'
    elif bien.situacion == 'baja_solicitada':
        error = 'tiene una baja por resolver'
    elif bien.situacion == 'mantenimiento':
        error = 'está en mantenimiento'
    elif bien.responsable_id:
        error = f'ya está a cargo de {bien.responsable.nombre}'
    return {'id': bien.id, 'codigo': bien.codigo, 'nombre': bien.nombre, 'serie': bien.serie or '',
            'detalle': ' '.join(x for x in (bien.marca, bien.modelo) if x), 'condicion': bien.condicion,
            'ubicacion': bien.ubicacion.etiqueta, 'error': f'{bien.codigo} {error}.' if error else None}


@patrimonio_bp.route('/entregas/bien')
def bien_para_entrega():
    """Busca un bien por código, serie o código anterior (lector, cámara o escrito)."""
    codigo = _codigo_leido(request.args.get('codigo'))
    if not codigo:
        return jsonify(error='Escribe o escanea un código.'), 400
    bien = PatBien.query.filter_by(codigo=codigo).first()
    if bien is None:
        encontrados = PatBien.query.filter(or_(PatBien.serie == codigo,
                                               func.upper(PatBien.codigo_anterior) == codigo)).limit(2).all()
        if len(encontrados) > 1:
            return jsonify(error=f'Hay varios bienes con «{codigo}». Usa su código PAT.'), 404
        bien = encontrados[0] if encontrados else None
    if bien is None:
        return jsonify(error=f'No hay ningún bien con el código o la serie «{codigo}».'), 404
    return jsonify(_resumen_bien(bien))


def _estado(bien):
    return {'responsable_id': bien.responsable_id, 'ubicacion_id': bien.ubicacion_id,
            'situacion': bien.situacion, 'condicion': bien.condicion}


def _buscar_bienes(consulta, texto, limite=8):
    """Bienes de la consulta cuyo código, nombre, marca, modelo o serie contienen todas las palabras."""
    for palabra in texto.split()[:5]:
        patron = f'%{palabra}%'
        consulta = consulta.filter(or_(*(c.ilike(patron) for c in (
            PatBien.codigo, PatBien.nombre, PatBien.marca, PatBien.modelo, PatBien.serie, PatBien.codigo_anterior))))
    return [_resumen_bien(b) for b in consulta.order_by(PatBien.codigo).limit(limite)]


def _texto_busqueda():
    return ' '.join((request.args.get('q') or '').split())[:80]


@patrimonio_bp.route('/entregas/buscar')
def buscar_para_entrega():
    """Sugerencias mientras se escribe: solo bienes que se pueden entregar."""
    texto = _texto_busqueda()
    if len(texto) < 2:
        return jsonify([])
    return jsonify(_buscar_bienes(PatBien.query.filter(
        PatBien.responsable_id.is_(None), PatBien.situacion == 'disponible'), texto))


def _ubicaciones():
    return PatUbicacion.query.filter_by(activa=True).order_by(PatUbicacion.nombre, PatUbicacion.area).all()


def _autorizan():
    return PatTrabajador.query.filter_by(activo=True).order_by(PatTrabajador.nombre).all()


def _leer_autorizacion(errores):
    """Quién autoriza y el documento relacionado, opcionales. Devuelve los datos para el acta."""
    datos = {'documento_relacionado': _texto('documento', 80)}
    if datos['documento_relacionado'] is None:
        errores.append('El documento relacionado admite hasta 80 caracteres.')
    datos['documento_relacionado'] = datos['documento_relacionado'] or None
    if request.form.get('autoriza'):
        persona = db.session.get(PatTrabajador, request.form.get('autoriza', 0, type=int))
        if persona is None or not persona.activo:
            errores.append('La persona que autoriza no existe o está inactiva.')
        else:
            datos.update(autoriza_nombre=persona.nombre, autoriza_dni=persona.dni, autoriza_cargo=persona.cargo)
    return datos


def _mostrar_entrega(valores, bienes):
    return render_template(
        'patrimonio/entrega_form.html', valores=valores, bienes=[_resumen_bien(b) for b in bienes],
        trabajadores=_autorizan(), autorizan=_autorizan(),
        ubicaciones=_ubicaciones(), hoy=date.today().isoformat(), max_bienes=MAX_BIENES_POR_ACTA,
        minimo=(date.today() - timedelta(days=DIAS_ATRAS_PERMITIDOS)).isoformat(),
    )


def _siguiente_numero():
    return (db.session.query(func.max(PatActa.numero)).scalar() or 0) + 1


def _leer_comunes(errores):
    """Ubicación, fecha y observaciones: iguales en entregas, devoluciones y traslados."""
    ubicacion = None
    if request.form.get('ubicacion'):
        ubicacion = db.session.get(PatUbicacion, request.form.get('ubicacion', 0, type=int))
        if ubicacion is None or not ubicacion.activa:
            errores.append('La ubicación elegida no existe o está inactiva.')
    try:
        fecha = date.fromisoformat(request.form.get('fecha', ''))
        if not date.today() - timedelta(days=DIAS_ATRAS_PERMITIDOS) <= fecha <= date.today():
            errores.append('La fecha no puede ser futura ni de hace más de un año.')
    except ValueError:
        fecha = None
        errores.append('Indica la fecha.')
    observaciones = (request.form.get('observaciones') or '').strip()
    if len(observaciones) > 1000:
        errores.append('Las observaciones admiten hasta 1000 caracteres.')
    return ubicacion, fecha, observaciones


@patrimonio_bp.route('/entregas/nueva', methods=['GET', 'POST'])
def nueva_entrega():
    if request.method == 'GET':
        ids = [i for i in request.args.getlist('bien', type=int)][:MAX_BIENES_POR_ACTA]
        bienes = PatBien.query.filter(PatBien.id.in_(ids)).order_by(PatBien.codigo).all() if ids else []
        return _mostrar_entrega(request.args, bienes)

    errores = []
    ids = list(dict.fromkeys(request.form.getlist('bien', type=int)))  # sin repetidos, en el orden elegido
    trabajador = db.session.get(PatTrabajador, request.form.get('trabajador', 0, type=int))
    if trabajador is None or not trabajador.activo:
        errores.append('Elige a la persona que recibe los bienes.')
    if not ids:
        errores.append('Agrega al menos un bien.')
    elif len(ids) > MAX_BIENES_POR_ACTA:
        errores.append(f'Un acta admite hasta {MAX_BIENES_POR_ACTA} bienes.')
        ids = ids[:MAX_BIENES_POR_ACTA]
    ubicacion, fecha, observaciones = _leer_comunes(errores)
    autorizacion = _leer_autorizacion(errores)

    # Bloqueados hasta el commit: dos personas no entregan el mismo bien a la vez
    bienes = {b.id: b for b in PatBien.query.filter(PatBien.id.in_(ids)).with_for_update(of=PatBien).all()} if ids else {}
    if len(bienes) < len(ids):
        errores.append('Uno de los bienes ya no existe. Revisa la lista.')
    ordenados = [bienes[i] for i in ids if i in bienes]
    errores += [r['error'] for r in map(_resumen_bien, ordenados) if r['error']]

    if errores:
        db.session.rollback()
        for e in errores:
            flash(e, 'danger')
        return _mostrar_entrega(request.form, ordenados)

    acta = PatActa(numero=_siguiente_numero(), tipo='entrega', trabajador=trabajador, ubicacion=ubicacion,
                   fecha=fecha, observaciones=observaciones or None, trabajador_nombre=trabajador.nombre,
                   trabajador_dni=trabajador.dni, trabajador_cargo=trabajador.cargo, trabajador_area=trabajador.area,
                   creado_por_id=g.usuario.id, creado_por_nombre=g.usuario.nombre_completo, **autorizacion)
    db.session.add(acta)
    for orden, bien in enumerate(ordenados, 1):
        acta.detalle.append(PatActaBien(bien=bien, orden=orden, condicion=bien.condicion, valor=bien.costo,
                                        ubicacion=(ubicacion or bien.ubicacion).etiqueta, antes=_estado(bien)))
        cambios = [{'campo': 'Responsable', 'antes': '', 'despues': trabajador.nombre},
                   {'campo': 'Situación', 'antes': bien.situacion_etiqueta, 'despues': 'Asignado'}]
        if ubicacion and ubicacion.id != bien.ubicacion_id:
            cambios.append({'campo': 'Ubicación', 'antes': bien.ubicacion.etiqueta, 'despues': ubicacion.etiqueta})
            bien.ubicacion = ubicacion
        bien.responsable = trabajador
        bien.situacion = 'asignado'
        registrar_evento(bien, 'entrega', g.usuario, cambios=cambios,
                         detalle=f'Acta de entrega N° {acta.numero_texto} del {fecha.strftime("%d/%m/%Y")}.')
    try:
        db.session.commit()
    except IntegrityError:  # otra entrega tomó el mismo número al mismo tiempo
        db.session.rollback()
        flash('Otra entrega se guardó al mismo tiempo. Vuelve a presionar «Registrar entrega».', 'warning')
        return _mostrar_entrega(request.form, PatBien.query.filter(PatBien.id.in_(ids)).all())
    flash(f'Se registró el acta N° {acta.numero_texto}: {len(ordenados)} bien(es) a cargo de {trabajador.nombre}. '
          'Imprímela y hazla firmar.', 'success')
    return redirect(url_for('patrimonio.ver_acta', id=acta.id))


# ---------- Devoluciones y traslados ----------

def _puede_moverse(bien, tipo):
    if tipo == 'devolucion':
        return bien.situacion == 'asignado' and bien.responsable_id is not None
    return bien.situacion in ('disponible', 'asignado')


def _mostrar_movimiento(tipo, bienes, marcados, valores):
    """bienes: los que se pueden elegir (todos del mismo responsable, o un bien sin responsable)."""
    responsable = bienes[0].responsable
    trabajadores = []
    if tipo == 'traslado' and responsable:
        trabajadores = PatTrabajador.query.filter(
            PatTrabajador.activo, PatTrabajador.id != responsable.id).order_by(PatTrabajador.nombre).all()
    return render_template(
        'patrimonio/movimiento_form.html', tipo=tipo, bienes=bienes, marcados=marcados, valores=valores,
        responsable=responsable, trabajadores=trabajadores, autorizan=_autorizan(), condiciones=CONDICIONES, ubicaciones=_ubicaciones(),
        hoy=date.today().isoformat(), minimo=(date.today() - timedelta(days=DIAS_ATRAS_PERMITIDOS)).isoformat(),
    )


def _elegir_movimiento(tipo):
    """Formulario vacío: con los bienes de una persona (?trabajador=) o con uno solo (?bien=)."""
    if request.args.get('trabajador'):
        persona = db.get_or_404(PatTrabajador, request.args.get('trabajador', 0, type=int))
        bienes, marcados = [b for b in persona.bienes if _puede_moverse(b, tipo)], set()
        volver = url_for('patrimonio.ver_trabajador', id=persona.id)
    else:
        bien = db.get_or_404(PatBien, request.args.get('bien', 0, type=int))
        bienes, marcados = [bien] if _puede_moverse(bien, tipo) else [], {bien.id}
        volver = url_for('patrimonio.ver_bien', id=bien.id)
    if not bienes:
        flash('No hay bienes que se puedan ' + ('devolver.' if tipo == 'devolucion' else 'trasladar.'), 'warning')
        return redirect(volver)
    return _mostrar_movimiento(tipo, bienes, marcados, {})


def _errores_traslado(bienes, origen_id, nuevo, ubicacion):
    if nuevo and not origen_id:
        return ['El bien no tiene responsable: usa «Entregar» para asignarlo.']
    if nuevo and nuevo.id == origen_id:
        return [f'{nuevo.nombre} ya es responsable de estos bienes.']
    if not nuevo and not ubicacion:
        return ['Elige la nueva ubicación' + (', la nueva persona o ambas.' if origen_id else '.')]
    if not nuevo and bienes and all(b.ubicacion_id == ubicacion.id for b in bienes):
        return [f'Los bienes elegidos ya están en {ubicacion.etiqueta}.']
    return []


@patrimonio_bp.route('/movimientos/<tipo>', methods=['GET', 'POST'])
def movimiento(tipo):
    """Devolución (el bien vuelve a quedar disponible) o traslado (otra ubicación, otro responsable o ambos)."""
    if tipo not in ('devolucion', 'traslado'):
        abort(404)
    if request.method == 'GET':
        return _elegir_movimiento(tipo)

    errores = []
    ids = list(dict.fromkeys(request.form.getlist('bien', type=int)))
    origen_id = request.form.get('origen', type=int)  # responsable que se vio en pantalla; vacío: ninguno
    if not ids:
        errores.append('Marca al menos un bien.')
    elif len(ids) > MAX_BIENES_POR_ACTA:
        errores.append(f'Un acta admite hasta {MAX_BIENES_POR_ACTA} bienes.')
    ubicacion, fecha, observaciones = _leer_comunes(errores)
    autorizacion = _leer_autorizacion(errores)
    motivo = _texto('motivo', 200)
    if motivo is None:
        errores.append('El motivo admite hasta 200 caracteres.')
    elif tipo == 'traslado' and not motivo:
        errores.append('Escribe el motivo del traslado.')
    nuevo = None
    if tipo == 'traslado' and request.form.get('trabajador'):
        nuevo = db.session.get(PatTrabajador, request.form.get('trabajador', 0, type=int))
        if nuevo is None or not nuevo.activo:
            errores.append('La persona elegida no existe o está inactiva.')

    # Bloqueados hasta el commit y en orden fijo, para que dos movimientos a la vez no se crucen
    bienes = (PatBien.query.filter(PatBien.id.in_(ids)).order_by(PatBien.id)
              .with_for_update(of=PatBien).all()) if ids else []
    if len(bienes) < len(ids) or any(b.responsable_id != origen_id or not _puede_moverse(b, tipo) for b in bienes):
        db.session.rollback()
        flash('Alguno de los bienes cambió mientras llenabas el formulario. Revisa su situación actual.', 'warning')
        if origen_id and db.session.get(PatTrabajador, origen_id):
            return redirect(url_for('patrimonio.ver_trabajador', id=origen_id))
        return redirect(url_for('patrimonio.bienes'))
    bienes.sort(key=lambda b: b.codigo)

    condiciones = {b.id: request.form.get(f'condicion_{b.id}', b.condicion) for b in bienes}
    if any(c not in CONDICIONES for c in condiciones.values()):
        errores.append('Elige una condición válida para cada bien.')
    if tipo == 'traslado' and not errores:
        errores += _errores_traslado(bienes, origen_id, nuevo, ubicacion)
    if fecha and bienes:
        ultima = (db.session.query(func.max(PatActa.fecha)).join(PatActaBien, PatActaBien.acta_id == PatActa.id)
                  .filter(PatActaBien.bien_id.in_(ids)).scalar())
        if ultima and fecha < ultima:
            errores.append('La fecha no puede ser anterior a la última acta de estos bienes '
                           f'({ultima.strftime("%d/%m/%Y")}).')
    if errores:
        db.session.rollback()
        for e in errores:
            flash(e, 'danger')
        origen = db.session.get(PatTrabajador, origen_id) if origen_id else None
        elegibles = [b for b in origen.bienes if _puede_moverse(b, tipo)] if origen else bienes
        if not elegibles:
            return redirect(url_for('patrimonio.bienes'))
        return _mostrar_movimiento(tipo, elegibles, set(ids), request.form)

    acta, origen = None, bienes[0].responsable
    if tipo == 'devolucion' or nuevo:  # cambiar solo de lugar no necesita firma
        firmante = nuevo or origen
        acta = PatActa(numero=_siguiente_numero(), tipo=tipo, trabajador=firmante, ubicacion=ubicacion, fecha=fecha,
                       motivo=motivo or None, observaciones=observaciones or None, trabajador_nombre=firmante.nombre,
                       trabajador_dni=firmante.dni, trabajador_cargo=firmante.cargo, trabajador_area=firmante.area,
                       creado_por_id=g.usuario.id, creado_por_nombre=g.usuario.nombre_completo, **autorizacion)
        if nuevo:
            acta.origen, acta.origen_nombre, acta.origen_dni = origen, origen.nombre, origen.dni
            acta.origen_cargo = origen.cargo
        db.session.add(acta)
        detalle = f'Acta de {acta.tipo_etiqueta.lower()} N° {acta.numero_texto} del {fecha.strftime("%d/%m/%Y")}.'
    else:
        detalle = f'Traslado del {fecha.strftime("%d/%m/%Y")}.'
    if motivo:
        detalle += f' Motivo: {motivo}'

    for orden, bien in enumerate(bienes, 1):
        condicion, cambios = condiciones[bien.id], []
        if acta:
            acta.detalle.append(PatActaBien(bien=bien, orden=orden, condicion=condicion, valor=bien.costo,
                                            ubicacion=(ubicacion or bien.ubicacion).etiqueta, antes=_estado(bien)))
            cambios.append({'campo': 'Responsable', 'antes': origen.nombre, 'despues': nuevo.nombre if nuevo else ''})
            bien.responsable = nuevo
        if tipo == 'devolucion':
            cambios.append({'campo': 'Situación', 'antes': bien.situacion_etiqueta, 'despues': 'Disponible'})
            bien.situacion = 'disponible'
        if ubicacion and ubicacion.id != bien.ubicacion_id:
            cambios.append({'campo': 'Ubicación', 'antes': bien.ubicacion.etiqueta, 'despues': ubicacion.etiqueta})
            bien.ubicacion = ubicacion
        if condicion != bien.condicion:
            cambios.append({'campo': 'Condición', 'antes': bien.condicion, 'despues': condicion})
            bien.condicion = condicion
        if cambios:
            registrar_evento(bien, tipo, g.usuario, cambios=cambios, detalle=detalle)
    try:
        db.session.commit()
    except IntegrityError:  # otra acta tomó el mismo número al mismo tiempo
        db.session.rollback()
        flash('Otra acta se guardó al mismo tiempo. Vuelve a registrarlo.', 'warning')
        return redirect(url_for('patrimonio.movimiento', tipo=tipo, trabajador=origen_id))
    if acta:
        flash(f'Se registró el acta de {acta.tipo_etiqueta.lower()} N° {acta.numero_texto} con {len(bienes)} bien(es). '
              'Imprímela y hazla firmar.', 'success')
        return redirect(url_for('patrimonio.ver_acta', id=acta.id))
    flash(f'Traslado a {ubicacion.etiqueta} registrado en el historial.', 'success')
    if len(bienes) > 1:
        return redirect(url_for('patrimonio.ver_trabajador', id=origen_id) if origen_id
                        else url_for('patrimonio.bienes'))
    return redirect(url_for('patrimonio.ver_bien', id=bienes[0].id))


@patrimonio_bp.route('/actas/<int:id>/firmada', methods=['POST'])
def subir_acta_firmada(id):
    """Adjunta el acta firmada. Si ya había una, la anterior sigue en el historial de los bienes."""
    volver = redirect(url_for('patrimonio.ver_acta', id=id))
    acta = PatActa.query.filter_by(id=id).with_for_update(of=PatActa).first_or_404()
    archivo = request.files.get('archivo')
    if archivo is None or not archivo.filename:
        db.session.rollback()
        flash('Elige la foto o el PDF del acta firmada.', 'danger')
        return volver
    nombre, error = guardar_comprobante(archivo, CARPETA_PATRIMONIO, FORMATOS_ACTA)
    if error:
        db.session.rollback()
        flash(error, 'danger')
        return volver
    try:
        nota = ' (reemplaza al archivo anterior).' if acta.firmada_id else '.'
        documento = PatDocumento(tipo='acta', archivo=nombre, subido_por_id=g.usuario.id)
        acta.firmada = documento
        for d in acta.detalle:
            registrar_evento(d.bien, 'acta_firmada', g.usuario, documento=documento,
                             detalle=f'Acta de {acta.tipo_etiqueta.lower()} N° {acta.numero_texto}{nota}')
        db.session.commit()
    except Exception:
        db.session.rollback()
        _borrar_archivos([nombre])
        raise
    flash('Se guardó el acta firmada.', 'success')
    return volver


# ---------- Actas ----------

@patrimonio_bp.route('/actas')
def actas():
    pagina = max(request.args.get('pagina', 1, type=int), 1)
    sin_firma = PatActa.query.filter(PatActa.firmada_id.is_(None))
    solo_pendientes = request.args.get('ver') == 'pendientes'
    lista = (sin_firma if solo_pendientes else PatActa.query).order_by(PatActa.numero.desc()).paginate(
        page=pagina, per_page=50, error_out=False)
    return render_template('patrimonio/actas.html', lista=lista, pendientes=sin_firma.count(),
                           solo_pendientes=solo_pendientes)


@patrimonio_bp.route('/actas/<int:id>')
def ver_acta(id):
    return render_template('patrimonio/acta.html', a=db.get_or_404(PatActa, id))


@patrimonio_bp.route('/actas/<int:id>/pdf')
def acta_pdf(id):
    acta = db.get_or_404(PatActa, id)
    respuesta = make_response(pdf_acta(acta))
    respuesta.headers['Content-Type'] = 'application/pdf'
    respuesta.headers['Content-Disposition'] = f'inline; filename="Acta {acta.numero_texto}.pdf"'
    return respuesta


@patrimonio_bp.route('/actas/bien/<int:id>')
def ultima_acta_bien(id):
    """Acta de la entrega vigente de un bien (desde su ficha)."""
    detalle = (PatActaBien.query.join(PatActa).filter(PatActaBien.bien_id == id, PatActa.tipo != 'devolucion')
               .order_by(PatActa.numero.desc()).first())
    if detalle is None:
        abort(404)
    return redirect(url_for('patrimonio.ver_acta', id=detalle.acta_id))


# ---------- Corregir o eliminar un acta antes de firmarla ----------

def _despues(acta):
    """(responsable, situación) en que el acta dejó a sus bienes."""
    return (None, 'disponible') if acta.tipo == 'devolucion' else (acta.trabajador_id, 'asignado')


def _antes(acta, d):
    """Cómo estaba el bien antes del acta. En actas antiguas se deduce de su historial."""
    if d.antes:
        return d.antes
    evento = (PatEvento.query.filter(PatEvento.bien_id == d.bien_id, PatEvento.tipo == acta.tipo,
                                     PatEvento.detalle.like(f'%N° {acta.numero_texto} %'))
              .order_by(PatEvento.id.desc()).first())
    cambios = {c['campo']: c['antes'] for c in (evento.cambios or [])} if evento else {}
    situacion = next((k for k, (etiqueta, _) in SITUACIONES.items() if etiqueta == cambios.get('Situación')),
                     {'entrega': 'disponible', 'devolucion': 'asignado'}.get(acta.tipo, d.bien.situacion))
    ubicacion = next((u.id for u in PatUbicacion.query.all() if u.etiqueta == cambios.get('Ubicación')),
                     d.bien.ubicacion_id)
    return {'responsable_id': {'entrega': None, 'devolucion': acta.trabajador_id}.get(acta.tipo, acta.origen_id),
            'ubicacion_id': ubicacion, 'situacion': situacion, 'condicion': cambios.get('Condición', d.bien.condicion)}


def _no_se_puede_quitar(acta, d):
    """Motivo por el que el bien no puede volver a como estaba, o None."""
    posterior = (db.session.query(PatActa.numero).join(PatActaBien, PatActaBien.acta_id == PatActa.id)
                 .filter(PatActaBien.bien_id == d.bien_id, PatActa.numero > acta.numero).first())
    if posterior:
        return f'{d.bien.codigo} ya está en el acta N° {posterior[0]:06d}, posterior a esta.'
    if (d.bien.responsable_id, d.bien.situacion) != _despues(acta):
        return f'{d.bien.codigo} cambió después del acta (ahora: {d.bien.situacion_etiqueta.lower()}).'
    return None


def _nombre_trabajador(tid):
    persona = db.session.get(PatTrabajador, tid) if tid else None
    return persona.nombre if persona else ''


def _deshacer(acta, d, detalle):
    """Devuelve el bien a como estaba antes del acta y lo anota en su historial."""
    bien, antes, cambios = d.bien, _antes(acta, d), []
    if bien.responsable_id != antes['responsable_id']:
        cambios.append({'campo': 'Responsable', 'antes': bien.responsable.nombre if bien.responsable else '',
                        'despues': _nombre_trabajador(antes['responsable_id'])})
        bien.responsable = db.session.get(PatTrabajador, antes['responsable_id']) if antes['responsable_id'] else None
    if bien.situacion != antes['situacion']:
        cambios.append({'campo': 'Situación', 'antes': bien.situacion_etiqueta,
                        'despues': SITUACIONES.get(antes['situacion'], (antes['situacion'],))[0]})
        bien.situacion = antes['situacion']
    # Ubicación y condición vuelven solo si el acta las cambió y nadie las tocó después
    ubicacion = db.session.get(PatUbicacion, antes['ubicacion_id']) if antes['ubicacion_id'] else None
    if acta.ubicacion_id and bien.ubicacion_id == acta.ubicacion_id and ubicacion and ubicacion.id != bien.ubicacion_id:
        cambios.append({'campo': 'Ubicación', 'antes': bien.ubicacion.etiqueta, 'despues': ubicacion.etiqueta})
        bien.ubicacion = ubicacion
    if bien.condicion == d.condicion and antes['condicion'] in CONDICIONES and antes['condicion'] != bien.condicion:
        cambios.append({'campo': 'Condición', 'antes': bien.condicion, 'despues': antes['condicion']})
        bien.condicion = antes['condicion']
    registrar_evento(bien, 'acta_corregida', g.usuario, cambios=cambios or None, detalle=detalle)


def _no_se_puede_agregar(acta, bien):
    if acta.tipo == 'entrega':
        return _resumen_bien(bien)['error']
    tenia = acta.trabajador_id if acta.tipo == 'devolucion' else acta.origen_id
    if bien.situacion != 'asignado' or bien.responsable_id != tenia:
        nombre = acta.trabajador_nombre if acta.tipo == 'devolucion' else acta.origen_nombre
        return f'{bien.codigo} no está a cargo de {nombre}.'
    return None


def _agregar(acta, bien, orden):
    """Aplica el acta a un bien nuevo en ella, igual que al registrarla."""
    acta.detalle.append(PatActaBien(bien=bien, orden=orden, condicion=bien.condicion, valor=bien.costo,
                                    ubicacion=(acta.ubicacion or bien.ubicacion).etiqueta, antes=_estado(bien)))
    responsable_id, situacion = _despues(acta)
    cambios = [{'campo': 'Responsable', 'antes': bien.responsable.nombre if bien.responsable else '',
                'despues': _nombre_trabajador(responsable_id)}]
    if bien.situacion != situacion:
        cambios.append({'campo': 'Situación', 'antes': bien.situacion_etiqueta, 'despues': SITUACIONES[situacion][0]})
    if acta.ubicacion and acta.ubicacion_id != bien.ubicacion_id:
        cambios.append({'campo': 'Ubicación', 'antes': bien.ubicacion.etiqueta, 'despues': acta.ubicacion.etiqueta})
        bien.ubicacion = acta.ubicacion
    bien.responsable = db.session.get(PatTrabajador, responsable_id) if responsable_id else None
    bien.situacion = situacion
    registrar_evento(bien, acta.tipo, g.usuario, cambios=cambios,
                     detalle=f'Agregado al acta de {acta.tipo_etiqueta.lower()} N° {acta.numero_texto} antes de firmarla.')


def _acta_sin_firmar(id):
    acta = PatActa.query.filter_by(id=id).with_for_update(of=PatActa).first_or_404()
    if acta.firmada_id:
        db.session.rollback()
        flash('Esta acta ya está firmada: no se puede cambiar. Si hubo un error, registra una devolución o un traslado.',
              'warning')
        return None
    return acta


def _candidatos(acta):
    """Bienes que se pueden sumar al acta: los disponibles en una entrega; los de la persona en las demás."""
    if acta.tipo == 'entrega':
        return PatBien.query.filter(PatBien.responsable_id.is_(None), PatBien.situacion == 'disponible')
    tenia = acta.trabajador_id if acta.tipo == 'devolucion' else acta.origen_id
    return PatBien.query.filter(PatBien.responsable_id == tenia, PatBien.situacion == 'asignado')


@patrimonio_bp.route('/actas/<int:id>/buscar')
def buscar_para_acta(id):
    acta = db.get_or_404(PatActa, id)
    texto = _texto_busqueda()
    if len(texto) < 2 and acta.tipo == 'entrega':
        return jsonify([])
    return jsonify(_buscar_bienes(_candidatos(acta), texto, limite=8 if texto else MAX_BIENES_POR_ACTA))


def _mostrar_edicion(acta, valores, bienes):
    elegidos = {b.id for b in bienes}
    otros = [] if acta.tipo == 'entrega' else [  # en devoluciones y traslados: los demás bienes de esa persona
        _resumen_bien(b) | {'error': None} for b in _candidatos(acta).order_by(PatBien.codigo) if b.id not in elegidos]
    return render_template(
        'patrimonio/acta_editar.html', a=acta, valores=valores, autorizan=_autorizan(), otros=otros,
        bienes=[dict(_resumen_bien(b), error=None) for b in bienes], max_bienes=MAX_BIENES_POR_ACTA,
        hoy=date.today().isoformat(), minimo=(date.today() - timedelta(days=DIAS_ATRAS_PERMITIDOS)).isoformat())


@patrimonio_bp.route('/actas/<int:id>/editar', methods=['GET', 'POST'])
def editar_acta(id):
    """Antes de la firma: corregir datos, quitar bienes (vuelven a como estaban) y agregar otros."""
    if request.method == 'GET':
        acta = db.get_or_404(PatActa, id)
        if acta.firmada_id:
            flash('Esta acta ya está firmada: no se puede cambiar.', 'warning')
            return redirect(url_for('patrimonio.ver_acta', id=id))
        autoriza = next((t.id for t in _autorizan() if t.nombre == acta.autoriza_nombre), '')
        valores = {'fecha': acta.fecha.isoformat(), 'observaciones': acta.observaciones or '', 'motivo': acta.motivo or '',
                   'documento': acta.documento_relacionado or '', 'autoriza': autoriza}
        return _mostrar_edicion(acta, valores, [d.bien for d in acta.detalle])

    acta = _acta_sin_firmar(id)
    if acta is None:
        return redirect(url_for('patrimonio.ver_acta', id=id))
    errores = []
    ids = list(dict.fromkeys(request.form.getlist('bien', type=int)))
    if not ids:
        errores.append('Deja al menos un bien. Si no va ninguno, usa «Eliminar acta».')
    elif len(ids) > MAX_BIENES_POR_ACTA:
        errores.append(f'Un acta admite hasta {MAX_BIENES_POR_ACTA} bienes.')
    _, fecha, observaciones = _leer_comunes(errores)
    autorizacion = _leer_autorizacion(errores)
    motivo = acta.motivo
    if acta.tipo != 'entrega':
        motivo = _texto('motivo', 200)
        if motivo is None:
            errores.append('El motivo admite hasta 200 caracteres.')
        elif acta.tipo == 'traslado' and not motivo:
            errores.append('Escribe el motivo del traslado.')

    actuales = {d.bien_id: d for d in acta.detalle}
    todos = set(ids) | set(actuales)
    bienes = {b.id: b for b in PatBien.query.filter(PatBien.id.in_(todos)).order_by(PatBien.id)
              .with_for_update(of=PatBien).all()} if todos else {}
    quitar = [d for bid, d in actuales.items() if bid not in ids]
    nuevos = [bienes[i] for i in ids if i not in actuales and i in bienes]
    if len(nuevos) < len([i for i in ids if i not in actuales]):
        errores.append('Uno de los bienes ya no existe. Revisa la lista.')
    errores += [e for e in map(lambda d: _no_se_puede_quitar(acta, d), quitar) if e]
    errores += [e for e in map(lambda b: _no_se_puede_agregar(acta, b), nuevos) if e]
    if fecha and ids:
        ultima = (db.session.query(func.max(PatActa.fecha)).join(PatActaBien, PatActaBien.acta_id == PatActa.id)
                  .filter(PatActaBien.bien_id.in_(ids), PatActa.numero < acta.numero).scalar())
        if ultima and fecha < ultima:
            errores.append(f'La fecha no puede ser anterior a la última acta de estos bienes ({ultima.strftime("%d/%m/%Y")}).')
    if errores:
        db.session.rollback()
        for e in errores:
            flash(e, 'danger')
        acta = db.session.get(PatActa, id)
        return _mostrar_edicion(acta, request.form, [b for i in ids if (b := db.session.get(PatBien, i))])

    texto = f'Quitado del acta de {acta.tipo_etiqueta.lower()} N° {acta.numero_texto} antes de firmarla.'
    for d in quitar:
        _deshacer(acta, d, texto)
        acta.detalle.remove(d)
    for orden, i in enumerate(ids, 1):
        if i in actuales:
            actuales[i].orden = orden
        else:
            _agregar(acta, bienes[i], orden)
    acta.fecha, acta.observaciones, acta.motivo = fecha, observaciones or None, motivo or None
    acta.autoriza_nombre = acta.autoriza_dni = acta.autoriza_cargo = None
    for campo, valor in autorizacion.items():
        setattr(acta, campo, valor)
    # Aún no se firma: el acta toma los datos actuales de las personas (p. ej. un DNI corregido)
    t = acta.trabajador
    acta.trabajador_nombre, acta.trabajador_dni, acta.trabajador_cargo, acta.trabajador_area = t.nombre, t.dni, t.cargo, t.area
    if acta.origen:
        acta.origen_nombre, acta.origen_dni, acta.origen_cargo = acta.origen.nombre, acta.origen.dni, acta.origen.cargo
    db.session.commit()
    flash(f'Se actualizó el acta N° {acta.numero_texto}'
          + (f': {len(nuevos)} bien(es) agregado(s)' if nuevos else '')
          + (f'{" y" if nuevos else ":"} {len(quitar)} quitado(s), que volvieron a como estaban' if quitar else '')
          + '. Vuelve a imprimirla.', 'success')
    return redirect(url_for('patrimonio.ver_acta', id=acta.id))


@patrimonio_bp.route('/actas/<int:id>/eliminar', methods=['POST'])
def eliminar_acta(id):
    """Anula un acta sin firmar: todos sus bienes vuelven a como estaban antes de ella."""
    acta = _acta_sin_firmar(id)
    if acta is None:
        return redirect(url_for('patrimonio.ver_acta', id=id))
    PatBien.query.filter(PatBien.id.in_([d.bien_id for d in acta.detalle])).order_by(PatBien.id).with_for_update(of=PatBien).all()
    errores = [e for e in (_no_se_puede_quitar(acta, d) for d in acta.detalle) if e]
    if errores:
        db.session.rollback()
        for e in errores:
            flash(e, 'danger')
        flash('No se eliminó el acta: primero deshaz lo que pasó después con esos bienes.', 'warning')
        return redirect(url_for('patrimonio.ver_acta', id=id))
    numero, persona = acta.numero_texto, acta.trabajador_id
    texto = f'Se eliminó el acta de {acta.tipo_etiqueta.lower()} N° {numero} antes de firmarla.'
    for d in list(acta.detalle):
        _deshacer(acta, d, texto)
    db.session.delete(acta)
    db.session.commit()
    flash(f'Se eliminó el acta N° {numero}. Sus bienes volvieron a como estaban antes de ella.', 'info')
    return redirect(url_for('patrimonio.ver_trabajador', id=persona))
