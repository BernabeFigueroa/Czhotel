import json
import socket
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import numpy as np

from chezz_detector import archivos, config
from chezz_detector.almacen import Almacen
from chezz_detector.estadias import Aviso, Estadia, Seguidor, Tiempos
from chezz_detector.estado import Estado, Lectura
from chezz_detector.fuentes import Imagen
from chezz_detector.vigilante import Vigilante

O, L, R, D = Estado.OCUPADA, Estado.LIBRE, Estado.REVISAR, Estado.DESCONOCIDO
ARGENTINA = timezone(timedelta(hours=-3))
INICIO = datetime(2026, 12, 29, 20, 0, tzinfo=ARGENTINA)
PASO = timedelta(seconds=2.5)


class Simulacion(unittest.TestCase):
    """Reproduce horas de funcionamiento: estado y minutos que dura."""

    def setUp(self):
        self.ahora = INICIO
        self.nuevo_seguidor()
        self.datos = {}

    def nuevo_seguidor(self, abierta=None):
        self.seguidor = Seguidor(5, Tiempos(), abierta)

    def pasar(self, estado, minutos, vehiculo=None):
        fin = self.ahora + timedelta(minutes=minutos)
        while self.ahora < fin:
            for dato in self.seguidor.leer(Lectura(self.ahora, estado, "", None, vehiculo)):
                self.datos[dato.id] = dato
            self.ahora += PASO

    def sin_camara(self, minutos):
        self.ahora += timedelta(minutes=minutos)

    @property
    def estadias(self):
        return [d for d in self.datos.values() if isinstance(d, Estadia)]

    @property
    def avisos(self):
        return [d for d in self.datos.values() if isinstance(d, Aviso)]

    def hora(self, minutos):
        return INICIO + timedelta(minutes=minutos)


class ReglasTest(Simulacion):
    def test_usa_la_hora_del_primer_cambio(self):
        self.pasar(L, 10)
        self.pasar(O, 60, "auto")
        self.pasar(L, 10)
        [e] = self.estadias
        self.assertEqual((e.inicio, e.fin), (self.hora(10), self.hora(70)))
        self.assertEqual((e.inicio_incierto, e.fin_incierto, e.vehiculo), (False, False, "auto"))

    def test_limites_de_5_y_3_minutos(self):
        self.pasar(L, 1)
        self.pasar(O, 4.9)
        self.pasar(L, 1)
        self.assertEqual(self.estadias, [])
        self.pasar(O, 5.1)
        self.assertEqual(len(self.estadias), 1)
        self.pasar(L, 2.9)
        self.pasar(O, 1)
        self.assertIsNone(self.estadias[0].fin)
        self.pasar(L, 3.1)
        self.assertIsNotNone(self.estadias[0].fin)

    def test_lecturas_equivocadas_sueltas_no_impiden_abrir_ni_cerrar(self):
        self.pasar(L, 1)
        for _ in range(5):  # cada 2 minutos, 5 segundos al revés
            self.pasar(O, 2)
            self.pasar(L, 5 / 60)
        self.assertEqual([e.inicio for e in self.estadias], [self.hora(1)])
        self.pasar(O, 10)
        salida = self.ahora
        for _ in range(3):
            self.pasar(L, 1.5)
            self.pasar(O, 5 / 60)
        self.assertEqual([e.fin for e in self.estadias], [salida])

    def test_lecturas_dudosas_intercaladas_no_impiden_abrir(self):
        self.pasar(L, 1)
        inicio = self.ahora
        for _ in range(100):
            self.pasar(O, 2.5 / 60)
            self.pasar(D, 2.5 / 60)
        self.assertEqual([e.inicio for e in self.estadias], [inicio])

    def test_usos_cortos_repetidos_no_se_suman(self):
        self.pasar(L, 1)
        for _ in range(60):  # autos que maniobran: 10 segundos cada 35
            self.pasar(O, 10 / 60)
            self.pasar(L, 25 / 60)
        self.assertEqual(self.estadias, [])

    def test_pc_apagada_con_la_habitacion_ocupada_avisa_el_hueco(self):
        for vuelve in (O, L):
            with self.subTest(vuelve):
                self.setUp()
                self.pasar(L, 1)
                self.pasar(O, 60)
                self.sin_camara(13 * 60)
                self.datos = {}
                self.pasar(vuelve, 0.1)
                [e] = self.estadias  # se informa al volver, sin esperar a que cierre
                self.assertAlmostEqual(e.segundos_sin_imagen, 13 * 3600, delta=10)

    def test_desconocido_nunca_abre_ni_cierra(self):
        self.pasar(L, 1)
        self.pasar(D, 600)
        self.assertEqual(self.estadias, [])
        self.pasar(L, 1)
        self.pasar(O, 6)
        self.pasar(D, 600)
        self.assertIsNone(self.estadias[0].fin)

    def test_desconocido_breve_no_suma_pero_conserva_la_hora(self):
        self.pasar(L, 1)
        self.pasar(O, 3)
        self.pasar(D, 0.5)  # la cortina bajando
        self.pasar(O, 1.9)
        self.assertEqual(self.estadias, [])
        self.pasar(O, 0.5)
        self.assertEqual(self.estadias[0].inicio, self.hora(1))
        self.assertFalse(self.estadias[0].inicio_incierto)

    def test_ocupada_al_arrancar_tiene_inicio_aproximado(self):
        self.pasar(O, 6)
        self.assertTrue(self.estadias[0].inicio_incierto)

    def test_reloj_corregido_hacia_atras(self):
        self.pasar(L, 1)
        self.pasar(O, 30)
        self.ahora -= timedelta(hours=1)
        self.pasar(O, 2)
        self.pasar(L, 5)
        [e] = self.estadias
        self.assertGreaterEqual(e.fin, e.inicio)


