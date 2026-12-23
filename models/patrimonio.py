"""Inventario de Patrimonio: bienes controlados uno por uno (independiente del inventario de obra).

Todas las tablas llevan el prefijo pat_. El plan por etapas está en docs/plan_inventario_patrimonio.md.
"""
from datetime import date, datetime, timedelta

from sqlalchemy import event, inspect

from models.insumo import db

# Subcarpeta de los archivos dentro del volumen de comprobantes
CARPETA_PATRIMONIO = 'patrimonio'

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
    'baja_solicitada': ('Baja solicitada', 'danger'),
    'baja': ('Dado de baja', 'secondary'),
}

# tipo -> (nombre, aclaración)
TIPOS_MANTENIMIENTO = {
    'preventivo': ('Preventivo', 'programado'),
    'correctivo': ('Correctivo', 'por una falla'),
}
TIPOS_VENCIMIENTO = {
    'mantenimiento': 'Próximo mantenimiento',
    'garantia': 'Garantía',
    'soat': 'SOAT',
    'revision_tecnica': 'Revisión técnica',
}
DIAS_AVISO_VENCIMIENTO = 30

MOTIVOS_BAJA = {
    'dano': 'Daño irreparable',
    'obsoleto': 'Obsolescencia',
    'robo': 'Robo',
    'perdida': 'Pérdida',
    'venta': 'Venta',
    'donacion': 'Donación',
}
ESTADOS_BAJA = {
    'pendiente': ('Por resolver', 'warning'),
    'aprobada': ('Aprobada', 'success'),
    'rechazada': ('Rechazada', 'danger'),
    'anulada': ('Retirada', 'secondary'),
}

# tipo de evento -> (etiqueta, ícono)
TIPOS_EVENTO = {
    'alta': ('Registro del bien', 'bi-plus-circle'),
    'edicion': ('Datos modificados', 'bi-pencil'),
    'foto': ('Foto agregada', 'bi-camera'),
    'compra': ('Comprobante de compra agregado', 'bi-file-earmark-text'),
    'ocs': ('Vinculado con un equipo detectado', 'bi-pc-display'),
    'ocs_desvinculo': ('Desvinculado de OCS', 'bi-x-circle'),
    'hardware': ('Cambio de hardware detectado', 'bi-cpu'),
    'entrega': ('Entregado a un responsable', 'bi-person-check'),
    'devolucion': ('Devuelto', 'bi-box-arrow-in-left'),
    'traslado': ('Trasladado', 'bi-arrow-left-right'),
    'acta_firmada': ('Acta firmada agregada', 'bi-pen'),
    'acta_corregida': ('Acta corregida antes de firmar', 'bi-arrow-counterclockwise'),
    'servicio': ('Servicio de mantenimiento', 'bi-tools'),
    'servicio_editado': ('Datos del servicio corregidos', 'bi-tools'),
    'mantenimiento_envio': ('Enviado a mantenimiento', 'bi-wrench'),
    'mantenimiento_fin': ('Volvió de mantenimiento', 'bi-check2-circle'),
    'vencimientos': ('Vencimientos actualizados', 'bi-calendar-event'),
    'inventario': ('Inventario físico', 'bi-clipboard-check'),
    'baja_solicitada': ('Baja solicitada', 'bi-hourglass-split'),
    'baja_aprobada': ('Dado de baja', 'bi-trash'),
    'baja_rechazada': ('Baja rechazada', 'bi-x-circle'),
    'baja_anulada': ('Solicitud de baja retirada', 'bi-arrow-counterclockwise'),
}

