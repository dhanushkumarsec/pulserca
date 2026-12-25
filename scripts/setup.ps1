$ErrorActionPreference = "Stop"
$py = if (Get-Command python -ErrorAction SilentlyContinue) { "python" } else { "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe" }
if (-not (Test-Path ".venv")) {
    & $py -m venv .venv
}
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -e . --no-build-isolation --no-deps
Write-Host "Setup complete."
