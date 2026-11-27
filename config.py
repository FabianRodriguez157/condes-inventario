import os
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
    SQLALCHEMY_TRACK_MODIFICATIONS = False
