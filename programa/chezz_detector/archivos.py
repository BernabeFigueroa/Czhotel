"""Lectura, escritura y vencimiento de archivos locales."""
from __future__ import annotations

import msvcrt
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np


def escribir_atomico(archivo: Path, contenido: bytes) -> None:
    """Evita dejar un archivo a medio escribir si se corta la luz."""
    archivo.parent.mkdir(parents=True, exist_ok=True)
    temporal = archivo.with_name(archivo.name + ".tmp")
    temporal.write_bytes(contenido)
    os.replace(temporal, archivo)


# cv2.imread/imwrite fallan en Windows con rutas con caracteres especiales;
# por eso se codifica en memoria y los archivos los maneja Python.
def guardar_jpg(archivo: Path, pixeles: np.ndarray) -> None:
    ok, datos = cv2.imencode(".jpg", pixeles, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise OSError("No se pudo codificar la imagen")
    escribir_atomico(archivo, datos.tobytes())


def leer_imagen(archivo: Path) -> np.ndarray:
    pixeles = cv2.imdecode(np.frombuffer(archivo.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if pixeles is None:
        raise OSError(f"{archivo} no es una imagen válida")
    return pixeles


def ruta_imagen(carpeta: Path, camara_id: str, momento: datetime) -> Path:
    local = momento.astimezone()
    return carpeta / camara_id / f"{local:%Y-%m-%d}" / f"{local:%H-%M-%S}-{local.microsecond // 1000:03d}.jpg"


@contextmanager
def uso_exclusivo(archivo: Path) -> Iterator[None]:
    """Impide abrir dos veces el detector, que registraría todo por duplicado."""
    with archivo.open("a+") as bloqueo:
        bloqueo.seek(0)
        try:
            msvcrt.locking(bloqueo.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise OSError("El detector ya está en funcionamiento en esta PC") from error
        yield


def borrar_vencidas(carpeta: Path, dias: int, ahora: float | None = None) -> int:
    """Borra las imágenes .jpg más viejas que `dias`. No toca ningún otro archivo."""
    limite = (time.time() if ahora is None else ahora) - dias * 86_400
    borradas = 0
    for archivo in carpeta.rglob("*.jpg"):
        if archivo.stat().st_mtime < limite:
            archivo.unlink()
            borradas += 1
    return borradas