TIPOS_ACTA = {
    'entrega': 'Entrega',
    'devolucion': 'Devolución',
    'traslado': 'Traslado',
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
    tasa = db.Column(db.Numeric(5, 2), nullable=True)  # % de depreciación al año; vacía: sin definir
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


class PatDocumento(db.Model):
    """Archivo adjunto. Uno solo puede servir a varios bienes (una factura por 10 sillas).

    Al reemplazarlo se agrega otro: el anterior sigue disponible desde el historial.
    """
    __tablename__ = 'pat_documentos'

    id = db.Column(db.Integer, primary_key=True)
    tipo = db.Column(db.String(20), nullable=False)  # foto | compra | acta | baja | mantenimiento
    archivo = db.Column(db.String(255), nullable=False)
    comprimido = db.Column(db.Boolean, default=False, nullable=False)
    subido_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=True)
    fecha = db.Column(db.DateTime, default=datetime.now, nullable=False)

    @property
    def es_pdf(self):
        return self.archivo.lower().endswith('.pdf')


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
    fecha_uso = db.Column(db.Date, nullable=True)  # inicio de uso, si fue después de la compra
    costo = db.Column(db.Numeric(12, 2), nullable=True)  # soles, sin IGV
    proveedor = db.Column(db.String(120), nullable=True)
    comprobante_numero = db.Column(db.String(30), nullable=True)
    comprobante_id = db.Column(db.Integer, db.ForeignKey('pat_documentos.id'), nullable=True)
    foto_id = db.Column(db.Integer, db.ForeignKey('pat_documentos.id'), nullable=True)
    responsable_id = db.Column(db.Integer, db.ForeignKey('pat_trabajadores.id'), nullable=True, index=True)
    etiqueta_impresa = db.Column(db.DateTime, nullable=True)  # última vez que se imprimió su etiqueta
    observaciones = db.Column(db.Text, nullable=True)
    creado_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=True)
    fecha_creacion = db.Column(db.DateTime, default=datetime.now, nullable=False)

    categoria = db.relationship('PatCategoria', lazy='joined')
    ubicacion = db.relationship('PatUbicacion', lazy='joined')
    creado_por = db.relationship('Usuario')
    comprobante = db.relationship('PatDocumento', foreign_keys=[comprobante_id])
    foto = db.relationship('PatDocumento', foreign_keys=[foto_id])
    responsable = db.relationship('PatTrabajador', back_populates='bienes')
    eventos = db.relationship('PatEvento', back_populates='bien', order_by='PatEvento.id.desc()')
    detectado = db.relationship('PatDetectado', back_populates='bien', uselist=False)

    @property
    def inicio_depreciacion(self):
        return self.fecha_uso or self.fecha_compra

    @property
    def editable(self):
        return self.situacion not in ('baja', 'baja_solicitada')

    @property
    def marca_modelo(self):
        return ' '.join(x for x in (self.marca, self.modelo) if x)

    @property
    def situacion_etiqueta(self):
        return SITUACIONES.get(self.situacion, (self.situacion, 'secondary'))[0]

    @property
    def situacion_color(self):
        return SITUACIONES.get(self.situacion, (self.situacion, 'secondary'))[1]


class PatEvento(db.Model):
    """Historial de un bien. Solo se agrega: un error se corrige con un evento nuevo."""
    __tablename__ = 'pat_eventos'

    id = db.Column(db.Integer, primary_key=True)
    bien_id = db.Column(db.Integer, db.ForeignKey('pat_bienes.id'), nullable=False, index=True)
    tipo = db.Column(db.String(20), nullable=False)  # ver TIPOS_EVENTO
    detalle = db.Column(db.String(300), nullable=True)
    # [{'campo': 'Ubicación', 'antes': '...', 'despues': '...'}] con los textos de ese momento
    cambios = db.Column(db.JSON, nullable=True)
    documento_id = db.Column(db.Integer, db.ForeignKey('pat_documentos.id'), nullable=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=True)
    usuario_nombre = db.Column(db.String(120), nullable=True)
    fecha = db.Column(db.DateTime, default=datetime.now, nullable=False)

    bien = db.relationship('PatBien', back_populates='eventos')
    documento = db.relationship('PatDocumento')

    @property
    def etiqueta(self):
        return TIPOS_EVENTO.get(self.tipo, (self.tipo, 'bi-circle'))[0]

    @property
    def icono(self):
        return TIPOS_EVENTO.get(self.tipo, (self.tipo, 'bi-circle'))[1]


@event.listens_for(PatEvento, 'before_update')
@event.listens_for(PatEvento, 'before_delete')
def _historial_inalterable(_mapper, _conexion, _evento):
    raise RuntimeError('El historial de un bien no se modifica ni se borra.')


def registrar_evento(bien, tipo, usuario, detalle=None, cambios=None, documento=None):
    """Agrega un evento al historial; se guarda con el commit de quien lo llama.

    usuario None: lo registró el sistema (p. ej. la sincronización con OCS).
    """
    evento = PatEvento(bien=bien, tipo=tipo, detalle=detalle, cambios=cambios, documento=documento,
                       usuario_id=usuario.id if usuario else None,
                       usuario_nombre=usuario.nombre_completo if usuario else 'Sistema (OCS)')
    db.session.add(evento)
    return evento


