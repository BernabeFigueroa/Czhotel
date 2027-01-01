import json
import logging
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

from chezz_detector import __main__ as cli
from chezz_detector import archivos, cocheras, config, fuentes
from chezz_detector.marcador import Marcador
from chezz_detector.registro import FormatoSinClaves

CUADRADO = [(0.1, 0.1), (0.4, 0.1), (0.4, 0.4), (0.1, 0.4)]
URL = "rtsp://{usuario}:{clave}@{host}:{puerto}/Streaming/Channels/301"


class ConCarpeta(unittest.TestCase):
    def setUp(self):
        temporal = tempfile.TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        # Ruta con caracteres especiales, como la de este proyecto.
        self.datos = Path(temporal.name) / "¿ñandú"
        self.datos.mkdir()
        entorno = mock.patch.dict(os.environ)
        entorno.start()
        self.addCleanup(entorno.stop)
        for variable in config.VARIABLES_URL.values():
            os.environ.pop(variable, None)

    def escribir(self, clave="secreta", **cambios):
        camara = {"id": "A3", "habitaciones": [1, 2, 3, 4], "url": URL, **cambios}
        (self.datos / "camaras.json").write_text(json.dumps({"camaras": [camara]}), encoding="utf-8")
        (self.datos / ".env").write_text(
            f"NVR_HOST=192.0.2.1\nNVR_PUERTO=554\nNVR_USUARIO=lector\nNVR_CLAVE='{clave}'\n", encoding="utf-8")


class ConfigTest(ConCarpeta):
    def test_clave_con_simbolos_se_codifica(self):
        self.escribir(clave="a@b:c/#1")
        cfg = config.cargar(self.datos)
        self.assertEqual(cfg.url(cfg.camara("A3")),
                         "rtsp://lector:a%40b%3Ac%2F%231@192.0.2.1:554/Streaming/Channels/301")

    def test_rechaza_configuraciones_invalidas(self):
        for cambios in ({"url": "rtsp://admin:1234@192.0.2.1/x"}, {"url": "http://x"}, {"url": "rtsp://{otro}/x"},
                        {"id": "../fuera"}, {"habitaciones": []}, {"habitaciones": [1, 1]}):
            with self.subTest(cambios), self.assertRaises(config.ErrorConfig):
                self.escribir(**cambios)
                config.cargar(self.datos)

    def test_avisa_que_dato_falta(self):
        self.escribir()
        (self.datos / ".env").write_text("NVR_HOST=192.0.2.1\n", encoding="utf-8")
        cfg = config.cargar(self.datos)
        with self.assertRaisesRegex(config.ErrorConfig, "NVR_USUARIO"):
            cfg.url(cfg.camara("A3"))

    def test_preparar_no_pisa_lo_existente(self):
        self.escribir()
        antes = (self.datos / ".env").read_bytes()
        cli.preparar(self.datos)
        self.assertEqual((self.datos / ".env").read_bytes(), antes)

    def test_los_ejemplos_del_repo_son_validos(self):
        cli.preparar(self.datos)
        self.assertEqual(config.cargar(self.datos).camara("A3").habitaciones, (1, 2, 3, 4))


class RegistroTest(ConCarpeta):
    def test_oculta_la_clave_tambien_en_errores(self):
        self.escribir(clave="a@b")
        cfg = config.cargar(self.datos)
        try:
            raise RuntimeError(cfg.url(cfg.camara("A3")))
        except RuntimeError as error:
            fila = logging.LogRecord("x", logging.ERROR, "", 0, "clave a@b", (),
                                     (type(error), error, error.__traceback__))
        texto = FormatoSinClaves(cfg.secretos()).format(fila)
        self.assertNotIn("a@b", texto)
        self.assertNotIn("a%40b", texto)
        self.assertIn("***", texto)


class ClaveRechazadaTest(ConCarpeta):
    def test_la_consola_y_el_registro_no_muestran_la_clave(self):
        servidor = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(servidor.close)
        pedidos = []

        def atender():
            while True:
                try:
                    conexion, _ = servidor.accept()
                except OSError:
                    return
                with conexion:
                    while datos := conexion.recv(4096):
                        pedidos.append(datos)
                        cseq = next(x for x in datos.split(b"\r\n") if x.lower().startswith(b"cseq"))
                        conexion.sendall(b"RTSP/1.0 401 Unauthorized\r\n" + cseq + b"\r\n\r\n")

        threading.Thread(target=atender, daemon=True).start()
        self.escribir(clave="Clave@Prueba9")
        env = {**os.environ, "NVR_HOST": "127.0.0.1", "NVR_PUERTO": str(servidor.getsockname()[1]),
               "PYTHONIOENCODING": "utf-8"}
        proceso = subprocess.run(
            [sys.executable, "-m", "chezz_detector", "--datos", str(self.datos), "probar", "--camara", "A3"],
            cwd=Path(__file__).parent.parent, env=env, capture_output=True, timeout=40)
        salida = (proceso.stdout + proceso.stderr).decode("utf-8", "replace")
        salida += (self.datos / "logs" / "detector.log").read_text(encoding="utf-8")
        self.assertEqual(proceso.returncode, 1)
        self.assertTrue(pedidos)
        self.assertIn("sin imagen", salida)
        self.assertNotIn("Clave@Prueba9", salida)
        self.assertNotIn("Clave%40Prueba9", salida)


class CapturaFalsa:
    def __init__(self, cuadros, abre=True):
        self.cuadros, self.abre, self.liberada = cuadros, abre, False

    def isOpened(self):
        return self.abre

    def grab(self):
        self.cuadros -= 1
        return self.cuadros >= 0

    def retrieve(self):
        return True, np.zeros((4, 4, 3), np.uint8)

    def release(self):
        self.liberada = True


