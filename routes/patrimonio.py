"""Inventario de Patrimonio. El acceso al módulo completo se controla en routes/auth.py (ROLES_PATRIMONIO)."""
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from models.insumo import Catalogo, db
from models.patrimonio import (
    CONDICIONES,
    TIPOS_UBICACION,
    PatBien,
    PatCategoria,
    PatEvento,
    PatUbicacion,
    registrar_evento,
    siguiente_codigo_bien,
)
from models.usuario import ROLES_SELECTOR
from routes.auth import solo_roles

patrimonio_bp = Blueprint('patrimonio', __name__, url_prefix='/patrimonio')

BIENES_POR_PAGINA = 50
COSTO_MAXIMO = Decimal('9999999999.99')


def _texto(campo, maximo):
    """Texto del formulario sin espacios sobrantes; None si supera el largo permitido."""
    valor = ' '.join((request.form.get(campo) or '').split())
    return valor if len(valor) <= maximo else None


def _guardar(mensaje_ok, mensaje_repetido):
    try:
        db.session.commit()
        flash(mensaje_ok, 'success')
    except IntegrityError:
        db.session.rollback()
        flash(mensaje_repetido, 'warning')


def _volver(ancla):
    return redirect(url_for('patrimonio.configuracion') + f'#{ancla}')


@patrimonio_bp.route('')
def panel():
    activos = PatBien.query.filter(PatBien.situacion != 'baja')

    def contar(columna):
        return dict(activos.with_entities(columna, func.count(PatBien.id)).group_by(columna).all())

    total, valor, sin_costo = activos.with_entities(
        func.count(PatBien.id), func.sum(PatBien.costo),
        func.count(PatBien.id) - func.count(PatBien.costo)).one()
    por_categoria, por_ubicacion = contar(PatBien.categoria_id), contar(PatBien.ubicacion_id)
    # Las inactivas se muestran solo si todavía tienen bienes
    categorias = [c for c in PatCategoria.query.order_by(PatCategoria.nombre).all()
                  if c.activa or por_categoria.get(c.id)]
    ubicaciones = [u for u in PatUbicacion.query.order_by(PatUbicacion.nombre, PatUbicacion.area).all()
                   if u.activa or por_ubicacion.get(u.id)]
    return render_template(
        'patrimonio/panel.html', total=total, valor=valor or 0, sin_costo=sin_costo,
        por_categoria=por_categoria, por_ubicacion=por_ubicacion,
        categorias=categorias, ubicaciones=ubicaciones,
        recientes=PatBien.query.order_by(PatBien.id.desc()).limit(5).all(),
    )


# ---------- Bienes ----------

@patrimonio_bp.route('/bienes')
def bienes():
    f = {
        'q': ' '.join((request.args.get('q') or '').split())[:100],
        'categoria': request.args.get('categoria', 0, type=int),
        'ubicacion': request.args.get('ubicacion', 0, type=int),
        'condicion': request.args.get('condicion', ''),
    }
    consulta = PatBien.query
    if f['q']:
        # Cada palabra debe aparecer en algún dato: «laptop dell» encuentra una laptop marca Dell
        for palabra in f['q'].split():
            consulta = consulta.filter(or_(*(
                col.icontains(palabra, autoescape=True) for col in (
                    PatBien.codigo, PatBien.nombre, PatBien.marca, PatBien.modelo,
                    PatBien.serie, PatBien.codigo_anterior))))
    if f['categoria']:
        consulta = consulta.filter(PatBien.categoria_id == f['categoria'])
    if f['ubicacion']:
        consulta = consulta.filter(PatBien.ubicacion_id == f['ubicacion'])
    if f['condicion'] in CONDICIONES:
        consulta = consulta.filter(PatBien.condicion == f['condicion'])
    else:
        f['condicion'] = ''
    pagina = consulta.order_by(PatBien.id.desc()).paginate(
        page=max(request.args.get('pagina', 1, type=int), 1), per_page=BIENES_POR_PAGINA, error_out=False)
    if not pagina.items and pagina.page > 1:
        return redirect(url_for('patrimonio.bienes', **{k: v for k, v in f.items() if v}))
    return render_template(
        'patrimonio/bienes.html', pagina=pagina, filtros=f, hay_filtros=any(f.values()),
        categorias=PatCategoria.query.order_by(PatCategoria.nombre).all(),
        ubicaciones=PatUbicacion.query.order_by(PatUbicacion.nombre, PatUbicacion.area).all(),
        condiciones=CONDICIONES,
    )


