"""Inventario de Patrimonio. El acceso al módulo completo se controla en routes/auth.py (ROLES_PATRIMONIO)."""
import os
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import unquote

from flask import (
    Blueprint, abort, current_app, flash, g, make_response, redirect, render_template, request, send_file,
    session, url_for)
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from werkzeug.datastructures import MultiDict

from models.depreciacion import valor_actual
from models.insumo import Catalogo, db
from models.patrimonio import (
    CARPETA_PATRIMONIO,
    CONDICIONES,
    SITUACIONES,
    TIPOS_CATALOGO,
    TIPOS_UBICACION,
    TIPOS_VENCIMIENTO,
    PatActa,
    PatBaja,
    PatBien,
    PatCampana,
    PatCatalogo,
    PatCategoria,
    PatDepreciacion,
    PatDetectado,
    PatDocumento,
    PatEtiqueta,
    PatEvento,
    PatUbicacion,
    registrar_evento,
    reservar_etiquetas,
    siguiente_codigo_bien,
    vencimientos_por_avisar,
)
from models.usuario import ROLES_SELECTOR
from routes.auth import ROLES_PATRIMONIO, solo_roles
from routes.comprobantes import MIMETYPES, carpeta_comprobantes, guardar_comprobante, ruta_comprobante
from routes.etiquetas_pdf import FORMATO_INICIAL, FORMATOS, pdf_etiquetas
from routes.importar_excel import MAX_FILAS, ErrorArchivo, leer_filas, normalizar, plantilla
from routes import ocs, red

patrimonio_bp = Blueprint('patrimonio', __name__, url_prefix='/patrimonio')


@patrimonio_bp.before_request
def proteger_seccion_red():
    """La sección Red (descubiertos y OCS) es solo para administradores: Logística no la ve ni entra por la dirección."""
    de_red = request.path.startswith(f'{patrimonio_bp.url_prefix}/ocs') or (
        request.endpoint == 'patrimonio.nuevo_bien' and request.values.get('detectado'))
    if de_red and not g.usuario.puede_elegir_inventario:
        abort(403)


BIENES_POR_PAGINA = 50
MAX_POR_REGISTRO = 100  # bienes iguales que se registran de una vez
MAX_ETIQUETAS = 500  # por PDF
MAX_EN_BLANCO = 200  # etiquetas en blanco reservadas de una vez
# Campo del formulario -> (atributo del bien, tipo de documento, formatos). HEIC no se ve en la mayoría de navegadores
ARCHIVOS = {
    'foto': ('foto', 'foto', ('jpg', 'jpeg', 'png', 'webp')),
    'comprobante': ('comprobante', 'compra', ('pdf', 'jpg', 'jpeg', 'png', 'webp', 'heic', 'heif')),
}
COSTO_MAXIMO = Decimal('9999999999.99')


def _texto(campo, maximo, form=None):
    """Texto del formulario sin espacios sobrantes; None si supera el largo permitido."""
    valor = ' '.join(((form or request.form).get(campo) or '').split())
    return valor if len(valor) <= maximo else None


def _guardar(mensaje_ok, mensaje_repetido):
    try:
        db.session.commit()
        flash(mensaje_ok, 'success')
    except IntegrityError:
        db.session.rollback()
        flash(mensaje_repetido, 'warning')


def _volver(ancla):
    return redirect(url_for('patrimonio.configuracion') + f'#{ancla}')


@patrimonio_bp.route('')
def panel():
    activos = PatBien.query.filter(PatBien.situacion != 'baja')

    def contar(columna):
        return {clave: {'total': n, 'costo': costo or 0} for clave, n, costo in activos.with_entities(
            columna, func.count(PatBien.id), func.sum(PatBien.costo)).group_by(columna).all()}

    total, valor, sin_costo = activos.with_entities(
        func.count(PatBien.id), func.sum(PatBien.costo),
        func.count(PatBien.id) - func.count(PatBien.costo)).one()
    por_categoria, por_ubicacion = contar(PatBien.categoria_id), contar(PatBien.ubicacion_id)
    # Las inactivas se muestran solo si todavía tienen bienes
    categorias = [c for c in PatCategoria.query.order_by(PatCategoria.nombre).all()
                  if c.activa or por_categoria.get(c.id)]
    ubicaciones = [u for u in PatUbicacion.query.order_by(PatUbicacion.nombre, PatUbicacion.area).all()
                   if u.activa or por_ubicacion.get(u.id)]
    return render_template(
        'patrimonio/panel.html', total=total, valor=valor or 0, sin_costo=sin_costo,
        por_categoria=por_categoria, por_ubicacion=por_ubicacion,
        categorias=categorias, ubicaciones=ubicaciones,
        recientes=activos.order_by(PatBien.id.desc()).limit(5).all(),
        bajas_pendientes=PatBaja.query.filter_by(estado='pendiente').count(),
        asignados=activos.filter(PatBien.responsable_id.isnot(None)).count(),
        sin_responsable=activos.filter(PatBien.responsable_id.is_(None)).count(),
        en_mal_estado=activos.filter(PatBien.condicion == 'Malo').count(),
        actas_pendientes=PatActa.query.filter(PatActa.firmada_id.is_(None)).count(),
        en_mantenimiento=activos.filter(PatBien.situacion == 'mantenimiento').count(),
        por_vencer=vencimientos_por_avisar().count(),
        en_red=PatDetectado.query.filter_by(bien_id=None, descartado=False, origen=red.ORIGEN).count(),
        en_ocs=PatDetectado.query.filter_by(bien_id=None, descartado=False, origen='ocs').count(),
        en_perifericos=PatDetectado.query.filter_by(bien_id=None, descartado=False, origen=ocs.ORIGEN_PERIFERICO).count(),
        campanas=PatCampana.query.filter_by(abierta=True).order_by(PatCampana.id).all(),
    )


# ---------- Bienes ----------

@patrimonio_bp.route('/bienes')
def bienes():
    f = {
        'q': ' '.join((request.args.get('q') or '').split())[:100],
        'categoria': request.args.get('categoria', 0, type=int),
        'ubicacion': request.args.get('ubicacion', 0, type=int),
        'condicion': request.args.get('condicion', ''),
        'situacion': request.args.get('situacion', ''),  # vacío: todos menos los dados de baja
    }
    consulta = PatBien.query
    if f['q']:
        # Cada palabra debe aparecer en algún dato: «laptop dell» encuentra una laptop marca Dell
        for palabra in f['q'].split():
            consulta = consulta.filter(or_(*(
                col.icontains(palabra, autoescape=True) for col in (
                    PatBien.codigo, PatBien.nombre, PatBien.marca, PatBien.modelo,
                    PatBien.serie, PatBien.codigo_anterior, PatBien.comprobante_numero))))
    if f['categoria']:
        consulta = consulta.filter(PatBien.categoria_id == f['categoria'])
    if f['ubicacion']:
        consulta = consulta.filter(PatBien.ubicacion_id == f['ubicacion'])
    if f['condicion'] in CONDICIONES:
        consulta = consulta.filter(PatBien.condicion == f['condicion'])
    else:
        f['condicion'] = ''
    bajas_ocultas = 0
    if f['situacion'] in SITUACIONES:
        consulta = consulta.filter(PatBien.situacion == f['situacion'])
    elif f['situacion'] != 'todas':
        f['situacion'] = ''
        if any(f.values()):
            bajas_ocultas = consulta.filter(PatBien.situacion == 'baja').count()
        consulta = consulta.filter(PatBien.situacion != 'baja')
    pagina = consulta.order_by(PatBien.id.desc()).paginate(
        page=max(request.args.get('pagina', 1, type=int), 1), per_page=BIENES_POR_PAGINA, error_out=False)
    if not pagina.items and pagina.page > 1:
        return redirect(url_for('patrimonio.bienes', **{k: v for k, v in f.items() if v}))
    return render_template(
        'patrimonio/bienes.html', pagina=pagina, filtros=f, hay_filtros=any(f.values()),
        categorias=PatCategoria.query.order_by(PatCategoria.nombre).all(),
        ubicaciones=PatUbicacion.query.order_by(PatUbicacion.nombre, PatUbicacion.area).all(),
        condiciones=CONDICIONES, situaciones=SITUACIONES, bajas_ocultas=bajas_ocultas,
        bajas_pendientes=PatBaja.query.filter_by(estado='pendiente').count(),
    )


