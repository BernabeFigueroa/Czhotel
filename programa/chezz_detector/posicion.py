"""Avisa si una cámara se movió: las marcas de las cocheras dejan de coincidir y todo lo que lee está mal.

Compara lo que no cambia (postes, paredes, dinteles) con vistas anteriores de la misma
cámara. De día y de noche la misma vista no se parece, así que no alcanza con una: aprende
una por cada luz, pasando de a poco de una a la siguiente. No guarda fotos, solo bordes.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path

import cv2
import numpy as np

from .archivos import escribir_atomico
from .cocheras import Poligono
from .fuentes import Imagen

log = logging.getLogger(__name__)
ANCHO, ALTO = 480, 270
BUSCAR_X, BUSCAR_Y = 120, 60   # hasta cuánto se busca el corrimiento, en esa escala
CADA = timedelta(seconds=30)
CONOCIDA = 0.55                # parecido para decir que es la misma vista (con lluvia da 0,79)
APRENDER = 0.75                # si la mejor vista se parece menos que esto, se guarda la actual
CORRIDA = 0.010                # parte del ancho o del alto a partir de la que se movió
VENTAJA = 0.05                 # cuánto mejor tiene que coincidir corrida que en su lugar
ANUNCIAR = timedelta(minutes=3)
APRENDER_OTRA_LUZ = timedelta(minutes=5)
AVISAR_DISTINTA = timedelta(minutes=30)
ACEPTAR_DISTINTA = timedelta(hours=24)
MISMA_HORA = 60                # minutos
MAXIMO = 40
SIN_CONTENIDO = 6.0            # variación de luz: con menos no hay nada que comparar


class Posicion(str, Enum):
    BIEN = "bien"
    MOVIDA = "movida"
    DISTINTA = "distinta"  # no se parece a como se veía otros días a esta hora: tapada, o girada del todo


@dataclass
class _Vista:
    bordes: np.ndarray  # int8, dos capas
    momento: datetime
    usada: datetime


class Vigia:
    """Usar uno por cámara. `archivo` guarda lo aprendido entre reinicios."""

    def __init__(self, archivo: Path, cocheras: Mapping[int, Poligono], marcas: object = None):
        """`marcas`: lo que se marcó en una cámara sin cocheras, como el recorrido de una barrera."""
        self._archivo = archivo
        self._mascara = _zona_fija(cocheras)
        # Con marcas nuevas, la vista actual pasa a ser la correcta.
        self._firma = hashlib.sha256(json.dumps([sorted(cocheras.items()), marcas]).encode()).hexdigest()
        self._vistas: list[_Vista] = self._cargar()
        self._ultima: datetime | None = None
        self._corrida_desde: datetime | None = None
        self._perdida_desde: datetime | None = None
        self.posicion = Posicion.BIEN
        self.desde: datetime | None = None

    @property
    def confiable(self) -> bool:
        """False apenas se ve corrida, sin esperar a confirmarlo: lo que lea en ese rato sería inventado."""
        return self._corrida_desde is None

    def revisar(self, imagen: Imagen) -> None:
        ahora = imagen.momento
        if self._ultima and timedelta(0) <= ahora - self._ultima < CADA:
            return
        self._ultima = ahora
        try:
            self._revisar(imagen, ahora)
        except (cv2.error, ValueError, MemoryError) as error:  # es un control extra: no debe frenar el registro
            log.error("No se pudo controlar la posición de la cámara: %s", error)

    def _revisar(self, imagen: Imagen, ahora: datetime) -> None:
        gris = cv2.cvtColor(cv2.resize(imagen.pixeles, (ANCHO, ALTO), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        if gris.std() < SIN_CONTENIDO:
            return
        bordes = _bordes(gris.astype(np.float32))
        propios = (bordes * self._mascara[..., None]).astype(np.int8)
        if not self._vistas:
            return self._aprender(propios, ahora)

        mejor = 0.0
        # De la más vieja a la más nueva: si se fue corriendo de a poco, la primera es la que lo muestra.
        for vista in self._vistas:
            parecido, en_su_lugar, dx, dy = _comparar(vista.bordes, bordes)
            if parecido < CONOCIDA:
                continue
            vista.usada = ahora
            if max(abs(dx) / ANCHO, abs(dy) / ALTO) > CORRIDA and parecido > en_su_lugar + VENTAJA:
                return self._corrida(ahora, dx, dy)
            mejor = max(mejor, parecido)
            if mejor >= APRENDER:
                break
        if mejor:
            self._bien(ahora)
            if mejor < APRENDER:
                self._aprender(propios, ahora)
        elif self._corrida_desde is None:  # si ya estaba corrida, que cambie la luz no la acomoda
            self._perdida(propios, ahora)

    def _bien(self, ahora: datetime) -> None:
        if self.posicion is not Posicion.BIEN:
            log.info("%s: la cámara volvió a su lugar.", self._archivo.stem)
        self._corrida_desde = self._perdida_desde = None
        self.posicion, self.desde = Posicion.BIEN, None

    def _corrida(self, ahora: datetime, dx: int, dy: int) -> None:
        self._perdida_desde = None
        self._corrida_desde = self._corrida_desde or ahora
        if ahora - self._corrida_desde >= ANUNCIAR and self.posicion is not Posicion.MOVIDA:
            self.posicion, self.desde = Posicion.MOVIDA, self._corrida_desde
            log.warning("%s: la cámara se movió (%d %% a lo ancho, %d %% a lo alto). No se leen sus cocheras hasta "
                        "que vuelva a su lugar o se marquen de nuevo.", self._archivo.stem, round(dx / ANCHO * 100), round(dy / ALTO * 100))

    def _perdida(self, propios: np.ndarray, ahora: datetime) -> None:
        """No se parece a nada conocido: es una luz nueva, o la taparon o giraron del todo."""
        self._perdida_desde = self._perdida_desde or ahora
        lleva = ahora - self._perdida_desde
        if not self._otros_dias_a_esta_hora(ahora):
            if lleva >= APRENDER_OTRA_LUZ:
                self._aprender(propios, ahora)
        elif lleva >= ACEPTAR_DISTINTA:
            self._aprender(propios, ahora)
        elif lleva >= AVISAR_DISTINTA and self.posicion is Posicion.BIEN:
            self.posicion, self.desde = Posicion.DISTINTA, self._perdida_desde
            log.warning("%s: se ve distinta que otros días a esta hora, puede estar tapada o movida.", self._archivo.stem)

    def _otros_dias_a_esta_hora(self, ahora: datetime) -> bool:
        def minuto(momento: datetime) -> int:
            return momento.hour * 60 + momento.minute
        for vista in self._vistas:
            diferencia = abs(minuto(vista.momento) - minuto(ahora))
            if ahora - vista.momento > timedelta(hours=20) and min(diferencia, 1440 - diferencia) <= MISMA_HORA:
                return True
        return False

    def _aprender(self, propios: np.ndarray, ahora: datetime) -> None:
        if len(self._vistas) >= MAXIMO:
            self._vistas.remove(min(self._vistas, key=lambda v: v.usada))
        self._vistas.append(_Vista(propios, ahora, ahora))
        self._bien(ahora)
        self._guardar()

    def _guardar(self) -> None:
        salida = io.BytesIO()
        np.savez_compressed(salida, firma=self._firma, bordes=np.stack([v.bordes for v in self._vistas]),
                            momentos=[v.momento.isoformat() for v in self._vistas])
        try:
            escribir_atomico(self._archivo, salida.getvalue())
        except OSError as error:
            log.error("No se pudo guardar cómo se ve la cámara: %s", error)

    def _cargar(self) -> list[_Vista]:
        try:
            with np.load(io.BytesIO(self._archivo.read_bytes()), allow_pickle=False) as datos:
                if str(datos["firma"]) != self._firma:
                    return []
                momentos = [datetime.fromisoformat(str(m)) for m in datos["momentos"]]
                return [_Vista(b, m, m) for b, m in zip(datos["bordes"], momentos)]
        except FileNotFoundError:
            return []
        except Exception as error:  # archivo dañado: se vuelve a aprender
            log.warning("No se pudo leer cómo se veía la cámara, se aprende de nuevo: %s", error)
            return []


def _bordes(gris: np.ndarray) -> np.ndarray:
    """Dirección de los bordes, sin la luz. Valores entre -100 y 100."""
    suave = cv2.GaussianBlur(gris, (0, 0), 1.5)
    bordes = np.dstack([cv2.Sobel(suave, cv2.CV_32F, 1, 0), cv2.Sobel(suave, cv2.CV_32F, 0, 1)])
    fuerza = np.sqrt(cv2.GaussianBlur((bordes ** 2).sum(axis=2), (0, 0), 10)) + 4
    return np.clip(bordes / fuerza[..., None] * 30, -100, 100)


def _zona_fija(cocheras: Mapping[int, Poligono]) -> np.ndarray:
    """La franja de las cocheras sin su interior, que cambia. Deja afuera el cielo y los textos de la cámara."""
    mascara = np.zeros((ALTO, ANCHO), np.float32)
    if not cocheras:
        mascara[round(ALTO * 0.2):round(ALTO * 0.8)] = 1
        return mascara
    alturas = [y for puntos in cocheras.values() for _, y in puntos]
    mascara[round(max(0.14, min(alturas) - 0.05) * ALTO):round(min(0.84, max(alturas) + 0.06) * ALTO)] = 1
    for puntos in cocheras.values():
        centro = np.mean(puntos, axis=0)
        interior = (centro + (np.array(puntos) - centro) * 0.86) * [ANCHO, ALTO]
        cv2.fillPoly(mascara, [interior.round().astype(np.int32)], 0)
    return mascara


def _comparar(conocida: np.ndarray, actual: np.ndarray) -> tuple[float, float, int, int]:
    """(mejor parecido, parecido sin correrla, corrimiento a lo ancho, a lo alto)."""
    molde = conocida.astype(np.float32)
    lienzo = cv2.copyMakeBorder(actual.astype(np.float32), BUSCAR_Y, BUSCAR_Y, BUSCAR_X, BUSCAR_X, cv2.BORDER_CONSTANT)
    juntos = sum(cv2.matchTemplate(lienzo[..., capa], molde[..., capa], cv2.TM_CCORR) for capa in (0, 1))
    fija = (np.abs(molde).sum(axis=2) > 0).astype(np.float32)
    energia = cv2.matchTemplate((lienzo ** 2).sum(axis=2), fija, cv2.TM_CCORR)
    # Con muy poco en común, cualquier cosa se parece.
    energia = np.maximum(energia, energia.max() * 0.4)
    mapa = juntos / np.sqrt(energia * (molde ** 2).sum() + 1e-6)
    _, mejor, _, (x, y) = cv2.minMaxLoc(mapa)
    return float(mejor), float(mapa[BUSCAR_Y, BUSCAR_X]), x - BUSCAR_X, y - BUSCAR_Y
