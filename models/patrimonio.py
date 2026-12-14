"""Inventario de Patrimonio: bienes controlados uno por uno (independiente del inventario de obra).

Todas las tablas llevan el prefijo pat_. El plan por etapas está en docs/plan_inventario_patrimonio.md.
"""
from datetime import datetime

from models.insumo import db

TIPOS_UBICACION = {
    'sede': 'Sede u oficina',
    'obra': 'Obra',
}

CONDICIONES = ['Bueno', 'Regular', 'Malo']

# Dónde está el bien en su ciclo de vida (distinto de su condición física)
SITUACIONES = {
    'disponible': ('Disponible', 'success'),
    'asignado': ('Asignado', 'primary'),
    'mantenimiento': ('En mantenimiento', 'warning'),
    'baja': ('Dado de baja', 'secondary'),
}

# (nombre, prefijo del código patrimonial: PAT-COM-0001)
CATEGORIAS_INICIALES = [
    ('Equipos de Cómputo', 'COM'),
    ('Mobiliario', 'MOB'),
    ('Vehículos', 'VEH'),
    ('Maquinaria y Equipos', 'MAQ'),
    ('Comunicaciones y Redes', 'RED'),
    ('Otros', 'OTR'),
]


class PatCategoria(db.Model):
    __tablename__ = 'pat_categorias'

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(80), unique=True, nullable=False)
    prefijo = db.Column(db.String(4), unique=True, nullable=False)
    activa = db.Column(db.Boolean, default=True, nullable=False)
    # Último correlativo entregado. Solo sube: un código nunca se reutiliza
    ultimo_numero = db.Column(db.Integer, default=0, server_default='0', nullable=False)
    fecha_creacion = db.Column(db.DateTime, default=datetime.now)

    @property
    def ejemplo_codigo(self):
        return f'PAT-{self.prefijo}-0001'

    @property
    def en_uso(self):
        """Ya entregó códigos: su prefijo queda fijo."""
        return (self.ultimo_numero or 0) > 0


class PatUbicacion(db.Model):
    """Lugar donde puede estar un bien: un área de una sede, o una obra."""
    __tablename__ = 'pat_ubicaciones'
    __table_args__ = (db.UniqueConstraint('nombre', 'area', name='uq_pat_ubicacion'),)

    id = db.Column(db.Integer, primary_key=True)
    tipo = db.Column(db.String(10), nullable=False, default='sede')  # ver TIPOS_UBICACION
    nombre = db.Column(db.String(120), nullable=False)
    # Vacío (no NULL) cuando no se indica: así la restricción única también lo cubre
    area = db.Column(db.String(80), nullable=False, default='')
    activa = db.Column(db.Boolean, default=True, nullable=False)
    fecha_creacion = db.Column(db.DateTime, default=datetime.now)

    @property
    def etiqueta(self):
        return f'{self.nombre} — {self.area}' if self.area else self.nombre


class PatBien(db.Model):
    """Un bien físico: cada laptop, silla o camioneta es un registro propio."""
    __tablename__ = 'pat_bienes'

    id = db.Column(db.Integer, primary_key=True)
    codigo = db.Column(db.String(20), unique=True, nullable=False)
    nombre = db.Column(db.String(120), nullable=False)
    categoria_id = db.Column(db.Integer, db.ForeignKey('pat_categorias.id'), nullable=False, index=True)
    ubicacion_id = db.Column(db.Integer, db.ForeignKey('pat_ubicaciones.id'), nullable=False, index=True)
    marca = db.Column(db.String(80), nullable=True)
    modelo = db.Column(db.String(80), nullable=True)
    serie = db.Column(db.String(80), nullable=True, index=True)  # en mayúsculas
    codigo_anterior = db.Column(db.String(50), nullable=True)
    condicion = db.Column(db.String(20), nullable=False, default='Bueno')
    situacion = db.Column(db.String(20), nullable=False, default='disponible', index=True)
    fecha_compra = db.Column(db.Date, nullable=True)
    costo = db.Column(db.Numeric(12, 2), nullable=True)  # soles, sin IGV
    observaciones = db.Column(db.Text, nullable=True)
    creado_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=True)
    fecha_creacion = db.Column(db.DateTime, default=datetime.now, nullable=False)

    categoria = db.relationship('PatCategoria', lazy='joined')
    ubicacion = db.relationship('PatUbicacion', lazy='joined')
    creado_por = db.relationship('Usuario')

    @property
    def marca_modelo(self):
        return ' '.join(x for x in (self.marca, self.modelo) if x)

    @property
    def situacion_etiqueta(self):
        return SITUACIONES.get(self.situacion, (self.situacion, 'secondary'))[0]

    @property
    def situacion_color(self):
        return SITUACIONES.get(self.situacion, (self.situacion, 'secondary'))[1]


def siguiente_codigo_bien(categoria):
    """Reserva el siguiente código de la categoría dentro de la transacción actual.

    El UPDATE bloquea la fila hasta el commit, así que dos registros simultáneos
    nunca reciben el mismo número.
    """
    PatCategoria.query.filter_by(id=categoria.id).update(
        {PatCategoria.ultimo_numero: PatCategoria.ultimo_numero + 1}, synchronize_session=False)
    db.session.refresh(categoria)
    return f'PAT-{categoria.prefijo}-{categoria.ultimo_numero:04d}'


def seed_patrimonio_inicial():
    """Carga las categorías base solo la primera vez."""
    if PatCategoria.query.first():
        return
    for nombre, prefijo in CATEGORIAS_INICIALES:
        db.session.add(PatCategoria(nombre=nombre, prefijo=prefijo))
    db.session.commit()