def _codigo_leido(texto):
    """Texto leído por la cámara o el lector, listo para buscar."""
    texto = (texto or '').strip()
    # Las etiquetas QR llevan la dirección de la ficha: https://.../patrimonio/b/PAT-COM-0001
    enlace = re.search(r'/patrimonio/b/([^/?#\s]+)', texto)
    if enlace:
        texto = unquote(enlace.group(1))
    return ' '.join(texto.split()).upper()[:120]


@patrimonio_bp.route('/escanear')
def escanear():
    return render_template('patrimonio/escanear.html')


@patrimonio_bp.route('/buscar')
def buscar():
    """Abre la ficha del bien con ese código; si no, lo busca por código anterior o serie."""
    codigo = _codigo_leido(request.args.get('codigo'))
    if not codigo:
        return redirect(url_for('patrimonio.escanear'))
    bien = PatBien.query.filter_by(codigo=codigo).first()
    if bien:
        return redirect(url_for('patrimonio.ver_bien', id=bien.id))
    if PatEtiqueta.query.filter_by(codigo=codigo, bien_id=None).first():
        return redirect(url_for('patrimonio.nuevo_bien', etiqueta=codigo))
    encontrados = PatBien.query.filter(or_(
        func.upper(PatBien.codigo_anterior) == codigo, PatBien.serie == codigo,
    )).order_by(PatBien.id).limit(21).all()
    if len(encontrados) == 1:
        return redirect(url_for('patrimonio.ver_bien', id=encontrados[0].id))
    return render_template('patrimonio/escanear.html', buscado=codigo,
                           encontrados=encontrados, no_encontrado=None if encontrados else codigo)


@patrimonio_bp.route('/b/<codigo>')
def abrir_codigo(codigo):
    """Dirección de las etiquetas QR. Quien no tiene cuenta ve una ficha breve; la ficha completa pide iniciar sesión."""
    codigo = _codigo_leido(codigo)
    if g.usuario is not None and g.usuario.rol in ROLES_PATRIMONIO:
        return redirect(url_for('patrimonio.buscar', codigo=codigo))
    bien = PatBien.query.filter_by(codigo=codigo).first()
    respuesta = make_response(render_template('patrimonio/publico.html', codigo=codigo, bien=bien), 200 if bien else 404)
    respuesta.headers['Cache-Control'] = 'no-store'  # el responsable cambia: siempre lo actual
    respuesta.headers['X-Robots-Tag'] = 'noindex, nofollow'
    return respuesta


@patrimonio_bp.route('/b/<codigo>/foto')
def foto_publica(codigo):
    """Solo la foto del bien de esa etiqueta, para la ficha breve. Nunca comprobantes ni actas."""
    bien = PatBien.query.filter_by(codigo=_codigo_leido(codigo)).first()
    ruta = ruta_comprobante(bien.foto.archivo, CARPETA_PATRIMONIO) if bien and bien.foto else None
    if not ruta:
        abort(404)
    ext = bien.foto.archivo.rsplit('.', 1)[-1].lower()
    respuesta = send_file(ruta, mimetype=MIMETYPES.get(ext, 'application/octet-stream'))
    respuesta.headers['Cache-Control'] = 'no-store'
    return respuesta


def _leer_bien(bien=None, categoria=None, form=None):
    """Valida el formulario de un bien nuevo, o la edición de uno existente. Devuelve (datos, errores).

    categoria: la de una etiqueta en blanco, que ya viene fijada por su código.
    form: otro origen de los datos, como una fila del Excel; por defecto, el formulario enviado.
    """
    form = form if form is not None else request.form
    datos, errores = {}, []
    for campo, etiqueta, maximo in (
        ('nombre', 'El nombre', 120), ('marca', 'La marca', 80), ('modelo', 'El modelo', 80),
        ('serie', 'El número de serie', 80), ('codigo_anterior', 'El código anterior', 50),
        ('proveedor', 'El proveedor', 120), ('comprobante_numero', 'El N° de comprobante', 30),
    ):
        valor = _texto(campo, maximo, form)
        if valor is None:
            errores.append(f'{etiqueta} admite hasta {maximo} caracteres.')
        datos[campo] = valor or None
    if not datos['nombre'] and not errores:
        errores.append('Escribe el nombre del bien.')
    if datos['serie']:
        datos['serie'] = datos['serie'].upper()

    observaciones = (form.get('observaciones') or '').strip()
    if len(observaciones) > 1000:
        errores.append('Las observaciones admiten hasta 1000 caracteres.')
    datos['observaciones'] = observaciones or None

    if categoria is not None:
        datos['categoria'] = categoria
    elif bien is None:  # la categoría forma parte del código: no cambia después
        datos['categoria'] = db.session.get(PatCategoria, form.get('categoria_id', 0, type=int))
        if datos['categoria'] is None or not datos['categoria'].activa:
            errores.append('Elige una categoría de la lista.')
    ubicacion = db.session.get(PatUbicacion, form.get('ubicacion_id', 0, type=int))
    conserva = bien is not None and ubicacion is not None and ubicacion.id == bien.ubicacion_id
    if ubicacion is None or not (ubicacion.activa or conserva):
        errores.append('Elige una ubicación de la lista.')
    datos['ubicacion'] = ubicacion

    datos['condicion'] = form.get('condicion')
    if datos['condicion'] not in CONDICIONES:
        errores.append('Elige la condición del bien.')

    for campo, etiqueta in (('fecha_compra', 'La fecha de compra'), ('fecha_uso', 'La fecha de inicio de uso')):
        datos[campo] = None
        if form.get(campo):
            try:
                datos[campo] = date.fromisoformat(form[campo])
                if datos[campo] > date.today() or datos[campo].year < 1950:
                    errores.append(f'{etiqueta} no puede ser futura ni anterior a 1950.')
            except ValueError:
                errores.append(f'{etiqueta} no es válida.')
    if datos['fecha_uso'] and datos['fecha_compra'] and datos['fecha_uso'] < datos['fecha_compra']:
        errores.append('El inicio de uso no puede ser anterior a la compra.')

    datos['costo'] = None
    if (form.get('costo') or '').strip():
        try:
            costo = Decimal(form['costo'].strip())
            if not costo.is_finite() or not 0 <= costo <= COSTO_MAXIMO:
                raise InvalidOperation
            datos['costo'] = costo.quantize(Decimal('0.01'))
        except InvalidOperation:
            errores.append('El costo no es válido. Usa solo números y punto decimal. Ej: 2500.50')
    return datos, errores


