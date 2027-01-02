# Detector por cámaras

Hecho hasta ahora:

1. Conectarse al grabador, guardar imágenes y marcar las cocheras.
2. Reconocer el estado de cada cochera.
3. Abrir y cerrar estadías, guardadas en esta PC.
4. Enviarlas al sistema del hotel y pasar cada habitación del switch a la cámara.
5. Mostrar el control por cámaras, con clave, en la página de Estela.

## Instalación (Windows, Python 3.12 o superior)

Desde esta carpeta, en PowerShell:

```powershell
python -m venv C:\ChezzDetector\venv
C:\ChezzDetector\venv\Scripts\python -m pip install -r requirements.txt
C:\ChezzDetector\venv\Scripts\python -m chezz_detector preparar
```

`preparar` crea en `C:\ChezzDetector`:

- `.env`: dirección, usuario y clave del grabador. Completarlo a mano.
- `camaras.json`: cámaras, habitaciones y URL de cada una. No lleva claves.

La carpeta está fuera del repo a propósito: el repo está en OneDrive y las
claves y fotos se subirían a esa nube. Si otras personas usan la PC, restringir
el acceso a `C:\ChezzDetector` desde las propiedades de la carpeta.

## Uso

En los ejemplos, `python` es `C:\ChezzDetector\venv\Scripts\python`.

```powershell
# Probar la conexión y los canales 301 y 302 (guarda una imagen de cada uno)
python -m chezz_detector probar --camara A3

# Marcar las cocheras desde la cámara, un video o una imagen
python -m chezz_detector marcar --camara A3
python -m chezz_detector marcar --camara A3 --video C:\ChezzDetector\videos\dia.mp4 --desde 30

# Guardar una imagen cada 2,5 s (Ctrl+C para terminar)
python -m chezz_detector capturar
python -m chezz_detector capturar --camara A3 --video C:\ChezzDetector\videos\dia.mp4
```

Marcar las 4 esquinas de la abertura completa de cada cochera: la zona que tapa la cortina cuando
está baja. Clic agrega un punto, clic derecho lo deshace, Enter confirma y pasa
a la siguiente, Esc sale sin guardar.

Para usar el canal secundario, cambiar `301` por `302` en `camaras.json`.
Las cocheras marcadas sirven para los dos.

## Estado de las cocheras

Requiere el modelo oficial YOLOX-S de Megvii (36 MB, no se guarda en el repo).
Descargarlo de
<https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx>
y guardarlo en `C:\ChezzDetector\modelos\yolox_s.onnx`. El programa verifica
que sea exactamente ese archivo.

```powershell
python -m chezz_detector analizar --camara HAB5-8 --video C:\ChezDetector\videos\dia.mp4
```

Muestra cada cambio de estado:

| Se ve | Estado |
|---|---|
| Cortina que tapa la mitad o más | ocupada |
| Auto o moto adentro | ocupada |
| Cortina alta, sin vehículo | libre |
| Cortina alta, sin vehículo, con una persona | revisar |
| Cortina entre un tercio y la mitad, sin vehículo | desconocido |
| No se distingue la cortina ni un vehículo | desconocido |

Licencias: el código de YOLOX es Apache 2.0. El modelo se publica en el mismo
proyecto, sin una licencia aparte. ONNX Runtime es MIT.

## Estadías

```powershell
# Con las cámaras (Ctrl+C para terminar)
python -m chezz_detector vigilar

# Prueba con un video: muestra las estadías y no guarda nada
python -m chezz_detector vigilar --camara HAB5-8 --video C:\ChezDetector\videos\dia.mp4 --inicio "2026-12-29 16:36:44"

# Ver las últimas registradas
python -m chezz_detector estadias
```

- Ocupada 5 min seguidos abre una estadía; vacía 3 min seguidos la cierra. Se
  cambian con `abrir_minutos` y `cerrar_minutos` en `camaras.json`.
- La hora de inicio y de fin es la del primer cambio.
- "Desconocido" o sin imagen no abre, no cierra ni suma tiempo. Si pasa más de
  1 min sin imagen, la hora del cambio queda como `(aprox.)`.
- Persona en una cochera vacía, sin vehículo: queda un aviso "a revisar". Si
  enseguida bajan la cortina y se abre una estadía, el aviso se une a ella.

