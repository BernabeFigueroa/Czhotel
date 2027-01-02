"""Comandos del detector: python -m chezz_detector <comando>"""
from __future__ import annotations

import argparse
import logging
import re
import shutil
import socket
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from pathlib import Path

from . import archivos, cocheras, config, fuentes, muestras, registro
from .almacen import Almacen
from .config import Camara, Config, ErrorConfig
from .estadias import Aviso, Estadia
from .fuentes import ErrorFuente, Imagen
from .sincronizador import Sincronizador, Sistema, Tablero
from .vigilante import Vigilante

log = logging.getLogger(__name__)
DATOS_PREDETERMINADOS = Path("C:/ChezzDetector")
RAIZ = Path(__file__).resolve().parent.parent


def preparar(datos: Path) -> int:
    datos.mkdir(parents=True, exist_ok=True)
    for origen, destino in ((".env.example", ".env"), ("camaras.example.json", "camaras.json")):
        if (datos / destino).exists():
            print(f"Ya existe, no se modifica: {datos / destino}")
        else:
            shutil.copyfile(RAIZ / origen, datos / destino)
            print(f"Creado: {datos / destino}")
    print(f"Ahora completá los datos del grabador en {datos / '.env'}")
    return 0


def _grabador_responde(cfg: Config) -> bool:
    host, puerto = cfg.entorno.get("NVR_HOST", ""), cfg.entorno.get("NVR_PUERTO", "")
    try:
        with socket.create_connection((host, int(puerto)), timeout=5):
            return True
    except (OSError, ValueError):
        return False


def probar(cfg: Config, camara: Camara) -> int:
    """Prueba el canal principal (01) y el secundario (02) y guarda una imagen de cada uno."""
    if "{host}" in camara.plantilla_url:
        cfg.url(camara)  # avisa si falta algún dato
        if not _grabador_responde(cfg):
            log.error("El grabador no responde. Revisá NVR_HOST, NVR_PUERTO y la red.")
            return 1
    coincide = re.search(r"/Channels/(\d+)0[12]$", camara.plantilla_url, re.IGNORECASE)
    if coincide:
        base = camara.plantilla_url[:-2]
        pruebas = [(coincide[1] + s, base + s) for s in ("01", "02")]
    else:
        pruebas = [("configurado", camara.plantilla_url)]

    funcionan = 0
    for canal, plantilla in pruebas:
        url = cfg.url(Camara(camara.id, camara.nombre, camara.habitaciones, plantilla))
        captura = fuentes.abrir_rtsp(url)
        try:
            ok, pixeles = captura.read() if captura.isOpened() else (False, None)
            fps = captura.get(fuentes.cv2.CAP_PROP_FPS) if ok else 0
        finally:
            captura.release()
        if not ok or pixeles is None:
            log.error("Canal %s: sin imagen. Revisá usuario, clave, permisos y número de canal.", canal)
            continue
        funcionan += 1
        destino = cfg.imagenes / camara.id / f"prueba-{canal}.jpg"
        archivos.guardar_jpg(destino, pixeles)
        alto, ancho = pixeles.shape[:2]
        log.info("Canal %s: funciona, %dx%d, %.0f fps. Imagen: %s", canal, ancho, alto, fps, destino)
    return 0 if funcionan else 1


def _guardar_imagenes(cfg: Config, camara: Camara, imagenes: Iterator[Imagen], detener: threading.Event) -> None:
    marcadas = cocheras.cargar(cfg.archivo_cocheras).get(camara.id, {})
    if not marcadas:
        log.warning("Cámara %s: sin cocheras marcadas, se guarda la imagen completa", camara.id)
    guardadas = 0
    for imagen in imagenes:
        pixeles = cocheras.tapar_exterior(imagen.pixeles, marcadas) if marcadas else imagen.pixeles
        try:
            archivos.guardar_jpg(archivos.ruta_imagen(cfg.imagenes, camara.id, imagen.momento), pixeles)
            guardadas += 1
        except OSError as error:
            log.error("Cámara %s: no se pudo guardar la imagen: %s", camara.id, error)
        if detener.is_set():
            break
    log.info("Cámara %s: %d imágenes guardadas en %s", camara.id, guardadas, cfg.imagenes / camara.id)


