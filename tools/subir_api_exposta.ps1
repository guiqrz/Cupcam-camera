# Sobe a API do CUPCAM pronta pra ser exposta pelo tunel.
#
# POR QUE ESTE SCRIPT EXISTE: expor a API a mao exige QUATRO variaveis de
# ambiente, e esquecer UMA falha de um jeito diferente a cada vez. Esquecer a
# chave derruba a subida (a guarda pega). Mas esquecer CUPCAM_EXPOSTA nao
# derruba nada: a API sobe com a chave de desenvolvimento aberta na internet —
# o pior desfecho, e o unico silencioso. Aqui as quatro andam juntas.
#
# A QUARTA, desde 20/08/2026: CUPCAM_CAMERA_API_KEY. Esta instancia roda no
# notebook e existe pelas rotas /camera/*, que o site chama com a chave da
# CAMERA — diferente da chave da nuvem. Sem definir esta variavel,
# `ha_chave_de_camera()` e' False e o notebook RECUSA a chave que a Vercel
# manda: a tela de Camera da erro generico, sem dizer que falta uma variavel.
# Era mais um jeito silencioso de errar, entao entrou aqui junto das outras.
#
# Uso (pelo .bat, que dispensa mexer na ExecutionPolicy do Windows):
#   .\subir_api_exposta.bat
#   .\subir_api_exposta.bat -Origens "https://meu-app.vercel.app"
#   .\subir_api_exposta.bat -ChaveDaCamera "<chave-da-camera>"

param(
    [string]$Chave = "",
    [string]$ChaveDaCamera = "",
    [string]$Origens = "",
    [int]$Porta = 8000
)

$ErrorActionPreference = "Stop"

# Onde as chaves moram. %LOCALAPPDATA%\Cupcam primeiro: o Windows nao limpa essa
# pasta, e so' a conta do usuario le. A %TEMP% era o lugar antigo e o Windows a
# esvazia de tempos em tempos — a chave sumia e o app nao subia. Ela continua
# na lista so' como reserva pra quem ainda nao migrou.
$pastasDasChaves = @((Join-Path $env:LOCALAPPDATA "Cupcam"), $env:TEMP)

function Ler-ArquivoDeChave([string]$nomeDoArquivo) {
    foreach ($pasta in $pastasDasChaves) {
        $caminho = Join-Path $pasta $nomeDoArquivo
        if (Test-Path $caminho) {
            $valor = (Get-Content $caminho -Raw)
            if ($valor) {
                Write-Host "Chave lida de $caminho" -ForegroundColor DarkGray
                return $valor.Trim()
            }
        }
    }
    return ""
}

# 1. A chave. Sem ela nao ha o que fazer.
if (-not $Chave) {
    $Chave = Ler-ArquivoDeChave "CHAVE_CUPCAM.txt"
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

# 2. A chave da CAMERA. Mesma logica de arquivo da chave da nuvem, em arquivo
#    proprio: sao valores diferentes de proposito, e guardar os dois no mesmo
#    lugar convidaria a colar um no campo do outro.
if (-not $ChaveDaCamera) {
    $ChaveDaCamera = Ler-ArquivoDeChave "CHAVE_CUPCAM_CAMERA.txt"
}

# Recusa antes de subir, e nao um aviso: sem esta chave o notebook rejeita o
# que a Vercel manda, e o sintoma (erro generico na tela de Camera) nao aponta
# pra variavel nenhuma. Falhar aqui e' a unica forma de dizer o que falta.
if (-not $ChaveDaCamera) {
    Write-Host ""
    Write-Host "Falta a chave da CAMERA (CUPCAM_CAMERA_API_KEY)." -ForegroundColor Red
    Write-Host "Ela e DIFERENTE da chave da nuvem, e precisa ser a MESMA que esta" -ForegroundColor Yellow
    Write-Host "na Vercel em CUPCAM_CAMERA_API_KEY. Gere uma e rode de novo:" -ForegroundColor Yellow
    Write-Host '  py -c "import secrets; print(secrets.token_urlsafe(32))"'
    Write-Host '  .\subir_api_exposta.bat -ChaveDaCamera "<a-chave-gerada>"'
    Write-Host ""
    exit 1
}

if ($ChaveDaCamera -eq "cupcam-dev-trocar-no-dia") {
    Write-Host ""
    Write-Host "Essa e a chave de DESENVOLVIMENTO, publicada no repositorio." -ForegroundColor Red
    Write-Host "O backend a ignora de proposito (ver ha_chave_de_camera), entao" -ForegroundColor Yellow
    Write-Host "a tela de Camera daria erro mesmo com tudo o mais certo." -ForegroundColor Yellow
    Write-Host ""
    exit 1
}

# Duas chaves iguais anulariam a separacao inteira: a do notebook viaja por um
# tunel publico, e o ponto dela e' NAO abrir o banco da nuvem se vazar.
if ($ChaveDaCamera -eq $Chave) {
    Write-Host ""
    Write-Host "A chave da camera esta IGUAL a da nuvem." -ForegroundColor Red
    Write-Host "Elas sao separadas justamente pra que um vazamento no tunel do" -ForegroundColor Yellow
    Write-Host "notebook nao abra o banco da escola. Gere uma segunda chave." -ForegroundColor Yellow
    Write-Host ""
    exit 1
}

# 3. As quatro variaveis, juntas. E o ponto do script: nao da pra definir uma e
#    esquecer as outras.
$env:CUPCAM_API_KEY = $Chave
$env:CUPCAM_CAMERA_API_KEY = $ChaveDaCamera
$env:CUPCAM_EXPOSTA = "1"
if ($Origens) {
    $env:CUPCAM_ORIGENS_PERMITIDAS = $Origens
}

$tamanho = $Chave.Length
$tamanhoDaCamera = $ChaveDaCamera.Length

Write-Host ""
Write-Host "API do CUPCAM - modo exposto" -ForegroundColor Cyan
Write-Host "  chave (nuvem)  : definida ($tamanho caracteres)"
Write-Host "  chave (camera) : definida ($tamanhoDaCamera caracteres), so vale em /camera/*"
Write-Host "  exposta        : sim (a guarda da chave esta ativa)"
if ($Origens) {
    Write-Host "  origens        : $Origens"
} else {
    Write-Host "  origens        : * (use -Origens com o dominio da Vercel)" -ForegroundColor Yellow
}
Write-Host "  porta          : $Porta"
Write-Host ""
Write-Host "Na Vercel, as chaves batem assim (trocar uma pela outra da 401):" -ForegroundColor Yellow
Write-Host "  CUPCAM_API_KEY         -> a chave do RENDER, nao a de cima" -ForegroundColor Yellow
Write-Host "  CUPCAM_CAMERA_API_KEY  -> a chave da camera, a de cima" -ForegroundColor Yellow
Write-Host ""
Write-Host "Noutro terminal, abra o tunel:" -ForegroundColor DarkGray
Write-Host '  .\abrir_tunel.bat' -ForegroundColor DarkGray
Write-Host ""

py -m uvicorn cupcam.web.api:app --port $Porta
