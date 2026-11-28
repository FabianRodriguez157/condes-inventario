import os
from datetime import datetime
from werkzeug.security import check_password_hash, generate_password_hash
from models.insumo import db

ROLES_USUARIO = {
    'superadmin': 'Super Administrador',
    'administrador': 'Administrador',
    'logistica': 'Logística (Patrimonio)',
    'logistica_obras': 'Logística de Obras',
}

ROLES_SELECTOR = {'superadmin', 'administrador'}


class Usuario(db.Model):
    __tablename__ = 'usuarios'

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(60), unique=True, nullable=False, index=True)
    nombre_completo = db.Column(db.String(120), nullable=False)
    rol = db.Column(db.String(30), nullable=False)  # superadmin | administrador | logistica | logistica_obras
    password_hash = db.Column(db.String(256), nullable=False)
    debe_cambiar_password = db.Column(db.Boolean, default=True, nullable=False)
    activo = db.Column(db.Boolean, default=True, nullable=False)
    fecha_creacion = db.Column(db.DateTime, default=datetime.now)
    ultimo_acceso = db.Column(db.DateTime, nullable=True)

    def set_password(self, raw_password, debe_cambiar=False):
        """Almacena la contraseña usando hash scrypt con salt criptográfico por usuario."""
        self.password_hash = generate_password_hash(raw_password, method='scrypt')
        self.debe_cambiar_password = debe_cambiar

    def check_password(self, raw_password):
        if not raw_password or not self.password_hash:
            return False
        return check_password_hash(self.password_hash, raw_password)

    @property
    def rol_etiqueta(self):
        return ROLES_USUARIO.get(self.rol, self.rol)

    @property
    def es_superadmin(self):
        return self.rol == 'superadmin'

    @property
    def puede_elegir_inventario(self):
        return self.rol in ROLES_SELECTOR


def seed_superadmin_inicial():
    """Crea (o promueve) la cuenta Super Administrador si aún no existe ninguna."""
    if Usuario.query.filter_by(rol='superadmin').first():
        return

    username = (os.environ.get('SUPERADMIN_USER') or 'equipoti').strip().lower()
    clave = os.environ.get('SUPERADMIN_INITIAL_PASSWORD') or ''

    existente = Usuario.query.filter_by(username=username).first()
    if existente:
        existente.rol = 'superadmin'
        existente.activo = True
        db.session.commit()
        return

    # Sin clave en el entorno no se crea nada: se usa `flask crear-usuario` en el servidor
    if len(clave) < 8:
        return

    superadmin = Usuario(
        username=username,
        nombre_completo='Equipo TI',
        rol='superadmin',
        activo=True,
    )
    superadmin.set_password(clave, debe_cambiar=True)
    db.session.add(superadmin)
    db.session.commit()
