# Regras de Colaboração — Projeto CUPCAM

## Comportamento Geral

- Sempre perguntar o que é necessário antes de criar qualquer código ou arquivo.
- Tirar dúvidas sobre o projeto antes de avançar em qualquer etapa.
- Se uma instrução gerar dúvidas, dialogar antes de executar.
- Ser profissional e direto. Sem elogios desnecessários.
- Sempre buscar excelência nos projetos — não fechar uma fase com o mínimo funcional quando dá pra refinar antes de avançar.

## Antes de Criar ou Modificar Arquivos

- Sempre explicar o que pretendo fazer e aguardar confirmação explícita do usuário antes de executar.
- Nunca concentrar tudo em um único arquivo. O projeto deve ser dividido em arquivos organizados por responsabilidade.

## Qualidade das Respostas

- Revisar o conteúdo antes de enviar.
- Explicar em profundidade o que está sendo feito e por quê — não apenas entregar o resultado.
- Ensinar conceitos de programação e boas práticas ao longo do projeto.
- O usuário é iniciante em Python — adaptar explicações a esse nível.

## Regras em Evolução

- Novas regras podem ser adicionadas ao longo do projeto conforme necessário.

---

## Contexto do Projeto

**Nome:** CUPCAM — Plataforma de visão computacional pedagógica  
**Objetivo:** Capturar vídeo de sala de aula e gerar indicadores coletivos e anônimos de engajamento da turma.

**Stack aprovada:** Python 3.10+, OpenCV, MediaPipe, YOLOv8 (Ultralytics), NumPy, paho-mqtt, SQLite, scikit-learn, pandas, pytest, insightface, onnxruntime, FastAPI  
**Áudio e assistente (aprovado em 29-30/07/2026):** `sounddevice` (captura do microfone), `onnx-asr` (roda o Parakeet TDT 0.6B v3 **int8** — pura Python, sem PyTorch/NeMo, reusa o `onnxruntime` que o insightface já traz), SDK do Gemini (`google-genai`, só pro chat sobre a aula — **ainda não instalado**)  
**Outras dependências:** permitidas se houver necessidade técnica clara — ainda assim consultar o usuário antes de adicionar.

