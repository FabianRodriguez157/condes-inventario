"""Pruebas del módulo de Patrimonio. Ejecutar desde la raíz: python -m unittest discover -s tests -t ."""
import io
import os
import re
import secrets
import tempfile
import threading
import time
import unittest
from datetime import datetime
from unittest import mock
from datetime import date, timedelta
from decimal import Decimal

# La base temporal se define antes de importar la app: nunca se toca la base real
_carpeta = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ['DATABASE_URL'] = 'sqlite:///' + os.path.join(_carpeta.name, 'pruebas.db').replace('\\', '/')
os.environ['COMPROBANTES_DIR'] = os.path.join(_carpeta.name, 'comprobantes')
os.environ['EXPLORADOR_DIR'] = os.path.join(_carpeta.name, 'explorador')

from openpyxl import load_workbook  # noqa: E402
from PIL import Image  # noqa: E402

import explorador  # noqa: E402
from app import app  # noqa: E402
from models.depreciacion import acumulada_al_mes, mes_siguiente  # noqa: E402
from models.insumo import Catalogo, db  # noqa: E402
from models.patrimonio import (  # noqa: E402
    PatBaja, PatRed, PatCampana, PatCampanaBien, PatCatalogo, PatDepreciacion, PatActa, PatActaBien, PatBien, PatCategoria, PatDetectado, PatDocumento, PatEtiqueta, PatEvento, PatMantenimiento, PatTrabajador, PatVencimiento, PatUbicacion, migrar_cargos_y_areas, migrar_eventos_de_alta)
from models.usuario import ROLES_USUARIO, Usuario  # noqa: E402
from routes import fabricantes, ocs, red  # noqa: E402
from routes.compresion import comprimir_comprobantes, estado_almacenamiento  # noqa: E402


CARPETA = os.path.join(os.environ['COMPROBANTES_DIR'], 'patrimonio')
IMPORTACIONES = os.path.join(os.environ['COMPROBANTES_DIR'], 'importaciones')


def imagen(formato='JPEG', lado=60):
    b = io.BytesIO()
    Image.effect_noise((lado, lado), 60).convert('RGB').save(b, formato)
    b.seek(0)
    return b


def en_disco(carpeta=CARPETA):
    return sorted(os.listdir(carpeta)) if os.path.isdir(carpeta) else []


class PatrimonioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sesiones = {}
        with app.app_context():
            for rol in ROLES_USUARIO:
                u = Usuario.query.filter_by(username=f'prueba_{rol}').first()  # ya creado por otra clase
                if u is None:
                    u = Usuario(username=f'prueba_{rol}', nombre_completo=rol, rol=rol)
                    u.set_password(secrets.token_urlsafe(16))
                    db.session.add(u)
                    db.session.commit()
                cls.sesiones[rol] = (u.id, u.password_hash[-16:])

    def setUp(self):
        for carpeta in (CARPETA, IMPORTACIONES):
            for nombre in en_disco(carpeta):
                os.remove(os.path.join(carpeta, nombre))
        with app.app_context():
            PatEvento.query.delete()
            PatEtiqueta.query.delete()
            PatDetectado.query.delete()
            PatActaBien.query.delete()
            PatCampanaBien.query.delete()
            db.session.execute(db.text('DELETE FROM pat_campana_ubicaciones'))
            PatCampana.query.delete()
            PatBaja.query.delete()
            PatMantenimiento.query.delete()
            PatVencimiento.query.delete()
            PatActa.query.delete()
            PatBien.query.delete()
            PatTrabajador.query.delete()
            PatCatalogo.query.delete()
            db.session.add_all([PatCatalogo(tipo='cargo', nombre='Asistente'),
                                PatCatalogo(tipo='area', nombre='Contabilidad')])
            PatDocumento.query.delete()
            PatUbicacion.query.delete()
            PatDepreciacion.query.delete()
            PatCategoria.query.update({'ultimo_numero': 0, 'tasa': None})
            oficina = PatUbicacion(tipo='sede', nombre='Sede Base', area='TI')
            db.session.add(oficina)
            db.session.commit()
            self.com = PatCategoria.query.filter_by(prefijo='COM').one().id
            self.mob = PatCategoria.query.filter_by(prefijo='MOB').one().id
            self.sede = oficina.id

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
                self.assertEqual(c.get('/patrimonio/configuracion').status_code, 200 if rol in permitidos else 403)
                prohibidas = [] if configura else ['/ubicaciones', '/ubicaciones/1/editar', '/ubicaciones/1/estado',
                                                   '/catalogos/cargo', '/catalogos/1/editar', '/catalogos/1/estado']
                if rol not in permitidos:
                    prohibidas += ['/categorias', '/categorias/1/editar', '/categorias/1/estado', '/configuracion/depreciacion']
                for ruta in prohibidas:
                    self.assertEqual(self.enviar(ruta, rol)[0], 403, ruta)

    def test_logistica_configura_categorias_y_depreciacion(self):
        html = self.cliente('logistica').get('/patrimonio/configuracion').get_data(as_text=True)
        for texto in ('id="categorias"', 'id="depreciacion"', 'modalCategoria'):
            self.assertIn(texto, html)
        for texto in ('ubicaciones"', 'id="personal"', 'modalUbicacion', 'modalCatalogo', 'Sede Base'):
            self.assertNotIn(texto, html)
        self.assertIn('id="ubicaciones"', self.cliente('administrador').get('/patrimonio/configuracion').get_data(as_text=True))
        self.assertIn('Se actualizó', self.enviar(f'/categorias/{self.com}/editar', 'logistica', nombre='Equipos de Cómputo', prefijo='COM')[1])

    def test_requiere_sesion_y_token(self):
        self.assertEqual(app.test_client().get('/patrimonio').status_code, 302)
        r = self.cliente('administrador').post('/patrimonio/categorias', data={'nombre': 'X', 'prefijo': 'XX'})
        self.assertEqual(r.status_code, 400)

    def test_estilos_guardados_en_el_navegador(self):
        c = self.cliente('administrador')
        for ruta, dura in (('/static/css/tema.css?v=1', 'max-age=31536000'), ('/static/img/favicon.png', 'max-age=86400')):
            r = c.get(ruta)
            self.assertIn(dura, r.headers['Cache-Control'])
            self.assertIn('private', r.headers['Cache-Control'])
            self.assertNotIn('Cookie', r.headers.get('Vary', ''))
            self.assertNotIn('Set-Cookie', r.headers)
            r.close()
        self.assertNotIn('max-age', c.get('/static/css/no-existe.css?v=1').headers.get('Cache-Control', ''))
        self.assertEqual(c.get('/patrimonio').headers['Cache-Control'], 'no-store')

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
        self.assertIn('/patrimonio/configuracion', self.cliente('logistica').get('/patrimonio').get_data(as_text=True))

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

    # ---------- Bienes ----------

    def bien(self, rol=None, **extra):
        rol = rol or ('administrador' if 'detectado' in extra else 'logistica')  # la sección Red no es de Logística
        datos = {'nombre': 'Laptop', 'categoria_id': self.com, 'ubicacion_id': self.sede, 'condicion': 'Bueno', **extra}
        return self.enviar('/bienes/nuevo', rol, **datos)[1]

    def codigos(self):
        with app.app_context():
            return [b.codigo for b in PatBien.query.order_by(PatBien.id)]

    def test_codigo_automatico_e_inmutable(self):
        c = self.cliente('logistica')
        html = c.get('/patrimonio/bienes/nuevo').get_data(as_text=True)
        self.assertIn('Lo crea el sistema al guardar', html)
        self.assertNotIn('name="codigo', html)  # ni el código ni el anterior
        self.bien(codigo='PAT-COM-9999', id='77')  # aunque se envíe a la fuerza
        self.assertEqual(self.codigos(), ['PAT-COM-0001'])
        with app.app_context():
            bid = PatBien.query.one().id
        html = c.get(f'/patrimonio/bienes/{bid}/editar').get_data(as_text=True)
        self.assertNotIn('name="codigo', html)
        version = re.search(r'name="version" value="(\d*)"', html).group(1)
        self.enviar(f'/bienes/{bid}/editar', 'logistica', version=version, nombre='Otra', ubicacion_id=self.sede, condicion='Bueno',
                    codigo='PAT-COM-9999', id='77')
        with app.app_context():
            b = PatBien.query.one()
            self.assertEqual((b.id, b.codigo, b.nombre), (bid, 'PAT-COM-0001', 'Otra'))
            for campo, valor in (('codigo', 'PAT-COM-9999'), ('id', 9999)):
                b = PatBien.query.one()
                setattr(b, campo, valor)
                with self.assertRaises(ValueError):
                    db.session.commit()
                db.session.rollback()
        self.assertEqual(self.codigos(), ['PAT-COM-0001'])

    def test_codigo_por_categoria(self):
        self.bien(); self.bien(); self.bien(categoria_id=self.mob, nombre='Silla')
        self.assertEqual(self.codigos(), ['PAT-COM-0001', 'PAT-COM-0002', 'PAT-MOB-0001'])

    def test_codigo_no_se_reutiliza(self):
        self.bien(); self.bien()
        with app.app_context():
            ultimo = PatBien.query.filter_by(codigo='PAT-COM-0002').one().id
            PatEvento.query.filter_by(bien_id=ultimo).delete()
            PatBien.query.filter_by(id=ultimo).delete()
            db.session.commit()
        self.bien()
        self.assertEqual(self.codigos(), ['PAT-COM-0001', 'PAT-COM-0003'])

    def test_registros_simultaneos(self):
        hilos = [threading.Thread(target=self.bien) for _ in range(8)]
        for h in hilos: h.start()
        for h in hilos: h.join()
        self.assertEqual(sorted(self.codigos()), [f'PAT-COM-{n:04d}' for n in range(1, 9)])

    def test_datos_guardados(self):
        html = self.bien(marca=' Dell ', modelo='5420', serie='abc 123', costo='2500.50', fecha_compra='2025-01-15')
        self.assertIn('PAT-COM-0001', html)
        with app.app_context():
            b = PatBien.query.one()
            self.assertEqual((b.marca, b.serie, b.costo, b.fecha_compra, b.situacion),
                             ('Dell', 'ABC 123', Decimal('2500.50'), date(2025, 1, 15), 'disponible'))
            self.assertEqual(b.creado_por_id, self.sesiones['logistica'][0])

    def test_datos_invalidos(self):
        manana = (date.today() + timedelta(days=1)).isoformat()
        for malo in ({'nombre': ' '}, {'nombre': 'x' * 121}, {'categoria_id': 9999}, {'ubicacion_id': ''},
                     {'condicion': 'Nuevo'}, {'costo': '-1'}, {'costo': 'NaN'}, {'costo': 'abc'}, {'costo': '1e20'},
                     {'fecha_compra': manana}, {'fecha_compra': '2025-13-01'}):
            with self.subTest(malo=malo):
                self.assertIn('alert-danger', self.bien(**malo))
        self.assertEqual(self.codigos(), [])
        # El formulario conserva lo escrito
        self.assertIn('value="HP"', self.bien(marca='HP', costo='abc'))

    def test_inactivas_no_se_pueden_elegir(self):
        self.enviar(f'/ubicaciones/{self.sede}/estado')
        self.assertIn('Elige una ubicación', self.bien())

    def test_serie_repetida(self):
        self.bien(serie='SN-1')
        self.assertIn('ya está registrada', self.bien(serie='sn-1'))
        self.assertEqual(len(self.codigos()), 1)
        self.bien(serie='sn-1', confirmar_serie='SN-1')
        self.assertEqual(len(self.codigos()), 2)
        self.bien(); self.bien()  # sin serie no hay aviso
        self.assertEqual(len(self.codigos()), 4)
        # Confirmar una serie no sirve para otra
        self.bien(serie='SN-2')
        self.assertIn('ya está registrada', self.bien(serie='SN-2', confirmar_serie='SN-1'))

    def test_busqueda_y_filtros(self):
        self.bien(marca='Dell', serie='XYZ'); self.bien(nombre='Silla', categoria_id=self.mob, condicion='Malo')
        c = self.cliente('logistica')
        def ver(**f):
            h = c.get('/patrimonio/bienes', query_string=f).get_data(as_text=True)
            return 'PAT-COM-0001' in h, 'PAT-MOB-0001' in h
        self.assertEqual(ver(), (True, True))
        self.assertEqual(ver(q='laptop dell'), (True, False))
        self.assertEqual(ver(q='xyz'), (True, False))
        self.assertEqual(ver(q='mob-0001'), (False, True))
        self.assertEqual(ver(q='%'), (False, False))
        self.assertEqual(ver(categoria=self.mob), (False, True))
        self.assertEqual(ver(condicion='Malo'), (False, True))
        self.assertEqual(ver(ubicacion=self.sede), (True, True))
        self.assertEqual(ver(ubicacion='abc', pagina='-3', condicion='zzz'), (True, True))

    def test_paginas(self):
        with app.app_context():
            for n in range(55):
                db.session.add(PatBien(codigo=f'T-{n:03d}', nombre='Mesa', categoria_id=self.mob, ubicacion_id=self.sede))
            db.session.commit()
        c = self.cliente('logistica')
        html = c.get('/patrimonio/bienes?q=mesa').get_data(as_text=True)
        self.assertIn('Página 1 de 2', html)
        self.assertIn('q=mesa&amp;pagina=2', html)
        self.assertIn('T-000', c.get('/patrimonio/bienes?q=mesa&pagina=2').get_data(as_text=True))
        self.assertEqual(c.get('/patrimonio/bienes?q=mesa&pagina=9').status_code, 302)

    def test_prefijo_fijo_si_hay_bienes(self):
        self.bien()
        self.assertIn('ya no se puede cambiar', self.enviar(f'/categorias/{self.com}/editar', nombre='Cómputo', prefijo='PCS')[1])
        self.assertIn('Se actualizó', self.enviar(f'/categorias/{self.com}/editar', nombre='Equipos de Cómputo', prefijo='COM')[1])

    def test_panel_y_texto_escapado(self):
        self.bien(nombre='<script>x</script>', costo='1000'); self.bien()
        html = self.cliente('logistica').get('/patrimonio').get_data(as_text=True)
        self.assertIn('S/ 1,000.00', html)
        self.assertIn('1 bien sin costo', html)
        self.assertNotIn('<script>x', html)

    def test_bienes_por_rol(self):
        for rol in ('residente', 'logistica_obras', 'jefe_inventario_obras', 'visualizador'):
            self.assertEqual(self.cliente(rol).get('/patrimonio/bienes').status_code, 403)
            self.assertEqual(self.enviar('/bienes/nuevo', rol)[0], 403)

    # ---------- Ficha, edición e historial ----------

    def crear(self, **extra):
        self.bien(**extra)
        with app.app_context():
            return PatBien.query.order_by(PatBien.id.desc()).first().id

    def editar(self, bid, version=None, **extra):
        with app.app_context():
            if version is None:
                version = db.session.query(db.func.max(PatEvento.id)).filter_by(bien_id=bid).scalar()
        datos = {'nombre': 'Laptop', 'ubicacion_id': self.sede, 'condicion': 'Bueno', 'version': version, **extra}
        return self.enviar(f'/bienes/{bid}/editar', 'logistica', **datos)[1]

    def historial(self, bid):
        with app.app_context():
            return [(e.tipo, e.detalle, e.cambios, e.usuario_nombre)
                    for e in PatEvento.query.filter_by(bien_id=bid).order_by(PatEvento.id)]

    def test_alta_queda_en_historial(self):
        bid = self.crear()
        self.assertEqual(self.historial(bid), [('alta', None, None, 'logistica')])
        html = self.cliente('logistica').get(f'/patrimonio/bienes/{bid}').get_data(as_text=True)
        self.assertIn('Registro del bien', html)
        self.assertEqual(self.cliente('logistica').get('/patrimonio/bienes/99999').status_code, 404)

    def test_edicion_registra_solo_lo_que_cambia(self):
        bid = self.crear(marca='Dell', costo='100')
        with app.app_context():
            otra = PatUbicacion(nombre='Sede Norte'); db.session.add(otra); db.session.commit(); otra_id = otra.id
        html = self.editar(bid, marca='Dell', costo='1500.5', ubicacion_id=otra_id, condicion='Regular', motivo='Cambio de oficina')
        self.assertIn('Se guardaron los cambios', html)
        tipo, detalle, cambios, _ = self.historial(bid)[1]
        self.assertEqual((tipo, detalle), ('edicion', 'Cambio de oficina'))
        self.assertEqual(cambios, [
            {'campo': 'Ubicación', 'antes': 'Sede Base — TI', 'despues': 'Sede Norte'},
            {'campo': 'Condición', 'antes': 'Bueno', 'despues': 'Regular'},
            {'campo': 'Costo sin IGV', 'antes': 'S/ 100.00', 'despues': 'S/ 1,500.50'}])

    def test_guardar_sin_cambios_no_ensucia_el_historial(self):
        bid = self.crear(costo='100', fecha_compra='2025-01-15', serie='A1')
        self.assertIn('No había cambios', self.editar(bid, costo='100.00', fecha_compra='2025-01-15', serie='a1'))
        self.assertEqual(len(self.historial(bid)), 1)

    def test_codigo_y_categoria_no_cambian(self):
        bid = self.crear()
        self.editar(bid, nombre='Mesa', categoria_id=self.mob, codigo='X')
        with app.app_context():
            b = db.session.get(PatBien, bid)
            self.assertEqual((b.codigo, b.categoria_id, b.nombre), ('PAT-COM-0001', self.com, 'Mesa'))

    def test_edicion_simultanea(self):
        bid = self.crear()
        version = None
        with app.app_context():
            version = PatEvento.query.filter_by(bien_id=bid).one().id
        self.editar(bid, version=version, nombre='Primera')
        self.assertIn('Otra persona modificó', self.editar(bid, version=version, nombre='Segunda'))
        with app.app_context():
            self.assertEqual(db.session.get(PatBien, bid).nombre, 'Primera')

    def test_edicion_invalida_no_guarda(self):
        bid = self.crear()
        self.assertIn('alert-danger', self.editar(bid, nombre='Otro', costo='-5'))
        self.assertIn('alert-danger', self.editar(bid, nombre='Otro', motivo='x' * 301))
        with app.app_context():
            self.assertEqual(db.session.get(PatBien, bid).nombre, 'Laptop')
        self.assertEqual(len(self.historial(bid)), 1)

    def test_edicion_serie_repetida(self):
        self.crear(serie='S1'); bid = self.crear(serie='S2')
        self.assertIn('ya está registrada', self.editar(bid, serie='s1'))
        self.assertIn('Se guardaron', self.editar(bid, serie='s1', confirmar_serie='S1'))
        # Editar otro dato no vuelve a preguntar por la misma serie
        self.assertIn('Se guardaron', self.editar(bid, serie='S1', condicion='Malo'))

    def test_edicion_conserva_ubicacion_inactiva(self):
        bid = self.crear()
        self.enviar(f'/ubicaciones/{self.sede}/estado')
        self.assertIn('Sede Base', self.cliente('logistica').get(f'/patrimonio/bienes/{bid}/editar').get_data(as_text=True))
        self.assertIn('Se guardaron', self.editar(bid, condicion='Malo'))

    def test_dado_de_baja_no_se_edita(self):
        bid = self.crear()
        with app.app_context():
            db.session.get(PatBien, bid).situacion = 'baja'
            db.session.commit()
        self.assertEqual(self.cliente('logistica').get(f'/patrimonio/bienes/{bid}/editar').status_code, 403)
        self.assertNotIn(f'/bienes/{bid}/editar', self.cliente('logistica').get(f'/patrimonio/bienes/{bid}').get_data(as_text=True))

    def test_historial_inalterable(self):
        bid = self.crear()
        with app.app_context():
            e = PatEvento.query.filter_by(bien_id=bid).one()
            e.detalle = 'alterado'
            with self.assertRaises(RuntimeError):
                db.session.commit()
            db.session.rollback()
            db.session.delete(PatEvento.query.filter_by(bien_id=bid).one())
            with self.assertRaises(RuntimeError):
                db.session.commit()
            db.session.rollback()

    def test_bienes_anteriores_reciben_su_alta(self):
        bid = self.crear()
        with app.app_context():
            PatEvento.query.delete(); db.session.commit()
            migrar_eventos_de_alta(); migrar_eventos_de_alta()
            b = db.session.get(PatBien, bid)
            self.assertEqual([(e.tipo, e.fecha, e.usuario_nombre) for e in b.eventos], [('alta', b.fecha_creacion, 'logistica')])

    # ---------- Archivos, compra y registro múltiple ----------

    def test_foto_y_comprobante(self):
        bid = self.crear(foto=(imagen(), 'f.jpg'), comprobante=(io.BytesIO(b'%PDF-1.4 x'), 'f.pdf'),
                         proveedor='ACME SAC', comprobante_numero='F001-123')
        with app.app_context():
            b = db.session.get(PatBien, bid)
            self.assertEqual((b.proveedor, b.comprobante_numero, b.comprobante.es_pdf), ('ACME SAC', 'F001-123', True))
            foto, pdf = b.foto_id, b.comprobante_id
        c = self.cliente('logistica')
        with c.get(f'/patrimonio/documentos/{foto}') as r:
            self.assertEqual((r.status_code, r.mimetype), (200, 'image/jpeg'))
        with c.get(f'/patrimonio/documentos/{pdf}') as r:
            self.assertEqual((r.status_code, r.mimetype), (200, 'application/pdf'))
        self.assertEqual(self.cliente('residente').get(f'/patrimonio/documentos/{foto}').status_code, 403)
        self.assertEqual(app.test_client().get(f'/patrimonio/documentos/{foto}').status_code, 302)
        self.assertEqual([e[0] for e in self.historial(bid)], ['alta', 'foto', 'compra'])
        ficha = c.get(f'/patrimonio/bienes/{bid}').get_data(as_text=True)
        self.assertIn('Ver comprobante', ficha)
        self.assertIn('Foto de Laptop', ficha)

    def test_archivos_invalidos_no_dejan_rastro(self):
        falso = (io.BytesIO(b'<script>'), 'f.jpg')
        self.assertIn('Foto: ', self.bien(foto=falso))
        self.assertIn('Formato de archivo no permitido', self.bien(foto=(io.BytesIO(b'%PDF'), 'f.pdf')))
        # Una foto válida se descarta si el comprobante es inválido
        html = self.bien(foto=(imagen(), 'f.jpg'), comprobante=(io.BytesIO(b'x'), 'virus.exe'))
        self.assertIn('Comprobante: ', html)
        self.assertIn('Vuelve a elegir', html)
        # Con otro error del formulario no se guarda nada en el disco
        self.bien(nombre=' ', foto=(imagen(), 'f.jpg'))
        self.assertEqual((self.codigos(), en_disco()), ([], []))

    def test_reemplazar_foto_conserva_la_anterior(self):
        bid = self.crear(foto=(imagen(), 'a.jpg'))
        with app.app_context():
            primera = db.session.get(PatBien, bid).foto_id
        self.assertIn('Se guardaron', self.editar(bid, foto=(imagen('PNG'), 'b.png'), motivo='Mejor foto'))
        with app.app_context():
            self.assertNotEqual(db.session.get(PatBien, bid).foto_id, primera)
        self.assertEqual([e[:2] for e in self.historial(bid)], [('alta', None), ('foto', None), ('foto', 'Mejor foto')])
        with self.cliente('logistica').get(f'/patrimonio/documentos/{primera}') as r:
            self.assertEqual(r.status_code, 200)
        self.assertEqual(len(en_disco()), 2)

    def test_registro_multiple(self):
        html = self.bien(nombre='Silla', categoria_id=self.mob, cantidad=3, codigo_anterior='X', costo='100',
                         comprobante=(imagen(), 'f.jpg'))
        self.assertIn('del PAT-MOB-0001 al PAT-MOB-0003', html)
        with app.app_context():
            bienes = PatBien.query.all()
            self.assertEqual(len({b.comprobante_id for b in bienes}), 1)
            self.assertEqual([b.codigo_anterior for b in bienes], [None] * 3)
            self.assertEqual([len(b.eventos) for b in bienes], [2, 2, 2])
        self.assertEqual(len(en_disco()), 1)

    def test_registro_multiple_con_series(self):
        self.bien(cantidad=3, series='a1\r\n\r\n A2 \r\na3')
        with app.app_context():
            self.assertEqual([b.serie for b in PatBien.query.order_by(PatBien.id)], ['A1', 'A2', 'A3'])
        self.assertIn('Escribiste 1 series para 2', self.bien(cantidad=2, series='b1'))
        self.assertIn('Hay series repetidas en la lista: B1', self.bien(cantidad=2, series='b1\nB1'))
        self.assertIn('ya está registrada', self.bien(cantidad=2, series='a1\nb1'))
        self.assertEqual(len(self.codigos()), 3)
        self.bien(cantidad=2, series='a1\nb1', confirmar_serie='A1|B1')
        self.assertEqual(len(self.codigos()), 5)

    def test_cantidad_invalida(self):
        for n in ('0', '-2', '101'):
            self.assertIn('La cantidad debe estar', self.bien(cantidad=n))
        self.assertEqual(self.codigos(), [])

    def test_compresion_incluye_patrimonio(self):
        bid = self.crear(foto=(imagen('PNG', 1200), 'a.png'), comprobante=(io.BytesIO(b'%PDF-1.4'), 'b.pdf'))
        with app.app_context():
            self.assertEqual(estado_almacenamiento()['pendientes'], 1)
            self.assertEqual(comprimir_comprobantes(2)['comprimidos'], 0)  # es de hoy
            r = comprimir_comprobantes(0)
            self.assertEqual((r['comprimidos'], r['errores'], r['faltantes']), (1, 0, 0))
            foto = db.session.get(PatBien, bid).foto
            self.assertTrue(foto.comprimido and foto.archivo.endswith('.jpg'))
            self.assertEqual(estado_almacenamiento()['pendientes'], 0)
            self.assertEqual(len(en_disco()), 2)
            fid = foto.id
        with self.cliente('logistica').get(f'/patrimonio/documentos/{fid}') as r:
            self.assertEqual((r.status_code, r.mimetype), (200, 'image/jpeg'))

    # ---------- Escaneo ----------

    def buscar(self, codigo):
        r = self.cliente('logistica').get('/patrimonio/buscar', query_string={'codigo': codigo})
        return r.headers.get('Location', ''), r.get_data(as_text=True)

    def test_buscar_por_codigo_serie_o_codigo_anterior(self):
        a = self.crear(serie='SN-1', codigo_anterior='ti-045')
        self.assertEqual(self.buscar('PAT-COM-0001')[0], f'/patrimonio/bienes/{a}')
        self.assertEqual(self.buscar('  pat-com-0001\n')[0], f'/patrimonio/bienes/{a}')
        self.assertEqual(self.buscar('sn-1')[0], f'/patrimonio/bienes/{a}')
        self.assertEqual(self.buscar('TI-045')[0], f'/patrimonio/bienes/{a}')
        # El QR de la etiqueta trae la dirección completa
        self.assertEqual(self.buscar('https://inventario.local/patrimonio/b/PAT-COM-0001')[0], f'/patrimonio/bienes/{a}')
        r = self.cliente('logistica').get('/patrimonio/b/PAT-COM-0001')
        self.assertIn('/patrimonio/buscar?codigo=PAT-COM-0001', r.headers['Location'])

    def test_buscar_sin_resultados_o_varios(self):
        _, html = self.buscar('<b>NADA</b>')
        self.assertIn('No hay ningún bien con «&lt;B&gt;NADA&lt;/B&gt;»', html)
        self.assertIn('serie=%3CB%3ENADA%3C/B%3E', html)
        self.bien(cantidad=2, series='X1\nX2'); self.bien(serie='X1', confirmar_serie='X1')
        _, html = self.buscar('x1')
        self.assertIn('Hay 2 bienes con «X1»', html)
        self.assertEqual(self.buscar('')[0], '/patrimonio/escanear')

    def test_escanear_solo_patrimonio(self):
        self.assertIn('Abrir cámara', self.cliente('logistica').get('/patrimonio/escanear').get_data(as_text=True))
        self.assertEqual(self.cliente('residente').get('/patrimonio/buscar?codigo=X').status_code, 403)
        r = app.test_client().get('/patrimonio/b/pat-com-0001')
        self.assertEqual(r.status_code, 404)  # sin cuenta: ficha breve, aquí de una etiqueta sin bien
        self.assertIn('todavía no tiene un bien registrado', r.get_data(as_text=True))
        self.assertIn('/login', app.test_client().get('/patrimonio/buscar?codigo=PAT-COM-0001').headers['Location'])

    def test_nuevo_con_serie_escaneada(self):
        html = self.cliente('logistica').get('/patrimonio/bienes/nuevo?serie=ABC').get_data(as_text=True)
        self.assertIn('name="serie" id="serie" class="form-control" maxlength="80" placeholder="Déjalo vacío si no tiene" value="ABC"', html)

    # ---------- Etiquetas ----------

    def pdf(self, ruta, **datos):
        r = self.cliente('logistica').post(f'/patrimonio/etiquetas/{ruta}', data={'_csrf': 't', **datos})
        return r

    def test_pdf_de_bienes_marca_impresas(self):
        a = self.crear(); self.crear(); self.crear(categoria_id=self.mob)
        r = self.pdf('bienes', pendientes='1', categoria=self.com, formato='a4_24')
        self.assertEqual((r.status_code, r.mimetype), (200, 'application/pdf'))
        self.assertIn('Etiquetas PAT-COM-0001 a PAT-COM-0002.pdf', r.headers['Content-Disposition'])
        self.assertTrue(r.data.startswith(b'%PDF'))
        # Ya impresas: con «solo pendientes» queda solo la de mobiliario
        r = self.pdf('bienes', pendientes='1')
        self.assertIn('PAT-MOB-0001.pdf', r.headers['Content-Disposition'])
        r = self.pdf('bienes', pendientes='1')
        self.assertEqual(r.status_code, 302)
        self.assertIn('Etiqueta impresa', self.cliente('logistica').get(f'/patrimonio/bienes/{a}').get_data(as_text=True))

    def test_pdf_paginas_y_formatos(self):
        for _ in range(3):
            self.crear()
        for formato, inicio, paginas in (('a4_24', 1, 1), ('a4_24', 23, 2), ('rollo_50x25', 5, 3), ('raro', 99, 2)):
            r = self.pdf('bienes', formato=formato, inicio=inicio)
            self.assertEqual(r.data.count(b'/Type /Page\n') or r.data.count(b'/Type /Page '), paginas, formato)
        self.assertIn('/etiquetas?bien=', self.cliente('logistica').get('/patrimonio/bienes/1').get_data(as_text=True))
        r = self.pdf('bienes', bien_id=self.crear(), formato='rollo_50x25')
        self.assertIn('PAT-COM-0004.pdf', r.headers['Content-Disposition'])

    def test_qr_lleva_la_direccion_configurada(self):
        from routes import etiquetas_pdf
        textos = []
        original = etiquetas_pdf._qr
        etiquetas_pdf._qr = lambda c, texto, *a: textos.append(texto)
        try:
            self.crear()
            self.pdf('bienes')
            app.config['PATRIMONIO_URL_BASE'] = 'https://inventario.ejemplo.pe'
            self.pdf('bienes')
            html = self.cliente('logistica').get('/patrimonio/etiquetas').get_data(as_text=True)
        finally:
            etiquetas_pdf._qr = original
            app.config['PATRIMONIO_URL_BASE'] = ''
        self.assertEqual(textos, ['http://localhost/patrimonio/b/PAT-COM-0001',
                                  'https://inventario.ejemplo.pe/patrimonio/b/PAT-COM-0001'])
        self.assertNotIn('alert-warning', html)
        self.assertIn('alert-warning', self.cliente('logistica').get('/patrimonio/etiquetas').get_data(as_text=True))

    def test_etiquetas_en_blanco(self):
        self.crear()
        r = self.pdf('blanco', categoria=self.com, cantidad=3)
        self.assertIn('PAT-COM-0002 a PAT-COM-0004', r.headers['Content-Disposition'])
        # El correlativo sigue después de las reservadas
        self.crear()
        self.assertIn('PAT-COM-0005', self.codigos())
        # Escanear una etiqueta en blanco abre el registro con ese código
        self.assertIn('/bienes/nuevo?etiqueta=PAT-COM-0003', self.buscar('https://x/patrimonio/b/PAT-COM-0003')[0])
        html = self.cliente('logistica').get('/patrimonio/bienes/nuevo?etiqueta=PAT-COM-0003').get_data(as_text=True)
        self.assertIn('Etiqueta en blanco <strong>PAT-COM-0003', html)
        self.assertNotIn('name="cantidad"', html)
        html = self.bien(etiqueta='PAT-COM-0003', categoria_id=self.mob, cantidad=5, accion='otro')
        self.assertIn('con el código PAT-COM-0003', html)
        with app.app_context():
            b = PatBien.query.filter_by(codigo='PAT-COM-0003').one()
            self.assertEqual((b.categoria_id, b.etiqueta_impresa is not None), (self.com, True))
            self.assertEqual(PatEtiqueta.query.filter_by(codigo='PAT-COM-0003').one().bien_id, b.id)
        self.assertEqual(len(self.codigos()), 3)
        # Ya usada: escanearla abre el bien, y no se puede volver a usar
        self.assertIn('/patrimonio/bienes/', self.buscar('PAT-COM-0003')[0])
        self.assertIn('ya se usó', self.bien(etiqueta='PAT-COM-0003', nombre='Otro'))
        self.assertEqual(len(self.codigos()), 3)

    def test_reimprimir_y_limites(self):
        self.pdf('blanco', categoria=self.com, cantidad=2)
        html = self.cliente('logistica').get('/patrimonio/etiquetas').get_data(as_text=True)
        self.assertIn('2 sin usar', html)
        r = self.pdf('blanco', categoria=self.com, reimprimir='1')
        self.assertIn('PAT-COM-0001 a PAT-COM-0002', r.headers['Content-Disposition'])
        with app.app_context():
            self.assertEqual(db.session.get(PatCategoria, self.com).ultimo_numero, 2)
        for cantidad in (0, 201):
            self.assertEqual(self.pdf('blanco', categoria=self.com, cantidad=cantidad).status_code, 302)
        self.assertEqual(self.pdf('blanco', categoria=self.mob, reimprimir='1').status_code, 302)
        self.assertEqual(self.cliente('residente').get('/patrimonio/etiquetas').status_code, 403)

    # ---------- Importar desde Excel ----------

    def excel(self, filas, antes=()):
        from openpyxl import Workbook
        libro = Workbook()
        hoja = libro.active
        for fila in [*antes, *filas]:
            hoja.append(fila)
        b = io.BytesIO()
        libro.save(b)
        b.seek(0)
        return b

    def subir(self, c, archivo, nombre='lista.xlsx'):
        r = c.post('/patrimonio/importar', data={'_csrf': 't', 'archivo': (archivo, nombre)},
                   content_type='multipart/form-data', follow_redirects=True)
        html = r.get_data(as_text=True)
        token = re.search(r'name="archivo" value="([0-9a-f]{32}\.xlsx)"', html)
        return html, token.group(1) if token else None

    def confirmar(self, c, token, total, **extra):
        r = c.post('/patrimonio/importar/confirmar', data={'_csrf': 't', 'archivo': token, 'total': total, **extra},
                   follow_redirects=True)
        return r.get_data(as_text=True)

    LISTA = [
        ['Descripción', 'Tipo', 'Lugar', 'Área', 'Marca', 'S/N', 'Estado', 'Fecha', 'Precio', 'Cant.', 'Columna rara'],  # noqa: E501
        ['Laptop', 'equipos de computo', 'Sede Base', 'TI', 'Lenovo', 12345, 'operativo', '15/03/2024', 'S/ 1,250.50', None, 'x'],
        ['Silla', 'MOB', 'sede base - ti', None, None, None, None, date(2023, 1, 2), 80, 3, None],
        [None, None, None, None, None, None, None, None, None, None, None],
        ['Mesa', 'Cocina', 'Sede Base', 'TI', None, None, 'Bueno', None, None, None, None],
        ['Monitor', 'COM', 'Almacén', None, None, None, 'Excelente', '31/02/2024', 'mil', None, None],
        ['Laptop vieja', 'COM', 'Sede Base', 'TI', None, 'A1', 'Malo', None, None, None, None],
        ['Laptop otra', 'COM', 'Sede Base', 'TI', None, 'a1', 'B', None, None, None, None],
    ]

    def test_importar_revision_y_confirmacion(self):
        self.crear(serie='A1')
        c = self.cliente('logistica')
        html, token = self.subir(c, self.excel(self.LISTA, antes=[['INVENTARIO 2025'], []]))
        for texto in ('Nombre ← «Descripción»', 'No se usan: Columna rara', 'La categoría «Cocina» no existe',
                      'La ubicación «Almacén» no existe', 'La condición «Excelente» no se reconoce',
                      'La fecha «31/02/2024» no se reconoce', 'El costo «mil» no es un número',
                      'La serie A1 ya está registrada', 'Sin condición: se registra como Bueno'):
            self.assertIn(texto, html)
        self.assertEqual(len(self.codigos()), 1)  # la revisión no guarda nada
        self.assertEqual(len(en_disco(IMPORTACIONES)), 1)
        html = self.confirmar(c, token, 4)
        self.assertIn('Se importaron 4 bienes. Se omitieron 4 filas.', html)
        with app.app_context():
            laptop = PatBien.query.filter_by(serie='12345').one()
            self.assertEqual((laptop.codigo, laptop.serie, laptop.costo, laptop.fecha_compra, laptop.condicion,
                              laptop.ubicacion_id), ('PAT-COM-0002', '12345', Decimal('1250.50'), date(2024, 3, 15),
                                                     'Bueno', self.sede))
            self.assertEqual(PatBien.query.filter_by(nombre='Silla').count(), 3)
            self.assertEqual(laptop.eventos[0].detalle, 'Importado de Excel: lista.xlsx, fila 4')
        self.assertEqual(en_disco(IMPORTACIONES), [])  # se borra el archivo pendiente
        self.assertIn('ya no está disponible', self.confirmar(c, token, 4))

    def test_importar_repetidas_si_se_pide(self):
        self.crear(serie='A1')
        c = self.cliente('logistica')
        _, token = self.subir(c, self.excel([self.LISTA[0], self.LISTA[6], self.LISTA[7]]))
        self.assertIn('Se importaron 2 bienes', self.confirmar(c, token, 2, incluir_repetidas='1'))

    def test_importar_detecta_cambios_desde_la_revision(self):
        c = self.cliente('logistica')
        _, token = self.subir(c, self.excel([self.LISTA[0], self.LISTA[6]]))
        self.crear(serie='A1')  # alguien la registra mientras tanto
        self.assertIn('Algo cambió desde la revisión', self.confirmar(c, token, 1))
        self.assertEqual(len(self.codigos()), 1)

    def test_importar_cancelar_y_otra_sesion(self):
        c = self.cliente('logistica')
        _, token = self.subir(c, self.excel([self.LISTA[0], self.LISTA[1]]))
        # Otra persona no puede confirmar la revisión ajena
        self.assertIn('ya no está disponible', self.confirmar(self.cliente('administrador'), token, 1))
        r = c.post('/patrimonio/importar/cancelar', data={'_csrf': 't'}, follow_redirects=True)
        self.assertIn('No se guardó nada', r.get_data(as_text=True))
        self.assertEqual((self.codigos(), en_disco(IMPORTACIONES)), ([], []))

    def test_importar_archivos_invalidos(self):
        c = self.cliente('logistica')
        self.assertIn('debe ser un Excel .xlsx', self.subir(c, io.BytesIO(b'a;b'), 'lista.csv')[0])
        self.assertIn('debe ser un Excel .xlsx', self.subir(c, io.BytesIO(b'PK falso'), 'x.xls')[0])
        self.assertIn('No se pudo leer el archivo', self.subir(c, io.BytesIO(b'PK falso'))[0])
        self.assertIn('No encontré la fila de títulos', self.subir(c, self.excel([['a', 'b'], [1, 2]]))[0])
        self.assertIn('Falta la columna Ubicación', self.subir(c, self.excel([['Nombre', 'Categoría'], ['x', 'COM']]))[0])
        self.assertIn('no tiene filas con datos', self.subir(c, self.excel([['Nombre', 'Categoría', 'Ubicación']]))[0])
        self.assertEqual(en_disco(IMPORTACIONES), [])

    def test_plantilla(self):
        from openpyxl import load_workbook
        r = self.cliente('logistica').get('/patrimonio/importar/plantilla')
        libro = load_workbook(io.BytesIO(r.data))
        self.assertEqual(libro.sheetnames, ['Bienes', 'Listas', 'Instrucciones'])
        self.assertEqual(libro['Bienes']['A1'].value, 'Nombre')
        self.assertIn('Sede Base — TI', [c.value for c in libro['Listas']['B']])
        # La plantilla llena se importa sin cambios
        libro['Bienes'].append(['Proyector', 'Equipos de Cómputo', 'Sede Base — TI'])
        b = io.BytesIO()
        libro.save(b)
        b.seek(0)
        c = self.cliente('logistica')
        _, token = self.subir(c, b)
        self.assertIn('Se importaron 1 bienes', self.confirmar(c, token, 1))

    def test_titulos_dudosos(self):
        # «Item» con números de fila no reemplaza a «Descripción»; «Nombre» gana a «Bien»
        c = self.cliente('logistica')
        html, _ = self.subir(c, self.excel([['Item', 'Bien', 'Nombre', 'Tipo', 'Lugar', 'Área'],
                                            [1, 'mesa', 'Laptop', 'COM', 'Sede Base', 'TI']]))
        self.assertIn('Nombre</span>', html.replace('Nombre </span>', 'Nombre</span>'))
        self.assertIn('No se usan: Item, Bien', html)
        self.assertIn('<td class="fw-semibold text-break">Laptop</td>', html)

    def test_costos_con_separadores(self):
        from routes.importar_excel import _costo
        for texto, valor in (('1.250,50', '1250.50'), ('1,250', '1250'), ('1250,5', '1250.5'),
                             ('S/. 2 500.00', '2500.00')):
            self.assertEqual(_costo(texto), Decimal(valor), texto)


