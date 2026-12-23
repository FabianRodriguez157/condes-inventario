import os
from flask import Flask
from sqlalchemy import inspect, text
from werkzeug.middleware.proxy_fix import ProxyFix
from config import Config
from models.insumo import (
    db,
    CATEGORIAS_CONSTRUCTORA,
    ESTADOS_ITEM,
    migrar_tipos_y_marcas,
    migrar_existencias,
    migrar_ubicacion_existencias,
    migrar_ubicaciones_obras,
    ESTADOS_EQUIPO,
    ESTADOS_MATERIAL,
    obtener_datos_catalogos,
    seed_catalogos_iniciales,
)

from models.patrimonio import migrar_cargos_y_areas, migrar_eventos_de_alta, seed_patrimonio_inicial
from models.usuario import seed_superadmin_inicial
from routes.auth import auth_bp, registrar_protecciones
from routes.cli import registrar_comandos
from routes.main import main_bp
from routes.inventory import inventory_bp
from routes.patrimonio import patrimonio_bp
import routes.pat_bajas  # noqa: E402,F401
import routes.pat_inventario  # noqa: E402,F401
import routes.pat_mantenimiento  # noqa: E402,F401
import routes.pat_reportes  # noqa: E402,F401
import routes.pat_trabajadores  # noqa: E402,F401  (ídem)
import routes.explorador_web  # noqa: E402,F401  (ídem)
import routes.pat_red  # noqa: E402,F401  (ídem)
import routes.pat_responsables  # noqa: E402,F401  (agrega sus rutas al blueprint de Patrimonio)
from routes.reports import reports_bp
from routes.solicitudes import contar_pendientes, solicitudes_bp, solicitudes_para_salida
import models.solicitud  # noqa: F401  (registra la tabla)


