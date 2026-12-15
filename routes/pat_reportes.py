"""Patrimonio: reportes general, por responsable, por ubicación, de depreciación, de mantenimiento y de bajas, en pantalla, Excel y PDF.

Los tres formatos salen de la misma consulta, para que las cifras siempre coincidan.
"""
import io
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from flask import current_app, flash, g, make_response, redirect, render_template, request, send_file, url_for
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import contains_eager, joinedload

from models.depreciacion import mes_siguiente, valores_al_mes
from models.insumo import db
from models.patrimonio import (
    SITUACIONES, PatBaja, PatBien, PatCategoria, PatMantenimiento, PatTrabajador, PatUbicacion)
from routes.patrimonio import patrimonio_bp
from routes.pdf_utils import (
    GRIS_BORDE, GRIS_TEXTO, VERDE_BORDE, VERDE_OSCURO, VERDE_SUAVE, cabecera_pdf_inline,
    construir_encabezado_pdf, esc, nombre_pdf, obtener_estilos_pdf)

TIPOS_REPORTE = {
    'general': ('General', 'Reporte general de bienes', 'Categoría'),
    'responsable': ('Por responsable', 'Bienes por responsable', 'Responsable'),
    'ubicacion': ('Por ubicación', 'Bienes por ubicación', 'Ubicación'),
    'depreciacion': ('Depreciación', 'Depreciación y valor en libros', 'Categoría'),
    'mantenimiento': ('Mantenimiento', 'Costos de mantenimiento', 'Bien'),
    'bajas': ('Bajas', 'Bienes dados de baja', 'Motivo'),
}
SIN_RESPONSABLE = 'Sin responsable'
XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
MAX_FILAS_PDF = 2000  # un PDF más largo tarda demasiado; para eso está el Excel
FILAS_EN_PANTALLA = 50


def _responsable(b):
    return b.responsable.nombre if b.responsable else ''


# (título, dato, ancho relativo en el PDF; 0 = solo en el Excel)
COLUMNAS_BIEN = [
    ('Código', lambda b: b.codigo, 25),
    ('Bien', lambda b: b.nombre, 42),
    ('Marca', lambda b: b.marca, 0),
    ('Modelo', lambda b: b.modelo, 0),
    ('Marca y modelo', lambda b: b.marca_modelo, 36),  # solo en el PDF: el Excel las lleva separadas
    ('Serie', lambda b: b.serie, 30),
    ('Categoría', lambda b: b.categoria.nombre, 27),
    ('Ubicación', lambda b: b.ubicacion.etiqueta, 38),
    ('Responsable', _responsable, 38),
    ('DNI', lambda b: b.responsable.dni if b.responsable else '', 0),
    ('Condición', lambda b: b.condicion, 18),
    ('Situación', lambda b: b.situacion_etiqueta, 21),
    ('Fecha de compra', lambda b: b.fecha_compra, 0),
    ('Costo sin IGV (S/)', lambda b: b.costo, 22),
    ('Proveedor', lambda b: b.proveedor, 0),
    ('N° de comprobante', lambda b: b.comprobante_numero, 0),
    ('Código anterior', lambda b: b.codigo_anterior, 0),
    ('Observaciones', lambda b: b.observaciones, 0),
]
COLUMNAS_BAJA = [
    ('Código', lambda s: s.bien.codigo, 25),
    ('Bien', lambda s: s.bien.nombre, 40),
    ('Marca y modelo', lambda s: s.bien.marca_modelo, 34),
    ('Serie', lambda s: s.bien.serie, 28),
    ('Categoría', lambda s: s.bien.categoria.nombre, 26),
    ('Última ubicación', lambda s: s.bien.ubicacion.etiqueta, 0),
    ('Motivo', lambda s: s.motivo_etiqueta, 25),
    ('Fecha de baja', lambda s: s.fecha_resolucion.date(), 21),
    ('Solicitó', lambda s: s.solicitado_por_nombre, 28),
    ('Aprobó', lambda s: s.resuelto_por_nombre, 28),
    ('Sustento', lambda s: s.sustento, 0),
    ('Costo sin IGV (S/)', lambda s: s.bien.costo, 22),
]