def migrar_eventos_de_alta():
    """Los bienes registrados antes de existir el historial reciben su evento de alta."""
    sin_historial = PatBien.query.filter(~PatBien.eventos.any()).all()
    for b in sin_historial:
        db.session.add(PatEvento(
            bien=b, tipo='alta', fecha=b.fecha_creacion, usuario_id=b.creado_por_id,
            usuario_nombre=b.creado_por.nombre_completo if b.creado_por else None))
    if sin_historial:
        db.session.commit()


class PatDetectado(db.Model):
    """Equipo informado por otro sistema (por ahora OCS Inventory), esperando registro o ya vinculado."""
    __tablename__ = 'pat_detectados'
    __table_args__ = (db.UniqueConstraint('origen', 'id_externo', name='uq_pat_detectado'),)

    id = db.Column(db.Integer, primary_key=True)
    origen = db.Column(db.String(20), nullable=False, default='ocs')
    id_externo = db.Column(db.String(40), nullable=False)  # su identificador en OCS
    nombre = db.Column(db.String(120), nullable=False)  # nombre del equipo en la red
    serie = db.Column(db.String(80), nullable=True)
    fabricante = db.Column(db.String(80), nullable=True)
    modelo = db.Column(db.String(80), nullable=True)
    tipo = db.Column(db.String(40), nullable=True)  # Notebook, Desktop...
    datos = db.Column(db.JSON, nullable=True)  # sistema operativo, procesador, memoria, disco, IP, MAC, monitores
    ultimo_reporte = db.Column(db.DateTime, nullable=True)  # última vez que el agente reportó a OCS
    ultima_lectura = db.Column(db.DateTime, nullable=True)  # última vez que Patrimonio lo leyó de OCS
    primera_vez = db.Column(db.DateTime, default=datetime.now, nullable=False)
    bien_id = db.Column(db.Integer, db.ForeignKey('pat_bienes.id'), nullable=True, unique=True)
    descartado = db.Column(db.Boolean, default=False, nullable=False)

    bien = db.relationship('PatBien', back_populates='detectado')

    @property
    def fabricante_modelo(self):
        if self.fabricante and self.modelo and self.modelo.lower().startswith(self.fabricante.lower()):
            return self.modelo  # «ASUS PRIME H510M», no «ASUS ASUS PRIME H510M»
        return ' '.join(x for x in (self.fabricante, self.modelo) if x)


# Campo del trabajador -> (cómo se nombra uno, título de la lista)
class PatRed(db.Model):
    """Red interna que explora el propio sistema en busca de equipos."""
    __tablename__ = 'pat_redes'

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(80), nullable=False)
    cidr = db.Column(db.String(18), nullable=False, unique=True)  # 192.168.1.0/24


TIPOS_CATALOGO = {'cargo': ('un cargo', 'Cargos'), 'area': ('un área', 'Áreas')}


class PatCatalogo(db.Model):
    """Cargos y áreas que se pueden elegir para un trabajador."""
    __tablename__ = 'pat_catalogos'
    __table_args__ = (db.UniqueConstraint('tipo', 'nombre', name='uq_pat_catalogo'),)

    id = db.Column(db.Integer, primary_key=True)
    tipo = db.Column(db.String(10), nullable=False)  # ver TIPOS_CATALOGO
    nombre = db.Column(db.String(80), nullable=False)
    activo = db.Column(db.Boolean, default=True, nullable=False)


def migrar_cargos_y_areas():
    """Los cargos y áreas escritos a mano pasan al catálogo. Si solo cambian mayúsculas o tildes, se unifican."""
    from routes.importar_excel import normalizar
    for tipo in TIPOS_CATALOGO:
        columna = getattr(PatTrabajador, tipo)
        catalogo = {normalizar(c.nombre): c.nombre for c in PatCatalogo.query.filter_by(tipo=tipo)}
        usados = db.session.query(columna, db.func.count()).filter(columna.isnot(None), columna != '') \
            .group_by(columna).order_by(db.func.count().desc(), columna).all()
        for nombre, _ in usados:  # primero el más usado: es el que queda
            clave = normalizar(nombre)
            if clave not in catalogo:
                catalogo[clave] = nombre
                db.session.add(PatCatalogo(tipo=tipo, nombre=nombre))
            elif catalogo[clave] != nombre:
                PatTrabajador.query.filter(columna == nombre).update({tipo: catalogo[clave]})
    db.session.commit()


