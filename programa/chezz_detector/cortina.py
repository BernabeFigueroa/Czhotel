"""Mide cuánto de la cochera tapa la cortina, sin depender de su color.

El borde inferior de la cortina es una línea que cruza todo el ancho, con la tela
arriba y el interior abajo: de día el interior es más oscuro y de noche es más
claro. Los bordes de adentro (paredes, piso, autos) no cruzan el ancho completo.

De noche el farol ilumina la cortina baja y deja una franja de sombra arriba, que
parece el borde de una cortina enrollada. Se la reconoce porque debajo hay tela: es
pareja de lado a lado y la luz se apaga hacia el piso. Un interior abierto no.

También de noche, el farol de adentro puede dejar la pared con la misma luz que la
cortina alta, y el borde desaparece. Lo que no se iguala es el color, así que un
cambio de color que cruza todo el ancho vale más que cualquier línea de luz.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .cocheras import Poligono, a_pixeles

ANCHO, ALTO, FRANJAS = 96, 200, 10
VENTANA = 8            # filas que se comparan a cada lado del borde (4 % del alto)
INCLINACION_MAXIMA = 50  # filas de diferencia entre un costado y el otro
SALTO_MINIMO = 10.0    # diferencia de luz para aceptar el borde
SALTO_CLARO = 50.0     # desde acá, más contraste no hace más creíble a un borde
PARECIDO = 0.6         # parte del mejor puntaje que alcanza para ser candidata
LUZ_MINIMA = 25.0      # por debajo, la imagen es demasiado oscura para decidir
CERCANIA = 20          # filas: dos candidatas más cerca que esto son el mismo borde
DINTEL_HASTA = 18      # filas: una cortina enrollada siempre tapa más que esto
SOMBRA_HASTA = 66      # filas: la sombra del farol solo aparece en el tercio de arriba
TELA_HASTA = 130       # filas que se miran para saber si debajo de la sombra hay tela
SALTO_EN_TELA = 20.0   # en medio de la tela, menos que esto es una arruga y no un borde
TELA_DESPAREJA = 0.24  # diferencia de luz entre costados, sobre la luz media
TELA_LISA = 0.12       # diferencia de luz máxima, a lo ancho y a lo alto, de una tela de día
TELA_APAGADA = 0.85    # luz que queda abajo respecto de la de arriba: hasta acá es tela
COLOR_MINIMO = 5.0     # cuánto se aparta del gris la cortina para poder usar su color
COLOR_QUEDA = 0.4      # si más abajo queda menos color que esto, ahí ya no hay cortina
BORDE_COLOR = 13.0     # cambio de color del borde de una cortina roja; la luz del farol sobre la tela llega a 10
BORDE_COLOR_GRIS = 6.0  # lo mismo para una cortina gris, si además debajo todo es cálido
TONO_GRIS, TONO_CALIDO = -1.0, -8.0  # azul menos rojo: la tela gris queda arriba del primero; la pared iluminada, debajo del segundo
COLOR_DESDE, COLOR_HASTA = 22, 115  # filas donde se busca ese cambio
ROJO_TELA = 4.0        # rojo menos azul que ya es tela roja, aunque la apague la luz de la noche
ROJO_HASTA = 160       # filas: si la tela roja llega hasta acá, está baja
LINEA_DEBIL = 0.15     # salto de luz, sobre la luz media: con menos que esto no hay un borde confiable
LISA_TONO = 4.0        # cuánto cambia de color una tela gris de arriba abajo
NITIDEZ_MINIMA = 0.10  # contraste de la cochera con sus postes; con agua en el lente, un interior también parece liso
IMAGEN_MUERTA = 2.0    # variación de luz: con menos no es tela, es una imagen sin contenido
LISA_BORDES = 0.03     # cuánto se marcan sus arrugas; un interior o un vehículo se marcan más
SOMBRA_DIFUSA = 0.6    # parte del salto de luz que ocurre en 3 filas: una sombra es gradual y un borde, seco
PISO_DESDE = 170       # filas: desde acá la línea es la del piso
INTERIOR_CLARO = 0.89  # desde acá es un interior; entre las dos no se puede saber


@dataclass(frozen=True)
class Cortina:
    tapado: float | None  # 0 = alta, 1 = hasta el piso; None = no se pudo medir
    motivo: str = ""


def enderezar(pixeles: np.ndarray, poligono: Poligono) -> np.ndarray:
    """Lleva la cochera a un rectángulo de frente. Requiere 4 puntos."""
    alto, ancho = pixeles.shape[:2]
    puntos = a_pixeles(poligono, ancho, alto).astype(np.float32)
    # Ordena: arriba-izquierda, arriba-derecha, abajo-derecha, abajo-izquierda.
    por_altura = puntos[np.argsort(puntos[:, 1])]
    arriba = por_altura[:2][np.argsort(por_altura[:2, 0])]
    abajo = por_altura[2:][np.argsort(por_altura[2:, 0])]
    origen = np.float32([arriba[0], arriba[1], abajo[1], abajo[0]])
    destino = np.float32([[0, 0], [ANCHO - 1, 0], [ANCHO - 1, ALTO - 1], [0, ALTO - 1]])
    return cv2.warpPerspective(pixeles, cv2.getPerspectiveTransform(origen, destino), (ANCHO, ALTO))


def medir(pixeles: np.ndarray, poligono: Poligono) -> Cortina:
    derecho = enderezar(pixeles, poligono)
    frente = cv2.cvtColor(derecho, cv2.COLOR_BGR2GRAY).astype(np.float32)
    if frente.mean() < LUZ_MINIMA:
        return Cortina(None, "imagen muy oscura")
    borde_color = _borde_por_color(derecho)
    if borde_color is not None:
        return Cortina(borde_color / ALTO)
    fin_rojo = _fin_de_tela_roja(derecho)
    if fin_rojo >= ROJO_HASTA:
        return Cortina(fin_rojo / ALTO)
    puntaje = np.minimum(_lineas(frente), SALTO_CLARO)
    nitida = _nitidez(pixeles, poligono) >= NITIDEZ_MINIMA
    if puntaje.max() < LINEA_DEBIL * frente.mean() and nitida and _es_tela_lisa(derecho, frente):
        return Cortina(TELA_HASTA / ALTO)  # todo el frente es tela: está baja, aunque no se vea dónde termina
    if puntaje.max() < SALTO_MINIMO:
        return Cortina(None, "no se distingue el borde de la cortina")
    borde = _primera(puntaje, 0)
    if borde < DINTEL_HASTA and _es_pareja(frente, borde) and puntaje[borde + CERCANIA:].max() >= SALTO_MINIMO:
        borde = _primera(puntaje, borde + CERCANIA)  # era la sombra del dintel sobre la cortina baja
    if borde < DINTEL_HASTA and nitida and _es_reflejo(derecho, frente, puntaje, borde):
        return Cortina(_primera(puntaje, PISO_DESDE) / ALTO)
    while borde <= SOMBRA_HASTA:
        tela = _hay_tela_debajo(frente, borde, nitida)
        if tela is None:
            return Cortina(None, "no se sabe si es la cortina o la sombra del farol")
        if not tela:
            break
        siguiente = borde + CERCANIA
        tramo = puntaje[siguiente:TELA_HASTA]
        tramo[tramo < SALTO_EN_TELA] = 0
        if puntaje[siguiente:].max() < SALTO_MINIMO:
            return Cortina(TELA_HASTA / ALTO)  # hay tela hasta ahí por lo menos
        borde = _primera(puntaje, siguiente)
    if borde > SOMBRA_HASTA:
        fin = _fin_del_color(derecho)
        if fin is not None:
            return Cortina(fin / ALTO)
    return Cortina(borde / ALTO)


def _tonos(derecho: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Color sin la luz: azul menos rojo, y verde contra los otros dos."""
    tonos = cv2.GaussianBlur(derecho, (0, 0), 1.5).astype(np.float32) + 4
    azul, verde, rojo = cv2.split(tonos / tonos.sum(axis=2, keepdims=True) * 100)
    return azul - rojo, 2 * verde - azul - rojo


