"""Patrimonio: bandeja de dispositivos descubiertos en la red, con filtros y acciones para varios a la vez.

Las rutas van en el mismo blueprint de Patrimonio, así que comparten su control de acceso.
"""
import ipaddress
from collections import Counter
from datetime import datetime, timedelta

from flask import flash, g, redirect, render_template, request, url_for
from werkzeug.datastructures import MultiDict

from models.insumo import db
from models.patrimonio import (
    CONDICIONES, PatBien, PatCategoria, PatDetectado, PatRed, PatUbicacion, registrar_evento, siguiente_codigo_bien)
from routes import explorador_web, ocs, red
from routes.fabricantes import hay_lista
from routes.patrimonio import VISTAS_OCS, _leer_bien, _series_repetidas, patrimonio_bp

POR_PAGINA = 100
MAX_LOTE = 50  # dispositivos que se registran de una vez
FILTROS_RED = ('vista', 'mostrar', 'red', 'fabricante', 'tipo', 'visto', 'q', 'pagina')
MOSTRAR = {
    'utiles': 'Solo los que interesan',
    'agente': 'Computadoras que ya tienen agente',
    'privada': 'Celulares con MAC privada',
    'virtual': 'Máquinas virtuales',
    'todos': 'Todos',
}
DIAS_VISTO = ('7', '30', '90')


def _grupo(d, con_agente):
    if d.id_externo in con_agente:  # en los que no tienen MAC, la clave es «IP ...»
        return 'agente'
    if red.es_virtual(d.id_externo) or d.tipo == 'Máquina virtual':
        return 'virtual'
    return 'privada' if red.es_privada(d.id_externo) else 'utiles'


def _orden_ip(d):
    try:
        return int(ipaddress.IPv4Address((d.datos or {}).get('ip') or ''))
    except ValueError:
        return 2 ** 32


def _nombre_red(direccion, redes):
    """Nombre que le puso el usuario a la red que contiene esa dirección."""
    try:
        ip = ipaddress.IPv4Address(direccion)
    except ValueError:
        return ''
    return next((r.nombre for r in redes if ip in ipaddress.IPv4Network(r.cidr)), '')


def _origen():
    """Las acciones de varios a la vez sirven para lo descubierto en la red y para los periféricos de OCS."""
    return ocs.ORIGEN_PERIFERICO if request.form.get('origen') == ocs.ORIGEN_PERIFERICO else red.ORIGEN


def _bandeja(origen):
    return 'patrimonio.bandeja_perifericos' if origen == ocs.ORIGEN_PERIFERICO else 'patrimonio.bandeja_red'


def _volver_red():
    return redirect(url_for(_bandeja(_origen()), **{k: request.form[k] for k in FILTROS_RED if request.form.get(k)}))


def _orden(d):
    return ((d.datos or {}).get('pc') or '', d.tipo or '', d.nombre) if d.origen == ocs.ORIGEN_PERIFERICO else _orden_ip(d)


def _elegidos():
    return list(dict.fromkeys(request.form.getlist('id', type=int)))