Se guardan en `C:\ChezzDetector\detector.db`, y las fotos de inicio y fin en
`C:\ChezzDetector\fotos`, solo con esa cochera a la vista.

## Envío al sistema

Sin configurar, `vigilar` funciona igual y no envía nada. Para activarlo:

1. En el servidor, definir `DETECTOR_TOKEN` (una clave larga al azar, de 32
   caracteres o más) y crear las tablas, desde `backend`:
   `npm run camaras:instalar`. Solo agrega tablas; no cambia las existentes.
2. En `C:\ChezzDetector\.env`, agregar `SISTEMA_URL` (con `https://`) y el
   mismo `DETECTOR_TOKEN`.

Envía cada minuto y apenas hay un cambio. Sin internet guarda todo y lo manda
después, sin duplicar. También envía las fotos de inicio y fin, que quedan en la
base del sistema y se borran solas a los 15 días.

Al principio **todas las habitaciones siguen con el switch** y lo de las cámaras
se guarda aparte. Para pasar una, desde `backend`:

```powershell
npm run registro -- 5 camara
```

Pide que la habitación esté libre y su cámara enviando imagen. Desde ahí la
cámara crea los turnos, el switch no registra y no se apaga sola a las 2 horas.
Todo uso que detecta la cámara es un turno, también los de 15 minutos o menos.
Para volver atrás: `npm run registro -- 5 switch`.

## Registro de cámaras

En el servidor, definir `ESTELA_CLAVE` (10 caracteres o más). Sin ella la sección
queda desactivada. Se entra desde la página de Estela, y la sesión dura 30 días;
cambiar la clave cierra todas las sesiones.

Es un registro propio, con el formato de la planilla: habitación, entrada, salida,
vehículo, fotos y total según la tarifa. No se compara con el switch ni con lo que
carga recepción. El día va de 07:00 a 07:00 y se divide en mañana, tarde y noche.

## Contador de las barreras

Las cámaras de las barreras van en `camaras.json` sin `habitaciones`, con el id `ENTRADA` o `SALIDA`:

```json
{ "id": "ENTRADA", "nombre": "Entrada",
  "url": "rtsp://{usuario}:{clave}@{host}:{puerto}/Streaming/Channels/1802" }
```

`marcar --camara ENTRADA` pide dos clics: por dónde aparece el vehículo y hacia dónde va.
Se cuenta al pasar la mitad de ese recorrido, y los que van en sentido contrario no.
Si se mueve la cámara hay que volver a marcarlo. Queda en `barreras.json`. Solo se guardan la hora y si es auto o moto.
`vigilar --camara ENTRADA --video archivo.mp4` permite probarlo con un video.

El sistema junta cada vehículo con una habitación que se ocupó hasta 15 minutos después;
lo que queda sin pareja figura "a revisar". De la salida solo muestra cuántos salieron. Requiere la tabla `camara_pasos` de `camaras.sql`.

## Arranque automático

`instalador/1-INSTALAR.cmd` copia el programa y crea la tarea de Windows `ChezDetector`: arranca al
prender la PC, sin ventana, y se levanta sola si se cae. `2-MARCAR.cmd` pasa por todas las cámaras
para volver a marcarlas y reinicia el detector.

## Actualizaciones

La tarea `ChezDetector-Actualizar` mira todos los días a las 9 la rama `detector-estable`. Si hay una
versión nueva la baja, corre sus pruebas y recién entonces la pone. Si no conectan las mismas cámaras que
antes, vuelve a la anterior y no la reintenta. Las marcas solo cambian si la versión trae otras. El
resultado queda en `logs/actualizador.log`.

Para publicar una versión: `bash detector/instalador/publicar.sh <carpeta con los tres .json>`.

## Imágenes

Con las cocheras marcadas, lo que queda afuera se guarda en negro. Antes de
marcarlas, y en las imágenes de `probar`, se guarda la imagen completa.
Durante los primeros 7 días `vigilar` guarda además recortes de cada cochera en
`muestras/`: cada 20 minutos, al cambiar y cuando duda. Sirven para enseñarle cómo se
ve cada una. No se envían. Para otra semana, borrar `muestras/desde.txt` y reiniciar.

Las imágenes de más de 15 días se borran mientras `capturar` o `vigilar` están en uso.

## Tests

```powershell
python -m unittest discover -s tests -t .
```

La prueba con videos reales se omite si no están los videos o el modelo.