def _leer_bien(bien=None):
    """Valida el formulario de un bien nuevo, o la edición de uno existente. Devuelve (datos, errores)."""
    datos, errores = {}, []
    for campo, etiqueta, maximo in (
        ('nombre', 'El nombre', 120), ('marca', 'La marca', 80), ('modelo', 'El modelo', 80),
        ('serie', 'El número de serie', 80), ('codigo_anterior', 'El código anterior', 50),
    ):
        valor = _texto(campo, maximo)
        if valor is None:
            errores.append(f'{etiqueta} admite hasta {maximo} caracteres.')
        datos[campo] = valor or None
    if not datos['nombre'] and not errores:
        errores.append('Escribe el nombre del bien.')
    if datos['serie']:
        datos['serie'] = datos['serie'].upper()

    observaciones = (request.form.get('observaciones') or '').strip()
    if len(observaciones) > 1000:
        errores.append('Las observaciones admiten hasta 1000 caracteres.')
    datos['observaciones'] = observaciones or None

    if bien is None:  # la categoría forma parte del código: no cambia después
        datos['categoria'] = db.session.get(PatCategoria, request.form.get('categoria_id', 0, type=int))
        if datos['categoria'] is None or not datos['categoria'].activa:
            errores.append('Elige una categoría de la lista.')
    ubicacion = db.session.get(PatUbicacion, request.form.get('ubicacion_id', 0, type=int))
    conserva = bien is not None and ubicacion is not None and ubicacion.id == bien.ubicacion_id
    if ubicacion is None or not (ubicacion.activa or conserva):
        errores.append('Elige una ubicación de la lista.')
    datos['ubicacion'] = ubicacion

    datos['condicion'] = request.form.get('condicion')
    if datos['condicion'] not in CONDICIONES:
        errores.append('Elige la condición del bien.')

    datos['fecha_compra'] = None
    if request.form.get('fecha_compra'):
        try:
            datos['fecha_compra'] = date.fromisoformat(request.form['fecha_compra'])
            if datos['fecha_compra'] > date.today() or datos['fecha_compra'].year < 1950:
                errores.append('La fecha de compra no puede ser futura ni anterior a 1950.')
        except ValueError:
            errores.append('La fecha de compra no es válida.')

    datos['costo'] = None
    if (request.form.get('costo') or '').strip():
        try:
            costo = Decimal(request.form['costo'].strip())
            if not costo.is_finite() or not 0 <= costo <= COSTO_MAXIMO:
                raise InvalidOperation
            datos['costo'] = costo.quantize(Decimal('0.01'))
        except InvalidOperation:
            errores.append('El costo no es válido. Usa solo números y punto decimal. Ej: 2500.50')
    return datos, errores


def _series_repetidas(serie, propio_id=None):
    """Otros bienes con la misma serie, salvo que el usuario ya confirmó que es uno distinto."""
    if not serie or request.form.get('confirmar_serie') == serie:
        return []
    return PatBien.query.filter(PatBien.serie == serie, PatBien.id != (propio_id or 0)).limit(5).all()


def _mostrar_formulario(valores, repetidos, bien=None, version=None):
    return render_template(
        'patrimonio/bien_form.html', valores=valores, repetidos=repetidos, bien=bien, version=version,
        condiciones=CONDICIONES, hoy=date.today().isoformat(),
        categorias=PatCategoria.query.filter_by(activa=True).order_by(PatCategoria.nombre).all(),
        ubicaciones=PatUbicacion.query.filter(
            or_(PatUbicacion.activa, PatUbicacion.id == (bien.ubicacion_id if bien else 0))
        ).order_by(PatUbicacion.nombre, PatUbicacion.area).all(),
    )


@patrimonio_bp.route('/bienes/nuevo', methods=['GET', 'POST'])
def nuevo_bien():
    repetidos = []
    if request.method == 'POST':
        datos, errores = _leer_bien()
        for e in errores:
            flash(e, 'danger')
        if not errores:
            repetidos = _series_repetidas(datos['serie'])
        if not errores and not repetidos:
            bien = PatBien(codigo=siguiente_codigo_bien(datos['categoria']), creado_por_id=g.usuario.id, **datos)
            db.session.add(bien)
            registrar_evento(bien, 'alta', g.usuario)
            db.session.commit()
            flash(f'Se registró "{bien.nombre}" con el código {bien.codigo}.', 'success')
            if request.form.get('accion') == 'otro':
                return redirect(url_for('patrimonio.nuevo_bien', categoria_id=bien.categoria_id,
                                        ubicacion_id=bien.ubicacion_id))
            return redirect(url_for('patrimonio.ver_bien', id=bien.id))
    return _mostrar_formulario(request.form if request.method == 'POST' else request.args, repetidos)


