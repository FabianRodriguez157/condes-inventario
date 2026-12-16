"""Dispositivos descubiertos por IpDiscover de OCS: impresoras, cámaras, equipos de red... sin agente.

OCS solo entrega IP, MAC, nombre de red y la última vez visto. Cada uno se reconoce por su MAC (la IP cambia)
y entra a la bandeja «Red» de Patrimonio. El tipo es solo una sugerencia según el nombre y el fabricante.
"""
import ipaddress
import re
from datetime import datetime

from models.insumo import db
from models.patrimonio import PatDetectado
from routes import ocs
from routes.fabricantes import fabricante

ORIGEN = 'red'

# tipo -> (prefijo de la categoría sugerida, nombre sugerido para el bien)
TIPOS = {
    'Cámara IP': ('RED', 'Cámara IP'),
    'Impresora': ('COM', 'Impresora'),
    'Equipo de red': ('RED', 'Equipo de red'),
    'Teléfono IP': ('RED', 'Teléfono IP'),
    'Control de acceso': ('OTR', 'Control de acceso'),
    'Almacenamiento (NAS)': ('COM', 'Servidor de almacenamiento (NAS)'),
    'Televisor': ('OTR', 'Televisor'),
    'Computadora': ('COM', 'Computadora'),
    'Celular o tablet': ('COM', 'Tablet'),
    'Máquina virtual': ('COM', ''),
}
SIN_TIPO = 'Sin identificar'

# Nombre en la red -> tipo. Se revisa antes que el fabricante, porque es más específico
POR_NOMBRE = (
    (r'^(npi|brn|brw|epson|km|ricoh|canon|xrx|lexmark|kyocera)[0-9a-f]{5,}|print|impresora', 'Impresora'),
    (r'^(android|iphone|ipad|galaxy|redmi|xiaomi|huawei[-_]p)|iphone|-phone', 'Celular o tablet'),
    (r'\b(ipcam|camara|camera|nvr|dvr)', 'Cámara IP'),
    (r'^(desktop|laptop|pc|win)[-_0-9]', 'Computadora'),
)
# Texto en el nombre del fabricante -> (tipo, marca). Gana el primero que coincide
POR_FABRICANTE = (
    ('hikvision', 'Cámara IP', 'Hikvision'), ('dahua', 'Cámara IP', 'Dahua'), ('uniview', 'Cámara IP', 'Uniview'),
    ('axis communications', 'Cámara IP', 'Axis'), ('ezviz', 'Cámara IP', 'EZVIZ'), ('vivotek', 'Cámara IP', 'Vivotek'),
    ('hanwha', 'Cámara IP', 'Hanwha'), ('reolink', 'Cámara IP', 'Reolink'),
    ('epson', 'Impresora', 'Epson'), ('brother ', 'Impresora', 'Brother'), ('kyocera', 'Impresora', 'Kyocera'),
    ('canon ', 'Impresora', 'Canon'), ('ricoh', 'Impresora', 'Ricoh'), ('xerox', 'Impresora', 'Xerox'),
    ('lexmark', 'Impresora', 'Lexmark'), ('konica', 'Impresora', 'Konica Minolta'), ('pantum', 'Impresora', 'Pantum'),
    ('zebra tech', 'Impresora', 'Zebra'),
    ('yealink', 'Teléfono IP', 'Yealink'), ('grandstream', 'Teléfono IP', 'Grandstream'),
    ('fanvil', 'Teléfono IP', 'Fanvil'), ('polycom', 'Teléfono IP', 'Polycom'),
    ('ubiquiti', 'Equipo de red', 'Ubiquiti'), ('routerboard', 'Equipo de red', 'MikroTik'),
    ('mikrotik', 'Equipo de red', 'MikroTik'), ('tp-link', 'Equipo de red', 'TP-Link'), ('tp link', 'Equipo de red', 'TP-Link'),
    ('cisco', 'Equipo de red', 'Cisco'), ('aruba', 'Equipo de red', 'Aruba'), ('d-link', 'Equipo de red', 'D-Link'),
    ('netgear', 'Equipo de red', 'Netgear'), ('fortinet', 'Equipo de red', 'Fortinet'),
    ('ruckus', 'Equipo de red', 'Ruckus'), ('tenda', 'Equipo de red', 'Tenda'), ('zyxel', 'Equipo de red', 'Zyxel'),
    ('juniper', 'Equipo de red', 'Juniper'),
    ('zkteco', 'Control de acceso', 'ZKTeco'),
    ('synology', 'Almacenamiento (NAS)', 'Synology'), ('qnap', 'Almacenamiento (NAS)', 'QNAP'),
    ('vmware', 'Máquina virtual', ''), ('pcs systemtechnik', 'Máquina virtual', ''), ('xensource', 'Máquina virtual', ''),
    ('proxmox', 'Máquina virtual', ''),
    ('lg electronics', 'Televisor', 'LG'), ('hisense', 'Televisor', 'Hisense'), ('roku', 'Televisor', 'Roku'),
    ('samsung electronics', 'Celular o tablet', 'Samsung'), ('apple', 'Celular o tablet', 'Apple'),
    ('xiaomi', 'Celular o tablet', 'Xiaomi'), ('motorola mobility', 'Celular o tablet', 'Motorola'),
    ('oppo', 'Celular o tablet', 'Oppo'), ('vivo mobile', 'Celular o tablet', 'Vivo'),
    ('dell ', 'Computadora', 'Dell'), ('lenovo', 'Computadora', 'Lenovo'), ('lcfc', 'Computadora', 'Lenovo'),
    ('asustek', 'Computadora', 'Asus'), ('micro-star', 'Computadora', 'MSI'), ('giga-byte', 'Computadora', 'Gigabyte'),
    ('acer', 'Computadora', 'Acer'), ('intel corporate', 'Computadora', ''),
    # HP fabrica computadoras, impresoras y switches: solo se sugiere la marca
    ('hewlett packard', '', 'HP'), ('hp inc', '', 'HP'),
)
MAC_VIRTUAL = ('00:15:5D', '00:50:56', '00:0C:29', '08:00:27', '52:54:00', '02:42')