def _leer_cantidad(datos):
    """Cantidad de bienes iguales y la serie de cada uno. Devuelve (series, errores); None = sin serie."""
    cantidad = request.form.get('cantidad', 1, type=int)
    if not 1 <= cantidad <= MAX_POR_REGISTRO:
        return [], [f'La cantidad debe estar entre 1 y {MAX_POR_REGISTRO}.']
    if cantidad == 1:
        return [datos['serie']], []
    datos['codigo_anterior'] = None  # es propio de cada bien
    series = [' '.join(x.split()).upper() for x in (request.form.get('series') or '').splitlines() if x.strip()]
    if not series:
        return [None] * cantidad, []
    if len(series) != cantidad:
        return [], [f'Escribiste {len(series)} series para {cantidad} bienes. Pon una por línea, o deja el campo vacío.']
    if any(len(x) > 80 for x in series):
        return [], ['Cada número de serie admite hasta 80 caracteres.']
    dobles = sorted({x for x in series if series.count(x) > 1})
    if dobles:
        return [], [f'Hay series repetidas en la lista: {", ".join(dobles[:5])}.']
    return series, []


def _series_repetidas(series, propio_id=None):
    """Otros bienes con esas series, salvo que el usuario ya confirmó que son distintos."""
    series = [x for x in series if x]
    if not series or request.form.get('confirmar_serie') == '|'.join(series):
        return []
    return PatBien.query.filter(PatBien.serie.in_(series), PatBien.id != (propio_id or 0)).limit(5).all()


def _recibir_archivos():
    """Guarda los adjuntos del formulario. Devuelve ({campo: PatDocumento}, errores)."""
    documentos, errores = {}, []
    for campo, (_, tipo, formatos) in ARCHIVOS.items():
        archivo = request.files.get(campo)
        if archivo is None or not archivo.filename:
            continue
        nombre, error = guardar_comprobante(archivo, CARPETA_PATRIMONIO, formatos)
        if error:
            errores.append(f'{"Foto" if tipo == "foto" else "Comprobante"}: {error}')
        else:
            documentos[campo] = PatDocumento(tipo=tipo, archivo=nombre, subido_por_id=g.usuario.id)
    if errores:
        _borrar_archivos([d.archivo for d in documentos.values()])
        documentos = {}
    return documentos, errores


def _borrar_archivos(nombres):
    for nombre in nombres:
        ruta = ruta_comprobante(nombre, CARPETA_PATRIMONIO)
        if ruta:
            os.remove(ruta)


def _adjuntar(bien, documentos, detalle=None):
    for campo, documento in documentos.items():
        atributo, tipo, _ = ARCHIVOS[campo]
        setattr(bien, atributo, documento)
        registrar_evento(bien, tipo, g.usuario, detalle=detalle, documento=documento)


def misma_boleta(numero, proveedor, excluir_ids=()):
    """Otros bienes con el mismo N° de comprobante. Si los dos tienen proveedor, debe ser el mismo
    (dos proveedores pueden usar el mismo número de boleta)."""
    if not numero:
        return []
    consulta = PatBien.query.filter(func.upper(PatBien.comprobante_numero) == numero.strip().upper())
    if excluir_ids:
        consulta = consulta.filter(PatBien.id.notin_(list(excluir_ids)))
    proveedor = (proveedor or '').strip().lower()
    return [b for b in consulta.order_by(PatBien.codigo).all()
            if not (proveedor and b.proveedor and b.proveedor.strip().lower() != proveedor)]


def _compartir_comprobante(bienes, datos, documentos):
    """Una boleta suele traer varios bienes distintos: se sube una vez y la usan todos.

    - Sin archivo nuevo: si otro bien con el mismo N° ya tiene la boleta, se usa esa.
    - Con archivo nuevo: los bienes con el mismo N° que aún no tenían archivo también lo reciben.
    Devuelve un mensaje para el usuario, o None.
    """
    numero = datos.get('comprobante_numero')
    db.session.flush()  # para conocer los id de los bienes nuevos
    otros = misma_boleta(numero, datos.get('proveedor'), {b.id for b in bienes})
    if not otros:
        return None
    if 'comprobante' in documentos:
        documento, completados = documentos['comprobante'], []
        for b in otros:
            if b.comprobante_id is None and b.editable:
                b.comprobante = documento
                registrar_evento(b, 'compra', g.usuario, documento=documento,
                                 detalle=f'Mismo comprobante {numero}, subido en {bienes[0].codigo}.')
                completados.append(b.codigo)
        if completados:
            return (f'El comprobante también quedó en {len(completados)} bien(es) con el mismo número: '
                    f'{", ".join(completados[:5])}{"…" if len(completados) > 5 else ""}.')
        return None
    con_archivo = [b for b in otros if b.comprobante_id]
    if len({b.comprobante_id for b in con_archivo}) != 1:
        return None  # ninguno lo tiene, o hay archivos distintos: no se adivina
    origen, usados = con_archivo[0], 0
    for bien in bienes:
        if bien.comprobante_id is None:
            bien.comprobante = origen.comprobante
            registrar_evento(bien, 'compra', g.usuario, documento=origen.comprobante,
                             detalle=f'Mismo comprobante {numero}, ya subido en {origen.codigo}.')
            usados += 1
    return f'Se usó el comprobante {numero} que ya estaba en {origen.codigo}.' if usados else None


def _confirmar(documentos):
    """Commit; si falla, no deja en el disco archivos que nadie usa."""
    nombres = [d.archivo for d in documentos.values()]
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        _borrar_archivos(nombres)
        raise


def _mostrar_formulario(valores, repetidos, bien=None, version=None, series=(), etiqueta=None, detectado=None):
    if request.method == 'POST' and any(a.filename for a in request.files.values()):
        flash('Vuelve a elegir la foto y el comprobante: el navegador no los conserva.', 'info')
    return render_template(
        'patrimonio/bien_form.html', valores=valores, repetidos=repetidos, bien=bien, version=version, etiqueta=etiqueta,
        detectado=detectado,
        confirmacion='|'.join(x for x in series if x), max_cantidad=MAX_POR_REGISTRO,
        condiciones=CONDICIONES, hoy=date.today().isoformat(),
        categorias=PatCategoria.query.filter_by(activa=True).order_by(PatCategoria.nombre).all(),
        ubicaciones=PatUbicacion.query.filter(
            or_(PatUbicacion.activa, PatUbicacion.id == (bien.ubicacion_id if bien else 0))
        ).order_by(PatUbicacion.nombre, PatUbicacion.area).all(),
    )


