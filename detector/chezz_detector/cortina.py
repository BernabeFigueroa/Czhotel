"""Mide cuánto de la cochera tapa la cortina, sin depender de su color.

El borde inferior de la cortina es una línea que cruza todo el ancho, con la tela
arriba y el interior abajo: de día el interior es más oscuro y de noche es más
claro. Los bordes de adentro (paredes, piso, autos) no cruzan el ancho completo.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .cocheras import Poligono, a_pixeles

ANCHO, ALTO, FRANJAS = 96, 200, 10
VENTANA = 8            # filas que se comparan a cada lado del borde (4 % del alto)
INCLINACION_MAXIMA = 50  # filas de diferencia entre un costado y el otro
SALTO_MINIMO = 10.0    # diferencia de luz para aceptar el borde
SALTO_CLARO = 50.0     # desde acá, más contraste no hace más creíble a un borde
PARECIDO = 0.6         # parte del mejor puntaje que alcanza para ser candidata
LUZ_MINIMA = 25.0      # por debajo, la imagen es demasiado oscura para decidir
CERCANIA = 20          # filas: dos candidatas más cerca que esto son el mismo borde


@dataclass(frozen=True)
class Cortina:
    tapado: float | None  # 0 = alta, 1 = hasta el piso; None = no se pudo medir
    motivo: str = ""


def enderezar(pixeles: np.ndarray, poligono: Poligono) -> np.ndarray:
    """Lleva la cochera a un rectángulo de frente. Requiere 4 puntos."""
    alto, ancho = pixeles.shape[:2]
    puntos = a_pixeles(poligono, ancho, alto).astype(np.float32)
    # Ordena: arriba-izquierda, arriba-derecha, abajo-derecha, abajo-izquierda.
    por_altura = puntos[np.argsort(puntos[:, 1])]
    arriba = por_altura[:2][np.argsort(por_altura[:2, 0])]
    abajo = por_altura[2:][np.argsort(por_altura[2:, 0])]
    origen = np.float32([arriba[0], arriba[1], abajo[1], abajo[0]])
    destino = np.float32([[0, 0], [ANCHO - 1, 0], [ANCHO - 1, ALTO - 1], [0, ALTO - 1]])
    return cv2.warpPerspective(pixeles, cv2.getPerspectiveTransform(origen, destino), (ANCHO, ALTO))


def medir(pixeles: np.ndarray, poligono: Poligono) -> Cortina:
    frente = cv2.cvtColor(enderezar(pixeles, poligono), cv2.COLOR_BGR2GRAY).astype(np.float32)
    if frente.mean() < LUZ_MINIMA:
        return Cortina(None, "imagen muy oscura")
    puntaje = np.minimum(_lineas(frente), SALTO_CLARO)
    if puntaje.max() < SALTO_MINIMO:
        return Cortina(None, "no se distingue el borde de la cortina")
    # Debajo de la cortina puede haber otras líneas (el piso, el fondo): vale la de más arriba.
    primera = int(np.argmax(puntaje >= PARECIDO * puntaje.max()))
    return Cortina((primera + int(np.argmax(puntaje[primera:primera + CERCANIA]))) / ALTO)


def _lineas(frente: np.ndarray) -> np.ndarray:
    """Para cada altura, qué tan marcada es la mejor línea que cruza todo el ancho."""
    margen = ANCHO // 12  # evita los postes de los costados
    perfiles = np.stack([np.median(franja, axis=1)
                         for franja in np.array_split(frente[:, margen:-margen], FRANJAS, axis=1)])
    suma = np.hstack([np.zeros((FRANJAS, 1)), np.cumsum(perfiles, axis=1)])
    medias = (suma[:, VENTANA:] - suma[:, :-VENTANA]) / VENTANA
    saltos = np.zeros((FRANJAS, ALTO))
    saltos[:, VENTANA:ALTO - VENTANA + 1] = medias[:, VENTANA:] - medias[:, :-VENTANA]

    puntaje = np.zeros(ALTO)
    alturas = np.arange(ALTO)
    for inclinacion in range(-INCLINACION_MAXIMA, INCLINACION_MAXIMA + 1, 5):
        corrimiento = np.round(np.linspace(-0.5, 0.5, FRANJAS) * inclinacion).astype(int)
        filas = np.clip(alturas[None] + corrimiento[:, None], 0, ALTO - 1)
        linea = np.take_along_axis(saltos, filas, axis=1)
        # El percentil bajo exige que casi todo el ancho tenga el salto, y en el mismo sentido.
        for sentido in (linea, -linea):
            puntaje = np.maximum(puntaje, np.percentile(sentido, 20, axis=0))
    return puntaje
