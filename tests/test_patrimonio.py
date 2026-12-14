"""Pruebas del módulo de Patrimonio. Ejecutar desde la raíz: python -m unittest discover -s tests -t ."""
import os
import secrets
import tempfile
import unittest

# La base temporal se define antes de importar la app: nunca se toca la base real
_carpeta = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ['DATABASE_URL'] = 'sqlite:///' + os.path.join(_carpeta.name, 'pruebas.db').replace('\\', '/')
os.environ['COMPROBANTES_DIR'] = os.path.join(_carpeta.name, 'comprobantes')

from app import app  # noqa: E402
from models.insumo import Catalogo, db  # noqa: E402
from models.patrimonio import PatCategoria, PatUbicacion  # noqa: E402
from models.usuario import ROLES_USUARIO, Usuario  # noqa: E402


class PatrimonioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sesiones = {}
        with app.app_context():
            for rol in ROLES_USUARIO:
                u = Usuario(username=f'prueba_{rol}', nombre_completo=rol, rol=rol)
                u.set_password(secrets.token_urlsafe(16))
                db.session.add(u)
                db.session.commit()
                cls.sesiones[rol] = (u.id, u.password_hash[-16:])

    def setUp(self):
        with app.app_context():
            PatUbicacion.query.delete()
            db.session.commit()

    def cliente(self, rol):
        c = app.test_client()
        with c.session_transaction() as s:
            s['uid'], s['ver'] = self.sesiones[rol]
            s['_csrf'] = 't'
        return c

    def enviar(self, ruta, rol='administrador', **datos):
        r = self.cliente(rol).post(f'/patrimonio{ruta}', data={'_csrf': 't', **datos}, follow_redirects=True)
        return r.status_code, r.get_data(as_text=True)

    def test_acceso_por_rol(self):
        permitidos = {'superadmin', 'administrador', 'logistica'}
        for rol in ROLES_USUARIO:
            with self.subTest(rol=rol):
                c = self.cliente(rol)
                self.assertEqual(c.get('/patrimonio').status_code, 200 if rol in permitidos else 403)
                configura = rol in {'superadmin', 'administrador'}
                self.assertEqual(c.get('/patrimonio/configuracion').status_code, 200 if configura else 403)
                if not configura:
                    for ruta in ('/categorias', '/ubicaciones', '/categorias/1/editar', '/categorias/1/estado',
                                 '/ubicaciones/1/editar', '/ubicaciones/1/estado'):
                        self.assertEqual(self.enviar(ruta, rol)[0], 403)

    def test_requiere_sesion_y_token(self):
        self.assertEqual(app.test_client().get('/patrimonio').status_code, 302)
        r = self.cliente('administrador').post('/patrimonio/categorias', data={'nombre': 'X', 'prefijo': 'XX'})
        self.assertEqual(r.status_code, 400)

    def test_cada_rol_llega_a_su_modulo(self):
        self.assertTrue(self.cliente('logistica').get('/').location.endswith('/patrimonio'))
        self.assertTrue(self.cliente('administrador').get('/').location.endswith('/portal'))
        self.assertIn('href="/patrimonio"', self.cliente('administrador').get('/portal').get_data(as_text=True))

    def test_menus_separados(self):
        patrimonio = self.cliente('administrador').get('/patrimonio').get_data(as_text=True)
        obra = self.cliente('administrador').get('/obra').get_data(as_text=True)
        self.assertNotIn('href="/kardex"', patrimonio)
        self.assertIn('href="/kardex"', obra)
        self.assertNotIn('/patrimonio/configuracion', obra)
        self.assertNotIn('/patrimonio/configuracion', self.cliente('logistica').get('/patrimonio').get_data(as_text=True))

    def test_obra_sigue_funcionando(self):
        c = self.cliente('administrador')
        for ruta in ('/obra', '/inventario', '/agregar', '/kardex', '/reportes', '/solicitudes', '/catalogos'):
            with self.subTest(ruta=ruta):
                self.assertEqual(c.get(ruta).status_code, 200)
        self.assertEqual(self.cliente('residente').get('/inventario').status_code, 200)
        self.assertEqual(self.cliente('logistica').get('/inventario').status_code, 403)

    def test_categorias(self):
        _, html = self.enviar('/categorias', nombre='  Equipos   de Topografía ', prefijo='top')
        self.assertIn('Se agregó la categoría', html)
        with app.app_context():
            cat = PatCategoria.query.filter_by(prefijo='TOP').one()
            self.assertEqual(cat.nombre, 'Equipos de Topografía')
            cid = cat.id
        self.assertIn('Ya existe la categoría', self.enviar('/categorias', nombre='EQUIPOS DE TOPOGRAFÍA', prefijo='EQT')[1])
        self.assertIn('ya lo usa', self.enviar('/categorias', nombre='Otra', prefijo='TOP')[1])
        for malo in ('T', 'TOPOS', 'T1', 'ÑÑ', ''):
            self.assertIn('El prefijo debe tener', self.enviar('/categorias', nombre='Otra', prefijo=malo)[1])
        self.assertIn('Se actualizó', self.enviar(f'/categorias/{cid}/editar', nombre='Topografía', prefijo='TOP')[1])
        self.enviar(f'/categorias/{cid}/estado')
        with app.app_context():
            self.assertFalse(db.session.get(PatCategoria, cid).activa)
        self.assertNotIn('Topografía', self.cliente('logistica').get('/patrimonio').get_data(as_text=True))

    def test_ubicaciones(self):
        self.assertIn('Se agregó', self.enviar('/ubicaciones', tipo='sede', sede='Oficina Principal', area='Contabilidad')[1])
        self.assertIn('Se agregó', self.enviar('/ubicaciones', tipo='sede', sede='Oficina Principal')[1])
        self.assertIn('Ya existe', self.enviar('/ubicaciones', tipo='sede', sede='oficina principal')[1])
        self.assertIn('Completa el nombre', self.enviar('/ubicaciones', tipo='sede', sede=' ')[1])
        self.assertIn('Elige si la ubicación', self.enviar('/ubicaciones', tipo='otro', sede='X')[1])
        self.assertIn('Elige una obra', self.enviar('/ubicaciones', tipo='obra', obra='Obra inventada')[1])

    def test_obra_retirada_del_catalogo_se_conserva(self):
        with app.app_context():
            db.session.add(Catalogo(tipo='ubicacion', valor='Obra Temporal'))
            db.session.commit()
        self.enviar('/ubicaciones', tipo='obra', obra='Obra Temporal')
        with app.app_context():
            Catalogo.query.filter_by(valor='Obra Temporal').delete()
            db.session.commit()
            uid = PatUbicacion.query.filter_by(nombre='Obra Temporal').one().id
        html = self.enviar(f'/ubicaciones/{uid}/editar', tipo='obra', obra='Obra Temporal', area='Caseta')[1]
        self.assertIn('Se actualizó', html)


if __name__ == '__main__':
    unittest.main()
