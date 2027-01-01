import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from chezz_detector import config
from chezz_detector.almacen import Almacen
from chezz_detector.entrada import Contador, Paso, cargar_recorridos, guardar_recorrido
from chezz_detector.fuentes import Imagen
from chezz_detector.objetos import Objeto
from chezz_detector.sincronizador import ErrorEnvio, Sincronizador, Tablero

INICIO = datetime(2026, 12, 30, 20, tzinfo=timezone.utc)
ANCHO, ALTO = 640, 360


def vehiculo(y, x=0.3, clase="auto", confianza=0.9, lado=0.1):
    return Objeto(clase, confianza, ((x - lado / 2) * ANCHO, (y - lado) * ALTO, (x + lado / 2) * ANCHO, y * ALTO))


class DetectorFalso:
    vistos = ()
    llamadas = 0

    def detectar(self, pixeles):
        self.llamadas += 1
        return list(self.vistos)


class ContadorTest(unittest.TestCase):
    def setUp(self):
        self.detector = DetectorFalso()
        self.contador = Contador("ENTRADA", ((0.3, 0.5), (0.3, 0.82)), self.detector)
        self.ahora = INICIO
        self.brillo = 0

    def ver(self, *vistos, segundos=0.4, quieta=False):
        """Muestra una imagen; salvo que esté quieta, cambia toda para que se analice."""
        self.ahora += timedelta(seconds=segundos)
        if not quieta:
            self.brillo = 100 - self.brillo
        self.detector.vistos = vistos
        pixeles = np.full((ALTO, ANCHO, 3), self.brillo, np.uint8)
        return [p.vehiculo for p in self.contador.procesar(Imagen(self.ahora, pixeles))]

    def recorrer(self, alturas, **datos):
        return [v for y in alturas for v in self.ver(vehiculo(y, **datos))]

    def test_cuenta_una_vez_al_que_entra(self):
        self.assertEqual(self.recorrer([0.56, 0.6, 0.65, 0.7, 0.8, 0.9, 1]), ["auto"])

    def test_no_cuenta_al_que_sale(self):
        self.assertEqual(self.recorrer([1, 0.9, 0.8, 0.7, 0.6, 0.56]), [])

    def test_no_cuenta_al_que_espera_en_la_barrera_ni_pasa_por_la_calle(self):
        self.assertEqual(self.recorrer([0.56, 0.57, 0.56, 0.57] * 10), [])
        for x in (0.1, 0.2, 0.3, 0.4):
            self.assertEqual(self.ver(vehiculo(0.55, x=x)), [])

    def test_no_cuenta_algo_quieto_pasando_la_linea(self):
        self.assertEqual(self.recorrer([0.9, 0.91, 0.9, 0.92] * 5), [])

    def test_espera_quieto_y_despues_entra(self):
        self.recorrer([0.56, 0.57])
        for _ in range(300):  # dos minutos sin movimiento: no se analiza y se lo sigue recordando
            self.assertEqual(self.ver(quieta=True), [])
        self.assertEqual(self.detector.llamadas, 2)
        self.assertEqual(self.recorrer([0.6, 0.66, 0.75]), ["auto"])

    def test_dos_juntos_cuentan_dos(self):
        total = []
        for y in (0.56, 0.6, 0.65, 0.7, 0.8, 0.9):
            total += self.ver(vehiculo(y, x=0.2, clase="moto"), vehiculo(y, x=0.4, clase="moto"))
        self.assertEqual(total, ["moto", "moto"])

    def test_el_mismo_visto_dos_veces_cuenta_uno(self):
        total = []
        for y in (0.56, 0.6, 0.65, 0.7, 0.8):
            total += self.ver(vehiculo(y, clase="moto", confianza=0.8), vehiculo(y, lado=0.07, confianza=0.5))
        self.assertEqual(total, ["moto"])

    def test_uno_atras_del_otro_cuentan_dos(self):
        self.assertEqual(self.recorrer([0.56, 0.62, 0.7, 0.8, 0.95]), ["auto"])
        self.ver(segundos=5)
        self.assertEqual(self.recorrer([0.56, 0.62, 0.7, 0.8, 0.95]), ["auto"])

    def test_no_se_corta_si_se_pierde_un_momento(self):
        self.assertEqual(self.recorrer([0.56, 0.6]), [])
        self.assertEqual(self.ver(segundos=1), [])
        self.assertEqual(self.recorrer([0.72, 0.8]), ["auto"])

    def test_salida_el_que_se_aleja_cuenta_y_el_que_viene_no(self):
        """La cámara de la salida los ve de atrás: suben en la imagen."""
        for y_x, esperado in (([1, 0.9, 0.8, 0.7, 0.6, 0.5], ["auto"]), ([0.5, 0.6, 0.7, 0.8, 0.9, 1], [])):
            with self.subTest(esperado):
                self.contador = Contador("SALIDA", ((0.9, 0.95), (0.5, 0.4)), self.detector)
                vistos = [v for y in y_x for v in self.ver(vehiculo(y, x=0.5 + (y - 0.4) * 0.7))]
                self.assertEqual(vistos, esperado)

    def test_recorridos_guardados(self):
        with tempfile.TemporaryDirectory() as carpeta:
            archivo = Path(carpeta) / "barreras.json"
            guardar_recorrido(archivo, "ENTRADA", ((0.1, 0.2), (0.3, 0.9)))
            guardar_recorrido(archivo, "SALIDA", ((0.9, 0.9), (0.4, 0.3)))
            self.assertEqual(cargar_recorridos(archivo),
                             {"ENTRADA": ((0.1, 0.2), (0.3, 0.9)), "SALIDA": ((0.9, 0.9), (0.4, 0.3))})
            archivo.write_text('{"ENTRADA": [[0.1, 0.1], [0.1, 0.1]]}', encoding="utf-8")
            with self.assertRaises(ValueError):
                cargar_recorridos(archivo)

    def test_una_persona_o_algo_dudoso_no_cuentan(self):
        self.assertEqual(self.recorrer([0.56, 0.6, 0.7, 0.8, 0.9], clase="persona"), [])
        self.assertEqual(self.recorrer([0.56, 0.6, 0.7, 0.8, 0.9], confianza=0.3), [])


