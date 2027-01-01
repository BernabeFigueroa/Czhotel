"""Dice si una cochera se sigue viendo igual que cuando se reconoció un vehículo adentro.

El modelo pierde por momentos a los vehículos, sobre todo con poca luz. Si la escena no
cambió, el vehículo no se fue. Se comparan los bordes y no los colores, para que la luz
no importe: la misma escena da más de 0,9 y con el vehículo ido, menos de 0,6.
"""
from __future__ import annotations

import cv2
import numpy as np

IGUAL = 0.75
CASI_IDENTICA = 0.85  # desde acá se actualiza la referencia, para acompañar el cambio de luz
DESDE, HASTA = 70, 196  # filas de la cochera enderezada: debajo de la cortina alta
COSTADO = 6
MOVER_X, MOVER_Y = 2, 3  # la cámara puede vibrar un poco


def rasgos(derecho: np.ndarray) -> np.ndarray:
    gris = cv2.GaussianBlur(cv2.cvtColor(derecho, cv2.COLOR_BGR2GRAY).astype(np.float32), (0, 0), 2)
    bordes = np.dstack([cv2.Sobel(gris, cv2.CV_32F, 1, 0), cv2.Sobel(gris, cv2.CV_32F, 0, 1)])
    bordes = bordes[DESDE:HASTA, COSTADO:-COSTADO]
    fuerza = np.sqrt(cv2.GaussianBlur((bordes ** 2).sum(axis=2), (0, 0), 12)) + 4
    return bordes / fuerza[..., None]


def parecido(a: np.ndarray, b: np.ndarray) -> float:
    """1 = la misma escena; alrededor de 0 = no tienen nada que ver."""
    alto, ancho = a.shape[:2]
    centro = b[MOVER_Y:-MOVER_Y, MOVER_X:-MOVER_X]
    mejor = -1.0
    for dx in (-MOVER_X, 0, MOVER_X):
        for dy in (-MOVER_Y, 0, MOVER_Y):
            corrida = a[MOVER_Y + dy:alto - MOVER_Y + dy, MOVER_X + dx:ancho - MOVER_X + dx]
            tamano = float(np.sqrt((corrida ** 2).sum() * (centro ** 2).sum()))
            if tamano > 1e-6:
                mejor = max(mejor, float((corrida * centro).sum()) / tamano)
    return mejor