class PatTrabajador(db.Model):
    """Persona que puede tener bienes a su cargo. No necesita cuenta en el sistema."""
    __tablename__ = 'pat_trabajadores'

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(120), nullable=False)  # nombres y apellidos juntos: se busca, ordena e imprime así
    nombres = db.Column(db.String(60), nullable=True)  # vacío en quien se registró con un solo campo
    apellidos = db.Column(db.String(60), nullable=True)
    dni = db.Column(db.String(12), unique=True, nullable=True)  # DNI o carné de extranjería
    correo = db.Column(db.String(120), nullable=True)
    telefono = db.Column(db.String(20), nullable=True)
    cargo = db.Column(db.String(80), nullable=True)
    area = db.Column(db.String(80), nullable=True)
    activo = db.Column(db.Boolean, default=True, nullable=False)
    fecha_creacion = db.Column(db.DateTime, default=datetime.now, nullable=False)

    bienes = db.relationship('PatBien', back_populates='responsable', order_by='PatBien.codigo')
    actas = db.relationship('PatActa', back_populates='trabajador', foreign_keys='PatActa.trabajador_id')

    @property
    def descripcion(self):
        return ' · '.join(x for x in (self.cargo, self.area) if x)

    @property
    def nombre_corto(self):
        """Primer nombre e inicial del primer apellido («María Q.»), para lo que ve gente sin cuenta."""
        if self.nombres:
            nombre, apellido = self.nombres.split()[:1], (self.apellidos or '').split()[:1]
        else:  # registrado con un solo campo: se toma la primera palabra como nombre y la segunda como apellido
            partes = self.nombre.split()
            nombre, apellido = partes[:1], partes[1:2]
        return ' '.join(nombre + [f'{a[0].upper()}.' for a in apellido])


class PatActa(db.Model):
    """Acta de entrega, devolución o traslado de uno o varios bienes. Se imprime en PDF para firmar.

    trabajador: quien recibe (entrega, traslado) o quien devuelve. origen: en un traslado, quien los tenía.
    """
    __tablename__ = 'pat_actas'

    id = db.Column(db.Integer, primary_key=True)
    numero = db.Column(db.Integer, unique=True, nullable=False)
    tipo = db.Column(db.String(20), nullable=False, default='entrega')
    trabajador_id = db.Column(db.Integer, db.ForeignKey('pat_trabajadores.id'), nullable=False, index=True)
    ubicacion_id = db.Column(db.Integer, db.ForeignKey('pat_ubicaciones.id'), nullable=True)
    fecha = db.Column(db.Date, nullable=False)  # día de la entrega
    observaciones = db.Column(db.Text, nullable=True)
    # Copia de los datos al emitirla: el acta impresa no cambia si después se edita el trabajador
    trabajador_nombre = db.Column(db.String(120), nullable=False)
    trabajador_dni = db.Column(db.String(12), nullable=True)
    trabajador_cargo = db.Column(db.String(80), nullable=True)
    trabajador_area = db.Column(db.String(80), nullable=True)
    motivo = db.Column(db.String(300), nullable=True)
    origen_id = db.Column(db.Integer, db.ForeignKey('pat_trabajadores.id'), nullable=True)
    origen_nombre = db.Column(db.String(120), nullable=True)
    origen_dni = db.Column(db.String(12), nullable=True)
    origen_cargo = db.Column(db.String(80), nullable=True)
    autoriza_nombre = db.Column(db.String(120), nullable=True)  # vacío: se llena a mano al firmar
    autoriza_dni = db.Column(db.String(12), nullable=True)
    autoriza_cargo = db.Column(db.String(80), nullable=True)
    documento_relacionado = db.Column(db.String(80), nullable=True)
    firmada_id = db.Column(db.Integer, db.ForeignKey('pat_documentos.id'), nullable=True)  # foto o PDF del acta ya firmada
    creado_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=True)
    creado_por_nombre = db.Column(db.String(120), nullable=True)
    fecha_creacion = db.Column(db.DateTime, default=datetime.now, nullable=False)

    trabajador = db.relationship('PatTrabajador', back_populates='actas', foreign_keys=[trabajador_id])
    origen = db.relationship('PatTrabajador', foreign_keys=[origen_id])
    ubicacion = db.relationship('PatUbicacion')
    firmada = db.relationship('PatDocumento')
    detalle = db.relationship('PatActaBien', back_populates='acta', order_by='PatActaBien.orden',
                              cascade='all, delete-orphan')

    @property
    def numero_texto(self):
        return f'{self.numero:06d}'

    @property
    def tipo_etiqueta(self):
        return TIPOS_ACTA.get(self.tipo, self.tipo)