def _borrar_vencidas(cfg: Config) -> None:
    try:
        if borradas := sum(archivos.borrar_vencidas(c, cfg.dias_retencion) for c in (cfg.imagenes, cfg.fotos, cfg.muestras)):
            log.info("%d imágenes vencidas borradas", borradas)
    except OSError as error:
        log.error("No se pudieron borrar las imágenes vencidas: %s", error)


def capturar(cfg: Config, camaras: list[Camara], video: Path | None, segundos: float | None) -> int:
    if any(c.es_barrera for c in camaras):
        raise ErrorConfig("Las cámaras de las barreras solo cuentan vehículos: no guardan imágenes")
    detener = threading.Event()
    if video:
        _borrar_vencidas(cfg)
        imagenes = fuentes.imagenes_video(video, cfg.intervalo_segundos, datetime.now(timezone.utc))
        _guardar_imagenes(cfg, camaras[0], imagenes, detener)
        return 0

    urls = {c.id: cfg.url(c) for c in camaras}  # falla antes de arrancar si falta un dato
    log.info("Capturando. Ctrl+C para terminar.")
    return _en_hilos(cfg, camaras, lambda c: _guardar_imagenes(cfg, c, fuentes.imagenes_camara(
        c.id, urls[c.id], cfg.intervalo_segundos, detener), detener), detener, segundos)


def _en_hilos(cfg: Config, camaras: list[Camara], tarea: Callable[[Camara], None],
              detener: threading.Event, segundos: float | None = None) -> int:
    """Una tarea por cámara, hasta Ctrl+C. Borra imágenes vencidas cada hora."""
    fallas: list[str] = []

    def trabajar(camara: Camara) -> None:
        try:
            tarea(camara)
        except Exception:
            fallas.append(camara.id)
            log.exception("Cámara %s: error inesperado", camara.id)

    hilos = [threading.Thread(target=trabajar, args=(c,), daemon=True) for c in camaras]
    for hilo in hilos:
        hilo.start()
    fin = time.monotonic() + segundos if segundos else None
    proximo_borrado = 0.0
    try:
        while any(h.is_alive() for h in hilos) and (fin is None or time.monotonic() < fin):
            if time.monotonic() >= proximo_borrado:
                proximo_borrado = time.monotonic() + 3600
                _borrar_vencidas(cfg)
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    detener.set()
    for hilo in hilos:
        hilo.join(timeout=fuentes.LIMITE_CONEXION_MS / 1000 + 2)
    return 1 if fallas else 0


def marcar(cfg: Config, camara: Camara, video: Path | None, imagen: Path | None, desde: float) -> int:
    from .entrada import cargar_recorridos, guardar_recorrido
    from .marcador import marcar as abrir_ventana, marcar_recorrido

    if imagen:
        pixeles = archivos.leer_imagen(imagen)
    elif video:
        primera = next(fuentes.imagenes_video(video, 1, datetime.now(timezone.utc), desde), None)
        if primera is None:
            raise ErrorFuente(f"El video no tiene imagen en el segundo {desde:g}")
        pixeles = primera.pixeles
    else:
        captura = fuentes.abrir_rtsp(cfg.url(camara))
        try:
            ok, pixeles = captura.read()
        finally:
            captura.release()
        if not ok or pixeles is None:
            raise ErrorFuente("La cámara no entregó imagen. Usá el comando 'probar'.")

    if camara.es_barrera:
        recorrido = marcar_recorrido(pixeles, cargar_recorridos(cfg.archivo_barreras).get(camara.id), camara.nombre)
        if recorrido is None:
            print(f"{camara.nombre}: no se cambió nada.")
            return 1
        guardar_recorrido(cfg.archivo_barreras, camara.id, recorrido)
        print(f"{camara.nombre}: guardado")
        return 0

    existentes = cocheras.cargar(cfg.archivo_cocheras).get(camara.id, {})
    marcadas = abrir_ventana(pixeles, camara.habitaciones, existentes)
    if marcadas is None:
        print("Cancelado: no se guardó ningún cambio.")
        return 1
    cocheras.guardar(cfg.archivo_cocheras, camara.id, marcadas)
    print(f"Guardado en {cfg.archivo_cocheras}")
    return 0


