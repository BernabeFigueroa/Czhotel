"""Polígonos de las cocheras.

Se guardan en proporción (0 a 1) y no en píxeles, para que sirvan igual en el
canal principal y en el secundario, que tienen distinta resolución.
"""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from .archivos import escribir_atomico

Punto = tuple[float, float]
Poligono = list[Punto]
AREA_MINIMA = 0.0005  # 0,05 % de la imagen: menos que eso es un clic accidental


def error_poligono(puntos: Poligono) -> str | None:
    if len(puntos) < 3:
        return "faltan puntos (minimo 3)"
    if any(not (0 <= x <= 1 and 0 <= y <= 1) for x, y in puntos):
        return "hay puntos fuera de la imagen"
    n = len(puntos)
    lados = [(puntos[i], puntos[(i + 1) % n]) for i in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            contiguos = j == i + 1 or (i == 0 and j == n - 1)
            if not contiguos and _se_cruzan(*lados[i], *lados[j]):
                return "las lineas se cruzan"
    area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in lados)) / 2
    if area < AREA_MINIMA:
        return "el area es muy chica"
    return None


def _giro(a: Punto, b: Punto, c: Punto) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _se_cruzan(a: Punto, b: Punto, c: Punto, d: Punto) -> bool:
    return _giro(a, b, c) * _giro(a, b, d) < 0 and _giro(c, d, a) * _giro(c, d, b) < 0


def cargar(archivo: Path) -> dict[str, dict[int, Poligono]]:
    if not archivo.exists():
        return {}
    try:
        crudo = json.loads(archivo.read_text(encoding="utf-8"))
        resultado = {
            camara: {int(h): [(float(x), float(y)) for x, y in puntos] for h, puntos in cocheras.items()}
            for camara, cocheras in crudo["camaras"].items()
        }
    except (json.JSONDecodeError, KeyError, TypeError, ValueError, AttributeError) as error:
        raise ValueError(f"{archivo} no es válido: {error!r}") from error
    for camara, cocheras in resultado.items():
        for habitacion, puntos in cocheras.items():
            if problema := error_poligono(puntos):
                raise ValueError(f"{archivo}: cámara {camara}, habitación {habitacion}: {problema}")
    return resultado


def guardar(archivo: Path, camara_id: str, cocheras: dict[int, Poligono]) -> None:
    """Reemplaza las cocheras de una cámara y conserva las de las demás."""
    todas = cargar(archivo)
    todas[camara_id] = cocheras
    contenido = {
        "version": 1,
        "camaras": {
            c: {str(h): [[round(x, 5), round(y, 5)] for x, y in p] for h, p in sorted(hs.items())}
            for c, hs in sorted(todas.items())
        },
    }
    escribir_atomico(archivo, json.dumps(contenido, indent=2).encode("utf-8"))


def a_pixeles(puntos: Poligono, ancho: int, alto: int) -> np.ndarray:
    return np.array([[round(x * (ancho - 1)), round(y * (alto - 1))] for x, y in puntos], np.int32)


def tapar_exterior(pixeles: np.ndarray, cocheras: dict[int, Poligono]) -> np.ndarray:
    """Deja visible solo el interior de las cocheras; el resto queda negro."""
    alto, ancho = pixeles.shape[:2]
    mascara = np.zeros((alto, ancho), np.uint8)
    for puntos in cocheras.values():
        cv2.fillPoly(mascara, [a_pixeles(puntos, ancho, alto)], 255)
    return cv2.bitwise_and(pixeles, pixeles, mask=mascara)