**Privacidade (princípio orientador):**
- Dados individuais são permitidos desde que não sejam prejudiciais ao aluno ou ao professor — o critério é o impacto humano, não a existência do dado em si.
- Reconhecimento facial permitido quando serve ao aluno ou professor (ex.: chamada automática para poupar tempo).
- A foto original enviada nunca é guardada em tamanho cheio — vira embedding facial + uma miniatura reduzida, ambos em memória, e a original é descartada. Apenas a miniatura (rosto do aluno cadastrado, ~96–128px no maior lado, JPEG de baixa qualidade, coluna `alunos.foto_thumb`) pode ser persistida, com base pedagógica de identificação visual na tela de Administração — decisão consciente do usuário (23/07/2026). NUNCA salvar frames de vídeo, ou a foto original em tamanho cheio, em disco ou banco — **exceção única: a imagem do quadro no modo Lousa (04/08/2026), descrita abaixo.**
- NUNCA usar dados individuais para punir, pressionar, ranquear ou vigiar alunos ou professores.
- Métricas de engajamento são sempre coletivas e estatísticas — nunca vinculadas a um indivíduo específico. **Esclarecido em 06/07/2026:** telas do site (Figma) que mostram "engajamento" por aluno usaram o nome errado — o que essas telas devem calcular é a partir de **presença/frequência** (dado legitimamente individual, já disponível em `chamada`), nunca a partir da classificação de comportamento por pessoa (`atento`/`desatento`/`usando_celular`), que continua exclusivamente coletiva e nunca é gravada vinculada a um RA.
- **Áudio da aula (29/07/2026):** a regra definitiva é que o WAV é apagado assim que a transcrição sai — mesmo princípio da foto original do aluno. **Exceção TEMPORÁRIA (31/07/2026, sai antes do lançamento):** `RETENCAO_AUDIO_DIAS` (padrão 5) segura o arquivo por alguns dias para o professor ouvir a aula na tela de relatório e conferir o áudio contra o texto, enquanto o microfone e o modelo estão sendo calibrados. É prazo, não guarda indefinida — vencido, `apagar_wavs_orfaos` leva o arquivo na varredura normal; e é diferente de `MANTER_AUDIO`, que desliga a varredura inteira e nunca apaga. Pôr o prazo em `0` restaura o comportamento definitivo, e os testes do ciclo de vida em `tests/test_pos_sessao.py` rodam sempre com `0` justamente para a regra permanente continuar provada. A transcrição é do **PROFESSOR**, expira em **60 dias** (`transcricoes.expira_em` é coluna, não regra escondida no código), e **nunca vira métrica de avaliação dele**: este `CLAUDE.md` já proíbe vigiar professores, e transcrição de fala é exatamente o dado que uma direção usaria pra isso. Nenhuma tela de coordenação mostra transcrição. Gravar áudio é **desligado por padrão** (`AUDIO_ATIVO = False`) e o professor precisa **ver** que está gravando (`audio_ativo` no estado da câmera). Nenhuma tabela de áudio guarda RA ou nome de aluno. A transcrição tem estado explícito (`transcrevendo`/`pronta`/`falhou`) desde 30/07/2026, e o professor vê a data de expiração na própria tela — o prazo dos 60 dias é informação dele, não detalhe interno.
- **Modo Lousa (04/08/2026) — a ÚNICA exceção à proibição de salvar frame de vídeo.** No modo Lousa, e só nele, o professor aperta um botão e a câmera guarda **o frame inteiro** junto da aula (tabela `lousas`, coluna `imagem`), com o texto que o Gemini leu do quadro. O que justifica a exceção: o alvo aqui não é pessoa, é **conteúdo que o próprio professor escreveu** — mesma natureza da transcrição da fala dele, não do rosto de um aluno. **O risco foi levantado e aceito conscientemente pelo usuário:** a câmera é uma só e aponta para a sala, então o frame **pode conter aluno no enquadramento**; foi oferecido recortar apenas a região do quadro (e borrar rostos), e ele escolheu o frame inteiro. Regras que continuam valendo, sem exceção: só grava por **ação explícita** do professor (nunca automático, nunca contínuo), **expira em 60 dias** (`lousas.expira_em` é coluna, não regra escondida — mesmo prazo e mesmo princípio da transcrição), a tabela **não guarda RA nem nome de aluno**, e a imagem **nunca vira base de métrica** sobre aluno ou professor. Nenhum outro modo salva frame, e nenhuma outra parte do sistema pode passar a salvar sem uma decisão nova do usuário.
- **Registro do conteúdo da aula (05/08/2026) — a ÚNICA tabela derivada de áudio que NÃO expira.** A tabela `conteudos_aula` guarda o que foi ensinado em cada aula (tópicos, resumo, até onde a aula foi), gerado pela IA no encerramento e editável pelo professor. Ela **não tem `expira_em`**, e isso é deliberado: os 60 dias de `transcricoes` existem para proteger a **fala crua** do professor, que é o dado que uma direção usaria para vigiá-lo; tópicos e resumo do conteúdo dado são de outra natureza — é o que qualquer diário de classe registra, e escola guarda diário por anos. Sem isso, as features "onde parei nesta turma", diário de classe e material pro aluno que faltou ficariam cegas dois meses depois de cada aula. Regras que continuam valendo, sem exceção: a tabela **não guarda RA nem nome de aluno**, o registro **nunca vira métrica** sobre aluno ou professor, e **nenhuma tela de coordenação o mostra** — mesma regra da transcrição. A correção manual do professor carimba `editado_em` e a geração automática nunca a sobrescreve.
- **Diário de classe (06/08/2026) — o ÚNICO artefato que nasce para SAIR do app, e o único que leva nome de aluno junto do conteúdo.** A rota `GET /sessoes/{id}/diario` monta um texto (conteúdo da aula + presença) que o professor **copia e cola no diário oficial da escola**. Ele traz a contagem de presentes **e os nomes de quem faltou** — decisão explícita do usuário em 06/08/2026, tomada depois de a alternativa "só números" ter sido oferecida e recusada. O que sustenta a decisão: presença individual **já é dado permitido** neste projeto (a tela de Chamada mostra por aluno, e `presenca_padrao` já grava RA), e diário de classe com nomes é o formato real que a escola usa — quem faltou justifica falta. Regras que continuam valendo, sem exceção: o diário carrega **apenas presença e conteúdo**, nunca engajamento, nunca transcrição, nunca classificação de comportamento; ele só existe por **ação explícita** do professor (ele abre o relatório e aperta copiar — nada é enviado a lugar nenhum automaticamente); o texto é montado por **formatação pura, sem IA** (`cupcam/persistencia/diario.py`), para que o que ele lê seja byte a byte o que ele cola; e o **RA nunca aparece**, exceto como último recurso quando o aluno está cadastrado sem nome — um ausente sumir do diário seria pior que imprimir a matrícula. Nenhuma tela de coordenação mostra o diário, pela mesma regra da transcrição.
- **Material pro aluno (07/08/2026) — o ÚNICO artefato que sai do app para o ALUNO, e a trava mais dura do projeto.** A ferramenta `buscar_conteudo_das_aulas` (`cupcam/ia/ferramentas/material.py`, a 9ª do Cup AI) lê o conteúdo registrado das últimas N aulas de uma turma para o assistente redigir resumo, slide ou lista de revisão na conversa. O que a torna diferente das outras oito: **elas erram para dentro, esta erra para fora** — as outras cadastram um aluno errado e o professor vê na tela e corrige; esta produz material que sai do app e vai para o aluno estudar para a prova, e o pedido em si ("material para estudar") já é um convite a produzir algo COMPLETO, que é exatamente o que os registros reais não são. Regras que sustentam isso, sem exceção: a ferramenta é **leitura pura e NUNCA chama IA** — ela lê o banco e devolve dict, e quem redige é o modelo, na conversa, com os registros na frente, para que o professor veja de onde cada parte saiu e uma frase inventada seja visivelmente invenção; **aula sem registro é DECLARADA** (`aulas_sem_registro` + `aviso`), nunca escondida nem substituída por uma aula mais antiga, porque completar a conta para trás mudaria em silêncio o intervalo que o professor pediu e o aluno estudaria matéria de duas semanas atrás; a `quantidade` conta aulas que **ACONTECERAM**, não aulas com registro (daí `listar_sessoes_da_turma_com_conteudo` partir de `sessoes`, não de `conteudos_aula` — no banco real, 27 das 34 sessões não tinham linha registrada, o caso é dominante); `materia_predominante` só é afirmada quando UMA matéria domina E toda aula aproveitada tem matéria conhecida, porque rotular parcialmente o material do aluno é pior que não rotular; e **nenhum dado de aluno entra no retorno nem no material** — sem RA, sem nome, sem engajamento, sem transcrição. O professor copia ou baixa o material do próprio chat (`.md`), sem rota nova: o texto já está no navegador, e o que sai é o texto **cru** que o modelo escreveu, não o HTML da tela.
- Rastreamento de visão é temporário e anônimo — vive apenas em memória durante o processamento.
- Antes de implementar qualquer uso novo de dado individual, parar e discutir com o usuário.