class PatActaBien(db.Model):
    """Bien incluido en un acta, con su condición, ubicación y costo en ese momento."""
    __tablename__ = 'pat_acta_bienes'

    acta_id = db.Column(db.Integer, db.ForeignKey('pat_actas.id'), primary_key=True)
    bien_id = db.Column(db.Integer, db.ForeignKey('pat_bienes.id'), primary_key=True, index=True)
    orden = db.Column(db.Integer, nullable=False, default=0)
    condicion = db.Column(db.String(20), nullable=False)
    ubicacion = db.Column(db.String(220), nullable=True)
    valor = db.Column(db.Numeric(12, 2), nullable=True)
    # Cómo estaba el bien antes del acta, para deshacerla si se corrige antes de firmar. Vacío en actas antiguas
    antes = db.Column(db.JSON, nullable=True)

    acta = db.relationship('PatActa', back_populates='detalle')
    bien = db.relationship('PatBien')


class PatMantenimiento(db.Model):
    """Servicio hecho a un bien, o en curso mientras el bien está en mantenimiento."""
    __tablename__ = 'pat_mantenimientos'

    id = db.Column(db.Integer, primary_key=True)
    bien_id = db.Column(db.Integer, db.ForeignKey('pat_bienes.id'), nullable=False, index=True)
    tipo = db.Column(db.String(20), nullable=False)  # ver TIPOS_MANTENIMIENTO
    estado = db.Column(db.String(20), nullable=False, index=True)  # en_curso | terminado
    fecha_inicio = db.Column(db.Date, nullable=False)
    fecha_fin = db.Column(db.Date, nullable=True)
    descripcion = db.Column(db.Text, nullable=False)
    trabajo = db.Column(db.Text, nullable=True)  # lo que se hizo, anotado al volver
    proveedor = db.Column(db.String(120), nullable=True)
    costo = db.Column(db.Numeric(12, 2), nullable=True)  # soles, sin IGV
    documento_id = db.Column(db.Integer, db.ForeignKey('pat_documentos.id'), nullable=True)
    creado_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=True)
    creado_por_nombre = db.Column(db.String(120), nullable=True)
    cerrado_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=True)
    cerrado_por_nombre = db.Column(db.String(120), nullable=True)
    fecha_creacion = db.Column(db.DateTime, default=datetime.now, nullable=False)

    bien = db.relationship('PatBien', backref=db.backref(
        'mantenimientos', order_by='(PatMantenimiento.fecha_inicio.desc(), PatMantenimiento.id.desc())'))
    documento = db.relationship('PatDocumento')

    @property
    def tipo_etiqueta(self):
        return TIPOS_MANTENIMIENTO.get(self.tipo, (self.tipo, ''))[0]

    @property
    def costo_texto(self):
        return '' if self.costo is None else f', S/ {self.costo:,.2f}'


class PatVencimiento(db.Model):
    """Fecha vigente de cada tipo por bien. Las anteriores quedan en el historial."""
    __tablename__ = 'pat_vencimientos'
    __table_args__ = (db.UniqueConstraint('bien_id', 'tipo', name='uq_pat_vencimiento'),)

    id = db.Column(db.Integer, primary_key=True)
    bien_id = db.Column(db.Integer, db.ForeignKey('pat_bienes.id'), nullable=False)
    tipo = db.Column(db.String(20), nullable=False)  # ver TIPOS_VENCIMIENTO
    fecha = db.Column(db.Date, nullable=False, index=True)

    bien = db.relationship('PatBien', backref=db.backref(
        'vencimientos', order_by='PatVencimiento.fecha', cascade='all, delete-orphan'))

    @property
    def tipo_etiqueta(self):
        return TIPOS_VENCIMIENTO.get(self.tipo, self.tipo)


