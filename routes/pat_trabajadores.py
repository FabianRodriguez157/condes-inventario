"""Patrimonio: trabajadores, catálogos de cargos y áreas, e importación desde CSV.

Las rutas van en el mismo blueprint de Patrimonio, así que comparten su control de acceso.
"""
import hashlib
import os
import re

from flask import abort, flash, g, make_response, redirect, render_template, request, session, url_for
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from models.insumo import db
from models.patrimonio import TIPOS_CATALOGO, PatActa, PatBien, PatCatalogo, PatTrabajador
from models.usuario import ROLES_SELECTOR
from routes.auth import solo_roles
from routes.importar_excel import MAX_FILAS, ErrorArchivo, normalizar
from routes.importar_trabajadores import leer_csv, plantilla_csv
from routes.patrimonio import MOSTRAR_SIN_PROBLEMAS, _carpeta_importar, _guardar, _texto, _volver, patrimonio_bp

MAX_CSV = 2 * 1024 * 1024
CAMPOS = ('nombres', 'apellidos', 'dni', 'cargo', 'area', 'correo', 'telefono')


# ---------- Datos del trabajador ----------

def _validar_trabajador(form=None):
    """Datos del formulario o de una fila del CSV. No revisa aquí los catálogos ni si el DNI ya existe."""
    largos = {'nombres': 60, 'apellidos': 60, 'dni': 12, 'cargo': 80, 'area': 80, 'correo': 120, 'telefono': 20}
    datos = {campo: _texto(campo, largo, form) for campo, largo in largos.items()}
    errores = []
    if not datos['nombres']:
        errores.append('Escribe los nombres (hasta 60 caracteres).')
    if not datos['apellidos']:
        errores.append('Escribe los apellidos (hasta 60 caracteres).')
    if datos['dni'] is None or (datos['dni'] and not re.fullmatch(r'[0-9A-Za-z]{8,12}', datos['dni'])):
        errores.append('El DNI o carné de extranjería debe tener de 8 a 12 letras o números, sin espacios.')
    for campo, nombre in (('cargo', 'El cargo'), ('area', 'El área')):
        if datos[campo] is None:
            errores.append(f'{nombre} admite hasta 80 caracteres.')
    if datos['correo'] is None or (datos['correo'] and not re.fullmatch(
            r'[^\s@,;<>]+@[^\s@,;<>.]+(\.[^\s@,;<>.]+)+', datos['correo'])):
        errores.append('El correo no es válido. Ejemplo: nombre@empresa.com')
    if datos['telefono'] is None or (datos['telefono'] and not (
            re.fullmatch(r'\+?[0-9 ()-]+', datos['telefono'])
            and 6 <= len(re.sub(r'\D', '', datos['telefono'])) <= 15)):
        errores.append('El teléfono debe tener de 6 a 15 números. Puede llevar espacios, guiones o + al inicio.')
    if not errores:
        datos = {campo: valor or None for campo, valor in datos.items()}
        datos['dni'] = datos['dni'] and datos['dni'].upper()
        datos['correo'] = datos['correo'] and datos['correo'].lower()
        datos['nombre'] = f'{datos["nombres"]} {datos["apellidos"]}'
        if len(datos['nombre']) > 120:
            errores.append('Los nombres y apellidos juntos admiten hasta 120 caracteres.')
    return datos, errores


def _leer_trabajador(trabajador=None):
    datos, errores = _validar_trabajador()
    if errores:
        return datos, errores
    for tipo, (singular, _) in TIPOS_CATALOGO.items():
        # Un valor desactivado se conserva en quien ya lo tenía
        if datos[tipo] and datos[tipo] != (getattr(trabajador, tipo) if trabajador else None) and \
                not PatCatalogo.query.filter_by(tipo=tipo, nombre=datos[tipo], activo=True).first():
            errores.append(f'Elige {singular} de la lista.')
    if datos['dni']:
        repetido = PatTrabajador.query.filter(PatTrabajador.dni == datos['dni'],
                                              PatTrabajador.id != (trabajador.id if trabajador else 0)).first()
        if repetido:
            errores.append(f'El DNI {datos["dni"]} ya es de {repetido.nombre}.')
    return datos, errores


def _opciones():
    """Cargos y áreas activos, para los desplegables."""
    activos = PatCatalogo.query.filter_by(activo=True).order_by(PatCatalogo.nombre).all()
    return {tipo: [c.nombre for c in activos if c.tipo == tipo] for tipo in TIPOS_CATALOGO}