COLUMNAS_SERVICIO = [
    ('Código', lambda m: m.bien.codigo, 0),
    ('Bien', lambda m: m.bien.nombre, 30),
    ('Serie', lambda m: m.bien.serie, 0),
    ('Categoría', lambda m: m.bien.categoria.nombre, 0),
    ('Ubicación', lambda m: m.bien.ubicacion.etiqueta, 0),
    ('Tipo', lambda m: m.tipo_etiqueta, 20),
    ('Inicio', lambda m: m.fecha_inicio, 20),
    ('Fin', lambda m: m.fecha_fin, 20),
    ('Proveedor', lambda m: m.proveedor, 42),
    ('Descripción', lambda m: m.descripcion, 70),
    ('Trabajo realizado', lambda m: m.trabajo, 70),
    ('Costo sin IGV (S/)', lambda m: m.costo, 22),
]
COLUMNAS_VALOR = [
    ('Código', lambda v: v.bien.codigo, 25),
    ('Bien', lambda v: v.bien.nombre, 44),
    ('Marca y modelo', lambda v: v.bien.marca_modelo, 0),
    ('Serie', lambda v: v.bien.serie, 28),
    ('Categoría', lambda v: v.bien.categoria.nombre, 1),  # en el PDF va en el título de cada grupo
    ('Ubicación', lambda v: v.bien.ubicacion.etiqueta, 0),
    ('Responsable', lambda v: _responsable(v.bien), 0),
    ('N° de comprobante', lambda v: v.bien.comprobante_numero, 0),
    ('Fecha de compra', lambda v: v.bien.fecha_compra, 0),
    ('Inicio', lambda v: v.inicio, 19),
    ('Tasa anual (%)', lambda v: v.tasa, 16),
    ('Costo sin IGV (S/)', lambda v: v.costo, 25),
    ('Depreciación anterior (S/)', lambda v: v.anterior, 25),
    ('Depreciación del año (S/)', lambda v: v.ejercicio, 25),
    ('Depreciación acumulada (S/)', lambda v: v.acumulada, 25),
    ('Valor en libros (S/)', lambda v: v.libros, 25),
]
SUMAS_VALOR = [
    ('Depreciación anterior', lambda v: v.anterior), ('Depreciación del año', lambda v: v.ejercicio),
    ('Depreciación acumulada', lambda v: v.acumulada), ('Valor en libros', lambda v: v.libros),
]
COLUMNAS = {'depreciacion': COLUMNAS_VALOR, 'bajas': COLUMNAS_BAJA, 'mantenimiento': COLUMNAS_SERVICIO}


def _leer_filtros():
    tipo = request.args.get('tipo')
    f = {'tipo': tipo if tipo in TIPOS_REPORTE else 'general',
         'categoria': request.args.get('categoria', 0, type=int),
         'ubicacion': request.args.get('ubicacion', 0, type=int)}
    if f['tipo'] == 'general':
        situacion = request.args.get('situacion', '')
        f['situacion'] = situacion if situacion in SITUACIONES or situacion == 'todas' else ''
    elif f['tipo'] == 'responsable':
        trabajador = request.args.get('trabajador', '')
        f['trabajador'] = trabajador if trabajador == 'ninguno' else request.args.get('trabajador', 0, type=int)
    elif f['tipo'] == 'depreciacion':  # mes vacío: el actual
        f['mes'] = request.args.get('mes', type=lambda x: date.fromisoformat(x[:7] + '-01'))
        if f['mes'] and not date(1950, 1, 1) <= f['mes'] < date.today().replace(day=1):
            f['mes'] = None
    elif f['tipo'] in ('bajas', 'mantenimiento'):
        f['desde'] = request.args.get('desde', type=date.fromisoformat)
        f['hasta'] = request.args.get('hasta', type=date.fromisoformat)
    return f


