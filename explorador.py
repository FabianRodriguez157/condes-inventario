"""Explorador de red de Patrimonio. Programa independiente: solo usa la biblioteca estándar de Python.

Corre en su propio contenedor, conectado a la red del servidor (network_mode: host), porque las MAC solo se ven
desde la misma red. No tiene acceso a la base de datos ni a las claves: habla con el sistema por archivos JSON en una
carpeta compartida (ver routes/explorador_web.py):

    redes.json      lo escribe el sistema: redes autorizadas y pedidos de «Explorar ahora»
    estado.json     lo escribe este programa: latido, avance y redes a las que está conectado el servidor
    resultado-*.json  los escribe este programa al terminar cada exploración; el sistema los guarda y los borra

Solo lee: pregunta quién está en la red (ARP, ping, NetBIOS), qué servicios comunes tiene abiertos y el título de su
página web. No prueba usuarios ni contraseñas. Solo acepta redes privadas.
"""
import asyncio
import concurrent.futures
import html
import http.client
import ipaddress
import json
import os
import re
import select
import socket
import ssl
import struct
import threading
import time
import uuid
from datetime import datetime

CARPETA = os.environ.get('EXPLORADOR_DIR') or 'instance/explorador'
HORA_DIARIA = int(os.environ.get('EXPLORADOR_HORA') or 10)  # de día, con los equipos encendidos

PREFIJO_MIN, PREFIJO_MAX = 21, 30  # de 2048 a 4 direcciones por red
LOTE = 128          # direcciones por tanda, para no llenar la tabla ARP del servidor
ESPERA_LOTE = 1.5
MAX_RESULTADOS = 60  # si nadie los recoge, se conservan los últimos
ESPERA_ARP = 9      # lo que tarda Linux en olvidar un equipo que ya no está
PUERTOS = (22, 80, 135, 443, 445, 515, 554, 631, 3389, 4370, 5060, 8000, 8080, 8291, 9100, 37777)
RED_IGNORADA = re.compile(r'^(lo|docker|br-|veth|virbr|tun|tap|wg|cni|flannel|tailscale)')

CONSULTA_NETBIOS = struct.pack('>6H', 0x5041, 0, 1, 0, 0, 0) + b'\x20CK' + b'A' * 30 + b'\x00' + struct.pack('>2H', 0x21, 1)
PING = struct.pack('>BBHHH', 8, 0, 0, 0, 1) + b'inventario'


# ---------- Archivos compartidos ----------

def leer_json(nombre, carpeta=None):
    try:
        with open(os.path.join(carpeta or CARPETA, nombre), encoding='utf-8') as f:
            datos = json.load(f)
        return datos if isinstance(datos, dict) else {}
    except (OSError, ValueError):
        return {}


def guardar_json(nombre, datos, carpeta=None):
    """Escribe aparte y reemplaza: quien lee nunca encuentra un archivo a medias."""
    carpeta = carpeta or CARPETA
    os.makedirs(carpeta, exist_ok=True)
    temporal = os.path.join(carpeta, f'.{nombre}.{uuid.uuid4().hex}')
    with open(temporal, 'w', encoding='utf-8') as f:
        json.dump(datos, f, ensure_ascii=False)
    os.replace(temporal, os.path.join(carpeta, nombre))


def resultados(carpeta=None):
    """Nombres de los resultados por recoger, del más antiguo al más nuevo."""
    try:
        return sorted(n for n in os.listdir(carpeta or CARPETA) if re.fullmatch(r'resultado-\d+\.json', n))
    except OSError:
        return []


