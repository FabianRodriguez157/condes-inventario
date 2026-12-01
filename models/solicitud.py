from datetime import datetime

from models.insumo import db

ESTADOS_SOLICITUD = {
    'pendiente': ('Pendiente', 'secondary'),
    'aceptada': ('Aceptada', 'success'),
    'en_espera': ('En espera', 'warning'),
    'negada': ('Negada', 'danger'),
    'atendida': ('Atendida', 'primary'),
}
# Estados que puede poner el almacenero / jefe al responder
ESTADOS_RESPUESTA = ('aceptada', 'en_espera', 'negada')
# Solo se puede responder (o cambiar la respuesta) mientras esté pendiente o en espera
ESTADOS_ABIERTOS = ('pendiente', 'en_espera')


class Solicitud(db.Model):
    """Pedido de material de un residente/visualizador a logística de obras."""
    __tablename__ = 'solicitudes'

    id = db.Column(db.Integer, primary_key=True)
    solicitante_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False)
    insumo_id = db.Column(db.Integer, db.ForeignKey('insumos.id', ondelete='CASCADE'), nullable=False)
    cantidad = db.Column(db.Integer, nullable=False)
    obra = db.Column(db.String(120), nullable=False)  # destino de los materiales
    motivo = db.Column(db.String(200), nullable=True)  # del catálogo de motivos de salida
    mensaje = db.Column(db.Text, nullable=True)  # descripción libre
    estado = db.Column(db.String(20), nullable=False, default='pendiente', index=True)
    respuesta = db.Column(db.Text, nullable=True)
    respondido_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=True)
    movimiento_id = db.Column(db.Integer, db.ForeignKey('movimientos.id'), nullable=True)
    fecha = db.Column(db.DateTime, default=datetime.now, nullable=False)
    fecha_respuesta = db.Column(db.DateTime, nullable=True)
    # False cuando hay una respuesta nueva que el solicitante aún no ve
    visto_solicitante = db.Column(db.Boolean, nullable=False, default=True)

    solicitante = db.relationship('Usuario', foreign_keys=[solicitante_id])
    respondido_por = db.relationship('Usuario', foreign_keys=[respondido_por_id])
    insumo = db.relationship('Insumo')
    movimiento = db.relationship('Movimiento')

    @property
    def numero(self):
        return f'SOL-{self.id:04d}'

    @property
    def abierta(self):
        return self.estado in ESTADOS_ABIERTOS

    @property
    def estado_etiqueta(self):
        return ESTADOS_SOLICITUD.get(self.estado, (self.estado, 'secondary'))[0]

    @property
    def estado_color(self):
        return ESTADOS_SOLICITUD.get(self.estado, (self.estado, 'secondary'))[1]
