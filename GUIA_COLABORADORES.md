# CUPCAM — Guia para quem está vendo o projeto pela primeira vez

Esse guia é uma visita guiada, pensada pra quem nunca mexeu no CUPCAM antes. Ele não substitui o [`README.md`](README.md) (que é a referência técnica completa, sempre atualizada) — é um ponto de partida mais explicado, pra você entender o que está testando antes de ir direto pros comandos.

## O que é o CUPCAM?

Um sistema de visão computacional pra sala de aula: uma câmera capta o vídeo, o CUPCAM detecta quem está na sala, classifica o comportamento de cada pessoa (atento / desatento / usando celular) e gera um indicador **coletivo e anônimo** de engajamento da turma — nunca um "boletim" individual de comportamento. Separadamente, ele também reconhece rostos cadastrados pra fazer chamada automática (isso sim é individual, porque é uma informação legítima — presença — que já existiria de qualquer forma). Nenhuma imagem, frame ou vídeo é salvo em disco em nenhum momento — só números (coordenadas de landmarks e embeddings faciais).

Se quiser entender a filosofia de privacidade por trás disso com mais profundidade, o [`CLAUDE.md`](CLAUDE.md) (seção "Privacidade") tem as regras completas que guiaram cada decisão do projeto.

## Antes de começar

Você vai precisar de:
- Windows com **Python 3.10 ou superior**.
- Uma webcam (a do seu notebook já serve pra testar).
- ~10 minutos pra instalar tudo na primeira vez (os modelos de IA — YOLO, MediaPipe — já vêm prontos no repositório, não precisa baixar nada à parte).

## Passo a passo pra rodar na sua máquina

Isso é a versão resumida — o [`README.md`](README.md) tem o passo a passo completo com todos os comandos, tabela de "problemas comuns", etc. Aqui vai o essencial:

1. **Baixe o projeto**: `git clone <url-do-repositorio>` e entre na pasta.
2. **Confira o Python**: rode `py --version` no terminal. Se não reconhecer, reinstale o Python marcando "Add to PATH". **Importante:** neste projeto sempre use `py`, nunca `python` sozinho — no Windows, `python` sem instalação correta pode abrir a Microsoft Store em vez de rodar o Python de verdade.
3. **Instale as bibliotecas**: `py -m pip install opencv-python "mediapipe>=0.10.14" ultralytics numpy scikit-learn pandas pytest insightface onnxruntime paho-mqtt`.
4. **(Opcional) Mosquitto**: é o broker MQTT pro tempo real. Sem ele instalado, o sistema roda normal — só não publica em tempo real, tudo continua sendo salvo no banco. Não é bloqueante pra testar.
5. **Rode os testes automatizados primeiro** — não precisa de câmera nenhuma:
   ```
   py -m pytest -v
   ```
   Se isso passar (151 testes, no momento em que este guia foi escrito), seu ambiente está configurado corretamente. É o jeito mais rápido de confirmar que não esqueceu nenhuma biblioteca antes de tentar com a câmera de verdade.
6. **Rode o sistema de verdade**:
   ```
   py -m cupcam.main
   ```
   Vai aparecer um resumo da turma se atualizando no terminal a cada segundo. `Ctrl+C` encerra.

## O que cada parte do projeto faz (tour guiado)

O CUPCAM foi construído em fases, cada uma resolvendo um problema específico:

- **Captura e visão** — a câmera lê o vídeo, o YOLOv8 detecta pessoas e celulares no quadro, e o MediaPipe extrai os pontos do corpo (landmarks) de cada pessoa detectada.
- **Comportamento** (`cupcam/analytics/`) — um modelo treinado (scikit-learn) classifica cada pessoa como atenta/desatenta/usando celular a partir dos landmarks, e um agregador resume isso numa porcentagem coletiva da turma, numa janela de 5 segundos.
- **Chamada automática** (`cupcam/reconhecimento/`) — reconhecimento facial via `insightface` compara cada rosto detectado contra os embeddings cadastrados da turma e marca presença no banco. A foto usada no cadastro nunca é salva — só o embedding (um vetor de números, que não dá pra transformar de volta numa imagem).
- **Tempo real e persistência** (`cupcam/comunicacao/`, `cupcam/persistencia/`) — tudo é gravado num banco SQLite local (`cupcam.db`) e, se o Mosquitto estiver rodando, também publicado em tempo real via MQTT pro site consumir.
- **Robustez** — o sistema é resistente a falha: um erro processando um frame não derruba a sessão inteira, tudo fica registrado num log persistente (`cupcam.log`), e o cadastro de aluno feito no meio de uma aula já é reconhecido sem precisar reiniciar.
- **Automação** (`cupcam/gestao/`, pasta `entrada/`) — cadastro de turma/aluno pode ser feito de dois jeitos: rodando um comando manual (`tools/cadastrar_*.py`, com perguntas no terminal) ou largando um arquivo na pasta `entrada/` e deixando o sistema processar sozinho, sem ninguém digitar nada.
- **Painel e insights** (`cupcam/visualizacao/`, `cupcam/analytics/insights.py`) — o painel visual opcional mostra tudo ao vivo numa janela (caixas, contagens, engajamento, chamada, FPS), e ao fim de cada sessão o sistema grava na tabela `insights` do banco os resumos prontos pro site exibir ao professor (resumo da aula, quedas de atenção, recomendações, padrão de presença, comparativo entre aulas).

