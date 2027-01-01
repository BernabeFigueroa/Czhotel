"""Registro en pantalla y archivo, con las claves siempre ocultas."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


class FormatoSinClaves(logging.Formatter):
    """Oculta las claves en el texto final, incluidos los detalles de errores."""

    def __init__(self, secretos: list[str]):
        super().__init__("%(asctime)s %(levelname)s %(message)s")
        self._secretos = sorted(secretos, key=len, reverse=True)

    def format(self, record: logging.LogRecord) -> str:
        texto = super().format(record)
        for secreto in self._secretos:
            texto = texto.replace(secreto, "***")
        return texto


def configurar(datos: Path, secretos: list[str]) -> None:
    carpeta = datos / "logs"
    carpeta.mkdir(parents=True, exist_ok=True)
    formato = FormatoSinClaves(secretos)
    salidas: list[logging.Handler] = [
        logging.StreamHandler(),
        RotatingFileHandler(carpeta / "detector.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"),
    ]
    for salida in salidas:
        salida.setFormatter(formato)
    logging.basicConfig(level=logging.INFO, handlers=salidas, force=True)
