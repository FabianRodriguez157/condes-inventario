"""Conexión de solo lectura con la API REST de OCS Inventory (versión 2.4 o posterior).

Las computadoras que reporta OCS entran a la bandeja «Por registrar» de Patrimonio. Nada se
registra solo: una persona registra, vincula o descarta cada equipo. En los ya vinculados se
actualizan los datos técnicos y, si cambió el hardware, queda en el historial del bien.
"""
import base64
import hashlib
import json
import os
import time
from datetime import datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from flask import current_app

from models.insumo import db
from models.patrimonio import PatBien, PatDetectado, registrar_evento
from routes.comprobantes import carpeta_comprobantes

ARCHIVO_ESTADO = '.ultima_sincronizacion_ocs.json'
ARCHIVO_BLOQUEO = '.sincronizacion_ocs.lock'
BLOQUEO_VENCIDO_SEG = 3600
TIEMPO_ESPERA_SEG = 15
MAX_RESPUESTA = 20 * 1024 * 1024
DIAS_SIN_REPORTE = 30

# Series genéricas que traen algunas placas: no identifican al equipo
SERIES_INVALIDAS = {
    '', '0', '00000000', '0000000000', '123456789', '1234567890', 'none', 'n/a', 'na', 'null', 'default string',
    'to be filled by o.e.m.', 'to be filled by oem', 'system serial number', 'chassis serial number',
    'not specified', 'not applicable', 'invalid', 'serial', 'xxxxxxxx', 'oem',
}
# Datos técnicos que, si cambian en un equipo vinculado, se anotan en el historial
ORIGEN_PERIFERICO = 'periferico'
# Pantallas internas de laptop: las fabrica una de estas marcas y no son un bien aparte
PANELES_INTERNOS = ('au optronics', 'auo', 'boe', 'lg display', 'lgd', 'innolux', 'chimei', 'chi mei', 'cmn',
                    'sharp', 'samsung display', 'sdc', 'infovision', 'ivo', 'csot', 'china star', 'panda')
# Nombres que pone Windows cuando no sabe el modelo
GENERICOS = ('generic', 'genéric', 'generico', 'pnp', 'standard', 'estándar', 'estandar', 'hid', 'compatible',
             'default', 'predeterminad', '(')
# Teclados y mouse que vienen dentro de una laptop o son del escritorio remoto
INTEGRADOS = ('touchpad', 'trackpad', 'synaptics', 'elan', 'i2c', 'precision', 'alps', 'terminal server',
              'remote desktop', 'escritorio remoto', 'virtual')
# Impresoras que no son un aparato: PDF, OneNote, fax...
IMPRESORAS_VIRTUALES = ('pdf', 'xps', 'onenote', 'fax', 'anydesk', 'send to', 'enviar a', 'microsoft print', 'snagit')
PUERTOS_LOCALES = ('usb', 'lpt', 'dot4', 'com')
HARDWARE = (('cpu', 'Procesador'), ('ram_mb', 'Memoria'), ('disco_gb', 'Disco'), ('serie', 'Serie según OCS'))


class ErrorOCS(Exception):
    """OCS no responde o responde algo inesperado."""


def configurada():
    return bool(current_app.config.get('OCS_API_URL'))


def _pedir(ruta):
    """GET a la API de OCS; devuelve el JSON."""
    url = current_app.config['OCS_API_URL'].rstrip('/') + ruta
    pedido = Request(url, headers={'Accept': 'application/json', 'User-Agent': 'inventario-patrimonio'})
    usuario = current_app.config.get('OCS_USUARIO')
    if usuario:
        credencial = base64.b64encode(f"{usuario}:{current_app.config.get('OCS_CLAVE', '')}".encode()).decode()
        pedido.add_header('Authorization', f'Basic {credencial}')
    try:
        with urlopen(pedido, timeout=TIEMPO_ESPERA_SEG) as respuesta:  # noqa: S310 (dirección fija del .env)
            contenido = respuesta.read(MAX_RESPUESTA + 1)
    except HTTPError as e:
        if e.code in (401, 403):
            raise ErrorOCS('OCS rechazó el acceso: revisa OCS_USUARIO y OCS_CLAVE.') from e
        if e.code == 404:
            raise ErrorOCS('La API de OCS no respondió en esa dirección: revisa OCS_API_URL '
                           '(debe terminar en /ocsapi/v1) y que la API esté activa.') from e
        raise ErrorOCS(f'OCS respondió con error {e.code}.') from e
    except (URLError, TimeoutError, OSError) as e:
        raise ErrorOCS('No se pudo conectar con OCS. Revisa que esté encendido y en la misma red.') from e
    if len(contenido) > MAX_RESPUESTA:
        raise ErrorOCS('La respuesta de OCS es demasiado grande.')
    try:
        return json.loads(contenido.decode('utf-8', 'replace'))
    except ValueError as e:
        raise ErrorOCS('OCS respondió algo que no es JSON: revisa que OCS_API_URL apunte a la API.') from e


