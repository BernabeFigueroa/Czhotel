import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import numpy as np

from chezz_detector import config
from chezz_detector.almacen import Almacen
from chezz_detector.estadias import Tiempos
from chezz_detector.estado import Estado, Lectura
from chezz_detector.fuentes import Imagen
from chezz_detector.registro import FormatoSinClaves
from chezz_detector.sincronizador import LOTE, ErrorEnvio, Sincronizador, Sistema, Tablero
from chezz_detector.vigilante import Vigilante

O, L, D = Estado.OCUPADA, Estado.LIBRE, Estado.DESCONOCIDO
INICIO = datetime(2026, 12, 29, 20, tzinfo=timezone.utc)
CLAVE = "x" * 40


class AnalizadorFalso:
    estado = L

    def procesar(self, imagen, abiertas=()):
        return {5: Lectura(imagen.momento, self.estado, "", None, persona=self.estado is Estado.REVISAR)}


class EnvioTest(unittest.TestCase):
    def setUp(self):
        temporal = tempfile.TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        base = Path(temporal.name) / "detector.db"
        self.fotos = Path(temporal.name) / "fotos"
        self.almacen = Almacen(base)
        self.addCleanup(self.almacen.cerrar)
        self.tablero = Tablero({"A": (5,)})
        self.analizador = AnalizadorFalso()
        cochera = {5: [(0.2, 0.2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8)]}
        self.vigilante = Vigilante("A", cochera, self.analizador, self.almacen, Tiempos(), self.fotos, self.tablero)
        self.ahora = INICIO
        self.recibidos = []
        self.fotos_recibidas = []
        self.internet = True
        self.envio = Sincronizador(base, self.tablero, self.recibir, self.recibir_foto, self.fotos, lambda: self.ahora)

    def recibir(self, datos):
        if not self.internet:
            raise ErrorEnvio("sin conexión")
        self.recibidos.append(json.loads(json.dumps(datos)))

    def recibir_foto(self, estadia_id, cual, jpg):
        if not self.internet:
            raise ErrorEnvio("sin conexión")
        if self.rechazo:
            raise ErrorEnvio("rechazada", self.rechazo)
        self.fotos_recibidas.append((estadia_id, cual, jpg[:2]))

    rechazo = None

    def pasar(self, estado, minutos):
        self.analizador.estado = estado
        fin = self.ahora + timedelta(minutes=minutos)
        while self.ahora < fin:
            self.vigilante.procesar(Imagen(self.ahora, np.zeros((20, 20, 3), np.uint8)))
            self.ahora += timedelta(seconds=2.5)

    def enviar(self):
        self.assertTrue(self.envio.intentar(self.almacen))
        return self.recibidos[-1]

    def test_avisa_la_entrada_sin_esperar_la_confirmacion(self):
        self.pasar(L, 1)
        self.assertEqual(self.enviar()["estados"], [{"habitacion": 5, "desde": None}])
        self.tablero.cambio.clear()
        self.pasar(O, 0.1)
        self.assertTrue(self.tablero.cambio.is_set())
        datos = self.enviar()
        self.assertEqual(datos["estados"][0]["desde"], (INICIO + timedelta(minutes=1)).isoformat())
        self.assertEqual(datos["estadias"], [])

    def test_no_informa_estado_sin_imagen_util(self):
        self.pasar(O, 6)
        self.pasar(D, 2)
        self.assertEqual(self.enviar()["estados"], [])

    def test_corte_de_internet_envia_todo_una_vez(self):
        self.internet = False
        for _ in range(2):
            self.pasar(L, 5)
            self.pasar(O, 10)
            with self.assertLogs("chezz_detector.sincronizador") if not self.envio._fallando else self.subTest():
                self.assertFalse(self.envio.intentar(self.almacen))
        self.internet = True
        self.pasar(L, 5)
        self.assertEqual(len(self.enviar()["estadias"]), 2)
        self.assertEqual(self.enviar()["estadias"], [])

    def test_envia_cada_foto_una_vez(self):
        self.pasar(L, 1)
        self.pasar(O, 6)
        self.enviar()
        self.assertEqual(self.fotos_recibidas, [])  # hay un cambio sin atender: va primero
        for _ in range(2):
            self.tablero.cambio.clear()
            self.enviar()
        self.pasar(L, 4)
        self.enviar()
        self.tablero.cambio.clear()
        self.enviar()
        estadia = self.almacen.ultimas(1)[0].id
        self.assertEqual(self.fotos_recibidas, [(estadia, "inicio", b"\xff\xd8"), (estadia, "fin", b"\xff\xd8")])

    def test_envia_la_foto_de_la_persona_aunque_se_haya_borrado_una_estadia(self):
        self.pasar(L, 1)
        self.pasar(O, 6)
        self.pasar(L, 4)
        self.pasar(Estado.REVISAR, 1)
        rechazadas = []

        def recibir(dato_id, cual, jpg):
            if cual != "aviso":
                rechazadas.append(cual)
                raise ErrorEnvio("no existe", 409)  # se borró a mano en el sistema
            self.fotos_recibidas.append(dato_id)

        self.envio._enviar_foto = recibir
        self.tablero.cambio.clear()
        with self.assertLogs("chezz_detector.sincronizador", "ERROR"):
            self.enviar()
        self.assertEqual(rechazadas, ["inicio", "fin"])
        self.assertEqual(self.fotos_recibidas, [self.almacen.avisos_sin_explicar(1)[0].id])
        self.assertEqual(self.almacen.fotos_pendientes(), [])

    def test_foto_rechazada_o_borrada_no_traba_el_envio(self):
        self.pasar(L, 1)
        self.pasar(O, 6)
        self.tablero.cambio.clear()
        self.rechazo = 500
        with self.assertLogs("chezz_detector.sincronizador", "WARNING"):
            self.assertFalse(self.envio.intentar(self.almacen))
        self.assertEqual(len(self.almacen.fotos_pendientes()), 1)
        self.rechazo = 400
        with self.assertLogs("chezz_detector.sincronizador", "ERROR"):
            self.enviar()
        self.assertEqual(self.almacen.fotos_pendientes(), [])
        self.pasar(L, 4)
        self.tablero.cambio.clear()
        for foto in self.fotos.glob("*.jpg"):
            foto.unlink()
        self.enviar()
        self.assertEqual(self.almacen.fotos_pendientes(), [])

    def test_informa_desde_cuando_hay_imagen_sin_cortes(self):
        self.pasar(L, 2)
        self.ahora += timedelta(minutes=10)
        corte = self.ahora
        self.pasar(L, 2)
        self.assertEqual(self.enviar()["camaras"][0]["imagenDesde"], corte.isoformat())

    def test_lo_que_cambia_durante_el_envio_se_vuelve_a_enviar(self):
        self.pasar(O, 6)
        original = self.recibir

        def lento(datos):
            self.envio._enviar = original
            self.pasar(L, 4)
            original(datos)

        self.envio._enviar = lento
        self.assertIsNone(self.enviar()["estadias"][0]["fin"])
        self.assertIsNotNone(self.enviar()["estadias"][0]["fin"])

    def test_el_estado_va_solo_con_el_ultimo_lote(self):
        for _ in range(LOTE + 1):
            self.pasar(O, 5.1)
            self.pasar(L, 3.1)
        self.enviar()
        self.assertEqual([(len(r["estadias"]), len(r["estados"])) for r in self.recibidos], [(LOTE, 0), (1, 1)])