def marcar_todas(cfg: Config) -> int:
    """Una cámara atrás de otra. Con ESC queda como estaba y sigue con la próxima."""
    for camara in cfg.camaras:
        print(f"\n{camara.nombre}: abriendo la imagen...")
        try:
            marcar(cfg, camara, None, None, 0)
        except ErrorFuente as error:
            print(f"{camara.nombre}: {error}")
    return 0


def analizar(cfg: Config, camara: Camara, video: Path | None) -> int:
    """Muestra cada cambio de estado. No abre estadías ni envía datos."""
    from .estado import Analizador
    from .objetos import DetectorObjetos

    marcadas = cocheras.cargar(cfg.archivo_cocheras).get(camara.id, {})
    analizador = Analizador(marcadas, DetectorObjetos(cfg.datos / "modelos" / "yolox_s.onnx"))
    inicio = datetime.now(timezone.utc)
    if video:
        imagenes = fuentes.imagenes_video(video, cfg.intervalo_segundos, inicio)
    else:
        imagenes = fuentes.imagenes_camara(camara.id, cfg.url(camara), cfg.intervalo_segundos, threading.Event())
    anteriores: dict[int, tuple] = {}
    cuentas: dict[int, dict[str, int]] = {h: {} for h in marcadas}
    try:
        for imagen in imagenes:
            for habitacion, lectura in analizador.procesar(imagen).items():
                estado = lectura.estado.value
                cuentas[habitacion][estado] = cuentas[habitacion].get(estado, 0) + 1
                if anteriores.get(habitacion) == (estado, lectura.motivo):
                    continue
                anteriores[habitacion] = (estado, lectura.motivo)
                segundos = int((imagen.momento - inicio).total_seconds())
                hora = f"{segundos // 60:02d}:{segundos % 60:02d}" if video else f"{imagen.momento.astimezone():%H:%M:%S}"
                print(f"{hora}  HAB {habitacion}  {estado.upper()} ({lectura.motivo})", flush=True)
    except KeyboardInterrupt:
        pass
    print("Resumen")
    for habitacion, cuenta in cuentas.items():
        total = sum(cuenta.values()) or 1
        print(f"  HAB {habitacion}: " + ", ".join(f"{e} {n * 100 // total} %" for e, n in cuenta.items()))
    return 0


def _hora(momento: datetime | None, incierta: bool = False) -> str:
    return f"{momento.astimezone():%d/%m %H:%M:%S}{' (aprox.)' if incierta else ''}" if momento else "en curso"


def _describir(cambio: Estadia | Aviso) -> str:
    if isinstance(cambio, Aviso):
        explicado = " (después se abrió una estadía)" if cambio.estadia_id else ""
        return f"HAB {cambio.habitacion}: a revisar, persona sin vehículo, {_hora(cambio.inicio)}{explicado}"
    texto = f"HAB {cambio.habitacion}: {_hora(cambio.inicio, cambio.inicio_incierto)} a "
    texto += _hora(cambio.fin, cambio.fin_incierto)
    if cambio.vehiculo:
        texto += f", {cambio.vehiculo}"
    if cambio.segundos_sin_imagen:
        texto += f", {cambio.segundos_sin_imagen / 60:.0f} min sin imagen"
    return texto


def _iniciar_muestras(cfg: Config) -> datetime:
    ahora = datetime.now(timezone.utc)
    try:
        hasta = muestras.iniciar(cfg.muestras, ahora)
    except OSError as error:  # es un extra: no debe impedir que arranque
        log.error("No se guardan fotos para aprender: %s", error)
        return ahora
    if hasta > ahora:
        log.info("Guardando fotos para aprender hasta el %s", f"{hasta.astimezone():%d/%m %H:%M}")
    return hasta


