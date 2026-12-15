"""Patrimonio, etapa 9: trabajadores responsables y entrega de bienes con acta en PDF.

Las rutas van en el mismo blueprint de Patrimonio, así que comparten su control de acceso.
"""
import re
from datetime import date, timedelta

from flask import abort, flash, g, jsonify, make_response, redirect, render_template, request, url_for
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from models.insumo import db
from models.patrimonio import (
    PatActa, PatActaBien, PatBien, PatTrabajador, PatUbicacion, registrar_evento)
from routes.acta_pdf import pdf_acta
from routes.patrimonio import _codigo_leido, _texto, patrimonio_bp

MAX_BIENES_POR_ACTA = 100
DIAS_ATRAS_PERMITIDOS = 366  # entregas antiguas que se registran tarde


# ---------- Trabajadores ----------

def _leer_trabajador(trabajador=None):
    datos = {'nombre': _texto('nombre', 120), 'dni': _texto('dni', 12), 'cargo': _texto('cargo', 80),
             'area': _texto('area', 80)}
    errores = []
    if datos['nombre'] is None or not datos['nombre']:
        errores.append('Escribe el nombre completo (hasta 120 caracteres).')
    if datos['dni'] is None or (datos['dni'] and not re.fullmatch(r'[0-9A-Za-z]{8,12}', datos['dni'])):
        errores.append('El DNI o carné de extranjería debe tener de 8 a 12 letras o números, sin espacios.')
    for campo, nombre in (('cargo', 'El cargo'), ('area', 'El área')):
        if datos[campo] is None:
            errores.append(f'{nombre} admite hasta 80 caracteres.')
    if not errores:
        datos['dni'] = datos['dni'].upper() or None
        for campo in ('cargo', 'area'):
            datos[campo] = datos[campo] or None
        repetido = PatTrabajador.query.filter(PatTrabajador.dni == datos['dni'],
                                              PatTrabajador.id != (trabajador.id if trabajador else 0)).first()
        if datos['dni'] and repetido:
            errores.append(f'El DNI {datos["dni"]} ya es de {repetido.nombre}.')
    return datos, errores


@patrimonio_bp.route('/trabajadores', methods=['GET', 'POST'])
def trabajadores():
    if request.method == 'POST':
        datos, errores = _leer_trabajador()
        if not errores:
            trabajador = PatTrabajador(**datos)
            db.session.add(trabajador)
            try:
                db.session.commit()
                flash(f'Se agregó a {trabajador.nombre}.', 'success')
                if request.form.get('volver') == 'entrega':
                    return redirect(url_for('patrimonio.nueva_entrega', trabajador=trabajador.id))
                return redirect(url_for('patrimonio.trabajadores'))
            except IntegrityError:
                db.session.rollback()
                errores = ['Ese DNI ya está registrado.']
        for e in errores:
            flash(e, 'danger')
    q = ' '.join(request.args.get('q', '').split())[:80]
    consulta = PatTrabajador.query
    for palabra in q.split():
        consulta = consulta.filter(or_(*(c.icontains(palabra, autoescape=True) for c in (
            PatTrabajador.nombre, PatTrabajador.dni, PatTrabajador.cargo, PatTrabajador.area))))
    a_cargo = dict(db.session.query(PatBien.responsable_id, func.count(PatBien.id))
                   .filter(PatBien.responsable_id.isnot(None)).group_by(PatBien.responsable_id).all())
    return render_template(
        'patrimonio/trabajadores.html', q=q, a_cargo=a_cargo,
        lista=consulta.order_by(PatTrabajador.activo.desc(), PatTrabajador.nombre).limit(500).all(),
        valores=request.form if request.method == 'POST' else {},
    )


@patrimonio_bp.route('/trabajadores/<int:id>', methods=['GET', 'POST'])
def ver_trabajador(id):
    trabajador = db.get_or_404(PatTrabajador, id)
    if request.method == 'POST':
        datos, errores = _leer_trabajador(trabajador)
        for e in errores:
            flash(e, 'danger')
        if not errores:
            for campo, valor in datos.items():
                setattr(trabajador, campo, valor)
            try:
                db.session.commit()
                flash('Se guardaron los datos. Las actas ya emitidas conservan los datos con que se firmaron.', 'success')
            except IntegrityError:
                db.session.rollback()
                flash('Ese DNI ya está registrado.', 'danger')
        return redirect(url_for('patrimonio.ver_trabajador', id=id))
    return render_template('patrimonio/trabajador.html', t=trabajador)