def equipo_ocs(nombre, serie, memoria=8192, dias=1, tipo='Notebook'):
    """Ficha como la devuelve /ocsapi/v1/computer/<id> (claves en mayúsculas, como OCS 2.x)."""
    fecha = (datetime.now() - timedelta(days=dias)).strftime('%Y-%m-%d %H:%M:%S')
    return {'hardware': {'NAME': nombre, 'OSNAME': 'Microsoft Windows 11 Pro', 'OSVERSION': '10.0.26100',
                         'PROCESSORT': 'Intel Core i5-1235U', 'MEMORY': memoria, 'IPADDR': '192.168.1.20',
                         'USERID': 'jperez', 'LASTDATE': fecha},
            'bios': {'SSN': serie, 'SMANUFACTURER': 'LENOVO', 'SMODEL': 'ThinkPad E14', 'TYPE': tipo},
            'storages': [{'TYPE': 'Fixed hard disk media', 'DISKSIZE': 512000}],
            'networks': [{'MACADDR': 'aa:bb:cc:dd:ee:ff'}],
            'monitors': [{'MANUFACTURER': 'Dell', 'CAPTION': 'P2422H', 'SERIAL': 'CN0ABC'}]}


def con_perifericos(equipo, monitor_serie='CN0MON1'):
    """Agrega lo que suele reportar Windows: pantalla propia de laptop, varios mouse repetidos e impresoras virtuales."""
    return dict(equipo, monitors=[
        {'MANUFACTURER': 'AU Optronics', 'CAPTION': 'Generic PnP Monitor', 'SERIAL': '0'},
        {'MANUFACTURER': 'Samsung Electric Company', 'CAPTION': 'S24F350', 'SERIAL': monitor_serie},
        {'MANUFACTURER': '(Standard monitor types)', 'CAPTION': 'Generic PnP Monitor', 'SERIAL': ''},
    ], inputs=[
        {'TYPE': 'Keyboard', 'CAPTION': 'Standard PS/2 Keyboard', 'INTERFACE': 'PS/2'},
        {'TYPE': 'Keyboard', 'CAPTION': 'Dispositivo de teclado HID', 'INTERFACE': 'USB'},
        {'TYPE': 'Pointing', 'CAPTION': 'HID-compliant mouse', 'INTERFACE': 'USB'},
        {'TYPE': 'Pointing', 'CAPTION': 'Logitech M90', 'INTERFACE': 'USB'},
        {'TYPE': 'Pointing', 'CAPTION': 'Synaptics TouchPad', 'INTERFACE': 'PS/2'},
    ], printers=[
        {'NAME': 'Microsoft Print to PDF', 'DRIVER': 'Microsoft Print To PDF', 'PORT': 'PORTPROMPT:'},
        {'NAME': 'EPSON L3150', 'DRIVER': 'EPSON L3150 Series', 'PORT': 'USB001'},
        {'NAME': 'HP Oficina', 'DRIVER': 'HP LaserJet M404', 'PORT': '192.168.1.50'},
    ])


class OcsTest(PatrimonioTest):
    """Bandeja de OCS con un OCS simulado: no se conecta a ningún servidor."""

    def setUp(self):
        super().setUp()
        self.equipos = {'1': equipo_ocs('PC-CONTA-01', 'PF3ABC12'), '2': equipo_ocs('PC-LOG-02', 'PF9XYZ99'),
                        '3': equipo_ocs('ARMADA-01', 'To be filled by O.E.M.', tipo='Desktop')}
        self.caido = False
        self.redes = {}
        app.config['OCS_API_URL'] = 'http://ocs-simulado/ocsapi/v1'
        parche = mock.patch.object(ocs, '_pedir', side_effect=self.responder)
        parche.start()
        self.addCleanup(parche.stop)
        self.addCleanup(app.config.update, OCS_API_URL='')

    def responder(self, ruta):
        if self.caido:
            raise ocs.ErrorOCS('No se pudo conectar con OCS. Revisa que esté encendido y en la misma red.')
        if ruta == '/computers/listID':
            return [{'ID': i} for i in self.equipos]
        if ruta == '/ipdiscover':
            return [{'NETID': r} for r in self.redes]
        if ruta.startswith('/ipdiscover/network/'):
            return self.redes[ruta.rsplit('/', 1)[1]]
        return {ruta.rsplit('/', 1)[1]: self.equipos[ruta.rsplit('/', 1)[1]]}

    def sincronizar(self):
        return self.enviar('/ocs/sincronizar')[1]

    def detectado(self, nombre):
        with app.app_context():
            return PatDetectado.query.filter_by(nombre=nombre).one()

    def test_sin_configurar(self):
        app.config['OCS_API_URL'] = ''
        self.assertIn('OCS todavía no está conectado', self.cliente('administrador').get('/patrimonio/ocs').get_data(as_text=True))
        self.assertIn('no está configurado', self.sincronizar())

    def test_bandeja_y_datos_leidos(self):
        html = self.sincronizar()
        self.assertIn('Se leyeron 3 de 3 equipos de OCS: 3 nuevos', html)
        self.assertIn('PC-CONTA-01', html)
        self.assertIn('sin serie válida', html)  # serie genérica de placa
        d = self.detectado('PC-CONTA-01')
        self.assertEqual((d.serie, d.fabricante, d.modelo), ('PF3ABC12', 'LENOVO', 'ThinkPad E14'))
        self.assertEqual((d.datos['ram_mb'], d.datos['disco_gb'], d.datos['macs']), (8192, 500, ['AA:BB:CC:DD:EE:FF']))
        self.assertEqual(self.detectado('ARMADA-01').serie, '')
        # Una segunda lectura no duplica
        self.assertIn('0 nuevos', self.sincronizar())
        with app.app_context():
            self.assertEqual(PatDetectado.query.filter_by(origen='ocs').count(), 3)
            self.assertEqual(PatBien.query.count(), 0)  # nada se registra solo

    def test_ocs_caido(self):
        self.caido = True
        self.assertIn('No se pudo conectar con OCS', self.sincronizar())
        self.assertIn('No se pudo conectar con OCS', self.cliente('administrador').get('/patrimonio/ocs').get_data(as_text=True))

    def test_registrar_desde_la_bandeja(self):
        self.sincronizar()
        d = self.detectado('PC-CONTA-01')
        html = self.cliente('administrador').get(f'/patrimonio/bienes/nuevo?detectado={d.id}').get_data(as_text=True)
        self.assertIn('Datos tomados de OCS', html)
        self.assertIn('value="PF3ABC12"', html)
        self.assertIn('Intel Core i5-1235U', html)
        self.bien(detectado=d.id, serie='PF3ABC12', marca='LENOVO')
        with app.app_context():
            b = PatBien.query.one()
            self.assertEqual((b.detectado.nombre, b.serie), ('PC-CONTA-01', 'PF3ABC12'))
            self.assertIn('ocs', [e.tipo for e in b.eventos])
            bid = b.id
        html = self.cliente('administrador').get(f'/patrimonio/bienes/{bid}').get_data(as_text=True)
        self.assertIn('Datos técnicos (OCS)', html)
        self.assertIn('8 GB', html)
        # Ya no está por registrar, y no se puede registrar dos veces
        self.assertIn('ya se registró', self.bien(detectado=d.id))
        with app.app_context():
            self.assertEqual(PatBien.query.count(), 1)

    def test_vincular_por_serie_automatico(self):
        bid = self.crear(serie='PF9XYZ99')
        self.assertIn('1 vinculados por serie', self.sincronizar())
        self.assertEqual(self.detectado('PC-LOG-02').bien_id, bid)
        with app.app_context():
            evento = PatEvento.query.filter_by(bien_id=bid, tipo='ocs').one()
            self.assertEqual(evento.usuario_nombre, 'Sistema (OCS)')

    def test_serie_repetida_no_se_vincula_sola(self):
        # Dos bienes con la misma serie (posible al importar un Excel marcando «incluir repetidas»)
        self.crear(serie='PF9XYZ99')
        self.crear(serie='OTRA')
        with app.app_context():
            PatBien.query.filter_by(serie='OTRA').update({'serie': 'PF9XYZ99'})
            db.session.commit()
        self.sincronizar()
        self.assertIsNone(self.detectado('PC-LOG-02').bien_id)

    def test_vincular_desvincular_y_descartar(self):
        bid = self.crear(nombre='Laptop sin serie')
        with app.app_context():
            codigo = db.session.get(PatBien, bid).codigo
        self.sincronizar()
        armada, otra = self.detectado('ARMADA-01'), self.detectado('PC-CONTA-01')
        self.assertIn('No hay ningún bien', self.enviar(f'/ocs/{armada.id}/vincular', codigo='PAT-XXX-9999')[1])
        self.assertIn(f'quedó vinculado con {codigo}', self.enviar(f'/ocs/{armada.id}/vincular', codigo=codigo.lower())[1])
        # El bien ya tiene equipo: no se vincula otro
        self.assertIn('ya está vinculado con el equipo', self.enviar(f'/ocs/{otra.id}/vincular', codigo=codigo)[1])
        html = self.enviar(f'/ocs/{armada.id}/desvincular')[1]
        self.assertIn('volvió a «Por registrar»', html)
        self.assertIsNone(self.detectado('ARMADA-01').bien_id)
        self.assertIn('se descartó', self.enviar(f'/ocs/{otra.id}/descartar')[1])
        self.assertTrue(self.detectado('PC-CONTA-01').descartado)
        self.assertIn('ya se registró, se descartó', self.bien(detectado=otra.id))
        self.assertIn('volvió a «Por registrar»', self.enviar(f'/ocs/{otra.id}/descartar')[1])
        self.assertEqual([e[0] for e in self.historial(bid) if e[0].startswith('ocs')], ['ocs', 'ocs_desvinculo'])

    def test_cambio_de_hardware_y_sin_reporte(self):
        bid = self.crear(serie='PF3ABC12')
        self.sincronizar()
        self.equipos['1'] = equipo_ocs('PC-CONTA-01', 'PF3ABC12', memoria=4096, dias=45)
        self.assertIn('1 con cambios de hardware', self.sincronizar())
        with app.app_context():
            evento = PatEvento.query.filter_by(bien_id=bid, tipo='hardware').one()
            self.assertEqual(evento.cambios, [{'campo': 'Memoria', 'antes': '8 GB', 'despues': '4 GB'}])
        html = self.cliente('administrador').get('/patrimonio/ocs').get_data(as_text=True)
        self.assertIn('no reporta a OCS desde', html)
        self.assertIn('Memoria 8 GB → 4 GB', html)
        self.assertIn('No reporta a OCS desde', self.cliente('administrador').get(f'/patrimonio/bienes/{bid}').get_data(as_text=True))
        # Una lectura sin cambios no repite el aviso
        self.sincronizar()
        with app.app_context():
            self.assertEqual(PatEvento.query.filter_by(bien_id=bid, tipo='hardware').count(), 1)

    def test_limite_de_tiempo_sigue_despues(self):
        with app.app_context(), mock.patch.object(ocs.time, 'monotonic', side_effect=[0, 0, 0, 999, 999, 999]):
            r = ocs.sincronizar(origen='manual', limite_segundos=20)
        self.assertEqual((r['leidos'], r['faltan']), (2, 1))
        self.sincronizar()  # la siguiente empieza por el que faltaba
        with app.app_context():
            self.assertEqual(PatDetectado.query.filter_by(origen='ocs').count(), 3)

    def test_respuestas_raras(self):
        self.equipos['2'] = {'otra': 'cosa'}
        self.assertIn('1 no se pudieron leer', self.sincronizar())
        self.assertEqual(ocs.serie_valida('0000'), False)
        self.assertEqual(ocs.serie_valida('System Serial Number'), False)
        self.assertTrue(ocs.serie_valida('PF3ABC12'))

    def test_solo_roles_de_patrimonio(self):
        for rol in ROLES_USUARIO:
            esperado = 200 if rol in ('superadmin', 'administrador') else (302, 403)
            codigo = self.cliente(rol).get('/patrimonio/ocs').status_code
            self.assertIn(codigo, esperado if isinstance(esperado, tuple) else (esperado,), rol)


