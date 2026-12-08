$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Model = (Get-Content (Join-Path $Root "config.json") -Raw | ConvertFrom-Json).model

function Step($msg) { Write-Host ""; Write-Host "==> $msg" -ForegroundColor Cyan }
function Fail($msg) { Write-Host ""; Write-Host "EROARE: $msg" -ForegroundColor Red; exit 1 }

function Have-Winget { return [bool](Get-Command winget -ErrorAction SilentlyContinue) }

function Find-Python {
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) {
        try { $v = & py -3 -c "import sys; print(sys.version_info[1])" 2>$null
              if ($LASTEXITCODE -eq 0 -and [int]$v -ge 10) { return @("py", "-3") } } catch {}
    }
    foreach ($ver in "313", "312", "311", "310") {
        $p = Join-Path $env:LOCALAPPDATA "Programs\Python\Python$ver\python.exe"
        if (Test-Path $p) { return @($p) }
        $p = Join-Path $env:ProgramFiles "Python$ver\python.exe"
        if (Test-Path $p) { return @($p) }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike "*WindowsApps*") { return @($cmd.Source) }
    return $null
}

function Find-Ollama {
    $cmd = Get-Command ollama -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $p = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
    if (Test-Path $p) { return $p }
    return $null
}

function Ollama-Up {
    try { Invoke-RestMethod "http://localhost:11434/api/tags" -TimeoutSec 3 | Out-Null; return $true }
    catch { return $false }
}

Write-Host "Instalare Bursa AI" -ForegroundColor Green
Write-Host "Folder: $Root"

# 1. Python
Step "Verific Python"
$Python = Find-Python
if (-not $Python) {
    if (-not (Have-Winget)) {
        Fail "Python lipseste si winget nu e disponibil. Instaleaza Python 3.12 de pe https://www.python.org/downloads/ (bifeaza 'Add python.exe to PATH') si ruleaza din nou instaleaza.bat."
    }
    Write-Host "Instalez Python 3.12 (poate dura cateva minute)..."
    winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
    $Python = Find-Python
    if (-not $Python) { Fail "Python a fost instalat, dar nu il gasesc. Inchide fereastra si ruleaza din nou instaleaza.bat." }
}
$PyExe = $Python[0]; $PyArgs = @($Python | Select-Object -Skip 1)
Write-Host ("Python gasit: " + (& $PyExe @PyArgs --version))

# 2. Ollama
Step "Verific Ollama"
$Ollama = Find-Ollama
if (-not $Ollama) {
    if (-not (Have-Winget)) {
        Fail "Ollama lipseste si winget nu e disponibil. Instaleaza Ollama de pe https://ollama.com/download si ruleaza din nou instaleaza.bat."
    }
    Write-Host "Instalez Ollama..."
    winget install -e --id Ollama.Ollama --silent --accept-package-agreements --accept-source-agreements
    $Ollama = Find-Ollama
    if (-not $Ollama) { Fail "Ollama a fost instalat, dar nu il gasesc. Reporneste calculatorul si ruleaza din nou instaleaza.bat." }
}
Write-Host "Ollama gasit: $Ollama"

# 3. Mediu Python si biblioteci
Step "Creez mediul Python si instalez bibliotecile"
$Venv = Join-Path $Root ".venv"
if (-not (Test-Path (Join-Path $Venv "Scripts\python.exe"))) {
    & $PyExe @PyArgs -m venv $Venv
    if ($LASTEXITCODE -ne 0) { Fail "Nu am putut crea mediul Python." }
}
$VPy = Join-Path $Venv "Scripts\python.exe"
& $VPy -m pip install --upgrade pip --quiet
& $VPy -m pip install -r (Join-Path $Root "requirements.txt")
if ($LASTEXITCODE -ne 0) { Fail "Instalarea bibliotecilor a esuat. Verifica conexiunea la internet." }

# 4. Model LLM
Step "Pornesc Ollama si descarc modelul $Model (aprox. 4-5 GB, o singura data)"
if (-not (Ollama-Up)) {
    Start-Process -FilePath $Ollama -ArgumentList "serve" -WindowStyle Hidden
    for ($i = 0; $i -lt 30 -and -not (Ollama-Up); $i++) { Start-Sleep -Seconds 1 }
}
if (-not (Ollama-Up)) { Fail "Ollama nu porneste. Porneste aplicatia Ollama din meniul Start si ruleaza din nou instaleaza.bat." }
& $Ollama pull $Model
if ($LASTEXITCODE -ne 0) { Fail "Descarcarea modelului a esuat." }

# 5. Scurtatura pe Desktop
Step "Creez scurtatura pe Desktop"
$Desktop = [Environment]::GetFolderPath("Desktop")
$Shell = New-Object -ComObject WScript.Shell
$Lnk = $Shell.CreateShortcut((Join-Path $Desktop "Bursa AI.lnk"))
$Lnk.TargetPath = Join-Path $Root "porneste.bat"
$Lnk.WorkingDirectory = $Root
$Lnk.IconLocation = "$env:SystemRoot\System32\imageres.dll,109"
$Lnk.Save()

Write-Host ""
Write-Host "Instalare terminata! Porneste aplicatia cu iconita 'Bursa AI' de pe Desktop." -ForegroundColor Green