@patrimonio_bp.route('/bienes/nuevo', methods=['GET', 'POST'])
def nuevo_bien():
    repetidos, series = [], []
    etiqueta = None
    codigo_etiqueta = _codigo_leido(request.values.get('etiqueta'))
    if codigo_etiqueta:
        consulta = PatEtiqueta.query.filter_by(codigo=codigo_etiqueta)
        if request.method == 'POST':  # bloqueada: dos personas no registran dos bienes con la misma etiqueta
            consulta = consulta.with_for_update(of=PatEtiqueta)
        etiqueta = consulta.first()
        if etiqueta is None or etiqueta.bien_id:
            db.session.rollback()
            flash(f'La etiqueta {codigo_etiqueta} ya se usó o no existe.', 'warning')
            return redirect(url_for('patrimonio.buscar', codigo=codigo_etiqueta))
    detectado = None
    if request.values.get('detectado'):  # equipo de la bandeja de OCS
        consulta = PatDetectado.query.filter_by(id=request.values.get('detectado', 0, type=int))
        if request.method == 'POST':
            consulta = consulta.with_for_update(of=PatDetectado)
        detectado = consulta.first()
        if detectado is None or detectado.bien_id or detectado.descartado:
            db.session.rollback()
            flash('Ese equipo de OCS ya se registró, se descartó o ya no existe.', 'warning')
            return _volver_bandeja(detectado)
    if request.method == 'POST':
        datos, errores = _leer_bien(categoria=etiqueta.categoria if etiqueta else None)
        if etiqueta or detectado:
            series, errores_series = [datos['serie']], []
        else:
            series, errores_series = _leer_cantidad(datos)
        errores += errores_series
        documentos = {}
        if not errores:
            repetidos = _series_repetidas(series)
        if not errores and not repetidos:
            documentos, errores = _recibir_archivos()
        for e in errores:
            flash(e, 'danger')
        if not errores and not repetidos:
            bienes_nuevos = []
            for serie in series:
                codigo = etiqueta.codigo if etiqueta else siguiente_codigo_bien(datos['categoria'])
                bien = PatBien(codigo=codigo, creado_por_id=g.usuario.id, **{**datos, 'serie': serie})
                db.session.add(bien)
                if etiqueta:
                    etiqueta.bien = bien
                    bien.etiqueta_impresa = etiqueta.fecha
                if detectado:
                    detectado.bien = bien
                    from routes.pat_red import texto_registro
                    registrar_evento(bien, 'ocs', g.usuario, detalle=texto_registro(detectado))
                registrar_evento(bien, 'alta', g.usuario)
                _adjuntar(bien, documentos)
                bienes_nuevos.append(bien)
            aviso_boleta = _compartir_comprobante(bienes_nuevos, datos, documentos)
            _confirmar(documentos)
            if len(bienes_nuevos) == 1:
                flash(f'Se registró "{bien.nombre}" con el código {bien.codigo}.', 'success')
            else:
                flash(f'Se registraron {len(bienes_nuevos)} bienes "{bien.nombre}": '
                      f'del {bienes_nuevos[0].codigo} al {bien.codigo}.', 'success')
            if aviso_boleta:
                flash(aviso_boleta, 'info')
            if request.form.get('accion') == 'otro' and detectado:
                return _volver_bandeja(detectado)
            if request.form.get('accion') == 'otro' and etiqueta:
                return redirect(url_for('patrimonio.escanear'))
            if request.form.get('accion') == 'otro':
                return redirect(url_for('patrimonio.nuevo_bien', categoria_id=bien.categoria_id,
                                        ubicacion_id=bien.ubicacion_id))
            if len(bienes_nuevos) > 1:
                return redirect(url_for('patrimonio.bienes'))
            return redirect(url_for('patrimonio.ver_bien', id=bien.id))
    valores = request.form if request.method == 'POST' else request.args
    if request.method == 'GET' and detectado:
        sugerir = {red.ORIGEN: red.sugerencia, ocs.ORIGEN_PERIFERICO: ocs.sugerencia_periferico}.get(
            detectado.origen, ocs.sugerencia_de_registro)
        valores = {**sugerir(detectado, PatCategoria.query.filter_by(activa=True).all()),
                   **request.args}
    return _mostrar_formulario(valores, repetidos, series=series, etiqueta=etiqueta, detectado=detectado)


@patrimonio_bp.route('/bienes/<int:id>')
def ver_bien(id):
    bien = db.get_or_404(PatBien, id)
    mes_valor, valor, sin_valor = valor_actual(bien)
    return render_template('patrimonio/bien.html', b=bien, mes_valor=mes_valor, valor=valor, sin_valor=sin_valor,
                           misma_boleta=misma_boleta(bien.comprobante_numero, bien.proveedor, {bien.id}),
                           formato_hardware=ocs.formato_hardware, sin_reporte_desde=ocs.sin_reporte_desde(),
                           hoy=date.today(), tipos_vencimiento=TIPOS_VENCIMIENTO,
                           fechas={v.tipo: v.fecha for v in bien.vencimientos})


# ---------- Etiquetas ----------

def _url_base():
    return current_app.config.get('PATRIMONIO_URL_BASE') or request.url_root.rstrip('/')


def _url_etiqueta(codigo):
    return f'{_url_base()}/patrimonio/b/{codigo}'


def _enviar_pdf(etiquetas):
    formato = request.form.get('formato')
    if formato not in FORMATOS:
        formato = FORMATO_INICIAL
    pdf = pdf_etiquetas(etiquetas, formato, current_app.config.get('EMPRESA_NOMBRE', ''),
                        inicio=request.form.get('inicio', 1, type=int))
    respuesta = make_response(pdf)
    respuesta.headers['Content-Type'] = 'application/pdf'
    respuesta.headers['Content-Disposition'] = (
        f'inline; filename="Etiquetas {etiquetas[0][0]}{" a " + etiquetas[-1][0] if len(etiquetas) > 1 else ""}.pdf"')
    return respuesta


@patrimonio_bp.route('/etiquetas')
def etiquetas():
    sin_usar = db.session.query(
        PatEtiqueta.categoria_id, func.count(PatEtiqueta.id), func.min(PatEtiqueta.codigo), func.max(PatEtiqueta.codigo),
    ).filter(PatEtiqueta.bien_id.is_(None)).group_by(PatEtiqueta.categoria_id).all()
    url_base = _url_base()
    return render_template(
        'patrimonio/etiquetas.html', formatos=FORMATOS, max_blanco=MAX_EN_BLANCO,
        bien=db.session.get(PatBien, request.args.get('bien', 0, type=int)),
        filtros={'categoria': request.args.get('categoria', 0, type=int),
                 'ubicacion': request.args.get('ubicacion', 0, type=int)},
        pendientes=PatBien.query.filter(PatBien.etiqueta_impresa.is_(None), PatBien.situacion != 'baja').count(),
        categorias=PatCategoria.query.order_by(PatCategoria.nombre).all(),
        ubicaciones=PatUbicacion.query.order_by(PatUbicacion.nombre, PatUbicacion.area).all(),
        sin_usar=[(db.session.get(PatCategoria, c), n, desde, hasta) for c, n, desde, hasta in sin_usar],
        url_base=url_base,
        url_segura=url_base.startswith('https://') and bool(current_app.config.get('PATRIMONIO_URL_BASE')),
    )