def red_permitida(texto):
    """La red como IPv4Network, o ValueError con el motivo. Una IP suelta se toma como su red /24."""
    texto = str(texto or '').strip()
    try:
        red = ipaddress.IPv4Network(texto if '/' in texto else f'{texto}/24', strict=False)
    except ValueError:
        raise ValueError('La red no es válida. Escríbela como 192.168.1.0/24.')
    privadas = ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')
    if not any(red.subnet_of(ipaddress.IPv4Network(p)) for p in privadas):
        raise ValueError('Solo se exploran redes internas: 10.x.x.x, 172.16.x.x a 172.31.x.x o 192.168.x.x.')
    if not PREFIJO_MIN <= red.prefixlen <= PREFIJO_MAX:
        raise ValueError(f'El tamaño debe ir de /{PREFIJO_MIN} a /{PREFIJO_MAX}. Si es más grande, agrégala por partes.')
    return red


# ---------- Lo que sabe el servidor de sus redes ----------

def redes_directas():
    """Redes a las que está conectado el servidor, sin las internas de Docker."""
    def ip(hexadecimal):
        return socket.inet_ntoa(struct.pack('=L', int(hexadecimal, 16)))

    redes = []
    try:
        with open('/proc/net/route') as f:
            for linea in f.readlines()[1:]:
                c = linea.split()
                if c[2] == '00000000' and c[7] != '00000000' and not RED_IGNORADA.match(c[0]):
                    redes.append(ipaddress.IPv4Network(f'{ip(c[1])}/{ip(c[7])}'))
    except (OSError, ValueError, IndexError):
        pass
    return [r for r in redes if r.is_private and not r.is_link_local]


def tabla_arp():
    """{ip: mac} de los equipos que respondieron."""
    tabla = {}
    try:
        with open('/proc/net/arp') as f:
            for linea in f.readlines()[1:]:
                c = linea.split()
                if int(c[2], 16) & 2 and c[3] != '00:00:00:00:00:00':
                    tabla[c[0]] = c[3].upper()
    except (OSError, ValueError, IndexError):
        pass
    return tabla


# ---------- Preguntas a los equipos ----------

def leer_netbios(datos):
    """(nombre, mac) de la respuesta de un equipo Windows."""
    try:
        cantidad = datos[56]
        nombre = ''
        for i in range(cantidad):
            entrada = datos[57 + i * 18:75 + i * 18]
            if entrada[15] == 0 and not entrada[16] & 0x80:
                nombre = entrada[:15].decode('ascii', 'replace').strip(' \x00')
                break
        fin = 57 + cantidad * 18
        mac = datos[fin:fin + 6]
        return nombre, ':'.join(f'{b:02X}' for b in mac) if len(mac) == 6 and any(mac) else ''
    except IndexError:
        return '', ''


def saludar(ips, avisar):
    """Ping y NetBIOS a todas. Devuelve ({ip que respondió}, {ip: (nombre, mac)}) y deja llena la tabla ARP."""
    vivos, netbios = set(), {}
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    enchufes = [udp]
    ping = None
    try:
        ping = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP)
        enchufes.append(ping)
    except OSError:
        pass  # sin permiso para ping: quedan ARP, NetBIOS y los puertos
    todas = set(ips)

    def enviar(enchufe, datos, destino):
        try:
            enchufe.sendto(datos, destino)
        except OSError:
            pass

    def escuchar(segundos):
        fin = time.monotonic() + segundos
        while (falta := fin - time.monotonic()) > 0:
            for e in select.select(enchufes, [], [], falta)[0]:
                try:
                    datos, (ip, *_) = e.recvfrom(2048)
                except OSError:
                    continue
                if ip not in todas:
                    continue
                if e is udp:
                    vivos.add(ip)
                    netbios[ip] = leer_netbios(datos)
                elif datos[:1] == b'\x00':
                    vivos.add(ip)

    try:
        for e in enchufes:
            e.setblocking(False)
        for i in range(0, len(ips), LOTE):
            for _ in range(2):  # dos intentos: se pierden paquetes, sobre todo por wifi
                for ip in ips[i:i + LOTE]:
                    enviar(udp, CONSULTA_NETBIOS, (ip, 137))
                    if ping and ip not in vivos:
                        enviar(ping, PING, (ip, 0))
                escuchar(ESPERA_LOTE)
            avisar(min(i + LOTE, len(ips)))
    finally:
        for e in enchufes:
            e.close()
    return vivos, netbios