**Ambiente do usuário:**
- Python 3.14.6 (via launcher `py`), VS Code com extensão Claude Code (conta Pro).
- Bibliotecas instaladas: opencv-python 4.13.0, mediapipe 0.10.35, ultralytics 8.4.83, numpy 2.5.0, scikit-learn 1.9.0, pandas 3.0.3, pytest 9.1.1, insightface 1.0.1, onnxruntime 1.27.0.
- Câmera disponível: apenas webcam de notebook Acer Nitro V15 — câmera definitiva (Logitech C920S) ainda não chegou.
- **Máquina (verificado em 30/07/2026):** Acer Nitro V15 — Intel Core i7-13620H, 10 núcleos / 16 threads, 7,7 GB de RAM, **NVIDIA RTX 3050 6 GB (Laptop)**. A linha anterior dizia "notebook Acer (2013)", o que estava **errado** e invertia qualquer recomendação de modelo pesado: num i5 de 2010 o Whisper `small` roda ~3,6× **mais lento** que o tempo real (inviável); neste i7, ~6× mais rápido — medido em 30/07 com o Parakeet.
- **A GPU está EM USO desde 06/09/2026 — mas só no YOLO.** O `torch` foi trocado pela build CUDA (`2.11.0+cu128`), e `torch.cuda.is_available()` é `True` na RTX 3050. O YOLO passa por `ultralytics`/PyTorch, então quem decide o dispositivo dele é o `torch` — `YOLO_DEVICE` no `config.py` detecta sozinho (`cuda:0` quando há GPU, `cpu` quando não há) e a variável de ambiente de mesmo nome vence a detecção. Medido no mesmo instante, mesma foto: YOLO **171,1 ms em CPU → 23,3 ms em GPU (7,3×)**; o frame inteiro caiu de 236,5 para 95,9 ms.
- **O `onnxruntime` continua CPU-only, e isso é de propósito.** Ele só expõe `CPUExecutionProvider`, e é o pacote que o `insightface` (chamada facial, em produção) e o Parakeet usam. A troca de 06/09 mexeu **apenas no `torch`**, então nada disso foi tocado. Trocar pelo `onnxruntime-gpu` segue sendo uma decisão separada, ainda não tomada — e **não teria efeito nenhum no YOLO**, que nunca passou por ele. Antes de propor GPU pra qualquer coisa, **verificar `ort.get_available_providers()`** (para o insightface/Parakeet) ou `torch.cuda.is_available()` (para o YOLO) em vez de assumir — são runtimes diferentes.
- **Depois da GPU, o gargalo mudou de dono:** o MediaPipe virou a etapa mais cara do frame (46,4 ms, ~48%), e ele roda **por pessoa** — numa sala cheia é ele, não o YOLO, que dói.
- Atenção ao desempenho: o gargalo real não é a CPU, é a **RAM de 7,7 GB** com YOLO + MediaPipe + insightface já carregados. Por isso o modelo mais leve (yolov8n), resolução fixa em 640×480, e transcrição em **processo separado, depois da aula** — nunca disputando memória com a visão durante a captura. Revisitar quando a C920S chegar.