class PerifericosTest(OcsTest):
    """Monitores, teclado, mouse e impresoras USB que OCS ve conectados a cada computadora."""

    def setUp(self):
        super().setUp()
        self.equipos['1'] = con_perifericos(self.equipos['1'])

    def lista(self, **filtros):
        return self.cliente('administrador').get('/patrimonio/ocs/perifericos', query_string=filtros).get_data(as_text=True)

    def perifericos(self):
        with app.app_context():
            return {(d.tipo, d.nombre): d.id for d in PatDetectado.query.filter_by(origen='periferico')}

    def test_lee_solo_lo_que_es_un_bien(self):
        self.assertIn('Periféricos nuevos: 6', self.sincronizar())
        self.assertEqual(set(self.perifericos()), {('Monitor', 'Dell P2422H'),  # el de las otras dos, con la misma serie
            ('Monitor', 'Samsung Electric Company S24F350'), ('Monitor', 'Monitor'), ('Teclado', 'Teclado'),
            ('Mouse', 'Logitech M90'), ('Impresora', 'EPSON L3150 Series')})
        html = self.lista()
        self.assertIn('Conectado a <strong>PC-CONTA-01</strong>', html)
        self.assertNotIn('Print to PDF', html)
        self.assertNotIn('TouchPad', html)
        self.assertIn('Impresora (1)', html)
        self.assertNotIn('Logitech', self.lista(tipo='Monitor'))
        self.assertIn('Periféricos nuevos: 0', self.sincronizar())  # no se repiten

    def test_registrar_en_la_ubicacion_de_su_computadora(self):
        self.sincronizar()
        pc = self.detectado('PC-CONTA-01').id
        self.enviar('/bienes/nuevo', detectado=pc, nombre='Laptop', categoria_id=self.com, ubicacion_id=self.sede,
                    condicion='Bueno', serie='PF3ABC12')
        monitor = self.perifericos()[('Monitor', 'Samsung Electric Company S24F350')]
        html = self.cliente('administrador').get(f'/patrimonio/bienes/nuevo?detectado={monitor}').get_data(as_text=True)
        self.assertIn(f'<option value="{self.sede}" selected', html)
        self.assertIn('value="CN0MON1"', html)
        self.assertEqual(self.cliente('logistica').get(f'/patrimonio/bienes/nuevo?detectado={monitor}').status_code, 403)

        ids = list(self.perifericos().values())
        datos = {'_csrf': 't', 'accion': 'guardar', 'origen': 'periferico', 'id': ids}
        for i in ids:
            datos.update({f'nombre_{i}': 'Periférico', f'categoria_id_{i}': self.com, f'ubicacion_id_{i}': self.sede,
                          f'condicion_{i}': 'Bueno', f'serie_{i}': 'CN0MON1' if i == monitor else ''})
        r = self.cliente('administrador').post('/patrimonio/ocs/red/registrar', data=datos, follow_redirects=True)
        self.assertIn('Bienes registrados: 6', r.get_data(as_text=True))
        self.assertTrue(r.request.path.endswith('/ocs/perifericos'))
        with app.app_context():
            bien = PatBien.query.filter_by(serie='CN0MON1').one()
            self.assertTrue(any('conectado a «PC-CONTA-01»' in (e.detalle or '') for e in bien.eventos))
        self.assertIn('Conectado a', self.cliente('administrador').get(f'/patrimonio/bienes/{bien.id}').get_data(as_text=True))

    def test_desconectado_y_monitor_que_cambia_de_computadora(self):
        self.sincronizar()
        descartado = self.perifericos()[('Teclado', 'Teclado')]
        self.enviar('/ocs/red/descartar', origen='periferico', id=descartado)
        # El monitor pasa a otra computadora y la primera deja de reportar el resto
        self.equipos['1'] = equipo_ocs('PC-CONTA-01', 'PF3ABC12')
        self.equipos['2'] = con_perifericos(self.equipos['2'])
        self.sincronizar()
        with app.app_context():
            monitor = PatDetectado.query.filter_by(origen='periferico', id_externo='M:CN0MON1').one()
            self.assertEqual(monitor.datos['pc'], 'PC-LOG-02')
            self.assertTrue(db.session.get(PatDetectado, descartado).descartado)  # lo descartado se recuerda
            self.assertEqual(PatDetectado.query.filter(PatDetectado.origen == 'periferico',
                                                       PatDetectado.id_externo.like('%:1%')).count(), 1)

    def test_vincula_por_serie_un_monitor_ya_registrado(self):
        self.enviar('/bienes/nuevo', nombre='Monitor', categoria_id=self.com, ubicacion_id=self.sede,
                    condicion='Bueno', serie='CN0MON1', cantidad='1')
        self.sincronizar()
        with app.app_context():
            self.assertIsNotNone(PatDetectado.query.filter_by(id_externo='M:CN0MON1').one().bien_id)
        self.assertIn('Vinculados <span class="badge text-bg-secondary">1', self.lista())


class RedTest(OcsTest):
    """Etapa 13: dispositivos descubiertos por IpDiscover."""

    def setUp(self):
        super().setUp()
        parche = mock.patch.object(fabricantes, '_lista', return_value={
            '4419B6': 'Hangzhou Hikvision Digital Technology Co.,Ltd.', '3C2AF4': 'Brother Industries, LTD.'})
        parche.start()
        self.addCleanup(parche.stop)
        ahora = datetime.now()

        def fila(ip, mac, nombre='-', dias=0):
            return {'IP': ip, 'MAC': mac, 'NAME': nombre, 'MASK': '255.255.255.0', 'NETID': ip.rsplit('.', 1)[0] + '.0',
                    'DATE': (ahora - timedelta(days=dias)).strftime('%Y-%m-%d %H:%M:%S'), 'TAG': None}
        self.fila = fila
        self.redes = {
            '192.168.1.0': [fila('192.168.1.50', '44:19:b6:00:00:01'), fila('192.168.1.9', '3c:2a:f4:00:00:02', 'BRN3C2AF4000002'),
                            fila('192.168.1.20', 'aa:bb:cc:dd:ee:ff'),  # la MAC de las computadoras con agente
                            fila('192.168.1.77', 'da:a1:19:00:00:03', 'iphone-de-ana'),  # MAC privada
                            fila('192.168.1.78', '00:50:56:00:00:04'), fila('192.168.1.255', 'ff:ff:ff:ff:ff:ff')],
            '192.168.2.0': [fila('192.168.2.5', '44:19:B6:00:00:05', dias=60), fila('192.168.2.6', '00:11:22:00:00:06', '<b>raro</b>')],
            'x/../y': [],
        }

    def red(self, **filtros):
        return self.cliente('administrador').get('/patrimonio/ocs/red', query_string=filtros).get_data(as_text=True)

    def por_mac(self, mac):
        with app.app_context():
            return PatDetectado.query.filter_by(origen='red', id_externo=mac).one()

    def test_filtros_de_la_bandeja(self):
        self.assertIn('En la red: 7 dispositivos, 7 nuevos', self.sincronizar())
        html = self.red()
        for texto in ('44:19:B6:00:00:01', 'Hikvision', 'Cámara IP', 'Impresora', '00:11:22:00:00:06', '&lt;b&gt;raro'):
            self.assertIn(texto, html)
        for oculto in ('AA:BB:CC:DD:EE:FF', 'DA:A1:19:00:00:03', '00:50:56:00:00:04'):
            self.assertNotIn(oculto, html)
        self.assertIn('Con agente:', self.red(mostrar='agente'))
        self.assertIn('iphone-de-ana', self.red(mostrar='privada'))
        self.assertIn('00:50:56:00:00:04', self.red(mostrar='virtual'))
        for filtros, si, no in (({'red': '192.168.2.0'}, '192.168.2.5', '192.168.1.50'), ({'tipo': 'Impresora'}, 'BRN3C', '44:19:B6'),
                                ({'visto': '30'}, '192.168.1.50', '192.168.2.5'), ({'q': '1.50 hikvision'}, '00:00:01', '00:00:05')):
            html = self.red(**filtros).split('id="lote"')[1]
            self.assertIn(si, html)
            self.assertNotIn(no, html)
        self.assertIn('0 nuevos', self.sincronizar().split('En la red')[1])
        self.redes = {}  # si OCS lo olvida, aquí se conserva
        self.sincronizar()
        self.assertIn('44:19:B6:00:00:01', self.red())

    def test_registrar_varios(self):
        self.sincronizar()
        camara, impresora = self.por_mac('44:19:B6:00:00:01'), self.por_mac('3C:2A:F4:00:00:02')
        ids = [camara.id, impresora.id]
        html = self.enviar('/ocs/red/registrar', 'administrador', id=ids, red='192.168.1.0')[1]
        self.assertIn('<span id="cuantos">2</span>', html)
        self.assertIn('value="Hikvision"', html)
        datos = {'id': ids, 'accion': 'guardar'}
        for d, nombre, serie in ((camara, 'Cámara IP', 'ds1'), (impresora, 'Impresora', 'DS1')):
            datos.update({f'nombre_{d.id}': nombre, f'categoria_id_{d.id}': self.com, f'ubicacion_id_{d.id}': self.sede,
                          f'condicion_{d.id}': 'Bueno', f'serie_{d.id}': serie})
        self.assertIn('está dos veces', self.enviar('/ocs/red/registrar', 'administrador', **datos)[1])
        self.assertIn('Elige una ubicación', self.enviar('/ocs/red/registrar', **{**datos, f'ubicacion_id_{camara.id}': ''})[1])
        with app.app_context():
            self.assertEqual(PatBien.query.count(), 0)  # o todos o ninguno
        datos[f'serie_{impresora.id}'] = ''
        self.assertIn('Bienes registrados: 2 (PAT-COM-0001, PAT-COM-0002)', self.enviar('/ocs/red/registrar', 'administrador', **datos)[1])
        with app.app_context():
            b = PatBien.query.filter_by(serie='DS1').one()
            self.assertEqual(b.detectado.id_externo, '44:19:B6:00:00:01')
            self.assertIn('IP 192.168.1.50 · MAC 44:19:B6:00:00:01', b.observaciones)
            bid = b.id
        self.assertIn('Datos de red', self.cliente('administrador').get(f'/patrimonio/bienes/{bid}').get_data(as_text=True))
        self.assertIn('ya se registró', self.enviar('/ocs/red/registrar', **datos)[1])
        self.assertIn('PAT-COM-0001', self.red(vista='vinculados'))
        # Sincronizar otra vez no toca el bien ni lo devuelve a la bandeja
        self.sincronizar()
        self.assertNotIn('44:19:B6:00:00:01', self.red())

    def test_registrar_uno_vincular_y_descartar_varios(self):
        self.sincronizar()
        camara, otra = self.por_mac('44:19:B6:00:00:01'), self.por_mac('44:19:B6:00:00:05')
        html = self.cliente('administrador').get(f'/patrimonio/bienes/nuevo?detectado={camara.id}').get_data(as_text=True)
        self.assertIn('Dispositivo descubierto en la red', html)
        self.assertIn('value="Cámara IP"', html)
        bid = self.crear()
        with app.app_context():
            codigo = db.session.get(PatBien, bid).codigo
        html = self.enviar(f'/ocs/{camara.id}/vincular', codigo=codigo, red='192.168.1.0')[1]
        self.assertIn('Descubiertos en la red', html)
        self.assertIn('quedó vinculado', html)
        self.assertIn('Marca al menos un dispositivo', self.enviar('/ocs/red/descartar')[1])
        # El ya vinculado no se descarta
        self.assertIn('registrarlos: 1.', self.enviar('/ocs/red/descartar', id=[camara.id, otra.id])[1])
        self.assertIn('44:19:B6:00:00:05', self.red(vista='descartados'))
        self.assertIn('«Por registrar»: 1.', self.enviar('/ocs/red/descartar', id=[otra.id], accion='restaurar')[1])

    def test_red_caida_no_afecta_computadoras(self):
        self.redes = {'192.168.1.0': {'error': 'x'}}
        html = self.sincronizar()
        self.assertIn('Se leyeron 3 de 3', html)
        self.assertIn('No se pudo leer la red', html)

    def test_clasificacion(self):
        self.assertEqual(red.normalizar_mac('44-19-b6-00-00-01'), '44:19:B6:00:00:01')
        for mala in ('', None, '00:00:00:00:00:00', '01:00:5E:00:00:01', '44:19'):
            self.assertEqual(red.normalizar_mac(mala), '')
        self.assertTrue(red.es_privada('DA:A1:19:00:00:03'))
        self.assertFalse(red.es_privada('44:19:B6:00:00:01'))
        self.assertEqual(red.clasificar('NPI3A4B5C', 'HP Inc.', '3C:52:82:00:00:01'), ('Impresora', 'HP'))
        self.assertEqual(red.clasificar('', 'HP Inc.', '3C:52:82:00:00:01'), (None, 'HP'))
        self.assertEqual(red.clasificar('DESKTOP-AB12', '', '00:11:22:00:00:06')[0], 'Computadora')


class ExploradorTest(PatrimonioTest):
    """Redes propias, sin OCS. El explorador se simula escribiendo sus archivos."""
    DIR = os.environ['EXPLORADOR_DIR']

    def setUp(self):
        super().setUp()
        os.makedirs(self.DIR, exist_ok=True)
        for nombre in os.listdir(self.DIR):
            os.remove(os.path.join(self.DIR, nombre))
        with app.app_context():
            PatRed.query.delete()
            db.session.commit()
        self.latir()

    def latir(self, **cambios):
        explorador.guardar_json('estado.json', {'latido': time.time(), 'trabajando': False, 'pedido': None,
                                                'directas': ['192.168.1.0/24'], **cambios}, self.DIR)

    def encargo(self):
        return explorador.leer_json('redes.json', self.DIR)

    def terminar(self, *equipos, dias=0, directa=True):
        self.latir(pedido=self.encargo().get('pedido'))
        explorador.guardar_json(f'resultado-{time.time_ns()}.json', {
            'fecha': (datetime.now() - timedelta(days=dias)).strftime('%Y-%m-%d %H:%M:%S'),
            'redes': [{'cidr': '192.168.1.0/24', 'directa': directa, 'equipos': len(equipos), 'sin_mac': 0}],
            'equipos': [{'ip': ip, 'mac': mac, 'nombre': n, 'puertos': p, 'titulo': t, 'red': '192.168.1.0'}
                        for ip, mac, n, p, t in equipos]}, self.DIR)

    def ver(self, **filtros):
        return self.cliente('administrador').get('/patrimonio/ocs/red', query_string=filtros).get_data(as_text=True)

    def agregar(self, cidr, nombre='Oficina', rol='administrador'):
        return self.enviar('/ocs/red/redes', rol, cidr=cidr, nombre=nombre)

    def test_logistica_no_ve_la_seccion_red(self):
        self.agregar('192.168.1.0/24')
        self.terminar(('192.168.1.9', '00:11:22:00:00:01', '', [80], ''))
        self.ver()
        with app.app_context():
            did = PatDetectado.query.one().id
        c = self.cliente('logistica')
        rutas = [r for r in app.url_map.iter_rules() if r.rule.startswith('/patrimonio/ocs')]
        self.assertGreater(len(rutas), 8)
        for r in rutas:
            with self.subTest(ruta=r.rule):
                ruta = re.sub(r'<[^>]+>', str(did), r.rule)
                r = c.post(ruta, data={'_csrf': 't'}) if 'POST' in r.methods else c.get(ruta)
                self.assertEqual(r.status_code, 403)
        self.assertEqual(c.get(f'/patrimonio/bienes/nuevo?detectado={did}').status_code, 403)
        self.assertEqual(c.post('/patrimonio/bienes/nuevo', data={'_csrf': 't', 'detectado': did}).status_code, 403)
        self.assertEqual(c.get('/patrimonio/bienes/nuevo').status_code, 200)
        panel = c.get('/patrimonio').get_data(as_text=True)
        self.assertNotIn('/patrimonio/ocs', panel)
        self.assertNotIn('sin registrar', panel)
        self.assertIn('/patrimonio/ocs/red', self.cliente('administrador').get('/patrimonio').get_data(as_text=True))

    def test_agregar_y_quitar_redes(self):
        for mala, aviso in (('8.8.8.0/24', 'Solo se exploran redes internas'), ('hola', 'no es válida'),
                            ('10.0.0.0/8', 'El tamaño debe ir'), ('127.0.0.0/24', 'Solo se exploran')):
            self.assertIn(aviso, self.agregar(mala)[1])
        self.assertIn('Ponle un nombre', self.agregar('192.168.1.0/24', nombre=' ')[1])
        self.assertEqual(self.cliente('logistica').post('/patrimonio/ocs/red/redes', data={'_csrf': 't', 'cidr': '192.168.1.0/24', 'nombre': 'x'}).status_code, 403)
        self.assertEqual(self.encargo(), {})
        html = self.agregar('192.168.1.23')[1]  # una IP suelta se toma como su red
        self.assertIn('192.168.1.0/24', html)
        self.assertIn('Explorando', html)
        self.assertEqual(self.encargo()['redes'], [{'cidr': '192.168.1.0/24', 'nombre': 'Oficina'}])
        self.assertEqual(self.encargo()['pedido_redes'], ['192.168.1.0/24'])
        self.agregar('192.168.9.0/24', 'Z')  # en cola: no se pierde ninguna de las dos
        self.assertEqual(self.encargo()['pedido_redes'], ['192.168.1.0/24', '192.168.9.0/24'])
        with app.app_context():
            PatRed.query.filter_by(nombre='Z').delete()
            db.session.commit()
        self.assertIn('ya está incluida', self.agregar('192.168.0.0/22', 'Otra')[1])
        with app.app_context():
            rid = PatRed.query.one().id
        self.assertIn('quitada', self.enviar(f'/ocs/red/redes/{rid}/quitar', 'administrador')[1])
        self.assertEqual(self.encargo()['redes'], [])

    def test_explorar_y_recibir(self):
        self.assertIn('Agrega primero', self.enviar('/ocs/red/explorar', 'administrador')[1])
        self.agregar('192.168.1.0/24')
        self.assertIn('Ya hay una exploración', self.enviar('/ocs/red/explorar', 'administrador')[1])
        self.terminar(('192.168.1.9', '00:11:22:00:00:01', '', [80, 9100], 'Equipo <b>X</b>'),
                      ('192.168.1.10', '00:11:22:00:00:02', 'PC-CONTA', [445], ''), ('192.168.1.11', '', '', [80], 'Remoto'),
                      ('no es ip', 'x', '', [], ''))
        e = self.cliente('administrador').get('/patrimonio/ocs/red/estado').get_json()
        self.assertFalse(e['trabajando'])
        html = self.ver()
        for texto in ('Impresora', 'Computadora', 'PC-CONTA', 'sin MAC', '«Remoto»', '&lt;b&gt;X', 'Oficina · 192.168.1.0 (3)'):
            self.assertIn(texto, html)
        self.assertIn('descubiertos en la red, sin registrar', self.cliente('administrador').get('/patrimonio').get_data(as_text=True))
        antes = self.encargo()['pedido']
        self.enviar('/ocs/red/explorar', 'administrador')
        self.assertNotEqual(self.encargo()['pedido'], antes)
        self.latir(latido=time.time() - 600)
        self.assertIn('no está en marcha', self.ver())

    def test_sin_mac_y_despues_con_mac(self):
        self.agregar('192.168.1.0/24')
        self.terminar(('192.168.1.11', '', '', [80], 'Remoto'), ('192.168.1.12', '', '', [80], ''))
        self.ver()
        bid = self.crear()
        with app.app_context():
            d = PatDetectado.query.filter_by(id_externo='IP 192.168.1.11').one()
            d.bien_id = bid
            db.session.commit()
        self.terminar(('192.168.1.11', '00:11:22:00:00:11', '', [], ''), ('192.168.1.12', '00:11:22:00:00:12', '', [], ''))
        self.ver()
        with app.app_context():
            self.assertEqual({d.id_externo: d.bien_id for d in PatDetectado.query}, {'00:11:22:00:00:11': bid, '00:11:22:00:00:12': None})
            d = PatDetectado.query.filter_by(bien_id=bid).one()
            self.assertEqual(d.datos['titulo'], 'Remoto')  # se conserva lo que ya se sabía
        # Si luego otra vez no se ve la MAC, se reconoce por la IP reciente y no se duplica
        self.terminar(('192.168.1.11', '', '', [], ''))
        self.ver()
        with app.app_context():
            self.assertEqual(PatDetectado.query.count(), 2)

    def test_archivos_danados(self):
        self.agregar('192.168.1.0/24')
        for texto in ('{', '[]', '{"equipos": ["x"], "redes": null}'):
            with open(os.path.join(self.DIR, 'resultado-5.json'), 'w') as f:
                f.write(texto)
            self.assertIn('Oficina', self.ver())
            self.assertEqual(explorador.resultados(self.DIR), [])

    def test_servicio_atiende_una_vez(self):
        hechas = []
        with mock.patch.object(explorador, 'CARPETA', self.DIR), \
                mock.patch.object(explorador, 'HORA_DIARIA', 24), \
                mock.patch.object(explorador, 'explorar_red', side_effect=lambda cidr, avisar: hechas.append(cidr) or ({'cidr': cidr, 'equipos': 0}, [])):
            s = explorador.Servicio()
            self.assertFalse(s.revisar())
            self.agregar('192.168.1.0/24')
            self.assertTrue(s.revisar())
            self.assertFalse(s.revisar())
            self.assertFalse(explorador.Servicio().revisar())  # al reiniciar no repite
            with mock.patch.object(explorador, 'HORA_DIARIA', 0):
                self.assertTrue(s.revisar())
                self.assertFalse(s.revisar())  # una sola vez al día
        self.assertEqual(hechas, ['192.168.1.0/24'] * 2)
        self.assertEqual(len(explorador.resultados(self.DIR)), 2)
        self.assertIn('0 equipos', self.ver())
        self.assertEqual(explorador.resultados(self.DIR), [])


