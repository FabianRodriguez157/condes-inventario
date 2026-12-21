import hmac
import re
import secrets
import time
from datetime import datetime
from functools import wraps

from flask import (
    Blueprint,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from models.insumo import db
from models.usuario import ROLES_SELECTOR, ROLES_USUARIO, Usuario

auth_bp = Blueprint('auth', __name__)

# La ficha breve del QR la ve cualquiera que escanee la etiqueta, sin cuenta
ENDPOINTS_PUBLICOS = {'auth.login', 'static', 'patrimonio.abrir_codigo', 'patrimonio.foto_publica'}
ENDPOINTS_CAMBIO_CLAVE = {'auth.cambiar_password', 'auth.logout', 'static'}

# Módulos de inventario de obra y quién puede entrar
BLUEPRINTS_OBRA = {'main', 'inventory', 'reports', 'solicitudes'}
# Roles de solo consulta: el visualizador solo ve el inventario; el residente además hace solicitudes
ENDPOINTS_SOLO_CONSULTA = {
    'visualizador': {'inventory.lista', 'reports.generar_pdf'},
    'residente': {'inventory.lista', 'reports.generar_pdf', 'solicitudes.bandeja'},
}
ROLES_OBRA = {'superadmin', 'administrador', 'jefe_inventario_obras', 'logistica_obras', 'residente', 'visualizador'}
ROLES_PATRIMONIO = {'superadmin', 'administrador', 'logistica'}

MAX_INTENTOS = 5
BLOQUEO_SEGUNDOS = 300
_intentos_fallidos = {}

# Hash ficticio para igualar el tiempo de respuesta cuando el usuario no existe
_HASH_FICTICIO = Usuario()
_HASH_FICTICIO.set_password(secrets.token_urlsafe(16))


def validar_password_segura(pwd):
    errores = []
    if len(pwd) < 10:
        errores.append('al menos 10 caracteres')
    if not re.search(r'[A-Z]', pwd):
        errores.append('una mayúscula')
    if not re.search(r'[a-z]', pwd):
        errores.append('una minúscula')
    if not re.search(r'\d', pwd):
        errores.append('un número')
    if not re.search(r'[^A-Za-z0-9]', pwd):
        errores.append('un símbolo')
    return errores


def validar_password_temporal(pwd):
    # Solo dura hasta el primer ingreso; la definitiva sí exige la política completa
    if len(pwd) < 8:
        return ['al menos 8 caracteres']
    return []


def obtener_csrf_token():
    if '_csrf' not in session:
        session['_csrf'] = secrets.token_urlsafe(32)
    return session['_csrf']


def destino_por_rol(usuario):
    if usuario.rol in ROLES_SELECTOR:
        return url_for('auth.portal')
    if usuario.rol == 'logistica':
        return url_for('patrimonio.panel')
    if usuario.rol in ENDPOINTS_SOLO_CONSULTA:
        return url_for('inventory.lista')
    return url_for('main.dashboard')


def solo_roles(*roles):
    def decorador(f):
        @wraps(f)
        def envoltura(*args, **kwargs):
            if g.usuario is None or g.usuario.rol not in roles:
                abort(403)
            return f(*args, **kwargs)
        return envoltura
    return decorador


def registrar_protecciones(app):
    @app.before_request
    def cargar_y_proteger():
        g.usuario = None
        if request.endpoint == 'static':
            return None  # estilos e imágenes: sin sesión ni base de datos, para que nunca dependan de ellas
        uid = session.get('uid')
        if uid is not None:
            usuario = db.session.get(Usuario, uid)
            if usuario and usuario.activo and session.get('ver') == usuario.password_hash[-16:]:
                g.usuario = usuario
            else:
                session.clear()

        if request.method == 'POST':
            token = request.form.get('_csrf', '')
            esperado = session.get('_csrf', '')
            if not esperado or not hmac.compare_digest(token, esperado):
                abort(400, 'Token de seguridad inválido. Recarga la página.')

        endpoint = request.endpoint or ''
        if endpoint in ENDPOINTS_PUBLICOS:
            return None

        if g.usuario is None:
            return redirect(url_for('auth.login', next=request.full_path if request.method == 'GET' else None))

        if g.usuario.debe_cambiar_password and endpoint not in ENDPOINTS_CAMBIO_CLAVE:
            return redirect(url_for('auth.cambiar_password'))

        if request.blueprint in BLUEPRINTS_OBRA and g.usuario.rol not in ROLES_OBRA:
            abort(403)
        if request.blueprint == 'patrimonio' and g.usuario.rol not in ROLES_PATRIMONIO:
            abort(403)
        if (g.usuario.rol in ENDPOINTS_SOLO_CONSULTA and request.blueprint in BLUEPRINTS_OBRA
                and endpoint not in ENDPOINTS_SOLO_CONSULTA[g.usuario.rol]):
            abort(403)
        return None

    @app.after_request
    def cabeceras_seguridad(resp):
        resp.headers.setdefault('X-Frame-Options', 'DENY')
        resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
        resp.headers.setdefault('Referrer-Policy', 'same-origin')
        if g.get('usuario') is not None:
            resp.headers['Cache-Control'] = 'no-store'
        elif request.endpoint == 'static' and resp.status_code in (200, 304):
            # Con ?v= la dirección cambia al cambiar el archivo: el navegador la guarda y no la pide en cada página.
            # private: solo la guarda el navegador, no los servidores intermedios
            resp.headers['Cache-Control'] = ('private, max-age=31536000, immutable' if request.args.get('v')
                                             else 'private, max-age=86400')
        return resp

    @app.context_processor
    def inyectar_usuario():
        return {
            'usuario_actual': g.get('usuario'),
            'csrf_token': obtener_csrf_token,
            'roles_usuario': ROLES_USUARIO,
        }


def _iniciar_sesion(usuario):
    session.clear()
    session.permanent = True
    session['uid'] = usuario.id
    # Si la contraseña cambia, las sesiones anteriores quedan invalidadas
    session['ver'] = usuario.password_hash[-16:]
    obtener_csrf_token()


def _destino_seguro(nxt):
    if nxt and nxt.startswith('/') and not nxt.startswith('//') and '\\' not in nxt:
        return nxt
    return None


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if g.usuario is not None:
        return redirect(destino_por_rol(g.usuario))

    if request.method == 'POST':
        username = request.form.get('username', '').strip().lower()
        password = request.form.get('password', '')
        clave = (username, request.remote_addr)

        fallos, desde = _intentos_fallidos.get(clave, (0, 0))
        if fallos >= MAX_INTENTOS and time.time() - desde < BLOQUEO_SEGUNDOS:
            flash('Demasiados intentos fallidos. Espera unos minutos e inténtalo de nuevo.', 'danger')
            return render_template('auth/login.html', username=username), 429

        usuario = Usuario.query.filter_by(username=username).first()
        valido = (usuario or _HASH_FICTICIO).check_password(password)

        if usuario and valido and usuario.activo:
            _intentos_fallidos.pop(clave, None)
            usuario.ultimo_acceso = datetime.now()
            db.session.commit()
            _iniciar_sesion(usuario)
            if usuario.debe_cambiar_password:
                return redirect(url_for('auth.cambiar_password'))
            return redirect(_destino_seguro(request.args.get('next')) or destino_por_rol(usuario))

        _intentos_fallidos[clave] = (fallos + 1, time.time())
        flash('Usuario o contraseña incorrectos.', 'danger')
        return render_template('auth/login.html', username=username), 401

    return render_template('auth/login.html')


@auth_bp.route('/logout', methods=['POST'])
def logout():
    session.clear()
    flash('Sesión cerrada correctamente.', 'success')
    return redirect(url_for('auth.login'))


@auth_bp.route('/cambiar-password', methods=['GET', 'POST'])
def cambiar_password():
    usuario = g.usuario
    obligatorio = usuario.debe_cambiar_password

    if request.method == 'POST':
        actual = request.form.get('actual', '')
        nueva = request.form.get('nueva', '')
        confirmar = request.form.get('confirmar', '')

        if not usuario.check_password(actual):
            flash('La contraseña actual no es correcta.', 'danger')
        elif nueva != confirmar:
            flash('La nueva contraseña y su confirmación no coinciden.', 'danger')
        elif nueva == actual:
            flash('La nueva contraseña debe ser distinta a la actual.', 'danger')
        elif errores := validar_password_segura(nueva):
            flash('La contraseña debe tener ' + ', '.join(errores) + '.', 'danger')
        else:
            usuario.set_password(nueva, debe_cambiar=False)
            db.session.commit()
            _iniciar_sesion(usuario)
            flash('Contraseña actualizada correctamente.', 'success')
            return redirect(destino_por_rol(usuario))

    return render_template('auth/cambiar_password.html', obligatorio=obligatorio)


@auth_bp.route('/')
def inicio():
    return redirect(destino_por_rol(g.usuario))


@auth_bp.route('/portal')
@solo_roles(*ROLES_SELECTOR)
def portal():
    return render_template('auth/portal.html')


@auth_bp.route('/usuarios', methods=['GET', 'POST'])
@solo_roles('superadmin')
def usuarios():
    if request.method == 'POST':
        username = request.form.get('username', '').strip().lower()
        nombre = request.form.get('nombre_completo', '').strip()
        rol = request.form.get('rol', '')
        password = request.form.get('password', '')

        if not re.fullmatch(r'[a-z0-9._-]{3,60}', username):
            flash('El usuario debe tener 3 a 60 caracteres: letras minúsculas, números, punto, guion.', 'danger')
        elif not nombre:
            flash('Ingresa el nombre completo.', 'danger')
        elif rol not in ROLES_USUARIO:
            flash('Rol no válido.', 'danger')
        elif Usuario.query.filter_by(username=username).first():
            flash(f'El usuario "{username}" ya existe.', 'danger')
        elif errores := validar_password_temporal(password):
            flash('La contraseña predeterminada debe tener ' + ', '.join(errores) + '.', 'danger')
        else:
            nuevo = Usuario(username=username, nombre_completo=nombre, rol=rol, activo=True)
            nuevo.set_password(password, debe_cambiar=True)
            db.session.add(nuevo)
            db.session.commit()
            flash(f'Usuario "{username}" creado. Deberá cambiar su contraseña al primer ingreso.', 'success')
            return redirect(url_for('auth.usuarios'))

    lista = Usuario.query.order_by(Usuario.username.asc()).all()
    return render_template('auth/usuarios.html', usuarios=lista)


@auth_bp.route('/usuarios/<int:id>/editar', methods=['POST'])
@solo_roles('superadmin')
def editar_usuario(id):
    usuario = db.get_or_404(Usuario, id)
    username = request.form.get('username', '').strip().lower()
    nombre = request.form.get('nombre_completo', '').strip()
    rol = request.form.get('rol', '')
    duplicado = Usuario.query.filter(Usuario.username == username, Usuario.id != usuario.id).first()

    if not re.fullmatch(r'[a-z0-9._-]{3,60}', username):
        flash('El usuario debe tener 3 a 60 caracteres: letras minúsculas, números, punto, guion.', 'danger')
    elif duplicado:
        flash(f'El usuario "{username}" ya existe.', 'danger')
    elif not nombre or len(nombre) > 120:
        flash('Ingresa un nombre completo válido.', 'danger')
    elif rol not in ROLES_USUARIO:
        flash('Rol no válido.', 'danger')
    elif usuario.id == g.usuario.id and rol != usuario.rol:
        flash('No puedes cambiar tu propio rol.', 'warning')
    else:
        usuario.username = username
        usuario.nombre_completo = nombre
        usuario.rol = rol
        db.session.commit()
        flash(f'Perfil de "{usuario.username}" actualizado.', 'success')
    return redirect(url_for('auth.usuarios'))


@auth_bp.route('/usuarios/<int:id>/restablecer', methods=['POST'])
@solo_roles('superadmin')
def restablecer_password(id):
    usuario = db.get_or_404(Usuario, id)
    password = request.form.get('password', '')
    if errores := validar_password_temporal(password):
        flash('La contraseña debe tener ' + ', '.join(errores) + '.', 'danger')
    else:
        usuario.set_password(password, debe_cambiar=True)
        db.session.commit()
        flash(f'Contraseña de "{usuario.username}" restablecida. Deberá cambiarla al ingresar.', 'success')
    return redirect(url_for('auth.usuarios'))


@auth_bp.route('/usuarios/<int:id>/estado', methods=['POST'])
@solo_roles('superadmin')
def cambiar_estado(id):
    usuario = db.get_or_404(Usuario, id)
    if usuario.id == g.usuario.id:
        flash('No puedes desactivar tu propia cuenta.', 'warning')
    else:
        usuario.activo = not usuario.activo
        db.session.commit()
        flash(f'Usuario "{usuario.username}" {"activado" if usuario.activo else "desactivado"}.', 'success')
    return redirect(url_for('auth.usuarios'))