@patrimonio_bp.route('/ocs/red')
def bandeja_red():
    f = {k: ' '.join(request.args.get(k, '').split())[:120] for k in FILTROS_RED}
    vista = f['vista'] if f['vista'] in VISTAS_OCS else 'pendientes'
    mostrar = f['mostrar'] if f['mostrar'] in MOSTRAR else 'utiles' if vista == 'pendientes' else 'todos'
    explorando = explorador_web.estado()
    explorador_web.importar_resultados()
    redes = PatRed.query.order_by(PatRed.nombre).all()
    con_agente = red.macs_con_agente()
    por_vista = {v: [] for v in VISTAS_OCS}
    for d in PatDetectado.query.filter_by(origen=red.ORIGEN):
        por_vista['vinculados' if d.bien_id else 'descartados' if d.descartado else 'pendientes'].append(d)
    grupos = {d.id: _grupo(d, con_agente) for lista in por_vista.values() for d in lista}
    cuentas_mostrar = Counter(grupos[d.id] for d in por_vista[vista])
    cuentas_mostrar['todos'] = len(por_vista[vista])

    base = [d for d in por_vista[vista] if mostrar == 'todos' or grupos[d.id] == mostrar]
    # Cada lista desplegable cuenta sobre lo que se está mostrando
    opciones = {
        'red': [(v, n, _nombre_red(v, redes)) for v, n in sorted(Counter((d.datos or {}).get('red') or '' for d in base).items())],
        'fabricante': sorted(Counter(d.fabricante or '' for d in base).items(), key=lambda x: (x[0] == '', x[0].lower())),
        'tipo': sorted(Counter(d.tipo or red.SIN_TIPO for d in base).items()),
    }
    equipos = base
    if f['red']:
        equipos = [d for d in equipos if (d.datos or {}).get('red') == f['red']]
    if f['fabricante']:
        equipos = [d for d in equipos if (d.fabricante or '-') == f['fabricante']]
    if f['tipo']:
        equipos = [d for d in equipos if (d.tipo or red.SIN_TIPO) == f['tipo']]
    if f['visto'] in DIAS_VISTO:
        desde = datetime.now() - timedelta(days=int(f['visto']))
        equipos = [d for d in equipos if d.ultimo_reporte and d.ultimo_reporte >= desde]
    for palabra in f['q'].lower().split():
        equipos = [d for d in equipos if palabra in ' '.join(
            (d.nombre, d.id_externo, d.fabricante or '', d.tipo or '', (d.datos or {}).get('ip') or '',
             (d.datos or {}).get('titulo') or '', d.bien.codigo if d.bien else '')).lower()]
    equipos.sort(key=_orden_ip)
    paginas = max(1, -(-len(equipos) // POR_PAGINA))
    pagina = min(max(request.args.get('pagina', 1, type=int), 1), paginas)
    return render_template(
        'patrimonio/red.html', vista=vista, vistas=VISTAS_OCS, cuentas={v: len(x) for v, x in por_vista.items()},
        mostrar=mostrar, mostrar_opciones=MOSTRAR, cuentas_mostrar=cuentas_mostrar, f=f, opciones=opciones,
        total=len(equipos), equipos=equipos[(pagina - 1) * POR_PAGINA:pagina * POR_PAGINA], pagina=pagina, paginas=paginas,
        hay_filtros=any(f[k] for k in ('red', 'fabricante', 'tipo', 'visto', 'q')),
        filtros_activos={**{k: v for k, v in f.items() if v}, 'pagina': pagina}, con_agente=con_agente,
        hay_lista=hay_lista(), configurada=ocs.configurada(), ultima=ocs.ultima_sincronizacion(), max_lote=MAX_LOTE,
        redes=redes, explorador=explorando, ultimos=explorador_web.ultimos(),
        sugeridas=[s for s in explorando['directas'] if s not in {r.cidr for r in redes}],
        sin_tipo=red.SIN_TIPO, dias_visto=DIAS_VISTO, limite=ocs.sin_reporte_desde())


@patrimonio_bp.route('/ocs/red/descartar', methods=['POST'])
def descartar_red():
    """Descarta los marcados, o los devuelve a «Por registrar»."""
    descartar = request.form.get('accion') != 'restaurar'
    n = PatDetectado.query.filter(
        PatDetectado.id.in_(_elegidos()), PatDetectado.origen == _origen(), PatDetectado.bien_id.is_(None),
        PatDetectado.descartado.is_(not descartar)).update({'descartado': descartar})
    db.session.commit()
    if not n:
        flash('Marca al menos un dispositivo.', 'warning')
    else:
        flash(f'Dispositivos {"descartados: ya no se pedirá registrarlos" if descartar else "devueltos a «Por registrar»"}: {n}.',
              'info')
    return _volver_red()


@patrimonio_bp.route('/ocs/red/registrar', methods=['POST'])
def registrar_red():
    """Registra varios dispositivos en una sola pantalla. Con accion=guardar crea los bienes."""
    guardar = request.form.get('accion') == 'guardar'
    ids = _elegidos()
    if not ids:
        flash('Marca al menos un dispositivo.', 'warning')
        return _volver_red()
    if len(ids) > MAX_LOTE:
        flash(f'Se registran hasta {MAX_LOTE} dispositivos a la vez. Marca menos.', 'warning')
        return _volver_red()
    consulta = PatDetectado.query.filter(
        PatDetectado.id.in_(ids), PatDetectado.origen == _origen(), PatDetectado.bien_id.is_(None),
        PatDetectado.descartado.is_(False)).order_by(PatDetectado.id)
    if guardar:
        consulta = consulta.with_for_update(of=PatDetectado)
    equipos = sorted(consulta.all(), key=_orden)
    sugerencia = ocs.sugerencia_periferico if _origen() == ocs.ORIGEN_PERIFERICO else red.sugerencia
    if len(equipos) != len(ids):
        db.session.rollback()
        flash('Alguno de esos dispositivos ya se registró o se descartó. Vuelve a marcarlos.', 'warning')
        return _volver_red()

    categorias = PatCategoria.query.filter_by(activa=True).order_by(PatCategoria.nombre).all()
    if not guardar:
        valores = {d.id: sugerencia(d, categorias) for d in equipos}
        return _mostrar_lote(equipos, valores, categorias)

    valores, leidos, errores, series = {}, {}, [], []
    for d in equipos:
        valores[d.id] = v = {campo: request.form.get(f'{campo}_{d.id}', '') for campo in (
            'nombre', 'categoria_id', 'ubicacion_id', 'marca', 'modelo', 'serie', 'condicion')}
        v['observaciones'] = sugerencia(d, categorias)['observaciones']
        leidos[d.id], propios = _leer_bien(form=MultiDict(v))
        errores += [f'{d.nombre}: {e}' for e in propios]
        serie = leidos[d.id]['serie']
        if serie and serie in series:
            errores.append(f'{d.nombre}: la serie {serie} está dos veces en esta lista.')
        series.append(serie)
    repetidos = [] if errores else _series_repetidas(series)
    errores += [f'La serie {b.serie} ya es de {b.codigo} ({b.nombre}). Si es el mismo equipo, usa «Ya está registrado».'
                for b in repetidos]
    if errores:
        db.session.rollback()
        for e in errores[:10]:
            flash(e, 'danger')
        if len(errores) > 10:
            flash(f'y {len(errores) - 10} errores más.', 'danger')
        return _mostrar_lote(equipos, valores, categorias)

    codigos = []
    for d in equipos:
        datos = leidos[d.id]
        bien = PatBien(codigo=siguiente_codigo_bien(datos['categoria']), creado_por_id=g.usuario.id, **datos)
        db.session.add(bien)
        d.bien = bien
        registrar_evento(bien, 'ocs', g.usuario, detalle=texto_registro(d))
        registrar_evento(bien, 'alta', g.usuario)
        codigos.append(bien.codigo)
    db.session.commit()
    flash(f'Bienes registrados: {len(codigos)} ({", ".join(codigos[:5])}{"…" if len(codigos) > 5 else ""}). '
          'El costo, la foto y el comprobante se agregan en la ficha de cada uno.', 'success')
    return _volver_red()


def _mostrar_lote(equipos, valores, categorias):
    return render_template(
        'patrimonio/red_registrar.html', equipos=equipos, valores=valores, categorias=categorias, condiciones=CONDICIONES,
        ubicaciones=PatUbicacion.query.filter_by(activa=True).order_by(PatUbicacion.nombre, PatUbicacion.area).all(),
        filtros_activos={k: request.form[k] for k in FILTROS_RED if request.form.get(k)},
        origen=_origen(), bandeja=_bandeja(_origen()))


def texto_registro(d):
    """Lo que queda en el historial del bien al registrarlo desde un equipo detectado."""
    if d.origen == red.ORIGEN:
        return f'Registrado desde «{d.nombre}», descubierto en la red.'
    if d.origen == ocs.ORIGEN_PERIFERICO:
        return f'Registrado desde el {(d.tipo or "periférico").lower()} «{d.nombre}» conectado a «{(d.datos or {}).get("pc")}», según OCS.'
    return f'Registrado desde el equipo «{d.nombre}» de OCS.'


TIPOS_PERIFERICO = ('Monitor', 'Teclado', 'Mouse', 'Impresora')


@patrimonio_bp.route('/ocs/perifericos')
def bandeja_perifericos():
    f = {k: ' '.join(request.args.get(k, '').split())[:120] for k in ('vista', 'tipo', 'q')}
    vista = f['vista'] if f['vista'] in VISTAS_OCS else 'pendientes'
    por_vista = {v: [] for v in VISTAS_OCS}
    for d in PatDetectado.query.filter_by(origen=ocs.ORIGEN_PERIFERICO):
        por_vista['vinculados' if d.bien_id else 'descartados' if d.descartado else 'pendientes'].append(d)
    tipos = Counter(d.tipo for d in por_vista[vista])
    equipos = [d for d in por_vista[vista] if not f['tipo'] or d.tipo == f['tipo']]
    for palabra in f['q'].lower().split():
        equipos = [d for d in equipos if palabra in ' '.join(
            (d.nombre, d.serie or '', (d.datos or {}).get('pc') or '', d.bien.codigo if d.bien else '')).lower()]
    equipos.sort(key=_orden)
    paginas = max(1, -(-len(equipos) // POR_PAGINA))
    pagina = min(max(request.args.get('pagina', 1, type=int), 1), paginas)
    computadoras = {d.id_externo: d for d in PatDetectado.query.filter_by(origen='ocs')}
    return render_template(
        'patrimonio/perifericos.html', vista=vista, vistas=VISTAS_OCS, cuentas={v: len(x) for v, x in por_vista.items()},
        f=f, tipos=[(t, tipos[t]) for t in TIPOS_PERIFERICO if tipos[t]], total=len(equipos),
        equipos=equipos[(pagina - 1) * POR_PAGINA:pagina * POR_PAGINA], pagina=pagina, paginas=paginas,
        filtros_activos={**{k: v for k, v in f.items() if v}, 'pagina': pagina}, computadoras=computadoras,
        configurada=ocs.configurada(), ultima=ocs.ultima_sincronizacion(), max_lote=MAX_LOTE,
        limite=ocs.sin_reporte_desde())