# ---------- Lectura de la respuesta ----------

def _min(d):
    """Claves en minúsculas: OCS las envía en mayúsculas o minúsculas según la versión."""
    return {str(k).lower(): v for k, v in d.items()} if isinstance(d, dict) else {}


def _seccion(equipo, nombre):
    valor = equipo.get(nombre)
    if isinstance(valor, list):
        return [_min(v) for v in valor if isinstance(v, dict)]
    return [_min(valor)] if isinstance(valor, dict) else []


def _texto(valor, maximo=120):
    return ' '.join(str(valor).split())[:maximo] if valor not in (None, '') else ''


def _numero(valor):
    try:
        return int(float(valor))
    except (TypeError, ValueError):
        return None


def serie_valida(serie):
    return bool(serie) and serie.strip().lower() not in SERIES_INVALIDAS and len(set(serie.strip())) > 1


def ids_de_ocs():
    """IDs de todas las computadoras de OCS."""
    respuesta = _pedir('/computers/listID')
    if isinstance(respuesta, dict):  # algunas versiones devuelven {"1": {...}}
        respuesta = [{'id': k} for k in respuesta]
    if not isinstance(respuesta, list):
        raise ErrorOCS('OCS devolvió la lista de equipos en un formato desconocido.')
    ids = []
    for item in respuesta:
        valor = _min(item).get('id') if isinstance(item, dict) else item
        if _numero(valor) is not None:
            ids.append(str(_numero(valor)))
    return ids


def _generico(texto):
    return not texto or any(x in texto.lower() for x in GENERICOS)


def _clave(*partes):
    return hashlib.sha1('|'.join(partes).lower().encode()).hexdigest()[:12]


def leer_perifericos(equipo, id_ocs, portatil):
    """Monitores, teclado, mouse e impresoras locales que OCS ve conectados a la computadora."""
    lista, claves = [], set()

    def agregar(clave, tipo, fabricante='', modelo='', serie='', detalle=''):
        if clave in claves:
            return
        claves.add(clave)
        nombre = ' '.join(x for x in (fabricante, modelo) if x) or tipo
        lista.append({'id': clave[:40], 'tipo': tipo, 'fabricante': fabricante, 'modelo': modelo,
                      'serie': serie, 'nombre': nombre[:120], 'detalle': detalle})

    for n, m in enumerate(_seccion(equipo, 'monitors')):
        fabricante, modelo = _texto(m.get('manufacturer'), 80), _texto(m.get('caption'), 80)
        if any(fabricante.lower().startswith(p) for p in PANELES_INTERNOS):
            continue
        serie = _texto(m.get('serial'), 80).upper()
        serie = serie if serie_valida(serie) and serie.strip('0') else ''
        fabricante = '' if _generico(fabricante) else fabricante
        modelo = '' if _generico(modelo) else modelo
        agregar(f'M:{serie}' if serie else f'M:{id_ocs}:{_clave(fabricante, modelo, str(n))}',
                'Monitor', fabricante, modelo, serie)

    # Windows lista varias veces el mismo teclado o mouse (uno por cada controlador): uno de cada uno por computadora
    for tipo, letra, palabras in (('Teclado', 'T', ('keyboard', 'teclado')), ('Mouse', 'R', ('point', 'mouse', 'raton', 'ratón'))):
        elegido = None
        for i in _seccion(equipo, 'inputs'):
            texto = ' '.join(_texto(i.get(k)) for k in ('type', 'caption', 'description', 'interface')).lower()
            if not any(p in texto for p in palabras) or any(x in texto for x in INTEGRADOS):
                continue
            if portatil and 'ps/2' in texto:
                continue  # el teclado de la propia laptop
            modelo = _texto(i.get('caption'), 80)
            if elegido is None or (_generico(elegido) and not _generico(modelo)):
                elegido = modelo
        if elegido is not None:
            agregar(f'{letra}:{id_ocs}', tipo, modelo='' if _generico(elegido) else elegido)

    for p in _seccion(equipo, 'printers'):
        nombre, puerto = _texto(p.get('name'), 80), _texto(p.get('port'), 40)
        driver = _texto(p.get('driver'), 80)
        texto = f'{nombre} {driver}'.lower()
        if not puerto.lower().startswith(PUERTOS_LOCALES) or any(x in texto for x in IMPRESORAS_VIRTUALES):
            continue  # las de red se ven en «Descubiertos en la red»
        modelo = driver or nombre
        fabricante, _, resto = modelo.partition(' ')
        agregar(f'I:{id_ocs}:{_clave(nombre)}', 'Impresora', fabricante if resto else '', resto or modelo,
                detalle=f'puerto {puerto}')
    return lista


