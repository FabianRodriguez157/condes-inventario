"""Filtros compartidos entre las vistas (inventario, kardex) y sus reportes PDF.

Así el PDF siempre muestra exactamente lo mismo que la pantalla con los filtros aplicados.
"""
from datetime import datetime, timedelta

from sqlalchemy import or_

from models.insumo import CATEGORIAS_EQUIPO, Existencia, Insumo, Movimiento, db
from routes.pdf_utils import esc


def _txt(args, clave):
    return (args.get(clave) or '').strip()


def _fecha(valor):
    try:
        return datetime.strptime(valor, '%Y-%m-%d')
    except (TypeError, ValueError):
        return None


def filtrar_insumos(args):
    """Devuelve (query, filtros, meta_pdf). 'tipo' = materiales | equipos | vacío (todos)."""
    f = {
        'tipo': _txt(args, 'tipo') if _txt(args, 'tipo') in ('materiales', 'equipos') else '',
        'q': _txt(args, 'q'),
        'categoria': _txt(args, 'categoria'),
        'ubicacion': _txt(args, 'ubicacion'),
        'estado': _txt(args, 'estado'),
        'stock_bajo': args.get('stock_bajo') == '1' or args.get('solo_criticos') == '1',
    }
    meta = []
    query = Insumo.activos()
    if f['tipo'] == 'equipos':
        query = query.filter(Insumo.categoria.in_(CATEGORIAS_EQUIPO))
        meta.append('<b>Vista:</b> Equipos y Herramientas')
    elif f['tipo'] == 'materiales':
        query = query.filter(~Insumo.categoria.in_(CATEGORIAS_EQUIPO))
        meta.append('<b>Vista:</b> Materiales y Consumibles')
    if f['q']:
        patron = f"%{f['q']}%"
        en_ubic = db.session.query(Existencia.insumo_id).filter(Existencia.ubicacion.ilike(patron), Existencia.cantidad > 0)
        query = query.filter(or_(Insumo.nombre.ilike(patron), Insumo.codigo.ilike(patron),
                                 Insumo.id.in_(en_ubic), Insumo.marca.ilike(patron)))
        meta.append(f"<b>Búsqueda:</b> {esc(f['q'])}")
    if f['categoria'] and f['categoria'] != 'Todas':
        query = query.filter(Insumo.categoria == f['categoria'])
        meta.append(f"<b>Categoría:</b> {esc(f['categoria'])}")
    if f['ubicacion'] and f['ubicacion'] != 'Todas':
        en_ubic = db.session.query(Existencia.insumo_id).filter(Existencia.ubicacion == f['ubicacion'], Existencia.cantidad > 0)
        query = query.filter(Insumo.id.in_(en_ubic))
        meta.append(f"<b>Obra/Almacén:</b> {esc(f['ubicacion'])}")
    if f['estado'] and f['estado'] != 'Todos':
        con_estado = db.session.query(Existencia.insumo_id).filter(Existencia.estado == f['estado'], Existencia.cantidad > 0)
        query = query.filter(or_(Insumo.id.in_(con_estado),
                                 (Insumo.estado == f['estado']) & (Insumo.cantidad_actual == 0)))
        meta.append(f"<b>Estado:</b> {esc(f['estado'])}")
    if f['stock_bajo']:
        query = query.filter(~Insumo.categoria.in_(CATEGORIAS_EQUIPO), Insumo.cantidad_actual <= Insumo.stock_minimo)
        meta.append('<b>Filtro:</b> Solo stock bajo')
    return query, f, meta


def filtrar_movimientos(args):
    """Devuelve (query, filtros, meta_pdf) para el kardex general y su PDF."""
    tipo = _txt(args, 'tipo').upper()
    try:
        insumo_id = int(args.get('insumo_id') or 0)
    except ValueError:
        insumo_id = 0
    f = {
        'tipo': tipo if tipo in ('ENTRADA', 'SALIDA') else '',
        'insumo_id': insumo_id,
        'q': _txt(args, 'q'),
        'ubicacion': _txt(args, 'ubicacion'),
        'categoria': _txt(args, 'categoria'),
        'desde': _txt(args, 'desde') if _fecha(_txt(args, 'desde')) else '',
        'hasta': _txt(args, 'hasta') if _fecha(_txt(args, 'hasta')) else '',
    }
    meta = []
    query = Movimiento.query.join(Insumo)
    if f['tipo']:
        query = query.filter(Movimiento.tipo == f['tipo'])
        meta.append(f"<b>Tipo:</b> {f['tipo']}")
    if f['insumo_id'] > 0:
        query = query.filter(Movimiento.insumo_id == f['insumo_id'])
        it = db.session.get(Insumo, f['insumo_id'])
        if it:
            meta.append(f'<b>Ítem:</b> {esc(it.codigo)} {esc(it.nombre)}')
    if f['q']:
        patron = f"%{f['q']}%"
        query = query.filter(or_(
            Insumo.nombre.ilike(patron), Insumo.codigo.ilike(patron), Movimiento.motivo.ilike(patron),
            Movimiento.obra_proyecto.ilike(patron), Movimiento.responsable.ilike(patron),
            Movimiento.responsable_nombre.ilike(patron), Movimiento.documento.ilike(patron),
        ))
        meta.append(f"<b>Búsqueda:</b> {esc(f['q'])}")
    if f['ubicacion'] and f['ubicacion'] != 'Todas':
        query = query.filter(Movimiento.obra_proyecto == f['ubicacion'])
        meta.append(f"<b>Obra/Almacén:</b> {esc(f['ubicacion'])}")
    if f['categoria'] and f['categoria'] != 'Todas':
        query = query.filter(Insumo.categoria == f['categoria'])
        meta.append(f"<b>Categoría:</b> {esc(f['categoria'])}")
    if f['desde']:
        query = query.filter(Movimiento.fecha >= _fecha(f['desde']))
    if f['hasta']:
        query = query.filter(Movimiento.fecha < _fecha(f['hasta']) + timedelta(days=1))
    if f['desde'] or f['hasta']:
        d = _fecha(f['desde']).strftime('%d/%m/%Y') if f['desde'] else 'inicio'
        h = _fecha(f['hasta']).strftime('%d/%m/%Y') if f['hasta'] else 'hoy'
        meta.append(f'<b>Periodo:</b> {d} — {h}')
    return query, f, meta


def hay_filtros(f):
    return any(v for k, v in f.items() if k not in ('tipo_vista',) and v not in ('', 0, False, 'Todas', 'Todos'))
