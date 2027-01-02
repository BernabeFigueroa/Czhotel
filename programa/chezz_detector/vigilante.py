"""Une el análisis de imágenes, las estadías y la base local para una cámara."""
from __future__ import annotations

import logging
import sqlite3
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import numpy as np

from . import archivos, cocheras
from .almacen import Almacen
from .cocheras import Poligono
from .estadias import Aviso, Estadia, Seguidor, Tiempos
from .estado import Analizador, Estado, Lectura
from .fuentes import Imagen
from .muestras import Muestrario
from .posicion import Vigia
from .sincronizador import Tablero

log = logging.getLogger(__name__)
CADA_CUANTO_ANOTAR = timedelta(seconds=30)


def foto_cochera(pixeles: np.ndarray, puntos: Poligono) -> np.ndarray:
    """Recorta una sola cochera y tapa lo que queda afuera."""
    alto, ancho = pixeles.shape[:2]
    contorno = cocheras.a_pixeles(puntos, ancho, alto)
    (x1, y1), (x2, y2) = contorno.min(axis=0), contorno.max(axis=0)
    return cocheras.tapar_exterior(pixeles, {0: puntos})[y1:y2 + 1, x1:x2 + 1]


class Vigilante:
    def __init__(self, camara_id: str, marcadas: dict[int, Poligono], analizador: Analizador,
                 almacen: Almacen, tiempos: Tiempos, fotos: Path | None,
                 tablero: Tablero | None = None, vigia: Vigia | None = None,
                 muestrario: Muestrario | None = None):
        self._camara = camara_id
        self._marcadas = marcadas
        self._analizador = analizador
        self._almacen = almacen
        self._fotos = fotos
        self._tablero = tablero or Tablero({})
        self._vigia = vigia
        self._muestrario = muestrario
        self._seguidores = {h: Seguidor(h, tiempos, almacen.abierta(h)) for h in marcadas}
        self._foto_cambio: dict[int, np.ndarray] = {}
        self._sin_guardar: dict[str, Estadia | Aviso] = {}
        self._anotado = {}

    def procesar(self, imagen: Imagen) -> list[Estadia | Aviso]:
        lecturas = self._analizador.procesar(imagen, {h for h, s in self._seguidores.items() if s.abierta})
        if self._vigia:
            self._vigia.revisar(imagen)
            if not self._vigia.confiable:  # las marcas no coinciden: no se abre ni se cierra nada
                lecturas = {h: replace(lectura, estado=Estado.DESCONOCIDO, motivo="la cámara se movió", vehiculo=None)
                            for h, lectura in lecturas.items()}
        # Con la cámara corrida, el recorte no muestra la cochera que dice.
        if self._muestrario and (not self._vigia or self._vigia.confiable):
            self._muestrario.mirar(imagen, lecturas)
        with self._tablero.candado:
            self._tablero.anotar_imagen(self._camara, imagen.momento)
            if self._vigia:
                self._tablero.anotar_posicion(self._camara, self._vigia.posicion.value, self._vigia.desde)
            return self._registrar(imagen, lecturas)

    def _registrar(self, imagen: Imagen, lecturas: dict[int, Lectura]) -> list[Estadia | Aviso]:
        todos = []
        for habitacion, lectura in lecturas.items():
            seguidor = self._seguidores[habitacion]
            anterior = seguidor.abierta
            cambios = seguidor.leer(lectura)
            if self._fotos and seguidor.cambio_desde == lectura.momento:
                self._foto_cambio[habitacion] = foto_cochera(imagen.pixeles, self._marcadas[habitacion])
            for cambio in cambios:
                # Solo al abrir y al cerrar: otro aviso no debe gastar la foto del cambio que se está confirmando.
                if isinstance(cambio, Estadia) and (cambio.fin or cambio is not anterior):
                    self._guardar_foto(cambio)
                elif isinstance(cambio, Aviso) and lectura.persona and not cambio.foto:
                    self._foto_persona(cambio, imagen)
                self._sin_guardar[cambio.id] = cambio
            self._guardar_pendientes()
            self._anotar(seguidor)
            self._mostrar(seguidor)
            todos += cambios
        return todos

    def _mostrar(self, seguidor: Seguidor) -> None:
        # Con algo sin guardar, el sistema recibiría el estado nuevo sin la estadía que lo explica.
        sin_guardar = any(d.habitacion == seguidor.habitacion for d in self._sin_guardar.values())
        if sin_guardar or seguidor.ultima_segura is None:
            self._tablero.olvidar(seguidor.habitacion)
        else:
            self._tablero.anotar(seguidor.habitacion, seguidor.ultima_segura, seguidor.ocupada_desde)

    def _guardar_pendientes(self) -> None:
        """Si la base falla (disco lleno, bloqueo), reintenta con la próxima imagen."""
        for dato_id, dato in list(self._sin_guardar.items()):
            try:
                self._almacen.guardar(self._camara, dato)
                del self._sin_guardar[dato_id]
            except sqlite3.Error as error:
                log.error("HAB %d: no se pudo guardar, se reintenta: %s", dato.habitacion, error)
                return  # en orden: el cierre de una estadía va antes que la siguiente apertura

    def _foto_persona(self, aviso: Aviso, imagen: Imagen) -> None:
        if self._fotos:
            aviso.foto = self._escribir(aviso, "aviso", foto_cochera(imagen.pixeles, self._marcadas[aviso.habitacion]))

    def _guardar_foto(self, estadia: Estadia) -> None:
        pixeles = self._foto_cambio.pop(estadia.habitacion, None)
        if pixeles is None or not self._fotos:
            return
        cual = "fin" if estadia.fin else "inicio"
        if nombre := self._escribir(estadia, cual, pixeles):
            setattr(estadia, f"foto_{cual}", nombre)

    def _escribir(self, dato: Estadia | Aviso, cual: str, pixeles: np.ndarray) -> str | None:
        nombre = f"{dato.id}-{cual}.jpg"
        try:
            archivos.guardar_jpg(self._fotos / nombre, pixeles)
        except OSError as error:
            log.error("HAB %d: no se pudo guardar la foto: %s", dato.habitacion, error)
            return None
        return nombre

    def _anotar(self, seguidor: Seguidor) -> None:
        estadia = seguidor.abierta
        if not estadia or estadia.id in self._sin_guardar:
            return
        anterior = self._anotado.get(seguidor.habitacion)
        if anterior and timedelta(0) <= estadia.visto - anterior < CADA_CUANTO_ANOTAR:
            return
        try:
            self._almacen.anotar_visto(estadia)
            self._anotado[seguidor.habitacion] = estadia.visto
        except sqlite3.Error as error:
            log.error("HAB %d: no se pudo anotar la última lectura: %s", seguidor.habitacion, error)