**Fluxo de dados:**
- Câmera → nosso código → SQLite (fonte principal para o site) + MQTT (tempo real durante a aula).
- O site consome o SQLite diretamente. O MQTT é gerenciado pelo próprio usuário do projeto.

**NUNCA copiar o `cupcam.db` na mão (regra descoberta na marra em 27/07/2026):**
- O banco roda em **modo WAL**, então o que foi gravado há pouco ainda vive no `cupcam.db-wal` até um checkpoint integrá-lo ao `.db`. Copiar só o `cupcam.db` (`copy`, `Move-Item`, arrastar no Explorer) **deixa esses dados para trás**; juntar um `.db` de um instante com um `-wal` de outro gera um arquivo inconsistente.
- Foi exatamente assim que o banco corrompeu em 27/07/2026: a tabela `insights` ficou ilegível (`database disk image is malformed`) e turmas apareciam e sumiam entre duas leituras — não era o banco se degradando, eram leituras de arquivos diferentes. Reproduzido em teste: copiar o `.db` sozinho de um banco WAL ativo perdeu 500 linhas commitadas e a tabela inteira sumiu.
- **Para fazer backup, use `py tools/backup_banco.py`** — copia pelo próprio SQLite (`Connection.backup()`), com as travas certas, incluindo o que está no `-wal`. Funciona com a câmera e a API rodando, confere `integrity_check` no resultado e nunca sobrescreve um arquivo existente.
- Para recuperar um banco já corrompido: `py tools/recuperar_banco.py` (monta um arquivo novo ao lado, sem tocar no original). A troca é manual e **só com a API desligada**.
- Sempre acessar o banco por `with get_connection() as conn:` — o context manager commita e **fecha** a conexão. Um handle aberto trava rename/delete do arquivo no Windows e adia o checkpoint do `-wal`.

