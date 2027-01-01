"""Combina cortina, vehículos y personas en el estado de cada cochera.

No abre ni cierra estadías: eso requiere varios minutos seguidos y es otra etapa.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from statistics import median
from typing import Protocol

import numpy as np

from . import cortina
from .cocheras import Poligono, a_pixeles
from .fuentes import Imagen
from .objetos import Objeto

TAPADO_OCUPADA = 0.50  # la mitad o más: ocupada, aunque no se vea ningún vehículo
TAPADO_ALTA = 0.40     # menos que esto: cortina alta (enrolladas llegan a tapar 0,35)
# Es bajo porque se exige repetición: ver VISTAS_MINIMAS.
CONFIANZA_VEHICULO = 0.12
CONFIANZA_PERSONA = 0.40
MEMORIA = timedelta(seconds=20)
VISTAS_MINIMAS = 2     # veces que debe verse un vehículo dentro de MEMORIA
MEDIDAS_MINIMAS = 2
MARGEN_COSTADO = 0.06   # parte del ancho que se mira a los costados de las cocheras


class Estado(str, Enum):
    OCUPADA = "ocupada"
    LIBRE = "libre"
    REVISAR = "revisar"
    DESCONOCIDO = "desconocido"


@dataclass(frozen=True)
class Lectura:
    momento: datetime
    estado: Estado
    motivo: str
    tapado: float | None
    vehiculo: str | None = None


class Detector(Protocol):
    def detectar(self, pixeles: np.ndarray, zona: tuple[int, int, int, int]) -> list[Objeto]: ...


@dataclass(frozen=True)
class _Vista:
    momento: datetime
    tapado: float | None
    vehiculo: str | None
    persona: bool


def decidir(tapado: float | None, vehiculo: str | None, persona: bool) -> tuple[Estado, str]:
    if tapado is not None and tapado >= TAPADO_OCUPADA:
        return Estado.OCUPADA, "cortina baja"
    if vehiculo:
        return Estado.OCUPADA, f"{vehiculo} adentro"
    if tapado is None:
        return Estado.DESCONOCIDO, "no se distingue la cortina"
    if tapado >= TAPADO_ALTA:
        return Estado.DESCONOCIDO, "cortina apenas baja, sin vehículo"
    if persona:
        return Estado.REVISAR, "cochera sin vehículo, se vio una persona"
    return Estado.LIBRE, "cortina alta, cochera vacía"


class Analizador:
    """Analiza las cocheras de una cámara. Recuerda solo los últimos segundos."""

    def __init__(self, cocheras: dict[int, Poligono], detector: Detector):
        if not cocheras:
            raise ValueError("La cámara no tiene cocheras marcadas. Usá el comando 'marcar'.")
        for habitacion, puntos in cocheras.items():
            if len(puntos) != 4:
                raise ValueError(f"La cochera {habitacion} debe marcarse con sus 4 esquinas")
        self._cocheras = cocheras
        self._detector = detector
        self._vistas: dict[int, deque[_Vista]] = {h: deque() for h in cocheras}
        self._partes = _partir(cocheras)
        self._turno = 0

    def procesar(self, imagen: Imagen) -> dict[int, Lectura]:
        alto, ancho = imagen.pixeles.shape[:2]
        contornos = {h: a_pixeles(p, ancho, alto) for h, p in self._cocheras.items()}
        y1 = min(c[:, 1].min() for c in contornos.values())
        y2 = max(c[:, 1].max() for c in contornos.values())
        margen = round(alto * 0.046)
        # Una parte por imagen: los vehículos se ven más grandes sin analizar el doble.
        parte = self._partes[self._turno % len(self._partes)]
        self._turno += 1
        x1, x2 = min(contornos[h][:, 0].min() for h in parte), max(contornos[h][:, 0].max() for h in parte)
        zona = (max(0, int(x1 - ancho * MARGEN_COSTADO)), max(0, int(y1) - margen),
                min(ancho, int(x2 + ancho * MARGEN_COSTADO)), min(alto, int(y2) + margen))
        objetos = self._detector.detectar(imagen.pixeles, zona)

        lecturas = {}
        for habitacion, contorno in contornos.items():
            adentro = [o for o in objetos if habitacion in parte and _adentro(o, contorno)]
            vehiculos = [o for o in adentro if o.clase != "persona" and o.confianza >= CONFIANZA_VEHICULO]
            vista = _Vista(
                imagen.momento,
                cortina.medir(imagen.pixeles, self._cocheras[habitacion]).tapado,
                max(vehiculos, key=lambda o: o.confianza).clase if vehiculos else None,
                any(o.clase == "persona" and o.confianza >= CONFIANZA_PERSONA for o in adentro),
            )
            lecturas[habitacion] = self._resumir(self._vistas[habitacion], vista)
        return lecturas

    @staticmethod
    def _resumir(vistas: deque[_Vista], nueva: _Vista) -> Lectura:
        # Tras un corte, o si el reloj retrocede, lo anterior ya no sirve.
        while vistas and not timedelta(0) <= nueva.momento - vistas[0].momento <= MEMORIA:
            vistas.popleft()
        vistas.append(nueva)
        medidas = [v.tapado for v in vistas if v.tapado is not None][-5:]
        tapado = median(medidas) if len(medidas) >= MEDIDAS_MINIMAS else None
        vehiculos = [v.vehiculo for v in vistas if v.vehiculo]
        vehiculo = max(set(vehiculos), key=vehiculos.count) if len(vehiculos) >= VISTAS_MINIMAS else None
        estado, motivo = decidir(tapado, vehiculo, any(v.persona for v in vistas))
        return Lectura(nueva.momento, estado, motivo, tapado, vehiculo)


def _partir(cocheras: dict[int, Poligono]) -> list[list[int]]:
    """Divide la fila en dos partes de ancho parecido, sin cortar ninguna cochera."""
    bordes = {h: (min(x for x, _ in p), max(x for x, _ in p)) for h, p in cocheras.items()}
    fila = sorted(cocheras, key=lambda h: bordes[h])
    if len(fila) == 1:
        return [fila]

    def ancho(parte: list[int]) -> float:
        return max(bordes[h][1] for h in parte) - min(bordes[h][0] for h in parte)

    corte = min(range(1, len(fila)), key=lambda i: max(ancho(fila[:i]), ancho(fila[i:])))
    return [fila[:corte], fila[corte:]]


def _adentro(objeto: Objeto, contorno: np.ndarray) -> bool:
    """El objeto está en esta cochera, y no pasando por delante ni en el patio."""
    x1, _, x2, y2 = objeto.caja
    izquierda, arriba = contorno.min(axis=0)
    derecha, abajo = contorno.max(axis=0)
    ancho, alto = derecha - izquierda, abajo - arriba
    return bool(
        izquierda <= (x1 + x2) / 2 <= derecha
        and arriba + alto * 0.4 <= y2 <= abajo + alto * 0.2
        and x2 - x1 <= ancho * 1.5
    )
