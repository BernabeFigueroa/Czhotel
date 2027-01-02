import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import numpy as np

from chezz_detector import archivos, cortina, muestras
from chezz_detector.almacen import Almacen
from chezz_detector.estadias import Tiempos
from chezz_detector.estado import Estado, Lectura
from chezz_detector.fuentes import Imagen
from chezz_detector.vigilante import Vigilante

INICIO = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
COCHERAS = {10: [(0.25, 0.1), (0.75, 0.1), (0.75, 0.9), (0.25, 0.9)]}
PIXELES = np.random.default_rng(1).integers(0, 255, (200, 200, 3), np.uint8)


class MuestrasTest(unittest.TestCase):
    def setUp(self):
        temporal = tempfile.TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        self.carpeta = Path(temporal.name) / "muestras"
        self.ahora = INICIO
        self.muestrario = muestras.Muestrario(self.carpeta, COCHERAS, muestras.iniciar(self.carpeta, INICIO))

    def pasar(self, minutos, estado=Estado.LIBRE, tapado=0.2, vehiculo=None):
        for _ in range(round(minutos * 12)):
            self.ahora += timedelta(seconds=5)
            self.muestrario.mirar(Imagen(momento=self.ahora, pixeles=PIXELES),
                                  {10: Lectura(self.ahora, estado, "", tapado, vehiculo)})

    def guardadas(self, motivo="*"):
        return sorted(self.carpeta.rglob(f"*_{motivo}_*.jpg"))

    def test_sin_novedades_guarda_una_cada_20_minutos(self):
        self.pasar(61)
        self.assertEqual(len(self.guardadas()), 4)

    def test_guarda_al_cambiar_y_anota_lo_que_leyo(self):
        self.pasar(3)
        self.pasar(3, Estado.OCUPADA, 0.957, "auto")
        [foto] = self.guardadas("cambio")
        self.assertRegex(foto.name, r"^\d\d-\d\d-\d\d_cambio_ocupada_096_auto\.jpg$")
        self.assertEqual(foto.parent.parent.name, "HAB10")
        # Cochera de 100x160 píxeles, con su margen.
        self.assertEqual(archivos.leer_imagen(foto).shape, (197, 123, 3))

    def test_las_dudas_se_guardan_mas_seguido(self):
        self.pasar(1)
        self.pasar(31, Estado.DESCONOCIDO, None)
        self.assertEqual(len(self.guardadas("duda")), 6)
        self.pasar(31, Estado.OCUPADA, 0.55)
        self.assertEqual(len(self.guardadas("duda")), 12)

    def test_si_titila_no_guarda_cada_imagen(self):
        for _ in range(60):
            self.pasar(1 / 12, Estado.OCUPADA, 0.9)
            self.pasar(1 / 12, Estado.LIBRE, 0.2)
        self.assertLessEqual(len(self.guardadas()), 11)

    def test_dura_una_semana_aunque_se_reinicie(self):
        self.assertEqual(muestras.iniciar(self.carpeta, INICIO + timedelta(days=3)), INICIO + timedelta(days=7))
        self.ahora = INICIO + timedelta(days=7)
        self.pasar(30)
        self.assertEqual(self.guardadas(), [])
        (self.carpeta / "desde.txt").write_text("roto", encoding="ascii")
        with self.assertLogs("chezz_detector.muestras", "WARNING"):
            self.assertEqual(muestras.iniciar(self.carpeta, INICIO), INICIO)

    def test_con_poco_disco_no_guarda(self):
        with mock.patch.object(muestras.shutil, "disk_usage", return_value=mock.Mock(free=10 ** 9)):
            self.pasar(30)
        self.assertEqual(self.guardadas(), [])

    def test_si_falla_el_disco_el_turno_se_registra_igual(self):
        class Analizador:
            def procesar(self, imagen, abiertas=()):
                return {10: Lectura(imagen.momento, Estado.OCUPADA, "", 0.95)}

        almacen = Almacen(":memory:")
        self.addCleanup(almacen.cerrar)
        vigilante = Vigilante("A", COCHERAS, Analizador(), almacen, Tiempos(), None, muestrario=self.muestrario)
        with mock.patch.object(muestras.archivos, "guardar_jpg", side_effect=OSError("disco")) as guardar, \
                self.assertLogs("chezz_detector.muestras", "ERROR"):
            for _ in range(80):
                self.ahora += timedelta(seconds=5)
                vigilante.procesar(Imagen(momento=self.ahora, pixeles=PIXELES))
        self.assertEqual(guardar.call_count, 1)  # no reintenta con cada imagen
        self.assertEqual(len(almacen.ultimas(5)), 1)

    def test_el_recorte_alcanza_para_volver_a_medir(self):
        """Con las marcas y el tamaño de la imagen se reconstruye dónde estaba la cochera."""
        self.assertAlmostEqual(cortina._nitidez(PIXELES, COCHERAS[10]), cortina._nitidez(
            muestras._recortar(PIXELES, COCHERAS[10]),
            [((x * 200 - 38) / 123, (y * 200 - 1) / 197) for x, y in COCHERAS[10]]), delta=0.01)


if __name__ == "__main__":
    unittest.main()