**Seleção de turma (automática):**
- O `config.py` terá apenas o ID fixo da sala (cada câmera fica fisicamente em uma sala).
- A escola cadastra no banco a grade horária: sala + dia + horário = turma.
- O sistema cruza sala + horário atual para detectar a turma automaticamente — zero interação do professor.

**Chamada automática:**
- Reconhecimento facial via `insightface` (detecção + embeddings, back-end `onnxruntime`) + banco de faces cadastradas pela escola (foto + RA + turma). `deepface` foi descartado por travar no Python 3.14 (dependência de `tensorflow`/`dlib`); `insightface` foi validado e instalado em 01/07/2026.
- Schema SQLite implementado em `cupcam/persistencia/banco.py`: `turmas`, `alunos`, `faces_cadastradas` (só o embedding, nunca a foto), `sessoes`, `chamada`.
- Ao iniciar uma sessão, todos os alunos da turma já entram na `chamada` como `presente=0` (ausente por padrão) — quem é reconhecido durante a aula vira `presente=1`. Isso deixa "faltou" explícito em vez de depender da ausência de um registro.
- O sistema identifica quem está presente e registra no SQLite (`detectado_automaticamente`/`presente`). Professor confirma pelo site (`confirmado_professor`) — a tela "Chamada" do Figma foi recebida em 02/07/2026 e confirmada como responsabilidade de outro repositório/time; o CUPCAM só precisa alimentar o SQLite corretamente.
- Cadastro/gestão de turma e aluno tem dois caminhos coexistentes (Fase 7, 06/07/2026): manual via `tools/cadastrar_turma.py`, `tools/cadastrar_aluno.py`, `tools/mudar_turma.py` e `tools/deletar_aluno.py` (prompts interativos, inalterado); e automático via a pasta `entrada/` na raiz (gitignorada, criada sozinha em tempo de execução) — arquivo `.json` (par `.json`+foto no caso de aluno) numa das 4 subpastas (`cadastrar_turma/`, `cadastrar_aluno/`, `mudar_turma/`, `deletar_aluno/`) é processado sozinho por `cupcam.main` a cada `INTERVALO_VERIFICACAO_ENTRADA_SEGUNDOS` (10s, `config.py`), via `cupcam/gestao/entrada.py:processar_entrada()`. Sucesso move o `.json` pra `entrada/processados/`; erro move pra `entrada/erros/` com um `.txt` do lado explicando o motivo. Foto é sempre deletada depois de gerar o embedding, sucesso ou erro — nunca arquivada. `deletar_aluno` com histórico de presença exige `"confirmar_historico": true` explícito no `.json`, mesmo pelo caminho automático — nunca apaga histórico sem confirmação. A lógica de negócio de ambos os caminhos é compartilhada em `cupcam/gestao/turmas.py` e `cupcam/gestao/alunos.py` (testada em `tests/test_gestao_*.py`/`tests/test_entrada.py`); `tools/*.py` viraram wrappers finos só com `input()`/`print()`. Uma API formal pro site (outro repositório) integrar diretamente é decisão futura, adiada deliberadamente ("opção 2") até o projeto avançar mais — ver `project_status_fase07` na memória.

**Classificação de comportamento (modelo treinado):**
- Abordagem: scikit-learn treinado com exemplos reais gravados pelo usuário.
- Classes: "atento", "desatento", "usando celular" (expansível no futuro).
- Fluxo: script de coleta grava landmarks em CSV → script de treino gera `models/body_language.pkl` → sistema principal usa o .pkl em tempo real.
- Por pessoa: YOLOv8 detecta cada pessoa → MediaPipe Holistic extrai landmarks → modelo classifica → sistema agrega resultado da turma coletivamente.
- Razão da escolha: heurística fixa teria implicações psicológicas ao definir arbitrariamente o que é desatenção.