def vigilar(cfg: Config, camaras: list[Camara], video: Path | None, inicio: datetime | None) -> int:
    """Registra estadías en la base local. Con un video usa una base temporal y no guarda nada."""
    from .entrada import INTERVALO_SEGUNDOS, Contador, Paso, cargar_recorridos
    from .estado import Analizador
    from .objetos import DetectorObjetos
    from .posicion import Vigia

    todas = cocheras.cargar(cfg.archivo_cocheras)
    recorridos = cargar_recorridos(cfg.archivo_barreras)
    for camara in camaras:
        if not camara.es_barrera and not todas.get(camara.id):
            raise ErrorConfig(f"La cámara {camara.id} no tiene cocheras marcadas")
    # Una barrera sin marcar no debe frenar el registro de las habitaciones.
    for camara in [c for c in camaras if c.es_barrera and c.id not in recorridos]:
        log.warning("%s: sin recorrido marcado, no cuenta vehículos. Usá el comando 'marcar'.", camara.nombre)
    camaras = [c for c in camaras if not c.es_barrera or c.id in recorridos]
    if not camaras:
        raise ErrorConfig("No hay ninguna cámara lista para vigilar")
    detector = DetectorObjetos(cfg.datos / "modelos" / "yolox_s.onnx")
    detener = threading.Event()

    def seguir(camara: Camara, imagenes: Iterator[Imagen], base: Path | str, fotos: Path | None,
               tablero: Tablero | None = None) -> None:
        if camara.es_barrera:
            return contar(camara, imagenes, base, tablero)
        marcadas = todas[camara.id]
        almacen = Almacen(base)
        try:
            vigilante = Vigilante(camara.id, marcadas, Analizador(marcadas, detector), almacen, cfg.tiempos,
                                  fotos, tablero, Vigia(cfg.vistas / f"{camara.id}.npz", marcadas) if tablero else None,
                                  muestras.Muestrario(cfg.muestras, marcadas, muestras_hasta) if tablero else None)
            vistos: set[str] = set()
            for imagen in imagenes:
                for cambio in vigilante.procesar(imagen):
                    if isinstance(cambio, Estadia) or cambio.id not in vistos or cambio.estadia_id:
                        log.info("%s", _describir(cambio))
                    vistos.add(cambio.id)
        finally:
            almacen.cerrar()

    def contar(camara: Camara, imagenes: Iterator[Imagen], base: Path | str, tablero: Tablero | None) -> None:
        almacen = Almacen(base)
        contador = Contador(camara.id, recorridos[camara.id], detector)
        sin_guardar: list[Paso] = []
        vigia = Vigia(cfg.vistas / f"{camara.id}.npz", {}, recorridos[camara.id]) if tablero else None
        try:
            for imagen in imagenes:
                pasos = contador.procesar(imagen)
                sin_guardar += pasos
                for paso in pasos:
                    log.info("%s: pasó %s, %s", camara.nombre, paso.vehiculo, _hora(paso.momento))
                try:
                    while sin_guardar:
                        almacen.guardar_paso(sin_guardar[0])
                        del sin_guardar[0]
                except sqlite3.Error as error:
                    log.error("%s: no se pudo guardar, se reintenta: %s", camara.nombre, error)
                if tablero and vigia:
                    vigia.revisar(imagen)
                    with tablero.candado:
                        tablero.anotar_imagen(camara.id, imagen.momento)
                        tablero.anotar_posicion(camara.id, vigia.posicion.value, vigia.desde)
        finally:
            almacen.cerrar()

    def intervalo(camara: Camara) -> float:
        return INTERVALO_SEGUNDOS if camara.es_barrera else cfg.intervalo_segundos

    if video:
        comienzo = inicio.astimezone(timezone.utc) if inicio else datetime.now(timezone.utc)
        seguir(camaras[0], fuentes.imagenes_video(video, intervalo(camaras[0]), comienzo), ":memory:", None)
        return 0
    urls = {c.id: cfg.url(c) for c in camaras}
    sistema = cfg.sistema()
    base = cfg.datos / "detector.db"
    tablero = Tablero({c.id: tuple(todas.get(c.id, ())) for c in camaras})
    with archivos.uso_exclusivo(cfg.datos / "vigilar.lock"):
        muestras_hasta = _iniciar_muestras(cfg)
        Almacen(base).cerrar()  # la crea una sola vez: si los hilos la crean juntos, se bloquean
        envio = None
        if sistema:
            destino = Sistema(*sistema)
            sincronizador = Sincronizador(base, tablero, destino.enviar, destino.enviar_foto, cfg.fotos,
                                         enviar_pasos=destino.enviar_pasos)
            envio = threading.Thread(target=sincronizador.trabajar, args=(detener,), daemon=True)
            envio.start()
        log.info("Vigilando%s. Ctrl+C para terminar.", "" if sistema else ", sin enviar al sistema")
        try:
            return _en_hilos(cfg, camaras, lambda c: seguir(c, fuentes.imagenes_camara(
                c.id, urls[c.id], intervalo(c), detener), base, cfg.fotos, tablero), detener)
        finally:
            detener.set()
            tablero.cambio.set()
            if envio:
                envio.join(timeout=10)