def vencimientos_por_avisar():
    """Vencidos o por vencer pronto, de bienes que no están dados de baja."""
    return PatVencimiento.query.join(PatVencimiento.bien).filter(
        PatBien.situacion != 'baja', PatVencimiento.fecha <= date.today() + timedelta(days=DIAS_AVISO_VENCIMIENTO))


pat_campana_ubicaciones = db.Table(
    'pat_campana_ubicaciones',
    db.Column('campana_id', db.Integer, db.ForeignKey('pat_campanas.id'), primary_key=True),
    db.Column('ubicacion_id', db.Integer, db.ForeignKey('pat_ubicaciones.id'), primary_key=True),
)


class PatCampana(db.Model):
    """Inventario físico de una sede o de un área."""
    __tablename__ = 'pat_campanas'

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(240), nullable=False)
    abierta = db.Column(db.Boolean, default=True, nullable=False, index=True)
    fecha_apertura = db.Column(db.DateTime, default=datetime.now, nullable=False)
    abierta_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=True)
    abierta_por_nombre = db.Column(db.String(120), nullable=True)
    fecha_cierre = db.Column(db.DateTime, nullable=True)
    cerrada_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=True)
    cerrada_por_nombre = db.Column(db.String(120), nullable=True)

    ubicaciones = db.relationship('PatUbicacion', secondary=pat_campana_ubicaciones, order_by='PatUbicacion.area')
    detalle = db.relationship('PatCampanaBien', back_populates='campana', cascade='all, delete-orphan')


class PatCampanaBien(db.Model):
    """Un bien dentro de un inventario físico: esperado ahí según el sistema, o encontrado sin esperarlo."""
    __tablename__ = 'pat_campana_detalle'
    __table_args__ = (db.UniqueConstraint('campana_id', 'bien_id', name='uq_pat_campana_bien'),)

    id = db.Column(db.Integer, primary_key=True)
    campana_id = db.Column(db.Integer, db.ForeignKey('pat_campanas.id'), nullable=False)
    bien_id = db.Column(db.Integer, db.ForeignKey('pat_bienes.id'), nullable=False, index=True)
    esperado = db.Column(db.Boolean, nullable=False)
    ubicacion_sistema_id = db.Column(db.Integer, db.ForeignKey('pat_ubicaciones.id'), nullable=False)
    condicion_sistema = db.Column(db.String(20), nullable=False)
    ubicacion_hallada_id = db.Column(db.Integer, db.ForeignKey('pat_ubicaciones.id'), nullable=True)  # vacía: sin contar
    condicion_hallada = db.Column(db.String(20), nullable=True)  # solo si es distinta de la del sistema
    nota = db.Column(db.String(200), nullable=True)
    visto_en = db.Column(db.DateTime, nullable=True)
    visto_por_nombre = db.Column(db.String(120), nullable=True)
    ajustado_en = db.Column(db.DateTime, nullable=True)
    ajustado_por_nombre = db.Column(db.String(120), nullable=True)

    campana = db.relationship('PatCampana', back_populates='detalle')
    bien = db.relationship('PatBien')
    ubicacion_sistema = db.relationship('PatUbicacion', foreign_keys=[ubicacion_sistema_id])
    ubicacion_hallada = db.relationship('PatUbicacion', foreign_keys=[ubicacion_hallada_id])

    @property
    def resultado(self):
        if self.ubicacion_hallada_id is None:
            return 'no_encontrado'
        return 'encontrado' if self.ubicacion_hallada_id == self.ubicacion_sistema_id else 'otro_lugar'

    @property
    def tiene_ajuste(self):
        """Se encontró, pero en otro lugar o en otra condición que la del sistema."""
        return self.resultado == 'otro_lugar' or bool(self.condicion_hallada)


