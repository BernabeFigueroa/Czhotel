"""Base SQLite local. Funciona sin internet y recuerda qué falta enviar.

Cada estadía o aviso tiene un ID único que no cambia. `version` sube con cada
modificación y `version_enviada` guarda la última que recibió el servidor: así
se puede reenviar sin duplicar y sin perder cambios hechos durante un envío.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from .estadias import Aviso, Estadia

if TYPE_CHECKING:
    from .entrada import Paso

ESQUEMA = """
CREATE TABLE IF NOT EXISTS estadias (
    id TEXT PRIMARY KEY,
    camara TEXT NOT NULL,
    habitacion INTEGER NOT NULL,
    inicio TEXT NOT NULL,
    inicio_incierto INTEGER NOT NULL,
    fin TEXT,
    fin_incierto INTEGER NOT NULL,
    visto TEXT NOT NULL,
    segundos_sin_imagen REAL NOT NULL,
    vehiculo TEXT,
    foto_inicio TEXT,
    foto_fin TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    version_enviada INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS una_abierta_por_habitacion ON estadias(habitacion) WHERE fin IS NULL;
CREATE TABLE IF NOT EXISTS avisos (
    id TEXT PRIMARY KEY,
    camara TEXT NOT NULL,
    habitacion INTEGER NOT NULL,
    inicio TEXT NOT NULL,
    fin TEXT NOT NULL,
    estadia_id TEXT,
    foto TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    version_enviada INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS pasos (
    id TEXT PRIMARY KEY,
    camara TEXT NOT NULL,
    inicio TEXT NOT NULL,
    vehiculo TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    version_enviada INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS fotos_enviadas (archivo TEXT PRIMARY KEY);
"""


def _texto(momento: datetime | None) -> str | None:
    return momento.astimezone(timezone.utc).isoformat() if momento else None


def _fecha(texto: str | None) -> datetime | None:
    return datetime.fromisoformat(texto) if texto else None


class Almacen:
    """Usar uno por hilo: las conexiones de SQLite no se comparten."""

    def __init__(self, archivo: Path | str):
        self._db = sqlite3.connect(archivo, timeout=10)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(ESQUEMA)
        if "foto" not in {c["name"] for c in self._db.execute("PRAGMA table_info(avisos)")}:
            self._db.execute("ALTER TABLE avisos ADD COLUMN foto TEXT")  # base creada por una versión anterior

    def cerrar(self) -> None:
        self._db.close()

    def guardar(self, camara: str, dato: Estadia | Aviso) -> None:
        if isinstance(dato, Estadia):
            tabla = "estadias"
            valores = {
                "inicio": _texto(dato.inicio), "inicio_incierto": int(dato.inicio_incierto),
                "fin": _texto(dato.fin), "fin_incierto": int(dato.fin_incierto), "visto": _texto(dato.visto),
                "segundos_sin_imagen": dato.segundos_sin_imagen, "vehiculo": dato.vehiculo,
                "foto_inicio": dato.foto_inicio, "foto_fin": dato.foto_fin,
            }
        else:
            tabla = "avisos"
            valores = {"inicio": _texto(dato.inicio), "fin": _texto(dato.fin), "estadia_id": dato.estadia_id,
                       "foto": dato.foto}
        valores = {"id": dato.id, "camara": camara, "habitacion": dato.habitacion, **valores}
        cambios = ", ".join(f"{c} = excluded.{c}" for c in valores if c != "id")
        with self._db:
            self._db.execute(
                f"INSERT INTO {tabla} ({', '.join(valores)}) VALUES ({', '.join('?' * len(valores))}) "
                f"ON CONFLICT(id) DO UPDATE SET {cambios}, version = version + 1", tuple(valores.values()))

    def guardar_paso(self, paso: Paso) -> None:
        with self._db:
            self._db.execute("INSERT OR IGNORE INTO pasos (id, camara, inicio, vehiculo) VALUES (?, ?, ?, ?)",
                             (paso.id, paso.camara, _texto(paso.momento), paso.vehiculo))

    def anotar_visto(self, estadia: Estadia) -> None:
        """Dato interno para medir huecos tras un reinicio: no genera un envío."""
        with self._db:
            self._db.execute("UPDATE estadias SET visto = ?, segundos_sin_imagen = ? WHERE id = ?",
                             (_texto(estadia.visto), estadia.segundos_sin_imagen, estadia.id))

    def abierta(self, habitacion: int) -> Estadia | None:
        fila = self._db.execute("SELECT * FROM estadias WHERE habitacion = ? AND fin IS NULL",
                                (habitacion,)).fetchone()
        return _estadia(fila) if fila else None

    def ultimas(self, cantidad: int) -> list[Estadia]:
        filas = self._db.execute("SELECT * FROM estadias ORDER BY inicio DESC LIMIT ?", (cantidad,))
        return [_estadia(f) for f in filas]

    def avisos_sin_explicar(self, cantidad: int) -> list[Aviso]:
        filas = self._db.execute("SELECT * FROM avisos WHERE estadia_id IS NULL ORDER BY inicio DESC LIMIT ?",
                                 (cantidad,))
        return [Aviso(f["habitacion"], _fecha(f["inicio"]), _fecha(f["fin"]), None, f["foto"], f["id"]) for f in filas]

    def pendientes(self, tabla: str) -> list[dict]:
        self._validar(tabla)
        return [dict(f) for f in self._db.execute(
            f"SELECT * FROM {tabla} WHERE version > version_enviada ORDER BY inicio")]

    def marcar_enviada(self, tabla: str, dato_id: str, version: int) -> None:
        self._validar(tabla)
        with self._db:
            self._db.execute(f"UPDATE {tabla} SET version_enviada = MAX(version_enviada, ?) WHERE id = ?",
                             (version, dato_id))

    def fotos_pendientes(self) -> list[tuple[str, str, str]]:
        """Fotos sin enviar de lo que el sistema ya conoce: (estadía o aviso, inicio, fin o aviso, archivo)."""
        return [tuple(f) for f in self._db.execute('''
            SELECT id, cual, archivo FROM (
                SELECT id, inicio, version_enviada, 'inicio' AS cual, foto_inicio AS archivo FROM estadias
                UNION ALL SELECT id, inicio, version_enviada, 'fin', foto_fin FROM estadias
                UNION ALL SELECT id, inicio, version_enviada, 'aviso', foto FROM avisos)
            WHERE archivo IS NOT NULL AND version_enviada > 0
              AND archivo NOT IN (SELECT archivo FROM fotos_enviadas) ORDER BY inicio''')]

    def marcar_foto(self, archivo: str) -> None:
        with self._db:
            self._db.execute("INSERT OR IGNORE INTO fotos_enviadas VALUES (?)", (archivo,))

    @staticmethod
    def _validar(tabla: str) -> None:
        if tabla not in ("estadias", "avisos", "pasos"):
            raise ValueError(f"Tabla desconocida: {tabla}")


def _estadia(f: sqlite3.Row) -> Estadia:
    return Estadia(f["habitacion"], _fecha(f["inicio"]), bool(f["inicio_incierto"]), _fecha(f["visto"]),
                   _fecha(f["fin"]), bool(f["fin_incierto"]), f["segundos_sin_imagen"], f["vehiculo"],
                   f["foto_inicio"], f["foto_fin"], f["id"])
