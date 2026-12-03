import os
from datetime import datetime
from werkzeug.security import check_password_hash, generate_password_hash
from models.insumo import db

ROLES_USUARIO = {
    'superadmin': 'Super Administrador',
    'administrador': 'Administrador',
    'logistica': 'Logística (Patrimonio)',
    'jefe_inventario_obras': 'Jefe de Inventario (Obras)',
    'logistica_obras': 'Almacenero (Logística de Obras)',
    'residente': 'Residente de Obra',
    'visualizador': 'Visualizador',
}

ROLES_SELECTOR = {'superadmin', 'administrador'}
# Pueden eliminar registros del inventario (el historial del kardex solo lo borra el superadmin)
ROLES_ELIMINAR = {'superadmin', 'administrador', 'jefe_inventario_obras'}
# Pueden ver y editar Catálogos, y asignar almaceneros a una obra/almacén
ROLES_CATALOGO = {'superadmin', 'administrador', 'jefe_inventario_obras'}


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
    # Almaceneros y residentes: obra/almacén fijo al que están asignados
    ubicacion_asignada = db.Column(db.String(120), nullable=True)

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

    @property
    def puede_ver_catalogo(self):
        return self.rol in ROLES_CATALOGO

    @property
    def es_visualizador(self):
        return self.rol == 'visualizador'

    @property
    def es_almacenero(self):
        return self.rol == 'logistica_obras'

    @property
    def puede_eliminar_registros(self):
        return self.rol in ROLES_ELIMINAR

    @property
    def es_residente(self):
        return self.rol == 'residente'

    @property
    def solo_consulta(self):
        """Residente y visualizador: ven el inventario sin registrar movimientos."""
        return self.rol in ('residente', 'visualizador')

    @property
    def puede_solicitar(self):
        """Solo el residente pide material (para la obra a la que está asignado)."""
        return self.rol == 'residente'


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