class EnvioEntradaTest(unittest.TestCase):
    def setUp(self):
        temporal = tempfile.TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        self.datos = Path(temporal.name)
        base = self.datos / "detector.db"
        self.almacen = Almacen(base)
        self.addCleanup(self.almacen.cerrar)
        self.sincronizados, self.pasos, self.falla = [], [], False
        self.envio = Sincronizador(base, Tablero({"ENTRADA": ()}), self.sincronizados.append,
                                   reloj=lambda: INICIO, enviar_pasos=self.recibir)

    def recibir(self, pasos):
        if self.falla:
            raise ErrorEnvio("el sistema respondió 500", 500)
        self.pasos += pasos

    def test_envia_cada_paso_una_vez_sin_nada_mas_que_hora_y_tipo(self):
        paso = Paso("ENTRADA", INICIO, "moto")
        self.almacen.guardar_paso(paso)
        self.almacen.guardar_paso(paso)
        self.assertTrue(self.envio.intentar(self.almacen))
        self.assertTrue(self.envio.intentar(self.almacen))
        self.assertEqual(self.pasos, [{"id": paso.id, "camara": "ENTRADA", "momento": INICIO.isoformat(),
                                       "vehiculo": "moto"}])

    def test_si_falla_la_entrada_las_habitaciones_se_envian_igual(self):
        self.almacen.guardar_paso(Paso("ENTRADA", INICIO, "auto"))
        self.falla = True
        with self.assertLogs("chezz_detector.sincronizador", "WARNING"):
            self.assertFalse(self.envio.intentar(self.almacen))
        self.assertEqual(self.sincronizados[0]["camaras"][0]["habitaciones"], [])
        self.falla = False
        self.assertTrue(self.envio.intentar(self.almacen))
        self.assertEqual(len(self.pasos), 1)

    def test_configuracion(self):
        def cargar(**camara):
            (self.datos / "camaras.json").write_text(json.dumps({"camaras": [
                {"id": "ENTRADA", "url": "rtsp://{host}/1802", **camara}]}), encoding="utf-8")
            return config.cargar(self.datos).camaras[0]
        self.assertTrue(cargar().es_barrera)
        self.assertFalse(cargar(id="A3", habitaciones=[1]).es_barrera)
        for mala in ({"id": "A3"}, {"habitaciones": [1]}):
            with self.assertRaises(config.ErrorConfig):
                cargar(**mala)


if __name__ == "__main__":
    unittest.main()