@patrimonio_bp.route('/trabajadores/<int:id>/estado', methods=['POST'])
def estado_trabajador(id):
    trabajador = db.get_or_404(PatTrabajador, id)
    if trabajador.activo and trabajador.bienes:
        flash(f'{trabajador.nombre} todavía tiene {len(trabajador.bienes)} bien(es) a su cargo. '
              'Primero deben devolverse o pasarse a otra persona.', 'warning')
    else:
        trabajador.activo = not trabajador.activo
        db.session.commit()
        flash(f'{trabajador.nombre} quedó {"activo" if trabajador.activo else "inactivo: ya no aparece para nuevas entregas"}.',
              'info')
    return redirect(url_for('patrimonio.ver_trabajador', id=id))


# ---------- Entregas ----------

def _resumen_bien(bien):
    """Datos para la lista de la entrega; error si no se puede entregar."""
    error = None
    if bien.situacion == 'baja':
        error = 'está dado de baja'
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


def _ubicaciones():
    return PatUbicacion.query.filter_by(activa=True).order_by(PatUbicacion.nombre, PatUbicacion.area).all()


def _mostrar_entrega(valores, bienes):
    return render_template(
        'patrimonio/entrega_form.html', valores=valores, bienes=[_resumen_bien(b) for b in bienes],
        trabajadores=PatTrabajador.query.filter_by(activo=True).order_by(PatTrabajador.nombre).all(),
        ubicaciones=_ubicaciones(), hoy=date.today().isoformat(), max_bienes=MAX_BIENES_POR_ACTA,
        minimo=(date.today() - timedelta(days=DIAS_ATRAS_PERMITIDOS)).isoformat(),
    )


def _siguiente_numero():
    return (db.session.query(func.max(PatActa.numero)).scalar() or 0) + 1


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
    ubicacion = None
    if request.form.get('ubicacion'):
        ubicacion = db.session.get(PatUbicacion, request.form.get('ubicacion', 0, type=int))
        if ubicacion is None or not ubicacion.activa:
            errores.append('La ubicación elegida no existe o está inactiva.')
    try:
        fecha = date.fromisoformat(request.form.get('fecha', ''))
        if not date.today() - timedelta(days=DIAS_ATRAS_PERMITIDOS) <= fecha <= date.today():
            errores.append('La fecha de entrega no puede ser futura ni de hace más de un año.')
    except ValueError:
        fecha = None
        errores.append('Indica la fecha de entrega.')
    observaciones = (request.form.get('observaciones') or '').strip()
    if len(observaciones) > 1000:
        errores.append('Las observaciones admiten hasta 1000 caracteres.')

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
                   creado_por_id=g.usuario.id, creado_por_nombre=g.usuario.nombre_completo)
    db.session.add(acta)
    for orden, bien in enumerate(ordenados, 1):
        acta.detalle.append(PatActaBien(bien=bien, orden=orden, condicion=bien.condicion))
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


# ---------- Actas ----------

@patrimonio_bp.route('/actas')
def actas():
    pagina = max(request.args.get('pagina', 1, type=int), 1)
    lista = PatActa.query.order_by(PatActa.numero.desc()).paginate(page=pagina, per_page=50, error_out=False)
    pendientes = PatActa.query.filter(PatActa.firmada_id.is_(None)).count()
    return render_template('patrimonio/actas.html', lista=lista, pendientes=pendientes)


@patrimonio_bp.route('/actas/<int:id>')
def ver_acta(id):
    return render_template('patrimonio/acta.html', a=db.get_or_404(PatActa, id))


@patrimonio_bp.route('/actas/<int:id>/pdf')
def acta_pdf(id):
    acta = db.get_or_404(PatActa, id)
    respuesta = make_response(pdf_acta(acta))
    respuesta.headers['Content-Type'] = 'application/pdf'
    respuesta.headers['Content-Disposition'] = f'inline; filename="Acta de entrega {acta.numero_texto}.pdf"'
    return respuesta


@patrimonio_bp.route('/actas/bien/<int:id>')
def ultima_acta_bien(id):
    """Acta de la entrega vigente de un bien (desde su ficha)."""
    detalle = (PatActaBien.query.join(PatActa).filter(PatActaBien.bien_id == id)
               .order_by(PatActa.numero.desc()).first())
    if detalle is None:
        abort(404)
    return redirect(url_for('patrimonio.ver_acta', id=detalle.acta_id))