def leer_equipo(respuesta, id_ocs):
    """Convierte la ficha de un equipo de OCS en los datos que usa Patrimonio."""
    equipo = respuesta
    if isinstance(equipo, dict) and str(id_ocs) in equipo and isinstance(equipo[str(id_ocs)], dict):
        equipo = equipo[str(id_ocs)]
    if isinstance(equipo, list) and equipo:
        equipo = equipo[0]
    equipo = _min(equipo)
    hardware = (_seccion(equipo, 'hardware') or [{}])[0]
    bios = (_seccion(equipo, 'bios') or [{}])[0]
    if not hardware and not bios:
        raise ErrorOCS(f'El equipo {id_ocs} de OCS no trae datos de hardware.')

    serie = _texto(bios.get('ssn'), 80).upper()
    cpu = _texto(hardware.get('processort')) or _texto((_seccion(equipo, 'cpus') or [{}])[0].get('type'))
    discos = [_numero(d.get('disksize')) or 0 for d in _seccion(equipo, 'storages')
              if 'disk' in str(d.get('type', '')).lower() or 'fixed' in str(d.get('type', '')).lower()]
    ultimo = None
    for formato in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d'):
        try:
            ultimo = datetime.strptime(str(hardware.get('lastdate') or hardware.get('lastcome'))[:19], formato)
            break
        except ValueError:
            pass
    return {
        'nombre': _texto(hardware.get('name'), 120) or f'Equipo {id_ocs}',
        'serie': serie if serie_valida(serie) else '',
        'fabricante': _texto(bios.get('smanufacturer'), 80),
        'modelo': _texto(bios.get('smodel'), 80),
        'tipo': _texto(bios.get('type'), 40),
        'ultimo_reporte': ultimo,
        'perifericos': leer_perifericos(equipo, id_ocs, any(x in _texto(bios.get('type')).lower()
                                                             for x in ('notebook', 'laptop', 'portable'))),
        'datos': {
            'so': ' '.join(x for x in (_texto(hardware.get('osname')), _texto(hardware.get('osversion'), 40)) if x),
            'cpu': cpu,
            'ram_mb': _numero(hardware.get('memory')),
            'disco_gb': round(sum(discos) / 1024) if sum(discos) else None,
            'ip': _texto(hardware.get('ipaddr'), 60),
            'usuario': _texto(hardware.get('userid'), 80),
            'macs': sorted({_texto(n.get('macaddr'), 20).upper() for n in _seccion(equipo, 'networks')
                            if n.get('macaddr')})[:20],
            'monitores': [' '.join(x for x in (_texto(m.get('manufacturer'), 40), _texto(m.get('caption'), 60),
                                               f"serie {_texto(m.get('serial'), 40)}" if m.get('serial') else '') if x)
                          for m in _seccion(equipo, 'monitors')][:4],
        },
    }


def formato_hardware(campo, valor):
    if valor in (None, ''):
        return ''
    if campo == 'ram_mb':
        return f'{valor / 1024:.0f} GB' if valor >= 1024 else f'{valor} MB'
    if campo == 'disco_gb':
        return f'{valor} GB'
    return str(valor)


# ---------- Sincronización ----------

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


