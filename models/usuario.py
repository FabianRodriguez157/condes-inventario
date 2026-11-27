import os
from datetime import datetime
from werkzeug.security import check_password_hash, generate_password_hash
from models.insumo import db

ROLES_USUARIO = {
    'administrador': 'Administrador',
    'logistica': 'Logística (Patrimonio)',
    'logistica_obras': 'Logística de Obras',
}


class Usuario(db.Model):
    __tablename__ = 'usuarios'

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(60), unique=True, nullable=False, index=True)
    nombre_completo = db.Column(db.String(120), nullable=False)
    rol = db.Column(db.String(30), nullable=False)  # administrador | logistica | logistica_obras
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


def seed_admin_inicial():
    """Crea la cuenta administradora inicial si la tabla de usuarios está vacía."""
    if Usuario.query.count() > 0:
        return

    admin_user = (os.environ.get('ADMIN_USER') or 'admin').strip().lower()
    admin_pass = os.environ.get('ADMIN_INITIAL_PASSWORD') or ''
    # Sin clave en el entorno no se crea nada: se usa `flask crear-usuario` en el servidor
    if len(admin_pass) < 8:
        return

    admin = Usuario(
        username=admin_user,
        nombre_completo='Administrador General',
        rol='administrador',
        activo=True,
    )
    admin.set_password(admin_pass, debe_cambiar=True)
    db.session.add(admin)
    db.session.commit()