class HttpTest(unittest.TestCase):
    def setUp(self):
        prueba = self
        self.codigo, self.pedidos = 200, []

        class Servidor(BaseHTTPRequestHandler):
            def do_POST(self):
                cuerpo = self.rfile.read(int(self.headers["Content-Length"]))
                prueba.pedidos.append((self.path, self.headers["Authorization"], cuerpo))
                self.send_response(prueba.codigo)
                self.send_header("Location", "/otro")
                self.end_headers()
                self.wfile.write(b'{"success": true}')

            do_GET = do_PUT = do_POST

            def log_message(self, *args):
                pass

        servidor = HTTPServer(("127.0.0.1", 0), Servidor)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        self.sistema = Sistema(f"http://127.0.0.1:{servidor.server_port}", CLAVE)

    def test_envia_con_su_clave(self):
        self.sistema.enviar({"a": 1})
        self.sistema.enviar_foto("id", "fin", b"jpg")
        self.assertEqual(self.pedidos, [("/api/detector/sync", f"Bearer {CLAVE}", b'{"a": 1}'),
                                        ("/api/detector/fotos/id/fin", f"Bearer {CLAVE}", b"jpg")])

    def test_errores_sin_mostrar_la_clave_ni_seguir_redirecciones(self):
        for codigo in (302, 401, 404, 500):
            with self.subTest(codigo):
                self.codigo, self.pedidos = codigo, []
                with self.assertRaises(ErrorEnvio) as contexto:
                    self.sistema.enviar({})
                self.assertNotIn(CLAVE, str(contexto.exception))
                self.assertEqual(len(self.pedidos), 1)

    def test_sin_conexion(self):
        with self.assertRaises(ErrorEnvio):
            Sistema("http://127.0.0.1:1", CLAVE).enviar({})


class ConfiguracionTest(unittest.TestCase):
    def cfg(self, **entorno):
        return config.Config(Path("."), 2.5, 15, (), entorno)

    def test_exige_conexion_cifrada_y_los_dos_datos(self):
        self.assertIsNone(self.cfg().sistema())
        self.assertEqual(self.cfg(SISTEMA_URL="https://x.com/", DETECTOR_TOKEN=CLAVE).sistema(), ("https://x.com", CLAVE))
        for malo in ({"SISTEMA_URL": "http://x.com", "DETECTOR_TOKEN": CLAVE}, {"SISTEMA_URL": "https://x.com"}):
            with self.subTest(malo), self.assertRaises(config.ErrorConfig):
                self.cfg(**malo).sistema()

    def test_la_clave_se_oculta_en_los_registros(self):
        import logging
        secretos = self.cfg(DETECTOR_TOKEN=CLAVE).secretos()
        texto = FormatoSinClaves(secretos).format(logging.LogRecord("a", 20, "", 0, f"t {CLAVE}", None, None))
        self.assertNotIn(CLAVE, texto)


if __name__ == "__main__":
    unittest.main()