def _ensure_schema_columns():
    """Agrega columnas nuevas si se conecta a una base de datos existente de versiones previas."""
    inspector = inspect(db.engine)
    migrations = {
        'existencias': {
            'ubicacion': 'VARCHAR(120)',
        },
        'solicitudes': {
            'motivo': 'VARCHAR(200)',
        },
        'usuarios': {
            'ubicacion_asignada': 'VARCHAR(120)',
        },
        'pat_categorias': {
            'ultimo_numero': 'INTEGER DEFAULT 0 NOT NULL',
            'tasa': 'NUMERIC(5, 2)',
        },
        'pat_bienes': {
            'proveedor': 'VARCHAR(120)',
            'comprobante_numero': 'VARCHAR(30)',
            'comprobante_id': 'INTEGER REFERENCES pat_documentos(id)',
            'foto_id': 'INTEGER REFERENCES pat_documentos(id)',
            'etiqueta_impresa': 'TIMESTAMP',
            'fecha_uso': 'DATE',
            'responsable_id': 'INTEGER REFERENCES pat_trabajadores(id)',
        },
        'pat_trabajadores': {
            'nombres': 'VARCHAR(60)',
            'apellidos': 'VARCHAR(60)',
            'correo': 'VARCHAR(120)',
            'telefono': 'VARCHAR(20)',
        },
        'pat_actas': {
            'motivo': 'VARCHAR(300)',
            'origen_id': 'INTEGER REFERENCES pat_trabajadores(id)',
            'origen_nombre': 'VARCHAR(120)',
            'origen_dni': 'VARCHAR(12)',
            'origen_cargo': 'VARCHAR(80)',
            'autoriza_nombre': 'VARCHAR(120)',
            'autoriza_dni': 'VARCHAR(12)',
            'autoriza_cargo': 'VARCHAR(80)',
            'documento_relacionado': 'VARCHAR(80)',
        },
        'pat_acta_bienes': {
            'ubicacion': 'VARCHAR(220)',
            'valor': 'NUMERIC(12, 2)',
            'antes': 'JSON',
        },
        'pat_eventos': {
            'documento_id': 'INTEGER REFERENCES pat_documentos(id)',
        },
        'insumos': {
            'stock_minimo': 'INTEGER DEFAULT 10',
            'precio_unitario': 'FLOAT DEFAULT 0.0',
            'marca': 'VARCHAR(80)',
            'fecha_creacion': 'TIMESTAMP',
            'eliminado': 'BOOLEAN DEFAULT FALSE NOT NULL',
            'fecha_eliminacion': 'TIMESTAMP',
        },
        'movimientos': {
            'saldo_anterior': 'INTEGER DEFAULT 0',
            'saldo_resultante': 'INTEGER DEFAULT 0',
            'obra_proyecto': 'VARCHAR(120)',
            'responsable': 'VARCHAR(100)',
            'responsable_nombre': 'VARCHAR(120)',
            'documento': 'VARCHAR(80)',
            'costo_unitario': 'FLOAT',
            'marca': 'VARCHAR(80)',
            'estado': 'VARCHAR(50)',
            'comprobante_numero': 'VARCHAR(20)',
            'comprobante_archivo': 'VARCHAR(255)',
            'comprobante_comprimido': 'BOOLEAN DEFAULT FALSE',
            'receptor_nombre': 'VARCHAR(120)',
            'codigo_verificacion': 'VARCHAR(20)',
        },
    }
    with db.engine.begin() as conn:
        for table_name, columns in migrations.items():
            if not inspector.has_table(table_name):
                continue
            existing = {col['name'] for col in inspector.get_columns(table_name)}
            for col_name, col_type in columns.items():
                if col_name not in existing:
                    conn.execute(text(f'ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type}'))


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)
    # Respeta cabeceras HTTPS/Host de Cloudflare y Nginx/Caddy
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    db.init_app(app)

    @app.context_processor
    def inject_globals():
        cats = obtener_datos_catalogos()
        def version(*partes):
            ruta = os.path.join(app.static_folder, *partes)
            return int(os.path.getmtime(ruta)) if os.path.exists(ruta) else 0
        return {
            # Versión de cada archivo según su fecha de modificación: los navegadores toman siempre la última
            'version_tema': version('css', 'tema.css'),
            'version_escaner': version('js', 'escaner.js'),
            'version_buscador': version('js', 'buscador_bienes.js'),
            'empresa_nombre': app.config.get('EMPRESA_NOMBRE', 'CONDES CORPORACIÓN'),
            'empresa_subtitulo': app.config.get('EMPRESA_SUBTITULO', ''),
            'categorias_lista': CATEGORIAS_CONSTRUCTORA,
            'estados_lista': ESTADOS_ITEM,
            'unidades_lista': cats['unidades_lista'],
            'ubicaciones_lista': cats['ubicaciones_lista'],
            'marcas_lista': cats['marcas_lista'],
            'estados_equipo': ESTADOS_EQUIPO,
            'estados_material': ESTADOS_MATERIAL,
            'motivos_entrada_lista': cats['motivos_entrada'],
            'motivos_salida_lista': cats['motivos_salida'],
            'responsables_lista': cats['responsables_lista'],
            'materiales_por_categoria': cats['materiales_por_categoria'],
        }

    registrar_protecciones(app)
    registrar_comandos(app)

    # Registro de Blueprints
    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(inventory_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(solicitudes_bp)
    app.register_blueprint(patrimonio_bp)
    app.jinja_env.globals['solicitudes_para_salida'] = solicitudes_para_salida
    app.jinja_env.globals['contar_solicitudes_pendientes'] = contar_pendientes

    # Crear tablas automáticamente al iniciar
    with app.app_context():
        db.create_all()
        _ensure_schema_columns()
        seed_catalogos_iniciales()
        migrar_ubicaciones_obras()
        migrar_tipos_y_marcas()
        migrar_existencias()
        migrar_ubicacion_existencias()
        seed_patrimonio_inicial()
        migrar_eventos_de_alta()
        migrar_cargos_y_areas()
        seed_superadmin_inicial()

    return app


app = create_app()

if __name__ == '__main__':
    app.run(debug=True)