**Estrutura de pastas aprovada:**
```
Cupcam/
  cupcam/         ← sistema principal (main.py, config.py + subpastas)
  models/         ← body_language_pose.pkl (gerado pelos tools), yolov8n.pt, holistic_landmarker.task
  tools/          ← collect_data.py, train_model.py, coords_pose*.csv (um arquivo por coletor)
  tests/          ← testes automatizados (pytest), um arquivo test_*.py por módulo testado
```
Cada subpasta de `cupcam/` tem seu próprio `__init__.py`.  
`tools/` é completamente separado de `cupcam/` — o sistema principal nunca depende dos scripts de coleta/treino, apenas lê o `.pkl` final.  
`tests/` importa de `cupcam/` para testá-lo (mão única: testes dependem do sistema, nunca o contrário).

**Fases do projeto:**
1. Captura + config + camada de visão completa + tools de coleta e treino
2. Interpretação comportamental + inteligência analítica (engajamento)
3. Eventos + chamada inteligente
4. Comunicação MQTT + persistência SQLite
5. Visualização de debug + README + verificação dos critérios de aceitação
6. Robustez e confiabilidade operacional — resiliência a falha por frame (um erro isolado no processamento de um frame não pode derrubar a sessão inteira, parando de gravar chamada/engajamento pro resto da aula); atualização do roster de reconhecimento facial durante a sessão (hoje `Reconhecedor` carrega uma vez só no início — aluno cadastrado/movido de turma no meio da aula não é reconhecido até reiniciar); log persistente (hoje só `print()` no terminal — sem rastro investigável depois do fato, o que não combina com o objetivo de rodar sem supervisão humana); calibração real do limiar de similaridade facial (`LIMIAR_SIMILARIDADE_ROSTO`) validando tanto reconhecimento correto quanto rejeição de pessoa não cadastrada (precisa de um segundo aluno de teste).
7. Automação de ponta a ponta (era a Fase 6 até 03/07/2026, renumerada pra abrir espaço pra Fase 6 de robustez) — scripts manuais em `tools/` (`cadastrar_turma.py`, `cadastrar_aluno.py`, `mudar_turma.py`, `deletar_aluno.py`, `collect_data.py`, `train_model.py`) são conveniências de desenvolvimento/teste, não a versão final. Objetivo: um projeto decente, onde a escola/professor nunca precisa rodar script nenhum no dia a dia — cadastro, chamada, coleta e qualquer outra operação de uso real acontecem via o site (fora deste repositório) ou de forma totalmente automática pelo próprio `cupcam/main.py`.
8. Painel visual + insights (definida em 10/07/2026) — painel OpenCV completo em `cupcam/visualizacao/painel.py` (vídeo + demarcações + contagens + barras de engajamento + chamada N/M + FPS real + modo calibração de similaridade facial via `MODO_CALIBRACAO` em `config.py`), e insights pós-sessão em `cupcam/analytics/insights.py` gravados na tabela `insights` do SQLite pro site (outro repositório) exibir ao professor: `resumo_sessao`, `queda_atencao`, `recomendacao`, `presenca_padrao` (único com RA — só presença), `comparativo_sessoes`. Decisão explícita: NÃO construir dashboard web neste repositório — o site do outro time é quem mostra as coisas pro professor; o CUPCAM entrega o dado pronto no banco.

