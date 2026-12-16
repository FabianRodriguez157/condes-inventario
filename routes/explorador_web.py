"""Patrimonio: redes que explora el propio sistema, sin pasar por OCS.

El trabajo lo hace explorador.py en su contenedor. Aquí se administran las redes, se le pide explorar y se guarda
lo que encuentra en la misma bandeja que lo de OCS. Los archivos compartidos se describen en explorador.py.
"""
import os
import time
import uuid

from flask import current_app, flash, jsonify, redirect, request, url_for
from sqlalchemy.exc import IntegrityError

import explorador
from models.insumo import db
from models.patrimonio import PatRed
from models.usuario import ROLES_SELECTOR
from routes import red
from routes.auth import solo_roles
from routes.patrimonio import patrimonio_bp

MAX_REDES = 30
LATIDO_VENCIDO_SEG = 60


def carpeta():
    return current_app.config.get('EXPLORADOR_DIR') or os.path.join(current_app.instance_path, 'explorador')


def _encargar(explorar=False, solo=None):
    """Deja al explorador la lista de redes y, si se pide, qué explorar: solo una red o todas.

    Si el pedido anterior sigue esperando, se suman los dos.
    """
    anterior = explorador.leer_json('redes.json', carpeta())
    pedido, elegidas = anterior.get('pedido'), anterior.get('pedido_redes')
    if explorar:
        en_espera = pedido and pedido != explorador.leer_json('estado.json', carpeta()).get('pedido')
        if not solo or (en_espera and not elegidas):
            elegidas = None
        else:
            elegidas = [*(elegidas if en_espera else []), solo]
        pedido = uuid.uuid4().hex
    explorador.guardar_json('redes.json', {
        'redes': [{'cidr': r.cidr, 'nombre': r.nombre} for r in PatRed.query.order_by(PatRed.nombre)],
        'pedido': pedido, 'pedido_redes': elegidas}, carpeta())


def estado():
    """Lo que está haciendo el explorador, para mostrarlo."""
    e = explorador.leer_json('estado.json', carpeta())
    pedido = explorador.leer_json('redes.json', carpeta()).get('pedido')
    activo = abs(time.time() - (e.get('latido') or 0)) < LATIDO_VENCIDO_SEG
    return {'activo': activo, 'trabajando': activo and bool(e.get('trabajando') or (pedido and pedido != e.get('pedido'))),
            'detalle': e.get('detalle') or '', 'directas': e.get('directas') or []}


def importar_resultados():
    """Guarda en la bandeja las exploraciones terminadas que todavía no se recogieron."""
    for nombre in explorador.resultados(carpeta()):
        resultado = explorador.leer_json(nombre, carpeta())
        try:
            red.guardar_explorados(resultado)
        except IntegrityError:
            db.session.rollback()  # otra pestaña lo está guardando a la vez
            return
        resumenes = ultimos()
        for r in resultado.get('redes') or []:
            resumenes[r.get('cidr')] = {**r, 'fecha': red.fecha_corta(resultado.get('fecha'))}
        explorador.guardar_json('ultimos.json', {'redes': resumenes}, carpeta())
        try:
            os.remove(os.path.join(carpeta(), nombre))
        except FileNotFoundError:
            pass


def ultimos():
    """{cidr: último resultado de esa red}."""
    return explorador.leer_json('ultimos.json', carpeta()).get('redes') or {}


def _volver():
    return redirect(url_for('patrimonio.bandeja_red') + '#redes')


@patrimonio_bp.route('/ocs/red/estado')
def estado_explorador():
    e = estado()
    importar_resultados()
    return jsonify(activo=e['activo'], trabajando=e['trabajando'], detalle=e['detalle'])


@patrimonio_bp.route('/ocs/red/explorar', methods=['POST'])
def explorar():
    solo = request.form.get('cidr') or None
    if not PatRed.query.count() or (solo and not PatRed.query.filter_by(cidr=solo).first()):
        flash('Agrega primero la red que quieres explorar.', 'warning')
    elif estado()['trabajando']:
        flash('Ya hay una exploración en marcha.', 'info')
    else:
        _encargar(True, solo)
    return _volver()


@patrimonio_bp.route('/ocs/red/redes', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def agregar_red():
    nombre = ' '.join(request.form.get('nombre', '').split())[:80]
    try:
        nueva = explorador.red_permitida(request.form.get('cidr'))
        if not nombre:
            raise ValueError('Ponle un nombre a la red, por ejemplo «Oficina principal».')
        redes = PatRed.query.all()
        if len(redes) >= MAX_REDES:
            raise ValueError(f'Se pueden tener hasta {MAX_REDES} redes.')
        for r in redes:
            if nueva.overlaps(explorador.red_permitida(r.cidr)):
                raise ValueError(f'Esa red ya está incluida en «{r.nombre}» ({r.cidr}).')
    except ValueError as e:
        flash(str(e), 'danger')
        return _volver()
    db.session.add(PatRed(nombre=nombre, cidr=str(nueva)))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash('Esa red ya estaba agregada.', 'warning')
        return _volver()
    _encargar(True, str(nueva))
    flash(f'Red «{nombre}» ({nueva}) agregada.', 'success')
    return _volver()


@patrimonio_bp.route('/ocs/red/redes/<int:id>/quitar', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def quitar_red(id):
    r = db.get_or_404(PatRed, id)
    nombre = r.nombre
    db.session.delete(r)
    db.session.commit()
    _encargar()
    flash(f'Red «{nombre}» quitada: ya no se explora. Lo que ya se encontró se conserva.', 'info')
    return _volver()