def listar(cfg: Config, cantidad: int) -> int:
    almacen = Almacen(cfg.datos / "detector.db")
    try:
        lineas = [_describir(e) for e in almacen.ultimas(cantidad)]
        print("\n".join(["Estadías detectadas:", *lineas] if lineas else ["Todavía no hay estadías detectadas."]))
        if faltan := sum(len(almacen.pendientes(t)) for t in ("estadias", "avisos", "pasos")):
            print(f"Sin enviar al sistema: {faltan}")
        if avisos := almacen.avisos_sin_explicar(cantidad):
            print("\n".join(["Avisos:", *(_describir(a) for a in avisos)]))
    finally:
        almacen.cerrar()
    return 0


def _positivo(texto: str) -> float:
    valor = float(texto)
    if not 0 <= valor < float("inf"):
        raise argparse.ArgumentTypeError("debe ser 0 o más")
    return valor


def main(argumentos: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="chezz_detector")
    parser.add_argument("--datos", type=Path, default=DATOS_PREDETERMINADOS,
                        help="carpeta de configuración, imágenes y registros (predeterminada: %(default)s)")
    comandos = parser.add_subparsers(dest="comando", required=True)
    comandos.add_parser("preparar", help="crea la carpeta de datos con la configuración inicial")

    p = comandos.add_parser("probar", help="prueba la conexión y los canales 01 y 02")
    p.add_argument("--camara", required=True)

    p = comandos.add_parser("capturar", help="guarda una imagen por intervalo")
    p.add_argument("--camara", help="si se omite, usa todas")
    p.add_argument("--video", type=Path, help="usa un archivo en lugar de la cámara")
    p.add_argument("--segundos", type=_positivo, help="termina solo después de este tiempo")

    p = comandos.add_parser("marcar", help="abre la ventana para marcar las cocheras o el recorrido de una barrera")
    p.add_argument("--camara", help="si se omite, pasa por todas")
    origen = p.add_mutually_exclusive_group()
    origen.add_argument("--video", type=Path)
    origen.add_argument("--imagen", type=Path)
    p.add_argument("--desde", type=_positivo, default=0, help="segundo del video a mostrar")

    p = comandos.add_parser("analizar", help="muestra el estado de cada cochera y sus cambios")
    p.add_argument("--camara", required=True)
    p.add_argument("--video", type=Path)

    p = comandos.add_parser("vigilar", help="registra las estadías en la base local")
    p.add_argument("--camara", help="si se omite, usa todas")
    p.add_argument("--video", type=Path, help="prueba con un video, sin guardar nada")
    p.add_argument("--inicio", type=datetime.fromisoformat, help="fecha y hora en que empieza el video")

    p = comandos.add_parser("estadias", help="muestra las últimas estadías detectadas")
    p.add_argument("--cantidad", type=int, default=30)

    args = parser.parse_args(argumentos)
    if args.comando == "preparar":
        return preparar(args.datos)
    try:
        cfg = config.cargar(args.datos)
        registro.configurar(cfg.datos, cfg.secretos())
        if args.comando == "probar":
            return probar(cfg, cfg.camara(args.camara))
        if args.comando == "marcar":
            if args.camara:
                return marcar(cfg, cfg.camara(args.camara), args.video, args.imagen, args.desde)
            if args.video or args.imagen:
                raise ErrorConfig("Con --video o --imagen hay que indicar --camara")
            return marcar_todas(cfg)
        if args.comando == "analizar":
            return analizar(cfg, cfg.camara(args.camara), args.video)
        if args.comando == "estadias":
            return listar(cfg, args.cantidad)
        if args.video and not args.camara:
            raise ErrorConfig("Con --video hay que indicar --camara")
        elegidas = [cfg.camara(args.camara)] if args.camara else list(cfg.camaras)
        if args.comando == "capturar" and not args.camara:
            elegidas = [c for c in elegidas if not c.es_barrera]
        if args.comando == "vigilar":
            return vigilar(cfg, elegidas, args.video, args.inicio)
        return capturar(cfg, elegidas, args.video, args.segundos)
    except (ErrorConfig, ErrorFuente, OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
