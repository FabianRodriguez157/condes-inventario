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

# Equipos y herramientas: los 4 estados. Materiales y consumibles: solo Operativo / Usado.
ESTADOS_EQUIPO = [
    'Operativo',
    'Regular',
    'En Mantenimiento',
    'Dañado',
]
ESTADOS_MATERIAL = [
    'Operativo',
    'Usado',
]
ESTADOS_ITEM = ESTADOS_EQUIPO + ['Usado']  # todos (para filtros generales)

# Categorías que se controlan como equipos (tienen desgaste/mantenimiento)
CATEGORIAS_EQUIPO = {'Herramientas', 'Equipos y Maquinaria'}
MARCA_GENERICA = 'Genérico'


def tipo_de_categoria(categoria):
    return 'equipos' if categoria in CATEGORIAS_EQUIPO else 'materiales'


def estados_para_categoria(categoria):
    return ESTADOS_EQUIPO if tipo_de_categoria(categoria) == 'equipos' else ESTADOS_MATERIAL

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
    marca = db.Column(db.String(80), default=MARCA_GENERICA)
    observaciones = db.Column(db.Text, nullable=True)

    # Estado físico del material, herramienta o equipo
    estado = db.Column(db.String(50), default='Operativo')

    cantidad_actual = db.Column(db.Integer, default=0)
    stock_minimo = db.Column(db.Integer, default=10)
    precio_unitario = db.Column(db.Float, default=0.0)
    fecha_creacion = db.Column(db.DateTime, default=datetime.now)
    # Borrado lógico: el ítem sale del inventario pero sus movimientos siguen en el kardex
    eliminado = db.Column(db.Boolean, default=False, nullable=False)
    fecha_eliminacion = db.Column(db.DateTime, nullable=True)

    @classmethod
    def activos(cls):
        return cls.query.filter(cls.eliminado.isnot(True))

    movimientos = db.relationship(
        'Movimiento',
        backref='insumo',
        lazy=True,
        cascade='all, delete-orphan',
    )
    existencias = db.relationship(
        'Existencia',
        backref='insumo',
        lazy=True,
        cascade='all, delete-orphan',
        order_by='Existencia.marca',
    )

    @property
    def existencias_con_stock(self):
        return [e for e in self.existencias if (e.cantidad or 0) > 0]

    def recalcular_stock(self):
        self.cantidad_actual = sum(e.cantidad or 0 for e in self.existencias)

    def existencia(self, marca, estado, ubicacion, crear=False):
        for e in self.existencias:
            if e.marca == marca and e.estado == estado and e.ubicacion == ubicacion:
                return e
        if crear:
            e = Existencia(marca=marca, estado=estado, ubicacion=ubicacion, cantidad=0)
            self.existencias.append(e)
            return e
        return None

    @property
    def ubicaciones(self):
        """Obras/almacenes donde hay stock de este ítem."""
        return sorted({e.ubicacion for e in self.existencias_con_stock if e.ubicacion})

    @property
    def ubicaciones_texto(self):
        return ', '.join(self.ubicaciones) or 'Sin stock'

    @property
    def es_equipo(self):
        return self.tipo == 'equipos'

    @property
    def max_cantidad(self):
        """Tope por operación: 5 cifras en materiales, 3 en herramientas/equipos."""
        return 999 if self.es_equipo else 99999

    @property
    def tipo(self):
        return tipo_de_categoria(self.categoria)

    @property
    def stock_bajo(self):
        # Las herramientas y equipos no manejan stock mínimo
        if self.es_equipo:
            return False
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
    responsable = db.Column(db.String(100), nullable=True)  # cargo
    responsable_nombre = db.Column(db.String(120), nullable=True)
    documento = db.Column(db.String(80), nullable=True)
    fecha = db.Column(db.DateTime, default=datetime.now)
    # Línea de existencia afectada (marca + estado)
    marca = db.Column(db.String(80), nullable=True)
    estado = db.Column(db.String(50), nullable=True)
    # Conformidad de ingreso (solo ENTRADA)
    costo_unitario = db.Column(db.Float, nullable=True)
    comprobante_numero = db.Column(db.String(20), nullable=True)
    comprobante_archivo = db.Column(db.String(255), nullable=True)
    # True cuando la foto ya pasó por la compresión (routes/compresion.py)
    comprobante_comprimido = db.Column(db.Boolean, default=False, nullable=True)
    # Vale de salida (solo SALIDA)
    receptor_nombre = db.Column(db.String(120), nullable=True)
    codigo_verificacion = db.Column(db.String(20), nullable=True)

    @property
    def responsable_texto(self):
        if self.responsable_nombre and self.responsable:
            texto = f'{self.responsable_nombre} ({self.responsable})'
        else:
            texto = self.responsable_nombre or self.responsable or ''
        if self.receptor_nombre:
            texto += f' — Recibe: {self.receptor_nombre}'
        return texto


