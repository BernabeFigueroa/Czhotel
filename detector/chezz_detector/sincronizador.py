"""Envía al sistema del hotel lo guardado en la base local.

Corre en su propio hilo: si no hay internet, la vigilancia sigue y lo pendiente
se envía después. Cada dato lleva su ID y versión, así que reenviar no duplica.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .almacen import Almacen

log = logging.getLogger(__name__)
CADA_SEGUNDOS = 60
ESPERA_SEGUNDOS = 60  # el servidor puede tardar en despertarse
LOTE = 100
RECIENTE = timedelta(seconds=60)


class ErrorEnvio(Exception):
    """No se pudo enviar. El mensaje no incluye la clave."""

    def __init__(self, mensaje: str, codigo: int | None = None):
        super().__init__(mensaje)
        self.codigo = codigo


@dataclass
class Tablero:
    """Lo último que se vio. `cambio` despierta al envío sin esperar el minuto.

    Quien guarda en la base y actualiza el tablero toma `candado`, para que un
    envío nunca mezcle una estadía vieja con un estado nuevo.
    """
    camaras: dict[str, tuple[int, ...]]
    ultima_imagen: dict[str, datetime] = field(default_factory=dict)
    imagen_desde: dict[str, datetime] = field(default_factory=dict)  # sin cortes
    # Por habitación: hora de la última lectura segura y desde cuándo está ocupada.
    estados: dict[int, tuple[datetime, datetime | None]] = field(default_factory=dict)
    posiciones: dict[str, tuple[str, datetime]] = field(default_factory=dict)  # solo cámaras movidas o distintas
    candado: threading.RLock = field(default_factory=threading.RLock)
    cambio: threading.Event = field(default_factory=threading.Event)

    def anotar_imagen(self, camara: str, momento: datetime) -> None:
        anterior = self.ultima_imagen.get(camara)
        if anterior is None or not timedelta(0) <= momento - anterior <= RECIENTE:
            self.imagen_desde[camara] = momento
        self.ultima_imagen[camara] = momento

    def anotar(self, habitacion: int, visto: datetime, desde: datetime | None) -> None:
        anterior = self.estados.get(habitacion)
        self.estados[habitacion] = (visto, desde)
        if anterior is None or anterior[1] != desde:
            self.cambio.set()

    def anotar_posicion(self, camara: str, posicion: str, desde: datetime | None) -> None:
        anterior = self.posiciones.pop(camara, None)
        if desde:
            self.posiciones[camara] = (posicion, desde)
        if self.posiciones.get(camara) != anterior:
            self.cambio.set()

    def olvidar(self, habitacion: int) -> None:
        self.estados.pop(habitacion, None)


class _SinRedirecciones(urllib.request.HTTPRedirectHandler):
    """La clave no debe viajar a otra dirección."""

    def redirect_request(self, *args, **kwargs):
        return None


class Sistema:
    """Los pedidos que el detector puede hacerle al sistema del hotel."""

    def __init__(self, direccion: str, clave: str):
        self._direccion = direccion
        self._clave = clave
        self._abridor = urllib.request.build_opener(_SinRedirecciones)

    def enviar(self, datos: dict) -> None:
        self._pedir("POST", "sync", "application/json", json.dumps(datos).encode())

    def enviar_foto(self, estadia_id: str, cual: str, jpg: bytes) -> None:
        self._pedir("PUT", f"fotos/{estadia_id}/{cual}", "image/jpeg", jpg)

    def enviar_pasos(self, pasos: list[dict]) -> None:
        self._pedir("POST", "pasos", "application/json", json.dumps({"pasos": pasos}).encode())

    def _pedir(self, metodo: str, ruta: str, tipo: str, cuerpo: bytes) -> None:
        pedido = urllib.request.Request(
            f"{self._direccion}/api/detector/{ruta}", cuerpo, method=metodo,
            headers={"Content-Type": tipo, "Authorization": f"Bearer {self._clave}",
                     "User-Agent": "detector-camaras"})
        try:
            with self._abridor.open(pedido, timeout=ESPERA_SEGUNDOS) as respuesta:
                if json.load(respuesta).get("success") is not True:
                    raise ErrorEnvio("el sistema dio una respuesta inesperada")
        except urllib.error.HTTPError as error:
            error.close()
            motivo = {401: "el sistema rechazó DETECTOR_TOKEN", 404: "el sistema no tiene activada la recepción",
                      400: "el sistema no entendió los datos"}.get(error.code, f"el sistema respondió {error.code}")
            raise ErrorEnvio(motivo, error.code) from error
        except (OSError, ValueError) as error:
            raise ErrorEnvio(f"sin conexión con el sistema ({type(error).__name__})") from error


def _iso(momento: datetime | None) -> str | None:
    return momento.isoformat() if momento else None


def _posicion(dato: tuple[str, datetime] | None) -> dict | None:
    return {"estado": dato[0], "desde": dato[1].isoformat()} if dato else None


def _estadia(f: dict) -> dict:
    return {"id": f["id"], "version": f["version"], "camara": f["camara"], "habitacion": f["habitacion"],
            "inicio": f["inicio"], "inicioIncierto": bool(f["inicio_incierto"]),
            "fin": f["fin"], "finIncierto": bool(f["fin_incierto"]),
            "segundosSinImagen": f["segundos_sin_imagen"], "vehiculo": f["vehiculo"]}


def _aviso(f: dict) -> dict:
    return {"id": f["id"], "version": f["version"], "camara": f["camara"], "habitacion": f["habitacion"],
            "inicio": f["inicio"], "fin": f["fin"], "estadiaId": f["estadia_id"]}


class Sincronizador:
    def __init__(self, base: Path, tablero: Tablero, enviar: Callable[[dict], None],
                 enviar_foto: Callable[[str, str, bytes], None] | None = None, fotos: Path | None = None,
                 reloj: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 enviar_pasos: Callable[[list[dict]], None] | None = None):
        self._base = base
        self._tablero = tablero
        self._enviar = enviar
        self._reloj = reloj
        self._enviar_foto = enviar_foto
        self._enviar_pasos = enviar_pasos
        self._fotos = fotos
        self._fallando = False

    def trabajar(self, detener: threading.Event) -> None:
        almacen = Almacen(self._base)
        try:
            while not detener.is_set():
                self._tablero.cambio.clear()
                salio = self.intentar(almacen)
                if salio:
                    self._tablero.cambio.wait(CADA_SEGUNDOS)
                else:
                    detener.wait(CADA_SEGUNDOS / 2)
            self.intentar(almacen)  # lo último, antes de cerrar
        finally:
            almacen.cerrar()

    def intentar(self, almacen: Almacen) -> bool:
        try:
            while self._un_lote(almacen):
                pass
            self._enviar_fotos(almacen)
            self._enviar_entradas(almacen)  # al final: si falla, lo de las habitaciones ya salió
        except (ErrorEnvio, sqlite3.Error) as error:
            if not self._fallando:  # un aviso por corte, no uno por intento
                log.warning("No se pudo enviar: %s. Queda guardado y se reintenta.", error)
            self._fallando = True
            return False
        if self._fallando:
            log.info("Envío restablecido, sin pendientes.")
        self._fallando = False
        return True

    def _enviar_fotos(self, almacen: Almacen) -> None:
        if not self._enviar_foto or not self._fotos:
            return
        for estadia_id, cual, archivo in almacen.fotos_pendientes():
            if self._tablero.cambio.is_set():
                return  # primero el cambio de estado; las fotos siguen después
            try:
                self._enviar_foto(estadia_id, cual, (self._fotos / archivo).read_bytes())
            except FileNotFoundError:
                pass  # ya se borró por antigüedad
            except ErrorEnvio as error:
                # 409: el sistema ya no tiene esa estadía (se borró a mano). Sin esto trabaría las fotos que siguen.
                if error.codigo not in (400, 409, 413):
                    raise
                log.error("El sistema no aceptó la foto %s: %s", archivo, error)
            almacen.marcar_foto(archivo)

    def _enviar_entradas(self, almacen: Almacen) -> None:
        while self._enviar_pasos and (pasos := almacen.pendientes("pasos")[:LOTE]):
            self._enviar_pasos([{"id": p["id"], "camara": p["camara"], "momento": p["inicio"],
                                 "vehiculo": p["vehiculo"]} for p in pasos])
            for p in pasos:
                almacen.marcar_enviada("pasos", p["id"], p["version"])

    def _un_lote(self, almacen: Almacen) -> bool:
        """Envía un lote. Devuelve si quedan más."""
        with self._tablero.candado:
            ahora = self._reloj()
            estadias, avisos = almacen.pendientes("estadias"), almacen.pendientes("avisos")
            quedan = len(estadias) > LOTE or len(avisos) > LOTE
            estadias, avisos = estadias[:LOTE], avisos[:LOTE]
            # El estado actual va recién con el último lote, cuando el sistema ya tiene todo lo anterior.
            estados = [] if quedan else [
                {"habitacion": h, "desde": desde.isoformat() if desde else None}
                for h, (visto, desde) in self._tablero.estados.items() if abs(ahora - visto) <= RECIENTE]
            camaras = [{"id": c, "habitaciones": list(h),
                        "ultimaImagen": _iso(self._tablero.ultima_imagen.get(c)),
                        "imagenDesde": _iso(self._tablero.imagen_desde.get(c)),
                        "posicion": _posicion(self._tablero.posiciones.get(c))}
                       for c, h in self._tablero.camaras.items()]
        self._enviar({"enviado": ahora.isoformat(), "camaras": camaras, "estados": estados,
                      "estadias": [_estadia(f) for f in estadias], "avisos": [_aviso(f) for f in avisos]})
        for tabla, filas in (("estadias", estadias), ("avisos", avisos)):
            for f in filas:
                almacen.marcar_enviada(tabla, f["id"], f["version"])
        return quedan