def _armar(f):
    """Consulta según los filtros: bienes (o bajas) agrupados, con totales y el texto de los filtros."""
    tipo, textos, notas = f['tipo'], [], []
    if f.get('desde'):
        textos.append(f"Desde: {f['desde']:%d/%m/%Y}")
    if f.get('hasta'):
        textos.append(f"Hasta: {f['hasta']:%d/%m/%Y}")
    if tipo == 'bajas':
        consulta = (PatBaja.query.join(PatBaja.bien).options(contains_eager(PatBaja.bien))
                    .filter(PatBaja.estado == 'aprobada'))
        if f['desde']:
            consulta = consulta.filter(PatBaja.fecha_resolucion >= datetime.combine(f['desde'], time.min))
        if f['hasta']:
            consulta = consulta.filter(
                PatBaja.fecha_resolucion < datetime.combine(f['hasta'], time.min) + timedelta(days=1))
    elif tipo == 'mantenimiento':  # también el de los bienes dados de baja: ese gasto ya se hizo
        consulta = (PatMantenimiento.query.join(PatMantenimiento.bien).options(contains_eager(PatMantenimiento.bien))
                    .filter(PatMantenimiento.estado == 'terminado'))
        if f['desde']:
            consulta = consulta.filter(PatMantenimiento.fecha_fin >= f['desde'])
        if f['hasta']:
            consulta = consulta.filter(PatMantenimiento.fecha_fin <= f['hasta'])
    elif tipo == 'depreciacion':
        mes = f['mes'] or date.today().replace(day=1)
        textos.append(f'Al cierre del {mes_siguiente(mes) - timedelta(days=1):%d/%m/%Y}')
        consulta = PatBien.query.options(joinedload(PatBien.responsable))
    else:
        consulta = PatBien.query.options(joinedload(PatBien.responsable))
        situacion = f.get('situacion')
        if situacion in SITUACIONES:
            consulta = consulta.filter(PatBien.situacion == situacion)
            textos.append(f'Situación: {SITUACIONES[situacion][0]}')
        elif situacion == 'todas':
            textos.append('Incluye los dados de baja')
        else:
            consulta = consulta.filter(PatBien.situacion != 'baja')
        if f.get('trabajador') == 'ninguno':
            consulta = consulta.filter(PatBien.responsable_id.is_(None))
            textos.append('Solo bienes sin responsable')
        elif f.get('trabajador'):
            consulta = consulta.filter(PatBien.responsable_id == f['trabajador'])
            t = db.session.get(PatTrabajador, f['trabajador'])
            textos.append(f"Responsable: {t.nombre if t else '—'}")
    for campo, modelo, columna, etiqueta, texto in (
            ('categoria', PatCategoria, PatBien.categoria_id, 'Categoría', lambda c: c.nombre),
            ('ubicacion', PatUbicacion, PatBien.ubicacion_id, 'Ubicación', lambda u: u.etiqueta)):
        if f[campo]:
            consulta = consulta.filter(columna == f[campo])
            registro = db.session.get(modelo, f[campo])
            textos.append(f"{etiqueta}: {texto(registro) if registro else '—'}")
    if tipo == 'bajas':
        filas = consulta.order_by(PatBaja.fecha_resolucion, PatBaja.id).all()
    elif tipo == 'mantenimiento':
        filas = consulta.order_by(PatBien.codigo, PatMantenimiento.fecha_fin, PatMantenimiento.id).all()
    else:
        filas = consulta.order_by(PatBien.codigo).all()
    if tipo == 'depreciacion':
        filas, sin_calculo = valores_al_mes(filas, mes)
        if sin_calculo:
            notas.append('No se incluyen: ' + ', '.join(
                f"{n} {'bien' if n == 1 else 'bienes'} {motivo}" for motivo, n in sorted(sin_calculo.items())) + '.')

    def clave(x):
        """(id que distingue el grupo, nombre, dato adicional). Dos personas pueden llamarse igual."""
        if tipo == 'bajas':
            return x.motivo, x.motivo_etiqueta, ''
        if tipo == 'mantenimiento':
            return x.bien_id, f'{x.bien.codigo} · {x.bien.nombre}', x.bien.marca_modelo
        if tipo == 'depreciacion':
            return x.bien.categoria_id, x.bien.categoria.nombre, ''
        if tipo == 'ubicacion':
            return x.ubicacion_id, x.ubicacion.etiqueta, ''
        if tipo == 'responsable':
            r = x.responsable
            return (r.id, r.nombre, ' · '.join(p for p in (r.dni and f'DNI {r.dni}', r.descripcion) if p)) if r else (
                0, SIN_RESPONSABLE, '')
        return x.categoria_id, x.categoria.nombre, ''

    unidad = ('servicio', 'servicios') if tipo == 'mantenimiento' else ('bien', 'bienes')
    return agrupar_reporte(tipo, *TIPOS_REPORTE[tipo][1:], filas, clave, filtros=textos, unidad=unidad,
                           costo_de=lambda x: (x.bien if tipo == 'bajas' else x).costo,
                           por_grupos=tipo in ('responsable', 'ubicacion', 'mantenimiento', 'depreciacion'),
                           sumas=SUMAS_VALOR if tipo == 'depreciacion' else (), notas=notas)


