"""Abre y cierra estadías a partir del estado de una cochera. Solo lógica: no lee cámaras ni guarda.

- Ocupada durante `abrir` seguidos abre la estadía; vacía durante `cerrar` seguidos la cierra.
- El inicio y el fin son la hora del primer cambio, no la de la confirmación.
- Una lectura equivocada de pocos segundos no reinicia la cuenta (ver ERROR_BREVE).
- "Desconocido" y la falta de imagen no suman tiempo, y nunca abren ni cierran.
- Si no hubo imagen por más de `sin_imagen`, no se sabe cuándo fue el cambio: se
  vuelve a contar desde cero y la hora queda marcada como incierta.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .estado import Estado, Lectura

CERO = timedelta(0)


@dataclass(frozen=True)
class Tiempos:
    abrir: timedelta = timedelta(minutes=5)
    cerrar: timedelta = timedelta(minutes=3)
    sin_imagen: timedelta = timedelta(seconds=60)
    # Dos lecturas más separadas que esto no cuentan como tiempo seguido.
    paso: timedelta = timedelta(seconds=10)
    # Personas vistas con menos de esta separación forman un solo aviso.
    aviso: timedelta = timedelta(minutes=15)


def _id() -> str:
    return str(uuid.uuid4())


@dataclass
class Estadia:
    habitacion: int
    inicio: datetime
    inicio_incierto: bool
    visto: datetime  # última lectura segura; permite medir el hueco tras un reinicio
    fin: datetime | None = None
    fin_incierto: bool = False
    segundos_sin_imagen: float = 0
    vehiculo: str | None = None
    foto_inicio: str | None = None  # nombre del archivo
    foto_fin: str | None = None
    id: str = field(default_factory=_id)


@dataclass
class Aviso:
    """Se vio una persona en una cochera vacía y sin estadía, como cuando llega un remis."""
    habitacion: int
    inicio: datetime
    fin: datetime
    estadia_id: str | None = None  # si después se abrió una estadía, el aviso queda explicado
    foto: str | None = None  # nombre del archivo
    id: str = field(default_factory=_id)


# Lo que puede durar una lectura equivocada sin que se descarte el cambio.
ERROR_BREVE = timedelta(seconds=30)
HUECO_LARGO = timedelta(minutes=15)


@dataclass
class _Candidata:
    desde: datetime
    incierta: bool
    acumulado: timedelta = CERO
    en_contra: timedelta = CERO  # tiempo leído al revés desde que empezó
    en_contra_desde: datetime | None = None
    vehiculo: str | None = None


class Seguidor:
    """Sigue una habitación. `leer` devuelve lo que cambió y hay que guardar."""

    def __init__(self, habitacion: int, tiempos: Tiempos, abierta: Estadia | None = None):
        self.habitacion = habitacion
        self.abierta = abierta
        self._t = tiempos
        self._candidata: _Candidata | None = None
        self._aviso: Aviso | None = None
        self._ultima: datetime | None = None
        self._ultima_segura = abierta.visto if abierta else None

    @property
    def cambio_desde(self) -> datetime | None:
        """Hora del posible cambio que se está confirmando."""
        return self._candidata.desde if self._candidata else None

    @property
    def ultima_segura(self) -> datetime | None:
        return self._ultima_segura

    @property
    def ocupada_desde(self) -> datetime | None:
        """Desde cuándo se ve ocupada, aunque todavía no se haya confirmado."""
        return self.abierta.inicio if self.abierta else self.cambio_desde

    def leer(self, lectura: Lectura) -> list[Estadia | Aviso]:
        ahora = lectura.momento
        anterior = self._ultima or self._ultima_segura
        if anterior and ahora <= anterior:
            if anterior - ahora <= self._t.sin_imagen:
                return []  # ajuste chico del reloj
            self._ultima_segura = None  # el reloj retrocedió: no se puede medir el hueco
        self._ultima = ahora
        if lectura.estado is Estado.DESCONOCIDO:
            return []  # no suma tiempo, pero tampoco borra lo que ya se vio

        hueco = ahora - self._ultima_segura if self._ultima_segura else None
        cortado = hueco is None or hueco > self._t.sin_imagen
        seguido = hueco is not None and hueco <= self._t.paso
        self._ultima_segura = ahora
        if cortado:
            self._candidata = None
        avisar_hueco: list[Estadia | Aviso] = []
        if self.abierta:
            self.abierta.visto = ahora
            if cortado and hueco:
                self.abierta.segundos_sin_imagen += hueco.total_seconds()
                if hueco >= HUECO_LARGO:  # se envía enseguida: ese tiempo no se cobra
                    avisar_hueco = [self.abierta]

        ocupada = lectura.estado is Estado.OCUPADA
        if ocupada == bool(self.abierta):  # sigue como estaba
            self._contradecir(ahora, hueco if seguido else CERO)
            if self.abierta and lectura.vehiculo and not self.abierta.vehiculo:
                self.abierta.vehiculo = lectura.vehiculo
                return [self.abierta]
            return self._avisar(ahora) if lectura.estado is Estado.REVISAR and not self.abierta else avisar_hueco

        if self._candidata is None:
            self._candidata = _Candidata(ahora, cortado)
        elif seguido:
            self._candidata.acumulado += hueco
        self._candidata.en_contra_desde = None
        self._candidata.vehiculo = self._candidata.vehiculo or lectura.vehiculo
        if self._candidata.acumulado < (self._t.abrir if ocupada else self._t.cerrar):
            return avisar_hueco
        return self._abrir(ahora) if ocupada else self._cerrar()

    def _contradecir(self, ahora: datetime, tiempo: timedelta) -> None:
        """Una lectura suelta al revés no borra el cambio que se está confirmando; varias seguidas sí."""
        c = self._candidata
        if c is None:
            return
        c.en_contra += tiempo
        c.en_contra_desde = c.en_contra_desde or ahora
        if ahora - c.en_contra_desde >= ERROR_BREVE or c.en_contra > c.acumulado + ERROR_BREVE:
            self._candidata = None

    def _abrir(self, ahora: datetime) -> list[Estadia | Aviso]:
        c, self._candidata = self._candidata, None
        self.abierta = Estadia(self.habitacion, c.desde, c.incierta, ahora, vehiculo=c.vehiculo)
        cambios: list[Estadia | Aviso] = [self.abierta]
        if self._aviso and c.desde - self._aviso.fin <= self._t.aviso:
            self._aviso.estadia_id = self.abierta.id
            cambios.append(self._aviso)
        self._aviso = None
        return cambios

    def _cerrar(self) -> list[Estadia | Aviso]:
        c, self._candidata = self._candidata, None
        cerrada, self.abierta = self.abierta, None
        cerrada.fin = max(c.desde, cerrada.inicio)
        cerrada.fin_incierto = c.incierta
        return [cerrada]

    def _avisar(self, ahora: datetime) -> list[Estadia | Aviso]:
        if self._aviso and CERO <= ahora - self._aviso.fin <= self._t.aviso:
            self._aviso.fin = ahora
        else:
            self._aviso = Aviso(self.habitacion, ahora, ahora)
        return [self._aviso]
