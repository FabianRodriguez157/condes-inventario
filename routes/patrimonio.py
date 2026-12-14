"""Inventario de Patrimonio. El acceso al módulo completo se controla en routes/auth.py (ROLES_PATRIMONIO)."""
import re

from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError

from models.insumo import Catalogo, db
from models.patrimonio import TIPOS_UBICACION, PatCategoria, PatUbicacion
from models.usuario import ROLES_SELECTOR
from routes.auth import solo_roles

patrimonio_bp = Blueprint('patrimonio', __name__, url_prefix='/patrimonio')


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
    return render_template(
        'patrimonio/panel.html',
        categorias=PatCategoria.query.filter_by(activa=True).order_by(PatCategoria.nombre).all(),
        ubicaciones=PatUbicacion.query.filter_by(activa=True).order_by(PatUbicacion.nombre, PatUbicacion.area).all(),
    )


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