## Como testar de verdade

Um roteiro sugerido, do mais simples ao mais completo:

- [ ] `py -m pytest -v` — confirma que o ambiente está OK, sem precisar de câmera.
- [ ] `py -m cupcam.main` com sua webcam — veja o resumo de engajamento atualizando no terminal.
- [ ] (Opcional) Ative o painel visual: mude `MOSTRAR_DEBUG = False` pra `True` em `cupcam/config.py` e rode de novo — abre uma janela com o vídeo (caixas coloridas por comportamento) e uma barra lateral com contagens, barras de engajamento, chamada e FPS. Tecla `q` encerra.
- [ ] (Opcional) Cadastre uma turma e um aluno de teste (`py -m tools.cadastrar_turma` e `py -m tools.cadastrar_aluno`) e veja a chamada automática funcionando.
- [ ] (Opcional) Teste o cadastro automático: em vez do comando acima, monte um arquivo `.json` e largue em `entrada/cadastrar_turma/` — veja o `cupcam.main` processar sozinho em até 10 segundos. O `README.md` (seção "Fase 7") tem o formato exato de cada tipo de arquivo.

## Quer ajudar a melhorar o modelo de comportamento?

O modelo que classifica atento/desatento/usando celular aprende a partir de exemplos gravados com `py -m tools.collect_data`. Quanto mais variados os exemplos, melhor ele generaliza pra situações diferentes das que já foram gravadas. Se você for coletar dados, tente variar entre sessões:
- Horário do dia / iluminação (manhã, tarde, luz natural vs artificial).
- Distância e ângulo da câmera em relação a você.
- Fundo/cenário atrás de você.
- Se possível, mais de uma pessoa coletando (o script já pergunta seu nome e combina tudo automaticamente com `py -m tools.train_model`, sem conflito entre coletores).

Suas sessões se somam às já existentes — não sobrescrevem nada. Depois de coletar, rode `py -m tools.train_model` pra treinar de novo com o dataset combinado.

## Automação: dado cadastrado já é usado sozinho, sem conferência manual

Esse é o núcleo do que "automatizar" significa neste projeto: depois que uma turma e seus alunos estão cadastrados (por qualquer um dos dois caminhos — manual ou pela pasta `entrada/`), o `cupcam.main` **usa esses dados sozinho, sem nenhum passo de conferência ou aprovação no meio**:

- A cada execução, ele cruza a sala configurada com o dia/horário atual e já sabe qual é a turma certa — ninguém precisa "selecionar" turma nenhuma na tela.
- O reconhecimento facial já busca os alunos certos daquela turma automaticamente, e recarrega essa lista a cada poucos segundos durante a aula — então um aluno cadastrado ou movido de turma **no meio da sessão** já é reconhecido, sem precisar reiniciar nada nem confirmar de novo.
- Isso vale igual pro cadastro manual (`tools/cadastrar_*.py`) e pro automático (arquivo em `entrada/`) — uma vez que o dado está gravado no banco, ele é considerado válido no próximo ciclo. Não existe uma etapa de "revisar e aprovar" no meio do caminho.

## Rodando sem precisar ficar de olho (automação operacional)

Se quiser que o CUPCAM inicie sozinho quando o PC ligar e se recupere sozinho se travar (sem precisar abrir terminal no dia a dia):

1. Use `iniciar_automatico.bat` (na raiz do projeto) em vez de `iniciar.bat` — ele reinicia o `cupcam.main` sozinho sempre que ele terminar por qualquer motivo, com uma pausa de ~30s entre tentativas (registrado em `reinicios_automaticos.log`).
2. Pra rodar automaticamente ao ligar o PC, registre no Agendador de Tarefas do Windows:
   - Abra "Agendador de Tarefas" (pesquise no menu Iniciar).
   - "Ação" → "Criar Tarefa Básica".
   - Nome: algo como "CUPCAM - Início Automático".
   - Disparador: "Ao fazer logon".
   - Ação: "Iniciar um programa" → selecione o `iniciar_automatico.bat` (caminho completo dentro da pasta do projeto).
   - Concluir.

**Importante:** essa versão automática não para com um `Ctrl+C` simples — como ela reinicia sozinha, você precisa fechar a janela do terminal de vez, ou desativar a tarefa no Agendador. É o preço de rodar sem supervisão — pra testar manualmente com controle total, continue usando `iniciar.bat` ou `py -m cupcam.main` direto.

## Onde saber mais

- [`README.md`](README.md) — referência técnica completa: todos os comandos, arquitetura, cada fase em detalhe, critérios de aceitação, o que falta fazer.
- [`CLAUDE.md`](CLAUDE.md) — regras de privacidade e decisões de arquitetura do projeto.

## Dúvidas?

Fale direto comigo nessa merda, ou leia o read.me porra. OU PERGUNTA PRO CLAUDE TAMBEM CARALHO !!!!!!!!!!!!!