def _vincular_por_serie(detectado):
    """Si un solo bien registrado tiene la misma serie y no está vinculado, se vinculan."""
    if not detectado.serie or detectado.bien_id:
        return False
    candidatos = PatBien.query.filter(PatBien.serie == detectado.serie, ~PatBien.detectado.has()).limit(2).all()
    if len(candidatos) != 1:
        return False
    detectado.bien = candidatos[0]
    detectado.descartado = False
    registrar_evento(candidatos[0], 'ocs', None, detalle=f'Vinculado con el equipo «{detectado.nombre}» de OCS '
                                                         'por su número de serie.')
    return True


def _cambios_hardware(detectado, nuevos):
    antes = dict(detectado.datos or {}, serie=detectado.serie)
    despues = dict(nuevos['datos'], serie=nuevos['serie'])
    return [{'campo': etiqueta, 'antes': formato_hardware(campo, antes.get(campo)),
             'despues': formato_hardware(campo, despues.get(campo))}
            for campo, etiqueta in HARDWARE
            if antes.get(campo) not in (None, '') and despues.get(campo) not in (None, '')
            and antes.get(campo) != despues.get(campo)]


def _sincronizar_perifericos(id_ocs, equipo):
    """Actualiza los periféricos de una computadora. Devuelve cuántos son nuevos."""
    nuevos, vistos = 0, set()
    for p in equipo['perifericos']:
        d = PatDetectado.query.filter_by(origen=ORIGEN_PERIFERICO, id_externo=p['id']).first()
        if d is None:
            d = PatDetectado(origen=ORIGEN_PERIFERICO, id_externo=p['id'])
            db.session.add(d)
            nuevos += 1
        d.nombre, d.tipo, d.fabricante, d.modelo = p['nombre'], p['tipo'], p['fabricante'], p['modelo']
        d.serie = p['serie'] or None
        d.datos = {'pc': equipo['nombre'], 'pc_id': id_ocs, 'detalle': p['detalle']}
        d.ultimo_reporte, d.ultima_lectura = equipo['ultimo_reporte'], datetime.now()
        _vincular_por_serie(d)
        vistos.add(p['id'])
    # Los que ya no están conectados y nadie registró ni descartó, se quitan de la lista
    for d in PatDetectado.query.filter_by(origen=ORIGEN_PERIFERICO, bien_id=None, descartado=False):
        if (d.datos or {}).get('pc_id') == id_ocs and d.id_externo not in vistos:
            db.session.delete(d)
    return nuevos


def sincronizar(origen='automática', limite_segundos=None):
    """Lee OCS y actualiza la bandeja. Con límite de tiempo, deja el resto para la próxima vez.

    Devuelve un resumen (dict) que también queda guardado para mostrarlo en pantalla.
    """
    resumen = {'fecha': datetime.now().strftime('%d/%m/%Y %H:%M'), 'origen': origen, 'en_ocs': 0, 'leidos': 0,
               'nuevos': 0, 'perifericos_nuevos': 0, 'vinculados': 0, 'cambios': 0, 'faltan': 0, 'errores': 0, 'error': None,
               'red_total': 0, 'red_nuevos': 0, 'red_error': None, 'ocupado': False}
    if not configurada():
        resumen['error'] = 'OCS no está configurado (falta OCS_API_URL en el servidor).'
        return resumen
    bloqueo = _tomar_bloqueo()
    if bloqueo is None:
        resumen['ocupado'] = True
        return resumen
    inicio = time.monotonic()
    try:
        ids = ids_de_ocs()
        resumen['en_ocs'] = len(ids)
        existentes = {d.id_externo: d for d in PatDetectado.query.filter_by(origen='ocs').all()}
        # Primero los nunca leídos, luego los leídos hace más tiempo
        ids.sort(key=lambda i: (existentes[i].ultima_lectura or datetime.min) if i in existentes else datetime.min)
        for posicion, id_ocs in enumerate(ids):
            if limite_segundos and time.monotonic() - inicio > limite_segundos:
                resumen['faltan'] = len(ids) - posicion
                break
            try:
                nuevos = leer_equipo(_pedir(f'/computer/{id_ocs}'), id_ocs)
            except ErrorOCS:
                resumen['errores'] += 1
                continue
            detectado = existentes.get(id_ocs)
            if detectado is None:
                detectado = PatDetectado(origen='ocs', id_externo=id_ocs)
                db.session.add(detectado)
                resumen['nuevos'] += 1
            elif detectado.bien_id:
                cambios = _cambios_hardware(detectado, nuevos)
                if cambios:
                    registrar_evento(detectado.bien, 'hardware', None, cambios=cambios,
                                     detalle=f'Detectado por OCS en «{nuevos["nombre"]}».')
                    resumen['cambios'] += 1
            for campo in ('nombre', 'serie', 'fabricante', 'modelo', 'tipo', 'ultimo_reporte', 'datos'):
                setattr(detectado, campo, nuevos[campo])
            detectado.ultima_lectura = datetime.now()
            if _vincular_por_serie(detectado):
                resumen['vinculados'] += 1
            resumen['perifericos_nuevos'] += _sincronizar_perifericos(id_ocs, nuevos)
            db.session.commit()
            resumen['leidos'] += 1
        # Aparte: si IpDiscover falla, las computadoras ya quedaron actualizadas
        from routes.red import sincronizar_red
        try:
            resumen['red_total'], resumen['red_nuevos'] = sincronizar_red()
        except ErrorOCS as e:
            db.session.rollback()
            resumen['red_error'] = str(e)
    except ErrorOCS as e:
        db.session.rollback()
        resumen['error'] = str(e)
    finally:
        _guardar_estado(resumen)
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