def agrupar_reporte(tipo, titulo, agrupado_por, filas, clave, costo_de, por_grupos, filtros,
                    unidad=('bien', 'bienes'), orden=None, sumas=(), notas=()):
    """Arma los datos que usan la pantalla, el Excel y el PDF. clave(fila) -> (id, nombre, dato adicional).

    sumas: otros montos que se totalizan además del costo, como (nombre, dato).
    """
    grupos = {}
    for x in filas:
        id_grupo, nombre, extra = clave(x)
        grupo = grupos.setdefault(id_grupo, {'id': id_grupo, 'nombre': nombre, 'extra': extra, 'filas': [],
                                             'costo': Decimal(0), 'sin_costo': 0})
        grupo['filas'].append(x)
        costo = costo_de(x)
        if costo is None:
            grupo['sin_costo'] += 1
        else:
            grupo['costo'] += costo
    for grupo in grupos.values():
        grupo['sumas'] = [sum((dato(x) for x in grupo['filas']), Decimal(0)) for _, dato in sumas]
    ordenados = sorted(grupos.values(), key=orden or (
        lambda gr: (gr['nombre'] == SIN_RESPONSABLE, gr['nombre'].lower())))
    return {
        'tipo': tipo, 'titulo': titulo, 'agrupado_por': agrupado_por, 'por_grupos': por_grupos,
        'columnas': COLUMNAS.get(tipo, COLUMNAS_BIEN), 'unidad': unidad,
        'filtros': filtros, 'filas': filas, 'grupos': ordenados, 'total': len(filas),
        'costo': sum((gr['costo'] for gr in ordenados), Decimal(0)),
        'sin_costo': sum(gr['sin_costo'] for gr in ordenados), 'notas': list(notas),
        'sumas': [(nombre, sum((gr['sumas'][i] for gr in ordenados), Decimal(0))) for i, (nombre, _) in enumerate(sumas)],
    }


def _contar(r, n):
    """«1 bien», «3 servicios»..."""
    return f"{n} {r['unidad'][0 if n == 1 else 1]}"


# ---------- Excel ----------

def _celda(hoja, fila, columna, valor):
    """Escribe un dato sin que Excel lo tome como fórmula («=...» en un nombre u observación)."""
    if isinstance(valor, str):
        valor = ILLEGAL_CHARACTERS_RE.sub('', valor)
    celda = hoja.cell(row=fila, column=columna, value=valor if valor != '' else None)
    if isinstance(valor, str) and valor:
        celda.data_type = 's'
    elif isinstance(valor, date):
        celda.number_format = 'dd/mm/yyyy'
    elif isinstance(valor, Decimal):
        celda.number_format = '#,##0.00'
    return celda