class BoletaCompartidaTest(PatrimonioTest):
    """Una boleta con varios bienes distintos se sube una sola vez."""

    def pdf(self):
        return (io.BytesIO(b'%PDF-1.4 boleta'), 'boleta.pdf')

    def datos(self, bid):
        with app.app_context():
            b = db.session.get(PatBien, bid)
            return b.comprobante_id, [e.tipo for e in b.eventos]

    def test_sin_boleta_no_cambia_nada(self):
        bid = self.crear()
        self.assertEqual(self.datos(bid)[0], None)
        self.crear(comprobante_numero='B001-55')
        self.assertEqual(en_disco(), [])

    def test_se_reutiliza_la_ya_subida(self):
        laptop = self.crear(comprobante_numero='F001-00123', proveedor='Compucenter SAC', comprobante=self.pdf())
        html = self.bien(nombre='Monitor', comprobante_numero='f001-00123', proveedor='COMPUCENTER SAC')
        monitor = self.crear(nombre='Mouse', comprobante_numero='F001-00123')  # sin proveedor también sirve
        self.assertIn('Se usó el comprobante f001-00123 que ya estaba en PAT-COM-0001', html)
        with app.app_context():
            ids = {b.comprobante_id for b in PatBien.query.all()}
        self.assertEqual(len(ids), 1)
        self.assertEqual(len(en_disco()), 1)  # un solo archivo
        self.assertIn('compra', self.datos(monitor)[1])
        ficha = self.cliente('logistica').get(f'/patrimonio/bienes/{laptop}').get_data(as_text=True)
        self.assertIn('Otros bienes del comprobante F001-00123 (2)', ficha)
        self.assertIn('PAT-COM-0003 · Mouse', ficha)

    def test_otro_proveedor_no_se_mezcla(self):
        self.crear(comprobante_numero='B001-1', proveedor='Proveedor A', comprobante=self.pdf())
        otro = self.crear(nombre='Silla', comprobante_numero='B001-1', proveedor='Proveedor B')
        self.assertIsNone(self.datos(otro)[0])
        self.assertNotIn('Otros bienes del comprobante',
                         self.cliente('logistica').get(f'/patrimonio/bienes/{otro}').get_data(as_text=True))

    def test_subirla_despues_completa_a_los_demas(self):
        a = self.crear(comprobante_numero='F002-9')
        b = self.crear(nombre='Monitor', comprobante_numero='F002-9')
        html = self.editar(b, comprobante_numero='F002-9', comprobante=self.pdf())
        self.assertIn('también quedó en 1 bien(es) con el mismo número: PAT-COM-0001', html)
        self.assertEqual(self.datos(a)[0], self.datos(b)[0])
        self.assertIsNotNone(self.datos(a)[0])

    def test_varios_iguales_y_luego_otro(self):
        self.bien(nombre='Silla', categoria_id=self.mob, cantidad=3, comprobante_numero='F003-1', comprobante=self.pdf())
        mesa = self.crear(nombre='Mesa', categoria_id=self.mob, comprobante_numero='F003-1')
        with app.app_context():
            self.assertEqual(len({b.comprobante_id for b in PatBien.query.all()}), 1)
        self.assertIsNotNone(self.datos(mesa)[0])

    def test_editar_agrega_numero_y_toma_la_boleta(self):
        self.crear(comprobante_numero='F004-7', comprobante=self.pdf())
        otro = self.crear(nombre='Impresora')
        html = self.editar(otro, nombre='Impresora', comprobante_numero='F004-7')
        self.assertIn('Se usó el comprobante F004-7', html)
        self.assertIsNotNone(self.datos(otro)[0])

    def test_busqueda_por_comprobante(self):
        self.crear(comprobante_numero='F009-77')
        self.crear(nombre='Silla', comprobante_numero='F010-1')
        html = self.cliente('logistica').get('/patrimonio/bienes?q=F009').get_data(as_text=True)
        self.assertIn('PAT-COM-0001', html)
        self.assertNotIn('PAT-COM-0002', html)


class EntregaTest(PatrimonioTest):
    """Etapa 9: trabajadores y entrega de bienes con acta."""

    def trabajador(self, nombre='Juan Pérez Quispe', dni='45678912', **extra):
        nombres, _, apellidos = nombre.partition(' ')
        self.enviar('/trabajadores', 'logistica', **{'nombres': nombres, 'apellidos': apellidos, 'dni': dni,
                                                     'cargo': 'Asistente', 'area': 'Contabilidad', **extra})
        with app.app_context():
            return PatTrabajador.query.filter_by(nombre=nombre).one().id

    def entregar(self, trabajador, bienes, **extra):
        datos = {'trabajador': trabajador, 'fecha': date.today().isoformat(), 'bien': bienes, **extra}
        return self.enviar('/entregas/nueva', 'logistica', **datos)[1]

    def test_ficha_publica_del_qr(self):
        bid = self.crear(marca='Lenovo', modelo='E14', costo='3500', serie='SECRETO-1')
        self.entregar(self.trabajador(correo='juan@empresa.pe', telefono='999888777'), [bid])
        r = app.test_client().get('/patrimonio/b/PAT-COM-0001')
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        for texto in ('PAT-COM-0001', 'Laptop', 'Lenovo E14 · Equipos de Cómputo', 'Juan P.',
                      'Asistente · Contabilidad', 'Sede Base — TI', '/patrimonio/buscar?codigo=PAT-COM-0001'):
            self.assertIn(texto, html)
        for privado in ('Pérez', 'Quispe', '45678912', 'juan@empresa.pe', '999888777', '3500', 'SECRETO-1', 'Cerrar sesión'):
            self.assertNotIn(privado, html)
        self.assertEqual(r.headers['Cache-Control'], 'no-store')
        T = PatTrabajador
        self.assertEqual(T(nombre='x', nombres='María Fernanda', apellidos='quispe Huamán').nombre_corto, 'María Q.')
        self.assertEqual(T(nombre='Rosa Elena Díaz').nombre_corto, 'Rosa E.')
        self.assertEqual(T(nombre='Cher').nombre_corto, 'Cher')
        self.assertEqual(app.test_client().get('/patrimonio/b/PAT-COM-0001/foto').status_code, 404)  # no tiene foto
        # Con cuenta de Patrimonio va directo a la ficha completa; con otra cuenta ve la breve
        self.assertIn('/buscar?codigo=PAT-COM-0001', self.cliente('logistica').get('/patrimonio/b/PAT-COM-0001').headers['Location'])
        self.assertEqual(self.cliente('residente').get('/patrimonio/b/PAT-COM-0001').status_code, 200)
        self.assertEqual(self.cliente('residente').get(f'/patrimonio/bienes/{bid}').status_code, 403)

    def test_trabajadores(self):
        tid = self.trabajador()
        html = self.enviar('/trabajadores', nombres='Otra', apellidos='Persona', dni='45678912')[1]
        self.assertIn('El DNI 45678912 ya es de Juan Pérez Quispe', html)
        self.assertIn('8 a 12 letras', self.enviar('/trabajadores', nombres='X', apellidos='Y', dni='12 34')[1])
        html = self.enviar('/trabajadores', nombres='  ')[1]
        self.assertIn('Escribe los nombres', html)
        self.assertIn('Escribe los apellidos', html)
        self.trabajador('Sin Documento', dni='')
        self.trabajador('Extranjero Uno', dni='ce001234567')
        with app.app_context():
            self.assertEqual(PatTrabajador.query.filter_by(nombre='Extranjero Uno').one().dni, 'CE001234567')
            self.assertIsNone(PatTrabajador.query.filter_by(nombre='Sin Documento').one().dni)
        html = self.cliente('logistica').get('/patrimonio/trabajadores?q=contab').get_data(as_text=True)
        self.assertIn('Juan Pérez Quispe', html)
        self.enviar(f'/trabajadores/{tid}', nombres='Juan', apellidos='Pérez Q.', dni='45678912', cargo='', area='Contabilidad')
        with app.app_context():
            t = db.session.get(PatTrabajador, tid)
            self.assertEqual((t.nombre, t.cargo, t.area), ('Juan Pérez Q.', None, 'Contabilidad'))

    def test_contacto_y_catalogos(self):
        tid = self.trabajador(correo='Juan@Empresa.COM', telefono='+51 987 654 321')
        ficha = {'nombres': 'Juan', 'apellidos': 'Pérez Quispe', 'dni': '45678912'}
        with app.app_context():
            t = db.session.get(PatTrabajador, tid)
            self.assertEqual((t.nombres, t.apellidos, t.correo, t.telefono),
                             ('Juan', 'Pérez Quispe', 'juan@empresa.com', '+51 987 654 321'))
            cargo = PatCatalogo.query.filter_by(tipo='cargo').one().id
        for campo, malo, aviso in (('correo', 'sin arroba', 'El correo no es válido'), ('telefono', '12a', 'El teléfono debe'),
                                   ('cargo', 'Inventado', 'Elige un cargo de la lista')):
            self.assertIn(aviso, self.enviar('/trabajadores', **{'nombres': 'A', 'apellidos': 'B', campo: malo})[1])
        self.assertIn('Ya existe «Asistente»', self.enviar('/catalogos/cargo', nombre='ASISTENTE')[1])
        self.enviar(f'/catalogos/{cargo}/editar', nombre='Asistente Contable')
        with app.app_context():
            self.assertEqual(db.session.get(PatTrabajador, tid).cargo, 'Asistente Contable')
        self.enviar(f'/catalogos/{cargo}/estado')
        # Inactivo: no se elige para alguien nuevo, pero lo conserva quien ya lo tenía
        self.assertIn('Elige un cargo', self.enviar('/trabajadores', nombres='A', apellidos='B', cargo='Asistente Contable')[1])
        self.assertIn('Se guardaron', self.enviar(f'/trabajadores/{tid}', **ficha, cargo='Asistente Contable')[1])
        self.assertEqual(self.enviar('/catalogos/cargo', 'logistica', nombre='Nuevo')[0], 403)
        self.assertEqual(self.enviar('/catalogos/otro', nombre='Nuevo')[0], 404)
        self.assertIn('Asistente Contable', self.cliente('administrador').get('/patrimonio/configuracion').get_data(as_text=True))

    def test_migrar_cargos_escritos_a_mano(self):
        with app.app_context():
            PatCatalogo.query.delete()
            for i, cargo in enumerate(('Técnico', 'Técnico', 'tecnico', 'Chofer', None)):
                db.session.add(PatTrabajador(nombre=f'Persona {i}', cargo=cargo))
            db.session.commit()
            for _ in range(2):
                migrar_cargos_y_areas()
                self.assertEqual(sorted(c.nombre for c in PatCatalogo.query), ['Chofer', 'Técnico'])
            self.assertEqual(PatTrabajador.query.filter_by(cargo='Técnico').count(), 3)
            tid = PatTrabajador.query.filter_by(nombre='Persona 0').one().id
        html = self.cliente('logistica').get(f'/patrimonio/trabajadores/{tid}').get_data(as_text=True)
        self.assertIn('Pasa los apellidos a su casilla', html)

    def subir_csv(self, texto, rol='administrador', codificacion='utf-8-sig'):
        c = self.cliente(rol)
        contenido = texto if isinstance(texto, bytes) else texto.encode(codificacion)
        html = c.post('/patrimonio/trabajadores/importar', data={
            '_csrf': 't', 'archivo': (io.BytesIO(contenido), 'personal.csv')},
            content_type='multipart/form-data', follow_redirects=True).get_data(as_text=True)
        return c, html, dict(re.findall(r'name="(archivo|huella)" value="([0-9a-f]+(?:\.csv)?)"', html))

    def confirmar_csv(self, c, datos, **extra):
        return c.post('/patrimonio/trabajadores/importar/confirmar', data={'_csrf': 't', **datos, **extra},
                      follow_redirects=True).get_data(as_text=True)

    def test_importar_trabajadores(self):
        self.trabajador()  # DNI 45678912
        lista = ('Nombres;Apellidos;Correos electrónico;Teléfono;DNI;Cargo;Área;Sueldo\r\n'
                 'Ana María;Ñahui Solís;ANA@empresa.com;987654321;1234567;Arquitecta;contabilidad;1\r\n'
                 ';;;;;;;\r\n'
                 'Juan;Pérez Quispe;juan@empresa.com;;45678912;;;1\r\n'
                 'Luis;Rojas;mal;;;;;\r\n'
                 'Ana;Otra;;;01234567;;;\r\n')
        for codificacion in ('cp1252', 'utf-16', 'utf-8-sig'):
            c, html, datos = self.subir_csv(lista, codificacion=codificacion)
            self.assertIn('Ñahui Solís', html)
        for texto in ('El correo no es válido', 'misma persona que la fila 2', 'No se usan: Sueldo', 'Arquitecta',
                      'Ya está registrado', 'cero inicial'):
            self.assertIn(texto, html)
        with app.app_context():
            self.assertEqual(PatTrabajador.query.count(), 1)  # revisar no guarda
        html = self.confirmar_csv(c, datos, actualizar='1')
        self.assertIn('Trabajadores agregados: 1. Actualizados: 1. Cargos y áreas nuevos en el catálogo: 1. '
                      'Filas omitidas: 2.', html)
        with app.app_context():
            ana = PatTrabajador.query.filter_by(dni='01234567').one()
            self.assertEqual((ana.nombre, ana.correo, ana.telefono, ana.cargo, ana.area),
                             ('Ana María Ñahui Solís', 'ana@empresa.com', '987654321', 'Arquitecta', 'Contabilidad'))
            juan = PatTrabajador.query.filter_by(dni='45678912').one()
            self.assertEqual((juan.correo, juan.cargo), ('juan@empresa.com', 'Asistente'))  # lo vacío no borra
            self.assertEqual(PatCatalogo.query.count(), 3)
        self.assertIn('ya no está disponible', self.confirmar_csv(c, datos))

    def test_importar_trabajadores_logistica_y_cambios(self):
        lista = 'Nombre,Apellido paterno,Apellido materno,Cargo\nEva,Paz,Luna,Asistente\nLeo,Sol,,Piloto\n'
        c, html, datos = self.subir_csv(lista, 'logistica')
        self.assertIn('«Piloto» no está en el catálogo', html)
        self.trabajador('Eva Paz Luna', dni='')
        self.assertIn('Algo cambió desde la revisión', self.confirmar_csv(c, datos))
        with app.app_context():
            self.assertEqual(PatTrabajador.query.count(), 1)
        c.post('/patrimonio/trabajadores/importar/cancelar', data={'_csrf': 't'})
        self.assertEqual(en_disco(IMPORTACIONES), [])

    def test_importar_trabajadores_archivos_invalidos(self):
        for contenido, aviso in ((b'PK\x03\x04', 'es de Excel'), (b'', 'No encontré los títulos'),
                                 (b'a,b\n1,2', 'No encontré los títulos'), (b'Nombres,Apellidos\n', 'no tiene filas'),
                                 (b'Nombres\x00,Apellidos', 'no es un CSV')):
            self.assertIn(aviso, self.subir_csv(contenido)[1])
        r = self.cliente('logistica').get('/patrimonio/trabajadores/importar/plantilla')
        _, html, _ = self.subir_csv(r.data + 'Ana;Paz;;;;;'.encode())
        self.assertIn('Nuevos, listos para agregar', html)
        self.assertEqual(self.cliente('residente').get('/patrimonio/trabajadores/importar').status_code, 403)

    def test_entrega_completa(self):
        tid = self.trabajador()
        laptop = self.crear(serie='PF1')
        silla = self.crear(nombre='Silla', categoria_id=self.mob)
        with app.app_context():
            nueva = PatUbicacion(tipo='sede', nombre='Sede Base', area='Contabilidad')
            db.session.add(nueva)
            db.session.commit()
            nueva = nueva.id
        html = self.entregar(tid, [silla, laptop], ubicacion=nueva, observaciones='Con cargador')
        self.assertIn('Se registró el acta N° 000001: 2 bien(es) a cargo de Juan Pérez Quispe', html)
        self.assertIn('Pendiente de firma', html)
        with app.app_context():
            acta = PatActa.query.one()
            self.assertEqual([d.bien.nombre for d in acta.detalle], ['Silla', 'Laptop'])  # en el orden elegido
            self.assertEqual((acta.trabajador_dni, acta.observaciones), ('45678912', 'Con cargador'))
            b = db.session.get(PatBien, laptop)
            self.assertEqual((b.situacion, b.responsable_id, b.ubicacion_id), ('asignado', tid, nueva))
            acta_id = acta.id
        historial = self.historial(laptop)
        entrega = [e for e in historial if e[0] == 'entrega'][0]
        self.assertIn('Acta de entrega N° 000001', entrega[1])
        self.assertEqual([c['campo'] for c in entrega[2]], ['Responsable', 'Situación', 'Ubicación'])
        # PDF
        r = self.cliente('logistica').get(f'/patrimonio/actas/{acta_id}/pdf')
        self.assertEqual(r.mimetype, 'application/pdf')
        self.assertTrue(r.data.startswith(b'%PDF'))
        # Ficha del bien y del trabajador
        ficha = self.cliente('logistica').get(f'/patrimonio/bienes/{laptop}').get_data(as_text=True)
        self.assertIn('Juan Pérez Quispe', ficha)
        self.assertNotIn('>Entregar<', ficha)
        self.assertIn(f'/patrimonio/actas/{acta_id}', self.cliente('logistica').get(
            f'/patrimonio/actas/bien/{laptop}', follow_redirects=False).headers['Location'])
        persona = self.cliente('logistica').get(f'/patrimonio/trabajadores/{tid}').get_data(as_text=True)
        self.assertIn('Bienes a su cargo (2)', persona)
        # No se puede desactivar con bienes a cargo
        self.assertIn('todavía tiene 2 bien(es)', self.enviar(f'/trabajadores/{tid}/estado')[1])

    def test_no_se_entrega_dos_veces(self):
        a, b = self.trabajador(), self.trabajador('Ana Torres', dni='11223344')
        bid = self.crear()
        self.entregar(a, [bid])
        html = self.entregar(b, [bid])
        self.assertIn('ya está a cargo de Juan Pérez Quispe', html)
        with app.app_context():
            self.assertEqual(PatActa.query.count(), 1)
            self.assertEqual(db.session.get(PatBien, bid).responsable_id, a)

    def test_validaciones(self):
        tid = self.trabajador()
        bid = self.crear()
        self.assertIn('Agrega al menos un bien', self.entregar(tid, []))
        self.assertIn('Elige a la persona', self.entregar(0, [bid]))
        manana = (date.today() + timedelta(days=1)).isoformat()
        self.assertIn('no puede ser futura', self.entregar(tid, [bid], fecha=manana))
        self.assertIn('ya no existe', self.entregar(tid, [bid, 99999]))
        with app.app_context():
            db.session.get(PatBien, bid).situacion = 'baja'
            db.session.commit()
        self.assertIn('está dado de baja', self.entregar(tid, [bid]))
        with app.app_context():
            self.assertEqual(PatActa.query.count(), 0)
            self.assertEqual(PatEvento.query.filter_by(tipo='entrega').count(), 0)

    def test_trabajador_inactivo(self):
        tid = self.trabajador()
        self.enviar(f'/trabajadores/{tid}/estado')
        self.assertIn('Elige a la persona', self.entregar(tid, [self.crear()]))
        html = self.cliente('logistica').get('/patrimonio/entregas/nueva').get_data(as_text=True)
        self.assertNotIn('Juan Pérez Quispe', html)

    def test_numeracion_y_copia_de_datos(self):
        tid = self.trabajador()
        self.entregar(tid, [self.crear()])
        self.enviar(f'/trabajadores/{tid}', nombres='Juan', apellidos='Pérez (nuevo nombre)', dni='45678912')
        self.entregar(tid, [self.crear()])
        with app.app_context():
            actas = PatActa.query.order_by(PatActa.numero).all()
            self.assertEqual([a.numero_texto for a in actas], ['000001', '000002'])
            self.assertEqual(actas[0].trabajador_nombre, 'Juan Pérez Quispe')  # el acta firmada no cambia
            self.assertEqual(actas[1].trabajador_nombre, 'Juan Pérez (nuevo nombre)')

    def test_buscar_bien_para_entrega(self):
        bid = self.crear(serie='ABC123', codigo_anterior='INV-9')
        c = self.cliente('logistica')
        self.assertEqual(c.get('/patrimonio/entregas/bien?codigo=pat-com-0001').get_json()['id'], bid)
        self.assertEqual(c.get('/patrimonio/entregas/bien?codigo=abc123').get_json()['id'], bid)
        self.assertEqual(c.get('/patrimonio/entregas/bien?codigo=https://x/patrimonio/b/PAT-COM-0001').get_json()['id'], bid)
        self.assertEqual(c.get('/patrimonio/entregas/bien?codigo=NADA').status_code, 404)
        self.entregar(self.trabajador(), [bid])
        self.assertIn('ya está a cargo', c.get('/patrimonio/entregas/bien?codigo=ABC123').get_json()['error'])
        # Desde la ficha: ?bien= trae el bien precargado
        html = c.get(f'/patrimonio/entregas/nueva?bien={bid}').get_data(as_text=True)
        self.assertIn('PAT-COM-0001', html)

    def test_acceso(self):
        for rol in ROLES_USUARIO:
            codigo = self.cliente(rol).get('/patrimonio/trabajadores').status_code
            self.assertEqual(codigo == 200, rol in ('superadmin', 'administrador', 'logistica'), rol)