def normalizar_mac(valor):
    """«AA:BB:CC:DD:EE:FF», o '' si no es la dirección de un equipo."""
    digitos = re.sub(r'[^0-9A-F]', '', str(valor or '').upper())
    if len(digitos) != 12 or int(digitos[1], 16) & 1 or digitos == '0' * 12:  # multicast y vacías
        return ''
    return ':'.join(digitos[i:i + 2] for i in range(0, 12, 2))


def es_virtual(mac):
    return mac.startswith(MAC_VIRTUAL)


def es_privada(mac):
    """MAC inventada por el propio equipo: casi siempre un celular, que la cambia por privacidad."""
    return bool(int(mac[1], 16) & 2) and not es_virtual(mac)


def clasificar(nombre, marca_mac, mac):
    """(tipo sugerido o None, marca sugerida)."""
    tipo, marca = '', ''
    for texto, t, m in POR_FABRICANTE:
        if texto in marca_mac.lower() + ' ':
            tipo, marca = t, m
            break
    if es_virtual(mac):
        return 'Máquina virtual', ''
    for patron, t in POR_NOMBRE:
        if nombre and re.search(patron, nombre.lower()):
            return t, marca
    return tipo or None, marca


def _ip(valor):
    try:
        return str(ipaddress.IPv4Address(str(valor).strip()))
    except ValueError:
        return ''


def _fecha(valor):
    try:
        return datetime.strptime(str(valor)[:19].replace('T', ' '), '%Y-%m-%d %H:%M:%S')
    except ValueError:
        return None


def leer_red():
    """{mac: datos} de todas las redes que conoce IpDiscover. Si una MAC sale dos veces, queda la más reciente."""
    def lista(ruta):
        respuesta = ocs._pedir(ruta)
        if not isinstance(respuesta, list):
            raise ocs.ErrorOCS('OCS devolvió los dispositivos de la red en un formato desconocido.')
        return [ocs._min(x) for x in respuesta]

    encontrados = {}
    for red in lista('/ipdiscover'):
        red = _ip(red.get('netid'))  # va en la dirección: solo se acepta una IP
        if not red:
            continue
        for x in lista(f'/ipdiscover/network/{red}'):
            mac, fecha = normalizar_mac(x.get('mac')), _fecha(x.get('date'))
            if not mac:
                continue
            anterior = encontrados.get(mac)
            if anterior and (anterior['visto'] or datetime.min) >= (fecha or datetime.min):
                continue
            nombre = ocs._texto(x.get('name'), 120)
            encontrados[mac] = {'ip': _ip(x.get('ip')), 'red': red, 'visto': fecha,
                                'nombre': nombre if nombre.strip('-. ?') and nombre != x.get('ip') else ''}
    return encontrados


def sincronizar_red():
    """Actualiza la bandeja. Devuelve (encontrados, nuevos). El llamador maneja ErrorOCS."""
    encontrados = leer_red()
    existentes = {d.id_externo: d for d in PatDetectado.query.filter_by(origen=ORIGEN)}
    nuevos = 0
    for mac, x in encontrados.items():
        d = existentes.get(mac)
        if d is None:
            d = PatDetectado(origen=ORIGEN, id_externo=mac)
            db.session.add(d)
            nuevos += 1
        nombre_red = x['nombre'] or (d.datos or {}).get('nombre_red', '')  # el nombre no siempre se puede leer
        marca_mac = fabricante(mac)
        d.nombre = nombre_red or x['ip'] or mac
        d.fabricante = marca_mac or None
        d.tipo, marca = clasificar(nombre_red, marca_mac, mac)
        d.datos = {'ip': x['ip'], 'red': x['red'], 'macs': [mac], 'nombre_red': nombre_red, 'marca': marca}
        d.ultimo_reporte = x['visto'] or d.ultimo_reporte
        d.ultima_lectura = datetime.now()
    db.session.commit()
    return len(encontrados), nuevos


def macs_con_agente():
    """{mac: nombre} de las computadoras que ya reporta el agente de OCS."""
    return {mac: d.nombre for d in PatDetectado.query.filter_by(origen='ocs') for mac in (d.datos or {}).get('macs', [])}


def sugerencia(detectado, categorias):
    """Valores iniciales para registrar el dispositivo como bien."""
    datos = detectado.datos or {}
    prefijo, nombre = TIPOS.get(detectado.tipo, ('', ''))
    categoria = next((c for c in categorias if c.prefijo == prefijo), None)
    detalle = ['Descubierto en la red', f'IP {datos["ip"]}' if datos.get('ip') else '', f'MAC {detectado.id_externo}',
               f'nombre {datos["nombre_red"]}' if datos.get('nombre_red') else '']
    return {'nombre': nombre, 'marca': datos.get('marca') or '', 'modelo': '', 'serie': '',
            'categoria_id': str(categoria.id) if categoria else '', 'condicion': 'Bueno',
            'observaciones': ' · '.join(x for x in detalle if x)}