class Existencia(db.Model):
    """Unidades de un ítem agrupadas por marca, estado y ubicación (p.ej. 2 taladros Bosch operativos en Marin)."""
    __tablename__ = 'existencias'
    __table_args__ = (db.UniqueConstraint('insumo_id', 'marca', 'estado', 'ubicacion', name='uq_existencia_ub'),)

    id = db.Column(db.Integer, primary_key=True)
    insumo_id = db.Column(db.Integer, db.ForeignKey('insumos.id', ondelete='CASCADE'), nullable=False, index=True)
    marca = db.Column(db.String(80), nullable=False)
    estado = db.Column(db.String(50), nullable=False)
    ubicacion = db.Column(db.String(120), nullable=True, index=True)
    cantidad = db.Column(db.Integer, nullable=False, default=0)

    @property
    def valor_total(self):
        return round((self.cantidad or 0) * (self.insumo.precio_unitario or 0.0), 2)

    @property
    def etiqueta(self):
        return f'{self.marca} · {self.estado} · {self.ubicacion or "Sin ubicación"}'


class Catalogo(db.Model):
    __tablename__ = 'catalogos'

    id = db.Column(db.Integer, primary_key=True)
    tipo = db.Column(db.String(30), nullable=False, index=True)
    categoria = db.Column(db.String(80), nullable=True)
    valor = db.Column(db.String(120), nullable=False)
    unidad_sugerida = db.Column(db.String(30), nullable=True)