class CasosPedidosTest(Simulacion):
    def test_remis_que_deja_gente_y_se_va(self):
        self.pasar(L, 10)
        self.pasar(O, 1, "auto")
        self.pasar(R, 1)
        self.pasar(L, 30)
        self.assertEqual(self.estadias, [])
        [aviso] = self.avisos
        self.assertEqual((aviso.inicio, aviso.estadia_id), (self.hora(11), None))

    def test_remis_y_despues_bajan_la_cortina(self):
        self.pasar(L, 10)
        self.pasar(O, 1, "auto")
        self.pasar(R, 1)
        self.pasar(O, 60)
        self.pasar(L, 5)
        [e] = self.estadias
        self.assertEqual((e.inicio, e.fin), (self.hora(12), self.hora(72)))
        self.assertEqual([a.estadia_id for a in self.avisos], [e.id])

    def test_camara_caida_con_la_habitacion_ocupada(self):
        self.pasar(L, 1)
        self.pasar(O, 20)
        self.sin_camara(40)
        self.pasar(O, 10)
        self.pasar(L, 5)
        [e] = self.estadias
        self.assertEqual((e.inicio, e.fin), (self.hora(1), self.hora(71)))
        self.assertFalse(e.fin_incierto)
        self.assertAlmostEqual(e.segundos_sin_imagen, 2400, delta=5)

    def test_se_va_mientras_la_camara_esta_caida(self):
        self.pasar(L, 1)
        self.pasar(O, 20)
        self.sin_camara(40)
        self.assertIsNone(self.estadias[0].fin)
        self.pasar(L, 5)
        [e] = self.estadias
        self.assertEqual(e.fin, self.hora(61))
        self.assertTrue(e.fin_incierto)

    def test_camara_caida_mientras_se_confirmaba(self):
        self.pasar(L, 1)
        self.pasar(O, 4)
        self.sin_camara(30)
        self.pasar(O, 4)
        self.assertEqual(self.estadias, [])
        self.pasar(O, 2)
        self.assertEqual(self.estadias[0].inicio, self.hora(35))
        self.assertTrue(self.estadias[0].inicio_incierto)

    def test_auto_que_sale_y_vuelve(self):
        self.pasar(L, 1)
        self.pasar(O, 30, "auto")
        self.pasar(L, 2)
        self.pasar(O, 30, "auto")
        self.assertEqual(len(self.estadias), 1)
        self.assertIsNone(self.estadias[0].fin)
        self.pasar(L, 4)
        self.pasar(O, 30, "auto")
        primera, segunda = self.estadias
        self.assertEqual((primera.inicio, primera.fin), (self.hora(1), self.hora(63)))
        self.assertEqual((segunda.inicio, segunda.fin), (self.hora(67), None))

    def test_cambio_de_dia(self):
        self.pasar(L, 230)
        self.pasar(O, 40)
        self.pasar(L, 5)
        [e] = self.estadias
        self.assertEqual(e.inicio, datetime(2026, 12, 29, 23, 50, tzinfo=ARGENTINA))
        self.assertEqual(e.fin, datetime(2026, 12, 30, 0, 30, tzinfo=ARGENTINA))


