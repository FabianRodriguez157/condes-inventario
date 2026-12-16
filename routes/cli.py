import re

import click

from models.insumo import db
from models.usuario import ROLES_USUARIO, Usuario
from routes.auth import validar_password_temporal


def _pedir_clave_temporal():
    clave = click.prompt('Contraseña predeterminada', hide_input=True, confirmation_prompt='Repite la contraseña')
    if errores := validar_password_temporal(clave):
        raise click.ClickException('La contraseña debe tener ' + ', '.join(errores) + '.')
    return clave


def registrar_comandos(app):
    @app.cli.command('comprimir-comprobantes')
    @click.option('--dias', default=2, show_default=True, type=click.IntRange(0),
                  help='Solo comprime fotos con al menos estos días de antigüedad.')
    def comprimir(dias):
        """Comprime las fotos de conformidad (lo ejecuta el servicio «compresor» cada 2 días)."""
        from routes.compresion import comprimir_comprobantes, formato_peso
        r = comprimir_comprobantes(dias, origen='automática')
        if r['ocupado']:
            click.echo('Ya hay una compresión en curso; se omite esta ejecución.')
            return
        click.echo(f"[{r['fecha']}] Comprimidas: {r['comprimidos']} | sin ahorro: {r['sin_ahorro']} | "
                   f"faltantes: {r['faltantes']} | errores: {r['errores']} | "
                   f"{formato_peso(r['bytes_antes'])} -> {formato_peso(r['bytes_despues'])}")

    @app.cli.command('sincronizar-ocs')
    def sincronizar_ocs():
        """Lee las computadoras de OCS Inventory (lo ejecuta el servicio «sincronizador» una vez al día)."""
        from routes.ocs import configurada, sincronizar
        if not configurada():
            click.echo('OCS no está configurado (OCS_API_URL vacío); no se hace nada.')
            return
        r = sincronizar(origen='automática')
        if r['ocupado']:
            click.echo('Ya hay una sincronización en curso; se omite esta ejecución.')
        elif r['error']:
            click.echo(f"[{r['fecha']}] Error: {r['error']}")
        else:
            click.echo(f"[{r['fecha']}] OCS: {r['en_ocs']} equipos | leídos: {r['leidos']} | nuevos: {r['nuevos']} | "
                       f"vinculados: {r['vinculados']} | cambios de hardware: {r['cambios']} | errores: {r['errores']}")
            click.echo(f"    Red: error: {r['red_error']}" if r['red_error'] else
                       f"    Red: {r['red_total']} dispositivos | nuevos: {r['red_nuevos']}")

    @app.cli.command('crear-usuario')
    @click.argument('username')
    @click.option('--rol', type=click.Choice(list(ROLES_USUARIO)), prompt='Rol (administrador / logistica / logistica_obras)')
    @click.option('--nombre', prompt='Nombre completo')
    def crear_usuario(username, rol, nombre):
        """Crea un usuario; deberá cambiar su contraseña al primer ingreso."""
        username = username.strip().lower()
        if not re.fullmatch(r'[a-z0-9._-]{3,60}', username):
            raise click.ClickException('Usuario inválido: 3 a 60 caracteres (minúsculas, números, punto, guion).')
        if Usuario.query.filter_by(username=username).first():
            raise click.ClickException(f'El usuario "{username}" ya existe.')
        clave = _pedir_clave_temporal()
        usuario = Usuario(username=username, nombre_completo=nombre.strip(), rol=rol, activo=True)
        usuario.set_password(clave, debe_cambiar=True)
        db.session.add(usuario)
        db.session.commit()
        click.echo(f'Usuario "{username}" ({ROLES_USUARIO[rol]}) creado. Cambiará su contraseña al primer ingreso.')

    @app.cli.command('restablecer-clave')
    @click.argument('username')
    def restablecer_clave(username):
        """Asigna una nueva contraseña predeterminada y reactiva la cuenta."""
        usuario = Usuario.query.filter_by(username=username.strip().lower()).first()
        if not usuario:
            raise click.ClickException(f'El usuario "{username}" no existe.')
        usuario.set_password(_pedir_clave_temporal(), debe_cambiar=True)
        usuario.activo = True
        db.session.commit()
        click.echo(f'Contraseña de "{usuario.username}" restablecida. Deberá cambiarla al ingresar.')

    @app.cli.command('listar-usuarios')
    def listar_usuarios():
        """Muestra los usuarios registrados (sin contraseñas)."""
        for u in Usuario.query.order_by(Usuario.username).all():
            estado = 'activo' if u.activo else 'INACTIVO'
            pendiente = ' | clave pendiente' if u.debe_cambiar_password else ''
            click.echo(f'{u.username:20} {u.rol_etiqueta:25} {estado}{pendiente}')
