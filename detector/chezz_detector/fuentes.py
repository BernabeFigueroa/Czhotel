"""Fuentes de imágenes: cámara RTSP con reconexión, o archivo de video para pruebas."""
from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Se define antes de cargar OpenCV. FFmpeg escribe sus errores directo en la
# consola, sin pasar por nuestro registro; un test verifica que no muestre la clave.
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")

import cv2  # noqa: E402
import numpy as np  # noqa: E402

log = logging.getLogger(__name__)

ESPERA_INICIAL = 2.0
# Hikvision puede bloquear la IP tras varios ingresos fallidos: no insistir rápido.
ESPERA_MAXIMA = 60.0
LIMITE_CONEXION_MS = 10_000


class ErrorFuente(Exception):
    pass


@dataclass(frozen=True)
class Imagen:
    momento: datetime  # siempre en UTC
    pixeles: np.ndarray


def abrir_rtsp(url: str) -> cv2.VideoCapture:
    return cv2.VideoCapture(url, cv2.CAP_FFMPEG, [
        cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, LIMITE_CONEXION_MS,
        cv2.CAP_PROP_READ_TIMEOUT_MSEC, LIMITE_CONEXION_MS,
    ])


def imagenes_camara(
    camara_id: str,
    url: str,
    intervalo: float,
    detener: threading.Event,
    abrir: Callable[[str], cv2.VideoCapture] = abrir_rtsp,
    reloj: Callable[[], float] = time.monotonic,
    espera_inicial: float = ESPERA_INICIAL,
) -> Iterator[Imagen]:
    """Entrega una imagen por intervalo y se reconecta hasta que se pida detener."""
    espera = espera_inicial
    while not detener.is_set():
        captura = abrir(url)
        try:
            if captura.isOpened():
                log.info("Cámara %s: conectada", camara_id)
                proxima = reloj()
                # Se leen todos los cuadros para no acumular atraso; se usa uno por intervalo.
                while not detener.is_set() and captura.grab():
                    if reloj() < proxima:
                        continue
                    ok, pixeles = captura.retrieve()
                    if not ok or pixeles is None:
                        break
                    espera = espera_inicial
                    proxima = reloj() + intervalo
                    yield Imagen(datetime.now(timezone.utc), pixeles)
        finally:
            captura.release()
        if detener.is_set():
            return
        log.warning("Cámara %s: sin imagen, reintento en %.0f s", camara_id, espera)
        detener.wait(espera)
        espera = min(espera * 2, ESPERA_MAXIMA)


def imagenes_video(archivo: Path, intervalo: float, inicio: datetime, desde: float = 0) -> Iterator[Imagen]:
    """Recorre un video tan rápido como se pueda; la hora surge de la posición en el video."""
    if not archivo.is_file():
        raise ErrorFuente(f"No existe el video {archivo}")
    captura = cv2.VideoCapture(str(archivo))
    try:
        if not captura.isOpened():
            raise ErrorFuente(f"No se pudo abrir el video {archivo}. Probá exportarlo como MP4.")
        fps = captura.get(cv2.CAP_PROP_FPS)
        if not 1 <= fps <= 240:
            raise ErrorFuente(f"El video {archivo} no informa una velocidad válida ({fps} fps)")
        numero, proximo = 0, desde
        while captura.grab():
            segundo = numero / fps
            numero += 1
            if segundo + 1e-6 < proximo:
                continue
            ok, pixeles = captura.retrieve()
            if not ok or pixeles is None:
                return
            proximo += intervalo
            yield Imagen(inicio + timedelta(seconds=segundo), pixeles)
    finally:
        captura.release()
