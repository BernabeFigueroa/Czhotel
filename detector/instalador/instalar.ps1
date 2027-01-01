# Actualiza el detector y lo deja arrancando solo con Windows, sin ventana.
# No toca .env, detector.db ni las fotos.
param([switch]$SoloReiniciar)
$ErrorActionPreference = 'Stop'
$datos = 'C:\ChezzDetector'
$python = "$datos\venv\Scripts\python.exe"
$tarea = 'ChezDetector'

function Detener {
    Stop-ScheduledTask -TaskName $tarea -ErrorAction SilentlyContinue
    # También el que se haya abierto a mano en una ventana.
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" |
        Where-Object { $_.CommandLine -match 'chezz_detector.*vigilar' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
}

function Mostrar-Estado {
    Write-Host "`nArrancando, esperar 40 segundos..."
    $desde = Get-Date
    Start-ScheduledTask -TaskName $tarea
    Start-Sleep -Seconds 40
    $log = "$datos\logs\detector.log"
    $nuevas = Get-Content $log -Encoding UTF8 -Tail 200 | Where-Object {
        $_ -match '^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)' -and [datetime]$Matches[1] -ge $desde.AddSeconds(-1) }
    $nuevas | Write-Host
    $total = @((Get-Content "$datos\camaras.json" -Raw -Encoding UTF8 | ConvertFrom-Json).camaras).Count
    $conectadas = @($nuevas | ForEach-Object { if ($_ -match 'mara (\S+): conectada') { $Matches[1] } } | Sort-Object -Unique).Count
    if ((Get-ScheduledTask -TaskName $tarea).State -eq 'Running' -and $conectadas -gt 0) {
        $color = if ($conectadas -eq $total) { 'Green' } else { 'Yellow' }
        Write-Host "`nFUNCIONA: $conectadas de $total camaras conectadas." -ForegroundColor $color
        if ($conectadas -lt $total) { Write-Host 'Falta alguna: sacale una foto a esta ventana.' -ForegroundColor Yellow }
    } else {
        Write-Host "`nNO ESTA FUNCIONANDO. Sacale una foto a esta ventana." -ForegroundColor Red
    }
}

try {
    if (-not (Test-Path $python)) { throw "No esta instalado el programa en $datos" }
    if (-not (Test-Path "$datos\.env")) { throw "Falta $datos\.env" }
    Detener
    if (-not $SoloReiniciar) {
        $origen = $PSScriptRoot
        $copia = "$datos\respaldo-$(Get-Date -Format yyyyMMdd-HHmmss)"
        New-Item -ItemType Directory $copia | Out-Null
        foreach ($f in 'camaras.json', 'cocheras.json', 'programa') {
            if (Test-Path "$datos\$f") { Copy-Item "$datos\$f" $copia -Recurse }
        }
        Write-Host "Copia de lo anterior: $copia"
        Copy-Item "$origen\programa\*" "$datos\programa" -Recurse -Force
        Copy-Item "$origen\datos\*" $datos -Recurse -Force

        # Corre con este mismo usuario, este o no la sesion abierta. Cada 5 minutos revisa: si se cayo, lo levanta.
        $accion = New-ScheduledTaskAction -Execute $python -Argument '-m chezz_detector vigilar' -WorkingDirectory "$datos\programa"
        $alPrender = New-ScheduledTaskTrigger -AtStartup
        $siempre = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
        $ajustes = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
            -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
        $ajustes.Priority = 5  # la predeterminada de las tareas es baja
        $usuario = [Security.Principal.WindowsIdentity]::GetCurrent().Name
        try {
            $quien = New-ScheduledTaskPrincipal -UserId $usuario -LogonType S4U
            Register-ScheduledTask -TaskName $tarea -Action $accion -Trigger $alPrender, $siempre `
                -Settings $ajustes -Principal $quien -Force | Out-Null
            Write-Host 'Listo: arranca solo al prender la PC.'
        } catch {
            # Algunas cuentas no lo permiten: entonces arranca al iniciar sesion, tambien sin ventana.
            $accion = New-ScheduledTaskAction -Execute "$datos\venv\Scripts\pythonw.exe" -Argument '-m chezz_detector vigilar' -WorkingDirectory "$datos\programa"
            $alEntrar = New-ScheduledTaskTrigger -AtLogOn -User $usuario
            $quien = New-ScheduledTaskPrincipal -UserId $usuario -LogonType Interactive
            Register-ScheduledTask -TaskName $tarea -Action $accion -Trigger $alEntrar, $siempre `
                -Settings $ajustes -Principal $quien -Force | Out-Null
            Write-Host 'Listo: arranca solo al iniciar sesion en Windows.'
        }

        # Una vez por dia busca versiones nuevas. Ver actualizar.ps1.
        $propio = "$datos\actualizador"
        New-Item -ItemType Directory "$propio\aplicados" -Force | Out-Null
        Copy-Item "$origen\actualizar.ps1" $propio -Force
        Copy-Item "$origen\datos\*.json" "$propio\aplicados" -Force
        $accion = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$propio\actualizar.ps1`""
        $ajustes = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 1) `
            -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RunOnlyIfNetworkAvailable
        Register-ScheduledTask -TaskName "$tarea-Actualizar" -Action $accion -Trigger (New-ScheduledTaskTrigger -Daily -At '09:00') `
            -Settings $ajustes -Principal $quien -Force | Out-Null
        Write-Host 'Listo: todos los dias a las 9 busca actualizaciones.'
        powercfg /change standby-timeout-ac 0
        powercfg /change hibernate-timeout-ac 0
    }
    Mostrar-Estado
} catch {
    Write-Host "`nERROR: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'Sacale una foto a esta ventana.'
}
Read-Host "`nEnter para cerrar"
