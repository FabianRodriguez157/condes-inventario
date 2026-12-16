import os
from datetime import timedelta
from dotenv import load_dotenv

load_dotenv()  # Carga variables si tienes un archivo .env local


class Config:
    EMPRESA_NOMBRE = os.environ.get('EMPRESA_NOMBRE', 'CONDES CORPORACIÓN')
    EMPRESA_SUBTITULO = os.environ.get(
        'EMPRESA_SUBTITULO',
        'Constructora — Sistema de Inventario y Kardex de Obra'
    )

    # Llave de seguridad (cámbiala en producción mediante variable de entorno)
    SECRET_KEY = os.environ.get('SECRET_KEY', 'condes_corporacion_inventario_secret_key')

    # Base de datos local SQLite por defecto o PostgreSQL vía DATABASE_URL
    database_url = os.environ.get('DATABASE_URL', 'sqlite:///condes_inventario.db')

    # Parche: SQLAlchemy necesita 'postgresql://', pero algunos proveedores dan 'postgres://'
    if database_url and database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql://", 1)

    SQLALCHEMY_DATABASE_URI = database_url

    # Dirección con la que se entra al sistema; la guardan los QR de las etiquetas de Patrimonio.
    # Ej: https://inventario.empresa.pe  — sin ella se usa la dirección de quien imprime.
    PATRIMONIO_URL_BASE = os.environ.get('PATRIMONIO_URL_BASE', '').strip().rstrip('/')

    # API de OCS Inventory (solo lectura). Ej: http://ocsinventory-server/ocsapi/v1
    # Usuario y clave solo si el Apache de OCS protege la API con contraseña.
    OCS_API_URL = os.environ.get('OCS_API_URL', '').strip()
    OCS_USUARIO = os.environ.get('OCS_USUARIO', '').strip()
    OCS_CLAVE = os.environ.get('OCS_CLAVE', '')

    # Carpeta compartida con el explorador de red (explorador.py)
    EXPLORADOR_DIR = os.environ.get('EXPLORADOR_DIR', '').strip()

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    # Activar en producción detrás de HTTPS (Cloudflare Tunnel)
    SESSION_COOKIE_SECURE = os.environ.get('SESSION_COOKIE_SECURE', 'false').lower() == 'true'
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Comprobantes de ingreso (guías / facturas). En Docker va en un volumen persistente.
    COMPROBANTES_DIR = os.environ.get('COMPROBANTES_DIR', '')
    MAX_CONTENT_LENGTH = 15 * 1024 * 1024  # 15 MB por envío
