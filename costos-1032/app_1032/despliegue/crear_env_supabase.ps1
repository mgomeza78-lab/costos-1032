# crear_env_supabase.ps1 — Crea/actualiza app_1032\.env con DB_OWNER_URL de Supabase y prueba la conexión.
#
# Uso (en una terminal de PowerShell, NO dentro de Claude):
#   cd C:\dev\SICTAAA\costos-1032-deploy\costos-1032\app_1032
#   powershell -ExecutionPolicy Bypass -File .\despliegue\crear_env_supabase.ps1
#
# Pide la clave de la base (rol postgres) sin mostrarla, la codifica para la URL y la guarda en
# .env (excluido de git). Nunca escribe la clave en pantalla ni en otro archivo.

param(
  [string]$Ref    = "bcbevnigyfzfyzdniatu",               # referencia del proyecto Supabase
  [string]$Region = "aws-0-us-east-1"                     # host del Session pooler
)

$app = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $app ".env"
$py = Join-Path $app ".venv\Scripts\python.exe"

Write-Host "Proyecto: $Ref   Pooler: $Region.pooler.supabase.com:5432 (Session pooler)"
$sec = Read-Host "Clave de la base de datos (rol postgres)" -AsSecureString
$plano = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
if ([string]::IsNullOrWhiteSpace($plano)) { Write-Host "No se escribió ninguna clave." -ForegroundColor Red; exit 1 }
$cod = [Uri]::EscapeDataString($plano)
$linea = "DB_OWNER_URL=postgresql+psycopg://postgres.${Ref}:${cod}@${Region}.pooler.supabase.com:5432/postgres?sslmode=require"

# Conserva las demás líneas del .env y reemplaza (o agrega) DB_OWNER_URL.
$otras = @()
if (Test-Path $envFile) { $otras = Get-Content $envFile | Where-Object { $_ -notmatch '^\s*DB_OWNER_URL\s*=' } }
Set-Content -Path $envFile -Value (@($linea) + $otras) -Encoding utf8
$plano = $null; $cod = $null; $linea = $null
Write-Host ".env guardado: $envFile ($((Get-Item $envFile).LastWriteTime))" -ForegroundColor Green

# Prueba de conexión (solo lectura).
$prueba = @'
import re, sys
from sqlalchemy import create_engine, text
u = re.search(r"^\s*DB_OWNER_URL\s*=\s*(\S+)", open(sys.argv[1], encoding="utf-8-sig").read(), re.M).group(1)
try:
    with create_engine(u).connect() as c:
        print("CONEXION OK como", c.execute(text("select current_user")).scalar())
except Exception as e:
    msg = str(e).splitlines()[0]
    print("FALLO:", re.sub(r"://[^@]+@", "://***@", msg))
    sys.exit(1)
'@
if (Test-Path $py) { $prueba | & $py -I - $envFile } else { Write-Host "No se encontró $py; omito la prueba." }