MATERIALES_BASE = {
    'Materiales de Construcción': [
        ('Cemento Portland Tipo I 42.5kg', 'Bolsas'),
        ('Cemento Portland Tipo IP 42.5kg', 'Bolsas'),
        ('Arena Gruesa', 'm³'),
        ('Arena Fina', 'm³'),
        ('Piedra Chancada 1/2"', 'm³'),
        ('Hormigón', 'm³'),
        ('Fierro Corrugado 1/2"', 'Varillas'),
        ('Fierro Corrugado 3/8"', 'Varillas'),
        ('Fierro Corrugado 5/8"', 'Varillas'),
        ('Alambre Negro N° 16', 'Kg'),
        ('Clavos de Construcción 3"', 'Kg'),
        ('Ladrillo King Kong 18 Huecos', 'Millares'),
        ('Ladrillo Pandereta', 'Millares'),
        ('Ladrillo de Techo 15x30x30', 'Und'),
        ('Yeso en Bolsa 25kg', 'Bolsas'),
        ('Pintura Látex', 'Galones'),
        ('Impermeabilizante', 'Litros'),
        ('Triplay Fenólico 18mm', 'Planchas'),
        ('Madera Tornillo', 'Pies²'),
    ],
    'Herramientas': [
        ('Taladro Percutor', 'Und'),
        ('Amoladora Angular 4.5"', 'Und'),
        ('Amoladora Angular 7"', 'Und'),
        ('Martillo Demoledor', 'Und'),
        ('Carretilla Buggy', 'Und'),
        ('Pala Cuchara', 'Und'),
        ('Pico Punta y Pala', 'Und'),
        ('Wincha Métrica 5m', 'Und'),
        ('Nivel de Mano', 'Und'),
        ('Comba de 12 lb', 'Und'),
        ('Sierra Circular', 'Und'),
        ('Cizalla Manual', 'Und'),
        ('Badilejo', 'Und'),
        ('Plomada', 'Und'),
    ],
    'Equipos y Maquinaria': [
        ('Mezcladora de Concreto (Trompo)', 'Und'),
        ('Vibrador de Concreto', 'Und'),
        ('Compactadora Tipo Canguro', 'Und'),
        ('Plancha Compactadora', 'Und'),
        ('Generador Eléctrico', 'Und'),
        ('Andamio Metálico', 'Cuerpos'),
        ('Puntal Metálico Telescópico', 'Und'),
        ('Bomba Sumergible', 'Und'),
        ('Motosoldadora', 'Und'),
        ('Nivel Topográfico', 'Und'),
    ],
    'EPP y Seguridad': [
        ('Casco de Seguridad', 'Und'),
        ('Lentes de Seguridad', 'Und'),
        ('Guantes de Cuero / Badana', 'Pares'),
        ('Guantes Anticorte', 'Pares'),
        ('Botas Punta de Acero', 'Pares'),
        ('Botas de Jebe', 'Pares'),
        ('Chaleco Reflectivo', 'Und'),
        ('Arnés de Seguridad con Línea de Vida', 'Juegos'),
        ('Mascarilla / Respirador', 'Und'),
        ('Tapones Auditivos', 'Pares'),
        ('Cono de Seguridad', 'Und'),
        ('Malla de Seguridad Naranja', 'Rollos'),
    ],
    'Instalaciones Eléctricas y Sanitarias': [
        ('Cable Eléctrico THW 12 AWG', 'Rollos'),
        ('Cable Eléctrico THW 14 AWG', 'Rollos'),
        ('Tubo PVC Agua 1/2"', 'Tubos'),
        ('Tubo PVC Desagüe 4"', 'Tubos'),
        ('Tubo PVC Eléctrico SEL 3/4"', 'Tubos'),
        ('Codo PVC 90°', 'Und'),
        ('Pegamento PVC', 'Litros'),
        ('Tablero Eléctrico', 'Und'),
        ('Llave Termomagnética', 'Und'),
        ('Cinta Aislante', 'Und'),
    ],
    'Repuestos y Consumibles': [
        ('Disco de Corte Metal 4.5"', 'Und'),
        ('Disco Diamantado Concreto', 'Und'),
        ('Broca SDS Plus', 'Und'),
        ('Aceite de Motor 15W-40', 'Galones'),
        ('Combustible Diésel / Gasolina', 'Galones'),
        ('Electrodo 6011', 'Kg'),
        ('Grasa Multiuso', 'Kg'),
    ],
    'Otros': [
        ('Material Diverso de Obra', 'Und'),
    ],
}

UBICACIONES_BASE = [
    'Almacén Central',
    'Monserrat',
    'Marin',
    'Florencia',
    'Club Yanahuara',
    'Viena',
    'Los Cedros',
    'Costa Real',
    'Santa Maria',
    'Condes Residencial',
]
UBICACIONES_CONSERVAR = {'Almacén Central', 'Monserrat'}

UNIDADES_BASE = [
    'Und', 'Bolsas', 'Kg', 'Metros', 'm³', 'm²', 'Cajas', 'Litros',
    'Galones', 'Varillas', 'Tubos', 'Planchas', 'Rollos', 'Juegos',
    'Pares', 'Millares', 'Pies²', 'Cuerpos', 'Sacos',
]

MOTIVOS_ENTRADA_BASE = [
    'Compra a proveedor',
    'Stock inicial de almacén',
    'Devolución de obra',
    'Transferencia recibida',
    'Retorno de mantenimiento',
    'Ajuste de inventario (+)',
]

MOTIVOS_SALIDA_BASE = [
    'Despacho a frente de obra',
    'Consumo en construcción',
    'Préstamo de herramienta / equipo',
    'Envío a mantenimiento / reparación',
    'Transferencia a otro almacén',
    'Baja por daño o merma',
]

