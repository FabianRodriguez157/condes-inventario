"""Patrimonio: inventario físico. Se abre una campaña por sede o área, se recorre escaneando y al cerrar
quedan las diferencias. Nada se corrige solo: los ajustes se aplican uno por uno después de revisarlos.
"""
from datetime import datetime

from flask import abort, flash, g, jsonify, make_response, redirect, render_template, request, send_file, url_for
from sqlalchemy import func, or_
from sqlalchemy.orm import contains_eager

from models.insumo import db
from models.patrimonio import (
    CONDICIONES, PatBien, PatCampana, PatCampanaBien, PatEtiqueta, PatUbicacion, registrar_evento)
from routes.pat_reportes import (
    COLUMNAS, MAX_FILAS_PDF, XLSX, agrupar_reporte, excel_reporte, nombre_pdf, cabecera_pdf_inline, pdf_reporte)
from routes.patrimonio import _codigo_leido, _texto, patrimonio_bp

RESULTADOS = {  # resultado -> (orden en el reporte, nombre, color)
    'no_encontrado': (0, 'No encontrado', 'danger'),
    'otro_lugar': (1, 'Encontrado en otro lugar', 'warning'),
    'encontrado': (2, 'Encontrado', 'success'),
}
COLUMNAS['inventario'] = [
    ('Código', lambda d: d.bien.codigo, 25),
    ('Bien', lambda d: d.bien.nombre, 38),
    ('Marca y modelo', lambda d: d.bien.marca_modelo, 34),
    ('Serie', lambda d: d.bien.serie, 28),
    ('Ubicación según el sistema', lambda d: d.ubicacion_sistema.etiqueta, 38),
    ('Dónde se encontró', lambda d: d.ubicacion_hallada.etiqueta if d.ubicacion_hallada else '', 38),
    ('Responsable', lambda d: d.bien.responsable.nombre if d.bien.responsable else '', 34),
    ('Condición según el sistema', lambda d: d.condicion_sistema, 0),
    ('Condición', lambda d: d.condicion_hallada or d.condicion_sistema, 18),
    ('Nota', lambda d: d.nota, 34),
    ('Contado por', lambda d: d.visto_por_nombre, 0),
    ('Contado el', lambda d: d.visto_en.strftime('%d/%m/%Y %H:%M') if d.visto_en else '', 0),
    ('Ajuste aplicado', lambda d: d.ajustado_en.strftime('%d/%m/%Y') if d.ajustado_en else '', 0),
    ('Costo sin IGV (S/)', lambda d: d.bien.costo, 22),
]


def _campana(id, bloquear=False):
    """bloquear: los escaneos, el cierre y los ajustes de una campaña van de uno en uno."""
    consulta = PatCampana.query.filter_by(id=id)
    if bloquear:
        consulta = consulta.with_for_update(of=PatCampana).populate_existing()
    return consulta.first_or_404()


def _cifras(campana):
    """(contados, esperados, contados que no se esperaban ahí)."""
    filas = PatCampanaBien.query.filter_by(campana_id=campana.id)
    vistos = filas.filter(PatCampanaBien.ubicacion_hallada_id.isnot(None))
    return (vistos.filter(PatCampanaBien.esperado).count(), filas.filter(PatCampanaBien.esperado).count(),
            vistos.filter(~PatCampanaBien.esperado).count())


def _detalle(campana):
    return (PatCampanaBien.query.filter_by(campana_id=campana.id).join(PatCampanaBien.bien)
            .options(contains_eager(PatCampanaBien.bien)))


# ---------- Campañas ----------

def _lugares():
    """Sedes y obras con sus áreas: {nombre: [ubicaciones]}."""
    lugares = {}
    for u in PatUbicacion.query.filter_by(activa=True).order_by(PatUbicacion.nombre, PatUbicacion.area):
        lugares.setdefault(u.nombre, []).append(u)
    return lugares


@patrimonio_bp.route('/inventarios')
def inventarios():
    lista = PatCampana.query.order_by(PatCampana.abierta.desc(), PatCampana.id.desc()).paginate(
        page=max(request.args.get('pagina', 1, type=int), 1), per_page=30, error_out=False)
    return render_template('patrimonio/inventarios.html', lista=lista, cifras={c.id: _cifras(c) for c in lista.items},
                           lugares=_lugares())


