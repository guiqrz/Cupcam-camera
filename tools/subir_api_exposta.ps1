# Sobe a API do CUPCAM pronta pra ser exposta pelo tunel.
#
# POR QUE ESTE SCRIPT EXISTE: expor a API a mao exige tres variaveis de
# ambiente, e esquecer UMA falha de um jeito diferente a cada vez. Esquecer a
# chave derruba a subida (a guarda pega). Mas esquecer CUPCAM_EXPOSTA nao
# derruba nada: a API sobe com a chave de desenvolvimento aberta na internet —
# o pior desfecho, e o unico silencioso. Aqui as tres andam juntas.
#
# Uso (pelo .bat, que dispensa mexer na ExecutionPolicy do Windows):
#   .\subir_api_exposta.bat
#   .\subir_api_exposta.bat -Origens "https://meu-app.vercel.app"

param(
    [string]$Chave = "",
    [string]$Origens = "",
    [int]$Porta = 8000
)

$ErrorActionPreference = "Stop"

# 1. A chave. Sem ela nao ha o que fazer.
if (-not $Chave) {
    $arquivoDaChave = Join-Path $env:TEMP "CHAVE_CUPCAM.txt"
    if (Test-Path $arquivoDaChave) {
        $Chave = (Get-Content $arquivoDaChave -Raw).Trim()
        Write-Host "Chave lida de $arquivoDaChave" -ForegroundColor DarkGray
    }
}

if (-not $Chave) {
    Write-Host ""
    Write-Host "Nenhuma chave informada." -ForegroundColor Red
    Write-Host "Gere uma e rode de novo:" -ForegroundColor Yellow
    Write-Host '  python -c "import secrets; print(secrets.token_urlsafe(32))"'
    Write-Host '  .\subir_api_exposta.bat -Chave "<a-chave-gerada>"'
    Write-Host ""
    exit 1
}

if ($Chave -eq "cupcam-dev-trocar-no-dia") {
    Write-Host ""
    Write-Host "Essa e a chave de DESENVOLVIMENTO, publicada no repositorio." -ForegroundColor Red
    Write-Host "A API serve nome e RA de alunos. Gere uma secreta:" -ForegroundColor Yellow
    Write-Host '  python -c "import secrets; print(secrets.token_urlsafe(32))"'
    Write-Host ""
    exit 1
}

# 2. As tres variaveis, juntas. E o ponto do script: nao da pra definir uma e
#    esquecer as outras.
$env:CUPCAM_API_KEY = $Chave
$env:CUPCAM_EXPOSTA = "1"
if ($Origens) {
    $env:CUPCAM_ORIGENS_PERMITIDAS = $Origens
}

$tamanho = $Chave.Length

Write-Host ""
Write-Host "API do CUPCAM - modo exposto" -ForegroundColor Cyan
Write-Host "  chave    : definida ($tamanho caracteres)"
Write-Host "  exposta  : sim (a guarda da chave esta ativa)"
if ($Origens) {
    Write-Host "  origens  : $Origens"
} else {
    Write-Host "  origens  : * (use -Origens com o dominio da Vercel)" -ForegroundColor Yellow
}
Write-Host "  porta    : $Porta"
Write-Host ""
Write-Host "A MESMA chave precisa estar na Vercel (CUPCAM_API_KEY), senao toda tela da 401." -ForegroundColor Yellow
Write-Host ""
Write-Host "Noutro terminal, abra o tunel:" -ForegroundColor DarkGray
Write-Host "  cloudflared tunnel run cupcam" -ForegroundColor DarkGray
Write-Host ""

py -m uvicorn cupcam.web.api:app --port $Porta