async def _puertos(ips):
    limite = asyncio.Semaphore(200)
    abiertos = {}

    async def probar(ip, puerto):
        async with limite:
            try:
                _, escritor = await asyncio.wait_for(asyncio.open_connection(ip, puerto), 1.2)
            except (OSError, asyncio.TimeoutError):
                return
            abiertos.setdefault(ip, []).append(puerto)
            escritor.close()

    await asyncio.gather(*(probar(ip, p) for p in PUERTOS for ip in ips))
    return {ip: sorted(p) for ip, p in abiertos.items()}


def titulo_web(ip, puertos):
    """Título de la página del equipo, o el nombre que muestra al pedir usuario. No sigue enlaces."""
    for puerto in (80, 443, 8080):
        if puerto not in puertos:
            continue
        conexion = None
        try:
            if puerto == 443:
                sin_verificar = ssl.create_default_context()  # los equipos usan certificados propios y no se les envía nada
                sin_verificar.check_hostname = False
                sin_verificar.verify_mode = ssl.CERT_NONE
                conexion = http.client.HTTPSConnection(ip, puerto, timeout=3, context=sin_verificar)
            else:
                conexion = http.client.HTTPConnection(ip, puerto, timeout=3)
            conexion.request('GET', '/', headers={'User-Agent': 'inventario', 'Connection': 'close'})
            r = conexion.getresponse()
            cuerpo = r.read(16384).decode('utf-8', 'replace')
            hallado = (re.search(r'<title[^>]*>(.*?)</title', cuerpo, re.I | re.S)
                       or re.search(r'realm="([^"]+)"', r.headers.get('WWW-Authenticate') or ''))
            texto = ' '.join(html.unescape(hallado.group(1)).split())[:80] if hallado else ''
            if texto:
                return texto
        except (OSError, http.client.HTTPException, ValueError):
            pass
        finally:
            if conexion:
                conexion.close()
    return ''


def nombre_dns(ip):
    try:
        nombre = socket.gethostbyaddr(ip)[0]
        return '' if nombre == ip else nombre[:120]
    except OSError:
        return ''


def explorar_red(cidr, avisar=lambda texto: None):
    """(resumen, equipos) de una red."""
    red = red_permitida(cidr)
    directa = any(red.overlaps(d) for d in redes_directas())
    ips = [str(ip) for ip in red.hosts()]
    vivos, netbios = saludar(ips, lambda n: avisar(f'buscando equipos, {n} de {len(ips)} direcciones'))
    macs = {}
    if directa:
        avisar('confirmando los equipos encontrados')
        time.sleep(ESPERA_ARP)
        propias = set(ips)
        macs = {ip: mac for ip, mac in tabla_arp().items() if ip in propias}
        vivos |= set(macs)
    avisar('mirando qué es cada equipo')
    # En una red detrás de un router no hay MAC: se prueban todas las direcciones por si alguna no contesta el ping
    puertos = asyncio.run(_puertos(sorted(vivos) if directa else ips))
    vivos |= set(puertos)

    ordenados = sorted(vivos, key=ipaddress.IPv4Address)
    with concurrent.futures.ThreadPoolExecutor(32) as grupo:
        titulos = dict(zip(ordenados, grupo.map(lambda ip: titulo_web(ip, puertos.get(ip, ())), ordenados)))
        nombres = dict(zip(ordenados, grupo.map(nombre_dns, ordenados)))
    equipos, vistas = [], set()
    for ip in ordenados:
        nombre_nb, mac_nb = netbios.get(ip, ('', ''))
        mac = macs.get(ip) or mac_nb
        if mac and mac in vistas:
            continue  # un mismo equipo con varias direcciones
        vistas.add(mac)
        equipos.append({'ip': ip, 'mac': mac, 'nombre': nombre_nb or nombres[ip], 'puertos': puertos.get(ip, []),
                        'titulo': titulos[ip], 'red': str(red.network_address)})
    return {'cidr': str(red), 'directa': directa, 'equipos': len(equipos),
            'sin_mac': sum(not e['mac'] for e in equipos)}, equipos