@patrimonio_bp.route('/inventarios', methods=['POST'])
def abrir_inventario():
    """El alcance es una ubicación («u:5») o una sede completa con todas sus áreas («s:5», por cualquiera de ellas)."""
    volver = redirect(url_for('patrimonio.inventarios'))
    clase, _, id_ubicacion = (request.form.get('alcance') or '').partition(':')
    ubicacion = db.session.get(PatUbicacion, int(id_ubicacion)) if id_ubicacion.isdigit() else None
    if ubicacion is None or clase not in ('u', 's') or not ubicacion.activa:
        flash('Elige la sede o el área que vas a contar.', 'danger')
        return volver
    ubicaciones = [ubicacion]
    if clase == 's':
        ubicaciones = PatUbicacion.query.filter_by(nombre=ubicacion.nombre, activa=True).order_by(PatUbicacion.area).all()
    ids = [u.id for u in ubicaciones]
    if db.session.query(PatCampana.id).filter(PatCampana.abierta, PatCampana.ubicaciones.any(PatUbicacion.id.in_(ids))).first():
        flash('Ya hay un inventario abierto que incluye ese lugar. Ciérralo antes de abrir otro.', 'warning')
        return volver
    alcance = ubicacion.nombre if clase == 's' else ubicacion.etiqueta
    campana = PatCampana(nombre=f'{alcance}, {datetime.now():%d/%m/%Y}', ubicaciones=ubicaciones,
                         abierta_por_id=g.usuario.id, abierta_por_nombre=g.usuario.nombre_completo)
    db.session.add(campana)
    bienes = PatBien.query.filter(PatBien.ubicacion_id.in_(ids), PatBien.situacion != 'baja').all()
    campana.detalle = [PatCampanaBien(bien=b, esperado=True, ubicacion_sistema_id=b.ubicacion_id,
                                      condicion_sistema=b.condicion) for b in bienes]
    db.session.commit()
    flash(f'Inventario abierto: se esperan {len(bienes)} bien(es). Ya puedes escanear.', 'success')
    return redirect(url_for('patrimonio.ver_inventario', id=campana.id))


@patrimonio_bp.route('/inventarios/<int:id>')
def ver_inventario(id):
    campana = _campana(id)
    vistos, esperados, extras = _cifras(campana)
    detalle = _detalle(campana).order_by(PatBien.codigo)
    comunes = dict(c=campana, vistos=vistos, esperados=esperados, extras=extras, condiciones=CONDICIONES)
    if campana.abierta:
        return render_template(
            'patrimonio/inventario_contar.html', **comunes,
            faltan=detalle.filter(PatCampanaBien.ubicacion_hallada_id.is_(None)).all(),
            ultimos=_detalle(campana).filter(PatCampanaBien.visto_en.isnot(None))
                .order_by(PatCampanaBien.visto_en.desc(), PatCampanaBien.id.desc()).limit(15).all())
    detalle = detalle.all()
    return render_template(
        'patrimonio/inventario_resultado.html', **comunes, total=len(detalle),
        no_encontrados=[d for d in detalle if d.resultado == 'no_encontrado'],
        por_ajustar=[d for d in detalle if d.tiene_ajuste and not d.ajustado_en],
        ajustados=[d for d in detalle if d.ajustado_en],
        con_nota=[d for d in detalle if d.nota and not d.tiene_ajuste])


@patrimonio_bp.route('/inventarios/<int:id>/descartar', methods=['POST'])
def descartar_inventario(id):
    """Solo si se abrió por error: sin ningún bien contado."""
    campana = _campana(id, bloquear=True)
    vistos, _, extras = _cifras(campana)
    if not campana.abierta or vistos or extras:
        db.session.rollback()
        flash('Solo se descarta un inventario abierto en el que aún no se contó nada.', 'warning')
        return redirect(url_for('patrimonio.ver_inventario', id=id))
    db.session.delete(campana)
    db.session.commit()
    flash('Se descartó el inventario.', 'info')
    return redirect(url_for('patrimonio.inventarios'))


# ---------- Conteo ----------

def _buscar_leido(codigo):
    """(bien, error) para un código escaneado o escrito."""
    bien = PatBien.query.filter_by(codigo=codigo).first()
    if bien:
        return bien, None
    if PatEtiqueta.query.filter_by(codigo=codigo, bien_id=None).first():
        return None, f'{codigo} es una etiqueta en blanco: el bien todavía no está registrado.'
    encontrados = PatBien.query.filter(or_(PatBien.serie == codigo, func.upper(PatBien.codigo_anterior) == codigo)).limit(2).all()
    if len(encontrados) > 1:
        return None, f'Hay varios bienes con «{codigo}». Usa su código PAT.'
    return (encontrados[0], None) if encontrados else (None, f'«{codigo}» no está registrado en el sistema.')


