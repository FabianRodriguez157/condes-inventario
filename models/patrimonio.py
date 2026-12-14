"""Inventario de Patrimonio: bienes controlados uno por uno (independiente del inventario de obra).

Todas las tablas llevan el prefijo pat_. El plan por etapas está en docs/plan_inventario_patrimonio.md.
"""
from datetime import datetime

from models.insumo import db

TIPOS_UBICACION = {
    'sede': 'Sede u oficina',
    'obra': 'Obra',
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
    fecha_creacion = db.Column(db.DateTime, default=datetime.now)

    @property
    def ejemplo_codigo(self):
        return f'PAT-{self.prefijo}-0001'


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


def seed_patrimonio_inicial():
    """Carga las categorías base solo la primera vez."""
    if PatCategoria.query.first():
        return
    for nombre, prefijo in CATEGORIAS_INICIALES:
        db.session.add(PatCategoria(nombre=nombre, prefijo=prefijo))
    db.session.commit()