# ---------- Servicio ----------

class Servicio:
    def __init__(self):
        anterior = leer_json('estado.json')
        self.estado = {'trabajando': False, 'detalle': '', 'pedido': anterior.get('pedido'),
                       'diaria': anterior.get('diaria') or ''}
        self.candado = threading.Lock()

    def publicar(self, **cambios):
        with self.candado:
            self.estado.update(cambios)
            try:
                guardar_json('estado.json', {**self.estado, 'latido': time.time(),
                                             'directas': [str(r) for r in redes_directas()]})
            except OSError as e:
                print(f'No se pudo guardar el estado: {e}', flush=True)

    def latir(self):
        while True:
            self.publicar()
            time.sleep(5)

    def explorar(self, redes):
        resumenes, equipos = [], []
        for n, r in enumerate(redes, 1):
            nombre = f'{r.get("nombre") or r.get("cidr")} ({n} de {len(redes)})'
            self.publicar(trabajando=True, detalle=nombre)
            try:
                resumen, hallados = explorar_red(r.get('cidr'), lambda t, nombre=nombre: self.publicar(detalle=f'{nombre}: {t}'))
            except Exception as e:  # una red con problemas no impide explorar las demás
                print(f'Error en {r.get("cidr")}: {e!r}', flush=True)
                resumen, hallados = {'cidr': str(r.get('cidr')), 'error': str(e)[:200] or type(e).__name__}, []
            resumenes.append(resumen)
            equipos += hallados
            print(f'{datetime.now():%d/%m/%Y %H:%M} {resumen}', flush=True)
        guardar_json(f'resultado-{time.time_ns()}.json', {
            'fecha': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'redes': resumenes, 'equipos': equipos})
        for viejo in resultados()[:-MAX_RESULTADOS]:
            os.remove(os.path.join(CARPETA, viejo))

    def revisar(self):
        """Atiende el pedido pendiente o la exploración diaria. Devuelve True si exploró."""
        encargo = leer_json('redes.json')
        redes = [r for r in encargo.get('redes') or [] if isinstance(r, dict)]
        pedido, ahora = encargo.get('pedido'), datetime.now()
        hoy = ahora.strftime('%Y-%m-%d')
        if pedido and pedido != self.estado['pedido']:
            solo = encargo.get('pedido_redes')  # sin lista, todas
            elegidas = [r for r in redes if not solo or r.get('cidr') in solo]
        elif redes and self.estado['diaria'] != hoy and ahora.hour >= HORA_DIARIA:
            elegidas = redes
        else:
            return False
        # Se anota antes de explorar: si algo detiene el programa, no repite el mismo pedido sin fin
        cambios = {'pedido': pedido}
        if len(elegidas) == len(redes) and ahora.hour >= HORA_DIARIA:
            cambios['diaria'] = hoy
        self.publicar(trabajando=True, detalle='', **cambios)
        try:
            self.explorar(elegidas)
        finally:
            self.publicar(trabajando=False, detalle='')
        return True


def main():
    os.makedirs(CARPETA, exist_ok=True)
    servicio = Servicio()
    threading.Thread(target=servicio.latir, daemon=True).start()
    print(f'Explorador en marcha. Redes del servidor: {", ".join(map(str, redes_directas())) or "ninguna"}', flush=True)
    while True:
        try:
            servicio.revisar()
        except Exception as e:
            print(f'Error: {e!r}', flush=True)
            time.sleep(30)
        time.sleep(2)


if __name__ == '__main__':
    main()
