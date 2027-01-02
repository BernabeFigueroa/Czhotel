import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np

from chezz_detector.almacen import Almacen
from chezz_detector.estadias import Tiempos
from chezz_detector.estado import Estado, Lectura
from chezz_detector.fuentes import Imagen
from chezz_detector.posicion import Posicion, Vigia
from chezz_detector.sincronizador import Sincronizador, Tablero
from chezz_detector.vigilante import Vigilante

INICIO = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
COCHERAS = {1: [(0.1, 0.3), (0.4, 0.3), (0.4, 0.6), (0.1, 0.6)], 2: [(0.5, 0.3), (0.8, 0.3), (0.8, 0.6), (0.5, 0.6)]}


def dibujar(semilla):
    """Un frente con formas al azar. Otra semilla hace de otra luz: no se parecen."""
    azar = np.random.default_rng(semilla)
    pixeles = np.full((540, 960, 3), 90, np.uint8)
    for _ in range(140):
        x, y, ancho, alto = (int(v) for v in azar.integers((0, 100, 10, 10), (940, 400, 90, 60)))
        cv2.rectangle(pixeles, (x, y), (x + ancho, y + alto), tuple(int(v) for v in azar.integers(20, 235, 3)), -1)
    return pixeles


def correr(pixeles, dx, dy):
    return cv2.warpAffine(pixeles, np.float32([[1, 0, dx], [0, 1, dy]]), (960, 540), borderMode=cv2.BORDER_REPLICATE)


DIA, NOCHE = dibujar(1), dibujar(2)


class PosicionTest(unittest.TestCase):
    def setUp(self):
        temporal = tempfile.TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        self.carpeta = Path(temporal.name)
        self.ahora = INICIO
        self.abrir()

    def abrir(self, cocheras=COCHERAS):
        self.vigia = Vigia(self.carpeta / "A.npz", cocheras)

    def ver(self, pixeles, minutos):
        for _ in range(round(minutos * 2)):
            self.ahora += timedelta(seconds=30)
            self.vigia.revisar(Imagen(momento=self.ahora, pixeles=pixeles))
        return self.vigia.posicion

    def test_movida_se_avisa_y_se_deja_de_leer(self):
        self.assertEqual(self.ver(DIA, 2), Posicion.BIEN)
        movida = correr(DIA, 16, 0)
        self.assertEqual(self.ver(movida, 1), Posicion.BIEN)  # todavía no se confirma...
        self.assertFalse(self.vigia.confiable)                # ...pero ya no se le cree
        self.assertEqual(self.ver(movida, 3), Posicion.MOVIDA)
        self.assertEqual(self.vigia.desde, INICIO + timedelta(minutes=2.5))
        self.assertEqual(self.ver(DIA, 0.5), Posicion.BIEN)
        self.assertTrue(self.vigia.confiable)

    def test_un_temblor_no_es_un_movimiento(self):
        self.ver(DIA, 1)
        for dx, dy in ((3, 0), (-3, 2), (0, -2)):
            self.assertEqual(self.ver(correr(DIA, dx, dy), 5), Posicion.BIEN)
            self.assertTrue(self.vigia.confiable)

    def test_aprende_cada_luz_y_la_recuerda_tras_un_reinicio(self):
        self.ver(DIA, 2)
        self.assertEqual(self.ver(NOCHE, 60), Posicion.BIEN)
        self.abrir()
        self.ver(NOCHE, 1)
        self.assertEqual(self.ver(correr(NOCHE, 0, 12), 4), Posicion.MOVIDA)
        self.assertEqual(self.ver(NOCHE, 1), Posicion.BIEN)

    def test_girada_del_todo_a_una_hora_conocida(self):
        self.ver(DIA, 2)
        self.ahora += timedelta(hours=24)
        self.assertEqual(self.ver(NOCHE, 29), Posicion.BIEN)
        self.assertEqual(self.ver(NOCHE, 3), Posicion.DISTINTA)
        self.assertTrue(self.vigia.confiable)  # no es seguro que se haya movido: se avisa y se sigue
        self.ahora += timedelta(hours=24)
        self.assertEqual(self.ver(NOCHE, 1), Posicion.BIEN)  # quedó así

    def test_con_marcas_nuevas_la_vista_actual_es_la_correcta(self):
        self.ver(DIA, 2)
        movida = correr(DIA, 30, 10)
        self.assertEqual(self.ver(movida, 4), Posicion.MOVIDA)
        self.abrir(COCHERAS | {3: COCHERAS[1]})
        self.assertEqual(self.ver(movida, 5), Posicion.BIEN)

    def test_archivo_danado_o_imagen_vacia_no_frenan_nada(self):
        (self.carpeta / "A.npz").write_bytes(b"roto")
        with self.assertLogs("chezz_detector.posicion", "WARNING"):
            self.abrir()
        self.assertEqual(self.ver(np.zeros((540, 960, 3), np.uint8), 5), Posicion.BIEN)
        self.assertEqual(self.ver(DIA, 1), Posicion.BIEN)

    def test_con_la_camara_movida_no_se_abre_ni_se_cierra_ningun_turno(self):
        class Analizador:
            estado = Estado.LIBRE

            def procesar(self, imagen, abiertas=()):
                return {h: Lectura(imagen.momento, self.estado, "", None) for h in COCHERAS}

        almacen, analizador, tablero = Almacen(self.carpeta / "a.db"), Analizador(), Tablero({"A": (1, 2)})
        self.addCleanup(almacen.cerrar)
        vigilante = Vigilante("A", COCHERAS, analizador, almacen, Tiempos(), None, tablero, self.vigia)
        enviados = []
        envio = Sincronizador(self.carpeta / "a.db", tablero, enviados.append, reloj=lambda: self.ahora)

        def pasar(pixeles, estado, minutos):
            analizador.estado = estado
            for _ in range(round(minutos * 12)):
                self.ahora += timedelta(seconds=5)
                vigilante.procesar(Imagen(momento=self.ahora, pixeles=pixeles))
            self.assertTrue(envio.intentar(almacen))
            return enviados[-1]["camaras"][0]["posicion"]

        self.assertIsNone(pasar(DIA, Estado.LIBRE, 2))
        self.assertEqual(pasar(correr(DIA, 16, 0), Estado.OCUPADA, 10)["estado"], "movida")
        self.assertEqual(almacen.ultimas(5), [])
        self.assertIsNone(pasar(DIA, Estado.OCUPADA, 7))
        self.assertEqual(len(almacen.ultimas(5)), 2)
        pasar(correr(DIA, 16, 0), Estado.LIBRE, 10)
        self.assertTrue(all(e.fin is None for e in almacen.ultimas(5)))


if __name__ == "__main__":
    unittest.main()