class MovimientoTest(EntregaTest):
    """Etapa 10: acta firmada, devolución y traslado."""

    def preparar(self, cantidad=2):
        self.juan = self.trabajador()
        self.ana = self.trabajador('Ana Torres', dni='11223344')
        ids = [self.crear(nombre=f'Equipo {i}') for i in range(cantidad)]
        self.entregar(self.juan, ids)
        with app.app_context():
            otra = PatUbicacion(tipo='sede', nombre='Almacén', area='Central')
            db.session.add(otra)
            db.session.commit()
            self.otra = otra.id
        return ids

    def mover(self, tipo, bienes, **extra):
        datos = {'origen': self.juan, 'fecha': date.today().isoformat(), 'bien': bienes, 'motivo': 'Cambio de puesto', **extra}
        return self.enviar(f'/movimientos/{tipo}', 'logistica', **datos)[1]

    def estado(self, bid):
        with app.app_context():
            b = db.session.get(PatBien, bid)
            return b.situacion, b.responsable_id, b.ubicacion_id, b.condicion

    def texto_pdf(self, numero):
        """Textos que lleva el acta, sin depender de un lector de PDF."""
        from routes import acta_pdf
        with app.app_context():
            acta = PatActa.query.filter_by(numero=numero).one()
            self.assertTrue(acta_pdf.pdf_acta(acta).startswith(b'%PDF'))
            return acta_pdf._conformidad(acta), acta_pdf._firmantes(acta)

    def acta(self, numero):
        with app.app_context():
            a = PatActa.query.filter_by(numero=numero).one()
            return a.id, [d.bien_id for d in a.detalle]

    def corregir(self, numero, bienes, **extra):
        aid = self.acta(numero)[0]
        datos = {'fecha': date.today().isoformat(), 'bien': bienes, 'motivo': 'Cambio de puesto', **extra}
        return self.enviar(f'/actas/{aid}/editar', 'logistica', **datos)[1]

    def test_corregir_entrega_antes_de_firmar(self):
        a, b = self.preparar()
        c = self.crear(nombre='Monitor Samsung', marca='Samsung')
        sugeridos = self.cliente('logistica').get('/patrimonio/entregas/buscar?q=samsung').get_json()
        self.assertEqual([s['id'] for s in sugeridos], [c])  # a y b ya están entregados
        aid = self.acta(1)[0]
        self.assertEqual([s['id'] for s in self.cliente('logistica').get(f'/patrimonio/actas/{aid}/buscar?q=monitor').get_json()], [c])
        self.assertIn('Corregir acta de entrega', self.cliente('logistica').get(f'/patrimonio/actas/{aid}/editar').get_data(as_text=True))

        html = self.corregir(1, [a, c], observaciones='Con cargador')
        self.assertIn('1 bien(es) agregado(s) y 1 quitado(s)', html)
        self.assertEqual(self.acta(1)[1], [a, c])
        self.assertEqual(self.estado(b)[:2], ('disponible', None))
        self.assertEqual(self.estado(c)[:2], ('asignado', self.juan))
        self.assertEqual(self.historial(b)[-1][0], 'acta_corregida')
        with app.app_context():
            self.assertEqual(PatActa.query.filter_by(numero=1).one().observaciones, 'Con cargador')
        self.assertIn('Deja al menos un bien', self.corregir(1, []))
        self.assertIn('ya está a cargo de', self.corregir(1, [a, c, self.crear_entregado()]))

    def crear_entregado(self):
        d = self.crear(nombre='Silla')
        self.entregar(self.ana, [d])
        return d

    def test_eliminar_acta_deshace_en_orden(self):
        a, b = self.preparar()
        self.mover('devolucion', [a])
        self.assertIn('posterior a esta', self.enviar(f'/actas/{self.acta(1)[0]}/eliminar', 'logistica')[1])
        self.assertIn('posterior a esta', self.corregir(1, [b]))
        self.assertIn('Se eliminó el acta N° 000002', self.enviar(f'/actas/{self.acta(2)[0]}/eliminar', 'logistica')[1])
        self.assertEqual(self.estado(a)[:2], ('asignado', self.juan))
        # Un acta de antes de esta función no guardaba el estado anterior: se deduce del historial
        with app.app_context():
            PatActaBien.query.update({'antes': None})
            db.session.commit()
        self.enviar(f'/actas/{self.acta(1)[0]}/eliminar', 'logistica')
        self.assertEqual([self.estado(x)[:2] for x in (a, b)], [('disponible', None)] * 2)
        with app.app_context():
            self.assertEqual(PatActa.query.count(), 0)

    def test_eliminar_devuelve_la_ubicacion_y_no_toca_firmadas(self):
        a, b = self.preparar()
        antes = self.estado(a)[2]
        self.mover('traslado', [a, b], trabajador=self.ana, ubicacion=self.otra)
        self.assertEqual(self.estado(a)[1:3], (self.ana, self.otra))
        self.enviar(f'/actas/{self.acta(2)[0]}/eliminar', 'logistica')
        self.assertEqual(self.estado(a)[1:3], (self.juan, antes))
        with app.app_context():
            acta = PatActa.query.filter_by(numero=1).one()
            acta.firmada = PatDocumento(tipo='acta', archivo='x.pdf')
            db.session.commit()
            aid = acta.id
        self.assertIn('ya está firmada', self.enviar(f'/actas/{aid}/eliminar', 'logistica')[1])
        self.assertIn('ya está firmada', self.corregir(1, [a]))
        self.assertEqual(self.estado(b)[:2], ('asignado', self.juan))
        self.assertNotIn('Corregir', self.cliente('logistica').get(f'/patrimonio/actas/{aid}').get_data(as_text=True))

    def test_corregir_devolucion_suma_otro_bien_de_la_persona(self):
        a, b = self.preparar()
        self.mover('devolucion', [a])
        aid = self.acta(2)[0]
        self.assertIn('Otros bienes de Juan', self.cliente('logistica').get(f'/patrimonio/actas/{aid}/editar').get_data(as_text=True))
        self.corregir(2, [a, b], motivo='Renuncia')
        self.assertEqual(self.estado(b)[:2], ('disponible', None))
        self.assertIn('no está a cargo de', self.corregir(2, [a, b, self.crear_entregado()]))

    def test_devolucion(self):
        a, b = self.preparar()
        html = self.mover('devolucion', [a], ubicacion=self.otra, motivo='Renuncia', **{f'condicion_{a}': 'Malo'})
        self.assertIn('Se registró el acta de devolución N° 000002 con 1 bien(es)', html)
        self.assertEqual(self.estado(a), ('disponible', None, self.otra, 'Malo'))
        self.assertEqual(self.estado(b), ('asignado', self.juan, self.sede, 'Bueno'))  # el otro no cambia
        tipo, detalle, cambios, _ = self.historial(a)[-1]
        self.assertEqual(tipo, 'devolucion')
        self.assertIn('Motivo: Renuncia', detalle)
        self.assertEqual([c['campo'] for c in cambios], ['Responsable', 'Situación', 'Ubicación', 'Condición'])
        conformidad, firmas = self.texto_pdf(2)
        self.assertIn('devuelvo el bien detallado', conformidad)
        self.assertIn('declara haberlo revisado', conformidad)
        self.assertIn('deja de estar a mi cargo', conformidad)
        self.assertEqual([f[1:] for f in firmas], [('Juan Pérez Quispe', '45678912', 'Asistente'), (None, None, None)])
        # El bien devuelto se puede entregar otra vez, y el acta de la primera entrega conserva su condición
        self.assertIn('a cargo de Ana Torres', self.entregar(self.ana, [a]))
        with app.app_context():
            primera = PatActa.query.filter_by(numero=1).one()
            self.assertEqual({d.condicion for d in primera.detalle}, {'Bueno'})

    def test_formato_de_logistica(self):
        """Quien autoriza, documento, valor y ubicación quedan como estaban al emitir el acta."""
        from routes import acta_pdf
        jefa = self.trabajador('Rosa Jefa', dni='99887766')
        juan = self.trabajador()
        bid = self.crear(serie='PF1', costo='2500.50', marca='Lenovo', modelo='LOQ')
        self.assertIn('hasta 80 caracteres', self.entregar(juan, [bid], documento='x' * 81))
        self.assertIn('autoriza no existe', self.entregar(juan, [bid], autoriza=99999))
        html = self.entregar(juan, [bid], autoriza=jefa, documento='Memo 015-2026')
        self.assertIn('Memo 015-2026', html)
        self.assertIn('Rosa Jefa', html)
        with app.app_context():
            PatTrabajador.query.filter_by(id=jefa).update({'cargo': 'Otro cargo'})
            PatBien.query.filter_by(id=bid).update({'costo': 1})
            db.session.commit()
            acta = PatActa.query.one()
            self.assertEqual(acta_pdf._firmantes(acta)[1][1:], ('Rosa Jefa', '99887766', 'Asistente'))
            datos = dict(x for fila in acta_pdf._identificacion(acta)[0] for x in (fila[:2], fila[2:]))
            self.assertEqual((datos['Valor referencial'], datos['Ubicación'], datos['Serie / placa'], datos['Marca / modelo']),
                             ('S/ 2,500.50', 'Sede Base — TI', 'PF1', 'Lenovo LOQ'))
            self.assertEqual((datos['Tipo de operación'], datos['Documento relacionado']), ('ENTREGA', 'Memo 015-2026'))

    def test_acta_anterior_al_formato(self):
        """Las actas emitidas antes no guardaban ubicación, valor ni quien autoriza: se siguen imprimiendo."""
        self.entregar(self.trabajador(), [self.crear(), self.crear()])
        with app.app_context():
            PatActaBien.query.update({'ubicacion': None, 'valor': None})
            db.session.commit()
        self.assertIn('declaro recibir los 2 bienes', self.texto_pdf(1)[0])

    def test_devuelve_todo_y_queda_inactivo(self):
        ids = self.preparar()
        self.mover('devolucion', ids, motivo='')  # en la devolución el motivo es opcional
        self.assertIn('inactivo', self.enviar(f'/trabajadores/{self.juan}/estado')[1])
        with app.app_context():
            self.assertFalse(db.session.get(PatTrabajador, self.juan).activo)

    def test_traslado_de_persona(self):
        a, b = self.preparar()
        html = self.mover('traslado', [a, b], trabajador=self.ana)
        self.assertIn('acta de traslado N° 000002 con 2 bien(es)', html)
        self.assertEqual(self.estado(a), ('asignado', self.ana, self.sede, 'Bueno'))
        conformidad, firmas = self.texto_pdf(2)
        self.assertIn('recibir de <b>Juan Pérez Quispe</b>', conformidad)
        self.assertEqual([f[1] for f in firmas], ['Juan Pérez Quispe', 'Ana Torres', None])  # el anterior también firma
        c = self.cliente('logistica')
        for persona in (self.juan, self.ana):  # el acta aparece en la ficha de ambos
            self.assertIn('000002', c.get(f'/patrimonio/trabajadores/{persona}').get_data(as_text=True))
        self.assertIn('Ana Torres', c.get(f'/patrimonio/actas/bien/{a}', follow_redirects=True).get_data(as_text=True))

    def test_traslado_de_lugar_sin_acta(self):
        a, _ = self.preparar()
        self.assertIn('Traslado a', self.mover('traslado', [a], ubicacion=self.otra))
        self.assertEqual(self.estado(a), ('asignado', self.juan, self.otra, 'Bueno'))
        libre = self.crear(nombre='Sin responsable')
        self.mover('traslado', [libre], origen='', ubicacion=self.otra)
        self.assertEqual(self.estado(libre), ('disponible', None, self.otra, 'Bueno'))
        self.assertIn('Motivo: Cambio de puesto', self.historial(libre)[-1][1])
        with app.app_context():
            self.assertEqual(PatActa.query.count(), 1)  # solo la de entrega

    def test_movimientos_invalidos(self):
        a, b = self.preparar()
        libre = self.crear()
        antes = [self.estado(x) for x in (a, b, libre)]
        self.assertIn('Marca al menos un bien', self.mover('devolucion', []))
        self.assertIn('Escribe el motivo', self.mover('traslado', [a], ubicacion=self.otra, motivo=' '))
        self.assertIn('la nueva persona o ambas', self.mover('traslado', [a]))
        self.assertIn('ya están en', self.mover('traslado', [a], ubicacion=self.sede))
        self.assertIn('ya es responsable', self.mover('traslado', [a], trabajador=self.juan))
        self.assertIn('usa «Entregar»', self.mover('traslado', [libre], origen='', trabajador=self.ana))
        self.assertIn('condición válida', self.mover('devolucion', [a], **{f'condicion_{a}': 'Excelente'}))
        ayer = (date.today() - timedelta(days=1)).isoformat()
        self.assertIn('anterior a la última acta', self.mover('devolucion', [a], fecha=ayer))
        # Datos viejos o mezclados: el bien no es de quien dice el formulario
        self.assertIn('cambió mientras', self.mover('devolucion', [a, libre]))
        self.assertIn('cambió mientras', self.mover('devolucion', [a], origen=self.ana))
        self.assertIn('cambió mientras', self.mover('devolucion', [99999]))
        self.assertEqual([self.estado(x) for x in (a, b, libre)], antes)
        with app.app_context():
            self.assertEqual(PatActa.query.count(), 1)
        c = self.cliente('logistica')
        self.assertEqual(c.get('/patrimonio/movimientos/otro').status_code, 404)
        self.assertIn('No hay bienes que se puedan devolver', c.get(
            f'/patrimonio/movimientos/devolucion?bien={libre}', follow_redirects=True).get_data(as_text=True))

    def test_acta_firmada(self):
        ids = self.preparar()
        with app.app_context():
            acta = PatActa.query.one().id
        ver = lambda: self.cliente('logistica').get('/patrimonio/actas?ver=pendientes').get_data(as_text=True)
        self.assertIn('000001', ver())
        self.assertIn('Elige la foto', self.enviar(f'/actas/{acta}/firmada')[1])
        self.assertIn('no es un PDF', self.enviar(f'/actas/{acta}/firmada', archivo=(io.BytesIO(b'x'), 'a.pdf'))[1])
        self.assertEqual(en_disco(), [])
        html = self.enviar(f'/actas/{acta}/firmada', archivo=(imagen(), 'firmada.jpg'))[1]
        self.assertIn('Se guardó el acta firmada', html)
        self.assertNotIn('Pendiente de firma', html)
        self.assertIn('No hay actas pendientes', ver())
        for bid in ids:
            self.assertEqual(self.historial(bid)[-1][0], 'acta_firmada')
        # Al reemplazarla, la anterior se conserva
        self.enviar(f'/actas/{acta}/firmada', archivo=(io.BytesIO(b'%PDF-1.4 x'), 'b.pdf'))
        self.assertIn('reemplaza', self.historial(ids[0])[-1][1])
        self.assertEqual(len(en_disco()), 2)
        self.assertEqual(self.cliente('logistica_obras').post(
            f'/patrimonio/actas/{acta}/firmada', data={'_csrf': 't'}).status_code in (302, 403), True)