def _fin_de_tela_roja(derecho: np.ndarray) -> int:
    """Hasta qué fila llega la tela roja. 0 si la cortina no es roja."""
    rojo = -np.median(_tonos(derecho)[0][:, 10:-10], axis=1)
    arriba = np.median(rojo[6:40])
    if arriba < ROJO_TELA:
        return 0
    tramos = np.median(np.lib.stride_tricks.sliding_window_view(rojo[40:], 6), axis=1)
    sin_color = tramos < arriba / 2
    return 40 + int(np.argmax(sin_color)) if sin_color.any() else ALTO


def _nitidez(pixeles: np.ndarray, poligono: Poligono) -> float:
    alto, ancho = pixeles.shape[:2]
    puntos = a_pixeles(poligono, ancho, alto)
    (x1, y1), (x2, y2) = puntos.min(axis=0), puntos.max(axis=0)
    mx, my = round((x2 - x1) * 0.12), round((y2 - y1) * 0.12)
    zona = pixeles[max(0, y1 - my):y2 + my, max(0, x1 - mx):x2 + mx]
    gris = cv2.GaussianBlur(cv2.cvtColor(zona, cv2.COLOR_BGR2GRAY).astype(np.float32), (0, 0), 1)
    bordes = np.hypot(cv2.Sobel(gris, cv2.CV_32F, 1, 0), cv2.Sobel(gris, cv2.CV_32F, 0, 1)) / 8
    return float(np.percentile(bordes, 98) / gris.mean())