@patrimonio_bp.route('/bienes/<int:id>')
def ver_bien(id):
    return render_template('patrimonio/bien.html', b=db.get_or_404(PatBien, id))


# Datos editables: (atributo, etiqueta en el historial)
CAMPOS_EDITABLES = (
    ('nombre', 'Nombre'), ('marca', 'Marca'), ('modelo', 'Modelo'), ('serie', 'Número de serie'),
    ('ubicacion', 'Ubicación'), ('condicion', 'Condición'), ('fecha_compra', 'Fecha de compra'),
    ('costo', 'Costo sin IGV'), ('codigo_anterior', 'Código anterior'), ('observaciones', 'Observaciones'),
)


def _para_historial(valor):
    if valor is None:
        return ''
    if isinstance(valor, PatUbicacion):
        return valor.etiqueta
    if isinstance(valor, Decimal):
        return f'S/ {valor:,.2f}'
    if isinstance(valor, date):
        return valor.strftime('%d/%m/%Y')
    return str(valor)


def _version(bien_id):
    """Último evento del bien: cambia cada vez que alguien lo modifica."""
    return db.session.query(func.max(PatEvento.id)).filter_by(bien_id=bien_id).scalar() or 0


@patrimonio_bp.route('/bienes/<int:id>/editar', methods=['GET', 'POST'])
def editar_bien(id):
    # En el POST se bloquea la fila para que dos ediciones a la vez no se pisen
    consulta = PatBien.query.filter_by(id=id)
    if request.method == 'POST':
        consulta = consulta.with_for_update(of=PatBien)
    bien = consulta.first_or_404()
    if not bien.editable:
        abort(403)
    version = _version(id)
    if request.method == 'GET':
        valores = {
            campo: getattr(bien, campo) or '' for campo in
            ('nombre', 'marca', 'modelo', 'serie', 'codigo_anterior', 'condicion', 'observaciones')
        }
        valores['ubicacion_id'] = str(bien.ubicacion_id)
        valores['fecha_compra'] = bien.fecha_compra.isoformat() if bien.fecha_compra else ''
        valores['costo'] = f'{bien.costo:.2f}' if bien.costo is not None else ''
        return _mostrar_formulario(valores, [], bien, version)

    if request.form.get('version', type=int) != version:
        flash('Otra persona modificó este bien mientras lo editabas. Revisa los datos actuales y vuelve a intentarlo.', 'warning')
        return redirect(url_for('patrimonio.ver_bien', id=id))

    datos, errores = _leer_bien(bien)
    motivo = _texto('motivo', 300)
    if motivo is None:
        errores.append('El motivo admite hasta 300 caracteres.')
    for e in errores:
        flash(e, 'danger')
    repetidos = []
    if not errores and datos['serie'] != bien.serie:
        repetidos = _series_repetidas(datos['serie'], propio_id=id)
    if errores or repetidos:
        return _mostrar_formulario(request.form, repetidos, bien, version)

    cambios = []
    for campo, etiqueta in CAMPOS_EDITABLES:
        antes, despues = getattr(bien, campo), datos[campo]
        if antes != despues:
            cambios.append({'campo': etiqueta, 'antes': _para_historial(antes), 'despues': _para_historial(despues)})
            setattr(bien, campo, despues)
    if cambios:
        registrar_evento(bien, 'edicion', g.usuario, detalle=motivo or None, cambios=cambios)
        db.session.commit()
        flash('Se guardaron los cambios y quedaron en el historial.', 'success')
    else:
        db.session.rollback()
        flash('No había cambios por guardar.', 'info')
    return redirect(url_for('patrimonio.ver_bien', id=id))


@patrimonio_bp.route('/configuracion')
@solo_roles(*ROLES_SELECTOR)
def configuracion():
    return render_template(
        'patrimonio/configuracion.html',
        categorias=PatCategoria.query.order_by(PatCategoria.activa.desc(), PatCategoria.nombre).all(),
        ubicaciones=PatUbicacion.query.order_by(
            PatUbicacion.activa.desc(), PatUbicacion.nombre, PatUbicacion.area).all(),
        obras=[c.valor for c in Catalogo.query.filter_by(tipo='ubicacion').order_by(Catalogo.valor).all()],
        tipos_ubicacion=TIPOS_UBICACION,
    )


# ---------- Categorías ----------