def ultima_sincronizacion():
    try:
        with open(os.path.join(carpeta_comprobantes(), ARCHIVO_ESTADO), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def sin_reporte_desde():
    return datetime.now() - timedelta(days=DIAS_SIN_REPORTE)


def sugerencia_de_registro(detectado, categorias):
    """Valores iniciales del formulario de registro a partir de lo que reportó OCS."""
    tipo = (detectado.tipo or '').lower()
    if any(x in tipo for x in ('notebook', 'laptop', 'portable')):
        nombre = 'Laptop'
    elif 'all in one' in tipo or 'all-in-one' in tipo:
        nombre = 'Computadora todo en uno'
    elif any(x in tipo for x in ('desktop', 'tower', 'mini')):
        nombre = 'Computadora de escritorio'
    else:
        nombre = 'Computadora'
    d = detectado.datos or {}
    detalle = [f'Equipo {detectado.nombre}', d.get('so'), d.get('cpu'),
               f"{formato_hardware('ram_mb', d.get('ram_mb'))} de RAM" if d.get('ram_mb') else '',
               f"{formato_hardware('disco_gb', d.get('disco_gb'))} de disco" if d.get('disco_gb') else '']
    modelo = detectado.modelo or ''
    if detectado.fabricante and modelo.lower().startswith(detectado.fabricante.lower() + ' '):
        modelo = modelo[len(detectado.fabricante) + 1:]  # la marca ya va en su propio campo
    computo = next((c for c in categorias if c.prefijo == 'COM'), None)
    return {
        'nombre': nombre, 'marca': detectado.fabricante or '', 'modelo': modelo,
        'serie': detectado.serie or '', 'categoria_id': str(computo.id) if computo else '',
        'observaciones': ' · '.join(x for x in detalle if x)[:1000], 'condicion': 'Bueno',
    }


def sugerencia_periferico(detectado, categorias):
    """Valores iniciales para registrar un periférico. Si su computadora ya es un bien, va a la misma ubicación."""
    datos = detectado.datos or {}
    pc = PatDetectado.query.filter_by(origen='ocs', id_externo=datos.get('pc_id')).first()
    computo = next((c for c in categorias if c.prefijo == 'COM'), None)
    detalle = [f"Conectado a {datos.get('pc') or 'una computadora'}" + (f' ({pc.bien.codigo})' if pc and pc.bien else ''),
               datos.get('detalle') or '', 'detectado por OCS']
    return {
        'nombre': detectado.tipo or 'Periférico', 'marca': detectado.fabricante or '', 'modelo': detectado.modelo or '',
        'serie': detectado.serie or '', 'categoria_id': str(computo.id) if computo else '',
        'ubicacion_id': str(pc.bien.ubicacion_id) if pc and pc.bien and pc.bien.ubicacion_id else '',
        'observaciones': ', '.join(x for x in detalle if x)[:1000], 'condicion': 'Bueno',
    }