@patrimonio_bp.route('/etiquetas/bienes', methods=['POST'])
def imprimir_etiquetas():
    consulta = PatBien.query
    if request.form.get('bien_id'):
        consulta = consulta.filter(PatBien.id == request.form.get('bien_id', 0, type=int))
    else:
        consulta = consulta.filter(PatBien.situacion != 'baja')
        if request.form.get('categoria', type=int):
            consulta = consulta.filter(PatBien.categoria_id == request.form.get('categoria', type=int))
        if request.form.get('ubicacion', type=int):
            consulta = consulta.filter(PatBien.ubicacion_id == request.form.get('ubicacion', type=int))
        if request.form.get('pendientes'):
            consulta = consulta.filter(PatBien.etiqueta_impresa.is_(None))
    total = consulta.count()
    if not total:
        flash('No hay bienes con esos filtros para imprimir.', 'warning')
        return redirect(url_for('patrimonio.etiquetas'))
    if total > MAX_ETIQUETAS:
        flash(f'Son {total} etiquetas. Imprime hasta {MAX_ETIQUETAS} por vez: filtra por categoría o ubicación.', 'warning')
        return redirect(url_for('patrimonio.etiquetas'))
    bienes = consulta.order_by(PatBien.codigo).all()
    ahora = datetime.now()
    for b in bienes:
        b.etiqueta_impresa = ahora
    db.session.commit()
    return _enviar_pdf([(b.codigo, b.nombre, _url_etiqueta(b.codigo)) for b in bienes])


@patrimonio_bp.route('/etiquetas/blanco', methods=['POST'])
def etiquetas_en_blanco():
    categoria = db.session.get(PatCategoria, request.form.get('categoria', 0, type=int))
    if categoria is None:
        flash('Elige la categoría de las etiquetas.', 'danger')
        return redirect(url_for('patrimonio.etiquetas'))
    if request.form.get('reimprimir'):
        reservadas = PatEtiqueta.query.filter_by(categoria_id=categoria.id, bien_id=None) \
            .order_by(PatEtiqueta.codigo).limit(MAX_ETIQUETAS).all()
        if not reservadas:
            flash(f'No quedan etiquetas en blanco sin usar de {categoria.nombre}.', 'info')
            return redirect(url_for('patrimonio.etiquetas'))
    else:
        cantidad = request.form.get('cantidad', 0, type=int)
        if not categoria.activa or not 1 <= cantidad <= MAX_EN_BLANCO:
            flash(f'Elige una categoría activa y una cantidad de 1 a {MAX_EN_BLANCO}.', 'danger')
            return redirect(url_for('patrimonio.etiquetas'))
        reservadas = reservar_etiquetas(categoria, cantidad, g.usuario)
        db.session.commit()
    return _enviar_pdf([(e.codigo, None, _url_etiqueta(e.codigo)) for e in reservadas])


# ---------- Importar desde Excel ----------

MAX_EXCEL = 10 * 1024 * 1024
MOSTRAR_SIN_PROBLEMAS = 300  # filas correctas que se listan en la revisión
ERRORES_DE_LISTA = ('Elige una categoría de la lista.', 'Elige una ubicación de la lista.')


def _carpeta_importar():
    """Excel subidos esperando confirmación. Los de más de un día se borran."""
    carpeta = carpeta_comprobantes('importaciones')  # aparte de las fotos: la compresión no la recorre
    limite = datetime.now().timestamp() - 86400
    for nombre in os.listdir(carpeta):
        ruta = os.path.join(carpeta, nombre)
        if os.path.isfile(ruta) and os.path.getmtime(ruta) < limite:
            os.remove(ruta)
    return carpeta


def _ruta_pendiente():
    pendiente = session.get('pat_importar') or {}
    nombre = pendiente.get('archivo', '')
    if not re.fullmatch(r'[0-9a-f]{32}\.xlsx', nombre):
        return None, pendiente
    ruta = os.path.join(_carpeta_importar(), nombre)
    return (ruta if os.path.isfile(ruta) else None), pendiente


def _olvidar_pendiente():
    ruta, _ = _ruta_pendiente()
    if ruta:
        os.remove(ruta)
    session.pop('pat_importar', None)


def _revisar(contenido):
    """Lee el Excel y valida cada fila con las reglas del formulario. Devuelve (info, filas, resumen)."""
    info, filas = leer_filas(
        contenido,
        PatCategoria.query.filter_by(activa=True).all(),
        PatUbicacion.query.filter_by(activa=True).all(),
    )
    series = {s for (s,) in db.session.query(PatBien.serie).filter(PatBien.serie.isnot(None))}
    codigos = {normalizar(c) for (c,) in db.session.query(PatBien.codigo_anterior)
               .filter(PatBien.codigo_anterior.isnot(None))}
    series_lista, codigos_lista = set(), set()
    for f in filas:
        datos, errores = _leer_bien(form=MultiDict(f['valores']))
        f['errores'] += [e for e in errores if e not in ERRORES_DE_LISTA]
        f['datos'] = datos
        repetida = False
        if not f['errores']:
            serie, codigo = datos['serie'], normalizar(datos['codigo_anterior'])
            if serie and serie in series:
                f['avisos'].append(f'La serie {serie} ya está registrada.')
                repetida = True
            elif serie and serie in series_lista:
                f['avisos'].append(f'La serie {serie} se repite en la lista.')
                repetida = True
            if codigo and codigo in codigos:
                f['avisos'].append(f'El código anterior {datos["codigo_anterior"]} ya está registrado.')
                repetida = True
            elif codigo and codigo in codigos_lista:
                f['avisos'].append(f'El código anterior {datos["codigo_anterior"]} se repite en la lista.')
                repetida = True
            series_lista.add(serie)
            codigos_lista.add(codigo)
        f['estado'] = 'error' if f['errores'] else 'repetida' if repetida else 'ok'
    resumen = {estado: [f for f in filas if f['estado'] == estado] for estado in ('ok', 'repetida', 'error')}
    resumen.update({f'bienes_{e}': sum(f['cantidad'] for f in resumen[e]) for e in ('ok', 'repetida')})
    return info, filas, resumen


def _mostrar_revision(info, filas, resumen, original):
    problemas = [f for f in filas if f['estado'] != 'ok']
    correctas = [f for f in filas if f['estado'] == 'ok']
    return render_template(
        'patrimonio/importar.html', info=info, filas=filas, resumen=resumen, original=original,
        visibles=problemas + correctas[:MOSTRAR_SIN_PROBLEMAS],
        ocultas=max(0, len(correctas) - MOSTRAR_SIN_PROBLEMAS),
        archivo=session['pat_importar']['archivo'], max_filas=MAX_FILAS,
    )


@patrimonio_bp.route('/importar')
def importar():
    return render_template('patrimonio/importar.html', max_filas=MAX_FILAS)


@patrimonio_bp.route('/importar/plantilla')
def plantilla_importar():
    contenido = plantilla(
        PatCategoria.query.filter_by(activa=True).order_by(PatCategoria.nombre).all(),
        PatUbicacion.query.filter_by(activa=True).order_by(PatUbicacion.nombre, PatUbicacion.area).all(),
        CONDICIONES,
    )
    respuesta = make_response(contenido)
    respuesta.headers['Content-Type'] = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    respuesta.headers['Content-Disposition'] = 'attachment; filename="Plantilla de bienes - Patrimonio.xlsx"'
    return respuesta