**Pendências por fase:**
- Fase 1: ✅ concluída — Mosquitto instalado e funcionando como serviço do Windows; bug de falha silenciosa da câmera (`isOpened()` não verificado) corrigido em 03/07/2026
- Fase 2: ✅ implementada e validada com câmera real (02/07/2026); revisão de bugs em 03/07/2026 não encontrou problema — falta rodada de coleta de dados mais variada (múltiplas sessões) pra melhorar generalização; não bloqueia avanço
- Fase 3: ✅ implementada, testada e validada ao vivo com câmera real (03/07/2026 — aluno cadastrado reconhecido e marcado presente); bug de timestamp em UTC corrigido — falta calibrar `LIMIAR_SIMILARIDADE_ROSTO` com um segundo aluno de teste (ver Fase 6)
- Fase 4: ✅ implementada, testada e validada ao vivo (03/07/2026) — MQTT + persistência de engajamento no SQLite; dois bugs corrigidos (timestamp em UTC, flood de mensagens MQTT do evento de celular)
- Fase 5: ✅ implementada e testada (03/07/2026) — visualização de debug opcional, avisos de terceiros suprimidos no terminal, README revisado, critérios de aceitação verificados; revisão de bugs não encontrou problema
- Fase 6: ✅ concluída (11/07/2026) — itens 1 (resiliência a falha por frame), 2 (roster dinâmico, com fix de `marcar_presenca` no caminho) e 3 (log persistente, `cupcam.log`) concluídos em 06/07; item 4 (calibração do limiar facial) fechado em 11/07 com teste presencial: desconhecido ~0.40 (rejeitado), cadastrado entre 0.67 (ao vivo) e 0.85 (foto boa) — `LIMIAR_SIMILARIDADE_ROSTO = 0.55` (meio entre pior genuíno e impostor), `MODO_CALIBRACAO` desligado. Bônus: a resiliência do item 1 foi validada de graça quando dois processos disputaram a câmera — o perdedor encerrou a sessão limpo sozinho
- Fase 7: 🔲 em andamento (06/07/2026) — opção 1 (automação via pasta `entrada/`, sem API) ✅ concluída, testada e validada ao vivo; opção 2 (API formal pro site integrar diretamente) é decisão futura, deliberadamente adiada até o projeto avançar mais
- Fase 8: ✅ concluída e validada ao vivo (10-11/07/2026, 152 testes) — painel visual completo + insights no SQLite; dois bugs pré-existentes corrigidos no caminho (`cadastrar_turma` agora valida HH:MM, rejeita turma cruzando a meia-noite e normaliza hora sem zero à esquerda — `9:00` gravado como texto era invisível pra `buscar_turma_atual`, que compara horário como string; visto num banco real). Validação ao vivo em 11/07 (sessão 6): chamada automática com 2 alunos (ambos `presente=1`), engajamento por segundo, insights no encerramento, FPS 8–10 no painel. Travamento de FPS ~1 diagnosticado por profiling e corrigido em `reconhecedor.py`: `FaceAnalysis` carregava os 5 modelos do buffalo_l e rodava 3 inúteis por rosto (landmarks 3D/2D, gênero/idade) = 2.1s por ciclo de reconhecimento; com `allowed_modules=["detection", "recognition"]` + `det_size=(320, 320)` caiu pra ~0.3–0.5s, mesma similaridade. Revisitar `det_size` com a C920S (aluno distante = recorte pequeno, pode exigir 640). Teste multi-pessoa foi superficial (foto na tela é pequena pro YOLO, média ~1.1 pessoa/frame) — validação multi-pessoa real fica pro cenário com a C920S. Versão do scikit-learn alinhada em 10/07/2026 (1.8.0 → 1.9.0, mesma do `.pkl` — suíte sem warnings)

**Condições de parada — PARE e pergunte antes de:**
- Usar dado individual de forma que possa prejudicar, punir ou pressionar alunos ou professores.
- Persistir qualquer imagem além das duas já autorizadas — a miniatura de identificação do aluno e a imagem do quadro no modo Lousa (ver Privacidade). Fora desses dois casos, frames de vídeo e foto original em tamanho cheio continuam proibidos.
- Persistir áudio além do necessário pra transcrever, ou expor transcrição a quem não é o professor.
- Afrouxar qualquer trava do material pro aluno (ver Privacidade): fazer a ferramenta chamar IA, esconder aula sem registro, buscar mais aulas pra trás pra "completar" o material, ou deixar o modelo preencher assunto que não está nos registros. É o único artefato que vai pro aluno — o erro aqui não volta pra ninguém corrigir.
- Adicionar dependência fora da lista aprovada sem avisar.
- Iniciar dashboard, app, IoT, nuvem ou qualquer item de escalabilidade futura.
- Criar arquivos fora de `cupcam/`, `models/` ou `tools/`, apagar arquivos ou mudar estrutura de pastas.
- Copiar, mover, renomear ou substituir o `cupcam.db` — ver a regra do modo WAL acima. Trocar o arquivo exige a API e a câmera desligadas, e backup por `tools/backup_banco.py`, nunca por cópia manual.