def _datos_categoria(propia_id=None):
    """Valida el formulario de categoría. Devuelve (nombre, prefijo) o None si ya avisó del error."""
    nombre = _texto('nombre', 80)
    prefijo = (_texto('prefijo', 4) or '').upper()
    if not nombre:
        flash('Escribe el nombre de la categoría (máximo 80 caracteres).', 'danger')
        return None
    if not re.fullmatch(r'[A-Z]{2,4}', prefijo):
        flash('El prefijo debe tener de 2 a 4 letras, sin tildes ni números. Ej: COM.', 'danger')
        return None
    for c in PatCategoria.query.all():
        if c.id == propia_id:
            continue
        if c.nombre.lower() == nombre.lower():
            flash(f'Ya existe la categoría "{c.nombre}".', 'warning')
            return None
        if c.prefijo == prefijo:
            flash(f'El prefijo {prefijo} ya lo usa "{c.nombre}".', 'warning')
            return None
    return nombre, prefijo


@patrimonio_bp.route('/categorias', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def crear_categoria():
    datos = _datos_categoria()
    if datos:
        db.session.add(PatCategoria(nombre=datos[0], prefijo=datos[1]))
        _guardar(f'Se agregó la categoría "{datos[0]}".', 'Esa categoría o prefijo ya existe.')
    return _volver('categorias')


@patrimonio_bp.route('/categorias/<int:id>/editar', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def editar_categoria(id):
    categoria = db.get_or_404(PatCategoria, id)
    datos = _datos_categoria(propia_id=id)
    if datos and categoria.en_uso and datos[1] != categoria.prefijo:
        flash(f'El prefijo {categoria.prefijo} ya no se puede cambiar: hay bienes con ese código.', 'danger')
        datos = None
    if datos:
        categoria.nombre, categoria.prefijo = datos
        _guardar(f'Se actualizó la categoría "{datos[0]}".', 'Esa categoría o prefijo ya existe.')
    return _volver('categorias')


@patrimonio_bp.route('/categorias/<int:id>/estado', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def estado_categoria(id):
    categoria = db.get_or_404(PatCategoria, id)
    categoria.activa = not categoria.activa
    db.session.commit()
    flash(f'La categoría "{categoria.nombre}" quedó {"activa" if categoria.activa else "inactiva"}.', 'info')
    return _volver('categorias')


# ---------- Ubicaciones ----------

def _datos_ubicacion(propia_id=None):
    """Valida el formulario de ubicación. Devuelve (tipo, nombre, area) o None si ya avisó del error."""
    tipo = request.form.get('tipo')
    if tipo not in TIPOS_UBICACION:
        flash('Elige si la ubicación es una sede o una obra.', 'danger')
        return None
    nombre = _texto('obra' if tipo == 'obra' else 'sede', 120)
    area = _texto('area', 80)
    if not nombre or area is None:
        flash('Completa el nombre de la ubicación (el área admite hasta 80 caracteres).', 'danger')
        return None
    if tipo == 'obra':
        actual = db.session.get(PatUbicacion, propia_id) if propia_id else None
        # Una obra retirada del catálogo se puede conservar en la ubicación que ya la usa
        conserva = actual is not None and actual.tipo == 'obra' and actual.nombre == nombre
        if not conserva and not Catalogo.query.filter_by(tipo='ubicacion', valor=nombre).first():
            flash('Elige una obra de la lista.', 'danger')
            return None
    for u in PatUbicacion.query.all():
        if u.id != propia_id and (u.nombre.lower(), u.area.lower()) == (nombre.lower(), area.lower()):
            flash(f'Ya existe la ubicación "{u.etiqueta}".', 'warning')
            return None
    return tipo, nombre, area


@patrimonio_bp.route('/ubicaciones', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def crear_ubicacion():
    datos = _datos_ubicacion()
    if datos:
        ubicacion = PatUbicacion(tipo=datos[0], nombre=datos[1], area=datos[2])
        db.session.add(ubicacion)
        _guardar(f'Se agregó la ubicación "{ubicacion.etiqueta}".', 'Esa ubicación ya existe.')
    return _volver('ubicaciones')


@patrimonio_bp.route('/ubicaciones/<int:id>/editar', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def editar_ubicacion(id):
    ubicacion = db.get_or_404(PatUbicacion, id)
    datos = _datos_ubicacion(propia_id=id)
    if datos:
        ubicacion.tipo, ubicacion.nombre, ubicacion.area = datos
        _guardar(f'Se actualizó la ubicación "{ubicacion.etiqueta}".', 'Esa ubicación ya existe.')
    return _volver('ubicaciones')


@patrimonio_bp.route('/ubicaciones/<int:id>/estado', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def estado_ubicacion(id):
    ubicacion = db.get_or_404(PatUbicacion, id)
    ubicacion.activa = not ubicacion.activa
    db.session.commit()
    flash(f'La ubicación "{ubicacion.etiqueta}" quedó {"activa" if ubicacion.activa else "inactiva"}.', 'info')
    return _volver('ubicaciones')
