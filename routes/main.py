from flask import Blueprint, render_template
from sqlalchemy import func
from models.insumo import CATEGORIAS_EQUIPO, Insumo, Movimiento, db

main_bp = Blueprint('main', __name__)


@main_bp.route('/obra')
def dashboard():
    total_items = db.session.query(func.sum(Insumo.cantidad_actual)).filter(Insumo.eliminado.isnot(True)).scalar() or 0
    total_registros = Insumo.activos().count()
    total_categorias = db.session.query(Insumo.categoria).filter(Insumo.eliminado.isnot(True)).distinct().count()

    items_bajos = (
        Insumo.activos()
        .filter(~Insumo.categoria.in_(CATEGORIAS_EQUIPO), Insumo.cantidad_actual <= Insumo.stock_minimo)
        .order_by(Insumo.cantidad_actual.asc())
        .all()
    )
    alertas_bajas = len(items_bajos)

    valor_inventario = (
        db.session.query(func.sum(Insumo.cantidad_actual * Insumo.precio_unitario)).filter(Insumo.eliminado.isnot(True)).scalar() or 0.0
    )

    datos_categoria = (
        db.session.query(
            Insumo.categoria,
            func.sum(Insumo.cantidad_actual),
            func.count(Insumo.id),
        )
        .filter(Insumo.eliminado.isnot(True))
        .group_by(Insumo.categoria)
        .order_by(func.sum(Insumo.cantidad_actual).desc())
        .all()
    )

    ultimos_movimientos = (
        Movimiento.query
        .order_by(Movimiento.fecha.desc(), Movimiento.id.desc())
        .limit(8)
        .all()
    )

    return render_template(
        'dashboard.html',
        total_items=total_items,
        total_registros=total_registros,
        total_categorias=total_categorias,
        alertas_bajas=alertas_bajas,
        items_bajos=items_bajos,
        valor_inventario=valor_inventario,
        datos_categoria=datos_categoria,
        ultimos_movimientos=ultimos_movimientos,
    )