@patrimonio_bp.route('/importar', methods=['POST'])
def revisar_importacion():
    archivo = request.files.get('archivo')
    if archivo is None or not archivo.filename:
        flash('Elige el archivo de Excel.', 'danger')
        return redirect(url_for('patrimonio.importar'))
    contenido = archivo.read(MAX_EXCEL + 1)
    if len(contenido) > MAX_EXCEL:
        flash('El archivo pesa más de 10 MB. Quita las hojas o imágenes que no sean la lista.', 'danger')
        return redirect(url_for('patrimonio.importar'))
    if not archivo.filename.lower().endswith('.xlsx') or not contenido.startswith(b'PK'):
        flash('El archivo debe ser un Excel .xlsx. Si es .xls o .csv, ábrelo en Excel y guárdalo como '
              '«Libro de Excel (.xlsx)».', 'danger')
        return redirect(url_for('patrimonio.importar'))
    try:
        info, filas, resumen = _revisar(contenido)
    except ErrorArchivo as e:
        flash(str(e), 'danger')
        return redirect(url_for('patrimonio.importar'))
    _olvidar_pendiente()
    nombre = f'{os.urandom(16).hex()}.xlsx'
    with open(os.path.join(_carpeta_importar(), nombre), 'wb') as destino:
        destino.write(contenido)
    original = os.path.basename(archivo.filename.replace('\\', '/'))[:100]
    session['pat_importar'] = {'archivo': nombre, 'original': original}
    return _mostrar_revision(info, filas, resumen, original)


@patrimonio_bp.route('/importar/confirmar', methods=['POST'])
def confirmar_importacion():
    ruta, pendiente = _ruta_pendiente()
    if ruta is None or request.form.get('archivo') != pendiente.get('archivo'):
        flash('Esta revisión ya no está disponible. Sube el archivo otra vez.', 'warning')
        return redirect(url_for('patrimonio.importar'))
    with open(ruta, 'rb') as origen:
        info, filas, resumen = _revisar(origen.read())
    incluir = bool(request.form.get('incluir_repetidas'))
    elegidas = resumen['ok'] + (resumen['repetida'] if incluir else [])
    total = sum(f['cantidad'] for f in elegidas)
    # Si algo cambió desde la revisión (otra persona registró bienes), se vuelve a mostrar
    if total != request.form.get('total', type=int):
        flash('Algo cambió desde la revisión. Revisa la lista otra vez antes de importar.', 'warning')
        return _mostrar_revision(info, filas, resumen, pendiente.get('original', ''))
    if not total:
        flash('No hay filas para importar.', 'warning')
        return _mostrar_revision(info, filas, resumen, pendiente.get('original', ''))
    nuevos = []
    for f in sorted(elegidas, key=lambda x: x['numero']):
        for _ in range(f['cantidad']):
            bien = PatBien(codigo=siguiente_codigo_bien(f['datos']['categoria']), creado_por_id=g.usuario.id,
                           **f['datos'])
            db.session.add(bien)
            registrar_evento(bien, 'alta', g.usuario,
                             detalle=f'Importado de Excel: {pendiente.get("original", "")}, fila {f["numero"]}'[:300])
            nuevos.append(bien)
    db.session.commit()
    _olvidar_pendiente()
    omitidas = len(filas) - len(elegidas)
    flash(f'Se importaron {len(nuevos)} bienes.' + (f' Se omitieron {omitidas} filas.' if omitidas else ''), 'success')
    return redirect(url_for('patrimonio.bienes'))


@patrimonio_bp.route('/importar/cancelar', methods=['POST'])
def cancelar_importacion():
    _olvidar_pendiente()
    flash('Se canceló la importación. No se guardó nada.', 'info')
    return redirect(url_for('patrimonio.importar'))


# ---------- Bandeja de OCS Inventory ----------

VISTAS_OCS = {'pendientes': 'Por registrar', 'vinculados': 'Vinculados', 'descartados': 'Descartados'}


@patrimonio_bp.route('/ocs')
def bandeja_ocs():
    vista = request.args.get('vista') if request.args.get('vista') in VISTAS_OCS else 'pendientes'
    base = PatDetectado.query.filter_by(origen='ocs')
    filtros = {
        'pendientes': base.filter(PatDetectado.bien_id.is_(None), PatDetectado.descartado.is_(False)),
        'vinculados': base.filter(PatDetectado.bien_id.isnot(None)),
        'descartados': base.filter(PatDetectado.bien_id.is_(None), PatDetectado.descartado.is_(True)),
    }
    limite = ocs.sin_reporte_desde()
    hace_un_mes = datetime.now() - timedelta(days=ocs.DIAS_SIN_REPORTE)
    return render_template(
        'patrimonio/ocs.html', vista=vista, vistas=VISTAS_OCS,
        equipos=filtros[vista].order_by(PatDetectado.nombre).all(),
        cuentas={v: q.count() for v, q in filtros.items()},
        sin_reporte=filtros['vinculados'].filter(
            PatDetectado.ultimo_reporte < limite, PatDetectado.bien.has(PatBien.situacion != 'baja'))
            .order_by(PatDetectado.ultimo_reporte).all(),
        cambios=PatEvento.query.filter(PatEvento.tipo == 'hardware', PatEvento.fecha >= hace_un_mes)
            .order_by(PatEvento.id.desc()).limit(20).all(),
        configurada=ocs.configurada(), ultima=ocs.ultima_sincronizacion(), limite=limite,
        formato_hardware=ocs.formato_hardware,
    )


@patrimonio_bp.route('/ocs/sincronizar', methods=['POST'])
def sincronizar_ocs():
    # Con límite de tiempo para no cortar la página; lo que falte sigue en la próxima sincronización
    r = ocs.sincronizar(origen='manual', limite_segundos=20)
    if r['ocupado']:
        flash('Ya hay una sincronización en curso. Espera un momento y vuelve a cargar la página.', 'info')
    elif r['error']:
        flash(r['error'], 'danger')
    else:
        texto = (f"Se leyeron {r['leidos']} de {r['en_ocs']} equipos de OCS: {r['nuevos']} nuevos, "
                 f"{r['vinculados']} vinculados por serie y {r['cambios']} con cambios de hardware. "
                 f"Periféricos nuevos: {r.get('perifericos_nuevos', 0)}.")
        if r['faltan']:
            texto += f" Faltan {r['faltan']}: vuelve a sincronizar para seguir."
        if r['errores']:
            texto += f" {r['errores']} no se pudieron leer."
        if r['red_error']:
            texto += f" No se pudo leer la red: {r['red_error']}"
        else:
            texto += f" En la red: {r['red_total']} dispositivos, {r['red_nuevos']} nuevos."
        flash(texto, 'warning' if r['errores'] or r['red_error'] else 'success')
    destino = {'red': 'patrimonio.bandeja_red', 'perifericos': 'patrimonio.bandeja_perifericos'}
    return redirect(url_for(destino.get(request.form.get('desde'), 'patrimonio.bandeja_ocs')))


def _volver_bandeja(detectado, **opciones):
    """A la bandeja de donde vino el equipo; en la de red se conservan los filtros."""
    if detectado is not None and detectado.origen == ocs.ORIGEN_PERIFERICO:
        return redirect(url_for('patrimonio.bandeja_perifericos', **opciones))
    if detectado is None or detectado.origen != red.ORIGEN:
        return redirect(url_for('patrimonio.bandeja_ocs', **opciones))
    filtros = {k: request.form[k] for k in ('mostrar', 'red', 'fabricante', 'tipo', 'visto', 'q', 'pagina')
               if request.form.get(k)} if request.endpoint == 'patrimonio.vincular_ocs' else {}
    return redirect(url_for('patrimonio.bandeja_red', **filtros, **opciones))


def _detectado_bloqueado(id):
    detectado = PatDetectado.query.filter_by(id=id).with_for_update(of=PatDetectado).first()
    if detectado is None:
        abort(404)
    return detectado


