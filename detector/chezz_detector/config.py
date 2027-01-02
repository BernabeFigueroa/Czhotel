"""Configuración: claves en .env, cámaras en camaras.json. Nunca mezclar ambas."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from string import Formatter
from urllib.parse import quote, urlsplit

from dotenv import dotenv_values

from .estadias import Tiempos

VARIABLES_URL = {
    "usuario": "NVR_USUARIO",
    "clave": "NVR_CLAVE",
    "host": "NVR_HOST",
    "puerto": "NVR_PUERTO",
}
BARRERAS = ("ENTRADA", "SALIDA")  # ids de las cámaras que cuentan vehículos; el sistema los distingue por el id
VARIABLES_SISTEMA = ("SISTEMA_URL", "DETECTOR_TOKEN")


class ErrorConfig(Exception):
    """Error de configuración con un mensaje apto para mostrar al usuario."""


@dataclass(frozen=True)
class Camara:
    id: str
    nombre: str
    habitaciones: tuple[int, ...]
    plantilla_url: str

    @property
    def es_barrera(self) -> bool:
        """Cuenta vehículos en lugar de mirar cocheras."""
        return self.id in BARRERAS


@dataclass(frozen=True)
class Config:
    datos: Path
    intervalo_segundos: float
    dias_retencion: int
    camaras: tuple[Camara, ...]
    entorno: dict[str, str]
    tiempos: Tiempos = Tiempos()

    @property
    def imagenes(self) -> Path:
        return self.datos / "imagenes"

    @property
    def vistas(self) -> Path:
        return self.datos / "vistas"

    @property
    def muestras(self) -> Path:
        return self.datos / "muestras"

    @property
    def fotos(self) -> Path:
        return self.datos / "fotos"

    @property
    def archivo_cocheras(self) -> Path:
        return self.datos / "cocheras.json"

    @property
    def archivo_barreras(self) -> Path:
        return self.datos / "barreras.json"

    def camara(self, camara_id: str) -> Camara:
        for camara in self.camaras:
            if camara.id == camara_id:
                return camara
        conocidas = ", ".join(c.id for c in self.camaras)
        raise ErrorConfig(f"No existe la cámara '{camara_id}'. Configuradas: {conocidas}")

    def url(self, camara: Camara) -> str:
        """Arma la URL con las claves del .env. El resultado NO debe mostrarse."""
        valores = {}
        for _, campo, _, _ in Formatter().parse(camara.plantilla_url):
            if campo is None:
                continue
            variable = VARIABLES_URL[campo]
            valor = self.entorno.get(variable, "")
            if not valor:
                raise ErrorConfig(f"Falta completar {variable} en {self.datos / '.env'}")
            valores[campo] = quote(valor, safe="") if campo in ("usuario", "clave") else valor
        return camara.plantilla_url.format(**valores)

    def sistema(self) -> tuple[str, str] | None:
        """Dirección y clave del sistema del hotel, o None si no se configuró el envío."""
        direccion, clave = (self.entorno.get(v, "") for v in VARIABLES_SISTEMA)
        if not direccion and not clave:
            return None
        if not direccion or not clave:
            raise ErrorConfig(f"Para enviar al sistema hacen falta {' y '.join(VARIABLES_SISTEMA)}")
        partes = urlsplit(direccion)
        local = partes.scheme == "http" and partes.hostname in ("localhost", "127.0.0.1")
        if not partes.hostname or (partes.scheme != "https" and not local):
            raise ErrorConfig("SISTEMA_URL debe empezar con https://")
        return direccion.rstrip("/"), clave

    def secretos(self) -> list[str]:
        clave = self.entorno.get("NVR_CLAVE", "")
        return [s for s in {clave, quote(clave, safe=""), self.entorno.get("DETECTOR_TOKEN", "")} if s]


def cargar(datos: Path) -> Config:
    archivo = datos / "camaras.json"
    if not archivo.exists():
        raise ErrorConfig(f"No existe {archivo}. Primero ejecutá el comando 'preparar'.")
    try:
        crudo = json.loads(archivo.read_text(encoding="utf-8-sig"))
        camaras = tuple(_leer_camara(c) for c in crudo["camaras"])
        intervalo = float(crudo.get("intervalo_segundos", 2.5))
        dias = int(crudo.get("dias_retencion", 15))
        abrir = float(crudo.get("abrir_minutos", 5))
        cerrar = float(crudo.get("cerrar_minutos", 3))
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise ErrorConfig(f"camaras.json no es válido: {error!r}") from error

    if not camaras:
        raise ErrorConfig("camaras.json no tiene cámaras")
    ids = [c.id for c in camaras]
    if len(set(ids)) != len(ids):
        raise ErrorConfig("Hay cámaras con el mismo id")
    habitaciones = [h for c in camaras for h in c.habitaciones]
    if len(set(habitaciones)) != len(habitaciones):
        raise ErrorConfig("Hay una habitación asignada a más de una cámara")
    if not 0.5 <= intervalo <= 60:
        raise ErrorConfig("intervalo_segundos debe estar entre 0.5 y 60")
    if dias < 1:
        raise ErrorConfig("dias_retencion debe ser 1 o más")

    if not (0 < abrir <= 60 and 0 < cerrar <= 60):
        raise ErrorConfig("abrir_minutos y cerrar_minutos deben ser mayores que 0 y hasta 60")
    paso = timedelta(seconds=max(10, intervalo * 3))
    tiempos = Tiempos(timedelta(minutes=abrir), timedelta(minutes=cerrar),
                      sin_imagen=max(timedelta(seconds=60), paso), paso=paso)

    # Las variables de entorno reales tienen prioridad sobre el archivo.
    entorno = {k: v for k, v in dotenv_values(datos / ".env").items() if v}
    entorno.update({v: os.environ[v] for v in (*VARIABLES_URL.values(), *VARIABLES_SISTEMA) if os.environ.get(v)})
    return Config(datos, intervalo, dias, camaras, entorno, tiempos)


def _leer_camara(crudo: dict) -> Camara:
    camara_id = str(crudo["id"])
    # El id se usa como nombre de carpeta.
    if not re.fullmatch(r"[A-Za-z0-9_-]+", camara_id):
        raise ErrorConfig(f"Id de cámara inválido: '{camara_id}' (solo letras, números, - y _)")
    url = str(crudo["url"])
    try:
        campos = {campo for _, campo, _, _ in Formatter().parse(url) if campo is not None}
    except ValueError as error:
        raise ErrorConfig(f"La URL de la cámara {camara_id} tiene llaves mal cerradas") from error
    if campos - VARIABLES_URL.keys():
        raise ErrorConfig(f"La URL de la cámara {camara_id} solo admite: {', '.join(VARIABLES_URL)}")
    if not url.startswith("rtsp://"):
        raise ErrorConfig(f"La URL de la cámara {camara_id} debe empezar con rtsp://")
    if "@" in url and "{clave}" not in url:
        raise ErrorConfig(f"La cámara {camara_id} tiene la clave escrita en la URL. Usá {{clave}} y el .env")
    nombre = str(crudo.get("nombre", camara_id))
    habitaciones = tuple(int(h) for h in crudo.get("habitaciones", ()))
    if camara_id in BARRERAS and habitaciones:
        raise ErrorConfig(f"La cámara {camara_id} cuenta vehículos: no puede tener habitaciones")
    if camara_id not in BARRERAS and not habitaciones:
        raise ErrorConfig(f"La cámara {camara_id} no tiene habitaciones")
    return Camara(camara_id, nombre, habitaciones, url)