@patrimonio_bp.route('/inventarios/<int:id>/contar', methods=['POST'])
def contar_bien(id):
    campana = _campana(id, bloquear=True)

    def fallo(texto, estado=400):
        db.session.rollback()
        return jsonify(error=texto), estado

    if not campana.abierta:
        return fallo('Este inventario ya se cerró.', 409)
    lugar = next((u for u in campana.ubicaciones if u.id == request.form.get('ubicacion', type=int)), None)
    if lugar is None:
        return fallo('Elige en qué área estás.')
    codigo = _codigo_leido(request.form.get('codigo'))
    if not codigo:
        return fallo('Escribe o escanea un código.')
    bien, error = _buscar_leido(codigo)
    if error:
        return fallo(error, 404)
    if bien.situacion == 'baja':
        return fallo(f'{bien.codigo} ({bien.nombre}) está dado de baja. Sepáralo y revísalo.', 409)

    d = PatCampanaBien.query.filter_by(campana_id=id, bien_id=bien.id).first()
    repetido = d is not None and d.ubicacion_hallada_id == lugar.id
    if d is None:
        d = PatCampanaBien(campana=campana, bien=bien, esperado=False)
        db.session.add(d)
    if not repetido:
        # La ubicación del sistema se toma en este momento: pudo trasladarse después de abrir el inventario
        d.ubicacion_sistema_id, d.condicion_sistema = bien.ubicacion_id, bien.condicion
        d.ubicacion_hallada_id = lugar.id
        d.visto_en, d.visto_por_nombre = datetime.now(), g.usuario.nombre_completo
    otro = bien.ubicacion_id != lugar.id
    db.session.commit()
    if repetido:
        mensaje = 'Ya estaba contado'
    else:
        mensaje = f'Según el sistema está en {bien.ubicacion.etiqueta}' if otro else 'Encontrado'
    vistos, esperados, extras = _cifras(campana)
    return jsonify(mensaje=mensaje, color='warning' if otro else 'success', id=d.id, bien=bien.id, codigo=bien.codigo,
                   nombre=bien.nombre, detalle=bien.marca_modelo, condicion=d.condicion_hallada or bien.condicion,
                   nota=d.nota or '', vistos=vistos, esperados=esperados, extras=extras)


def _detalle_abierto(id):
    """El registro de un bien contado, con su campaña bloqueada y todavía abierta."""
    d = db.get_or_404(PatCampanaBien, id)
    campana = _campana(d.campana_id, bloquear=True)
    d = db.session.get(PatCampanaBien, id, populate_existing=True)
    if d is None or not campana.abierta or d.ubicacion_hallada_id is None:
        db.session.rollback()
        return None
    return d


@patrimonio_bp.route('/inventarios/contados/<int:id>', methods=['POST'])
def anotar_contado(id):
    """Condición y nota de un bien ya contado."""
    d = _detalle_abierto(id)
    if d is None:
        return jsonify(error='Ese registro ya no se puede cambiar.'), 409
    condicion, nota = request.form.get('condicion'), _texto('nota', 200)
    if condicion not in CONDICIONES or nota is None:
        db.session.rollback()
        return jsonify(error='Elige la condición; la nota admite hasta 200 caracteres.'), 400
    d.condicion_hallada = condicion if condicion != d.condicion_sistema else None
    d.nota = nota or None
    db.session.commit()
    return jsonify(ok=True)


@patrimonio_bp.route('/inventarios/contados/<int:id>/quitar', methods=['POST'])
def quitar_contado(id):
    """Deshace un conteo hecho por error."""
    d = _detalle_abierto(id)
    if d is None:
        flash('Ese registro ya no se puede cambiar.', 'warning')
        return redirect(url_for('patrimonio.inventarios'))
    campana_id, codigo = d.campana_id, d.bien.codigo
    if d.esperado:
        d.ubicacion_hallada_id = d.visto_en = d.visto_por_nombre = d.condicion_hallada = d.nota = None
    else:
        db.session.delete(d)
    db.session.commit()
    flash(f'{codigo} ya no figura como contado.', 'info')
    return redirect(url_for('patrimonio.ver_inventario', id=campana_id))


# ---------- Cierre y ajustes ----------

@patrimonio_bp.route('/inventarios/<int:id>/cerrar', methods=['POST'])
def cerrar_inventario(id):
    campana = _campana(id, bloquear=True)
    volver = redirect(url_for('patrimonio.ver_inventario', id=id))
    if not campana.abierta:
        db.session.rollback()
        flash('Este inventario ya se cerró.', 'warning')
        return volver
    alcance = {u.id for u in campana.ubicaciones}
    for d in list(campana.detalle):
        if d.ubicacion_hallada_id is not None:
            continue
        if d.bien.situacion == 'baja' or d.bien.ubicacion_id not in alcance:
            campana.detalle.remove(d)  # salió de aquí mientras se contaba: no es un faltante
            continue
        d.ubicacion_sistema_id, d.condicion_sistema = d.bien.ubicacion_id, d.bien.condicion
        registrar_evento(d.bien, 'inventario', g.usuario, detalle=f'No se encontró en el inventario físico de {campana.nombre}.')
    campana.abierta = False
    campana.fecha_cierre = datetime.now()
    campana.cerrada_por_id, campana.cerrada_por_nombre = g.usuario.id, g.usuario.nombre_completo
    db.session.commit()
    flash('Inventario cerrado. Revisa las diferencias y aplica los ajustes que correspondan.', 'success')
    return volver