@patrimonio_bp.route('/ocs/<int:id>/vincular', methods=['POST'])
def vincular_ocs(id):
    detectado = _detectado_bloqueado(id)
    codigo = _codigo_leido(request.form.get('codigo'))
    bien = PatBien.query.filter_by(codigo=codigo).first() if codigo else None
    if detectado.bien_id:
        flash(f'«{detectado.nombre}» ya está vinculado con {detectado.bien.codigo}.', 'warning')
    elif bien is None:
        flash(f'No hay ningún bien con el código «{codigo}».', 'danger')
    elif bien.detectado:
        flash(f'{bien.codigo} ya está vinculado con el equipo «{bien.detectado.nombre}» de OCS.', 'warning')
    else:
        detectado.bien = bien
        detectado.descartado = False
        registrar_evento(bien, 'ocs', g.usuario, detalle=f'Vinculado con el equipo «{detectado.nombre}» de OCS.')
        db.session.commit()
        flash(f'«{detectado.nombre}» quedó vinculado con {bien.codigo}.', 'success')
        return _volver_bandeja(detectado)
    db.session.rollback()
    return _volver_bandeja(detectado)


@patrimonio_bp.route('/ocs/<int:id>/desvincular', methods=['POST'])
def desvincular_ocs(id):
    detectado = _detectado_bloqueado(id)
    if detectado.bien_id:
        registrar_evento(detectado.bien, 'ocs_desvinculo', g.usuario,
                         detalle=f'Se separó del equipo «{detectado.nombre}» de OCS.')
        codigo = detectado.bien.codigo
        detectado.bien = None
        db.session.commit()
        flash(f'«{detectado.nombre}» ya no está vinculado con {codigo}; volvió a «Por registrar».', 'info')
    else:
        db.session.rollback()
    return _volver_bandeja(detectado, vista='vinculados')


@patrimonio_bp.route('/ocs/<int:id>/descartar', methods=['POST'])
def descartar_ocs(id):
    detectado = _detectado_bloqueado(id)
    if not detectado.bien_id:
        detectado.descartado = not detectado.descartado
        db.session.commit()
        flash(f'«{detectado.nombre}» ' + ('se descartó: no se pedirá registrarlo.' if detectado.descartado
                                          else 'volvió a «Por registrar».'), 'info')
    else:
        db.session.rollback()
    return _volver_bandeja(detectado, vista='descartados' if not detectado.descartado else None)


@patrimonio_bp.route('/documentos/<int:id>')
def ver_documento(id):
    documento = db.get_or_404(PatDocumento, id)
    ruta = ruta_comprobante(documento.archivo, CARPETA_PATRIMONIO)
    if not ruta:
        abort(404)
    ext = documento.archivo.rsplit('.', 1)[-1].lower()
    return send_file(ruta, mimetype=MIMETYPES.get(ext, 'application/octet-stream'),
                     download_name=f'Patrimonio {documento.tipo} {documento.id}.{ext}')


# Datos editables: (atributo, etiqueta en el historial)
CAMPOS_EDITABLES = (
    ('nombre', 'Nombre'), ('marca', 'Marca'), ('modelo', 'Modelo'), ('serie', 'Número de serie'),
    ('ubicacion', 'Ubicación'), ('condicion', 'Condición'), ('fecha_compra', 'Fecha de compra'),
    ('fecha_uso', 'Inicio de uso'),
    ('costo', 'Costo sin IGV'), ('proveedor', 'Proveedor'), ('comprobante_numero', 'N° de comprobante'),
    ('codigo_anterior', 'Código anterior'), ('observaciones', 'Observaciones'),
)


def _para_historial(valor):
    if valor is None:
        return ''
    if isinstance(valor, PatUbicacion):
        return valor.etiqueta
    if isinstance(valor, Decimal):
        return f'S/ {valor:,.2f}'
    if isinstance(valor, date):
        return valor.strftime('%d/%m/%Y')
    return str(valor)


def _version(bien_id):
    """Último evento del bien: cambia cada vez que alguien lo modifica."""
    return db.session.query(func.max(PatEvento.id)).filter_by(bien_id=bien_id).scalar() or 0


@patrimonio_bp.route('/bienes/<int:id>/editar', methods=['GET', 'POST'])
def editar_bien(id):
    # En el POST se bloquea la fila para que dos ediciones a la vez no se pisen
    consulta = PatBien.query.filter_by(id=id)
    if request.method == 'POST':
        consulta = consulta.with_for_update(of=PatBien)
    bien = consulta.first_or_404()
    if not bien.editable:
        abort(403)
    version = _version(id)
    if request.method == 'GET':
        valores = {
            campo: getattr(bien, campo) or '' for campo in
            ('nombre', 'marca', 'modelo', 'serie', 'codigo_anterior', 'condicion', 'observaciones',
             'proveedor', 'comprobante_numero')
        }
        valores['ubicacion_id'] = str(bien.ubicacion_id)
        valores['fecha_compra'] = bien.fecha_compra.isoformat() if bien.fecha_compra else ''
        valores['fecha_uso'] = bien.fecha_uso.isoformat() if bien.fecha_uso else ''
        valores['costo'] = f'{bien.costo:.2f}' if bien.costo is not None else ''
        return _mostrar_formulario(valores, [], bien, version)

    if request.form.get('version', type=int) != version:
        flash('Otra persona modificó este bien mientras lo editabas. Revisa los datos actuales y vuelve a intentarlo.', 'warning')
        return redirect(url_for('patrimonio.ver_bien', id=id))

    datos, errores = _leer_bien(bien)
    motivo = _texto('motivo', 300)
    if motivo is None:
        errores.append('El motivo admite hasta 300 caracteres.')
    repetidos, documentos = [], {}
    if not errores and datos['serie'] != bien.serie:
        repetidos = _series_repetidas([datos['serie']], propio_id=id)
    if not errores and not repetidos:
        documentos, errores = _recibir_archivos()
    for e in errores:
        flash(e, 'danger')
    if errores or repetidos:
        return _mostrar_formulario(request.form, repetidos, bien, version, series=[datos['serie']])

    cambios = []
    for campo, etiqueta in CAMPOS_EDITABLES:
        antes, despues = getattr(bien, campo), datos[campo]
        if antes != despues:
            cambios.append({'campo': etiqueta, 'antes': _para_historial(antes), 'despues': _para_historial(despues)})
            setattr(bien, campo, despues)
    if cambios:
        registrar_evento(bien, 'edicion', g.usuario, detalle=motivo or None, cambios=cambios)
    _adjuntar(bien, documentos, detalle=motivo or None)
    aviso_boleta = _compartir_comprobante([bien], datos, documentos)
    if cambios or documentos or aviso_boleta:
        _confirmar(documentos)
        flash('Se guardaron los cambios y quedaron en el historial.', 'success')
        if aviso_boleta:
            flash(aviso_boleta, 'info')
    else:
        db.session.rollback()
        flash('No había cambios por guardar.', 'info')
    return redirect(url_for('patrimonio.ver_bien', id=id))