class PatBaja(db.Model):
    """Solicitud de baja de un bien: una persona la pide y otra la resuelve."""
    __tablename__ = 'pat_bajas'

    id = db.Column(db.Integer, primary_key=True)
    bien_id = db.Column(db.Integer, db.ForeignKey('pat_bienes.id'), nullable=False, index=True)
    motivo = db.Column(db.String(20), nullable=False)  # ver MOTIVOS_BAJA
    sustento = db.Column(db.Text, nullable=False)
    documento_id = db.Column(db.Integer, db.ForeignKey('pat_documentos.id'), nullable=False)
    situacion_anterior = db.Column(db.String(20), nullable=False)  # a la que vuelve si no se aprueba
    estado = db.Column(db.String(20), nullable=False, default='pendiente', index=True)  # ver ESTADOS_BAJA
    solicitado_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=True)
    solicitado_por_nombre = db.Column(db.String(120), nullable=True)
    fecha = db.Column(db.DateTime, default=datetime.now, nullable=False)
    resuelto_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=True)
    resuelto_por_nombre = db.Column(db.String(120), nullable=True)
    fecha_resolucion = db.Column(db.DateTime, nullable=True)
    comentario = db.Column(db.String(200), nullable=True)

    bien = db.relationship('PatBien', backref=db.backref('bajas', order_by='PatBaja.id.desc()'))
    documento = db.relationship('PatDocumento')

    @property
    def motivo_etiqueta(self):
        return MOTIVOS_BAJA.get(self.motivo, self.motivo)

    @property
    def estado_etiqueta(self):
        return ESTADOS_BAJA.get(self.estado, (self.estado, ''))[0]

    @property
    def estado_color(self):
        return ESTADOS_BAJA.get(self.estado, ('', 'secondary'))[1]


class PatDepreciacion(db.Model):
    """Una sola fila: lo que se aplica a toda la depreciación. Las tasas van en cada categoría."""
    __tablename__ = 'pat_depreciacion'

    id = db.Column(db.Integer, primary_key=True)
    minimo = db.Column(db.Numeric(12, 2), nullable=False, default=0)  # un bien que costó menos no se deprecia
    actualizado_en = db.Column(db.DateTime, default=datetime.now, nullable=False)
    actualizado_por_nombre = db.Column(db.String(120), nullable=True)


class PatEtiqueta(db.Model):
    """Código reservado en una etiqueta en blanco: el bien se registra después, al escanearla."""
    __tablename__ = 'pat_etiquetas'

    id = db.Column(db.Integer, primary_key=True)
    codigo = db.Column(db.String(20), unique=True, nullable=False)
    categoria_id = db.Column(db.Integer, db.ForeignKey('pat_categorias.id'), nullable=False)
    bien_id = db.Column(db.Integer, db.ForeignKey('pat_bienes.id'), nullable=True, unique=True)
    creado_por_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=True)
    fecha = db.Column(db.DateTime, default=datetime.now, nullable=False)

    categoria = db.relationship('PatCategoria')
    bien = db.relationship('PatBien')


@event.listens_for(PatBien, 'before_update')
@event.listens_for(PatEtiqueta, 'before_update')
def _identidad_inmutable(mapper, conexion, objeto):
    """El código y el id se asignan al crear y no cambian nunca: están en etiquetas, actas e historial."""
    for campo in ('id', 'codigo'):
        if inspect(objeto).attrs[campo].history.has_changes():
            raise ValueError(f'El {campo} de {type(objeto).__name__} no se puede cambiar.')


def _codigo(categoria, numero):
    return f'PAT-{categoria.prefijo}-{numero:04d}'


def _avanzar_correlativo(categoria, cantidad):
    """Sube el correlativo dentro de la transacción actual y devuelve el último número.

    El UPDATE bloquea la fila hasta el commit, así que dos registros simultáneos
    nunca reciben el mismo número.
    """
    PatCategoria.query.filter_by(id=categoria.id).update(
        {PatCategoria.ultimo_numero: PatCategoria.ultimo_numero + cantidad}, synchronize_session=False)
    db.session.refresh(categoria)
    return categoria.ultimo_numero


def reservar_etiquetas(categoria, cantidad, usuario):
    """Reserva códigos seguidos para etiquetas en blanco; se guardan con el commit de quien llama."""
    ultimo = _avanzar_correlativo(categoria, cantidad)
    etiquetas = [PatEtiqueta(codigo=_codigo(categoria, n), categoria_id=categoria.id, creado_por_id=usuario.id)
                 for n in range(ultimo - cantidad + 1, ultimo + 1)]
    db.session.add_all(etiquetas)
    return etiquetas


def siguiente_codigo_bien(categoria):
    """Reserva el siguiente código de la categoría dentro de la transacción actual."""
    return _codigo(categoria, _avanzar_correlativo(categoria, 1))


def seed_patrimonio_inicial():
    """Carga las categorías base solo la primera vez."""
    if PatCategoria.query.first():
        return
    for nombre, prefijo in CATEGORIAS_INICIALES:
        db.session.add(PatCategoria(nombre=nombre, prefijo=prefijo))
    db.session.commit()
