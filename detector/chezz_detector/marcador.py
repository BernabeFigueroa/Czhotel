"""Ventana para marcar con el mouse el polígono de cada cochera."""
from __future__ import annotations

import cv2
import numpy as np

from .cocheras import Poligono, a_pixeles, error_poligono

ANCHO_MAXIMO, ALTO_MAXIMO = 1280, 680
ALTO_BARRA = 60
VERDE, AMARILLO, BLANCO, ROJO = (80, 200, 80), (0, 215, 255), (255, 255, 255), (80, 80, 255)
ENTER, ESCAPE, RETROCESO = 13, 27, 8


class Marcador:
    """Estado del marcado, separado de la ventana para poder probarlo."""

    def __init__(self, habitaciones: tuple[int, ...], existentes: dict[int, Poligono]):
        self.habitaciones = habitaciones
        self.cocheras = {h: list(p) for h, p in existentes.items() if h in habitaciones}
        self.indice = 0
        self.puntos: Poligono = []
        self.aviso = ""

    @property
    def terminado(self) -> bool:
        return self.indice >= len(self.habitaciones)

    @property
    def habitacion(self) -> int:
        return self.habitaciones[self.indice]

    def agregar(self, x: float, y: float) -> None:
        if not self.terminado:
            self.puntos.append((min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)))
            self.aviso = ""

    def deshacer(self) -> None:
        if self.puntos:
            self.puntos.pop()
        self.aviso = ""

    def confirmar(self) -> None:
        """Sin puntos nuevos conserva la cochera ya marcada."""
        if self.puntos or self.habitacion not in self.cocheras:
            problema = error_poligono(self.puntos)
            if not problema and len(self.puntos) != 4:
                problema = "marcar las 4 esquinas"
            if problema:
                self.aviso = f"No se puede confirmar: {problema}"
                return
            self.cocheras[self.habitacion] = self.puntos
        self.indice += 1
        self.puntos = []
        self.aviso = ""


def _dibujar(base: np.ndarray, m: Marcador) -> np.ndarray:
    alto, ancho = base.shape[:2]
    lienzo = np.zeros((alto + ALTO_BARRA, ancho, 3), np.uint8)
    lienzo[ALTO_BARRA:] = base
    vista = lienzo[ALTO_BARRA:]
    for habitacion, puntos in m.cocheras.items():
        if habitacion == m.habitacion and m.puntos:
            continue
        color = AMARILLO if habitacion == m.habitacion else VERDE
        pix = a_pixeles(puntos, ancho, alto)
        cv2.polylines(vista, [pix], True, color, 2)
        centro = pix.mean(axis=0).astype(int)
        cv2.putText(vista, f"HAB {habitacion}", (int(centro[0]) - 30, int(centro[1])),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)
    if m.puntos:
        pix = a_pixeles(m.puntos, ancho, alto)
        cv2.polylines(vista, [pix], False, AMARILLO, 2)
        for x, y in pix:
            cv2.circle(vista, (int(x), int(y)), 4, AMARILLO, -1)
    # Las letras de OpenCV no admiten acentos.
    cv2.putText(lienzo, f"Marcar HAB {m.habitacion}", (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, AMARILLO, 2)
    ayuda = m.aviso or "Clic: punto | Clic derecho: deshacer | ENTER: confirmar | ESC: salir sin guardar"
    cv2.putText(lienzo, ayuda, (10, 49), cv2.FONT_HERSHEY_SIMPLEX, 0.5, ROJO if m.aviso else BLANCO, 1)
    return lienzo


def marcar(pixeles: np.ndarray, habitaciones: tuple[int, ...],
           existentes: dict[int, Poligono]) -> dict[int, Poligono] | None:
    """Devuelve las cocheras marcadas, o None si se canceló."""
    alto, ancho = pixeles.shape[:2]
    escala = min(ANCHO_MAXIMO / ancho, ALTO_MAXIMO / alto)
    base = cv2.resize(pixeles, (round(ancho * escala), round(alto * escala)))
    alto, ancho = base.shape[:2]
    estado = Marcador(habitaciones, existentes)
    ventana = "Marcar cocheras"

    def al_mover(evento: int, x: int, y: int, *_: object) -> None:
        if evento == cv2.EVENT_LBUTTONDOWN and y >= ALTO_BARRA:
            estado.agregar(x / (ancho - 1), (y - ALTO_BARRA) / (alto - 1))
        elif evento == cv2.EVENT_RBUTTONDOWN:
            estado.deshacer()

    cv2.namedWindow(ventana, cv2.WINDOW_AUTOSIZE)
    cv2.setMouseCallback(ventana, al_mover)
    try:
        while not estado.terminado:
            cv2.imshow(ventana, _dibujar(base, estado))
            tecla = cv2.waitKey(30) & 0xFF
            if tecla == ENTER:
                estado.confirmar()
            elif tecla == RETROCESO:
                estado.deshacer()
            elif tecla == ESCAPE or cv2.getWindowProperty(ventana, cv2.WND_PROP_VISIBLE) < 1:
                return None
        return estado.cocheras
    finally:
        cv2.destroyAllWindows()
