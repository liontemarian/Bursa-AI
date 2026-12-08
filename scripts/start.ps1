$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$VPy = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VPy)) {
    Write-Host "Aplicatia nu e instalata. Ruleaza mai intai instaleaza.bat." -ForegroundColor Red
    Read-Host "Apasa Enter pentru a inchide"
    exit 1
}

function Ollama-Up {
    try { Invoke-RestMethod "http://localhost:11434/api/tags" -TimeoutSec 3 | Out-Null; return $true }
    catch { return $false }
}

if (-not (Ollama-Up)) {
    $Ollama = (Get-Command ollama -ErrorAction SilentlyContinue).Source
    if (-not $Ollama) { $Ollama = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe" }
    if (Test-Path $Ollama) {
        Write-Host "Pornesc Ollama..."
        Start-Process -FilePath $Ollama -ArgumentList "serve" -WindowStyle Hidden
        for ($i = 0; $i -lt 30 -and -not (Ollama-Up); $i++) { Start-Sleep -Seconds 1 }
    }
}

Write-Host "Bursa AI porneste. Se deschide in browser la http://localhost:8501" -ForegroundColor Green
Write-Host "Lasa aceasta fereastra deschisa cat folosesti aplicatia. Inchide-o ca sa opresti aplicatia."
Start-Process powershell -WindowStyle Hidden -ArgumentList "-NoProfile -Command Start-Sleep -Seconds 5; Start-Process 'http://localhost:8501'"
& $VPy -m streamlit run (Join-Path $Root "app.py")