@patrimonio_bp.route('/inventarios/<int:id>/ajustar', methods=['POST'])
def ajustar_inventario(id):
    campana = _campana(id, bloquear=True)
    if campana.abierta:
        abort(400)
    volver = redirect(url_for('patrimonio.ver_inventario', id=id))
    marcados = set(request.form.getlist('detalle', type=int))
    filas = [d for d in campana.detalle if d.id in marcados and d.tiene_ajuste and not d.ajustado_en]
    if not filas:
        db.session.rollback()
        flash('Marca al menos un bien para ajustar.', 'warning')
        return volver
    # Bloqueados hasta el commit y en orden fijo, igual que en los traslados
    bienes = {b.id: b for b in PatBien.query.filter(PatBien.id.in_([d.bien_id for d in filas])).order_by(PatBien.id)
              .with_for_update(of=PatBien).populate_existing()}
    cambiaron, aplicados = [], 0
    for d in filas:
        bien = bienes[d.bien_id]
        if not bien.editable or bien.ubicacion_id != d.ubicacion_sistema_id or bien.condicion != d.condicion_sistema:
            cambiaron.append(bien.codigo)
            continue
        cambios = []
        if d.ubicacion_hallada_id != bien.ubicacion_id:
            cambios.append({'campo': 'Ubicación', 'antes': bien.ubicacion.etiqueta, 'despues': d.ubicacion_hallada.etiqueta})
            bien.ubicacion = d.ubicacion_hallada
        if d.condicion_hallada:
            cambios.append({'campo': 'Condición', 'antes': bien.condicion, 'despues': d.condicion_hallada})
            bien.condicion = d.condicion_hallada
        registrar_evento(bien, 'inventario', g.usuario, cambios=cambios,
                         detalle=f'Ajuste por el inventario físico de {campana.nombre}.' + (f' Nota: {d.nota}' if d.nota else ''))
        d.ajustado_en, d.ajustado_por_nombre = datetime.now(), g.usuario.nombre_completo
        aplicados += 1
    db.session.commit()
    if aplicados:
        flash(f'Se aplicaron {aplicados} ajuste(s). Quedaron en el historial de cada bien.', 'success')
    if cambiaron:
        flash('No se ajustaron, porque cambiaron después del conteo: ' + ', '.join(cambiaron[:20])
              + '. Revisa su ficha.', 'warning')
    return volver


@patrimonio_bp.route('/inventarios/<int:id>/reporte/<any(excel, pdf):formato>')
def reporte_inventario(id, formato):
    campana = _campana(id)
    if campana.abierta:
        abort(404)
    filas = _detalle(campana).order_by(PatBien.codigo).all()
    if not filas or (formato == 'pdf' and len(filas) > MAX_FILAS_PDF):
        flash('Este inventario no tiene bienes.' if not filas
              else f'El PDF admite hasta {MAX_FILAS_PDF:,} filas. Descárgalo en Excel.', 'warning')
        return redirect(url_for('patrimonio.ver_inventario', id=id))
    filas.sort(key=lambda d: RESULTADOS[d.resultado][0])  # conserva el orden por código
    r = agrupar_reporte(
        'inventario', 'Inventario físico', 'Resultado', filas, lambda d: (d.resultado, RESULTADOS[d.resultado][1], ''),
        costo_de=lambda d: d.bien.costo, por_grupos=True, orden=lambda grupo: RESULTADOS[grupo['id']][0],
        filtros=[campana.nombre, f'Cerrado el {campana.fecha_cierre:%d/%m/%Y %H:%M} por {campana.cerrada_por_nombre}'])
    titulo, archivo = nombre_pdf('Inventario físico')
    if formato == 'excel':
        return send_file(excel_reporte(r), as_attachment=True, download_name=archivo.replace('.pdf', '.xlsx'), mimetype=XLSX)
    respuesta = make_response(pdf_reporte(r, titulo))
    respuesta.headers['Content-Type'] = 'application/pdf'
    respuesta.headers['Content-Disposition'] = cabecera_pdf_inline(archivo)
    return respuesta
