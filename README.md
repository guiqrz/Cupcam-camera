# CUPCAM

Plataforma de visão computacional pedagógica: captura vídeo de sala de aula e gera indicadores **coletivos e anônimos** de engajamento da turma. Nenhuma imagem, frame ou vídeo é salvo em disco — só coordenadas numéricas de landmarks corporais.

> Vendo o projeto pela primeira vez? O [`GUIA_COLABORADORES.md`](GUIA_COLABORADORES.md) é uma visita guiada mais explicada — este README aqui é a referência técnica completa.

## Status: Fases 1 a 6 e 8 concluídas e validadas ao vivo — Fase 7 (automação) com a opção 1 concluída; opção 2 (API pro site) deliberadamente adiada

**Fase 2** (comportamento): captura, detecção (YOLOv8), landmarks (MediaPipe), classificação por pessoa (reforçada por detecção de celular físico perto do pulso) e agregação coletiva e anônima da turma — funcionando e validado com câmera real. Falta uma rodada de coleta de dados mais variada pra melhorar a generalização (ver "Limitações conhecidas"). **Bug encontrado numa revisão de código e corrigido (07/07/2026):** `tools/collect_data.py` abria a câmera fora do `try/finally` — se `Detector()`/`ExtractorLandmarks()` falhassem na inicialização, a webcam nunca era liberada (mesma classe de bug já corrigida em `cupcam/main.py` na Fase 1, mas nunca aplicada aqui). Corrigido com o mesmo padrão defensivo.

**Fase 3** (chamada automática): reconhecimento facial via `insightface`, cadastro de turma/aluno, e registro de presença no SQLite — **validado ao vivo em 03/07/2026** (aluno cadastrado reconhecido e marcado presente na sessão real). Limiar de similaridade **calibrado com dados reais em 11/07/2026** (ver Fase 6 abaixo).

**Fase 4** (tempo real + persistência de engajamento): integração MQTT (`paho-mqtt`) com o Mosquitto local e persistência das métricas de engajamento da Fase 2 no SQLite (antes só impressas no terminal) — **validado ao vivo em 03/07/2026** junto com a Fase 3 (chamada e dezenas de leituras de engajamento gravadas na mesma sessão real).

**Fase 5** (debug + documentação): visualização de debug opcional (`MOSTRAR_DEBUG` em `config.py`) com caixas, rótulos de comportamento e RA sobre o vídeo; revisão do README; checklist de critérios de aceitação (ver seção própria mais abaixo).

**Fase 6** (robustez e confiabilidade operacional, **concluída em 11/07/2026**): resiliência a falha por frame (erro isolado não derruba mais a sessão), roster de reconhecimento facial atualizado durante a aula (aluno cadastrado/movido no meio da sessão é pego sem reiniciar), log persistente (`cupcam.log`, com rotação, além do terminal) e calibração do limiar de similaridade facial com dados reais — pessoa não cadastrada ficou em ~0.40 (rejeitada), alunos cadastrados entre 0.63 (ao vivo, luz variável) e 0.85 (foto boa); `LIMIAR_SIMILARIDADE_ROSTO` ajustado de 0.5 (chute inicial) pra **0.55**, o meio entre o pior caso genuíno e o impostor.

**Fase 7** (automação de ponta a ponta, opção 1 concluída): pasta `entrada/` na raiz automatiza cadastro/gestão de turma e aluno sem precisar rodar script manual — larga um arquivo, `cupcam.main` processa sozinho a cada 10s. O caminho manual (`tools/*.py`) continua funcionando igual, em paralelo. Uma API formal para o site (outro repositório) integrar diretamente é decisão futura (opção 2), deliberadamente adiada.

**Fase 8** (painel visual + insights, implementada em 10/07/2026 e **validada ao vivo em 11/07/2026**): a antiga janela de debug virou um **painel completo** (`cupcam/visualizacao/painel.py`) — vídeo com as demarcações + barra lateral com contagens, barras de engajamento, chamada N/M, FPS real e **modo calibração** (mostra a similaridade facial de cada rosto na tela, pra escolher o limiar com dados reais). E um **módulo de insights** (`cupcam/analytics/insights.py`) que, ao fim de cada sessão, calcula e grava no SQLite (tabela `insights`) os resumos prontos pro site exibir ao professor: resumo da aula, quedas de atenção sustentadas, recomendações de dinâmica, padrão de presença por aluno e comparativo com aulas anteriores. A validação ao vivo também diagnosticou e corrigiu um problema sério de desempenho (FPS ~1 → 8-10) — ver "Validado ao vivo" na seção própria mais abaixo.

---

## Como rodar o projeto do zero

### 1. Pré-requisitos
- Windows com **Python 3.10 ou superior**
- Verifique se está instalado:
  ```
  py --version
  ```
  Se não reconhecer `py`, reinstale o Python marcando a opção "Add to PATH" durante a instalação.

> **Importante:** neste projeto, sempre use `py`, nunca `python` sozinho — em alguns Windows, `python` redireciona pra Microsoft Store em vez de rodar o Python instalado.

### 2. Baixar o projeto
```
git clone <url-do-repositorio>
cd Cupcam
```

### 3. Instalar as bibliotecas necessárias
Na raiz do projeto:
```
py -m pip install opencv-python "mediapipe>=0.10.14" ultralytics numpy scikit-learn pandas pytest insightface onnxruntime paho-mqtt
```

