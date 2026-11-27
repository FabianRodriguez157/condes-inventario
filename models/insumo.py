from datetime import datetime
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

CATEGORIAS_CONSTRUCTORA = [
    'Materiales de Construcción',
    'Herramientas',
    'Equipos y Maquinaria',
    'EPP y Seguridad',
    'Instalaciones Eléctricas y Sanitarias',
    'Repuestos y Consumibles',
    'Otros',
]

PREFIJOS_CATEGORIA = {
    'Materiales de Construcción': 'MAT',
    'Herramientas': 'HER',
    'Equipos y Maquinaria': 'EQP',
    'EPP y Seguridad': 'EPP',
    'Instalaciones Eléctricas y Sanitarias': 'INS',
    'Repuestos y Consumibles': 'REP',
    'Otros': 'OTR',
}

PREFIJOS_MOVIMIENTO = {
    'ENTRADA': 'ING',
    'SALIDA': 'SAL',
}

ESTADOS_ITEM = [
    'Operativo',
    'Regular',
    'En Mantenimiento',
    'Dañado',
]

UNIDADES_SUGERIDAS = [
    'Und',
    'Bolsas',
    'Kg',
    'Metros',
    'm³',
    'm²',
    'Cajas',
    'Litros',
    'Galones',
    'Varillas',
    'Juegos',
    'Pares',
    'Rollos',
]


class Insumo(db.Model):
    __tablename__ = 'insumos'

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(120), nullable=False)
    codigo = db.Column(db.String(50), unique=True, nullable=False)
    categoria = db.Column(db.String(80), nullable=False)
    unidad = db.Column(db.String(20), nullable=False)
    ubicacion = db.Column(db.String(120))
    observaciones = db.Column(db.Text, nullable=True)

    # Estado físico del material, herramienta o equipo
    estado = db.Column(db.String(50), default='Operativo')

    cantidad_actual = db.Column(db.Integer, default=0)
    stock_minimo = db.Column(db.Integer, default=10)
    precio_unitario = db.Column(db.Float, default=0.0)
    fecha_creacion = db.Column(db.DateTime, default=datetime.now)

    movimientos = db.relationship(
        'Movimiento',
        backref='insumo',
        lazy=True,
        cascade='all, delete-orphan',
    )

    @property
    def stock_bajo(self):
        return (self.cantidad_actual or 0) <= (self.stock_minimo or 0)

    @property
    def valor_total(self):
        return round((self.cantidad_actual or 0) * (self.precio_unitario or 0.0), 2)


class Movimiento(db.Model):
    __tablename__ = 'movimientos'

    id = db.Column(db.Integer, primary_key=True)
    insumo_id = db.Column(db.Integer, db.ForeignKey('insumos.id'), nullable=False)
    tipo = db.Column(db.String(10), nullable=False)  # ENTRADA | SALIDA
    cantidad = db.Column(db.Integer, nullable=False)
    saldo_anterior = db.Column(db.Integer, default=0)
    saldo_resultante = db.Column(db.Integer, default=0)
    motivo = db.Column(db.String(200))
    obra_proyecto = db.Column(db.String(120), nullable=True)
    responsable = db.Column(db.String(100), nullable=True)
    documento = db.Column(db.String(80), nullable=True)
    fecha = db.Column(db.DateTime, default=datetime.now)


def generar_siguiente_codigo(columna, prefijo, ancho=4):
    """Genera el siguiente código secuencial uniforme con formato PREFIJO-0001."""
    patron = f'{prefijo}-%'
    existentes = db.session.query(columna).filter(columna.like(patron)).all()
    max_num = 0
    for (val,) in existentes:
        if not val:
            continue
        sufijo = val[len(prefijo) + 1:]
        if sufijo.isdigit():
            max_num = max(max_num, int(sufijo))
    return f'{prefijo}-{max_num + 1:0{ancho}d}'


def siguiente_codigo_insumo(categoria):
    prefijo = PREFIJOS_CATEGORIA.get(categoria, 'OTR')
    return generar_siguiente_codigo(Insumo.codigo, prefijo)


def siguiente_codigo_movimiento(tipo):
    prefijo = PREFIJOS_MOVIMIENTO.get((tipo or '').upper(), 'MOV')
    return generar_siguiente_codigo(Movimiento.documento, prefijo)


def mapa_codigos_categorias():
    return {cat: siguiente_codigo_insumo(cat) for cat in CATEGORIAS_CONSTRUCTORA}