def _titulos(hoja, fila, titulos):
    for i, titulo in enumerate(titulos, start=1):
        celda = _celda(hoja, fila, i, titulo)
        celda.font = Font(bold=True, color='FFFFFF')
        celda.fill = PatternFill('solid', fgColor='1F2A24')
        celda.alignment = Alignment(vertical='center', wrap_text=True)


def excel_reporte(r):
    """Hoja «Detalle» (una fila por bien, lista para filtrar) y hoja «Resumen»."""
    libro = Workbook()
    hoja = libro.active
    hoja.title = 'Detalle'
    columnas = ([('Resultado', None)] if r['tipo'] == 'inventario' else []) + [(t, dato) for t, dato, _ in r['columnas'] if r['tipo'] in COLUMNAS or t != 'Marca y modelo']
    _titulos(hoja, 1, [t for t, _ in columnas])
    anchos = [len(t) for t, _ in columnas]
    fila = 2
    for grupo in (r['grupos'] if r['por_grupos'] else [{'filas': r['filas']}]):
        for x in grupo['filas']:
            for i, (_, dato) in enumerate(columnas):
                valor = dato(x) if dato else grupo['nombre']
                _celda(hoja, fila, i + 1, valor)
                anchos[i] = max(anchos[i], len(str(valor or '')))
            fila += 1
    for i, ancho in enumerate(anchos, start=1):
        hoja.column_dimensions[get_column_letter(i)].width = min(max(ancho + 3, 11), 45)
    hoja.freeze_panes = 'C2'
    hoja.auto_filter.ref = f'A1:{get_column_letter(len(columnas))}{max(fila - 1, 1)}'

    resumen = libro.create_sheet('Resumen')
    _celda(resumen, 1, 1, r['titulo']).font = Font(bold=True, size=14)
    _celda(resumen, 2, 1, f"{current_app.config.get('EMPRESA_NOMBRE', '')} · Emitido el {datetime.now():%d/%m/%Y %H:%M} "
                          f'por {g.usuario.nombre_completo}')
    _celda(resumen, 3, 1, 'Filtros: ' + (' · '.join(r['filtros']) or 'ninguno'))
    if r['notas']:
        _celda(resumen, 4, 1, ' '.join(r['notas']))
    _titulos(resumen, 5, [r['agrupado_por'], r['unidad'][1].capitalize(), 'Costo sin IGV (S/)', 'Sin costo registrado']
             + [f'{nombre} (S/)' for nombre, _ in r['sumas']])
    fila = 6
    for grupo in r['grupos']:
        for i, valor in enumerate((grupo['nombre'], len(grupo['filas']), grupo['costo'], grupo['sin_costo'], *grupo['sumas']), start=1):
            _celda(resumen, fila, i, valor)
        fila += 1
    for i, valor in enumerate(('Total', r['total'], r['costo'], r['sin_costo'], *(m for _, m in r['sumas'])), start=1):
        _celda(resumen, fila, i, valor).font = Font(bold=True)
    for letra, ancho in zip('ABCDEFGH', [45, 12, 20, 18] + [28] * len(r['sumas'])):
        resumen.column_dimensions[letra].width = ancho
    salida = io.BytesIO()
    libro.save(salida)
    salida.seek(0)
    return salida


# ---------- PDF ----------

def _para_pdf(valor):
    if isinstance(valor, Decimal):
        return f'{valor:,.2f}'
    if isinstance(valor, date):
        return valor.strftime('%d/%m/%Y')
    return esc(valor) if valor else '—'