RESPONSABLES_BASE = [
    'Jefe de Almacén',
    'Almacenero de Obra',
    'Residente de Obra',
    'Maestro de Obra',
    'Logística y Compras',
    'Seguridad y Salud (SSOMA)',
]


def seed_catalogos_iniciales():
    """Inserta los catálogos base de constructora si aún no existen."""
    if Catalogo.query.count() > 0:
        return

    registros = []
    for cat, items in MATERIALES_BASE.items():
        for nombre, unidad in items:
            registros.append(Catalogo(tipo='material', categoria=cat, valor=nombre, unidad_sugerida=unidad))

    for u in UNIDADES_BASE:
        registros.append(Catalogo(tipo='unidad', valor=u))
    for ub in UBICACIONES_BASE:
        registros.append(Catalogo(tipo='ubicacion', valor=ub))
    for m in MOTIVOS_ENTRADA_BASE:
        registros.append(Catalogo(tipo='motivo_entrada', valor=m))
    for m in MOTIVOS_SALIDA_BASE:
        registros.append(Catalogo(tipo='motivo_salida', valor=m))
    for r in RESPONSABLES_BASE:
        registros.append(Catalogo(tipo='responsable', valor=r))
    registros.append(Catalogo(tipo='marca', valor=MARCA_GENERICA))

    db.session.add_all(registros)
    db.session.commit()


def migrar_tipos_y_marcas():
    """Una sola vez: agrega la marca Genérico, completa marcas vacías y ajusta estados de materiales."""
    marca_mig = 'tipos_marcas_2026_12'
    if Catalogo.query.filter_by(tipo='_migracion', valor=marca_mig).first():
        return
    if not Catalogo.query.filter_by(tipo='marca', valor=MARCA_GENERICA).first():
        db.session.add(Catalogo(tipo='marca', valor=MARCA_GENERICA))
    Insumo.query.filter((Insumo.marca.is_(None)) | (Insumo.marca == '')).update(
        {'marca': MARCA_GENERICA}, synchronize_session=False)
    # Un material no puede estar "En Mantenimiento" o "Regular": pasa a "Usado"
    Insumo.query.filter(
        ~Insumo.categoria.in_(CATEGORIAS_EQUIPO),
        ~Insumo.estado.in_(ESTADOS_MATERIAL),
    ).update({'estado': 'Usado'}, synchronize_session=False)
    db.session.add(Catalogo(tipo='_migracion', valor=marca_mig))
    db.session.commit()


def migrar_existencias():
    """Una sola vez: cada ítem con stock pasa a tener una línea de existencia con su marca y estado."""
    marca_mig = 'existencias_2026_12'
    if Catalogo.query.filter_by(tipo='_migracion', valor=marca_mig).first():
        return
    for it in Insumo.query.all():
        if not it.existencias and (it.cantidad_actual or 0) > 0:
            it.existencias.append(Existencia(marca=it.marca or MARCA_GENERICA, estado=it.estado or 'Operativo',
                                             cantidad=it.cantidad_actual))
    db.session.add(Catalogo(tipo='_migracion', valor=marca_mig))
    db.session.commit()


