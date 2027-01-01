# Busca una version nueva y la instala. Si las camaras no conectan, vuelve a la anterior.
# Lo corre la tarea ChezDetector-Actualizar una vez por dia. No toca .env, la base ni las fotos.
param(
    [string]$Raiz = 'C:\ChezzDetector',
    [string]$Tarea = 'ChezDetector',
    [string]$Api = 'https://api.github.com/repos/BernabeFigueroa/Czhotel/commits/detector-estable',
    [string]$Descarga = 'https://github.com/BernabeFigueroa/Czhotel/archive',
    [int]$EsperaMaxima = 480
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$propio = "$Raiz\actualizador"
$python = "$Raiz\venv\Scripts\python.exe"
$logDetector = "$Raiz\logs\detector.log"
$archivos = 'camaras.json', 'cocheras.json', 'barreras.json'

function Anotar($texto) {
    $linea = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $texto"
    Write-Host $linea
    Add-Content "$Raiz\logs\actualizador.log" $linea -Encoding UTF8
}
function Leer($archivo) { if (Test-Path $archivo) { (Get-Content $archivo -Raw).Trim() } else { '' } }
function Huella($archivo) { if (Test-Path $archivo) { (Get-FileHash $archivo).Hash } else { '' } }

function Detener {
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" |
        Where-Object { $_.CommandLine -match 'chezz_detector.*vigilar' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
}

# Camaras cuyo ultimo aviso desde ese momento fue "conectada".
function Contar-Conectadas([datetime]$desde) {
    $ultimo = @{}
    if (Test-Path $logDetector) {
        foreach ($l in Get-Content $logDetector -Encoding UTF8 -Tail 3000) {
            if ($l -match '^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d).*mara (\S+): (conectada|sin imagen)') {
                $camara, $aviso = $Matches[2], $Matches[3]
                if ([datetime]$Matches[1] -ge $desde) { $ultimo[$camara] = $aviso }
            }
        }
    }
    @($ultimo.Values | Where-Object { $_ -eq 'conectada' }).Count
}

function Arrancar-Y-Comprobar([int]$necesarias) {
    $desde = (Get-Date).AddSeconds(-1)
    # Si no deja arrancarla, la propia tarea lo levanta dentro de los 5 minutos.
    Start-ScheduledTask -TaskName $Tarea -ErrorAction SilentlyContinue
    $limite = (Get-Date).AddSeconds($EsperaMaxima)
    while ((Get-Date) -lt $limite) {
        Start-Sleep -Seconds 5
        if ((Contar-Conectadas $desde) -ge $necesarias) {
            Start-Sleep -Seconds ([Math]::Min(30, $EsperaMaxima / 4))  # que siga andando, no solo que arranque
            $vivo = Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" |
                Where-Object { $_.CommandLine -match 'chezz_detector.*vigilar' }
            return ($null -ne $vivo -and (Contar-Conectadas $desde) -ge $necesarias)
        }
    }
    return $false
}

# Cambia el programa completo de una vez, para que nunca quede una mezcla de dos versiones.
function Cambiar-Programa($nuevo, $guardarEn) {
    for ($i = 1; ; $i++) {
        Detener
        try { Move-Item "$Raiz\programa" $guardarEn; break } catch { if ($i -ge 5) { throw } }
    }
    Move-Item $nuevo "$Raiz\programa"
}

$trabajo = "$propio\trabajo"
try {
    New-Item -ItemType Directory $propio, "$propio\aplicados" -Force | Out-Null
    # Si un corte de luz interrumpio el cambio, primero se repone lo que habia.
    if (-not (Test-Path "$Raiz\programa") -and (Test-Path "$propio\anterior\programa")) {
        Move-Item "$propio\anterior\programa" "$Raiz\programa"
        foreach ($f in $archivos) { if (Test-Path "$propio\anterior\$f") { Copy-Item "$propio\anterior\$f" $Raiz -Force } }
        Anotar 'Se repuso la version anterior despues de un corte.'
    }

    $version = "$(Invoke-RestMethod $Api -Headers @{ Accept = 'application/vnd.github.sha' } -UserAgent 'actualizador' -TimeoutSec 30)".Trim()
    if ($version -notmatch '^[0-9a-f]{40}$') { throw 'GitHub no devolvio una version valida' }
    if ($version -eq (Leer "$propio\version.txt")) { Anotar 'Sin novedades.'; return }
    if ($version -eq (Leer "$propio\rechazada.txt")) { Anotar "La version $($version.Substring(0,7)) ya fallo antes: no se vuelve a probar."; return }

    Anotar "Bajando la version $($version.Substring(0,7))"
    if (Test-Path $trabajo) { Remove-Item $trabajo -Recurse -Force }
    New-Item -ItemType Directory $trabajo | Out-Null
    Invoke-WebRequest "$Descarga/$version.zip" -OutFile "$trabajo\v.zip" -UseBasicParsing -TimeoutSec 300
    Expand-Archive "$trabajo\v.zip" "$trabajo\v"
    $paquete = (Get-ChildItem "$trabajo\v" -Directory | Select-Object -First 1).FullName
    foreach ($f in 'programa\chezz_detector\__main__.py', 'actualizar.ps1') {
        if (-not (Test-Path "$paquete\$f")) { throw "La version esta incompleta: falta $f" }
    }

    # Las pruebas corren sobre la copia bajada, con el programa actual todavia funcionando.
    Push-Location "$paquete\programa"
    try {
        $ErrorActionPreference = 'Continue'
        & $python -m unittest discover -s tests -t . *> "$trabajo\pruebas.txt"
        $bien = $LASTEXITCODE -eq 0
    } finally { $ErrorActionPreference = 'Stop'; Pop-Location }
    if (-not $bien) {
        Set-Content "$propio\rechazada.txt" $version
        Copy-Item "$trabajo\pruebas.txt" "$propio\pruebas-fallidas.txt" -Force
        Anotar 'RECHAZADA: no paso las pruebas. No se cambio nada.'
        return
    }

    $necesarias = [Math]::Max(1, (Contar-Conectadas ([datetime]::MinValue)))
    if (Test-Path "$propio\anterior") { Remove-Item "$propio\anterior" -Recurse -Force }
    New-Item -ItemType Directory "$propio\anterior" | Out-Null
    foreach ($f in $archivos) { if (Test-Path "$Raiz\$f") { Copy-Item "$Raiz\$f" "$propio\anterior" } }
    Move-Item "$paquete\programa" "$propio\nuevo-programa" -Force
    try {
        Cambiar-Programa "$propio\nuevo-programa" "$propio\anterior\programa"
        # Las marcas hechas en esta PC se respetan, salvo que la version traiga otras nuevas.
        foreach ($f in $archivos) {
            $traida = "$paquete\datos\$f"
            if ((Test-Path $traida) -and (Huella $traida) -ne (Huella "$propio\aplicados\$f")) { Copy-Item $traida $Raiz -Force }
        }
        $bien = Arrancar-Y-Comprobar $necesarias
    } catch { $bien = $false; Anotar "Error al cambiar: $($_.Exception.Message)" }

    if ($bien) {
        foreach ($f in $archivos) { if (Test-Path "$paquete\datos\$f") { Copy-Item "$paquete\datos\$f" "$propio\aplicados" -Force } }
        Set-Content "$propio\version.txt" $version
        Copy-Item "$paquete\actualizar.ps1" $propio -Force
        Anotar "ACTUALIZADO a $($version.Substring(0,7)): $necesarias o mas camaras conectadas."
    } else {
        Set-Content "$propio\rechazada.txt" $version
        if (Test-Path "$propio\anterior\programa") {
            if (Test-Path "$propio\fallida") { Remove-Item "$propio\fallida" -Recurse -Force }
            if (Test-Path "$Raiz\programa") { Cambiar-Programa "$propio\anterior\programa" "$propio\fallida" }
            else { Move-Item "$propio\anterior\programa" "$Raiz\programa" }
        }
        foreach ($f in $archivos) { if (Test-Path "$propio\anterior\$f") { Copy-Item "$propio\anterior\$f" $Raiz -Force } }
        $volvio = Arrancar-Y-Comprobar 1
        Anotar "RECHAZADA: no conectaron $necesarias camaras. Se volvio a la anterior (funcionando: $volvio)."
    }
} catch {
    Anotar "ERROR: $($_.Exception.Message)"
} finally {
    foreach ($d in $trabajo, "$propio\nuevo-programa") { if (Test-Path $d) { Remove-Item $d -Recurse -Force -ErrorAction SilentlyContinue } }
}
