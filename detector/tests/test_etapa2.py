import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np

from chezz_detector import cortina
from chezz_detector.estado import Analizador, Estado, _partir, decidir
from chezz_detector.fuentes import Imagen
from chezz_detector.marcador import Marcador
from chezz_detector.objetos import DetectorObjetos, Objeto

INICIO = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
COCHERA = [(0.25, 0.1), (0.75, 0.1), (0.75, 0.9), (0.25, 0.9)]
# La cochera en píxeles, para una imagen de 200x200: x 50 a 149, y 20 a 179.
AUTO = Objeto("auto", 0.6, (60, 80, 140, 170))


def dibujar(tapado, tela=(160, 150, 140), fondo=(80, 75, 70), piso=(150, 170, 190), inclinacion=0):
    """Cochera simulada: tela arriba, fondo abajo y piso claro al final."""
    pixeles = np.full((200, 200, 3), 200, np.uint8)
    cv2.rectangle(pixeles, (50, 20), (149, 179), fondo, -1)
    cv2.rectangle(pixeles, (50, 165), (149, 179), piso, -1)
    borde = 20 + tapado * 160
    puntos = [(50, 20), (149, 20), (149, borde + inclinacion / 2), (50, borde - inclinacion / 2)]
    cv2.fillPoly(pixeles, [np.array(puntos).round().astype(np.int32)], tela)
    ruido = np.random.default_rng(1).normal(0, 3, pixeles.shape)
    return np.clip(pixeles + ruido, 0, 255).astype(np.uint8)