### 4. Instalar o Mosquitto (broker MQTT)
Necessário pro tempo real da Fase 4 (métricas ao vivo pro site). Sem ele, o `cupcam.main` roda normalmente — só avisa "MQTT indisponível" e segue salvando tudo no SQLite:
1. Baixe o instalador oficial em [mosquitto.org/download](https://mosquitto.org/download/)
2. Execute como administrador
3. Confirme que está rodando:
   ```
   powershell -Command "Get-Service -Name mosquitto"
   ```
   Deve aparecer `Status: Running`.

**Controlar o serviço manualmente** (PowerShell/CMD como administrador — só é necessário se o passo acima não mostrar `Running`):
```
net start mosquitto
net stop mosquitto
sc query mosquitto
```

**Testar o broker sozinho, sem o CUPCAM** (útil pra confirmar que o Mosquitto está de fato entregando mensagens antes de investigar bug no projeto). Ambos os comandos vêm junto da instalação do Mosquitto — se o terminal não reconhecer, rode a partir da pasta de instalação (ex.: `C:\Program Files\mosquitto`). Num terminal, fique ouvindo tudo que o CUPCAM publica:
```
mosquitto_sub -h localhost -t "cupcam/#" -v
```
Em outro terminal, publique uma mensagem de teste:
```
mosquitto_pub -h localhost -t "cupcam/sala_32A/teste" -m "ok"
```
A mensagem `ok` deve aparecer imediatamente no terminal do `mosquitto_sub`. Troque `sala_32A` pelo valor atual de `SALA_ID` em `cupcam/config.py` se for diferente.

### 5. Testar se tudo está funcionando
Conecte uma webcam e rode:
```
py -m cupcam.main
```
Primeiro aparece `MQTT conectado.` (ou `MQTT indisponível — sistema continua sem tempo real...` se o Mosquitto não estiver rodando — não impede o resto de funcionar). O terminal então fica em silêncio por até 1 segundo e passa a atualizar a cada 1s, algo como:
```
Turma: atento 60% | desatento 30% | indeterminado 10% (media 1.0 pessoas/frame) | Desatencao total: 30%
```
("Desatenção total" soma `desatento` + `usando_celular` — um resumo pra quem quer só um número de engajamento geral, sem perder o detalhe das classes.) Cada leitura dessas também é gravada na tabela `engajamento` do SQLite e publicada em `cupcam/{SALA_ID}/engajamento` via MQTT (se conectado).
Cada leitura considera os últimos 5 segundos de dados (janela deslizante) — por isso a primeira leitura é mais instável, ela se estabiliza conforme mais dados entram na janela. Pressione `Ctrl+C` para encerrar.

**Ou** dê duplo clique no `iniciar.bat` **pelo Explorador de Arquivos do Windows** (não funciona clicando dentro do VS Code — isso só abre o arquivo como texto).

**Rodar sem supervisão (Fase 6/7):** `iniciar_automatico.bat` reinicia o `cupcam.main` sozinho sempre que ele terminar por qualquer motivo (com um intervalo de ~30s entre tentativas via `ping`, não `timeout` — este último falha silenciosamente sob o Agendador de Tarefas do Windows, que roda sem console). Cada reinício fica registrado em `reinicios_automaticos.log`. Ver [`GUIA_COLABORADORES.md`](GUIA_COLABORADORES.md) pro passo a passo de registrar isso no Agendador de Tarefas, pra iniciar sozinho quando o PC ligar. Diferença importante: parar essa versão não é um `Ctrl+C` simples — como ela reinicia sozinha, é preciso fechar a janela do terminal de vez, ou desativar a tarefa agendada.

**Painel visual (opcional, Fase 8):** mude `MOSTRAR_DEBUG = False` para `True` em `cupcam/config.py` e rode de novo. Abre uma janela única com o vídeo ao vivo **mais uma barra lateral de métricas**:
- **Sobre o vídeo:** caixa colorida por pessoa (verde=atento, laranja=desatento, vermelho=usando_celular, cinza=indeterminado) com o rótulo escrito, caixa magenta em cada celular detectado, e o RA do aluno reconhecido abaixo da caixa (no frame em que o ciclo de reconhecimento rodar).
- **Na barra lateral:** sala e turma ativas, duração da sessão, FPS real, status do MQTT, pessoas no frame agora, barras de percentual por classe (janela de 5s), desatenção total, e a chamada (`Presentes: N/M` + lista de RAs confirmados).
- **Modo calibração** (`MODO_CALIBRACAO = True` em `config.py`, junto com `MOSTRAR_DEBUG`): mostra também a **similaridade facial** de cada rosto comparado — `RA 32TB-01 (0.82)` pra quem passou do limiar, `? 32TB-02 (0.41)` em cinza pra quem ficou abaixo. Foi assim que o `LIMIAR_SIMILARIDADE_ROSTO` foi calibrado com números reais em 11/07/2026 (fica desligado desde então — religue só se precisar recalibrar, ex.: com a câmera nova).

Desligado por padrão porque desenhar tudo isso tem custo de CPU — o notebook Acer 2013 é hardware limitado. Pressione `q` com a janela em foco (ou `Ctrl+C` no terminal) para encerrar.

### 6. Comandos disponíveis

| Comando | O que faz |
|---|---|
| `py -m cupcam.main` | Roda o sistema completo: comportamento (câmera → detecção de pessoas e celulares → landmarks → classificação por pessoa → indicador coletivo, janela deslizante de 5s a cada 1s, gravado no SQLite e publicado via MQTT) **e** chamada automática em paralelo (se houver turma cadastrada pra sala/horário atual, reconhece rostos e marca presença no SQLite, publicando contagem agregada via MQTT). Funciona normalmente sem o Mosquitto rodando — só desativa o tempo real, nunca a gravação no SQLite |
| `py -m tools.collect_data` | Grava exemplos de treino rotulados, de **todas as pessoas do frame de uma vez** (usa o mesmo YOLO do sistema principal pra recortar cada pessoa antes de gravar). O rótulo é global: a tecla vale pro frame inteiro, então a coleta é coreografada — "agora todo mundo atento", tecla `1`. Caixa **verde** = pose lida, está entrando no CSV; **vermelha** = pessoa detectada mas sem pose legível, não entra. Grava 1 frame a cada 3 (ver `GRAVAR_1_FRAME_A_CADA`). Pergunta seu nome antes de começar (Enter = usa arquivo padrão). Teclas: `1`=atento, `2`=desatento, `espaço`=pausar, `q`=salvar e sair. **Não há tecla pra celular** — quem decide uso de celular é o YOLO (`cupcam/analytics/celular.py`), que sobrescreve o rótulo depois |
| `py -m tools.train_model` | Combina todos os dados coletados (de qualquer pessoa) e treina o modelo. Descarta as linhas de `usando_celular` (o YOLO é a fonte dessa classe) e mede o acerto com **validação por pessoa** — treina em N-1 arquivos de coleta e testa no que sobrou, que é a única medida honesta de "acerta em gente que nunca viu" |
| `py -m tools.cadastrar_turma` | Cadastra uma turma nova (nome + sala) — precisa existir antes de cadastrar alunos nela. Dia da semana e horário não ficam mais na turma: viraram **aulas**, montadas na tela Coordenação do site |
| `py -m tools.cadastrar_aluno` | Cadastra um aluno (RA, nome, turma) a partir de uma foto local com **um único rosto** — gera o embedding facial via `insightface` e grava no banco; a foto nunca é copiada nem salva pelo projeto. Cadastrar de novo o mesmo RA numa turma diferente avisa no terminal e move o aluno (sobrescreve o embedding com o da nova foto) |
| `py -m tools.mudar_turma` | Move um aluno já cadastrado para outra turma (RA + nome da nova turma) **sem precisar de nova foto** — o embedding facial não muda, só o vínculo de turma. Uso típico: aluno pediu troca de turma |
| `py -m tools.deletar_aluno` | Remove um aluno (RA) e seu embedding facial do banco. Se houver histórico de presença associado, pede confirmação antes de apagar também esse histórico |
| `py -m pytest -v` | Roda a suíte de testes automatizados (`tests/`) — não precisa de câmera real |
| `iniciar_automatico.bat` | Roda `cupcam.main` num loop que reinicia sozinho se ele terminar por qualquer motivo (crash, câmera desconectada). Pensado pra registrar no Agendador de Tarefas do Windows e rodar sem supervisão — ver `GUIA_COLABORADORES.md` |

**Alternativa sem digitar nada (Fase 7):** em vez de rodar os comandos de cadastro acima, dá pra largar um arquivo `.json` na pasta `entrada/` (criada sozinha na raiz do projeto) e deixar o `cupcam.main` processar sozinho, a cada 10 segundos — ver seção própria "Fase 7" mais abaixo pro formato de cada operação.

### 7. Rodar os testes automatizados

O projeto tem uma suíte de testes automatizados (pasta `tests/`, usando `pytest`) que verifica se as partes do sistema continuam funcionando corretamente sem precisar ligar a câmera. Rode a partir da raiz do projeto:

```
py -m pytest -v
```

- O `-m pytest` roda o pytest como módulo do Python — evita depender do comando `pytest` estar no PATH do Windows.
- O `-v` (verbose) mostra o nome de cada teste individualmente. Sem ele, o pytest só mostra um resumo com pontos (`.` = passou, `F` = falhou).

Saída esperada (resumida):
```
tests/test_aggregator.py::test_janela_deslizante_acumula_multiplos_frames PASSED [ 17%]
tests/test_classifier.py::test_limiar_de_confianca_barra_previsao_incerta PASSED [ 64%]
...
======================== 152 passed in 27.62s ========================
```

Outros comandos úteis:

| Comando | O que faz |
|---|---|
| `py -m pytest` | Roda tudo, sem detalhar cada teste (só o resumo final) |
| `py -m pytest tests/test_classifier.py` | Roda só os testes de um arquivo específico |
| `py -m pytest -k confianca` | Roda só os testes cujo nome contém "confianca" |

Rode a suíte sempre que mexer no código de `cupcam/` — se algo quebrar, o pytest aponta exatamente qual teste falhou e por quê, antes de você descobrir o problema testando com a câmera de verdade.

### 8. Inspecionar os dados gravados (SQLite)

O `cupcam.db` (criado automaticamente na raiz do projeto na primeira execução) guarda tudo que o sistema grava: turmas, alunos, sessões, chamada e engajamento. Pra olhar o conteúdo sem escrever nenhum código, use o shell do SQLite que já vem embutido no Python (feche o `cupcam.main` antes — o SQLite trava o arquivo em uso por escrita, mas leitura concorrente funciona):

```
py -m sqlite3 cupcam.db "SELECT name FROM sqlite_master WHERE type='table';"
```

Outras consultas úteis (troque o número de `sessao_id`/`LIMIT` conforme necessário):
```
py -m sqlite3 cupcam.db "SELECT id, turma_id, iniciada_em, encerrada_em FROM sessoes ORDER BY id DESC LIMIT 5;"
py -m sqlite3 cupcam.db "SELECT aluno_ra, presente, confirmado_professor FROM chamada WHERE sessao_id = 1;"
py -m sqlite3 cupcam.db "SELECT registrado_em, media_pessoas_por_frame, percentuais_json FROM engajamento ORDER BY id DESC LIMIT 5;"
py -m sqlite3 cupcam.db "SELECT tipo, gerado_em, payload_json FROM insights WHERE sessao_id = 1;"
```

> **Nota:** o shell interativo (`py -m sqlite3 cupcam.db` sem nenhuma consulta depois) não suporta os atalhos `.tables`/`.schema` de outros clientes SQLite — é só um REPL simples que executa SQL puro. Por isso os exemplos acima passam a consulta direto como argumento; é o jeito mais confiável de funcionar em qualquer instalação.

Isso é só leitura/depuração manual — quem deve consumir esses dados de verdade é o site (outro repositório). Não edite linhas manualmente fora de teste controlado.

**Resetar o banco pra testar do zero:** feche o `cupcam.main` e qualquer `tools/cadastrar_*` primeiro, depois:
```
del cupcam.db
```
Na próxima execução, o arquivo é recriado do zero com o schema atual — turmas e alunos cadastrados antes se perdem. Use só em ambiente de teste, nunca com dados reais de uma turma em produção.

### 9. Problemas comuns

| Sintoma | Causa | Solução |
|---|---|---|
| `python` abre a Microsoft Store (ou não faz nada visível), sem rodar nada | Alias de execução do Windows (`python.exe`/`python3.exe` redirecionando pra Loja em vez de rodar o Python de verdade) | Use `py` em vez de `python` |
| `python`/`pip` dá erro `"não é reconhecido como um comando interno ou externo..."` | Python não está instalado, ou não está no PATH, e o alias da Microsoft Store também está desativado | Use `py`/`py -m pip install ...`; se nem `py` funcionar, reinstale o Python marcando "Add to PATH" |
| Janela do `.bat` não abre nada | Clicado dentro do VS Code | Use o Explorador de Arquivos do Windows |
| Modelo demora pra carregar na primeira vez | Download automático do YOLO/MediaPipe | Normal, só acontece uma vez (se os arquivos já não vierem do git) |

---

## Ambiente de desenvolvimento

- Python 3.14.6 (via launcher `py`)
- Bibliotecas: `opencv-python` 4.13.0, `mediapipe` 0.10.35, `ultralytics` 8.4.83, `numpy` 2.5.0, `scikit-learn` 1.9.0, `pandas` 3.0.3, `pytest` 9.1.1, `insightface` 1.0.1, `onnxruntime` 1.27.0, `paho-mqtt` 2.1.0
- Mosquitto (broker MQTT) instalado e confirmado funcionando como serviço do Windows — testado end-to-end (publicação/assinatura)

## Estrutura do projeto

```
Cupcam/
├── cupcam/                        (sistema principal)
│   ├── config.py                      ← configurações fixas (sala, câmera, modelos, janelas, limiares, MQTT, DB)
│   ├── main.py                        ← loop principal: comportamento (Fase 2) + chamada automática (Fase 3) + MQTT/persistência de engajamento (Fase 4) em paralelo
│   ├── capture/camera.py              ← classe Camera (OpenCV)
│   ├── vision/detector.py             ← classe Detector (YOLOv8 - detecta pessoas e celulares numa unica passada)
│   ├── vision/landmarks.py            ← classe ExtractorLandmarks (MediaPipe - extrai pose/mãos/rosto)
│   ├── analytics/classifier.py        ← classe Classificador (classifica comportamento por pessoa, em lote)
│   ├── analytics/celular.py           ← aplicar_deteccao_celular (celular perto do pulso reforça usando_celular)
│   ├── analytics/aggregator.py        ← classe Agregador (indicador coletivo da turma, janela deslizante)
│   ├── analytics/insights.py          ← gerar_insights_da_sessao (Fase 8 — resumos pro site exibir ao professor)
│   ├── visualizacao/painel.py         ← classe Painel (Fase 8 — janela com vídeo + barra lateral de métricas e calibração)
│   ├── persistencia/banco.py          ← schema SQLite (turmas, alunos, faces, sessões, chamada, engajamento, insights) + funções de acesso
│   ├── reconhecimento/reconhecedor.py ← classe Reconhecedor (identifica aluno por similaridade de embedding facial; roster atualizável em runtime)
│   ├── comunicacao/mqtt.py            ← classe CupcamMQTT (publica no Mosquitto local; degrada graciosamente se o broker estiver ausente)
│   ├── gestao/                        (Fase 7 — lógica pura de cadastro/gestão, sem input()/print())
│   │   ├── turmas.py                  ← cadastrar_turma()
│   │   ├── alunos.py                  ← gerar_embedding(), cadastrar_aluno(), mudar_turma(), deletar_aluno()
│   │   └── entrada.py                 ← processar_entrada() — varre a pasta entrada/ e aplica os pedidos sozinho
│   ├── audio/                         (assistente do professor — grava e transcreve, sem saber que IA existe)
│   │   ├── comando_audio.py           ← canal API ↔ captura pra ligar/desligar o microfone (padrão seguro: desligado)
│   │   ├── gravacao.py                ← GravadorDeAudio — WAV 16 kHz mono, backend injetável (teste roda sem microfone)
│   │   ├── transcricao.py             ← interface trocável `transcrever()` (padrão Parakeet, escolhido por `CUPCAM_MODELO_ASR`)
│   │   ├── parakeet_runtime.py        ← roda o Parakeet TDT 0.6B v3 (int8) via onnx-asr; agrupa os tempos por token em trechos
│   │   ├── pos_sessao.py              ← transcreve → grava no banco → apaga o WAV; falha preserva o áudio pra nova tentativa
│   │   └── transcrever_sessao.py      ← entrada do subprocess: `py -m cupcam.audio.transcrever_sessao <sessao_id> <wav>`
│   └── ia/                            (chat sobre a aula — a única parte que fala com serviço externo)
│       ├── prompt.py                  ← montar_prompt_da_aula() — função pura, testável sem rede nem chave
│       └── chat.py                    ← cliente do Gemini; chave só do ambiente, nunca de config.py
│
├── tools/                          (conveniências manuais, nunca importado por cupcam/)
│   ├── collect_data.py                ← coleta dados de treino (landmarks rotulados → CSV)
│   ├── train_model.py                 ← treina modelo scikit-learn → .pkl
│   ├── coords_pose*.csv               ← dados coletados (um arquivo por coletor)
│   ├── cadastrar_turma.py             ← wrapper fino (input/print) sobre cupcam.gestao.turmas
│   ├── cadastrar_aluno.py             ← wrapper fino (input/print) sobre cupcam.gestao.alunos
│   ├── mudar_turma.py                 ← wrapper fino (input/print) sobre cupcam.gestao.alunos
│   └── deletar_aluno.py               ← wrapper fino (input/print) sobre cupcam.gestao.alunos
│
├── tests/                          (pytest, importa de cupcam/ pra testá-lo)
│   ├── conftest.py                    ← fixtures compartilhadas (relógio falso, banco temporário isolado, log isolado)
│   └── test_*.py                      ← testes automatizados, um arquivo por módulo testado
│
├── models/                         (rastreados no git — funciona sem internet)
│   ├── yolov8n.pt                     ← modelo YOLO (pessoas e celulares)
│   ├── holistic_landmarker.task       ← modelo MediaPipe (landmarks)
│   └── body_language_pose.pkl         ← modelo treinado (atento/desatento — celular vem do YOLO)
│
├── fotos_teste/                    ← fotos reais de teste para cadastro facial — gitignorado, nunca commitado
├── entrada/                        ← fila de cadastro/gestão automático (Fase 7) — gerada sozinha em runtime, gitignorada
├── cupcam.db                       ← banco SQLite gerado em tempo de execução — gitignorado, nunca commitado
├── cupcam.log                      ← log persistente com rotação (Fase 6) — gitignorado, nunca commitado
├── reinicios_automaticos.log       ← log do loop de reinício automático (Fase 6/7) — gitignorado, nunca commitado
├── iniciar.bat                     ← roda o sistema com duplo clique (fora do VS Code)
├── iniciar_automatico.bat          ← roda em loop, reiniciando sozinho — pensado pro Agendador de Tarefas
├── GUIA_COLABORADORES.md           ← visita guiada mais explicada, pra quem vê o projeto pela primeira vez
└── .gitignore
```

`cupcam/`, `tools/`, `tests/`, `models/`, `fotos_teste/`, `entrada/`, `cupcam.db`, `cupcam.log`, `iniciar.bat` e `.gitignore` são todos **irmãos**, direto dentro de `Cupcam/` — nenhum deles fica dentro de `tools/`. Só o que está atrás de `├──`/`└──` na mesma coluna é filho direto da pasta logo acima com `│` alinhado.

## Arquivos que não vêm do git (gerados sozinhos na sua máquina)

Quando um colega clona o repositório, alguns arquivos e pastas **não vêm junto** — de propósito, listados no `.gitignore`. Isso é esperado, não é bug nem arquivo faltando:

| Ignorado (`.gitignore`) | O que é | O que fazer na sua máquina |
|---|---|---|
| `cupcam.db` | Banco SQLite (turmas, alunos, sessões, chamada, engajamento) | Nada — é criado **vazio** na primeira vez que você rodar `py -m cupcam.main` ou qualquer `tools/cadastrar_*`. Cada máquina tem seu próprio banco local, sem dado nenhum de fábrica. Se quiser os mesmos dados de teste que um colega já tem, peça pra ele copiar o arquivo `cupcam.db` manualmente pra você (fora do git — nunca é commitado) |
| `cupcam.log*` | Log persistente com rotação (Fase 6) | Nada — criado sozinho na primeira execução de `cupcam.main` |
| `reinicios_automaticos.log` | Log do loop de reinício automático (Fase 6/7) | Nada — só existe se você usar `iniciar_automatico.bat` em vez do `iniciar.bat` normal |
| `entrada/` | Fila de cadastro/gestão automático, com suas 6 subpastas (Fase 7) | Nada — a pasta inteira é criada sozinha na primeira verificação de `cupcam.main` (a cada 10s) |
| `fotos_teste/*` (exceto `.gitkeep`) | Fotos reais usadas pra testar cadastro facial | Coloque suas próprias fotos aqui se for testar `tools/cadastrar_aluno.py` ou a automação de aluno via `entrada/cadastrar_aluno/` — nunca serão commitadas (regra de privacidade do projeto) |
| `audio/` | WAV da aula em andamento; apagado assim que a transcrição sai (hoje, com a retenção temporária, depois de 5 dias) | Nada — criada sozinha quando o professor liga o microfone. Áudio bruto **nunca** vai pro repositório |
| `comando_audio.json` | Canal API → captura pra ligar/desligar o microfone | Nada — criado e apagado sozinho; cada "Ligar" da câmera começa sem ele |
| `.env` | Segredos locais (`GEMINI_API_KEY`) | Copie o `.env.example` pra `.env` e preencha, **só se** for usar o chat. Nunca é commitado |
| `__pycache__/`, `*.pyc`, `.pytest_cache/` | Cache do Python/pytest | Nada — sempre regenerado sozinho, pode ignorar completamente |
| `Thumbs.db`, `desktop.ini` | Arquivos de sistema do Windows Explorer | Nada — irrelevantes pro projeto |
| `.claude/settings.local.json`, `.claude/skills/`, `skills-lock.json` | Configuração pessoal de quem usa o Claude Code (assistente de IA usado no desenvolvimento deste projeto) | Nada — não é parte do CUPCAM; ignore completamente se você não usar Claude Code |

**O que isso significa na prática, rodando pela primeira vez:** siga "Como rodar o projeto do zero" acima normalmente — o banco começa vazio, então depois de instalar tudo você vai precisar cadastrar pelo menos uma turma e um aluno (manual via `tools/`, ou automático largando um arquivo em `entrada/`) antes de testar a chamada automática. Isso é diferente de `models/` (YOLO, MediaPipe, modelo treinado) e `tools/coords_pose*.csv` (dados de treino) — esses **são** rastreados pelo git de propósito, pra funcionar sem internet numa apresentação, sem precisar rodar nada primeiro.

## Problemas reais encontrados e corrigidos durante a Fase 1

1. **MediaPipe 0.10+ removeu `mp.solutions`** — migramos para a nova Tasks API (`HolisticLandmarker`), que baixa seu modelo `.task` automaticamente.
2. **Bug do `HolisticLandmarker` com recortes de tamanhos diferentes** — corrigido redimensionando todo recorte para 256×256 antes de processar.
3. **`yolov8n.pt` baixava solto na raiz do projeto** — corrigido apontando para `models/yolov8n.pt` via `config.py`.
4. **Falsos positivos do YOLO** — corrigido com filtro de confiança mínima (`conf=0.5`).
5. **`Camera` não verificava se a webcam realmente abriu** (encontrado numa revisão de código em 03/07/2026): `cv2.VideoCapture()` não lança exceção quando falha — com índice errado, câmera ocupada por outro programa, etc., o sistema rodava e encerrava silenciosamente sem processar nenhum frame, sem nenhuma mensagem de erro. Corrigido levantando `RuntimeError` claro se `isOpened()` for `False`.

## Dataset e modelo treinado

Duas sessões de coleta, uma por pessoa (`coords_pose_igor.csv` e `coords_pose_guilherme_sala.csv`). Depois de descartar `usando_celular`, sobram:

| Classe | Exemplos |
|---|---|
| desatento | 4321 |
| atento | 2494 |
| **Total** | **6815** |

**Acurácia: 83,3%** em validação por pessoa (`RandomForestClassifier`, `min_samples_leaf=5`, features relativas ao ombro). Esse é o número que importa — é o que o modelo acerta num aluno que **nunca entrou no treino**.

### Por que o número que o script imprimia antes mentia (revisto em 19/08/2026)

O `train_model.py` usava `train_test_split` aleatório e imprimia **96,75%**. Esse número era ficção: a coleta grava a **15 FPS**, então frames vizinhos são quase idênticos e caíam dos dois lados da divisão — o modelo era testado em cópias do que já tinha visto. Medido de verdade (treina numa pessoa, testa na outra), o mesmo modelo acertava **51%** — praticamente moeda ao ar.

Três mudanças foram medidas e aplicadas:

| Mudança | Acerto em pessoa nova |
|---|---|
| O que rodava antes (coordenadas brutas, 3 classes) | 54,8% |
| `class_weight='balanced'` | 54,8% (**não serviu de nada**) |
| Features relativas ao ombro, 3 classes | 67,8% |
| Relativas ao ombro + descartar `usando_celular` | **83,3%** |

1. **Features relativas ao ombro** (`cupcam/analytics/features_pose.py`): a origem vai pro centro dos ombros e tudo é dividido pela largura dos ombros, removendo *onde* a pessoa está no recorte e *quão perto* da câmera ela está. Sobra só a postura — que é a única coisa que deveria decidir a classe.
2. **`usando_celular` saiu do classificador de pose.** Pro esqueleto, `desatento` e `usando_celular` são a **mesma postura** (a posição do nariz difere em 0,003). Manter as duas só confundia o modelo. Quem decide celular agora é exclusivamente o YOLO, em `celular.py`. Vale notar: **descartar** essas linhas rende +10,7pp sobre **remapeá-las** pra `desatento` — remapear ensinaria o modelo que a postura de celular é desatenção, reintroduzindo a confusão.
3. **`LIMIAR_CONFIANCA_CLASSIFICADOR` subiu de 0.5 pra 0.60.** Com 2 classes a maior probabilidade é sempre ≥ 0,5, então o limiar antigo nunca barrava nada e o `indeterminado` por baixa confiança tinha virado letra morta. A 0.60 o acerto sobe de 84,2% pra 86,2%, com 10,5% dos frames virando `indeterminado`.

### 80% dos frames coletados eram redundância (medido em 19/08/2026)

A câmera roda a ~15 FPS, então frames vizinhos são quase idênticos. Subamostrando o dataset existente — treinando com 1 frame a cada N e testando sempre no conjunto completo:

| Coleta | Acerto em pessoa nova | Linhas |
|---|---|---|
| Todos os frames | 84,2% | 6.815 |
| 1 a cada 3 | 84,0% | 2.272 |
| 1 a cada 5 | **84,4%** | 1.364 |
| 1 a cada 10 | 81,9% | 682 |

Um quinto das linhas dá o mesmo resultado. Por isso o `collect_data.py` grava **1 frame a cada 3** (`GRAVAR_1_FRAME_A_CADA`) — margem sobre o 5 medido, e ainda corta dois terços do volume. Importa mais agora que a coleta é multi-pessoa: com 10 pessoas a 15 FPS seriam 45 mil linhas em 5 minutos, quase todas repetidas.

**A limitação que continua de pé:** só há **duas pessoas** no dataset, e as duas direções da validação são bem desiguais (90,1% numa, 76,5% na outra) — o modelo ainda aprende o desbalanceamento de cada sessão de coleta, não só a postura. Nenhum ajuste de feature resolve isso; só coletar com mais gente.

## Limitações conhecidas

- **Ambiguidade entre `atento` e `usando_celular`** (resolvida e validada ao vivo): como a classificação por pose usa só o esqueleto do corpo, posturas com a mão perto do rosto podiam ser confundidas entre "atento pensando" e "usando celular". Corrigido com `cupcam/analytics/celular.py`: o mesmo `yolov8n.pt` já detecta a classe COCO `cell phone` (sem treinar nada novo); só conta como uso se o celular aparecer perto do **pulso** (landmark do MediaPipe) — celular na mesa não é suficiente. Exige confiança mínima maior (`0.65`) que a detecção de pessoa (`0.5`), já que um falso positivo aqui força o rótulo.
- **Generalização entre pessoas** (medida em 19/08/2026, ainda aberta): com só duas pessoas no dataset, o acerto em alguém novo é de **83,3%**, mas oscila entre 90,1% e 76,5% dependendo de em quem se treina — o modelo ainda absorve o desbalanceamento de cada sessão de coleta. Mitigações já aplicadas: features relativas ao ombro, remoção da classe `usando_celular`, regularização (`min_samples_leaf=5`) e remoção dos landmarks de perna/pé (25-32), que nunca aparecem na webcam de um notebook. **Mitigação pendente: coletar com 8–10 pessoas em sessões variadas** — é o único caminho que resolve. A ferramenta já está pronta pra isso: desde 19/08/2026 o `collect_data.py` grava todas as pessoas do frame (antes só a primeira caixa que o YOLO devolvia), então dá pra coletar com a sala cheia de uma vez.
- ~~**Limiar de similaridade facial não calibrado** (`LIMIAR_SIMILARIDADE_ROSTO = 0.5` em `config.py`)~~ (resolvida em 11/07/2026): calibrado com o `MODO_CALIBRACAO` da Fase 8 e pessoas reais — desconhecido ~0.40, cadastrados 0.63–0.85; ajustado pra **0.55**. Vale recalibrar quando a câmera definitiva (C920S) chegar, já que distância/qualidade de imagem mudam as similaridades.
- ~~**Modelo `.pkl` treinado com scikit-learn 1.9.0, ambiente rodando 1.8.0**~~ (resolvida em 10/07/2026): o pytest emitia `InconsistentVersionWarning` ao carregar `models/body_language_pose.pkl`. Resolvido atualizando o scikit-learn do ambiente pra 1.9.0 (mesma versão do treino) — suíte passa sem nenhum aviso.

## Fase 3 — Chamada automática

Reconhecimento facial via `insightface` (modelo `buffalo_l`, baixado automaticamente no primeiro uso — ~280MB, fica em cache local), com persistência em SQLite (`cupcam/persistencia/banco.py`).

**Fluxo:**
1. Turma e aluno são cadastrados via `tools/cadastrar_turma.py`/`tools/cadastrar_aluno.py` (manual) **ou** largando um arquivo na pasta `entrada/` (automático, Fase 7 — ver seção própria mais abaixo). Cadastro de aluno gera um embedding numérico (512 posições) via `insightface` a partir de uma foto com um único rosto — **a foto nunca é copiada nem salva** pelo projeto, só o embedding.
2. `cupcam/main.py` cruza a sala configurada (`SALA_ID`) com o horário atual pra achar a turma ativa automaticamente. Se encontrar, cada pessoa detectada pela câmera tem o rosto comparado (similaridade de cosseno) contra os embeddings cadastrados daquela turma; acima do limiar, marca presença no SQLite.
3. O roster de rostos cadastrados é recarregado do banco a cada ciclo de reconhecimento (Fase 6) — aluno cadastrado ou movido pra turma **depois** da sessão já ter começado é reconhecido no mesmo dia, sem precisar reiniciar o `cupcam.main`.
4. Quem nunca é reconhecido durante a aula fica explicitamente `presente=0` (faltou) — não é só a ausência de um registro.

**Separação de privacidade mantida:** a mesma detecção de pessoa (YOLO) alimenta tanto o reconhecimento de comportamento (Fase 2, anônimo) quanto o reconhecimento facial (Fase 3, identificado), mas os dois nunca se cruzam — um vira estatística coletiva no `Agregador`, o outro vira presença nominal na tabela `chamada`. Nenhum rótulo de comportamento é gravado vinculado a um RA.

**Validado ao vivo (03/07/2026):** aluno cadastrado reconhecido durante uma sessão real com a câmera do notebook, marcado `presente=1`/`detectado_automaticamente=1` no SQLite. **Calibração do limiar concluída (11/07/2026):** com o `MODO_CALIBRACAO` da Fase 8, medimos similaridades reais — pessoa não cadastrada ~0.40 (corretamente rejeitada, nenhum RA marcado), segundo aluno por foto 0.85 (reconhecido e marcado presente), primeiro aluno ao vivo 0.63–0.67. `LIMIAR_SIMILARIDADE_ROSTO` ajustado pra 0.55.

**Bug encontrado numa revisão de código e corrigido (03/07/2026):** `iniciar_sessao()`/`encerrar_sessao()` gravavam `sessoes.iniciada_em`/`encerrada_em` em UTC (`datetime('now')` sem `'localtime'`), ~3h à frente do horário real e às vezes com data de calendário diferente — confirmado com dado real de uma sessão de teste. Corrigido; sessões gravadas antes da correção mantêm o timestamp antigo (não corrigidas retroativamente).

## Fase 4 — Tempo real (MQTT) e persistência de engajamento

**MQTT (`cupcam/comunicacao/mqtt.py`):** publica em tópicos `cupcam/{SALA_ID}/{tipo}` via Mosquitto local, usando `paho-mqtt` (API de callbacks v2). O SQLite é sempre a fonte de verdade — o MQTT é só o canal de tempo real pro site; se o broker estiver ausente, `conectar()` devolve `False` e `publicar()` vira um no-op silencioso, sem travar o sistema.

**Tópicos publicados:**
- `status` — `{"status": "online"/"offline"}`, retido (`retain=True`); `"offline"` é um Last Will (LWT) disparado automaticamente pelo broker se a conexão cair de forma inesperada.
- `engajamento` — a cada leitura pronta do `Agregador` (mesmo ritmo do terminal, ~5s): médias e percentuais coletivos, também gravados na tabela `engajamento` do SQLite.
- `eventos` — transições pontuais, não estado por frame: publica `celular_detectado` só quando um celular *aparece* na cena (e `celular_removido` quando some), nunca a cada frame que ele continua visível — sem isso, um celular parado na mesa publicaria a ~15Hz. Nunca vinculado a uma pessoa.
- `sessao` — início/fim de cada sessão de chamada (quando há turma agendada).
- `chamada` — a cada ciclo de reconhecimento: `total_detectados`/`total_esperado` (contagem agregada) — **nunca o RA individual**, que fica só no SQLite (consumido pelo site, com controle de acesso; o MQTT local não tem).

**Persistência de engajamento:** a tabela `engajamento` (sala, timestamp, média de pessoas por frame, percentuais em JSON) é independente de `turmas`/`sessoes` — engajamento é anônimo por princípio do projeto, então continua sendo gravado mesmo sem turma agendada pra sala/horário atual (isso só desativa a chamada automática, nunca o engajamento).

**Bugs encontrados numa revisão de código e corrigidos (03/07/2026):**
- `registrar_engajamento()` tinha o mesmo problema de UTC descrito na Fase 3 — corrigido junto.
- O tópico `eventos` publicava a cada frame com celular visível (até 15x/segundo), inundando o broker/site num uso prolongado de celular — corrigido pra publicar só na transição (apareceu/sumiu), como descrito acima.

**Validado ao vivo (03/07/2026):** conexão, publicação e LWT testados contra o Mosquitto real; persistência testada num banco SQLite descartável; depois confirmado no fluxo completo com a câmera real (mesma sessão em que a Fase 3 foi validada) — dezenas de leituras de `engajamento` gravadas com percentuais reais.

## Fase 5 — Debug e documentação

**Visualização de debug** (`cupcam/main.py`, controlada por `MOSTRAR_DEBUG` em `config.py`, desligada por padrão): desenha sobre o frame da câmera, sem salvar nada em disco —
- caixa colorida por pessoa detectada (verde=atento, laranja=desatento, vermelho=usando_celular, cinza=indeterminado) com o rótulo escrito acima;
- caixa magenta em cada celular detectado;
- `RA {aluno}` abaixo da caixa de quem foi reconhecido **no frame em que o ciclo de reconhecimento rodou** (sem rastreamento de pessoa entre frames, não dá pra "arrastar" a identidade pros frames seguintes sem inventar dado);
- o último resumo textual da turma (mesmo texto do terminal) no canto superior.

Tecla `q` (com a janela em foco) ou `Ctrl+C` (no terminal) encerram o sistema do mesmo jeito.

**Supressão de avisos de terceiros:** o log nativo do MediaPipe (`W0000 ... NORM_RECT`, `inference_feedback_manager`) e o `FutureWarning` do `insightface` (API do scikit-image deprecada) poluíam o terminal a cada frame — nenhum indicava erro real. Resolvido em `cupcam/vision/landmarks.py` (redirecionamento do file descriptor de stderr — as variáveis de ambiente usuais `GLOG_minloglevel`/`TF_CPP_MIN_LOG_LEVEL` não funcionam nesse build de MediaPipe pro Windows) e `cupcam/reconhecimento/reconhecedor.py` (`warnings.filterwarnings`).

**Testado:** 67 testes automatizados passando (overlays de debug testados com `cv2` mockado, sem depender de janela/display real).

## Fase 6 — Robustez e confiabilidade operacional

Quatro frentes definidas depois de uma avaliação honesta do que faltava pro projeto rodar sem supervisão humana — todas concluídas (itens 1-3 em 06/07/2026, item 4 em 11/07/2026):

**1. Resiliência a falha por frame:** todo o processamento de um frame em `cupcam/main.py` (detecção, landmarks, classificação, celular, agregador, reconhecimento facial, persistência, MQTT, debug) está dentro de um `try/except Exception`. Um erro não previsto processando um frame fica isolado nesse frame — grava o erro (com stack trace completo no `cupcam.log`) e segue pro próximo, em vez de derrubar a sessão inteira e parar de gravar chamada/engajamento pro resto da aula. Deliberadamente fora do `try`: a leitura do frame em si (`camera.ler_frame()`) — câmera desconectada continua sendo uma condição real de fim de sessão, não um erro pontual. `Ctrl+C` continua funcionando igual.

**2. Roster de reconhecimento facial atualizado durante a sessão:** `Reconhecedor.atualizar_roster()` (novo) recarrega os embeddings da turma a partir do banco a cada ciclo de reconhecimento — antes, o roster só era carregado uma vez, na criação, e um aluno cadastrado/movido de turma no meio da aula só seria reconhecido na próxima execução do `cupcam.main`. **Bug real corrigido no caminho:** `marcar_presenca()` fazia só um `UPDATE`, assumindo que a linha da `chamada` já existia (criada no início da sessão) — um aluno que entra na turma depois da sessão já ter começado não tinha essa linha, e a presença era descartada em silêncio. Agora cria a linha se ela ainda não existir.

**3. Log persistente:** `cupcam.log` (raiz do projeto, gitignorado) grava tudo que antes só ia pro terminal — via módulo `logging` nativo do Python, com `RotatingFileHandler` (5MB por arquivo, 3 backups) além do `StreamHandler` de sempre no terminal. Erros por frame (item 1) gravam o stack trace completo, dando o "rastro investigável depois do fato" que faltava. O `[debug celular]` (antes impresso a cada frame com celular visível) virou nível `DEBUG` e passou a ficar de fora por padrão — reduz ruído, já que um celular parado na mesa gerava até 15 linhas/segundo.

**4. Calibração do limiar de similaridade facial:** concluída em 11/07/2026 com pessoas reais e o modo calibração da Fase 8 — números e limiar final (0.55) na seção "Fase 3" acima. Bônus da validação ao vivo: a resiliência do item 1 foi comprovada em condição real quando duas instâncias do `cupcam.main` rodaram ao mesmo tempo por engano e disputaram a câmera — a que perdeu detectou a falha de leitura e encerrou a própria sessão de forma limpa, sem corromper nada.

**Testado:** 27 testes novos cobrindo os itens 1-3 (73 testes no total nesta fase, chegando a 100 depois da Fase 7).

## Fase 7 — Automação de ponta a ponta

Objetivo original: a escola/professor nunca precisa rodar script nenhum no dia a dia. Como o site que consome o SQLite é outro repositório/time (não construído aqui), ficava em aberto como ele cadastraria turma/aluno sem alguém rodar os scripts de `tools/`. Decisão tomada com o usuário (06/07/2026): implementar **agora** a automação que não depende de nenhum servidor/API novo (opção 1); uma API formal de integração com o site (opção 2) fica para quando o projeto avançar mais.

**Refactor de base:** a lógica de cadastro/gestão saiu de dentro de `tools/*.py` (que misturava `input()`/`print()` com regra de negócio) e virou pura em `cupcam/gestao/turmas.py` e `cupcam/gestao/alunos.py` — devolve resultado estruturado ou levanta `ValueError` (ou `HistoricoExistente`, para deletar aluno com histórico), em vez de imprimir e devolver `None`/`False`. Os 4 scripts em `tools/` viraram wrappers finos sobre essas funções — o comportamento interativo continua idêntico pra quem usa manualmente.

**Pasta `entrada/` (raiz, gitignorada, criada sozinha em runtime):** uma subpasta por operação — `cadastrar_turma/`, `cadastrar_aluno/`, `mudar_turma/`, `deletar_aluno/`. `cupcam/gestao/entrada.py:processar_entrada()` varre essas pastas a cada `INTERVALO_VERIFICACAO_ENTRADA_SEGUNDOS` (10s, chamado de dentro do loop de `cupcam/main.py`, protegido pelo mesmo `try/except` da Fase 6). Sucesso move o arquivo pra `entrada/processados/` (auditoria); erro move pra `entrada/erros/` com um `.txt` do lado explicando o motivo.

Formato de cada operação (arquivo `.json`; cadastro de aluno precisa de um par `.json` + foto com o mesmo nome):

| Pasta | Conteúdo |
|---|---|
| `entrada/cadastrar_turma/` | `{"nome": "...", "sala_id": "..."}` — dia e horário **não** ficam mais na turma (viraram aulas). Arquivo antigo que ainda traga `dia_semana`/`hora_inicio`/`hora_fim` continua funcionando: os campos extras são ignorados |
| `entrada/cadastrar_aluno/` | `{"ra": "...", "nome": "...", "turma": "..."}` (+ arquivo de foto com o mesmo nome base) |
| `entrada/mudar_turma/` | `{"ra": "...", "turma_nova": "..."}` |
| `entrada/deletar_aluno/` | `{"ra": "...", "confirmar_historico": true}` (o campo de confirmação só é obrigatório se o aluno já tiver presença registrada) |

**Privacidade mantida:** a foto de cadastro de aluno é sempre deletada depois de gerar o embedding — com sucesso ou erro, nunca é arquivada em `processados/`.

**Testado:** 30 testes novos (`tests/test_gestao_turmas.py`, `tests/test_gestao_alunos.py`, `tests/test_entrada.py`, + 1 de integração em `test_main.py`), cobrindo sucesso/erro de cada operação e a exclusão da foto nos dois casos. **103 testes automatizados no total.** Validado também ao vivo (06/07/2026): cadastro de turma via `entrada/` processado corretamente por uma sessão real do `cupcam.main`, com o arquivo movido pra `processados/` e a gravação confirmada no `cupcam.log`.

**Bugs encontrados numa revisão de código e corrigidos (06/07/2026):** a Fase 6 foi revisada junto e não apresentou problema; a Fase 7 (recém-implementada) tinha três:
1. **Arquivo malformado travava a automação inteira em silêncio** — um `.json` sintaticamente válido mas com estrutura errada (ex.: uma lista `[...]` em vez de um objeto `{...}`) levantava uma exceção (`TypeError`, ao indexar a lista com string) que não estava no `except (ValueError, KeyError, json.JSONDecodeError)` original. Isso fazia o arquivo problemático nunca ser movido pra `entrada/erros/` — ficava preso pra sempre, tentado (e falhando) a cada ciclo de 10s — **e abortava o processamento das outras 3 pastas de operação no mesmo ciclo e em todos os seguintes**, já que `processar_entrada()` chamava as 4 funções em sequência sem isolar a falha de uma da outra. Um único arquivo colocado por engano desligava silenciosamente toda a automação. Corrigido: cada arquivo agora é protegido por um `except Exception` genérico (mesmo princípio da resiliência por frame da Fase 6), sempre indo pra `entrada/erros/` em vez de travar tudo.
2. **`confirmar_historico` aceitava qualquer valor "truthy" como confirmação** — o código fazia `bool(dados.get("confirmar_historico", False))`. Em Python, `bool("false")` é `True` (qualquer string não vazia é truthy) — então escrever `"confirmar_historico": "false"` (string, erro de digitação fácil de cometer) apagava o histórico de presença **mesmo com a intenção clara de não confirmar**, contrariando a própria trava de segurança do sistema. Corrigido: só aceita o booleano `true`/`false` de verdade do JSON; qualquer outro valor rejeita o pedido (vai pra `entrada/erros/`) em vez de assumir uma confirmação que ninguém deu.
3. **Nomes de arquivo colidiam entre pastas de operação diferentes** — dois arquivos com o mesmo nome em pastas diferentes (ex.: `pedido.json` em `cadastrar_turma/` e em `mudar_turma/`) se sobrescreviam silenciosamente em `entrada/processados/`/`entrada/erros/`, perdendo rastro de auditoria (não é perda de dado no banco, só do arquivo de histórico). Corrigido: o nome de destino agora é prefixado com a pasta de origem (ex.: `cadastrar_turma__pedido.json`).

## Fase 8 — Painel visual e insights

Duas frentes, ambas implementadas e testadas em 10/07/2026 (decisão de escopo: **não** construir dashboard web aqui — quem mostra as coisas pro professor é o site, de outro repositório/time; o CUPCAM entrega o dado pronto no SQLite).

### Painel visual (`cupcam/visualizacao/painel.py`)

Upgrade da antiga janela de debug: uma janela única com o vídeo (esquerda, com todas as demarcações) e uma barra lateral de métricas (direita). Detalhes na seção "Painel visual (opcional)" do passo a passo, mais acima. O desenho saiu do `main.py` e virou a classe `Painel`, testável isoladamente (`tests/test_painel.py`, com `cv2` mockado). Junto veio a **medição de FPS real** (média móvel exponencial da duração de cada iteração do loop), exibida no painel e gravada em nível DEBUG no `cupcam.log` a cada leitura do agregador — é o instrumento pra avaliar o desempenho com 4+ pessoas no hardware atual.

O **modo calibração** (`MODO_CALIBRACAO` em `config.py`) existe pra fechar a pendência da Fase 6 item 4: com ele ligado, o painel mostra a similaridade de todo rosto comparado (mesmo abaixo do limiar), então dá pra ver na tela os números reais de um aluno cadastrado vs. uma pessoa estranha e escolher o `LIMIAR_SIMILARIDADE_ROSTO` com base em dado, não chute. Pra isso o `Reconhecedor` ganhou `reconhecer_lote_detalhado()` (RA + similaridade + candidato); o `reconhecer_lote()` antigo virou um atalho dele — nada mudou pra quem já usava. Cumpriu o propósito em 11/07/2026 (limiar calibrado pra 0.55) e está desligado desde então.

### Validado ao vivo (11/07/2026) — e a correção do FPS

Sessões reais com câmera do notebook: chamada automática com os dois alunos cadastrados (`presente=1` pros dois), engajamento gravado a cada segundo, insights gerados no encerramento, painel e modo calibração funcionando.

A primeira rodada do teste revelou um **problema sério de desempenho: FPS ~1** (travamento visível). Profiling etapa a etapa mostrou que o pipeline de visão estava saudável (~150ms/frame: YOLO ~78ms + MediaPipe ~49ms + classificador ~22ms) — o culpado era o ciclo de reconhecimento facial, que levava **2.1 segundos** a cada execução (a cada 5s). Causa raiz em `cupcam/reconhecimento/reconhecedor.py`: `FaceAnalysis()` sem filtro carrega os **5 modelos** do pacote `buffalo_l` e roda todos em cada rosto, mas o CUPCAM só usa dois (detecção + embedding de reconhecimento) — landmarks 3D, landmarks 2D e gênero/idade eram computados e jogados fora, custando ~1.2s por rosto na CPU. Correção: `allowed_modules=["detection", "recognition"]` + `det_size=(320, 320)` (a detecção recebe o recorte da pessoa, onde o rosto é proporcionalmente grande — não precisa da resolução cheia). Resultado medido: ciclo de reconhecimento de 2100ms pra ~300–500ms, **similaridade idêntica** (0.667 → 0.673 no mesmo rosto), FPS geral de 1 pra **8–10**. Atenção pro futuro: com a C920S e alunos longe da câmera, o recorte fica pequeno e o `det_size` reduzido pode perder rostos — reavaliar (comentário no código marca a decisão).

### Insights no SQLite (`cupcam/analytics/insights.py` + tabela `insights`)

Ao encerrar cada sessão, o `cupcam.main` chama `gerar_insights_da_sessao()` (protegido por try/except próprio — falha aqui nunca impede o encerramento limpo). Cada insight vira uma linha na tabela `insights` (`sala_id`, `sessao_id`, `tipo`, `payload_json`, `gerado_em`) — o site só faz `SELECT` e desenha. Tipos gerados:

| `tipo` | O que traz | Individual? |
|---|---|---|
| `resumo_sessao` | Percentuais médios por classe, desatenção média, pico de desatenção (com o minuto da aula), média de pessoas | Não — coletivo |
| `queda_atencao` | Janelas onde a desatenção coletiva ficou ≥ 50% por ≥ 30 leituras seguidas (~30s) — lista vazia = aula sem queda relevante | Não — coletivo |
| `recomendacao` | Sugestões em texto pro professor (pausa/dinâmica no minuto da queda, variar formato se desatenção média alta, ou "engajamento estável") — regras transparentes, sem caixa-preta | Não — coletivo |
| `presenca_padrao` | Por aluno da turma: frequência %, presenças, faltas por dia da semana (ex.: faltas concentradas às terças) | Sim — **só presença** (dado permitido, vem da `chamada`) |
| `comparativo_sessoes` | Desatenção média desta aula vs. média das aulas anteriores da turma (`melhorou`/`piorou`/`estavel`/`primeira_sessao`) | Não — coletivo |

Os limiares (50%, 30 leituras, 40% de média, margem de 5% da tendência) são constantes nomeadas no topo de `insights.py`, pensadas pra ajustar depois de ver dados reais de sala.

**Privacidade (verificada por teste):** nenhum insight coletivo carrega RA — há um teste dedicado que varre os payloads gerados e garante isso. O RA aparece exclusivamente em `presenca_padrao`, e sessão sem leitura de engajamento gera só o insight de presença (não inventamos comportamento a partir do vazio).

### Bugs pré-existentes encontrados e corrigidos no caminho (10-11/07/2026)

`buscar_turma_atual` compara horários como texto (`"09:00" < "10:30"`), o que escondia dois bugs de cadastro:
1. **Turma cruzando a meia-noite** nunca seria encontrada — e o teste dela falhava se a suíte rodasse perto da meia-noite (foi exatamente assim que apareceu). Corrigido: `cadastrar_turma` valida formato `HH:MM` e exige `hora_fim > hora_inicio` (turma não pode cruzar a meia-noite — restrição documentada, coerente com o contexto escolar), e o teste passou a fixar a janela dentro do próprio dia.
2. **Horário sem zero à esquerda** (`9:00` em vez de `09:00`) também tornava a turma invisível — `"9:00" <= "09:05"` é falso na comparação textual. Visto num banco real de teste (turma cadastrada com `9:00` nunca ativava a chamada). Corrigido: `cadastrar_turma` agora **normaliza** o horário (`9:00` vira `09:00`) antes de gravar.

### Como testar com 4 alunos (roteiro)

O pipeline sempre foi N-pessoas (YOLO detecta todas, classifica em lote, agrega); a Fase 8 adicionou testes automatizados disso (4 poses reais pelo modelo `.pkl` em `tests/test_integration.py`, e o loop completo com 4 alunos — 3 reconhecidos, 1 sem rosto — em `tests/test_main.py`). Pra validar ao vivo:

1. Ligue `MOSTRAR_DEBUG = True` e rode `py -m cupcam.main` com 4 pessoas enquadradas (ou, sozinho, fotos de corpo inteiro na tela de outro dispositivo/impressas apontadas pra câmera — o YOLO detecta pessoa em foto).
2. Confira no painel: 4 caixas coloridas, "Pessoas agora: 4", barras de percentuais reagindo.
3. Olhe o **FPS** no painel: é o número que diz se o Acer 2013 aguenta 4 pessoas (o MediaPipe roda uma vez por pessoa por frame — o custo cresce linear). Abaixo de ~5 FPS, considere reduzir `FPS_ALVO` em `config.py` (o indicador coletivo continua correto — a janela de 5s só amostra menos frames).
4. Com turma agendada pra sala/horário e alunos cadastrados, confira `Presentes: N/M` subindo conforme cada um é reconhecido.

## Integração com o site (páginas do Figma recebidas em 06/07/2026)

O usuário recebeu 4 páginas do Figma (feitas com auxílio de IA, já com fluxo funcional): página individual do aluno, administração de turmas, seleção de turma, e a tela logo após adicionar um aluno. Análise de onde cada uma se encaixa no que o CUPCAM já provê:

**Já coberto, sem precisar mudar nada no CUPCAM:**
- Cadastrar turma, adicionar aluno (com foto), mudar turma pelo dropdown, deletar aluno — mapeiam exatamente nos 4 fluxos que a Fase 7 já construiu (`cupcam/gestao/` + pasta `entrada/`).
- Frequência no período, faltas, histórico de presença (presente/ausente por aula) — vem de `chamada` + `sessoes`, já disponível.
- "Padrão identificado" (ex.: faltas concentradas às terças) — dá pra calcular só com dado de presença.

**Esclarecido com o usuário (06/07/2026) — "engajamento" na tela do aluno não é o que parecia:** a tela individual do aluno mostra "engajamento médio", uma % por aula, e uma comparação com a média da turma. À primeira vista isso pareceria contrariar o princípio de que engajamento/comportamento é sempre coletivo e anônimo (nunca vinculado a um RA). Confirmado com o usuário: é um erro de nome na tela — essa métrica deve ser calculada **a partir de presença/frequência** (dado legitimamente individual, já em `chamada`), não a partir da classificação de comportamento por pessoa (`atento`/`desatento`/`usando_celular`), que continua **exclusivamente coletiva** e nunca é gravada vinculada a um aluno. Ver `CLAUDE.md` (seção Privacidade) pra regra atualizada.

**Em aberto — depende do outro time (site):** ainda não está definido como o site vai escrever cadastro/gestão no `cupcam.db` (cadastrar turma, adicionar aluno, mudar turma, deletar aluno). Provavelmente vai ser **acesso direto ao SQLite** (não via `entrada/`), mas isso ainda não foi confirmado com o outro time. Se for direto: o site precisa reimplementar sozinho as validações que o `cupcam/gestao/` já garante — em especial, **nunca deletar um aluno com histórico de presença sem confirmação explícita** (hoje isso é `HistoricoExistente` em `cupcam/gestao/alunos.py`, que só se aplica passando pelas funções do CUPCAM ou pela pasta `entrada/`; acesso direto ao banco não tem essa trava automaticamente).

**Outras dúvidas menores, ainda sem resposta:** as telas de administração mostram uma foto por aluno na tabela e um campo de período (Manhã/Tarde/Noite) por turma — o CUPCAM nunca guarda foto (só o embedding, que não permite reconstruir a foto) nem tem uma coluna de período em `turmas` (só `dia_semana`/`hora_inicio`/`hora_fim`). Se essas duas coisas forem reais (não só placeholder do mockup), precisam de armazenamento/campo à parte, do lado do site.

### Como o site lê os dados (contrato de leitura)

O CUPCAM **enche** o `cupcam.db`; quem **mostra** os dados pro professor é o site (outro repositório). O site nunca escreve nesse banco pela via de leitura — só faz `SELECT`. O `journal_mode=WAL` (ligado em `cupcam/persistencia/banco.py`) permite o site ler enquanto o CUPCAM grava, sem travar um ao outro.

Há dois caminhos pra ler, e o site escolhe conforme a linguagem em que for feito:

**Caminho 1 — camada de leitura em Python (recomendado se o site rodar Python).** O módulo `cupcam/persistencia/consultas.py` tem funções de leitura pura que já devolvem `dict`/`list` prontos pra virar JSON — sem escrever SQL nem conhecer o schema por dentro:

```python
from cupcam.persistencia import consultas

turmas = consultas.listar_turmas()                       # [{id, nome, sala_id, dia_semana, hora_inicio, hora_fim}, ...]
alunos = consultas.listar_alunos_da_turma(turma_id)      # [{ra, nome}, ...]
sessoes = consultas.listar_sessoes_da_turma(turma_id)    # [{id, iniciada_em, encerrada_em}, ...] — mais recente primeiro; encerrada_em=None = aula em curso
chamada = consultas.buscar_chamada_da_sessao(sessao_id)  # [{ra, nome, presente, detectado_automaticamente, confirmado_professor}, ...]
insights = consultas.buscar_insights_da_sessao(sessao_id)  # {tipo: payload, ...} — payload já desserializado
ultima = consultas.buscar_ultimo_insight(sala_id, "presenca_padrao")  # payload do insight mais recente, ou None
```

Nenhuma dessas funções recalcula nada — os insights já foram calculados no encerramento da sessão e ficam prontos no banco (ver seção "Insights no SQLite"). Testadas em `tests/test_consultas.py`.

**Caminho 2 — SQL direto (pra site em qualquer outra linguagem).** Basta abrir o mesmo arquivo `cupcam.db` e consultar. Exemplos:

```sql
-- Sessões de uma turma, mais recente primeiro (encerrada_em NULL = aula acontecendo agora)
SELECT id, iniciada_em, encerrada_em FROM sessoes WHERE turma_id = ? ORDER BY iniciada_em DESC;

-- Presença de uma sessão, com o nome do aluno
SELECT a.ra, a.nome, c.presente, c.detectado_automaticamente, c.confirmado_professor
FROM chamada c JOIN alunos a ON a.ra = c.aluno_ra
WHERE c.sessao_id = ? ORDER BY a.nome;

-- Todos os insights de uma sessão (payload_json é texto JSON — o site desserializa)
SELECT tipo, payload_json FROM insights WHERE sessao_id = ?;

-- Último "presenca_padrao" de uma sala
SELECT payload_json FROM insights
WHERE sala_id = ? AND tipo = 'presenca_padrao'
ORDER BY gerado_em DESC, id DESC LIMIT 1;
```

**Formato do `payload_json` de cada tipo de insight** (exemplos reais de uma sessão de teste). O site desenha em cima disso, sem recalcular:

```jsonc
// tipo = "resumo_sessao" (coletivo) — visão geral da aula
{
  "percentuais_medios": { "atento": 0.2634, "indeterminado": 0.2471, "desatento": 0.416, "usando_celular": 0.0735 },
  "desatencao_media": 0.4895,          // desatento + usando_celular, média da aula
  "media_pessoas_por_frame": 1.13,
  "minuto_pico_desatencao": 0,          // minuto da aula com maior desatenção
  "pico_desatencao": 1.0,
  "total_leituras": 77,
  "baseado_em": "dados coletivos e anônimos da turma"
}

// tipo = "queda_atencao" (coletivo) — trechos de desatenção sustentada
{ "janelas": [ { "minuto_inicio": 12, "minuto_fim": 14, "pico": 0.83 } ], "baseado_em": "..." }
// janelas = [] é válido: aula sem queda relevante

// tipo = "recomendacao" (coletivo) — texto pronto pro professor
{ "recomendacoes": ["A desatenção média da turma ficou alta ... Considere variar o formato ..."], "baseado_em": "..." }

// tipo = "presenca_padrao" (ÚNICO com RA — presença é dado individual permitido)
{
  "turma": "32TB - Teste",
  "alunos": [
    { "ra": "202601", "nome": "Guilherme", "total_aulas": 7, "presencas": 6, "frequencia_pct": 85.7, "faltas_por_dia_semana": { "sabado": 1 } }
  ]
}

// tipo = "comparativo_sessoes" (coletivo) — esta aula vs. histórico da turma
{ "desatencao_media_sessao": 0.4895, "desatencao_media_historica": 0.2646, "tendencia": "piorou", "baseado_em": "..." }
// tendencia: "melhorou" | "piorou" | "estavel" | "primeira_sessao" (menos desatenção = melhorou)
```

**Privacidade no consumo (inegociável):** o único lugar em que um RA aparece é `chamada`/`buscar_chamada_da_sessao` e o payload de `presenca_padrao` — sempre **presença**, nunca comportamento. Métricas de comportamento (atento/desatento/usando_celular) são coletivas e anônimas por construção: nunca são gravadas vinculadas a um aluno, então não há como o site cruzar comportamento com RA a partir do banco.

### API HTTP pro site na Vercel 🌐

Os dois caminhos acima assumem o site rodando **na mesma máquina** que o `cupcam.db`. Como o site vai pra **Vercel** (nuvem), ele não alcança o arquivo — a ponte é a API HTTP em `cupcam/web/api.py` (FastAPI): sobe no mesmo notebook que processa a câmera, lê o banco via `consultas.py` e responde JSON pela rede.

**Subir a API:**

```bash
py -m uvicorn cupcam.web.api:app --port 8000
```

**Expor pra internet** (o notebook não tem IP público — o túnel dá a URL): **ngrok**, com domínio estático.

```bash
.\abrir_tunel.bat
```

O domínio está fixo dentro do `.bat`: `linoleum-armory-swampland.ngrok-free.dev`. Sem `--domain`, o ngrok sorteia uma URL nova a cada execução, e como a Vercel aponta pra um endereço só, isso obrigaria a reconfigurar e refazer o deploy toda vez.

Ordem de subida — a API primeiro, o túnel depois, em terminais separados:

```bash
.\subir_api_exposta.bat      # terminal 1: a API, com as 3 variáveis
.\abrir_tunel.bat            # terminal 2: o túnel, encaminhando pra porta 8000
```

O túnel só encaminha; ele não sobe a API sozinha. Fechou o túnel, acabou o acesso de fora — o app continua funcionando local.

⚠️ **Por que ngrok e não Cloudflare:** o túnel *nomeado* da Cloudflare (o que tem URL fixa) **exige um domínio próprio registrado na conta**. Sem domínio, só resta o *quick tunnel*, cuja URL muda a cada reinício. O ngrok dá um domínio estático de graça, sem domínio próprio.

**Cotas do plano grátis do ngrok:** 1 GB e 20.000 requisições/mês. O uso normal do app cabe com folga (estimativa de 20 aberturas/dia × 22 dias letivos × 5 requisições/tela ≈ 2.200 requisições e ~64 MB, ou 11% e 6% das cotas). **Download de áudio e PDF não entra nessa conta** — arquivos grandes consomem banda rápido. O ngrok também mostra uma página de aviso ao visitante antes de abrir o app na primeira visita.

**Segurança 🔑:** toda requisição exige o header `X-API-Key` (a API serve nome + RA de alunos — sem chave, qualquer pessoa com a URL leria dado pessoal). Sem chave ou com chave errada → `401`.

O default de `CUPCAM_API_KEY` está versionado no `config.py`: **quem clonar o repo sabe a senha.** Isso é inofensivo enquanto a API escuta em `127.0.0.1`, e vira uma API pública com senha conhecida no instante em que o túnel abre. Por isso a API **se recusa a subir** exposta com a chave de desenvolvimento — não é um aviso no log, é `Application startup failed`:

```bash
# 1. gere a chave (uma vez) e guarde num lugar seguro — nunca no repo
python -c "import secrets; print(secrets.token_urlsafe(32))"

# 2. antes de subir a API exposta (PowerShell)
$env:CUPCAM_API_KEY = "<a-chave-gerada>"
$env:CUPCAM_EXPOSTA = "1"
$env:CUPCAM_ORIGENS_PERMITIDAS = "https://<seu-app>.vercel.app"
py -m uvicorn cupcam.web.api:app --port 8000
```

A **mesma** chave vai no site (variável `CUPCAM_API_KEY` na Vercel), senão toda tela responde `401`.

| Variável | Pra quê | Sem ela |
|---|---|---|
| `CUPCAM_API_KEY` | a senha da API | usa o default de desenvolvimento |
| `CUPCAM_EXPOSTA` | declara que a API está exposta (`1`) | assume local, e a guarda não roda |
| `CUPCAM_ORIGENS_PERMITIDAS` | domínios do CORS, separados por vírgula | `*` (certo pro dev local) |
| `CUPCAM_PERMITIR_CHAVE_PADRAO` | escape pra expor um ambiente de teste de propósito (`1`) | a guarda barra a subida |

⚠️ **`CUPCAM_EXPOSTA` é declarado à mão, e não detectado.** O túnel é um processo separado (`abrir_tunel.bat`): o uvicorn continua escutando em localhost e não tem como saber que existe um túnel publicando ele. Olhar o host de escuta acusaria "local" justamente no cenário perigoso. **Quem abre o túnel é quem sabe** — se esquecer de definir `CUPCAM_EXPOSTA=1`, a guarda não dispara e a API sobe com a chave de desenvolvimento aberta na internet. Usar o `subir_api_exposta.bat` resolve isso: ele define as três variáveis juntas.

**Sobre o CORS:** ele *não* é o que protege esta API. O caminho real é `navegador → servidor Next (Vercel) → API (túnel)`; nenhum componente do site chama a API direto do navegador, e chamada servidor-a-servidor não passa por CORS — CORS é uma regra que o **navegador** aplica. Quem protege é a chave, que vale pra qualquer origem (inclusive `curl`, que ignora CORS). Restringir as origens é defesa em profundidade, não a fechadura.

**Rotas** (desenho "rota gorda": uma por tela do site, tudo que a tela precisa numa requisição só):

| Rota | Tela do site | Devolve |
|---|---|---|
| `GET /turmas` | dropdown de turmas | lista de turmas |
| `GET /turmas/{id}/aulas` | Minhas Aulas | cards com `engajamento_pct`, `status` (alto/moderado/atencao), resumo, `em_andamento` |
| `GET /sessoes/{id}/relatorio` | Relatórios | engajamento médio, pico/queda de atenção, tempo de foco, linha do tempo por minuto, presença, recomendações, feed de insights, chamada |
| `GET /sessoes/{id}/chamada` | Fazer Chamada | resumo (presentes/ausentes/detectados), comparativo com histórico, alunos com **frequência** |
| `GET /turmas/{id}/estatisticas` | I.A. (painel "Fontes de dados") | contagens agregadas |
| `POST /sessoes/{id}/chamada/{ra}/confirmar` | Fazer Chamada (✓/✗ do professor) | grava `confirmado_professor=1` + `presente` do corpo `{"presente": true/false}` |

**Convenções que o site precisa saber:**
- Campo sem dado vem `null` (ex.: sessão sem leitura de engajamento) — nunca inventamos zero. `frequencia_pct: null` = aluno sem histórico ("—" na tela), diferente de `0.0` (faltou em todas).
- Turma/sessão/aluno inexistente → `404` com `{"detail": "..."}`; corpo inválido no POST → `422` (validação automática do FastAPI).
- A coluna por aluno da tela de chamada é **frequência** (presença histórica), nunca "engajamento por aluno" — o banco não tem esse dado por construção (ver Privacidade acima). Decidido em 17/07/2026.
- Linha do tempo agrupada **por minuto** (média de `atento`), pico/queda são o melhor/pior minuto pontual; o feed de insights usa as janelas *sustentadas* do insight `queda_atencao` — são coisas diferentes de propósito.
- Faixas de cor e limiar de foco em `config.py` (`LIMIAR_STATUS_AULA_*`, `LIMIAR_FOCO_ATENCAO`) — valores iniciais, ajustar com dado real.

Testada em `tests/test_api.py` (TestClient, sem servidor) e ao vivo com o banco real. Dependências: `fastapi`, `uvicorn` (+ `httpx2` pros testes), aprovadas em 17/07/2026.

## 🎙️ Áudio e assistente do professor

Grava o áudio da aula, transcreve **local** depois que a sessão encerra, e deixa o professor conversar com a transcrição daquela aula. É a fundação: 7 das 9 features do assistente (resumo, "onde eu parei nesta turma?", diário de classe, "a turma travou quando você explicava X") nascem daqui.

### O contrato de privacidade, em 5 linhas

Isto não é detalhe de implementação — é o motivo de a feature ter sido aceita.

| Regra | Como é garantida no código |
|---|---|
| 🔇 **Desligado por padrão** | `AUDIO_ATIVO = False` em `config.py`. Gravar uma sala com menores nunca pode acontecer por descuido de configuração |
| 👁️ **O professor vê que está gravando** | `audio_ativo` no `estado_camera.json` e no `GET /camera/audio` — sem aviso visível seria gravação silenciosa |
| 🗑️ **O áudio morre cedo** | O WAV é apagado assim que a transcrição sai. Mesmo princípio que o projeto já aplica à foto original do aluno. ⏳ **Exceção temporária até o lançamento:** hoje ele fica guardado por 5 dias pra você ouvir a aula na tela de relatório — ver abaixo |
| ⏳ **A transcrição expira em 60 dias** | `transcricoes.expira_em` é **coluna**, não regra escondida: "por que isso ainda existe?" se responde com um `SELECT`. A limpeza roda no início da sessão seguinte |
| 🧑‍🏫 **É do professor, não da direção** | Nenhuma tela de coordenação consome `/sessoes/{id}/transcricao`. Transcrição de fala é exatamente o dado que uma direção usaria pra avaliar desempenho docente — e isso o `CLAUDE.md` proíbe |

Nenhuma tabela de áudio guarda RA ou nome de aluno.

### Como ligar a gravação

Pelo app (recomendado — é o caminho que o professor usa):

```bash
# liga o microfone com a câmera já rodando
curl -X POST http://localhost:8000/camera/audio -H "X-API-Key: SUA_CHAVE" -H "Content-Type: application/json" -d "{\"ativo\": true}"

# confere o estado
curl http://localhost:8000/camera/audio -H "X-API-Key: SUA_CHAVE"
```

A troca leva alguns segundos pra valer: o `main` lê o comando uma vez por ciclo de agregação, não a cada frame. Cada "Ligar" da câmera começa com o microfone **desligado** — um comando esquecido de ontem não faz a aula de hoje gravar.

Pra ligar sempre, sem passar pelo app: `CUPCAM_AUDIO_ATIVO=1` no `.env`.

Também dá pra marcar o microfone **antes** de ligar a câmera, na própria tela de
Câmera, abaixo dos modos. Em **Configurações → Privacidade** existe "Sempre
iniciar a câmera gravando áudio", que define como esse controle já vem marcado —
mas o professor sempre vê o estado antes de clicar Ligar.

Essa preferência vive no navegador e **não afeta a câmera automática** (que sobe
por horário, sem ninguém na tela): para essa, vale `CUPCAM_AUDIO_ATIVO` no `.env`.

### O que acontece quando a aula termina

```
sessão encerra
  ↓
WAV fechado (16 kHz mono, pasta audio/, gitignorada)
  ↓
subprocess separado: py -m cupcam.audio.transcrever_sessao <sessao_id> <wav>
  ↓
transcreve → grava em transcricoes + transcricao_trechos → APAGA o WAV
```

**Processo separado, e depois da aula, de propósito.** O modelo de ASR carrega centenas de MB e a máquina tem 7,7 GB com YOLO + MediaPipe + insightface já dentro. Transcrever durante a aula roubaria memória da captura — e a chamada, que já está em produção, não pode regredir por causa de feature nova. Falha no áudio **nunca** derruba a captura (mesmo padrão de `_registrar_modo_seguro`).

Se a transcrição falhar, o WAV **fica no lugar** pra tentar de novo. Só some no sucesso, ou quando o áudio não tinha fala nenhuma.

### ⏳ Ouvir o áudio da aula (temporário, sai antes do lançamento)

Hoje o WAV **fica guardado por 5 dias** depois de transcrito, e um player aparece no relatório da aula pra você ouvir e conferir contra o texto. É um apoio pra fase de calibração do microfone e do modelo — **não é o comportamento definitivo**.

| | |
|---|---|
| Quanto tempo | `CUPCAM_RETENCAO_AUDIO_DIAS` no `.env`, padrão `5` |
| Desligar | Ponha `0`: o áudio volta a sumir assim que a transcrição sai |
| Quando some | Vencido o prazo, a varredura de órfãos leva o arquivo sozinha, no início da sessão seguinte |

Isso é **prazo**, não guarda pra sempre — diferente de `CUPCAM_MANTER_AUDIO=1`, que preserva o WAV indefinidamente e desliga a varredura inteira. Aquela flag continua existindo pro caso de você querer escutar `audio/sessao-N.wav` direto no disco, e continua **desligada por padrão**: ligar em produção significa acumular áudio de sala com menores sem prazo nenhum.

Quando o recurso sair, a regra permanente do projeto volta a valer sem exceção: o áudio é apagado assim que a transcrição sai, mesmo princípio da foto original do aluno.

### 📝 O conteúdo da aula (o que foi ensinado)

Toda aula que termina ganha um **registro do que foi dado** — três coisas, geradas pela IA e gravadas no banco:

| Campo | O que é |
|---|---|
| **Tópicos** | Os assuntos que apareceram (`mitose`, `fases da divisão celular`) |
| **Resumo** | Um parágrafo sobre o que foi trabalhado |
| **Parou em** | Onde a aula parou, pra você saber por onde retomar |

De onde ele sai, em ordem de preferência: a **transcrição** da sua fala, o **texto lido do quadro** no modo Lousa, ou as duas juntas. Aula que não teve nem áudio nem quadro capturado ainda ganha a linha no histórico — só vazia, e a tela avisa isso em vez de fingir que a aula não existiu.

**Você pode corrigir tudo à mão.** No relatório da aula tem o botão **Editar** (ou **Escrever conteúdo**, quando não houve fonte nenhuma). O que você salvar fica marcado como *editado por você*, e a partir daí **a IA nunca mais sobrescreve** — nem se a transcrição for reprocessada depois.

**Este registro não expira**, e é a única coisa derivada de áudio assim. Os 60 dias da transcrição existem pra proteger a **sua fala crua**; tópicos e resumo do conteúdo dado são outra natureza — é o que qualquer diário de classe registra, e escola guarda diário por anos. Sem isso, "onde parei nesta turma?" ficaria cega dois meses depois de cada aula.

> Substituiu o antigo botão "Resumir aula", que gerava na hora e jogava fora — cada abertura da tela custava uma chamada ao modelo pelo mesmo texto.

### Onde ver a transcrição

No relatório da aula (`/relatorios/sessao/{id}`), seção "Transcrição da aula".
Quatro estados possíveis:

| Estado | O que significa |
|---|---|
| Sem áudio | A aula não gravou. Normal — o microfone é opt-in |
| Transcrevendo | Rodando agora; a tela atualiza sozinha a cada 10s |
| Falhou | Mostra o motivo e o botão **Tentar de novo** |
| Pronta | O texto, com modelo, duração e a data de expiração |

O botão "Tentar de novo" aparece sempre que a transcrição falhou. Quando o áudio
já foi descartado (aula sem fala reconhecida), a tentativa devolve erro — não há
o que reprocessar. Uma transcrição interrompida (queda de energia) é considerada
falha depois de 10× a duração do áudio, e vira reprocessável.

### Instalando o transcritor

```bash
py -m pip install "onnx-asr[cpu,hub]"
```

Pura Python, sem PyTorch nem NeMo — reusa o `onnxruntime` que o projeto já tem por causa do `insightface`.

O modelo (**670 MB**, int8) baixa sozinho na primeira transcrição, pra `models/parakeet/` (gitignorada — os outros modelos continuam versionados de propósito).

> **Se o download travar:** o transporte novo do Hugging Face (`hf_xet`) pendura a conexão em algumas redes — aconteceu aqui em 30/07. Rode com `HF_HUB_DISABLE_XET=1` que ele volta pro HTTP comum, mais lento e estável. O progresso é preservado entre tentativas.

Usamos a variante **int8** e não a fp32: são 670 MB contra **2,55 GB**, e a máquina tem 7,7 GB de RAM com YOLO + MediaPipe + insightface já carregados. Se um dia a precisão não bastar, `QUANTIZACAO = None` em `parakeet_runtime.py` volta pra fp32.

### Chave do Gemini (só pro chat)

```bash
copy .env.example .env
# preencha GEMINI_API_KEY — pegue em https://aistudio.google.com/apikey
```

Sem chave, o resto do sistema funciona igual: só o chat responde **HTTP 503 "não configurado"**. Nunca ponha a chave no `config.py` — só no `.env`, que é gitignorado.

Modelo usado: **`gemini-3.5-flash-lite`** (free tier, 1M tokens de contexto). ID versionado de propósito — a família Flash-Lite **não tem** alias `-latest` na API (conferido em 30/07/2026); um alias inventado passa em todo teste com duble e só quebra na primeira chamada real.

### Rotas

| Rota | O que faz |
|---|---|
| `GET /camera/audio` | Se o microfone está ligado (alimenta o aviso "gravando" na tela) |
| `POST /camera/audio` | Liga/desliga a gravação, com a câmera rodando |
| `GET /sessoes/{id}/transcricao` | Transcrição da aula + turma/matéria/data + trechos com tempo. 404 se a aula não teve áudio |
| `GET /sessoes/{id}/conteudo` | O que foi ensinado: tópicos, resumo e até onde a aula foi. 404 se o registro ainda não existe |
| `PUT /sessoes/{id}/conteudo` | Grava sua correção do registro. 404 sem registro, 422 se algum campo passar do limite |
| `POST /sessoes/{id}/chat` | Pergunta sobre aquela aula. 404 sem transcrição, 503 sem chave, 502 se a API do Gemini falhar |

O chat é sobre **uma aula**, não sobre o histórico: uma aula cabe inteira no prompt (~9 mil tokens), enquanto "com base nas últimas 3 aulas" exigiria busca semântica e seria impossível de testar antes de haver histórico gravado.

Os **trechos com timestamp** são gravados desde já mesmo sem nada consumi-los ainda: são eles que vão permitir cruzar "o que estava sendo dito" com a queda de atenção daquele minuto. Sem gravar agora, essa feature exigiria re-transcrever — e o áudio já foi apagado.

### ✅ Validado ao vivo em 30/07/2026

Gravação e transcrição rodaram de ponta a ponta com áudio real: botão na tela → captura → WAV → subprocess → texto.

| Medida | Resultado |
|---|---|
| Gravação | 75s, 16 kHz mono 16 bits, piso de ruído **zero** |
| Transcrição | **~12s para 75s de áudio** (≈6× mais rápido que tempo real) |
| Aula de 50 min | ~8 min de transcrição, rodando **depois** da aula |
| Acentuação | correta (`ç`, `ã`, `õ`, `é`) |
| Trechos | 16, cortados nas pausas |

O texto saiu legível e utilizável. Frases longas e naturais saem bem; palavras curtas e soltas erram mais ("Teste" virou "Tested"). Isso é comportamento normal de ASR, não defeito da configuração.

**Roda em CPU.** A máquina tem uma RTX 3050 6 GB, mas o `onnxruntime` instalado é a build CPU-only. Migrar exigiria trocar pelo `onnxruntime-gpu` — o mesmo pacote que o `insightface` usa pra chamada facial em produção. Decisão adiada: 6× tempo real já basta pra algo que roda depois da aula.

### ⚠️ A pendência que continua aberta

**O teste de microfone na sala real não foi feito.** Gravar ~10 min na sala, do lugar da câmera, com o professor andando e escrevendo na lousa. **É isso que decide se as features B, C, D, E, I, R e U são viáveis** — é no microfone que projetos assim morrem, não no modelo.

O teste de 30/07 foi a ~1 m, em sala quieta: prova que a pilha funciona, **não** que funciona a 4 m com turma fazendo barulho. O embutido do Acer Nitro V15 captou fala limpa a 1 m. Se não servir na sala: lapela (~R$ 50), e só `cupcam/audio/gravacao.py` muda.

**Por que Parakeet e não Whisper:** o motivo decisivo não é velocidade, é o **silêncio**. O Whisper inventa frases em trechos sem fala; numa aula com prova, exercício e pausa isso encheria o resumo de coisa que ninguém disse. O Parakeet é transducer/CTC — emite vazio. (Não afirmamos que ele é mais preciso em português: os números comparativos que existem são WER em inglês.) O modelo é trocável por `CUPCAM_MODELO_ASR`, justamente pra comparar os dois com o áudio da sala real.

## ☁️ Sincronização com a nuvem (Turso)

A câmera grava a aula **no notebook** (Wi-Fi que cai não perde dado) e o site lê e escreve **no Turso**. Cada tabela anda pro lado do seu dono:

| Quando | O que acontece |
|---|---|
| 🎬 Liga a câmera | Sobe as aulas dos **últimos 60 dias** + qualquer aula que nunca chegou na nuvem, e **desce o cadastro** do site (turmas, alunos, rostos, aulas, agenda…) |
| 🔴 Durante a aula | Tudo no `cupcam.db` local |
| ⏹️ Fim da aula / da transcrição | Sobe **só a aula** (sessão, chamada, engajamento, insights, lousas, transcrição, conteúdo) |

- 🚫 A subida **nunca apaga** o que o site gravou. Até 27/09/2026 ela apagava a nuvem e regravava a cópia do notebook.
- 👩‍🏫 Presença confirmada e conteúdo editado pelo professor **vencem** a câmera.
- 📴 Se a sincronização falhar ao ligar, a aula segue com o cadastro salvo e a tela avisa.
- 🔐 Contas e sessões de login nunca sincronizam.
- 🧹 Transcrição e lousa vencidas (60 dias) somem da nuvem também.
- 🔁 Fim da aula e transcrição sobem quase juntos; se o Turso responder "ocupado" (`SQLITE_BUSY`), a subida espera e tenta de novo (até 3 vezes).
- 📸 **Foto de aluno pelo site:** a API da nuvem não tem `insightface`, então o site manda a foto pro **notebook** (`POST /camera/rosto`, só calcula, não grava) e grava o rosto pronto na nuvem (`embedding` + `thumb` em `POST/PUT /admin/alunos`). Precisa do CUPCAM aberto no notebook; sem foto, o cadastro funciona sempre. O rosto chega na câmera no próximo "ligar".

Subir na mão (aulas recentes + pendentes): `py -m tools.sincronizar_turso` (ou `--conferir` pra comparar os dois lados).

## 📝 Lista de exercícios do Cup AI

O professor pede no chat — *"monta 10 questões de probabilidade pro 3º ano"* ou *"uma lista com base nestas aulas"* — e o Cup AI monta a lista **só com questões reais de vestibular**, de um banco próprio. Aparece um cartão na conversa: dá pra tirar questão no ✕ ou pedir *"troca a 3"*, e baixar **Lista** e **Gabarito** em **PDF** ou **Word**.

| O que | Como funciona |
|---|---|
| 🏛️ De onde vêm as questões | ENEM 2009–2023 (enem.dev) + Fuvest e Unicamp (BLUEX), com as imagens das provas |
| 🤖 O que a IA faz | Escolhe e ordena ids do banco. **Nunca escreve questão** |
| 🔎 Busca por assunto | Etiquetas geradas uma vez na importação, só de uma lista fixa (`cupcam/questoes/assuntos.py`) |
| 🙅 Assunto que o banco não tem | O Cup AI **diz** que faltou, não completa com outra coisa |
| 📄 O arquivo | Montado pelo banco (nunca pelo texto do chat), sem nenhum dado de aluno |

### Importar o banco (uma vez)

Roda **fora do chat**, num PowerShell normal, na pasta `projeto_Cupcam`. Leva uns 20–30 min de download e depois a etiquetagem pelo Gemini (precisa da `GEMINI_API_KEY` no `.env`):

```powershell
py tools/importar_questoes.py --fonte todas
```

- O script mostra **qual banco vai receber** (`TURSO (producao)` ou `LOCAL`) e espera Enter.
- Pode parar e rodar de novo: ele **só completa o que falta**.
- No fim, imprime o relatório: questões por vestibular, descartadas por motivo (sem gabarito, imagem quebrada…), imagens e MB, e quantas ficaram sem assunto.
- Outras opções: `--fonte enem --anos 2019 2020`, `--limite 30` pra testar, `--sem-etiquetar`, `--so-etiquetar`, `--materia Física`.

### Créditos e licenças

| Fonte | Licença / observação |
|---|---|
| **INEP/ENEM, Fuvest, Comvest/Unicamp** | Autores das provas. Cada questão sai com a fonte (`ENEM 2019 · Questão 142`) |
| **[enem.dev](https://enem.dev)** | GPL-2.0 |
| **BLUEX** (arXiv 2307.05410) | Sem licença explícita no GitHub nem no Hugging Face. Uso educacional, citando a fonte em cada questão — decisão consciente do dono do projeto (27/09/2026) |

O rodapé de todo arquivo diz: *"Questões: INEP/ENEM, Fuvest, Comvest/Unicamp. Dados: enem.dev, BLUEX."*

## Critérios de aceitação

Checklist verificado em 03/07/2026 e revisado em 06/07/2026, com base no escopo descrito neste README e nas regras de privacidade do projeto.

**Privacidade (não negociável):**
- [x] Nenhuma imagem, frame ou vídeo é salvo em disco em nenhum momento (captura, treino, cadastro facial, debug) — só coordenadas numéricas e embeddings.
- [x] Reconhecimento facial usado exclusivamente para benefício do aluno/professor (chamada automática), nunca para vigilância.
- [x] Métricas de engajamento (`Agregador`, tabela `engajamento`) são sempre coletivas — nenhum rótulo de comportamento é gravado vinculado a um RA.
- [x] Rastreamento de visão (YOLO/MediaPipe) é temporário e vive só em memória durante o processamento do frame.
- [x] MQTT nunca publica identidade individual (`chamada` só manda contagem agregada) — dado nominal fica isolado no SQLite.

**Funcional:**
- [x] Captura de vídeo (640×480, calibrado pro hardware atual).
- [x] Detecção de pessoas e celulares (YOLOv8n) numa única passada.
- [x] Extração de landmarks de pose/mãos/rosto (MediaPipe Holistic).
- [x] Classificação de comportamento por pessoa (`atento`/`desatento`/`usando_celular`/`indeterminado`) com modelo treinado, não heurística fixa.
- [x] Agregação coletiva e anônima da turma, janela deslizante de 5s.
- [x] Seleção automática de turma por sala + horário, zero interação do professor.
- [x] Cadastro de turma/aluno com embedding facial (nunca a foto).
- [x] Chamada automática: presença marcada no SQLite, ausência explícita (`presente=0`) em vez de ausência de registro.
- [x] Comunicação em tempo real (MQTT) com degradação graciosa sem o broker.
- [x] Persistência de engajamento no SQLite (antes só no terminal).
- [x] Painel visual opcional (vídeo + demarcações + contagens + chamada + FPS), sem custo quando desligado.
- [x] Modo calibração do limiar facial (similaridades reais na tela).
- [x] Insights pós-sessão gravados no SQLite pro site exibir (resumo, quedas de atenção, recomendações, presença, comparativo) — coletivos, exceto presença.
- [x] Pipeline validado com 4 pessoas por frame em teste automatizado (modelo real + loop completo).
- [x] Suíte de testes automatizados cobrindo os módulos acima (152 testes).
- [x] Resiliência a falha por frame: erro isolado processando um frame não derruba a sessão.
- [x] Roster de reconhecimento facial atualizado durante a sessão, sem precisar reiniciar.
- [x] Log persistente em arquivo (`cupcam.log`, com rotação), além do terminal.
- [x] Cadastro/gestão de turma e aluno automatizado via pasta `entrada/`, sem rodar script manual (Fase 7, opção 1).
- [x] Calibração do limiar de similaridade facial com mais de um aluno cadastrado (reconhecimento correto **e** rejeição de pessoa não cadastrada) — concluída em 11/07/2026, limiar 0.55.
- [x] Painel e FPS validados ao vivo (11/07/2026) — FPS 8–10 após correção de desempenho no reconhecimento facial.
- [ ] Validação com a câmera definitiva (Logitech C920S) — só testado até aqui com a webcam do notebook Acer 2013 (inclui o teste multi-pessoa real: fotos na tela são pequenas demais pro YOLO valer como simulação).
- [ ] Rodada de coleta de dados de comportamento mais variada (múltiplas sessões/condições).
- [ ] Fase 7 opção 2 (API formal de integração com o site) — decisão futura, deliberadamente adiada.

## Decisões de arquitetura importantes

- **Coleta de dados separada do sistema principal** — `tools/` nunca é importado por `cupcam/`. O sistema principal só lê o `.pkl` final.
- **Multi-colaborador sem conflito** — `collect_data.py` pergunta o nome do coletor a cada execução; `train_model.py` combina automaticamente todos os `coords_pose*.csv` encontrados.
- **Modelos e dados rastreados no git** — garante que o projeto funcione sem internet no dia da apresentação, num PC sem acesso prévio.
- **Resolução da câmera fixa em 640×480** — calibrada pro notebook Acer 2013. Câmera definitiva (Logitech C920S) ainda não chegou; resolução será revisada com teste de FPS real quando ela chegar.
- **Privacidade:** nenhuma imagem/vídeo é salvo em disco. Apenas coordenadas (x, y, z) de landmarks vão para o CSV de treino, e apenas o embedding numérico do rosto (nunca a foto) vai para o cadastro facial.
- **Fotos de cadastro/teste ficam fora do git** — `fotos_teste/` existe localmente pra testes, mas está no `.gitignore`; nenhuma foto real de aluno é rastreada pelo repositório.
- **`tools/` são wrappers finos, não a versão final** — `cadastrar_turma.py`/`cadastrar_aluno.py`/`mudar_turma.py`/`deletar_aluno.py` chamam a lógica de `cupcam/gestao/` e existem pra operar manualmente; a automação real (Fase 7) já roda via a pasta `entrada/`, e a visão de longo prazo é uma API formal pro site (outro repositório) integrar diretamente — decisão futura, deliberadamente adiada.
- **`cupcam/gestao/` separa lógica de negócio de interação** — `tools/*.py` (CLI interativo) e `cupcam/gestao/entrada.py` (automação via pasta) chamam as mesmas funções puras (`cadastrar_turma`, `cadastrar_aluno`, `mudar_turma`, `deletar_aluno`), que devolvem resultado estruturado ou levantam `ValueError` em vez de imprimir. Evita duplicar a regra de negócio entre os dois caminhos.
- **`entrada/` nunca apaga histórico de presença sem confirmação explícita** — `deletar_aluno` levanta `HistoricoExistente` se o aluno tiver registros de chamada e `confirmar_historico` não vier `true` no `.json`; mesma trava de segurança que o `tools/deletar_aluno.py` interativo (pergunta `s/n`), só que via um campo explícito em vez de um prompt.

## Próximas fases

- **Fase 2:** implementada, testada e validada com câmera real; falta uma rodada de coleta de dados mais variada (múltiplas sessões/condições) pra melhorar a generalização
- **Fase 3:** implementada, testada e validada ao vivo (03/07/2026); calibração do limiar de similaridade facial **concluída em 11/07/2026** (reconhecimento dos dois alunos de teste + rejeição de pessoa não cadastrada, limiar final 0.55)
- **Fase 4:** implementada, testada e validada ao vivo junto com a Fase 3 (MQTT + persistência de engajamento no SQLite)
- **Fase 5:** implementada e testada (visualização de debug opcional, avisos de terceiros suprimidos, README revisado, critérios de aceitação verificados)
- **Fase 6 (robustez e confiabilidade operacional) — concluída (11/07/2026):** (1) ✅ resiliência a falha por frame; (2) ✅ roster de reconhecimento facial atualizado durante a sessão (com o bug de `marcar_presenca` corrigido no caminho); (3) ✅ log persistente (`cupcam.log`, com rotação); (4) ✅ calibração real do limiar de similaridade facial (11/07/2026, limiar 0.55). Ver seção própria "Fase 6" mais acima pros detalhes.
- **Fase 7 (automação de ponta a ponta) — opção 1 concluída (06/07/2026):** pasta `entrada/` automatiza cadastro/gestão de turma e aluno sem rodar script manual, validada ao vivo. Opção 2 (API formal pro site integrar diretamente) fica pra quando o projeto avançar mais — decisão deliberada, não esquecida. Ver seção própria "Fase 7" mais acima.
- **Fase 8 (painel visual + insights) — concluída e validada ao vivo (11/07/2026):** painel OpenCV completo (vídeo + métricas + chamada + FPS + modo calibração) e insights pós-sessão no SQLite pro site exibir. Validação ao vivo fechou o item 4 da Fase 6 (calibração) e ainda diagnosticou/corrigiu o FPS ~1 (ver "Validado ao vivo" na seção própria "Fase 8" mais acima). Teste multi-pessoa real fica pra quando a C920S chegar.

## O que falta fazer (pendências reais, 11/07/2026)

Nenhum destes itens bloqueia o funcionamento atual do sistema — são testes/validações pendentes, não bugs conhecidos.

- [ ] **Validação com a câmera definitiva** (Logitech C920S) — todo o desenvolvimento e teste ao vivo até aqui usou a webcam do notebook Acer 2013. Quando a C920S chegar, revisitar com teste de FPS real: `RESOLUCAO_PROCESSAMENTO` e `FPS_ALVO` em `config.py`, e o `det_size=(320, 320)` do `Reconhecedor` (reduzido em 11/07 pela performance — com alunos longe da câmera o recorte da pessoa fica pequeno e pode precisar voltar pra 640). Inclui o **teste multi-pessoa real** (o roteiro da seção "Como testar com 4 alunos" com gente de verdade — fotos na tela se mostraram pequenas demais pro YOLO valer como simulação) e uma **recalibração do limiar facial** se as similaridades mudarem com a nova qualidade de imagem.
- [ ] **Rodada de coleta de dados de comportamento mais variada** (Fase 2) — dataset atual veio de uma única sessão longa; múltiplas sessões/condições (ângulo, distância, iluminação) melhorariam a generalização.
- [ ] **Fase 7 opção 2** (API formal de integração com o site, outro repositório) — decisão futura, deliberadamente adiada até o projeto avançar mais.
- [ ] **Teste de microfone na sala real** (bloqueia o assistente do professor) — ver "🎙️ Áudio e assistente" acima. É o que decide se as features derivadas da transcrição são viáveis.
- [x] ~~**`cupcam/audio/parakeet_runtime.py`**~~ — feito e validado ao vivo em 30/07/2026 (ver "🎙️ Áudio e assistente"). Transcreve português com acentuação correta, ~6× mais rápido que tempo real em CPU.
- [ ] **Checklist de produção** (quando for pra escola de verdade): desligar `MOSTRAR_DEBUG` (o painel é ferramenta de acompanhamento/teste, tem custo de CPU), cadastrar a grade horária real (a turma de teste `32TB - Teste` teve o horário estendido até 23:59 só pro dia do teste de 11/07) e cadastrar turmas/alunos reais.