def _es_admin():
    return g.usuario.rol in ROLES_SELECTOR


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
            PatTrabajador.nombre, PatTrabajador.dni, PatTrabajador.cargo, PatTrabajador.area,
            PatTrabajador.correo, PatTrabajador.telefono))))
    a_cargo = dict(db.session.query(PatBien.responsable_id, func.count(PatBien.id))
                   .filter(PatBien.responsable_id.isnot(None)).group_by(PatBien.responsable_id).all())
    return render_template(
        'patrimonio/trabajadores.html', q=q, a_cargo=a_cargo, opciones=_opciones(), es_admin=_es_admin(),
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
    actas_persona = PatActa.query.filter(
        or_(PatActa.trabajador_id == id, PatActa.origen_id == id)).order_by(PatActa.numero.desc()).all()
    valores = {campo: getattr(trabajador, campo) or '' for campo in CAMPOS}
    if not trabajador.apellidos:  # registrado cuando el nombre iba en un solo campo
        valores['nombres'] = trabajador.nombre
    return render_template('patrimonio/trabajador.html', t=trabajador, actas=actas_persona, valores=valores,
                           opciones=_opciones(), es_admin=_es_admin())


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


# ---------- Catálogos de cargos y áreas (Configuración) ----------

def _nombre_catalogo(tipo, propio_id=None):
    """Nombre escrito en el formulario, o None si ya avisó del error."""
    nombre = _texto('nombre', 80)
    if not nombre:
        flash('Escribe el nombre (hasta 80 caracteres).', 'danger')
        return None
    for c in PatCatalogo.query.filter_by(tipo=tipo):
        if c.id != propio_id and normalizar(c.nombre) == normalizar(nombre):
            flash(f'Ya existe «{c.nombre}»{"" if c.activo else ", pero está desactivado. Actívalo en la lista"}.', 'warning')
            return None
    return nombre


@patrimonio_bp.route('/catalogos/<tipo>', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def crear_catalogo(tipo):
    if tipo not in TIPOS_CATALOGO:
        abort(404)
    nombre = _nombre_catalogo(tipo)
    if nombre:
        db.session.add(PatCatalogo(tipo=tipo, nombre=nombre))
        _guardar(f'Se agregó «{nombre}».', f'«{nombre}» ya existe.')
    return _volver('personal')


@patrimonio_bp.route('/catalogos/<int:id>/editar', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def editar_catalogo(id):
    opcion = db.get_or_404(PatCatalogo, id)
    nombre = _nombre_catalogo(opcion.tipo, id)
    if nombre:
        # Los trabajadores guardan el texto: se actualiza junto con el catálogo. Las actas emitidas no cambian
        PatTrabajador.query.filter(getattr(PatTrabajador, opcion.tipo) == opcion.nombre).update({opcion.tipo: nombre})
        opcion.nombre = nombre
        _guardar(f'Se guardó «{nombre}», también en los trabajadores que lo tienen.', f'«{nombre}» ya existe.')
    return _volver('personal')


@patrimonio_bp.route('/catalogos/<int:id>/estado', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def estado_catalogo(id):
    opcion = db.get_or_404(PatCatalogo, id)
    opcion.activo = not opcion.activo
    db.session.commit()
    flash(f'«{opcion.nombre}» quedó {"activo" if opcion.activo else "inactivo: ya no aparece para elegir"}.', 'info')
    return _volver('personal')


# ---------- Importar desde CSV ----------

def _pendiente():
    """(ruta del CSV en espera, datos de la sesión). La ruta es None si ya no está."""
    pendiente = session.get('pat_importar_trab') or {}
    nombre = pendiente.get('archivo', '')
    if not re.fullmatch(r'[0-9a-f]{32}\.csv', nombre):
        return None, pendiente
    ruta = os.path.join(_carpeta_importar(), nombre)
    return (ruta if os.path.isfile(ruta) else None), pendiente


def _olvidar():
    ruta, _ = _pendiente()
    if ruta:
        os.remove(ruta)  # tiene datos personales: no se conserva
    session.pop('pat_importar_trab', None)


def _buscar_registrado(datos, por_dni, por_nombre, avisos):
    """Trabajador ya registrado que corresponde a la fila, o None. Con varios posibles, lanza ValueError."""
    if datos['dni'] and datos['dni'] in por_dni:
        return por_dni[datos['dni']]
    mismos = por_nombre.get(normalizar(datos['nombre']), [])
    if datos['dni']:
        sin_dni = [t for t in mismos if not t.dni]
        if mismos and not sin_dni:
            avisos.append('Hay otra persona con el mismo nombre y distinto DNI. Se registra como alguien más.')
        mismos = sin_dni
    if len(mismos) > 1:
        raise ValueError('Hay varias personas registradas con ese nombre. Corrígela desde su ficha.')
    return mismos[0] if mismos else None


def _revisar_csv(contenido):
    """Lee y valida cada fila. Devuelve (info, filas, resumen)."""
    info, filas = leer_csv(contenido)
    admin = _es_admin()
    catalogo = {(c.tipo, normalizar(c.nombre)): c for c in PatCatalogo.query.all()}
    nuevos = {}  # (tipo, nombre comparable) -> nombre: lo que falta en el catálogo
    por_dni, por_nombre = {}, {}
    for t in PatTrabajador.query.order_by(PatTrabajador.id):
        if t.dni:
            por_dni[t.dni] = t
        por_nombre.setdefault(normalizar(t.nombre), []).append(t)
    vistos = {}  # DNI, nombre o trabajador ya usado -> número de fila

    for f in filas:
        datos, errores = _validar_trabajador(f['valores'])
        f.update(datos=datos, errores=errores, registrado=None)
        por_crear = {}
        if not errores:
            for tipo, (singular, plural) in TIPOS_CATALOGO.items():
                if not datos[tipo]:
                    continue
                clave = (tipo, normalizar(datos[tipo]))
                opcion = catalogo.get(clave)
                if opcion and opcion.activo:
                    datos[tipo] = opcion.nombre
                elif opcion:
                    errores.append(f'«{opcion.nombre}» está desactivado en el catálogo de {plural.lower()}.')
                elif admin:
                    datos[tipo] = nuevos.get(clave, datos[tipo])
                    por_crear[clave] = datos[tipo]
                else:
                    errores.append(f'«{datos[tipo]}» no está en el catálogo de {plural.lower()}. '
                                   'Un administrador puede agregarlo en Configuración.')
        if not errores:
            try:
                f['registrado'] = _buscar_registrado(datos, por_dni, por_nombre, f['avisos'])
            except ValueError as e:
                errores.append(str(e))
        if not errores:
            claves = [('dni', datos['dni']) if datos['dni'] else ('nombre', normalizar(datos['nombre']))]
            if f['registrado']:
                claves.append(('trabajador', f['registrado'].id))
            repetida = next((vistos[c] for c in claves if c in vistos), None)
            if repetida:
                errores.append(f'Es la misma persona que la fila {repetida}.')
            else:
                vistos.update({c: f['numero'] for c in claves})
        if not errores:
            f['por_crear'] = por_crear
            nuevos.update(por_crear)
            if f['registrado']:
                t = f['registrado']
                f['cambios'] = [c for c in ('nombre', *CAMPOS) if datos[c] and datos[c] != getattr(t, c)]
                f['avisos'].append('Ya está registrado' + ('' if t.activo else ' (inactivo)') + (
                    '. Trae datos distintos o nuevos: ' + ', '.join(
                        {'area': 'área', 'telefono': 'teléfono', 'dni': 'DNI'}.get(c, c)
                        for c in f['cambios'] if c != 'nombre') + '.' if f['cambios'] else ', con los mismos datos.'))
        f['estado'] = 'error' if errores else 'registrado' if f['registrado'] else 'ok'

    resumen = {estado: [f for f in filas if f['estado'] == estado] for estado in ('ok', 'registrado', 'error')}
    resumen['por_actualizar'] = [f for f in resumen['registrado'] if f['cambios']]
    resumen['nuevos'] = {plural: sorted(n for (t, _), n in nuevos.items() if t == tipo)
                         for tipo, (_, plural) in TIPOS_CATALOGO.items()}
    # Identifica lo que se mostró: si algo cambia antes de confirmar, se vuelve a revisar
    resumen['huella'] = hashlib.sha256(repr(
        [(f['numero'], f['estado'], f['registrado'] and f['registrado'].id, f.get('cambios'), f['errores'])
         for f in filas] + [resumen['nuevos']]).encode()).hexdigest()
    return info, filas, resumen


def _mostrar(info, filas, resumen):
    problemas = [f for f in filas if f['estado'] != 'ok']
    correctas = resumen['ok']
    pendiente = session['pat_importar_trab']
    return render_template(
        'patrimonio/importar_trabajadores.html', info=info, filas=filas, resumen=resumen,
        original=pendiente['original'], archivo=pendiente['archivo'], max_filas=MAX_FILAS,
        visibles=problemas + correctas[:MOSTRAR_SIN_PROBLEMAS],
        ocultas=max(0, len(correctas) - MOSTRAR_SIN_PROBLEMAS))


@patrimonio_bp.route('/trabajadores/importar')
def importar_trabajadores():
    return render_template('patrimonio/importar_trabajadores.html', max_filas=MAX_FILAS, es_admin=_es_admin())


@patrimonio_bp.route('/trabajadores/importar/plantilla')
def plantilla_trabajadores():
    respuesta = make_response(plantilla_csv())
    respuesta.headers['Content-Type'] = 'text/csv; charset=utf-8'
    respuesta.headers['Content-Disposition'] = 'attachment; filename="Plantilla de trabajadores.csv"'
    return respuesta


@patrimonio_bp.route('/trabajadores/importar', methods=['POST'])
def revisar_trabajadores():
    archivo = request.files.get('archivo')
    volver = redirect(url_for('patrimonio.importar_trabajadores'))
    if archivo is None or not archivo.filename:
        flash('Elige el archivo CSV.', 'danger')
        return volver
    contenido = archivo.read(MAX_CSV + 1)
    if len(contenido) > MAX_CSV:
        flash('El archivo pesa más de 2 MB.', 'danger')
        return volver
    try:
        info, filas, resumen = _revisar_csv(contenido)
    except ErrorArchivo as e:
        flash(str(e), 'danger')
        return volver
    _olvidar()
    nombre = f'{os.urandom(16).hex()}.csv'
    with open(os.path.join(_carpeta_importar(), nombre), 'wb') as destino:
        destino.write(contenido)
    session['pat_importar_trab'] = {
        'archivo': nombre, 'original': os.path.basename(archivo.filename.replace('\\', '/'))[:100]}
    return _mostrar(info, filas, resumen)


@patrimonio_bp.route('/trabajadores/importar/confirmar', methods=['POST'])
def confirmar_trabajadores():
    ruta, pendiente = _pendiente()
    if ruta is None or request.form.get('archivo') != pendiente.get('archivo'):
        flash('Esta revisión ya no está disponible. Sube el archivo otra vez.', 'warning')
        return redirect(url_for('patrimonio.importar_trabajadores'))
    with open(ruta, 'rb') as origen:
        info, filas, resumen = _revisar_csv(origen.read())
    if request.form.get('huella') != resumen['huella']:
        flash('Algo cambió desde la revisión. Revisa la lista otra vez antes de importar.', 'warning')
        return _mostrar(info, filas, resumen)
    actualizar = resumen['por_actualizar'] if request.form.get('actualizar') else []
    if not resumen['ok'] and not actualizar:
        flash('No hay filas para importar.', 'warning')
        return _mostrar(info, filas, resumen)
    por_crear = {}
    for f in resumen['ok'] + actualizar:
        por_crear.update(f['por_crear'])
    for (tipo, _), nombre in por_crear.items():
        db.session.add(PatCatalogo(tipo=tipo, nombre=nombre))
    for f in resumen['ok']:
        db.session.add(PatTrabajador(**f['datos']))
    for f in actualizar:
        for campo in f['cambios']:  # una celda vacía no borra lo que ya estaba
            setattr(f['registrado'], campo, f['datos'][campo])
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash('Otra persona registró datos de esta lista al mismo tiempo. No se guardó nada: vuelve a subirla.', 'warning')
        return redirect(url_for('patrimonio.importar_trabajadores'))
    _olvidar()
    partes = [f'Trabajadores agregados: {len(resumen["ok"])}.']
    if actualizar:
        partes.append(f'Actualizados: {len(actualizar)}.')
    if por_crear:
        partes.append(f'Cargos y áreas nuevos en el catálogo: {len(por_crear)}.')
    omitidas = len(filas) - len(resumen['ok']) - len(actualizar)
    if omitidas:
        partes.append(f'Filas omitidas: {omitidas}.')
    flash(' '.join(partes), 'success')
    return redirect(url_for('patrimonio.trabajadores'))


@patrimonio_bp.route('/trabajadores/importar/cancelar', methods=['POST'])
def cancelar_trabajadores():
    _olvidar()
    flash('Se canceló la importación. No se guardó nada.', 'info')
    return redirect(url_for('patrimonio.importar_trabajadores'))
