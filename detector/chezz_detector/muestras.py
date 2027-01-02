"""Guarda fotos de las cocheras durante una semana, para enseñarle al programa cómo se ve cada una.

Son archivos sueltos en esta PC: no se envían a ningún lado y se borran solos con las demás fotos.
Si algo falla, el registro de estadías sigue igual.
"""
from __future__ import annotations

import logging
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from . import archivos, cocheras
from .cocheras import Poligono
from .estado import Estado, Lectura
from .fuentes import Imagen

log = logging.getLogger(__name__)
DURACION = timedelta(days=7)
CADA_RUTINA = timedelta(minutes=20)
CADA_DUDA = timedelta(minutes=5)
CADA_CAMBIO = timedelta(minutes=1)  # si titila entre dos estados, no guarda cada imagen
DUDOSO = (0.35, 0.65)   # tapado: cerca del límite entre alta y baja, aunque se haya decidido
MARGEN = 0.12           # borde alrededor de la cochera: la medida de nitidez mira los postes
LIBRE_MINIMO = 5 * 1024 ** 3  # con menos espacio en el disco no guarda: lo necesita el registro


def iniciar(carpeta: Path, ahora: datetime) -> datetime:
    """Devuelve hasta cuándo guardar. La fecha queda anotada, para que un reinicio no empiece de nuevo."""
    archivo = carpeta / "desde.txt"
    try:
        desde = datetime.fromisoformat(archivo.read_text(encoding="ascii").strip())
        return desde + DURACION if desde.tzinfo else ahora
    except FileNotFoundError:
        archivos.escribir_atomico(archivo, ahora.isoformat().encode("ascii"))
        return ahora + DURACION
    except ValueError:
        log.warning("%s no es válido: no se guardan fotos para aprender", archivo)
        return ahora


class Muestrario:
    def __init__(self, carpeta: Path, marcadas: dict[int, Poligono], hasta: datetime):
        self._carpeta = carpeta
        self._marcadas = marcadas
        self._hasta = hasta
        self._ultima: dict[int, tuple[datetime, Estado]] = {}

    def mirar(self, imagen: Imagen, lecturas: dict[int, Lectura]) -> None:
        if imagen.momento >= self._hasta:
            return
        elegidas = {h: m for h, lectura in lecturas.items() if (m := self._motivo(h, lectura))}
        if not elegidas:
            return
        try:
            hay_lugar = shutil.disk_usage(self._carpeta).free >= LIBRE_MINIMO
            for habitacion, motivo in elegidas.items():
                # Se anota aunque falle: no debe reintentar con cada imagen.
                self._ultima[habitacion] = (imagen.momento, lecturas[habitacion].estado)
                if hay_lugar:
                    archivos.guardar_jpg(self._ruta(habitacion, lecturas[habitacion], motivo),
                                         _recortar(imagen.pixeles, self._marcadas[habitacion]))
        except OSError as error:
            log.error("No se pudo guardar una foto para aprender: %s", error)

    def _motivo(self, habitacion: int, lectura: Lectura) -> str | None:
        if habitacion not in self._ultima:
            return "rutina"
        momento, estado = self._ultima[habitacion]
        paso = abs(lectura.momento - momento)  # abs: si atrasan el reloj no deja de guardar
        if lectura.estado is not estado and paso >= CADA_CAMBIO:
            return "cambio"
        if _es_dudosa(lectura) and paso >= CADA_DUDA:
            return "duda"
        return "rutina" if paso >= CADA_RUTINA else None

    def _ruta(self, habitacion: int, lectura: Lectura, motivo: str) -> Path:
        """Lo que leyó el programa va en el nombre: HAB10/2027-01-02/21-32-05_cambio_ocupada_096_auto.jpg"""
        local = lectura.momento.astimezone()
        tapado = "nose" if lectura.tapado is None else f"{round(lectura.tapado * 100):03d}"
        partes = (f"{local:%H-%M-%S}", motivo, lectura.estado.value, tapado, lectura.vehiculo or "sin")
        return self._carpeta / f"HAB{habitacion}" / f"{local:%Y-%m-%d}" / ("_".join(partes) + ".jpg")


def _es_dudosa(lectura: Lectura) -> bool:
    cerca = lectura.tapado is not None and DUDOSO[0] <= lectura.tapado <= DUDOSO[1]
    return lectura.estado in (Estado.DESCONOCIDO, Estado.REVISAR) or cerca


def _recortar(pixeles: np.ndarray, puntos: Poligono) -> np.ndarray:
    alto, ancho = pixeles.shape[:2]
    contorno = cocheras.a_pixeles(puntos, ancho, alto)
    (x1, y1), (x2, y2) = contorno.min(axis=0), contorno.max(axis=0)
    mx, my = round((x2 - x1) * MARGEN), round((y2 - y1) * MARGEN)
    return pixeles[max(0, y1 - my):y2 + my, max(0, x1 - mx):x2 + mx]