@patrimonio_bp.route('/configuracion')
def configuracion():
    """Categorías y depreciación para todo Patrimonio; ubicaciones, cargos y áreas solo para administradores."""
    return render_template(
        'patrimonio/configuracion.html',
        categorias=PatCategoria.query.order_by(PatCategoria.activa.desc(), PatCategoria.nombre).all(),
        ubicaciones=PatUbicacion.query.order_by(
            PatUbicacion.activa.desc(), PatUbicacion.nombre, PatUbicacion.area).all(),
        obras=[c.valor for c in Catalogo.query.filter_by(tipo='ubicacion').order_by(Catalogo.valor).all()],
        tipos_ubicacion=TIPOS_UBICACION, tipos_catalogo=TIPOS_CATALOGO,
        catalogos=PatCatalogo.query.order_by(PatCatalogo.activo.desc(), PatCatalogo.nombre).all(),
        depreciacion=PatDepreciacion.query.first(),
    )


@patrimonio_bp.route('/configuracion/depreciacion', methods=['POST'])
def guardar_depreciacion():
    """Tasa anual de cada categoría y costo mínimo. Una tasa vacía deja a esa categoría sin cálculo."""
    def numero(campo, maximo):
        texto = (request.form.get(campo) or '').strip()
        if not texto:
            return None
        valor = Decimal(texto)
        if not valor.is_finite() or not 0 <= valor <= maximo:
            raise InvalidOperation
        return valor.quantize(Decimal('0.01'))

    categorias = PatCategoria.query.all()
    try:
        # Una categoría creada mientras la página estaba abierta no viene en el formulario: no se toca
        tasas = {c: numero(f'tasa_{c.id}', 100) for c in categorias if f'tasa_{c.id}' in request.form}
        minimo = numero('minimo', COSTO_MAXIMO) or Decimal(0)
    except InvalidOperation:
        flash('No se guardó: las tasas van de 0 a 100 y el costo mínimo no puede ser negativo. Usa punto decimal.', 'danger')
        return _volver('depreciacion')
    for categoria, tasa in tasas.items():
        categoria.tasa = tasa
    ajuste = PatDepreciacion.query.first()
    if ajuste is None:
        ajuste = PatDepreciacion()
        db.session.add(ajuste)
    ajuste.minimo = minimo
    ajuste.actualizado_en, ajuste.actualizado_por_nombre = datetime.now(), g.usuario.nombre_completo
    db.session.commit()
    flash('Se guardó la configuración de depreciación.', 'success')
    return _volver('depreciacion')


# ---------- Categorías ----------

def _datos_categoria(propia_id=None):
    """Valida el formulario de categoría. Devuelve (nombre, prefijo) o None si ya avisó del error."""
    nombre = _texto('nombre', 80)
    prefijo = (_texto('prefijo', 4) or '').upper()
    if not nombre:
        flash('Escribe el nombre de la categoría (máximo 80 caracteres).', 'danger')
        return None
    if not re.fullmatch(r'[A-Z]{2,4}', prefijo):
        flash('El prefijo debe tener de 2 a 4 letras, sin tildes ni números. Ej: COM.', 'danger')
        return None
    for c in PatCategoria.query.all():
        if c.id == propia_id:
            continue
        if c.nombre.lower() == nombre.lower():
            flash(f'Ya existe la categoría "{c.nombre}".', 'warning')
            return None
        if c.prefijo == prefijo:
            flash(f'El prefijo {prefijo} ya lo usa "{c.nombre}".', 'warning')
            return None
    return nombre, prefijo


@patrimonio_bp.route('/categorias', methods=['POST'])
def crear_categoria():
    datos = _datos_categoria()
    if datos:
        db.session.add(PatCategoria(nombre=datos[0], prefijo=datos[1]))
        _guardar(f'Se agregó la categoría "{datos[0]}".', 'Esa categoría o prefijo ya existe.')
    return _volver('categorias')


@patrimonio_bp.route('/categorias/<int:id>/editar', methods=['POST'])
def editar_categoria(id):
    categoria = db.get_or_404(PatCategoria, id)
    datos = _datos_categoria(propia_id=id)
    if datos and categoria.en_uso and datos[1] != categoria.prefijo:
        flash(f'El prefijo {categoria.prefijo} ya no se puede cambiar: hay bienes con ese código.', 'danger')
        datos = None
    if datos:
        categoria.nombre, categoria.prefijo = datos
        _guardar(f'Se actualizó la categoría "{datos[0]}".', 'Esa categoría o prefijo ya existe.')
    return _volver('categorias')


@patrimonio_bp.route('/categorias/<int:id>/estado', methods=['POST'])
def estado_categoria(id):
    categoria = db.get_or_404(PatCategoria, id)
    categoria.activa = not categoria.activa
    db.session.commit()
    flash(f'La categoría "{categoria.nombre}" quedó {"activa" if categoria.activa else "inactiva"}.', 'info')
    return _volver('categorias')


# ---------- Ubicaciones ----------

def _datos_ubicacion(propia_id=None):
    """Valida el formulario de ubicación. Devuelve (tipo, nombre, area) o None si ya avisó del error."""
    tipo = request.form.get('tipo')
    if tipo not in TIPOS_UBICACION:
        flash('Elige si la ubicación es una sede o una obra.', 'danger')
        return None
    nombre = _texto('obra' if tipo == 'obra' else 'sede', 120)
    area = _texto('area', 80)
    if not nombre or area is None:
        flash('Completa el nombre de la ubicación (el área admite hasta 80 caracteres).', 'danger')
        return None
    if tipo == 'obra':
        actual = db.session.get(PatUbicacion, propia_id) if propia_id else None
        # Una obra retirada del catálogo se puede conservar en la ubicación que ya la usa
        conserva = actual is not None and actual.tipo == 'obra' and actual.nombre == nombre
        if not conserva and not Catalogo.query.filter_by(tipo='ubicacion', valor=nombre).first():
            flash('Elige una obra de la lista.', 'danger')
            return None
    for u in PatUbicacion.query.all():
        if u.id != propia_id and (u.nombre.lower(), u.area.lower()) == (nombre.lower(), area.lower()):
            flash(f'Ya existe la ubicación "{u.etiqueta}".', 'warning')
            return None
    return tipo, nombre, area


@patrimonio_bp.route('/ubicaciones', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def crear_ubicacion():
    datos = _datos_ubicacion()
    if datos:
        ubicacion = PatUbicacion(tipo=datos[0], nombre=datos[1], area=datos[2])
        db.session.add(ubicacion)
        _guardar(f'Se agregó la ubicación "{ubicacion.etiqueta}".', 'Esa ubicación ya existe.')
    return _volver('ubicaciones')


@patrimonio_bp.route('/ubicaciones/<int:id>/editar', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def editar_ubicacion(id):
    ubicacion = db.get_or_404(PatUbicacion, id)
    datos = _datos_ubicacion(propia_id=id)
    if datos:
        ubicacion.tipo, ubicacion.nombre, ubicacion.area = datos
        _guardar(f'Se actualizó la ubicación "{ubicacion.etiqueta}".', 'Esa ubicación ya existe.')
    return _volver('ubicaciones')


@patrimonio_bp.route('/ubicaciones/<int:id>/estado', methods=['POST'])
@solo_roles(*ROLES_SELECTOR)
def estado_ubicacion(id):
    ubicacion = db.get_or_404(PatUbicacion, id)
    ubicacion.activa = not ubicacion.activa
    db.session.commit()
    flash(f'La ubicación "{ubicacion.etiqueta}" quedó {"activa" if ubicacion.activa else "inactiva"}.', 'info')
    return _volver('ubicaciones')