class BajaTest(EntregaTest):
    """Etapa 11: baja con sustento, aprobada por otra persona."""

    def solicitar(self, bid, rol='logistica', **extra):
        datos = {'motivo': 'robo', 'sustento': 'Robado en obra, se hizo la denuncia.',
                 'archivo': (io.BytesIO(b'%PDF-1.4 denuncia'), 'denuncia.pdf'), **extra}
        return self.enviar(f'/bienes/{bid}/baja', rol, **datos)[1]

    def resolver(self, decision, rol='administrador', comentario=''):
        with app.app_context():
            bid = PatBaja.query.order_by(PatBaja.id.desc()).first().id
        return self.enviar(f'/bajas/{bid}/resolver', rol, decision=decision, comentario=comentario)

    def bien_en(self, bid):
        with app.app_context():
            b = db.session.get(PatBien, bid)
            return b.situacion, b.responsable_id

    def test_aprobada(self):
        bid, otro = self.crear(serie='ROBADA1', costo='1000'), self.crear(nombre='Monitor', costo='500')
        tid = self.trabajador()
        self.entregar(tid, [bid])
        self.assertIn('Se envió la solicitud', self.solicitar(bid))
        self.assertEqual(self.bien_en(bid), ('baja_solicitada', tid))
        c = self.cliente('logistica')
        self.assertIn('1 solicitud de baja por resolver', c.get('/patrimonio').get_data(as_text=True))
        # Con la solicitud pendiente no se edita, entrega, traslada ni se pide otra
        self.assertEqual(c.get(f'/patrimonio/bienes/{bid}/editar').status_code, 403)
        self.assertIn('baja por resolver', c.get('/patrimonio/entregas/bien?codigo=ROBADA1').get_json()['error'])
        self.assertIn('No hay bienes que se puedan', c.get(
            f'/patrimonio/movimientos/devolucion?bien={bid}', follow_redirects=True).get_data(as_text=True))
        self.assertIn('solicitud pendiente', self.solicitar(bid))
        self.assertEqual(len(en_disco()), 1)
        self.assertIn('quedó dado de baja', self.resolver('aprobada', comentario='Conforme')[1])
        self.assertEqual(self.bien_en(bid), ('baja', None))
        tipo, detalle, cambios, quien = self.historial(bid)[-1]
        self.assertEqual((tipo, detalle, quien), ('baja_aprobada', 'Robo. Conforme', 'administrador'))
        self.assertEqual(cambios[0]['antes'], 'Juan Pérez Quispe')
        self.assertIn('ya se resolvió', self.resolver('rechazada', comentario='tarde')[1])
        # Sale de los activos, pero se puede encontrar
        panel = c.get('/patrimonio').get_data(as_text=True)
        self.assertIn('S/ 500.00', panel)
        self.assertNotIn('PAT-COM-0001', panel)
        self.assertNotIn('PAT-COM-0001', c.get('/patrimonio/bienes').get_data(as_text=True))
        html = c.get('/patrimonio/bienes?q=ROBADA1').get_data(as_text=True)
        self.assertIn('Hay 1 bien dado de baja', html)
        self.assertIn('PAT-COM-0001', c.get('/patrimonio/bienes?situacion=baja').get_data(as_text=True))
        self.assertIn('PAT-COM-0001', c.get('/patrimonio/bienes?situacion=todas').get_data(as_text=True))
        ficha = c.get(f'/patrimonio/bienes/{bid}').get_data(as_text=True)
        self.assertIn('por robo', ficha)
        self.assertNotIn('Solicitar la baja', ficha)
        self.assertIn('inactivo', self.enviar(f'/trabajadores/{tid}/estado')[1])  # ya no tiene bienes
        self.assertIn('Solicitar la baja', c.get(f'/patrimonio/bienes/{otro}').get_data(as_text=True))

    def test_rechazada_y_retirada(self):
        bid, tid = self.crear(), self.trabajador()
        self.entregar(tid, [bid])
        self.solicitar(bid)
        self.assertIn('Escribe por qué', self.resolver('rechazada')[1])
        self.assertIn('volvió a «Asignado»', self.resolver('rechazada', comentario='Tiene arreglo')[1])
        self.assertEqual(self.bien_en(bid), ('asignado', tid))
        self.solicitar(bid)  # se puede volver a pedir
        with app.app_context():
            baja = PatBaja.query.filter_by(estado='pendiente').one().id
        self.assertEqual(self.enviar(f'/bajas/{baja}/anular', 'administrador')[0], 403)
        self.assertIn('Se retiró la solicitud', self.enviar(f'/bajas/{baja}/anular', 'logistica')[1])
        self.assertEqual(self.bien_en(bid), ('asignado', tid))
        html = self.cliente('logistica').get('/patrimonio/bajas?ver=resueltas').get_data(as_text=True)
        self.assertIn('Rechazada', html)
        self.assertIn('Retirada', html)

    def test_quien_aprueba(self):
        bid = self.crear()
        self.solicitar(bid, rol='administrador')
        self.assertIn('No puedes resolver tu propia solicitud', self.resolver('aprobada')[1])
        self.assertEqual(self.resolver('aprobada', rol='logistica')[0], 403)
        self.assertEqual(self.resolver('otra', rol='superadmin')[0], 400)
        self.assertEqual(self.bien_en(bid)[0], 'baja_solicitada')
        self.resolver('aprobada', rol='superadmin')
        self.assertEqual(self.bien_en(bid)[0], 'baja')

    def test_solicitud_invalida(self):
        bid = self.crear()
        self.assertIn('Elige el motivo', self.solicitar(bid, motivo='otro'))
        self.assertIn('Explica qué pasó', self.solicitar(bid, sustento='corto'))
        self.assertIn('Explica qué pasó', self.solicitar(bid, sustento='x' * 1001))
        self.assertIn('Adjunta el sustento', self.solicitar(bid, archivo=(io.BytesIO(b''), '')))
        self.assertIn('no es un PDF', self.solicitar(bid, archivo=(io.BytesIO(b'x'), 'a.pdf')))
        self.assertEqual(self.bien_en(bid)[0], 'disponible')
        self.assertEqual(en_disco(), [])

    def test_etiquetas_sin_bajas(self):
        bid = self.crear()
        self.solicitar(bid)
        self.resolver('aprobada')
        self.assertIn('No hay bienes con esos filtros', self.enviar('/etiquetas/bienes', 'logistica', pendientes='1')[1])


class ReporteTest(BajaTest):
    """Etapa 12: reportes en pantalla, Excel y PDF con las mismas cifras."""

    def pedir(self, ruta, **args):
        return self.cliente('logistica').get(f'/patrimonio/reportes{ruta}', query_string=args, follow_redirects=True)

    def libro(self, **args):
        r = self.pedir('/excel', **args)
        self.assertIn('spreadsheetml', r.mimetype)
        libro = load_workbook(io.BytesIO(r.data))
        return list(libro['Detalle'].values), list(libro['Resumen'].values), libro

    def preparar(self):
        self.tid = self.trabajador()
        self.laptop = self.crear(serie='PF1', costo='3500.50', fecha_compra='2026-01-31')
        self.silla = self.crear(nombre='Silla', categoria_id=self.mob, costo='200')
        self.robada = self.crear(nombre='Tablet', costo='900')
        self.mesa = self.crear(nombre='Mesa', categoria_id=self.mob)
        self.entregar(self.tid, [self.laptop])
        self.solicitar(self.robada)
        self.resolver('aprobada')

    def test_general(self):
        self.preparar()
        detalle, resumen, libro = self.libro()
        self.assertEqual(len(detalle), 4)  # títulos y los 3 activos
        fila = dict(zip(detalle[0], next(f for f in detalle if f[1] == 'Laptop')))
        self.assertEqual(fila['Costo sin IGV (S/)'], 3500.5)
        self.assertEqual(fila['Fecha de compra'].date(), date(2026, 1, 31))
        self.assertEqual((fila['Responsable'], fila['DNI'], fila['Serie']), ('Juan Pérez Quispe', '45678912', 'PF1'))
        self.assertNotIn('Marca y modelo', detalle[0])
        self.assertEqual(resumen[-1], ('Total', 3, 3700.5, 1))
        html = self.pedir('').get_data(as_text=True)
        self.assertIn('S/ 3,700.50', html)
        self.assertIn('El costo no incluye 1 bien', html)
        self.assertEqual(self.libro(situacion='todas')[1][-1][1], 4)
        self.assertEqual(self.libro(situacion='baja')[1][-1][1], 1)
        self.assertEqual(self.libro(categoria=self.mob)[1][-1][1], 2)

    def test_por_responsable_y_ubicacion(self):
        self.preparar()
        detalle, resumen, _ = self.libro(tipo='responsable')
        self.assertEqual([f[0] for f in resumen[5:]], ['Juan Pérez Quispe', 'Sin responsable', 'Total'])
        self.assertEqual(detalle[1][1], 'Laptop')
        self.assertEqual(self.libro(tipo='responsable', trabajador=self.tid)[1][-1][1], 1)
        self.assertEqual(self.libro(tipo='responsable', trabajador='ninguno')[1][-1][1], 2)
        self.assertEqual(self.libro(tipo='ubicacion')[1][5][:2], ('Sede Base — TI', 3))

    def test_bajas_por_fecha(self):
        self.preparar()
        hoy, ayer = date.today(), date.today() - timedelta(days=1)
        detalle, resumen, _ = self.libro(tipo='bajas', desde=hoy.isoformat(), hasta=hoy.isoformat())
        fila = dict(zip(*detalle))
        self.assertEqual((fila['Bien'], fila['Motivo'], fila['Aprobó']), ('Tablet', 'Robo', 'administrador'))
        self.assertEqual(resumen[-1], ('Total', 1, 900, 0))
        self.assertIn('No hay bienes con estos filtros', self.pedir('', tipo='bajas', hasta=ayer.isoformat()).get_data(as_text=True))
        self.assertEqual(self.pedir('', tipo='bajas', desde='31-12').status_code, 200)

    def test_pdf(self):
        self.assertIn('No hay bienes', self.pedir('/pdf').get_data(as_text=True))
        self.preparar()
        for tipo in ('general', 'responsable', 'ubicacion', 'bajas'):
            with self.subTest(tipo=tipo):
                r = self.pedir('/pdf', tipo=tipo)
                self.assertEqual(r.mimetype, 'application/pdf')
                self.assertTrue(r.data.startswith(b'%PDF'))
        with mock.patch('routes.pat_reportes.MAX_FILAS_PDF', 2):
            self.assertIn('Descárgalo en Excel', self.pedir('/pdf').get_data(as_text=True))

    def test_texto_peligroso(self):
        self.crear(nombre='=1+1', observaciones='<b>x</b> & \x0b fin')
        _, _, libro = self.libro()
        celda = libro['Detalle']['B2']
        self.assertEqual((celda.data_type, celda.value), ('s', '=1+1'))
        self.assertEqual(self.pedir('/pdf').mimetype, 'application/pdf')

    def test_panel_y_acceso(self):
        self.preparar()
        html = self.cliente('logistica').get('/patrimonio').get_data(as_text=True)
        for texto in ('A cargo de alguien', 'Sin responsable', 'Actas sin firmar', 'S/ 3,500.50'):
            self.assertIn(texto, html)
        for ruta in ('', '/excel', '/pdf'):
            self.assertEqual(self.cliente('residente').get(f'/patrimonio/reportes{ruta}').status_code, 403)


class MantenimientoTest(ReporteTest):
    """Etapa 14: servicios, retorno, costos y vencimientos."""

    def servicio(self, bid, **extra):
        datos = {'estado': 'terminado', 'tipo': 'preventivo', 'fecha': date.today().isoformat(),
                 'descripcion': 'Cambio de aceite', **extra}
        return self.enviar(f'/bienes/{bid}/mantenimiento', 'logistica', **datos)[1]

    def retorno(self, **extra):
        with app.app_context():
            mid = PatMantenimiento.query.order_by(PatMantenimiento.id.desc()).first().id
        datos = {'fecha': date.today().isoformat(), 'trabajo': 'Se cambió la placa', 'condicion': 'Regular', **extra}
        return self.enviar(f'/mantenimientos/{mid}/retorno', 'logistica', **datos)[1]

    def vence(self, bid):
        with app.app_context():
            return {v.tipo: v.fecha for v in PatVencimiento.query.filter_by(bien_id=bid)}

    def test_servicio_hecho(self):
        bid = self.crear()
        proximo = date.today() + timedelta(days=90)
        html = self.servicio(bid, costo='250.5', proveedor='Taller Sur', proximo=proximo.isoformat(),
                             archivo=(io.BytesIO(b'%PDF-1.4 x'), 'f.pdf'))
        self.assertIn('Se registró el servicio', html)
        self.assertIn('S/ 250.50', html)
        self.assertEqual(self.bien_en(bid)[0], 'disponible')
        self.assertEqual(self.vence(bid), {'mantenimiento': proximo})
        tipo, detalle, cambios, _ = self.historial(bid)[-1]
        self.assertEqual(tipo, 'servicio')
        self.assertIn('Preventivo con Taller Sur', detalle)
        self.assertEqual(cambios[0]['campo'], 'Próximo mantenimiento')
        self.servicio(bid)  # sin próxima fecha: ya no hay aviso
        self.assertEqual(self.vence(bid), {})

    def test_envio_y_retorno(self):
        bid, tid = self.crear(serie='REP1'), self.trabajador()
        self.entregar(tid, [bid])
        ayer = (date.today() - timedelta(days=1)).isoformat()
        self.assertIn('quedó en mantenimiento', self.servicio(bid, estado='en_curso', tipo='correctivo', fecha=ayer))
        self.assertEqual(self.bien_en(bid), ('mantenimiento', tid))  # sigue a su cargo
        self.assertIn('ya está en mantenimiento', self.servicio(bid))
        c = self.cliente('logistica')
        self.assertIn('No hay bienes que se puedan', c.get(
            f'/patrimonio/movimientos/traslado?bien={bid}', follow_redirects=True).get_data(as_text=True))
        self.assertIn('Registrar retorno', c.get(f'/patrimonio/bienes/{bid}').get_data(as_text=True))
        self.assertIn('1 día', c.get('/patrimonio/mantenimientos').get_data(as_text=True))
        self.assertIn('no puede ser anterior', self.retorno(fecha='2020-01-01'))
        self.assertIn('Trabajo realizado: escribe', self.retorno(trabajo=''))
        self.assertIn('quedó «Asignado»', self.retorno(costo='300'))
        self.assertEqual(self.bien_en(bid), ('asignado', tid))
        tipo, _, cambios, _ = self.historial(bid)[-1]
        self.assertEqual((tipo, [x['campo'] for x in cambios]), ('mantenimiento_fin', ['Situación', 'Condición']))
        self.assertIn('ya se cerró', self.retorno())

    def test_baja_desde_mantenimiento(self):
        bid = self.crear()
        self.servicio(bid, estado='en_curso')
        self.solicitar(bid)
        self.assertIn('baja por resolver', self.retorno())
        self.resolver('rechazada', comentario='Tiene arreglo')
        self.assertEqual(self.bien_en(bid)[0], 'mantenimiento')
        self.solicitar(bid)
        self.resolver('aprobada')
        with app.app_context():
            self.assertEqual(PatMantenimiento.query.one().estado, 'terminado')
        self.assertIn('dado de baja', self.servicio(bid))

    def test_invalidos(self):
        bid = self.crear()
        manana = (date.today() + timedelta(days=1)).isoformat()
        for extra, texto in (({'tipo': 'x'}, 'Elige si es preventivo'), ({'fecha': manana}, 'no puede ser futura'),
                             ({'fecha': ''}, 'Indica la fecha'), ({'descripcion': ' '}, 'Descripción: escribe'),
                             ({'costo': '-1'}, 'El costo no es válido'), ({'costo': 'nan'}, 'El costo no es válido'),
                             ({'proximo': date.today().isoformat()}, 'Próximo mantenimiento: la fecha'),
                             ({'archivo': (io.BytesIO(b'x'), 'a.pdf')}, 'no es un PDF')):
            with self.subTest(extra=extra):
                self.assertIn(texto, self.servicio(bid, **extra))
        with app.app_context():
            self.assertEqual(PatMantenimiento.query.count(), 0)
        self.assertEqual(en_disco(), [])

    def test_completar_datos(self):
        bid = self.crear()
        self.servicio(bid)
        with app.app_context():
            mid = PatMantenimiento.query.one().id
        html = self.enviar(f'/mantenimientos/{mid}/editar', costo='120', proveedor='Taller',
                           archivo=(io.BytesIO(b'%PDF-1.4 x'), 'f.pdf'))[1]
        self.assertIn('Se guardaron los datos', html)
        tipo, _, cambios, _ = self.historial(bid)[-1]
        self.assertEqual((tipo, cambios[1]['despues']), ('servicio_editado', 'S/ 120.00'))
        self.assertIn('No había cambios', self.enviar(f'/mantenimientos/{mid}/editar', costo='120.00', proveedor='Taller')[1])

    def test_vencimientos(self):
        bid = self.crear()
        hoy = date.today()
        self.enviar(f'/bienes/{bid}/vencimientos', 'logistica', soat=(hoy - timedelta(days=2)).isoformat(),
                    garantia=(hoy + timedelta(days=30)).isoformat(), revision_tecnica=(hoy + timedelta(days=31)).isoformat())
        c = self.cliente('logistica')
        html = c.get('/patrimonio/mantenimientos?ver=vencimientos').get_data(as_text=True)
        self.assertIn('Venció hace 2 días', html)
        self.assertIn('Faltan 31 días', html)
        self.assertIn('text-bg-warning">2</span>', html)  # la de 31 días todavía no se avisa
        self.assertIn('Venció hace 2 días', c.get(f'/patrimonio/bienes/{bid}').get_data(as_text=True))
        self.assertIn('la fecha no es válida', self.enviar(f'/bienes/{bid}/vencimientos', soat='mañana')[1])
        self.assertEqual(len(self.vence(bid)), 3)
        self.enviar(f'/bienes/{bid}/vencimientos', soat=(hoy + timedelta(days=363)).isoformat())
        self.assertEqual(list(self.vence(bid)), ['soat'])
        self.solicitar(bid)
        self.assertEqual(self.enviar(f'/bienes/{bid}/vencimientos', soat='')[0], 403)

    def test_reporte_costos(self):
        bid = self.crear(nombre='Camioneta', costo='90000')
        self.servicio(bid, costo='250')
        self.servicio(bid, costo='100.50')
        self.servicio(self.crear(), estado='en_curso')
        detalle, resumen, _ = self.libro(tipo='mantenimiento')
        self.assertEqual(len(detalle), 3)
        self.assertEqual(resumen[-1], ('Total', 2, 350.5, 0))
        self.assertEqual(resumen[4][1], 'Servicios')
        self.assertIn('2', self.pedir('', tipo='mantenimiento').get_data(as_text=True))
        self.assertEqual(self.pedir('/pdf', tipo='mantenimiento').mimetype, 'application/pdf')
        self.assertIn('No hay servicios', self.pedir('', tipo='mantenimiento', hasta='2020-01-01').get_data(as_text=True))