def _es_tela_lisa(derecho: np.ndarray, frente: np.ndarray) -> bool:
    if frente.std() < IMAGEN_MUERTA:
        return False
    for tono in _tonos(derecho):
        tramos = [np.median(tono[fila:fila + 12, 10:-10]) for fila in range(8, 150, 12)]
        if np.ptp(tramos) > LISA_TONO:
            return False
    suave = cv2.GaussianBlur(frente, (0, 0), 1.5)
    bordes = np.hypot(cv2.Sobel(suave, cv2.CV_32F, 1, 0), cv2.Sobel(suave, cv2.CV_32F, 0, 1)) / 8
    return bool(np.percentile((bordes / cv2.GaussianBlur(suave, (0, 0), 15))[60:150, 12:-12], 97) <= LISA_BORDES)


def _borde_por_color(derecho: np.ndarray) -> int | None:
    """Fila donde la tela deja paso a un interior de otro color. None si el color no alcanza para saberlo."""
    tono, verde = _tonos(derecho)
    cambio = np.maximum(_lineas(tono), _lineas(verde))[COLOR_DESDE:COLOR_HASTA]
    borde = COLOR_DESDE + int(np.argmax(cambio))
    if cambio.max() >= BORDE_COLOR:
        return borde
    arriba = np.median(tono[max(borde - 20, 3):borde - 6, 10:-10])
    debajo = np.median(tono[borde + 8:borde + 28, 10:-10])
    es_gris = arriba >= TONO_GRIS and debajo <= TONO_CALIDO
    return borde if es_gris and cambio.max() >= BORDE_COLOR_GRIS else None


def _es_pareja(frente: np.ndarray, borde: int) -> bool:
    """True si debajo de la línea la luz es igual en todo el frente: es tela, no un interior."""
    zona = frente[borde + 10:150, 10:-10]
    luz = np.median(zona)
    return all(float(np.ptp(np.percentile(np.median(zona, axis=eje), [10, 90]))) / luz <= TELA_LISA for eje in (0, 1))


def _fin_del_color(derecho: np.ndarray) -> int | None:
    """Fila donde termina una cortina de color, si termina arriba. None si no se puede usar el color.

    Una lámpara encendida puede esconder el borde de la cortina alta, y entonces la
    línea más marcada es la del piso. Pero la tela no pierde su color hacia abajo.
    """
    tonos = derecho[:, 10:-10].astype(np.float32) + 1
    tonos = np.median(tonos / tonos.sum(axis=2, keepdims=True), axis=1)
    color = np.abs(tonos - 1 / 3).max(axis=1) * 100
    arriba, medio = float(np.median(color[6:30])), float(np.median(color[80:110]))
    if arriba < COLOR_MINIMO or medio > COLOR_QUEDA * arriba:
        return None
    return 30 + int(np.argmax(color[30:110] < (arriba + medio) / 2))