def pdf_reporte(r, titulo_archivo):
    estilos = obtener_estilos_pdf()
    celda = estilos['td_centro'].clone('celda', fontSize=7.5, leading=9, alignment=0)
    derecha = celda.clone('derecha', alignment=2)
    cabecera = celda.clone('cabecera', fontName='Helvetica-Bold', textColor=colors.white)
    cabecera_der = cabecera.clone('cabecera_der', alignment=2)
    negrita = celda.clone('negrita', fontName='Helvetica-Bold', fontSize=8.5, leading=11, textColor=VERDE_OSCURO)
    negrita_der = negrita.clone('negrita_der', alignment=2)
    margen = 12 * mm
    pagina = landscape(A4)
    util = pagina[0] - 2 * margen
    buffer = io.BytesIO()
    empresa = current_app.config.get('EMPRESA_NOMBRE', '')

    def pie(c, doc):
        c.saveState()
        c.setFont('Helvetica', 7.5)
        c.setFillColor(GRIS_TEXTO)
        c.drawString(margen, 16, f"{empresa} — Inventario de Patrimonio — {r['titulo']}")
        c.drawRightString(pagina[0] - margen, 16, f'Página {doc.page}')
        c.restoreState()

    doc = SimpleDocTemplate(buffer, pagesize=pagina, leftMargin=margen, rightMargin=margen, topMargin=10 * mm,
                            bottomMargin=12 * mm, title=titulo_archivo, author=empresa)
    historia = construir_encabezado_pdf(
        util, r['titulo'], 'Inventario de Patrimonio',
        [f'<b>Por:</b> {esc(g.usuario.nombre_completo)}', f"<b>Total:</b> {_contar(r, r['total'])}",
         f"<b>Costo sin IGV:</b> S/ {r['costo']:,.2f}"]
        + [f'<b>{nombre}:</b> S/ {monto:,.2f}' for nombre, monto in r['sumas'][-1:]], estilos)
    notas = [f"<b>Filtros:</b> {esc(' · '.join(r['filtros']))}"] if r['filtros'] else []
    if r['sin_costo']:
        notas.append(f"El costo no incluye {_contar(r, r['sin_costo'])} sin costo registrado.")
    notas += [esc(n) for n in r['notas']]
    if notas:
        historia += [Paragraph('<br/>'.join(notas), estilos['meta_info']), Spacer(1, 6)]

    # En los agrupados, el dato del grupo va en su título y no se repite en cada fila
    columnas = [c for c in r['columnas'] if c[2] and not (r['por_grupos'] and c[0] == r['agrupado_por'])]
    suma = sum(c[2] for c in columnas)
    filas = [[Paragraph(t, cabecera_der if '(S/)' in t else cabecera) for t, _, _ in columnas]]
    estilo = [('BACKGROUND', (0, 0), (-1, 0), VERDE_OSCURO), ('GRID', (0, 0), (-1, -1), 0.4, GRIS_BORDE),
              ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('TOPPADDING', (0, 0), (-1, -1), 2.5),
              ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5), ('LEFTPADDING', (0, 0), (-1, -1), 3.5),
              ('RIGHTPADDING', (0, 0), (-1, -1), 3.5)]
    for grupo in (r['grupos'] if r['por_grupos'] else [{'filas': r['filas']}]):
        if r['por_grupos']:
            n = len(filas)
            extra = f" <font size='7.5' color='#334155'>{esc(grupo['extra'])}</font>" if grupo['extra'] else ''
            corte = len(columnas) - 4
            titulo = [''] * len(columnas)
            titulo[0] = Paragraph(esc(grupo['nombre']) + extra, negrita)
            titulo[corte] = Paragraph(f"{_contar(r, len(grupo['filas']))} · S/ {grupo['costo']:,.2f}", negrita_der)
            filas.append(titulo)
            estilo += [('SPAN', (0, n), (corte - 1, n)), ('SPAN', (corte, n), (-1, n)),
                       ('BACKGROUND', (0, n), (-1, n), VERDE_SUAVE),
                       ('NOSPLIT', (0, n), (-1, n + 1))]  # el título no queda solo al final de una página
        filas += [[Paragraph(_para_pdf(dato(x)), derecha if '(S/)' in t else celda) for t, dato, _ in columnas]
                  for x in grupo['filas']]
    tabla = LongTable(filas, colWidths=[util * c[2] / suma for c in columnas], repeatRows=1)
    tabla.setStyle(TableStyle(estilo))
    historia.append(tabla)

    if not r['por_grupos'] or r['sumas']:
        resumen = [[Paragraph(r['agrupado_por'], cabecera), Paragraph('Bienes', cabecera_der),
                    Paragraph('Costo sin IGV (S/)', cabecera_der)]
                   + [Paragraph(f'{nombre} (S/)', cabecera_der) for nombre, _ in r['sumas']]]
        resumen += [[Paragraph(esc(x['nombre']), celda), Paragraph(str(len(x['filas'])), derecha),
                     Paragraph(f"{x['costo']:,.2f}", derecha)]
                    + [Paragraph(f'{monto:,.2f}', derecha) for monto in x['sumas']] for x in r['grupos']]
        resumen.append([Paragraph('Total', negrita), Paragraph(str(r['total']), negrita_der),
                        Paragraph(f"{r['costo']:,.2f}", negrita_der)]
                       + [Paragraph(f'{monto:,.2f}', negrita_der) for _, monto in r['sumas']])
        cuadro = Table(resumen, colWidths=[65 * mm, 22 * mm, 38 * mm] + [33 * mm] * len(r['sumas']), hAlign='RIGHT')
        cuadro.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, 0), VERDE_OSCURO), ('GRID', (0, 0), (-1, -1), 0.4, GRIS_BORDE),
                                    ('BACKGROUND', (0, -1), (-1, -1), VERDE_SUAVE), ('BOX', (0, 0), (-1, -1), 0.6, VERDE_BORDE),
                                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')]))
        historia.append(KeepTogether([Spacer(1, 5 * mm), cuadro]))
    doc.build(historia, onFirstPage=pie, onLaterPages=pie)
    return buffer.getvalue()


