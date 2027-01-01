"""Cuenta los vehículos que cruzan una barrera. No guarda imágenes ni lee patentes.

El recorrido se marca con dos puntos: por dónde aparece el vehículo y hacia dónde va.
Se sigue cada uno por el borde inferior de su caja y se cuenta una sola vez, al pasar
la mitad del recorrido avanzando. Así no cuentan los que van en sentido contrario,
los que pasan de largo ni los que esperan en la barrera.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import numpy as np

from .archivos import escribir_atomico
from .cocheras import Punto
from .fuentes import Imagen
from .objetos import DetectorObjetos, Objeto

INTERVALO_SEGUNDOS = 0.4
CONFIANZA = 0.4
AVANCE = 0.05  # lo mínimo que debe avanzar, en altos de imagen
PERDIDO = timedelta(seconds=4)
# Lo máximo que se mueve entre dos imágenes: un margen fijo más lo que avanza por segundo.
SALTO_FIJO, SALTO_POR_SEGUNDO, SALTO_MAXIMO = 0.15, 0.35, 0.6
ALREDEDOR = 0.1  # cuánto más allá del recorrido se busca movimiento
LARGO_MINIMO = 0.1  # recorrido más corto que esto es un clic accidental
Recorrido = tuple[Punto, Punto]
MISMO = 0.6  # parte tapada de la caja más chica para ser el mismo vehículo
CAMBIO_PIXEL, CAMBIO_MINIMO = 15, 6


@dataclass
class Paso:
    camara: str
    momento: datetime
    vehiculo: str
    id: str = field(default_factory=lambda: str(uuid.uuid4()))


@dataclass
class _Pista:
    x: float
    y: float
    inicial: float  # avance sobre el recorrido la primera vez que se lo vio
    visto: datetime
    votos: dict[str, float]
    contada: bool = False


def error_recorrido(puntos: list[Punto]) -> str | None:
    if len(puntos) != 2:
        return "marcar 2 puntos"
    if any(not (0 <= x <= 1 and 0 <= y <= 1) for x, y in puntos):
        return "hay puntos fuera de la imagen"
    (ax, ay), (bx, by) = puntos
    return "los puntos estan muy cerca" if np.hypot(bx - ax, by - ay) < LARGO_MINIMO else None


def cargar_recorridos(archivo: Path) -> dict[str, Recorrido]:
    if not archivo.exists():
        return {}
    try:
        recorridos = {c: [(float(x), float(y)) for x, y in p]
                      for c, p in json.loads(archivo.read_text(encoding="utf-8")).items()}
    except (json.JSONDecodeError, TypeError, ValueError, AttributeError) as error:
        raise ValueError(f"{archivo} no es válido: {error!r}") from error
    for camara, puntos in recorridos.items():
        if problema := error_recorrido(puntos):
            raise ValueError(f"{archivo}: cámara {camara}: {problema}")
    return {c: (p[0], p[1]) for c, p in recorridos.items()}


def guardar_recorrido(archivo: Path, camara: str, recorrido: Recorrido) -> None:
    todos = cargar_recorridos(archivo) | {camara: recorrido}
    escribir_atomico(archivo, json.dumps(
        {c: [[round(x, 5), round(y, 5)] for x, y in p] for c, p in sorted(todos.items())}, indent=2).encode("utf-8"))


def _superpuestas(a: Objeto, b: Objeto) -> bool:
    (ax1, ay1, ax2, ay2), (bx1, by1, bx2, by2) = a.caja, b.caja
    comun = max(0, min(ax2, bx2) - max(ax1, bx1)) * max(0, min(ay2, by2) - max(ay1, by1))
    menor = min((ax2 - ax1) * (ay2 - ay1), (bx2 - bx1) * (by2 - by1))
    return comun > MISMO * menor


class Contador:
    def __init__(self, camara: str, recorrido: Recorrido, detector: DetectorObjetos):
        self._camara = camara
        (self._ax, self._ay), (bx, by) = recorrido
        self._largo = float(np.hypot(bx - self._ax, by - self._ay))
        self._dx, self._dy = (bx - self._ax) / self._largo, (by - self._ay) / self._largo
        self._zona = tuple(min(max(v, 0.0), 1.0) for v in (
            min(self._ax, bx) - ALREDEDOR, min(self._ay, by) - ALREDEDOR,
            max(self._ax, bx) + ALREDEDOR, max(self._ay, by) + ALREDEDOR))
        self._detector = detector
        self._pistas: list[_Pista] = []
        self._chica: np.ndarray | None = None
        self._ultima: datetime | None = None

    def procesar(self, imagen: Imagen) -> list[Paso]:
        anterior, self._ultima = self._ultima, imagen.momento
        if not self._hay_movimiento(imagen.pixeles):
            # Nada se movió: lo que se estaba viendo sigue en el mismo lugar.
            for pista in self._pistas:
                if pista.visto == anterior:
                    pista.visto = imagen.momento
            return []
        alto, ancho = imagen.pixeles.shape[:2]
        vehiculos: list[Objeto] = []
        for objeto in sorted(self._detector.detectar(imagen.pixeles), key=lambda o: -o.confianza):
            if objeto.clase != "persona" and objeto.confianza >= CONFIANZA \
                    and not any(_superpuestas(objeto, v) for v in vehiculos):
                vehiculos.append(objeto)
        return self._seguir(imagen.momento, [
            ((v.caja[0] + v.caja[2]) / 2 / ancho, v.caja[3] / alto, v) for v in vehiculos])

    def _hay_movimiento(self, pixeles: np.ndarray) -> bool:
        """Evita analizar cada imagen: la PC también atiende las cocheras."""
        chica = cv2.cvtColor(cv2.resize(pixeles, (160, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        x1, y1, x2, y2 = self._zona
        chica = chica[int(90 * y1):round(90 * y2), int(160 * x1):round(160 * x2)]
        anterior, self._chica = self._chica, chica
        return anterior is None or int((cv2.absdiff(anterior, chica) > CAMBIO_PIXEL).sum()) >= CAMBIO_MINIMO

    def _avance(self, x: float, y: float) -> float:
        """Cuánto avanzó por el recorrido, en proporción de la imagen."""
        return (x - self._ax) * self._dx + (y - self._ay) * self._dy

    def _seguir(self, momento: datetime, vistos: list[tuple[float, float, Objeto]]) -> list[Paso]:
        self._pistas = [p for p in self._pistas if abs(momento - p.visto) <= PERDIDO]
        parejas = sorted(
            ((abs(p.x - x) + abs(p.y - y), i, j)
             for i, p in enumerate(self._pistas) for j, (x, y, _) in enumerate(vistos)))
        pista_de: dict[int, _Pista] = {}
        usadas: set[int] = set()
        for distancia, i, j in parejas:
            segundos = abs((momento - self._pistas[i].visto).total_seconds())
            salto = min(SALTO_FIJO + SALTO_POR_SEGUNDO * segundos, SALTO_MAXIMO)
            if distancia <= salto and i not in usadas and j not in pista_de:
                usadas.add(i)
                pista_de[j] = self._pistas[i]
        pasos = []
        for j, (x, y, objeto) in enumerate(vistos):
            pista, avance = pista_de.get(j), self._avance(x, y)
            if pista is None:
                pista = _Pista(x, y, avance, momento, {})
                self._pistas.append(pista)
            pista.x, pista.y, pista.visto = x, y, momento
            pista.votos[objeto.clase] = pista.votos.get(objeto.clase, 0) + objeto.confianza
            if not pista.contada and avance >= self._largo / 2 and avance - pista.inicial >= AVANCE:
                pista.contada = True
                pasos.append(Paso(self._camara, momento, max(pista.votos, key=pista.votos.get)))
        return pasos