def migrar_ubicacion_existencias():
    """Una sola vez: la ubicación pasa a ser parte de cada línea de existencia."""
    marca_mig = 'existencias_ubicacion_2026_12'
    if Catalogo.query.filter_by(tipo='_migracion', valor=marca_mig).first():
        return
    from sqlalchemy import text
    dialecto = db.engine.dialect.name
    with db.engine.begin() as conn:
        if dialecto == 'postgresql':
            conn.execute(text('ALTER TABLE existencias DROP CONSTRAINT IF EXISTS uq_existencia'))
            conn.execute(text(
                'DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = \'uq_existencia_ub\') THEN '
                'ALTER TABLE existencias ADD CONSTRAINT uq_existencia_ub UNIQUE (insumo_id, marca, estado, ubicacion); '
                'END IF; END $$;'))
        elif dialecto == 'sqlite':
            # SQLite no permite quitar restricciones: se reconstruye la tabla
            sql = conn.execute(text("SELECT sql FROM sqlite_master WHERE name = 'existencias'")).scalar() or ''
            if 'uq_existencia_ub' not in sql:
                conn.execute(text('ALTER TABLE existencias RENAME TO existencias_old'))
                conn.execute(text(
                    'CREATE TABLE existencias (id INTEGER PRIMARY KEY, insumo_id INTEGER NOT NULL REFERENCES insumos(id) ON DELETE CASCADE, '
                    'marca VARCHAR(80) NOT NULL, estado VARCHAR(50) NOT NULL, ubicacion VARCHAR(120), cantidad INTEGER NOT NULL, '
                    'CONSTRAINT uq_existencia_ub UNIQUE (insumo_id, marca, estado, ubicacion))'))
                conn.execute(text('INSERT INTO existencias (id, insumo_id, marca, estado, ubicacion, cantidad) '
                                  'SELECT id, insumo_id, marca, estado, ubicacion, cantidad FROM existencias_old'))
                conn.execute(text('DROP TABLE existencias_old'))
                conn.execute(text('CREATE INDEX IF NOT EXISTS ix_existencias_insumo_id ON existencias (insumo_id)'))
                conn.execute(text('CREATE INDEX IF NOT EXISTS ix_existencias_ubicacion ON existencias (ubicacion)'))
    for e in Existencia.query.filter(Existencia.ubicacion.is_(None)).all():
        e.ubicacion = e.insumo.ubicacion or 'Almacén Central'
    # Herramientas y equipos: sin stock mínimo
    Insumo.query.filter(Insumo.categoria.in_(CATEGORIAS_EQUIPO)).update({'stock_minimo': 0, 'unidad': 'Und'}, synchronize_session=False)
    db.session.add(Catalogo(tipo='_migracion', valor=marca_mig))
    db.session.commit()


def migrar_ubicaciones_obras():
    """Reemplaza una sola vez la lista de obras/almacenes por la vigente de la empresa."""
    marca = 'ubicaciones_2026_11'
    if Catalogo.query.filter_by(tipo='_migracion', valor=marca).first():
        return

    actuales = Catalogo.query.filter_by(tipo='ubicacion').all()
    for registro in actuales:
        if registro.valor not in UBICACIONES_CONSERVAR:
            db.session.delete(registro)
    existentes = {r.valor for r in actuales if r.valor in UBICACIONES_CONSERVAR}
    for valor in UBICACIONES_BASE:
        if valor not in existentes:
            db.session.add(Catalogo(tipo='ubicacion', valor=valor))
    db.session.add(Catalogo(tipo='_migracion', valor=marca))
    db.session.commit()


def obtener_datos_catalogos():
    """Devuelve diccionarios y listas ordenadas para llenar todos los desplegables."""
    todos = Catalogo.query.order_by(Catalogo.valor.asc()).all()
    materiales_por_cat = {cat: [] for cat in CATEGORIAS_CONSTRUCTORA}
    ubicaciones = []
    unidades = []
    motivos_entrada = []
    motivos_salida = []
    responsables = []
    marcas = []

    for c in todos:
        if c.tipo == 'material':
            cat = c.categoria if c.categoria in materiales_por_cat else 'Otros'
            materiales_por_cat[cat].append({'nombre': c.valor, 'unidad': c.unidad_sugerida or 'Und'})
        elif c.tipo == 'ubicacion':
            ubicaciones.append(c.valor)
        elif c.tipo == 'unidad':
            unidades.append(c.valor)
        elif c.tipo == 'motivo_entrada':
            motivos_entrada.append(c.valor)
        elif c.tipo == 'motivo_salida':
            motivos_salida.append(c.valor)
        elif c.tipo == 'responsable':
            responsables.append(c.valor)
        elif c.tipo == 'marca':
            marcas.append(c.valor)

    return {
        'materiales_por_categoria': materiales_por_cat,
        'ubicaciones_lista': ubicaciones,
        'marcas_lista': marcas,
        'unidades_lista': unidades,
        'motivos_entrada': motivos_entrada,
        'motivos_salida': motivos_salida,
        'responsables_lista': responsables,
    }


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