# ---------- Rutas ----------

def _args(f):
    return {k: v.isoformat() if isinstance(v, date) else v for k, v in f.items() if v}


@patrimonio_bp.route('/reportes')
def reportes():
    f = _leer_filtros()
    r = _armar(f)
    return render_template(
        'patrimonio/reportes.html', r=r, f=f, hoy=date.today(), args=_args(f), tipos=TIPOS_REPORTE, situaciones=SITUACIONES,
        hay_filtros=any(v for k, v in f.items() if k != 'tipo'), maximo=FILAS_EN_PANTALLA,
        categorias=PatCategoria.query.order_by(PatCategoria.nombre).all(),
        ubicaciones=PatUbicacion.query.order_by(PatUbicacion.nombre, PatUbicacion.area).all(),
        trabajadores=PatTrabajador.query.order_by(PatTrabajador.nombre).all() if f['tipo'] == 'responsable' else [])


@patrimonio_bp.route('/reportes/<any(excel, pdf):formato>')
def descargar_reporte(formato):
    f = _leer_filtros()
    r = _armar(f)
    error = None
    if not r['total']:
        error = f"No hay {r['unidad'][1]} con esos filtros."
    elif formato == 'pdf' and r['total'] > MAX_FILAS_PDF:
        error = (f"El PDF admite hasta {MAX_FILAS_PDF:,} filas y este reporte tiene {r['total']:,}. "
                 'Descárgalo en Excel o usa los filtros.')
    if error:
        flash(error, 'warning')
        return redirect(url_for('patrimonio.reportes', **_args(f)))
    titulo, archivo = nombre_pdf(r['titulo'])
    if formato == 'excel':
        return send_file(
            excel_reporte(r), as_attachment=True, download_name=archivo.replace('.pdf', '.xlsx'),
            mimetype=XLSX)
    respuesta = make_response(pdf_reporte(r, titulo))
    respuesta.headers['Content-Type'] = 'application/pdf'
    respuesta.headers['Content-Disposition'] = cabecera_pdf_inline(archivo)
    return respuesta