class InventarioTest(MantenimientoTest):
    """Etapa 15: inventario físico, diferencias y ajustes."""

    def setUp(self):
        super().setUp()
        with app.app_context():
            otra = PatUbicacion(tipo='sede', nombre='Sede Base', area='Almacén')
            lejos = PatUbicacion(tipo='obra', nombre='Obra Norte')
            db.session.add_all([otra, lejos])
            db.session.commit()
            self.otra, self.lejos = otra.id, lejos.id

    def abrir(self, alcance):
        html = self.enviar('/inventarios', 'logistica', alcance=alcance)[1]
        with app.app_context():
            c = PatCampana.query.order_by(PatCampana.id.desc()).first()
            return (c.id if c else None), html

    def contar(self, cid, codigo, ubicacion=None):
        r = self.cliente('logistica').post(f'/patrimonio/inventarios/{cid}/contar', data={
            '_csrf': 't', 'codigo': codigo, 'ubicacion': ubicacion or self.sede})
        return r.get_json()

    def fila(self, bid):
        with app.app_context():
            d = PatCampanaBien.query.filter_by(bien_id=bid).order_by(PatCampanaBien.id.desc()).first()
            return d and (d.id, d.resultado, d.esperado)

    def test_recorrido_completo(self):
        laptop = self.crear(serie='PF1')
        perdida = self.crear(nombre='Tablet')
        movida = self.crear(nombre='Silla', categoria_id=self.mob, ubicacion_id=self.otra)
        ajena = self.crear(nombre='Taladro', ubicacion_id=self.lejos)
        cid, html = self.abrir(f's:{self.sede}')
        self.assertIn('se esperan 3 bien', html)
        self.assertIn('Ya hay un inventario abierto', self.abrir(f'u:{self.otra}')[1])
        d = self.contar(cid, 'https://x.pe/patrimonio/b/PAT-COM-0001')
        self.assertEqual((d['mensaje'], d['vistos'], d['esperados']), ('Encontrado', 1, 3))
        self.assertEqual(self.contar(cid, 'pf1')['mensaje'], 'Ya estaba contado')
        self.assertIn('Según el sistema está en Sede Base — Almacén', self.contar(cid, 'PAT-MOB-0001')['mensaje'])
        self.assertEqual(self.contar(cid, 'PAT-COM-0003')['extras'], 1)
        self.assertIn('no está registrado', self.contar(cid, 'NADA')['error'])
        self.assertIn('en qué área', self.contar(cid, 'PF1', self.lejos)['error'])
        # Condición distinta
        r = self.cliente('logistica').post(f'/patrimonio/inventarios/contados/{self.fila(laptop)[0]}',
                                           data={'_csrf': 't', 'condicion': 'Malo', 'nota': 'Pantalla rota'})
        self.assertEqual(r.get_json(), {'ok': True})
        html = self.enviar(f'/inventarios/{cid}/cerrar', 'logistica')[1]
        self.assertIn('No encontrados (1)', html)
        self.assertIn('Por ajustar (3)', html)
        self.assertEqual(self.historial(perdida)[-1][0], 'inventario')
        self.assertIn('ya se cerró', self.contar(cid, 'PF1')['error'])
        with app.app_context():  # nada cambia hasta aplicar
            self.assertEqual(db.session.get(PatBien, movida).ubicacion_id, self.otra)
        html = self.enviar(f'/inventarios/{cid}/ajustar', 'logistica',
                           detalle=[self.fila(laptop)[0], self.fila(movida)[0], self.fila(perdida)[0]])[1]
        self.assertIn('Se aplicaron 2 ajuste(s)', html)
        self.assertIn('Por ajustar (1)', html)
        with app.app_context():
            self.assertEqual(db.session.get(PatBien, movida).ubicacion_id, self.sede)
            self.assertEqual(db.session.get(PatBien, laptop).condicion, 'Malo')
            self.assertEqual(db.session.get(PatBien, ajena).ubicacion_id, self.lejos)
        self.assertEqual(self.historial(movida)[-1][2][0]['campo'], 'Ubicación')
        # Reporte
        r = self.cliente('logistica').get(f'/patrimonio/inventarios/{cid}/reporte/excel')
        hoja = list(load_workbook(io.BytesIO(r.data))['Detalle'].values)
        self.assertEqual([(f[0], f[2]) for f in hoja[1:]], [
            ('No encontrado', 'Tablet'), ('Encontrado en otro lugar', 'Taladro'),
            ('Encontrado en otro lugar', 'Silla'), ('Encontrado', 'Laptop')])
        self.assertEqual(self.cliente('logistica').get(f'/patrimonio/inventarios/{cid}/reporte/pdf').mimetype, 'application/pdf')

    def test_cambios_durante_el_conteo(self):
        a, b, c = self.crear(), self.crear(nombre='Mouse'), self.crear(nombre='Cable')
        cid, _ = self.abrir(f'u:{self.sede}')
        self.enviar('/movimientos/traslado', 'logistica', bien=a, fecha=date.today().isoformat(), motivo='Uso', ubicacion=self.lejos)
        self.solicitar(b)
        self.resolver('aprobada')
        self.assertIn('dado de baja', self.contar(cid, 'PAT-COM-0002')['error'])
        self.contar(cid, 'PAT-COM-0003')
        self.assertIn('Todo coincide', self.enviar(f'/inventarios/{cid}/cerrar')[1])  # no son faltantes

    def test_ajuste_de_un_bien_que_cambio(self):
        a = self.crear(ubicacion_id=self.lejos)
        cid, _ = self.abrir(f'u:{self.sede}')
        self.contar(cid, 'PAT-COM-0001')
        self.enviar(f'/inventarios/{cid}/cerrar')
        self.enviar('/movimientos/traslado', 'logistica', bien=a, fecha=date.today().isoformat(), motivo='Uso', ubicacion=self.otra)
        self.assertIn('cambiaron después del conteo: PAT-COM-0001',
                      self.enviar(f'/inventarios/{cid}/ajustar', detalle=self.fila(a)[0])[1])
        with app.app_context():
            self.assertEqual(db.session.get(PatBien, a).ubicacion_id, self.otra)

    def test_quitar_y_descartar(self):
        a, ajena = self.crear(), self.crear(ubicacion_id=self.lejos)
        cid, _ = self.abrir(f'u:{self.sede}')
        for n in (1, 2):
            self.contar(cid, f'PAT-COM-000{n}')
        self.assertIn('Solo se descarta', self.enviar(f'/inventarios/{cid}/descartar')[1])
        self.enviar(f'/inventarios/contados/{self.fila(a)[0]}/quitar')
        self.enviar(f'/inventarios/contados/{self.fila(ajena)[0]}/quitar')
        self.assertEqual(self.fila(a)[1:], ('no_encontrado', True))
        self.assertIsNone(self.fila(ajena))
        self.assertIn('Se descartó', self.enviar(f'/inventarios/{cid}/descartar')[1])
        with app.app_context():
            self.assertEqual((PatCampana.query.count(), PatCampanaBien.query.count()), (0, 0))

    def test_paginas_y_acceso(self):
        self.crear()
        self.assertIn('Elige la sede', self.enviar('/inventarios', alcance='x:1')[1])
        cid, html = self.abrir(f'u:{self.sede}')
        self.assertIn('Faltan contar', html)
        c = self.cliente('logistica')
        self.assertIn('Inventario físico abierto', c.get('/patrimonio').get_data(as_text=True))
        self.assertIn('0 de 1 contados', c.get('/patrimonio/inventarios').get_data(as_text=True))
        self.assertEqual(c.get(f'/patrimonio/inventarios/{cid}/reporte/pdf').status_code, 404)
        self.assertEqual(self.cliente('residente').get('/patrimonio/inventarios').status_code, 403)


class DepreciacionTest(InventarioTest):
    """Etapa 16: depreciación en línea recta y valor en libros."""

    def configurar(self, rol='administrador', **datos):
        return self.enviar('/configuracion/depreciacion', rol, **datos)

    def test_calculo_por_meses(self):
        def acumulada(costo, tasa, inicio, mes):
            return str(acumulada_al_mes(Decimal(costo), Decimal(tasa), date(*inicio, 15), date(*mes, 1)))
        self.assertEqual(acumulada('1200', '25', (2025, 1), (2024, 12)), '0.00')
        self.assertEqual(acumulada('1200', '25', (2025, 1), (2025, 1)), '25.00')  # el mes de inicio cuenta
        self.assertEqual(acumulada('1200', '25', (2025, 1), (2025, 12)), '300.00')
        self.assertEqual(acumulada('1200', '25', (2025, 7), (2026, 6)), '300.00')
        self.assertEqual(acumulada('1000', '10', (2025, 1), (2025, 1)), '8.33')
        self.assertEqual(acumulada('1000', '10', (2025, 1), (2034, 12)), '1000')  # sin arrastrar redondeos
        self.assertEqual(acumulada('1200', '25', (2000, 1), (2025, 1)), '1200')  # nunca más que el costo
        self.assertEqual(acumulada('1200', '0', (2000, 1), (2025, 1)), '0.00')
        self.assertEqual(mes_siguiente(date(2025, 12, 1)), date(2026, 1, 1))
        self.assertEqual(mes_siguiente(date(2025, 11, 1)), date(2025, 12, 1))

    def test_configuracion(self):
        self.assertEqual(self.configurar('residente', minimo='1')[0], 403)
        self.assertIn('Se guardó', self.configurar('logistica', minimo='1')[1])
        for malo in ({f'tasa_{self.com}': '101'}, {f'tasa_{self.com}': '-1'}, {f'tasa_{self.com}': 'x'},
                     {f'tasa_{self.com}': 'nan'}, {'minimo': '-5'}):
            self.assertIn('No se guardó', self.configurar(**malo)[1])
        html = self.configurar(**{f'tasa_{self.com}': '25', f'tasa_{self.mob}': '', 'minimo': '500'})[1]
        self.assertIn('Se guardó la configuración', html)
        self.assertIn('value="25.00"', html)
        with app.app_context():
            self.assertEqual(db.session.get(PatCategoria, self.com).tasa, Decimal('25'))
            self.assertIsNone(db.session.get(PatCategoria, self.mob).tasa)
            self.assertEqual(PatDepreciacion.query.one().minimo, Decimal('500'))
        self.configurar(minimo='')  # las categorías que no vienen no se tocan
        with app.app_context():
            self.assertEqual(db.session.get(PatCategoria, self.com).tasa, Decimal('25'))

    def test_reporte(self):
        self.configurar(**{f'tasa_{self.com}': '25', 'minimo': '500'})
        self.crear(costo='4800', fecha_compra='2024-07-10')
        self.crear(nombre='Proyector', costo='1200', fecha_compra='2024-01-05', fecha_uso='2025-03-01')
        self.crear(nombre='Mouse', costo='50', fecha_compra='2024-01-05')
        self.crear(nombre='Tablet', fecha_compra='2024-01-05')
        self.crear(nombre='Monitor', costo='900')
        self.crear(nombre='Silla', categoria_id=self.mob, costo='600', fecha_compra='2024-01-05')
        detalle, resumen, _ = self.libro(tipo='depreciacion', mes='2025-06')
        filas = {f['Bien']: f for f in (dict(zip(detalle[0], x)) for x in detalle[1:])}
        self.assertEqual(set(filas), {'Laptop', 'Proyector'})
        montos = ('Depreciación anterior (S/)', 'Depreciación del año (S/)', 'Depreciación acumulada (S/)', 'Valor en libros (S/)')
        self.assertEqual([filas['Laptop'][m] for m in montos], [600, 600, 1200, 3600])
        self.assertEqual([filas['Proyector'][m] for m in montos], [0, 100, 100, 1100])
        self.assertEqual(resumen[-1], ('Total', 2, 6000, 0, 600, 700, 1300, 4700))
        for texto in ('1 bien sin costo registrado', '1 bien sin fecha', '1 bien con una categoría sin tasa', '1 bien por debajo'):
            self.assertIn(texto, resumen[3][0])
        html = self.pedir('', tipo='depreciacion', mes='2025-06').get_data(as_text=True)
        self.assertIn('S/ 4,700.00', html)
        self.assertIn('Al cierre de', html)
        self.assertEqual(self.pedir('/pdf', tipo='depreciacion', mes='2025-06').mimetype, 'application/pdf')
        # Antes del inicio de uso no figura
        self.assertEqual(self.libro(tipo='depreciacion', mes='2025-01')[1][-1][1], 1)
        for mes in ('2999-01', 'x', '2025-13'):  # un mes inválido o futuro usa el actual
            self.assertEqual(self.pedir('', tipo='depreciacion', mes=mes).status_code, 200)

    def test_bajas(self):
        self.configurar(**{f'tasa_{self.com}': '25'})
        bid = self.crear(costo='4800', fecha_compra='2024-07-10')
        self.solicitar(bid)
        self.resolver('aprobada')
        self.assertIn('Todavía no hay bienes que se puedan depreciar', self.pedir('', tipo='depreciacion').get_data(as_text=True))
        self.assertEqual(self.libro(tipo='depreciacion', mes='2024-12')[1][-1][1], 1)  # entonces sí se tenía
        self.assertIn('Depreciado: S/', self.cliente('logistica').get(f'/patrimonio/bienes/{bid}').get_data(as_text=True))

    def test_ficha_y_fecha_de_uso(self):
        bid = self.crear(costo='4800', fecha_compra='2024-07-10')
        ver = lambda: self.cliente('logistica').get(f'/patrimonio/bienes/{bid}').get_data(as_text=True)
        self.assertIn('Bien con una categoría sin tasa', ver())
        self.configurar(**{f'tasa_{self.com}': '10'})
        self.assertIn('(10 % al año)', ver())
        self.assertIn('no puede ser anterior a la compra', self.editar(bid, costo='4800', fecha_compra='2024-07-10', fecha_uso='2024-07-09'))
        self.editar(bid, costo='4800', fecha_compra='2024-07-10', fecha_uso='2024-09-01')
        self.assertIn('01/09/2024', ver())
        self.assertEqual(self.historial(bid)[-1][2][0]['campo'], 'Inicio de uso')



# OcsTest y BoletaCompartidaTest reutilizan la preparación y las ayudas de PatrimonioTest, pero no repiten sus pruebas
for _nombre in [n for n in vars(PatrimonioTest) if n.startswith('test_')]:
    setattr(OcsTest, _nombre, None)
    setattr(BoletaCompartidaTest, _nombre, None)
    setattr(ExploradorTest, _nombre, None)
    setattr(EntregaTest, _nombre, None)
for _clase in (DepreciacionTest, InventarioTest, MantenimientoTest, ReporteTest, MovimientoTest, BajaTest, RedTest, PerifericosTest):  # primero las que heredan de otra
    for _nombre in [n for n in dir(_clase.__mro__[1]) if n.startswith('test_') and n not in vars(_clase)]:
        setattr(_clase, _nombre, None)

if __name__ == '__main__':
    unittest.main()