class FuentesTest(unittest.TestCase):
    def test_se_reconecta_tras_corte_y_tras_no_poder_abrir(self):
        capturas = [CapturaFalsa(2), CapturaFalsa(0, abre=False), CapturaFalsa(2)]
        pendientes = iter(capturas)
        detener = threading.Event()
        recibidas = []
        with self.assertLogs("chezz_detector.fuentes") as registro:
            for imagen in fuentes.imagenes_camara("A3", "x", 0, detener, abrir=lambda _: next(pendientes),
                                                  espera_inicial=0.001):
                recibidas.append(imagen)
                if len(recibidas) == 4:
                    detener.set()
        self.assertEqual(len(recibidas), 4)
        self.assertTrue(all(c.liberada for c in capturas))
        self.assertEqual(sum("sin imagen" in linea for linea in registro.output), 2)

    def test_respeta_el_intervalo_sin_dejar_de_leer(self):
        tiempo = iter(np.arange(0, 1000, 0.5))
        captura = CapturaFalsa(40)
        detener = threading.Event()
        cantidad = 0
        generador = fuentes.imagenes_camara("A3", "x", 5, detener, abrir=lambda _: captura,
                                            reloj=lambda: float(next(tiempo)), espera_inicial=0.001)
        for _ in generador:
            cantidad += 1
            if cantidad == 3:
                detener.set()
        self.assertGreater(40 - captura.cuadros, 15)


def crear_video(archivo, segundos=10, fps=10):
    salida = cv2.VideoWriter(str(archivo), cv2.VideoWriter_fourcc(*"mp4v"), fps, (320, 180))
    assert salida.isOpened()
    for i in range(segundos * fps):
        salida.write(np.full((180, 320, 3), 50 + i, np.uint8))
    salida.release()


class VideoTest(ConCarpeta):
    def setUp(self):
        super().setUp()
        self.video = self.datos.parent / "prueba.mp4"
        crear_video(self.video)

    def test_hora_segun_posicion_del_video(self):
        inicio = datetime(2026, 12, 29, 23, 59, 55, tzinfo=timezone.utc)
        momentos = [i.momento - inicio for i in fuentes.imagenes_video(self.video, 2.5, inicio)]
        self.assertEqual(momentos, [timedelta(seconds=s) for s in (0, 2.5, 5, 7.5)])

    def test_video_inexistente(self):
        with self.assertRaises(fuentes.ErrorFuente):
            next(fuentes.imagenes_video(self.datos / "no.mp4", 1, datetime.now(timezone.utc)))

    def test_capturar_guarda_solo_el_interior_de_las_cocheras(self):
        self.escribir()
        cocheras.guardar(self.datos / "cocheras.json", "A3", {1: CUADRADO})
        self.addCleanup(self._cerrar_registro)
        self.assertEqual(cli.main(["--datos", str(self.datos), "capturar", "--camara", "A3",
                                   "--video", str(self.video)]), 0)
        fotos = sorted((self.datos / "imagenes" / "A3").rglob("*.jpg"))
        self.assertEqual(len(fotos), 4)
        pixeles = archivos.leer_imagen(fotos[0])
        self.assertGreater(pixeles[45, 80].mean(), 30)
        self.assertLess(pixeles[150, 280].mean(), 5)

    @staticmethod
    def _cerrar_registro():
        for salida in logging.getLogger().handlers[:]:
            salida.close()
            logging.getLogger().removeHandler(salida)


class CocherasTest(ConCarpeta):
    def test_guardar_conserva_las_otras_camaras(self):
        archivo = self.datos / "cocheras.json"
        cocheras.guardar(archivo, "A3", {1: CUADRADO})
        cocheras.guardar(archivo, "A4", {5: CUADRADO})
        self.assertEqual(cocheras.cargar(archivo), {"A3": {1: CUADRADO}, "A4": {5: CUADRADO}})

    def test_poligonos_invalidos(self):
        for puntos in ([(0, 0), (1, 1)], [(0, 0), (1, 1), (1, 0), (0, 1)], [(0, 0), (0.5, 0.5), (1, 1)],
                       [(0, 0), (2, 0), (0, 1)]):
            with self.subTest(puntos):
                self.assertIsNotNone(cocheras.error_poligono(puntos))
        self.assertIsNone(cocheras.error_poligono(CUADRADO))

    def test_marcador_completo(self):
        m = Marcador((1, 2), {2: CUADRADO})
        m.agregar(0.1, 0.1)
        m.confirmar()
        self.assertEqual((m.habitacion, bool(m.aviso)), (1, True))
        m.agregar(0.9, 0.9)
        m.deshacer()
        for punto in CUADRADO[1:]:
            m.agregar(*punto)
        m.confirmar()
        self.assertEqual(m.habitacion, 2)
        m.confirmar()  # sin puntos nuevos conserva lo que ya estaba
        self.assertTrue(m.terminado)
        self.assertEqual(m.cocheras, {1: CUADRADO, 2: CUADRADO})


class RetencionTest(ConCarpeta):
    def test_borra_solo_imagenes_vencidas(self):
        vieja, nueva, otro = (self.datos / n for n in ("vieja.jpg", "nueva.jpg", "viejo.json"))
        for archivo in (vieja, nueva, otro):
            archivo.write_bytes(b"x")
        hace_16_dias = time.time() - 16 * 86_400
        os.utime(vieja, (hace_16_dias, hace_16_dias))
        os.utime(otro, (hace_16_dias, hace_16_dias))
        self.assertEqual(archivos.borrar_vencidas(self.datos, 15), 1)
        self.assertEqual([a.exists() for a in (vieja, nueva, otro)], [False, True, True])


if __name__ == "__main__":
    unittest.main()