def _primera(puntaje: np.ndarray, desde: int) -> int:
    """Debajo de la cortina puede haber otras líneas (el piso, el fondo): vale la de más arriba."""
    resto = puntaje[desde:]
    primera = int(np.argmax(resto >= PARECIDO * resto.max()))
    return desde + primera + int(np.argmax(resto[primera:primera + CERCANIA]))


def _hay_tela_debajo(frente: np.ndarray, borde: int, nitida: bool) -> bool | None:
    """True si la línea es la sombra del farol sobre la tela. None si no se puede saber."""
    centro = frente[:, 10:-10]
    arriba, debajo = centro[max(borde - 22, 0):max(borde - 5, 1)], centro[borde + 6:borde + 22]
    if np.median(debajo) <= np.median(arriba):
        return False
    queda = np.median(centro[100:TELA_HASTA]) / np.median(debajo)
    if nitida and queda < INTERIOR_CLARO and _filo(frente, borde) <= SOMBRA_DIFUSA:
        return True
    zona = centro[borde + 10:100]
    costados = np.percentile(np.median(zona, axis=0), [10, 90])
    if (costados[1] - costados[0]) / np.median(zona) > TELA_DESPAREJA:
        return False
    return True if queda <= TELA_APAGADA else False if queda >= INTERIOR_CLARO else None


def _filo(frente: np.ndarray, borde: int) -> float:
    """Qué tan seco es el cambio de luz: cerca de 1 es un borde; una sombra se reparte en muchas filas."""
    filos = []
    for franja in np.array_split(frente[:, 8:-8], FRANJAS, axis=1):
        luz = np.median(franja, axis=1)
        filas = range(max(borde - ALTO // 8, 7), min(borde + ALTO // 8, ALTO - 7))  # el borde puede estar inclinado
        saltos = [luz[i:i + 7].mean() - luz[i - 7:i].mean() for i in filas]
        mejor = int(np.argmax(np.abs(saltos)))
        fila = filas[mejor]
        filos.append(abs(luz[fila + 1] - luz[fila - 2]) / (abs(saltos[mejor]) + 1))
    return float(np.median(filos))


def _es_reflejo(derecho: np.ndarray, frente: np.ndarray, puntaje: np.ndarray, borde: int) -> bool:
    """True si lo de arriba es el brillo del farol sobre una cortina baja: hasta el piso no hay otra línea."""
    centro = frente[:, 10:-10]
    return bool(np.median(centro[:max(borde - 2, 1)]) > np.median(centro[borde + 6:borde + 22])
                and puntaje[borde + CERCANIA:PISO_DESDE].max() < SALTO_MINIMO <= puntaje[PISO_DESDE:].max()
                and _es_tela_lisa(derecho, frente))


def _lineas(frente: np.ndarray) -> np.ndarray:
    """Para cada altura, qué tan marcada es la mejor línea que cruza todo el ancho."""
    margen = ANCHO // 12  # evita los postes de los costados
    perfiles = np.stack([np.median(franja, axis=1)
                         for franja in np.array_split(frente[:, margen:-margen], FRANJAS, axis=1)])
    suma = np.hstack([np.zeros((FRANJAS, 1)), np.cumsum(perfiles, axis=1)])
    medias = (suma[:, VENTANA:] - suma[:, :-VENTANA]) / VENTANA
    saltos = np.zeros((FRANJAS, ALTO))
    saltos[:, VENTANA:ALTO - VENTANA + 1] = medias[:, VENTANA:] - medias[:, :-VENTANA]

    puntaje = np.zeros(ALTO)
    alturas = np.arange(ALTO)
    for inclinacion in range(-INCLINACION_MAXIMA, INCLINACION_MAXIMA + 1, 5):
        corrimiento = np.round(np.linspace(-0.5, 0.5, FRANJAS) * inclinacion).astype(int)
        filas = np.clip(alturas[None] + corrimiento[:, None], 0, ALTO - 1)
        linea = np.take_along_axis(saltos, filas, axis=1)
        # El percentil bajo exige que casi todo el ancho tenga el salto, y en el mismo sentido.
        for sentido in (linea, -linea):
            puntaje = np.maximum(puntaje, np.percentile(sentido, 20, axis=0))
    return puntaje
