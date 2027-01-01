"""Reconoce autos, motos y personas con YOLOX en ONNX Runtime, solo por CPU."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

# Modelo oficial de Megvii, versión 0.1.1rc0.
SHA256_MODELO = "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063"
LADO = 640
PROPORCION_REAL = 16 / 9
# Aclara las zonas oscuras: de día el fondo de las cocheras queda casi negro.
ACLARADO = np.array([round(255 * (i / 255) ** 0.5) for i in range(256)], np.uint8)
# Camionetas y utilitarios suelen salir como "truck" o "bus": para el hotel son autos.
CLASES = {0: "persona", 2: "auto", 3: "moto", 5: "auto", 7: "auto"}


@dataclass(frozen=True)
class Objeto:
    clase: str
    confianza: float
    caja: tuple[float, float, float, float]  # x1, y1, x2, y2 en píxeles


class DetectorObjetos:
    def __init__(self, modelo: Path, minimo: float = 0.1, hilos: int = 2):
        if not modelo.is_file():
            raise ValueError(f"Falta el modelo {modelo}. Ver README.md")
        if hashlib.sha256(modelo.read_bytes()).hexdigest() != SHA256_MODELO:
            raise ValueError(f"{modelo} no es el modelo esperado o está dañado")
        opciones = ort.SessionOptions()
        opciones.intra_op_num_threads = hilos
        self._sesion = ort.InferenceSession(str(modelo), opciones, providers=["CPUExecutionProvider"])
        self._entrada = self._sesion.get_inputs()[0].name
        self._minimo = minimo
        grillas, pasos = [], []
        for paso in (8, 16, 32):
            n = LADO // paso
            ys, xs = np.mgrid[:n, :n]
            grillas.append(np.stack([xs, ys], 2).reshape(-1, 2))
            pasos.append(np.full((n * n, 1), paso))
        self._grilla, self._paso = np.concatenate(grillas), np.concatenate(pasos)

    def detectar(self, pixeles: np.ndarray, zona: tuple[int, int, int, int] | None = None) -> list[Objeto]:
        """`zona` (x1, y1, x2, y2) limita la búsqueda, para no analizar el resto de la imagen."""
        x0, y0 = 0, 0
        # El grabador manda las cámaras de 1920x1080 apretadas a 960x1080: así no reconoce bien los vehículos.
        estirar = PROPORCION_REAL * pixeles.shape[0] / pixeles.shape[1] if pixeles.shape[1] < pixeles.shape[0] else 1.0
        if zona:
            x0, y0 = zona[:2]
            pixeles = pixeles[zona[1]:zona[3], zona[0]:zona[2]]
        alto, ancho = pixeles.shape[:2]
        escala = min(LADO / (ancho * estirar), LADO / alto)
        chica = cv2.resize(cv2.LUT(pixeles, ACLARADO), (round(ancho * estirar * escala), round(alto * escala)))
        lienzo = np.full((LADO, LADO, 3), 114, np.uint8)
        lienzo[:chica.shape[0], :chica.shape[1]] = chica
        # YOLOX espera BGR de 0 a 255, sin normalizar.
        entrada = lienzo.transpose(2, 0, 1)[None].astype(np.float32)
        salida = self._sesion.run(None, {self._entrada: entrada})[0][0]

        centro = (salida[:, :2] + self._grilla) * self._paso / escala
        medida = np.exp(salida[:, 2:4]) * self._paso / escala
        cajas = np.hstack([centro - medida / 2, medida])
        cajas[:, [0, 2]] /= estirar
        encontrados = []
        for clase in ("persona", "auto", "moto"):
            columnas = [5 + i for i, nombre in CLASES.items() if nombre == clase]
            confianza = salida[:, 4] * salida[:, columnas].max(axis=1)
            candidatas = np.flatnonzero(confianza >= self._minimo)
            if len(candidatas) == 0:
                continue
            for i in np.array(cv2.dnn.NMSBoxes(cajas[candidatas].tolist(), confianza[candidatas].tolist(),
                                               self._minimo, 0.45)).flatten():
                x, y, w, h = cajas[candidatas[i]]
                encontrados.append(Objeto(clase, float(confianza[candidatas[i]]),
                                          (float(x + x0), float(y + y0), float(x + w + x0), float(y + h + y0))))
        return encontrados