class AnalizadorFalso:
    def __init__(self):
        self.estado, self.vehiculo, self.persona = L, None, False

    def procesar(self, imagen, abiertas=()):
        return {5: Lectura(imagen.momento, self.estado, "", None, self.vehiculo, self.persona)}


class BaseTest(unittest.TestCase):
    def setUp(self):
        temporal = tempfile.TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        self.carpeta = Path(temporal.name)
        self.ahora = INICIO
        self.analizador = AnalizadorFalso()
        self.abrir()

    def abrir(self):
        self.almacen = Almacen(self.carpeta / "detector.db")
        self.addCleanup(self.almacen.cerrar)
        cochera = {5: [(0.2, 0.2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8)]}
        self.vigilante = Vigilante("A", cochera, self.analizador, self.almacen, Tiempos(), self.carpeta / "fotos")

    def pasar(self, estado, minutos):
        self.analizador.estado = estado
        fin = self.ahora + timedelta(minutes=minutos)
        brillo = 200 if estado is O else 100
        while self.ahora < fin:
            self.vigilante.procesar(Imagen(self.ahora, np.full((50, 50, 3), brillo, np.uint8)))
            self.ahora += PASO

    def test_corte_de_internet(self):
        with mock.patch.object(socket, "socket", side_effect=OSError("sin red")):
            for _ in range(2):
                self.pasar(L, 5)
                self.pasar(O, 10)
            self.pasar(L, 5)
        pendientes = self.almacen.pendientes("estadias")
        self.assertEqual(len({p["id"] for p in pendientes}), 2)
        self.assertTrue(all(p["fin"] for p in pendientes))
        for _ in range(2):  # confirmar dos veces el mismo envío no cambia nada
            for p in pendientes:
                self.almacen.marcar_enviada("estadias", p["id"], p["version"])
        self.assertEqual(self.almacen.pendientes("estadias"), [])

    def test_un_cambio_durante_el_envio_queda_pendiente(self):
        self.pasar(L, 1)
        self.pasar(O, 6)
        [enviada] = self.almacen.pendientes("estadias")
        self.pasar(L, 5)
        self.almacen.marcar_enviada("estadias", enviada["id"], enviada["version"])
        [pendiente] = self.almacen.pendientes("estadias")
        self.assertEqual(pendiente["id"], enviada["id"])
        self.assertIsNotNone(pendiente["fin"])

    def test_corte_de_luz_no_duplica_la_estadia(self):
        self.pasar(L, 1)
        self.pasar(O, 10)
        self.ahora += timedelta(minutes=20)
        self.abrir()
        self.pasar(O, 10)
        self.pasar(L, 5)
        [e] = self.almacen.ultimas(10)
        self.assertEqual((e.inicio, e.fin), (INICIO + timedelta(minutes=1), INICIO + timedelta(minutes=41)))
        self.assertAlmostEqual(e.segundos_sin_imagen, 1200, delta=35)

    def test_guarda_foto_del_primer_cambio(self):
        self.pasar(L, 1)
        self.pasar(O, 6)
        self.pasar(L, 5)
        [e] = self.almacen.ultimas(10)
        for nombre, brillo in ((e.foto_inicio, 200), (e.foto_fin, 100)):
            foto = archivos.leer_imagen(self.carpeta / "fotos" / nombre)
            self.assertAlmostEqual(foto[15, 15].mean(), brillo, delta=5)
            self.assertLess(foto.shape[0], 40)  # solo la cochera

    def test_ver_el_auto_recien_al_levantar_la_cortina_no_gasta_la_foto_de_salida(self):
        self.pasar(L, 1)
        self.pasar(O, 10)
        self.pasar(L, 0.1)  # se levanta la cortina...
        self.analizador.vehiculo = "auto"
        self.pasar(O, 0.2)  # ...y recién ahí se reconoce el auto
        self.analizador.vehiculo = None
        self.pasar(L, 5)
        [e] = self.almacen.ultimas(10)
        self.assertEqual(e.vehiculo, "auto")
        for nombre, brillo in ((e.foto_inicio, 200), (e.foto_fin, 100)):
            self.assertAlmostEqual(archivos.leer_imagen(self.carpeta / "fotos" / nombre)[15, 15].mean(), brillo, delta=5)

    def test_guarda_una_foto_de_la_persona_en_el_momento_en_que_se_la_ve(self):
        self.pasar(L, 1)
        self.pasar(Estado.REVISAR, 0.1)  # el estado dura unos segundos más que la persona
        self.assertIsNone(self.almacen.avisos_sin_explicar(10)[0].foto)
        self.analizador.persona = True
        self.pasar(Estado.REVISAR, 1)
        self.assertEqual(len(list((self.carpeta / "fotos").glob("*-aviso.jpg"))), 1)
        [aviso] = self.almacen.avisos_sin_explicar(10)
        self.assertEqual(aviso.foto, f"{aviso.id}-aviso.jpg")

    def test_abre_una_base_de_la_version_anterior(self):
        vieja = sqlite3.connect(self.carpeta / "vieja.db")
        vieja.executescript("""CREATE TABLE avisos (id TEXT PRIMARY KEY, camara TEXT NOT NULL, habitacion INTEGER NOT NULL,
            inicio TEXT NOT NULL, fin TEXT NOT NULL, estadia_id TEXT, version INTEGER NOT NULL DEFAULT 1,
            version_enviada INTEGER NOT NULL DEFAULT 0);
            INSERT INTO avisos (id, camara, habitacion, inicio, fin)
            VALUES ('a', 'A', 5, '2027-01-01T10:00:00+00:00', '2027-01-01T10:01:00+00:00');""")
        vieja.close()
        for _ in range(2):
            almacen = Almacen(self.carpeta / "vieja.db")
            self.assertIsNone(almacen.avisos_sin_explicar(10)[0].foto)
            self.assertEqual(almacen.fotos_pendientes(), [])
            almacen.cerrar()

    def test_si_la_base_falla_reintenta(self):
        self.pasar(L, 1)
        with mock.patch.object(self.almacen, "guardar", side_effect=sqlite3.OperationalError("disco lleno")), \
                self.assertLogs("chezz_detector.vigilante", "ERROR"):
            self.pasar(O, 6)
        self.assertEqual(self.almacen.ultimas(10), [])
        self.pasar(O, 1)
        self.assertEqual(self.almacen.ultimas(10)[0].inicio, INICIO + timedelta(minutes=1))

    def test_no_se_puede_abrir_dos_veces(self):
        archivo = self.carpeta / "vigilar.lock"
        with archivos.uso_exclusivo(archivo):
            with self.assertRaisesRegex(OSError, "ya está en funcionamiento"), archivos.uso_exclusivo(archivo):
                pass
        with archivos.uso_exclusivo(archivo):
            pass

    def test_tiempos_configurables(self):
        base = {"camaras": [{"id": "A", "habitaciones": [1], "url": "rtsp://x"}]}
        archivo = self.carpeta / "camaras.json"
        archivo.write_text(json.dumps(base), encoding="utf-8")
        tiempos = config.cargar(self.carpeta).tiempos
        self.assertEqual((tiempos.abrir, tiempos.cerrar), (timedelta(minutes=5), timedelta(minutes=3)))
        archivo.write_text(json.dumps({**base, "abrir_minutos": 7, "cerrar_minutos": 2}), encoding="utf-8")
        tiempos = config.cargar(self.carpeta).tiempos
        self.assertEqual((tiempos.abrir, tiempos.cerrar), (timedelta(minutes=7), timedelta(minutes=2)))
        archivo.write_text(json.dumps({**base, "abrir_minutos": 0}), encoding="utf-8")
        with self.assertRaises(config.ErrorConfig):
            config.cargar(self.carpeta)


if __name__ == "__main__":
    unittest.main()