class CortinaTest(unittest.TestCase):
    def test_sombra_del_dintel_sobre_la_cortina_baja(self):
        pixeles = dibujar(0.94)
        pixeles[20:31, 50:150] = pixeles[20:31, 50:150] * 0.75
        self.assertGreater(self.medir(pixeles), 0.9)

    def medir(self, pixeles):
        return cortina.medir(pixeles, COCHERA).tapado

    def test_mide_de_dia_y_de_noche(self):
        noche = {"tela": (90, 75, 60), "fondo": (170, 170, 170), "piso": (190, 200, 210)}
        for tapado in (0.12, 0.3, 0.5, 0.72, 0.9):
            for luz in ({}, noche):
                with self.subTest(tapado=tapado, noche=bool(luz)):
                    self.assertAlmostEqual(self.medir(dibujar(tapado, **luz)), tapado, delta=0.05)

    def test_no_depende_del_color(self):
        roja = dibujar(0.72, tela=(40, 40, 190), fondo=(20, 20, 20))
        gris = cv2.cvtColor(cv2.cvtColor(dibujar(0.72), cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        for pixeles in (roja, gris):
            self.assertAlmostEqual(self.medir(pixeles), 0.72, delta=0.05)

    def test_piso_muy_iluminado_no_parece_cortina_baja(self):
        pixeles = dibujar(0.12, tela=(90, 90, 90), fondo=(20, 20, 20), piso=(250, 250, 250))
        self.assertAlmostEqual(self.medir(pixeles), 0.12, delta=0.05)

    def test_cortina_torcida(self):
        self.assertAlmostEqual(self.medir(dibujar(0.75, inclinacion=25)), 0.75, delta=0.08)

    def de_noche(self, tapado, tela_pareja=True):
        """Farol encima: franja de sombra arriba, y la luz se apaga hacia el piso."""
        pixeles = np.full((200, 200, 3), 30, np.uint8).astype(np.float32)
        filas = np.arange(160)
        luz = np.where(filas < 28, 70, 150 - (filas - 28) * 0.55)
        pixeles[20:180, 50:150] = luz[:, None, None] * np.array([1.0, 0.85, 0.7])
        borde = 20 + round(tapado * 160)
        pixeles[borde:180, 50:150] = 175
        if not tela_pareja:  # interior abierto: pared con una lámpara a un costado
            pixeles[48:180, 50:150] = 130
            pixeles[48:180, 50:80] = 240
        ruido = np.random.default_rng(1).normal(0, 3, pixeles.shape)
        return np.clip(pixeles + ruido, 0, 255).astype(np.uint8)

    def test_la_sombra_del_farol_no_es_una_cortina_alta(self):
        for tapado in (0.72, 0.9, 1.0):  # 1.0: llega al piso y no se ve ningún borde
            with self.subTest(tapado):
                self.assertGreaterEqual(self.medir(self.de_noche(tapado)), 0.6)

    def test_lampara_que_esconde_el_borde_de_una_cortina_alta(self):
        """La 18 el 1/1 a las 05:40: la línea más marcada era la del piso."""
        pixeles = np.full((200, 200, 3), 120, np.uint8)
        pixeles[20:56, 50:150] = (150, 118, 90)   # tela celeste
        pixeles[56:150, 50:150] = 120             # pared gris, con la misma luz que la tela
        pixeles[150:180, 50:150] = 190            # piso claro
        self.assertAlmostEqual(self.medir(pixeles), 36 / 160, delta=0.05)

    def test_farol_que_iguala_la_pared_con_la_cortina_alta(self):
        """La 14 y la 15 el 1/1 a las 20:30, vacías: misma luz en tela y pared, y solo cambia el color."""
        pared = (88, 112, 136)
        for tela in ((118, 114, 112), (85, 60, 215)):  # gris y roja
            pixeles = np.full((200, 200, 3), 60, np.uint8)
            pixeles[20:180, 50:150] = pared
            pixeles[20:56, 50:150] = tela
            pixeles[160:180, 50:150] = (120, 160, 200)
            with self.subTest(tela):
                self.assertAlmostEqual(self.medir(pixeles), 36 / 160, delta=0.05)

    def test_cortina_baja_de_noche_sin_ningun_borde_marcado(self):
        """La 15 (roja) y la 5 (gris) el 1/1 a las 22:55: tela lisa hasta el piso, apagándose de a poco."""
        luz = np.linspace(125, 80, 160)[:, None, None]
        for tela in ((0.55, 0.5, 1.0), (1.05, 1.0, 0.95)):
            pixeles = np.full((200, 200, 3), 60, np.float32)
            pixeles[20:180, 50:150] = luz * np.array(tela)
            pixeles += np.random.default_rng(1).normal(0, 3, pixeles.shape)
            with self.subTest(tela):
                self.assertGreaterEqual(self.medir(np.clip(pixeles, 0, 255).astype(np.uint8)), 0.6)

    def test_sombra_gradual_con_el_centro_mas_iluminado(self):
        """La 11 el 1/1 a las 23:18: el farol aclara el medio de la cortina baja."""
        y, x = np.mgrid[0:160, 0:100].astype(np.float32)
        luz = 90 + 80 / (1 + np.exp(-(y - 36) / 3)) * (1 + 0.45 * (1 - 2 * np.abs(x - 50) / 50))
        luz *= np.where(y > 36, 1 - (y - 36) / 300, 1)
        pixeles = np.full((200, 200, 3), 60, np.float32)
        pixeles[20:180, 50:150] = luz[..., None]
        pixeles[173:180, 50:150] = 40
        self.assertGreaterEqual(self.medir(np.clip(pixeles, 0, 255).astype(np.uint8)), 0.6)

    def test_reflejo_del_farol_en_lo_alto_de_una_cortina_baja(self):
        """La 10 el 1/1 a las 23:18: arriba de todo brilla el farol, y la línea que sigue es la del piso."""
        pixeles = np.full((200, 200, 3), 60, np.uint8)
        pixeles[20:180, 50:150] = np.linspace(120, 95, 160).astype(np.uint8)[:, None, None]
        pixeles[20:25, 50:150] = 150
        pixeles[173:180, 50:150] = 130
        self.assertGreaterEqual(self.medir(pixeles), 0.9)

    def test_con_agua_en_el_lente_no_inventa_una_cortina_baja(self):
        pixeles = cv2.GaussianBlur(dibujar(0.2), (0, 0), 25).astype(np.float32) * 0.3 + 90
        self.assertIsNone(self.medir(pixeles.astype(np.uint8)))

    def test_interior_iluminado_de_noche_sigue_siendo_cortina_alta(self):
        self.assertLess(self.medir(self.de_noche(1.0, tela_pareja=False)), 0.33)

    def test_sin_imagen_util_no_inventa(self):
        for nivel in (0, 10, 128, 255):
            with self.subTest(nivel):
                self.assertIsNone(self.medir(np.full((200, 200, 3), nivel, np.uint8)))


class DecidirTest(unittest.TestCase):
    def test_reglas_del_hotel(self):
        casos = [
            (0.95, None, False, Estado.OCUPADA),
            (0.72, None, False, Estado.OCUPADA),   # a medio bajar
            (0.50, None, False, Estado.OCUPADA),
            (0.49, None, False, Estado.DESCONOCIDO),
            (0.30, "auto", False, Estado.OCUPADA),
            (0.10, "auto", False, Estado.OCUPADA),
            (0.10, "moto", True, Estado.OCUPADA),
            (0.10, None, True, Estado.REVISAR),    # remis: entró una persona, no hay vehículo
            (0.10, None, False, Estado.LIBRE),
            (None, None, False, Estado.DESCONOCIDO),
            (None, None, True, Estado.DESCONOCIDO),
        ]
        for tapado, vehiculo, persona, esperado in casos:
            with self.subTest(tapado=tapado, vehiculo=vehiculo, persona=persona):
                self.assertEqual(decidir(tapado, vehiculo, persona)[0], esperado)


class DetectorFalso:
    def __init__(self):
        self.objetos = []

    def detectar(self, pixeles, zona):
        return self.objetos


class AnalizadorTest(unittest.TestCase):
    def setUp(self):
        self.detector = DetectorFalso()
        self.analizador = Analizador({1: COCHERA}, self.detector)
        self.segundos = 0.0

    def ver(self, tapado, *objetos, veces=1, pasan=2.5):
        self.detector.objetos = list(objetos)
        for _ in range(veces):
            self.segundos += pasan
            pixeles = np.zeros((200, 200, 3), np.uint8) if tapado is None else dibujar(tapado)
            momento = INICIO + timedelta(seconds=self.segundos)
            lectura = self.analizador.procesar(Imagen(momento, pixeles))[1]
        return lectura.estado

    def test_una_sola_imagen_no_alcanza(self):
        self.assertEqual(self.ver(0.12), Estado.DESCONOCIDO)
        self.assertEqual(self.ver(0.12), Estado.LIBRE)

    def test_auto_que_el_modelo_pierde_por_momentos(self):
        self.ver(0.12, AUTO, veces=2)
        self.assertEqual(self.ver(0.12, veces=4), Estado.OCUPADA)
        self.assertEqual(self.ver(0.12, veces=5), Estado.LIBRE)

    def con_auto(self, pixeles, luz=1.0):
        """Un auto de verdad dibujado en la cochera, para que la escena cambie cuando se va."""
        pixeles = pixeles.copy()
        cv2.rectangle(pixeles, (65, 90), (125, 168), (190, 190, 190), -1)
        cv2.rectangle(pixeles, (73, 97), (117, 122), (40, 40, 40), -1)
        cv2.rectangle(pixeles, (85, 145), (105, 153), (240, 240, 240), -1)
        return np.clip(pixeles * luz, 0, 255).astype(np.uint8)

    def seguir(self, pixeles, veces, *objetos, abierta=True):
        self.detector.objetos = list(objetos)
        for _ in range(veces):
            self.segundos += 2.5
            lectura = self.analizador.procesar(
                Imagen(INICIO + timedelta(seconds=self.segundos), pixeles), {1} if abierta else ())[1]
        return lectura.estado

    def test_auto_que_el_modelo_deja_de_ver_sigue_adentro_hasta_que_la_escena_cambia(self):
        auto = self.con_auto(dibujar(0.2))
        self.seguir(auto, 4, AUTO)
        self.assertEqual(self.seguir(auto, 100), Estado.OCUPADA)
        self.assertEqual(self.seguir(self.con_auto(dibujar(0.2), luz=0.6), 100), Estado.OCUPADA)
        self.assertEqual(self.seguir(dibujar(0.2), 1), Estado.LIBRE)

    def test_un_vehiculo_que_no_era_no_deja_ocupada_la_cochera_vacia(self):
        """La 2 el 1/1: se creyó ver un auto y, como seguía igual de vacía, el turno no cerraba."""
        vacia = dibujar(0.2)
        self.seguir(vacia, 30, abierta=False)
        self.seguir(vacia, 20, AUTO)
        self.assertEqual(self.seguir(vacia, 10), Estado.LIBRE)

    def test_moto_que_el_modelo_deja_de_ver_sigue_adentro(self):
        vacia = dibujar(0.2)
        moto = vacia.copy()
        cv2.ellipse(moto, (85, 140), (22, 14), 0, 0, 360, (30, 30, 35), -1)
        cv2.rectangle(moto, (80, 118), (92, 140), (160, 160, 170), -1)
        self.seguir(vacia, 30, abierta=False)
        self.seguir(moto, 4, AUTO)
        self.assertEqual(self.seguir(moto, 100), Estado.OCUPADA)
        self.assertEqual(self.seguir(vacia, 1), Estado.LIBRE)

    def test_sin_saber_como_se_ve_vacia_confia_menos_tiempo(self):
        auto = self.con_auto(dibujar(0.2))
        self.seguir(auto, 4, AUTO)
        self.assertEqual(self.seguir(auto, 24 * 19), Estado.OCUPADA)
        self.assertEqual(self.seguir(auto, 24 * 2), Estado.LIBRE)

    def test_sin_estadia_abierta_o_despues_de_dos_horas_no_alcanza_con_verse_igual(self):
        auto = self.con_auto(dibujar(0.2))
        self.seguir(auto, 4, AUTO, abierta=False)
        self.assertEqual(self.seguir(auto, 20, abierta=False), Estado.LIBRE)
        self.seguir(auto, 4, AUTO)
        self.segundos += 2 * 3600
        self.assertEqual(self.seguir(auto, 4), Estado.LIBRE)

    def test_una_deteccion_aislada_no_ocupa(self):
        self.ver(0.12, veces=3)
        self.assertEqual(self.ver(0.12, AUTO), Estado.LIBRE)

    def test_ignora_autos_de_paso_y_en_el_patio(self):
        de_paso = Objeto("auto", 0.9, (0, 60, 200, 175))
        en_patio = Objeto("auto", 0.9, (60, 150, 140, 199 + 30))
        de_al_lado = Objeto("auto", 0.9, (150, 80, 199, 170))
        for objeto in (de_paso, en_patio, de_al_lado):
            with self.subTest(objeto):
                self.setUp()
                self.assertEqual(self.ver(0.12, objeto, veces=4), Estado.LIBRE)

    def test_persona_sin_vehiculo(self):
        self.ver(0.12, veces=2)
        self.assertEqual(self.ver(0.12, Objeto("persona", 0.7, (90, 90, 110, 170))), Estado.REVISAR)

    def test_imagen_negra_termina_en_desconocido(self):
        self.ver(0.9, veces=4)
        self.assertEqual(self.ver(None, veces=9), Estado.DESCONOCIDO)

    def test_tras_un_corte_no_usa_lo_anterior(self):
        self.ver(0.9, veces=4)
        self.assertEqual(self.ver(0.9, pasan=600), Estado.DESCONOCIDO)

    def test_alterna_las_partes_y_ve_todas_las_cocheras(self):
        fila = {h: [(x, 0.1), (x + 0.2, 0.1), (x + 0.2, 0.9), (x, 0.9)] for h, x in ((9, 0.02), (10, 0.27), (11, 0.52), (12, 0.77))}
        self.assertEqual(_partir(fila), [[9, 10], [11, 12]])
        zonas = []
        self.detector.detectar = lambda pixeles, zona: zonas.append(zona) or [Objeto("auto", 0.6, (160, 80, 190, 170))]
        analizador = Analizador(fila, self.detector)
        for i in range(4):
            lecturas = analizador.procesar(Imagen(INICIO + timedelta(seconds=2.5 * i), dibujar(0.12)))
        self.assertEqual([h for h, l in lecturas.items() if l.vehiculo], [12])
        self.assertLess(zonas[0][2], 130)
        self.assertGreater(zonas[1][0], 80)

    def test_exige_cuatro_esquinas(self):
        with self.assertRaisesRegex(ValueError, "4 esquinas"):
            Analizador({1: COCHERA[:3]}, self.detector)
        marcador = Marcador((1,), {})
        for punto in COCHERA[:3]:
            marcador.agregar(*punto)
        marcador.confirmar()
        self.assertIn("4 esquinas", marcador.aviso)


VIDEOS = Path(os.environ.get("CHEZ_VIDEOS", "C:/ChezDetector/videos"))
MODELO = Path(os.environ.get("CHEZ_MODELO", "C:/ChezzDetector/modelos/yolox_s.onnx"))
DIA, NOCHE = VIDEOS / "20261229175345113.mp4", VIDEOS / "20261229180127841.mp4"
# Esquinas de HAB 5 a 8 en esos videos, en píxeles de 960x1080.
ESQUINAS = {5: [(118, 190), (252, 132), (262, 398), (128, 430)], 6: [(274, 118), (470, 113), (476, 390), (280, 405)],
            7: [(494, 113), (696, 105), (700, 390), (492, 392)], 8: [(716, 110), (790, 130), (782, 395), (710, 392)]}


@unittest.skipUnless(DIA.exists() and NOCHE.exists() and MODELO.exists(), "sin los videos reales o el modelo")
class VideosRealesTest(unittest.TestCase):
    """Los videos tienen datos de clientes: no se guardan en el repo."""

    def test_momentos_conocidos(self):
        o, l = Estado.OCUPADA, Estado.LIBRE
        momentos = [
            (DIA, 100, {5: o, 6: l, 7: o, 8: l}),     # la 7, a medio bajar
            (DIA, 320, {5: o, 6: l, 7: o, 8: o}),     # la 8, después de entrar el auto
            (DIA, 400, {5: l, 6: l, 7: o, 8: o}),     # la 5, después de salir el auto
            (NOCHE, 100, {5: o, 6: o, 7: o, 8: l}),
            (NOCHE, 228, {5: o, 6: o, 7: o, 8: o}),   # auto en la 8 con la cortina alta
            (NOCHE, 312, {5: o, 6: o, 7: o, 8: o}),   # auto en la 7 con la cortina alta
            (NOCHE, 380, {5: o, 6: o, 7: l, 8: o}),
        ]
        cocheras = {h: [(x / 959, y / 1079) for x, y in p] for h, p in ESQUINAS.items()}
        detector = DetectorObjetos(MODELO)
        for video, segundo, esperado in momentos:
            with self.subTest(video=video.name, segundo=segundo):
                analizador = Analizador(cocheras, detector)
                captura = cv2.VideoCapture(str(video))
                captura.set(cv2.CAP_PROP_POS_FRAMES, int(segundo * captura.get(cv2.CAP_PROP_FPS)))
                for i in range(4):
                    ok, pixeles = captura.read()
                    self.assertTrue(ok)
                    lecturas = analizador.procesar(Imagen(INICIO + timedelta(seconds=i * 2.5), pixeles))
                    for _ in range(30):
                        captura.grab()
                captura.release()
                self.assertEqual({h: x.estado for h, x in lecturas.items()}, esperado)


if __name__ == "__main__":
    unittest.main()
