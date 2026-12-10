"""Compresión de las fotos de conformidad (comprobantes de ingreso y vales de salida firmados).

Las fotos de celular pesan 3–8 MB. Aquí se reducen a un tamaño legible (lado mayor de 2000 px,
JPEG calidad 80), que pesa unos 300–600 KB. No es un .zip: el archivo comprimido se abre igual de
rápido que el original, sin descomprimir nada.

Solo se comprimen las fotos con cierta antigüedad, para que las recientes (las que más se consultan
y revisan) queden intactas. Se ejecuta:
  - automáticamente cada 2 días (servicio «compresor» de docker-compose, comando `flask comprimir-comprobantes`);
  - a mano, desde Gestión → «Almacenamiento de comprobantes» (Administrador y Super Administrador).
Los PDF y las fotos HEIC no se tocan.
"""
import json
import os
import time
from datetime import datetime, timedelta

from PIL import Image, ImageOps

from models.insumo import Movimiento, db
from routes.comprobantes import carpeta_comprobantes, ruta_comprobante

EXT_COMPRIMIBLES = {'jpg', 'jpeg', 'png', 'webp'}
LADO_MAXIMO = 2000
CALIDAD_JPEG = 80
# Si la versión comprimida no ahorra al menos un 10 %, se conserva la original
AHORRO_MINIMO = 0.10
ARCHIVO_ESTADO = '.ultima_compresion.json'
ARCHIVO_BLOQUEO = '.compresion.lock'
BLOQUEO_VENCIDO_SEG = 3600

Image.MAX_IMAGE_PIXELS = 80_000_000  # protege contra imágenes gigantes o maliciosas


def _ext(nombre):
    return nombre.rsplit('.', 1)[-1].lower() if nombre and '.' in nombre else ''


def _pendientes(dias_minimos):
    """Movimientos con foto comprimible que aún no se procesó y con la antigüedad pedida."""
    q = Movimiento.query.filter(
        Movimiento.comprobante_archivo.isnot(None),
        Movimiento.comprobante_comprimido.isnot(True),
    )
    if dias_minimos > 0:
        q = q.filter(Movimiento.fecha <= datetime.now() - timedelta(days=dias_minimos))
    return [m for m in q.order_by(Movimiento.id.asc()).all() if _ext(m.comprobante_archivo) in EXT_COMPRIMIBLES]


def _comprimir_archivo(ruta):
    """Escribe la versión comprimida junto a la original. Devuelve (ruta_nueva, bytes_antes, bytes_despues) o None."""
    antes = os.path.getsize(ruta)
    base = ruta.rsplit('.', 1)[0]
    temporal = base + '.tmp-compresion.jpg'
    with Image.open(ruta) as img:
        img = ImageOps.exif_transpose(img)  # respeta la orientación con la que se tomó la foto
        if img.mode in ('RGBA', 'LA', 'P'):
            img = img.convert('RGBA')
            fondo = Image.new('RGB', img.size, (255, 255, 255))
            fondo.paste(img, mask=img.getchannel('A'))
            img = fondo
        elif img.mode != 'RGB':
            img = img.convert('RGB')
        img.thumbnail((LADO_MAXIMO, LADO_MAXIMO), Image.LANCZOS)
        img.save(temporal, 'JPEG', quality=CALIDAD_JPEG, optimize=True, progressive=True)
    despues = os.path.getsize(temporal)
    if despues > antes * (1 - AHORRO_MINIMO):
        os.remove(temporal)
        return None
    return temporal, antes, despues


def _tomar_bloqueo():
    ruta = os.path.join(carpeta_comprobantes(), ARCHIVO_BLOQUEO)
    try:
        if time.time() - os.path.getmtime(ruta) > BLOQUEO_VENCIDO_SEG:
            os.remove(ruta)  # quedó de una ejecución interrumpida
    except OSError:
        pass
    try:
        os.close(os.open(ruta, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return ruta
    except FileExistsError:
        return None


def comprimir_comprobantes(dias_minimos=2, origen='automática', limite_segundos=None):
    """Comprime las fotos pendientes. Devuelve un resumen (dict)."""
    resumen = {
        'fecha': datetime.now().strftime('%d/%m/%Y %H:%M'),
        'origen': origen,
        'dias_minimos': dias_minimos,
        'comprimidos': 0,
        'sin_ahorro': 0,
        'faltantes': 0,
        'errores': 0,
        'bytes_antes': 0,
        'bytes_despues': 0,
        'quedan': 0,
        'ocupado': False,
    }
    bloqueo = _tomar_bloqueo()
    if not bloqueo:
        resumen['ocupado'] = True
        return resumen
    inicio = time.monotonic()
    try:
        pendientes = _pendientes(dias_minimos)
        for i, mov in enumerate(pendientes):
            if limite_segundos and time.monotonic() - inicio > limite_segundos:
                resumen['quedan'] = len(pendientes) - i
                break
            ruta = ruta_comprobante(mov.comprobante_archivo)
            if not ruta:
                resumen['faltantes'] += 1
                continue
            try:
                resultado = _comprimir_archivo(ruta)
            except Exception:
                resumen['errores'] += 1
                continue
            if resultado is None:
                mov.comprobante_comprimido = True
                db.session.commit()
                resumen['sin_ahorro'] += 1
                continue
            temporal, antes, despues = resultado
            nombre_nuevo = mov.comprobante_archivo.rsplit('.', 1)[0] + '.jpg'
            ruta_nueva = os.path.join(carpeta_comprobantes(), nombre_nuevo)
            os.replace(temporal, ruta_nueva)
            mov.comprobante_archivo = nombre_nuevo
            mov.comprobante_comprimido = True
            try:
                db.session.commit()
            except Exception:
                db.session.rollback()
                if ruta_nueva != ruta:
                    os.remove(ruta_nueva)  # la original sigue intacta
                resumen['errores'] += 1
                continue
            if ruta_nueva != ruta:
                os.remove(ruta)  # PNG/WEBP original, ya reemplazado por el JPG
            resumen['comprimidos'] += 1
            resumen['bytes_antes'] += antes
            resumen['bytes_despues'] += despues
        _guardar_estado(resumen)
    finally:
        try:
            os.remove(bloqueo)
        except OSError:
            pass
    return resumen


def _guardar_estado(resumen):
    try:
        with open(os.path.join(carpeta_comprobantes(), ARCHIVO_ESTADO), 'w', encoding='utf-8') as f:
            json.dump(resumen, f, ensure_ascii=False)
    except OSError:
        pass


def ultima_compresion():
    try:
        with open(os.path.join(carpeta_comprobantes(), ARCHIVO_ESTADO), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def estado_almacenamiento():
    """Cifras para la tarjeta de Gestión."""
    total = tamano = pendientes = tamano_pendiente = 0
    for mov in Movimiento.query.filter(Movimiento.comprobante_archivo.isnot(None)).all():
        ruta = ruta_comprobante(mov.comprobante_archivo)
        if not ruta:
            continue
        peso = os.path.getsize(ruta)
        total += 1
        tamano += peso
        if not mov.comprobante_comprimido and _ext(mov.comprobante_archivo) in EXT_COMPRIMIBLES:
            pendientes += 1
            tamano_pendiente += peso
    return {
        'total': total,
        'tamano': tamano,
        'pendientes': pendientes,
        'tamano_pendiente': tamano_pendiente,
        'ultima': ultima_compresion(),
    }


def formato_peso(n):
    n = float(n or 0)
    for unidad in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unidad == 'GB':
            return f'{n:,.0f} {unidad}' if unidad in ('B', 'KB') else f'{n:,.1f} {unidad}'
        n /= 1024
