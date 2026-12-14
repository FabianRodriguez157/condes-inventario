"""Almacenamiento y validación de archivos adjuntos: comprobantes de Obra y documentos de Patrimonio."""
import os
import re
import secrets
from datetime import datetime

from flask import current_app

PATRON_NUMERO = re.compile(r'^\d{3}-\d{6}$')

# extensión -> función que valida la cabecera real del archivo
_FIRMAS = {
    'pdf': lambda h: h.startswith(b'%PDF'),
    'jpg': lambda h: h.startswith(b'\xff\xd8\xff'),
    'jpeg': lambda h: h.startswith(b'\xff\xd8\xff'),
    'png': lambda h: h.startswith(b'\x89PNG\r\n\x1a\n'),
    'webp': lambda h: h[:4] == b'RIFF' and h[8:12] == b'WEBP',
    'heic': lambda h: h[4:8] == b'ftyp',
    'heif': lambda h: h[4:8] == b'ftyp',
}

MIMETYPES = {
    'pdf': 'application/pdf',
    'jpg': 'image/jpeg',
    'jpeg': 'image/jpeg',
    'png': 'image/png',
    'webp': 'image/webp',
    'heic': 'image/heic',
    'heif': 'image/heif',
}


def carpeta_comprobantes(subcarpeta=''):
    """Carpeta de Obra o, con subcarpeta, la de otro módulo dentro del mismo volumen."""
    base = current_app.config.get('COMPROBANTES_DIR') or os.path.join(current_app.instance_path, 'comprobantes')
    carpeta = os.path.join(base, subcarpeta) if subcarpeta else base
    os.makedirs(carpeta, exist_ok=True)
    return carpeta


def numero_valido(numero):
    return bool(PATRON_NUMERO.match(numero or ''))


def guardar_comprobante(archivo, subcarpeta='', permitidas=tuple(_FIRMAS)):
    """Valida y guarda el archivo. Devuelve (nombre_guardado, error)."""
    if archivo is None or not archivo.filename:
        return None, 'Adjunta el comprobante de compra o la guía de remisión.'

    ext = archivo.filename.rsplit('.', 1)[-1].lower() if '.' in archivo.filename else ''
    if ext not in _FIRMAS or ext not in permitidas:
        formatos = ', '.join(e.upper() for e in permitidas if e not in ('jpeg', 'heif'))
        return None, f'Formato de archivo no permitido. Usa {formatos}.'

    cabecera = archivo.stream.read(16)
    archivo.stream.seek(0)
    if not _FIRMAS[ext](cabecera):
        return None, 'El archivo adjunto no es un PDF o imagen válido.'

    nombre = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(8)}.{ext}"
    archivo.save(os.path.join(carpeta_comprobantes(subcarpeta), nombre))
    return nombre, None


def ruta_comprobante(nombre, subcarpeta=''):
    if not nombre or '/' in nombre or '\\' in nombre or nombre.startswith('.'):
        return None
    ruta = os.path.join(carpeta_comprobantes(subcarpeta), nombre)
    return ruta if os.path.isfile(ruta) else None
