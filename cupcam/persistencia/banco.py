import contextlib
import contextvars
import datetime
import json
import os
import sqlite3

from cupcam.config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS turmas (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    nome        TEXT NOT NULL,
    sala_id     TEXT NOT NULL
);

-- O indice UNIQUE de turmas.nome NAO mora aqui de proposito: o SCHEMA roda em
-- TODO boot, e num banco que ja tem nome repetido o CREATE UNIQUE INDEX estoura
-- e trava o sistema inteiro de iniciar. Ele e' criado por
-- _migrar_unique_nome_da_turma, que confere antes. Ver a docstring de la'.

-- `cor` e' opcional (NULL = materia sem cor, mostrada sem grifo na grade) e
-- puramente visual: guarda o ID de uma paleta fixa definida no site, nunca um
-- valor CSS livre. Nenhuma logica de visao/chamada/insights le esta coluna.
CREATE TABLE IF NOT EXISTS materias (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    cor  TEXT
);

CREATE TABLE IF NOT EXISTS aulas (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    turma_id    INTEGER NOT NULL REFERENCES turmas(id),
    dia_semana  INTEGER NOT NULL,
    hora_inicio TEXT NOT NULL,
    hora_fim    TEXT NOT NULL,
    materia_id  INTEGER REFERENCES materias(id),
    plano       TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS alunos (
    ra          TEXT PRIMARY KEY,
    nome        TEXT NOT NULL,
    turma_id    INTEGER NOT NULL REFERENCES turmas(id)
);

CREATE TABLE IF NOT EXISTS faces_cadastradas (
    aluno_ra    TEXT PRIMARY KEY REFERENCES alunos(ra),
    embedding   BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS sessoes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    turma_id     INTEGER NOT NULL REFERENCES turmas(id),
    aula_id      INTEGER REFERENCES aulas(id),
    iniciada_em  TEXT NOT NULL,
    encerrada_em TEXT
);

CREATE TABLE IF NOT EXISTS chamada (
    id                          INTEGER PRIMARY KEY AUTOINCREMENT,
    sessao_id                   INTEGER NOT NULL REFERENCES sessoes(id),
    aluno_ra                    TEXT NOT NULL REFERENCES alunos(ra),
    detectado_automaticamente   INTEGER NOT NULL DEFAULT 0,
    presente                    INTEGER NOT NULL DEFAULT 0,
    confirmado_professor        INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS engajamento (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    sala_id                 TEXT NOT NULL,
    registrado_em           TEXT NOT NULL,
    media_pessoas_por_frame REAL NOT NULL,
    percentuais_json        TEXT NOT NULL
);

-- Insights sao os resumos/recomendacoes que o site mostra ao professor depois
-- da aula (Fase 8). Guardamos o resultado ja calculado como JSON pra o site so
-- ler e exibir, sem recalcular nada. Cada linha e' um "tipo" de insight de uma
-- sessao (resumo_sessao, queda_atencao, recomendacao, presenca_padrao, ...).
--
-- CREATE TABLE IF NOT EXISTS: o banco que ja existe na maquina do usuario ganha
-- essa tabela sozinho na proxima inicializar_banco(), sem precisar de migracao
-- manual — as outras tabelas que ja estao la nao sao tocadas.
CREATE TABLE IF NOT EXISTS insights (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    sala_id      TEXT NOT NULL,
    sessao_id    INTEGER REFERENCES sessoes(id),
    tipo         TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    gerado_em    TEXT NOT NULL
);

-- Periodos em que cada modo da camera esteve ativo durante uma sessao
-- (aula/descanso/prova — ver cupcam/modos.py). Existe pra o relatorio poder
-- dizer "das 14h as 14h30 a turma estava em Descanso" em vez de mostrar um vao
-- sem engajamento e sem explicacao: fora do modo Aula nao ha classificacao de
-- pose, entao aquele trecho da aula simplesmente nao tem dado de atencao.
--
-- `encerrado_em` fica NULL no periodo corrente e e' preenchido quando o modo
-- muda ou a sessao termina. Nao guarda nada por aluno — modo e' estado da
-- captura, nao de pessoa.
CREATE TABLE IF NOT EXISTS sessao_modos (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    sessao_id    INTEGER NOT NULL REFERENCES sessoes(id),
    modo         TEXT NOT NULL,
    iniciado_em  TEXT NOT NULL,
    encerrado_em TEXT
);

-- Transcricao da fala do PROFESSOR numa sessao (ver docs/superpowers/specs/
-- 2026-07-29-audio-transcricao-e-chat-design.md). Nao guarda RA nem nome de
-- aluno: nada individual entra aqui.
--
-- `expira_em` e' coluna e nao regra escondida no codigo pra "por que isso ainda
-- existe?" se responder com um SELECT. Retencao decidida pelo usuario: 60 dias.
-- Passado o prazo fica so' o que o professor revisou (resumo, conteudo dado),
-- nunca o texto cru — texto cru guardado pra sempre e' o que viabilizaria usar
-- isto pra avaliar desempenho docente, o que o CLAUDE.md proibe.
CREATE TABLE IF NOT EXISTS transcricoes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    sessao_id    INTEGER NOT NULL REFERENCES sessoes(id),
    texto        TEXT NOT NULL,
    modelo       TEXT NOT NULL,
    duracao_seg  INTEGER,
    gerada_em    TEXT NOT NULL,
    expira_em    TEXT NOT NULL,
    -- 'transcrevendo' | 'pronta' | 'falhou'. A linha nasce em 'transcrevendo'
    -- pra tela distinguir "processando" de "esta aula nao teve audio" — antes,
    -- a ausencia da linha significava os dois.
    estado       TEXT NOT NULL DEFAULT 'pronta',
    -- Motivo da falha, lido pelo professor na tela horas depois. NULL quando
    -- nao houve falha.
    erro         TEXT,
    -- Instante em que o microfone abriu. E' a ancora que converte o tempo
    -- relativo dos trechos ("segundo 40") em horario de relogio, pra cruzar a
    -- fala do professor com a atencao da turma. NULL nas transcricoes gravadas
    -- antes desta coluna existir: ali o cruzamento simplesmente nao e' possivel.
    gravacao_iniciada_em TEXT
);

-- Trechos com tempo. Existem desde a primeira versao mesmo sem consumidor: sao
-- eles que vao permitir dizer "a turma travou quando voce explicava mitose",
-- cruzando segundo_inicio com o minuto do engajamento. Sem gravar agora, a
-- feature depois exigiria re-transcrever — e o audio ja foi apagado.
CREATE TABLE IF NOT EXISTS transcricao_trechos (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    transcricao_id  INTEGER NOT NULL REFERENCES transcricoes(id),
    segundo_inicio  INTEGER NOT NULL,
    segundo_fim     INTEGER NOT NULL,
    texto           TEXT NOT NULL
);

-- Conversas do Cup AI (assistente do professor). Uma conversa e' uma thread de
-- perguntas e respostas; os ANEXOS nao sao persistidos aqui — vivem na tela
-- enquanto a conversa esta aberta, do mesmo jeito que a foto original do aluno
-- nunca e' guardada.
--
-- Nenhuma coluna de aluno de proposito: o assistente conversa sobre a aula, e
-- comportamento e' sempre coletivo (regra do CLAUDE.md).
CREATE TABLE IF NOT EXISTS conversas (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    titulo        TEXT NOT NULL,
    criada_em     TEXT NOT NULL,
    atualizada_em TEXT NOT NULL
);

-- `papel` e' 'professor' ou 'assistente' — quem escreveu a mensagem. O historico
-- enviado ao modelo e' cortado na leitura (janela deslizante), nao aqui: apagar
-- mensagem antiga tiraria do professor o registro do que ele ja perguntou.
-- `anexos` guarda so' o ROTULO do que foi enviado ("prova.pdf", "Aula 31/07"),
-- separado por " | ", nunca o conteudo. E' o suficiente pro professor lembrar o
-- que mandou ao reabrir a conversa, e mantem a regra do projeto de nunca
-- persistir o arquivo em si. NULL nas mensagens sem anexo e nas antigas.
CREATE TABLE IF NOT EXISTS conversa_mensagens (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    conversa_id INTEGER NOT NULL REFERENCES conversas(id),
    papel       TEXT NOT NULL,
    texto       TEXT NOT NULL,
    criada_em   TEXT NOT NULL,
    anexos      TEXT,
    -- lista de exercicios que esta resposta montou (27/09/2026); NULL nas demais
    lista_exercicios_id INTEGER,
    -- planos de aula que esta resposta montou (29/09/2026): JSON [id, ...]
    plano_de_aula_ids TEXT
);

-- Quadro capturado no modo Lousa: a foto do que o professor escreveu, e o
-- texto que o Gemini leu dela.
--
-- Esta e' a UNICA tabela do projeto que guarda frame de video, e existe por
-- decisao explicita do usuario em 04/08/2026 (ver a secao Privacidade do
-- CLAUDE.md). O que a torna aceitavel: o alvo e' CONTEUDO que o professor
-- escreveu, nao pessoa — mesma natureza da transcricao da fala dele. So' grava
-- por acao explicita dele, nunca automaticamente, e nao guarda RA nem nome de
-- aluno.
--
-- `expira_em` e' coluna e nao regra escondida no codigo, pelo mesmo motivo de
-- transcricoes: "por que esta imagem ainda existe?" se responde com um SELECT.
-- Prazo de 60 dias, o mesmo da transcricao.
--
-- `imagem` e' BLOB (JPEG) e nao caminho de arquivo: um WAV orfao so' ocupa
-- disco, mas um JPEG de sala de aula largado na pasta e' justamente o que a
-- regra de privacidade nao quer. No banco, ele sai junto com a linha quando o
-- prazo vence.
CREATE TABLE IF NOT EXISTS lousas (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    sessao_id    INTEGER NOT NULL REFERENCES sessoes(id),
    imagem       BLOB NOT NULL,
    -- NULL enquanto o Gemini nao leu. A tela distingue "lendo" de "quadro em
    -- branco" pelo `estado`, nunca pela ausencia de texto.
    texto        TEXT,
    modelo       TEXT,
    -- 'lendo' | 'pronta' | 'falhou', mesmo vocabulario de transcricoes.
    estado       TEXT NOT NULL DEFAULT 'lendo',
    -- Motivo da falha, lido pelo professor na tela. NULL quando nao houve.
    erro         TEXT,
    capturada_em TEXT NOT NULL,
    expira_em    TEXT NOT NULL
);

-- Conteudo ensinado numa aula: o que foi dado, resumido, e ate onde a aula foi.
-- E' a fundacao das features D ("onde parei nesta turma?"), I (diario de classe)
-- e E (material pro aluno que faltou) — nenhuma delas tem de onde ler sem isto.
--
-- SEM `expira_em`, e e' a unica tabela derivada de audio assim. Deliberado: os
-- 60 dias de `transcricoes` protegem a FALA CRUA do professor, que e' o dado
-- que uma direcao usaria pra vigiar. Topicos e resumo do conteudo dado sao
-- outra natureza — e' o que qualquer diario de classe registra, e escola guarda
-- diario por anos. O CLAUDE.md ja preve a separacao: "passado o prazo fica so'
-- o que o professor revisou (resumo, conteudo dado), nunca o texto cru".
--
-- Uma linha por sessao, garantida pelo indice unico criado logo apos esta
-- tabela (ver a nota la' pro porque de nao bastar a checagem em Python).
--
-- `topicos_json` e' JSON e nao tabela filha: lista curta, sempre lida junto com
-- o resumo, nunca consultada isolada — mesmo criterio de insights.payload_json.
--
-- Defaults vazios em vez de NULL: aula sem fonte nasce com a linha existindo e
-- os campos vazios, entao quem le nunca precisa distinguir NULL de "" — a
-- coluna `fonte` ja carrega essa informacao.
--
-- Nenhuma coluna de aluno, pela mesma regra de transcricoes e lousas.
CREATE TABLE IF NOT EXISTS conteudos_aula (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    sessao_id    INTEGER NOT NULL REFERENCES sessoes(id),
    topicos_json TEXT NOT NULL DEFAULT '[]',
    resumo       TEXT NOT NULL DEFAULT '',
    ate_onde     TEXT NOT NULL DEFAULT '',
    -- 'transcricao' | 'lousa' | 'transcricao+lousa' | 'nenhuma'
    fonte        TEXT NOT NULL,
    modelo       TEXT,
    gerado_em    TEXT NOT NULL,
    -- NULL = nunca editado, a geracao automatica pode substituir.
    -- Preenchido = o professor corrigiu, e a IA nao toca mais.
    editado_em   TEXT
);

-- Uma linha por sessao, garantido pelo BANCO e nao so' pela checagem em
-- Python: `pos_sessao` roda em processo SEPARADO (subprocess.Popen em
-- main.py) e pode chamar registrar_conteudo no mesmo instante que o
-- `finally` do main. Dois processos passariam pelo SELECT antes de qualquer
-- INSERT commitar, e gravariam duas linhas pra mesma aula.
--
-- Indice unico em vez de UNIQUE na coluna: o CREATE TABLE ja rodou nas
-- maquinas que atualizaram, e o SQLite nao adiciona constraint depois. O
-- indice e' criado do mesmo jeito nas duas situacoes.
CREATE UNIQUE INDEX IF NOT EXISTS idx_conteudos_aula_sessao
    ON conteudos_aula (sessao_id);

-- Anexo de material didatico de uma aula da grade: o slide, o PDF de
-- exercicio, a imagem que o professor leva pra sala.
--
-- Tabela separada, e nao coluna BLOB em `aulas`, por causa da agenda: ela le'
-- a grade inteira da semana a cada abertura da tela. Com o BLOB em `aulas`,
-- todo SELECT da grade arrastaria ate' 10 MB por linha so' pra mostrar o NOME
-- do arquivo. Separado, a grade faz JOIN barato pelos metadados e o binario
-- so' sai do banco quando alguem baixa de fato.
--
-- SEM `expira_em`, ao contrario de `lousas` e `transcricoes`. Deliberado, e
-- pela mesma logica ja' escrita em `conteudos_aula`: os 60 dias protegem dado
-- captado por sensor (rosto, fala crua). Isto aqui e' material do PROPRIO
-- professor, que ele mesmo anexou — apagar sozinho seria perder o trabalho
-- dele. Ele remove quando quiser, pelo DELETE da rota.
--
-- `tamanho` e' guardado apesar de derivavel de length(conteudo): evita
-- carregar o BLOB inteiro na memoria so' pra escrever "2,4 MB" na tela.
-- Como agenda_anexos: o material e' UM ARQUIVO OU UM LINK, nunca os dois
-- (29/08/2026). O CHECK e' o que sustenta o "ou" — sem ele nada impediria uma
-- linha com os dois preenchidos, e a tela nao saberia o que abrir no clique.
-- `data` e' o ENCONTRO que este anexo acompanha ("AAAA-MM-DD"), nao a aula da
-- grade (01/09/2026). Ver o comentario de `aula_conteudos` logo abaixo: a mesma
-- razao vale aqui, e o par (aula_id, data) e' o que permite que a prova anexada
-- numa terca nao apareca em todas as tercas do semestre.
CREATE TABLE IF NOT EXISTS aula_anexos (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    aula_id    INTEGER NOT NULL REFERENCES aulas(id) ON DELETE CASCADE,
    data       TEXT NOT NULL DEFAULT '',
    nome       TEXT NOT NULL,
    tipo       TEXT NOT NULL,
    tamanho    INTEGER NOT NULL,
    conteudo   BLOB,
    url        TEXT,
    enviado_em TEXT NOT NULL,
    CHECK ((conteudo IS NULL) <> (url IS NULL))
);

-- O INDICE UNICO DE aula_anexos NAO MORA AQUI, de proposito — mesma armadilha
-- do UNIQUE de turmas.nome, comentada la' em cima.
--
-- Ele e' `(aula_id, data)` desde 01/09/2026 (era so' `(aula_id)`, e por isso
-- anexar material numa terca APAGAVA o da terca anterior). Mas o SCHEMA roda em
-- TODO boot, inclusive num banco antigo cuja `aula_anexos` ainda nao tem a
-- coluna `data` — o CREATE TABLE acima e' IF NOT EXISTS e nao a acrescenta.
-- Criar o indice aqui estouraria com "no such column: data" e travaria o
-- sistema inteiro de iniciar, ANTES de a migracao ter chance de rodar.
--
-- Quem cria os dois casos e' _migrar_data_do_anexo_da_aula, que confere a
-- coluna antes.

-- Plano de aula POR ENCONTRO (01/09/2026).
--
-- POR QUE ESTA TABELA EXISTE: `aulas` e' a GRADE — "toda terca 14h tem
-- Biologia" —, uma linha so' que se repete a semana toda. O plano morava nela
-- (`aulas.plano`), entao o que o professor escrevia numa terca reaparecia em
-- todas as outras: nao era defeito de tela, era o formato do dado. Cada
-- encontro precisa do seu proprio conteudo, e encontro e' (aula da grade, data).
--
-- `aulas.plano` CONTINUA existindo e nao foi removida: o SQLite nao tem DROP
-- COLUMN limpo em versao antiga, e ela e' o que sustenta as rotas sem `data`
-- (ver gestao/planos.py) enquanto front e backend nao sobem juntos.
--
-- Sem `expira_em`, pelo mesmo motivo ja' escrito em `aula_anexos`: e' material
-- do PROPRIO professor, nao dado captado por sensor.
CREATE TABLE IF NOT EXISTS aula_conteudos (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    aula_id INTEGER NOT NULL REFERENCES aulas(id) ON DELETE CASCADE,
    data    TEXT NOT NULL,
    plano   TEXT NOT NULL DEFAULT ''
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_aula_conteudos_aula_data
    ON aula_conteudos (aula_id, data);

-- Lembretes soltos do professor pra ele mesmo. Parte do "organizador" da tela
-- Minhas Aulas.
--
-- De PROPOSITO sem prioridade, sem categoria e sem turma: qualquer uma dessas
-- transforma o campo num formulario, e formulario ninguem preenche. A decisao
-- e' do desenho da tela, nao limitacao tecnica.
--
-- `data` e' o unico NULL proposital: aqui NULL SIGNIFICA "sem prazo", que e'
-- diferente de vazio. Compare com `aulas.plano`, onde ausente e vazio sao a
-- mesma coisa e por isso o default e' ''.
--
-- Sem coluna de dono: o app e' monousuario. Um `professor_id` hoje seria
-- coluna que nada preenche.
CREATE TABLE IF NOT EXISTS lembretes (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    texto     TEXT NOT NULL,
    data      TEXT,
    feito     INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT NOT NULL
);

-- Toda leitura de engajamento filtra por sala e faixa de tempo (ver
-- listar_engajamento_do_periodo e a reconciliacao de sessoes orfas), entao o
-- indice segue exatamente esse par.
--
-- HONESTIDADE SOBRE O GANHO: medido em 18/08/2026 com as 2651 linhas reais, o
-- ganho e' de 0,3 ms — o plano melhora de verdade (SCAN vira SEARCH e some o
-- "USE TEMP B-TREE FOR ORDER BY"), mas full scan em 2651 linhas ja' custava
-- 2 ms. Isto NAO e' a otimizacao que deixa o app rapido; e' preparo pra unica
-- tabela do banco que cresce sem teto: uma leitura por frame, aula apos aula.
CREATE INDEX IF NOT EXISTS idx_engajamento_sala_tempo
    ON engajamento (sala_id, registrado_em);

-- Cache do paragrafo "onde parei nesta turma" que o Gemini escreve.
--
-- POR QUE EXISTE: a rota /turmas/{id}/continuidade foi MEDIDA em 1625 ms, e a
-- parte de banco dela custa 9,4 ms. Os outros 99,4% sao a chamada ao Gemini,
-- que acontecia a CADA abertura da tela. Como a tela busca tudo em paralelo,
-- ela inteira ficava refem dessa chamada.
--
-- A INVALIDACAO E' POR CONTEUDO, NAO POR TEMPO. `chave_conteudo` e' o hash das
-- aulas que entraram no prompt: mudou o material, muda o hash, e o paragrafo e'
-- regerado. Cache por relogio (um TTL de 1h) erraria nos dois sentidos —
-- mostraria texto velho depois de uma aula nova, e pagaria chamada repetida
-- quando nada mudou. Aqui o texto so' e' refeito quando o material muda mesmo.
--
-- `modelo` fica junto porque a tela mostra qual modelo escreveu, e porque
-- trocar de modelo nas Configuracoes deve invalidar o texto: ele entra na
-- chave (ver _chave_da_continuidade em cupcam/ia/continuidade.py).
--
-- Uma linha por turma: PRIMARY KEY na propria turma_id, sem id autoincrement.
-- Nao ha historico a guardar — o paragrafo antigo nao serve pra nada depois de
-- o material mudar.
--
-- Sem `expira_em`, ao contrario de `lousas` e `transcricoes`: os 60 dias de la'
-- protegem dado captado por sensor (rosto, fala crua). Isto e' texto derivado
-- de conteudo pedagogico que o proprio professor registrou, e some sozinho
-- quando o material muda.
CREATE TABLE IF NOT EXISTS continuidade_cache (
    turma_id       INTEGER PRIMARY KEY REFERENCES turmas(id) ON DELETE CASCADE,
    paragrafo      TEXT NOT NULL,
    modelo         TEXT,
    chave_conteudo TEXT NOT NULL,
    gerado_em      TEXT NOT NULL
);

-- Eventos com DATA da agenda do professor.
--
-- POR QUE ESTA TABELA EXISTE: a tabela `aulas` nao tem data. Ela guarda dia da
-- semana (0-6), hora e materia -- e' um horario que SE REPETE, nao um
-- calendario. Sem esta camada, navegar entre semanas mostraria o mesmo dado
-- toda semana e a visao de mes repetiria a mesma grade em todo dia
-- correspondente.
--
-- AS DUAS CAMADAS, E POR QUE A GRADE NAO VIRA EVENTO:
--
--   aulas           a REGRA  -- "toda segunda, 14h, Biologia"
--   agenda_eventos  a EXCECAO -- "nesta segunda (12/09) tem prova"
--
-- Materializar a grade aqui (uma linha por aula por data) foi rejeitado de
-- proposito: um bimestre viraria centenas de linhas, e mudar o horario da
-- turma obrigaria a reescrever todas elas. A grade continua sendo uma regra
-- que se aplica; esta tabela guarda so' o que FOGE dela num dia especifico.
--
-- OS QUATRO TIPOS:
--   'nota'       aparece no dia, nao mexe na grade      ("trazer o projetor")
--   'prova'      destaca o dia                          ("prova do 3o bimestre")
--   'cancelada'  risca a aula da grade naquele dia      (feriado, reuniao)
--   'extra'      acrescenta aula que nao esta na grade   (reposicao)
--
-- turma_id NULL = evento PESSOAL do professor ("reuniao 16h"), que nao
-- pertence a turma nenhuma e aparece na visao consolidada.
--
-- aula_id NULL = o evento e' sobre o DIA, nao sobre uma aula especifica. Vale
-- pra nota e pra evento pessoal; 'cancelada' precisa dele pra saber qual aula
-- riscar.
CREATE TABLE IF NOT EXISTS agenda_eventos (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    turma_id  INTEGER REFERENCES turmas(id) ON DELETE CASCADE,
    aula_id   INTEGER REFERENCES aulas(id) ON DELETE CASCADE,
    data      TEXT NOT NULL,
    tipo      TEXT NOT NULL,
    titulo    TEXT NOT NULL,
    descricao TEXT NOT NULL DEFAULT '',
    criado_em TEXT NOT NULL
);

-- A agenda SEMPRE le por periodo (uma semana, um mes), nunca por id. Sem este
-- indice, cada abertura da tela varreria a tabela inteira -- e contra o Turso,
-- onde cada comando custa ~1,8s, varredura e' o que transforma uma tela em
-- espera.
CREATE INDEX IF NOT EXISTS idx_agenda_eventos_data
    ON agenda_eventos (data);

-- Arquivos anexados a um evento da agenda.
--
-- TABELA SEPARADA, e nao uma coluna BLOB em agenda_eventos: listar a semana le'
-- todos os eventos do periodo, e um BLOB na mesma linha faria cada leitura da
-- agenda arrastar os arquivos junto pela rede. Separado, a tela le' so' texto e
-- o arquivo so' viaja quando alguem clica pra baixar.
--
-- Um anexo e' UM ARQUIVO OU UM LINK, nunca os dois (decisao de 29/08). O
-- arquivo vive como BLOB no SQLite e nunca toca o disco, igual a aula_anexos
-- (ver _migrar_tabela_aula_anexos); o link guarda so' a URL.
--
-- O CHECK e' o que sustenta o "ou": sem ele nada impediria uma linha com os
-- dois preenchidos (e a tela nao saberia o que abrir no clique) nem uma com
-- nenhum dos dois. A regra mora no banco, e nao so' na rota que grava, porque
-- e' invariante do dado — nao da requisicao.
CREATE TABLE IF NOT EXISTS agenda_anexos (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    evento_id  INTEGER NOT NULL REFERENCES agenda_eventos(id) ON DELETE CASCADE,
    nome       TEXT NOT NULL,
    tipo       TEXT NOT NULL,
    tamanho    INTEGER NOT NULL,
    conteudo   BLOB,
    url        TEXT,
    enviado_em TEXT NOT NULL,
    CHECK ((conteudo IS NULL) <> (url IS NULL))
);

CREATE INDEX IF NOT EXISTS idx_agenda_anexos_evento
    ON agenda_anexos (evento_id);

-- Contas de acesso ao app (22/09/2026, fatia 1 do login). 4 papeis: admin
-- (acesso total, e' o usuario de hoje), coordenacao, professor, aluno.
-- `aluno` nasce SEMPRE com ativo=0 — a conta existe no schema mas o login
-- e' bloqueado ("em breve"), decisao explicita do usuario. Sem validacao de
-- email nesta fatia (fora de escopo — ver spec de 22/09).
CREATE TABLE IF NOT EXISTS usuarios (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    email      TEXT NOT NULL,
    senha_hash TEXT NOT NULL,
    papel      TEXT NOT NULL CHECK (papel IN ('admin','coordenacao','professor','aluno')),
    ativo      INTEGER NOT NULL DEFAULT 1,
    criado_em  TEXT NOT NULL,
    -- Nome de exibicao (barra lateral do app). '' e nao NULL: "sem nome" e
    -- "nome vazio" sao a mesma coisa aqui, e quem exibe cai pro email.
    -- Banco antigo ganha a coluna pela migracao 22 (_migrar_nome_nos_usuarios).
    nome       TEXT NOT NULL DEFAULT ''
);

-- Indice UNIQUE separado (nao UNIQUE na coluna), mesmo padrao de
-- idx_turmas_nome_unico: permite recriar sem dropar a tabela.
CREATE UNIQUE INDEX IF NOT EXISTS idx_usuarios_email_unico
    ON usuarios (email COLLATE NOCASE);

-- Convites e links de nova senha (subprojeto A). Uma tabela so' pros dois
-- porque o ciclo de vida e' o mesmo: nasce com prazo, vale uma vez, pode ser
-- cancelado. `token` guarda o SHA-256 do link, nunca o valor cru -- mesmo
-- motivo de tokens_login (ver _impressao_digital em gestao/usuarios.py).
-- `expira_em` e' coluna, e nao regra escondida no codigo: 7 dias pra convite,
-- 24 horas pra nova senha. So' da NUVEM: ver TABELAS_SO_DA_NUVEM.
CREATE TABLE IF NOT EXISTS convites (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    token        TEXT NOT NULL,
    tipo         TEXT NOT NULL CHECK (tipo IN ('convite','nova_senha')),
    email        TEXT NOT NULL,
    papel        TEXT CHECK (papel IN ('admin','coordenacao','professor')),
    usuario_id   INTEGER REFERENCES usuarios(id),
    criado_por   INTEGER NOT NULL REFERENCES usuarios(id),
    criado_em    TEXT NOT NULL,
    expira_em    TEXT NOT NULL,
    usado_em     TEXT,
    cancelado_em TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_convites_token ON convites (token);

-- Token de troca de uso unico (fluxo login.html -> app-cupcam). Vive so'
-- ~60s: o app troca por uma sessao real antes de qualquer reaproveitamento
-- ser possivel. Tabela separada de `usuarios`, mesmo principio de
-- `transcricoes`/`lousas` -- dado efemero fica isolado do registro
-- permanente, facil de expirar sem tocar na conta.
--
-- ⚠️ A coluna `token` guarda o SHA-256 (hex) do token, NUNCA o valor cru
-- (26/09/2026). Quem tem o valor e' so' o cliente; o banco guarda a
-- impressao digital. Assim um backup ou uma olhada no painel do Turso nao
-- vira login de ninguem. O nome da coluna ficou `token` porque as tabelas ja'
-- existiam (migracao 20) — renomear exigiria recriar a tabela por nada.
CREATE TABLE IF NOT EXISTS tokens_login (
    token      TEXT PRIMARY KEY,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    criado_em  TEXT NOT NULL,
    usado      INTEGER NOT NULL DEFAULT 0
);

-- Sessao real do app-cupcam, depois de trocar o token acima. Token OPACO
-- (secrets.token_urlsafe), nao JWT -- revogar sessao vira um DELETE
-- simples, sem lidar com expiracao embutida em assinatura. Mesma regra de
-- tokens_login: `token` e' o SHA-256, nao o valor. A validade
-- (DIAS_DE_VIDA_DA_SESSAO em gestao/usuarios.py) e' conferida na consulta.
CREATE TABLE IF NOT EXISTS sessoes_login (
    token      TEXT PRIMARY KEY,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    criado_em  TEXT NOT NULL
);

-- Tentativas de login, por IP e por conta (`email`, sempre minusculo). Cada
-- linha nasce como RESERVA antes do bcrypt e e' apagada se o login der certo
-- — o que sobra sao as falhas. Linhas mais velhas que a maior janela sao
-- apagadas a cada nova tentativa (ver gestao/usuarios.py), sem job separado.
--
-- ⚠️ O indice por `email` NAO mora aqui, mora na migracao 21
-- (_migrar_email_nas_tentativas_de_login). Este SCHEMA roda ANTES das
-- migracoes; num banco da versao 20 a tabela ainda nao tem `email`, e um
-- CREATE INDEX sobre ela aqui estouraria "no such column" antes de a
-- migracao ter a chance de criar a coluna.
CREATE TABLE IF NOT EXISTS tentativas_login_falhas (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ip        TEXT NOT NULL,
    ocorrido_em TEXT NOT NULL,
    email     TEXT
);

CREATE INDEX IF NOT EXISTS idx_tentativas_login_ip
    ON tentativas_login_falhas (ip, ocorrido_em);

-- Banco de questoes de vestibular (27/09/2026, lista de exercicios do Cup AI).
-- Importado UMA vez por tools/importar_questoes.py (ENEM via enem.dev, Fuvest
-- e Unicamp via BLUEX). So' da NUVEM: ver TABELAS_SO_DA_NUVEM.
--
-- `enunciado` guarda o texto com marcadores [[imagem:ID]] onde as figuras
-- entram; `alternativas` e' JSON [{letra, texto, imagem_id}] de A a E.
-- `etiquetada_em` NULL = sem assunto ainda, e a questao fica FORA da busca.
CREATE TABLE IF NOT EXISTS questoes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    vestibular    TEXT NOT NULL CHECK (vestibular IN ('enem','fuvest','unicamp')),
    ano           INTEGER NOT NULL,
    numero        INTEGER NOT NULL,
    area          TEXT,
    materia       TEXT,
    enunciado     TEXT NOT NULL,
    alternativas  TEXT NOT NULL,
    gabarito      TEXT NOT NULL CHECK (gabarito IN ('A','B','C','D','E')),
    fonte_dataset TEXT NOT NULL CHECK (fonte_dataset IN ('enem.dev','bluex')),
    importada_em  TEXT NOT NULL,
    etiquetada_em TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_questoes_origem ON questoes (vestibular, ano, numero);

CREATE TABLE IF NOT EXISTS questao_assuntos (
    questao_id INTEGER NOT NULL REFERENCES questoes(id),
    assunto    TEXT NOT NULL,
    PRIMARY KEY (questao_id, assunto)
);
CREATE INDEX IF NOT EXISTS idx_questao_assuntos_assunto ON questao_assuntos (assunto);

-- Imagens das PROVAS (graficos, figuras, mapas): 3a excecao autorizada a
-- regra de nao persistir imagem (CLAUDE.md, 27/09/2026). So' de enem.dev e
-- BLUEX -- nunca de camera, nunca de pessoa.
CREATE TABLE IF NOT EXISTS questao_imagens (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    questao_id INTEGER REFERENCES questoes(id),
    bytes      BLOB NOT NULL,
    tipo       TEXT NOT NULL
);

-- Lista de exercicios montada pelo Cup AI. `questao_ids` e' JSON [id, ...] na
-- ordem da lista. `conversa_id` e' preenchido pela rota da conversa depois da
-- resposta (a ferramenta nao sabe em que conversa esta').
CREATE TABLE IF NOT EXISTS listas_exercicios (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    conversa_id   INTEGER,
    titulo        TEXT NOT NULL,
    questao_ids   TEXT NOT NULL,
    criada_em     TEXT NOT NULL,
    atualizada_em TEXT NOT NULL
);

-- Plano de aula montado pelo Cup AI (29/09/2026), um por turma. `campos_json`
-- guarda os campos ja' validados (cupcam/planejamento/campos.py). `aula_id` e
-- `data` ficam nulos quando a data pedida nao e' dia de aula da turma.
CREATE TABLE IF NOT EXISTS planos_de_aula (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    conversa_id   INTEGER,
    turma_id      INTEGER NOT NULL,
    aula_id       INTEGER,
    data          TEXT,
    tema          TEXT NOT NULL,
    campos_json   TEXT NOT NULL,
    criado_em     TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);

-- Roteiro da aula (01/10/2026): um por plano, gerado sob demanda pelo botao
-- "Gerar roteiro". `plano_id` e' a PK: gerar de novo substitui.
CREATE TABLE IF NOT EXISTS roteiros_de_aula (
    plano_id      INTEGER PRIMARY KEY,
    conteudo_json TEXT NOT NULL,
    modelo        TEXT,
    gerado_em     TEXT NOT NULL
);
"""


# --- Destino do banco: arquivo local ou Turso (nuvem) -----------------------
#
# O site na Vercel nao alcanca um arquivo no notebook, entao ele le de um banco
# na nuvem (Turso, que e' SQLite — o SQL deste modulo roda la' sem alteracao).
#
# A CAMERA CONTINUA NO ARQUIVO LOCAL, de proposito. Ela grava engajamento
# continuamente durante a aula, e escrever pela rede a cada frame significaria
# perder dado quando o Wi-Fi oscila. Escrita local nao tem esse risco, e o que
# ela gravou sobe pra nuvem depois (ver tools/sincronizar_turso.py).
#
# Quem decide e' o ambiente, e o DEFAULT E' LOCAL: sem as variaveis abaixo,
# tudo funciona exatamente como antes. Isso mantem a camera, os testes e o
# desenvolvimento offline intocados — so' a API que serve o site define
# CUPCAM_TURSO_URL.
TURSO_URL = os.environ.get("CUPCAM_TURSO_URL", "").strip()
TURSO_TOKEN = os.environ.get("CUPCAM_TURSO_TOKEN", "").strip()

# Forca a LEITURA/ESCRITA a usar o arquivo local, mesmo com a nuvem configurada.
#
# POR QUE EXISTE (21/08/2026): a regra "a camera usa o arquivo local" estava
# escrita so' no comentario acima, e dependia de CUPCAM_TURSO_URL nao existir
# na maquina da camera. Mas ela e' variavel de ambiente PERMANENTE do Windows:
# uma vez definida pra sincronizacao, vaza pra tudo que roda ali — inclusive
# cupcam.main. O sintoma medido: cada consulta levava 1,7-2,4s pela rede, o
# main travava em ler_inicio_da_sessao antes de escrever o primeiro
# estado_camera.json, e a tela de Camera ficava em "ligando" pra sempre.
#
# Nao da pra resolver apagando a variavel: a sincronizacao PRECISA dela pra
# saber pra onde subir. Por isso a separacao e' entre duas perguntas diferentes:
#
#   usando_turso()   as leituras/escritas correntes vao pra nuvem?
#   ha_nuvem()       existe nuvem configurada pra sincronizar depois?
#
# cupcam.main liga esta trava no topo, antes de qualquer consulta.
_FORCAR_BANCO_LOCAL = False


def forcar_banco_local():
    """Faz get_connection() usar o arquivo local ate o fim do processo.

    Chamada por cupcam.main na largada. Nao mexe em TURSO_URL/TURSO_TOKEN, entao
    a sincronizacao do fim da aula continua achando o destino na nuvem.
    """
    global _FORCAR_BANCO_LOCAL
    _FORCAR_BANCO_LOCAL = True


def ha_nuvem():
    """Existe nuvem configurada? Independe da trava do banco local.

    E' o que a sincronizacao deve perguntar: ela sobe pra nuvem justamente
    QUANDO o processo esta lendo e gravando local.
    """
    return bool(TURSO_URL)


def usando_turso():
    """As leituras/escritas correntes vao pra nuvem?

    Falso quando a trava do banco local esta ligada, mesmo com a URL definida.
    """
    return bool(TURSO_URL) and not _FORCAR_BANCO_LOCAL


# Conexao dividida pelos `with get_connection()` de dentro de um
# `with conexao_compartilhada():`. Guarda um dict mutavel (e nao a conexao)
# porque ela so' e' aberta no primeiro uso, e quem abre precisa deixar a
# conexao onde o dono do bloco consiga fecha-la no fim.
_CONEXAO_COMPARTILHADA = contextvars.ContextVar("cupcam_conexao_compartilhada", default=None)


@contextlib.contextmanager
def conexao_compartilhada():
    """Faz todo `get_connection()` dentro do bloco usar UMA conexao so'.

    POR QUE (medido em 28/09/2026): no Turso, fechar uma conexao e' uma ida a
    mais pela rede. A rota do relatorio da aula abria 9 conexoes com 1
    consulta cada — 18 idas, METADE so' pra fechar. Com uma conexao por
    requisicao, as mesmas 9 consultas custam 10 idas.

    Uso nas rotas pesadas de LEITURA da API: `with banco.conexao_compartilhada():`
    em volta do corpo. Os `with get_connection()` de dentro nao mudam nada.

    Cada bloco interno continua com o proprio commit/rollback, entao uma
    escrita dentro dele (ex.: o carimbo de abertura da chamada) e' gravada
    quando o bloco dela termina, igual antes. Aninhar `conexao_compartilhada`
    reaproveita a de fora.

    ⚠️ So' pra trabalho sequencial numa thread: uma conexao nao aguenta duas
    consultas ao mesmo tempo. Nao usar em volta de codigo que dispara threads
    ou responde em streaming.
    """
    if _CONEXAO_COMPARTILHADA.get() is not None:
        yield
        return

    estado = {"pilha": contextlib.ExitStack(), "conn": None}
    marca = _CONEXAO_COMPARTILHADA.set(estado)
    try:
        with estado["pilha"]:
            yield
    finally:
        _CONEXAO_COMPARTILHADA.reset(marca)


@contextlib.contextmanager
def get_connection():
    """Conexao com o banco, pra usar sempre como `with get_connection() as conn:`.

    No fim do bloco a transacao e' fechada (commit, ou rollback se subiu excecao)
    e a conexao e' FECHADA de verdade.

    O detalhe que exige este wrapper: usar o `with` direto num sqlite3.Connection
    cuida da transacao mas deixa a conexao ABERTA — `with sqlite3.connect(...)`
    nao e' `with open(...)`. Como o projeto inteiro escreve
    `with get_connection() as conn:`, cada chamada vazava um handle ate o coletor
    de lixo passar. No Windows, um handle aberto trava rename/delete do arquivo,
    e o -wal so' e' integrado ao .db quando a ultima conexao fecha.

    UM SO' PONTO DECIDE O DESTINO. Os 23 modulos que tocam o banco passam por
    aqui, entao apontar pra nuvem e' uma mudanca neste lugar — nao em 23.

    Dentro de `conexao_compartilhada()`, devolve a conexao do bloco (aberta no
    primeiro uso) e NAO a fecha — quem fecha e' o bloco de fora.
    """
    estado = _CONEXAO_COMPARTILHADA.get()
    if estado is not None:
        if estado["conn"] is None:
            estado["conn"] = estado["pilha"].enter_context(_conexao_nova())
        conn = estado["conn"]
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        return

    with _conexao_nova() as conn:
        yield conn


@contextlib.contextmanager
def _conexao_nova():
    """Abre, entrega e FECHA uma conexao (local ou Turso) — o get_connection de sempre."""
    if usando_turso():
        with _conexao_turso() as conn:
            yield conn
        return

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        with conn:  # commit no sucesso, rollback se o bloco levantar
            yield conn
    finally:
        conn.close()


@contextlib.contextmanager
def _conexao_turso():
    """Conexao com o Turso, com a MESMA interface da conexao local.

    `turso-serverless` e' DB-API 2.0 igual ao sqlite3: `conn.execute(...)`
    devolve um cursor, e o cursor tem fetchone/fetchall/lastrowid/rowcount. Por
    isso os 199 `.execute()` do projeto nao mudam uma linha.

    Escolhido entre os clientes por ser o UNICO que roda aqui: `pyturso` (o que
    a Turso recomenda) so' tem wheel pra Linux e macOS, e `libsql-experimental`
    nao tem wheel Windows nenhuma. Este e' Python puro sobre HTTP.

    Sem PRAGMA: `foreign_keys` e `journal_mode` sao ajustes de arquivo local. O
    Turso ja' aplica as chaves estrangeiras do lado dele, e nao ha -wal aqui.

    O import fica DENTRO da funcao pra quem nunca usa a nuvem nao precisar do
    pacote instalado — a camera e os testes rodam sem ele.
    """
    import turso_serverless
    from turso_serverless.connection import Connection

    from cupcam.persistencia.turso_http import SessaoReaproveitada

    # Nao `turso_serverless.connect()`: ele abre uma conexao HTTPS NOVA a cada
    # comando SQL. Montamos a mesma Connection com uma sessao que reaproveita a
    # conexao (medido em 28/09/2026: relatorio da aula 17,3 s -> 3,5 s daqui do
    # notebook, mesmos dados). Ver cupcam/persistencia/turso_http.py.
    # "DEFERRED" e' o isolation_level padrao do connect(), repetido aqui.
    conn = Connection(
        SessaoReaproveitada(TURSO_URL, auth_token=TURSO_TOKEN or None),
        isolation_level="DEFERRED",
    )
    # SEM ISTO O PROJETO INTEIRO QUEBRA NA NUVEM. O cliente devolve tupla crua
    # por padrao, e este projeto le coluna por NOME em dezenas de lugares
    # (`linha["nome"]`, as migracoes com PRAGMA table_info, os dicts das rotas).
    # Contra tupla, isso levanta `TypeError: tuple indices must be integers`.
    #
    # A Row do proprio cliente e' copia fiel da sqlite3.Row — aceita indice e
    # nome — mas nao vem ligada. Ligar aqui e' o que torna verdadeira a frase de
    # que as duas conexoes tem a mesma interface.
    conn.row_factory = turso_serverless.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _migrar_coluna_foto_thumb(conn):
    """Adiciona alunos.foto_thumb se um banco antigo ainda nao a tiver.

    SQLite nao tem 'ADD COLUMN IF NOT EXISTS', entao checamos o PRAGMA antes.
    Idempotente: rodar varias vezes nao estoura 'duplicate column'.
    A coluna guarda uma miniatura reduzida (JPEG) do rosto do aluno, ou NULL
    quando o aluno foi cadastrado sem foto (ver CLAUDE.md, secao Privacidade).
    """
    colunas = {linha["name"] for linha in conn.execute("PRAGMA table_info(alunos)").fetchall()}
    if "foto_thumb" not in colunas:
        conn.execute("ALTER TABLE alunos ADD COLUMN foto_thumb BLOB")


def _migrar_coluna_aula_id(conn):
    """Adiciona sessoes.aula_id num banco antigo que ainda nao a tenha.

    Mesma tecnica de _migrar_coluna_foto_thumb: SQLite nao tem 'ADD COLUMN IF NOT
    EXISTS', entao checamos o PRAGMA antes. NULL nas sessoes antigas (elas nao
    tinham aula vinculada — o site mostra so' a turma nesses casos)."""
    colunas = {r["name"] for r in conn.execute("PRAGMA table_info(sessoes)").fetchall()}
    if "aula_id" not in colunas:
        conn.execute("ALTER TABLE sessoes ADD COLUMN aula_id INTEGER REFERENCES aulas(id)")


def _migrar_coluna_cor_materia(conn):
    """Adiciona materias.cor num banco que ainda nao a tenha.

    Mesma tecnica das outras duas: PRAGMA antes, porque SQLite nao tem 'ADD
    COLUMN IF NOT EXISTS'. NULL nas materias ja cadastradas — cor e' opcional e
    a tela mostra a materia sem grifo nesse caso, entao nao ha valor default
    pra inventar (escolher uma cor no lugar do usuario seria pior que nenhuma).

    A cor e' so' apresentacao: o sistema de visao, a chamada e os insights nao
    leem esta coluna."""
    colunas = {r["name"] for r in conn.execute("PRAGMA table_info(materias)").fetchall()}
    if "cor" not in colunas:
        conn.execute("ALTER TABLE materias ADD COLUMN cor TEXT")


def _migrar_colunas_transcricao(conn):
    """Adiciona transcricoes.estado e transcricoes.erro num banco que nao as tenha.

    Mesma tecnica das outras migracoes: PRAGMA antes, porque o SQLite nao tem
    'ADD COLUMN IF NOT EXISTS'.

    O default 'pronta' e' o valor CERTO pras linhas antigas: elas foram gravadas
    pelo codigo que so' inseria no sucesso, entao sao transcricoes concluidas.
    Nascer sem estado as faria aparecer como falha na tela.
    """
    colunas = {r["name"] for r in conn.execute("PRAGMA table_info(transcricoes)").fetchall()}
    if "estado" not in colunas:
        conn.execute("ALTER TABLE transcricoes ADD COLUMN estado TEXT NOT NULL DEFAULT 'pronta'")
    if "erro" not in colunas:
        conn.execute("ALTER TABLE transcricoes ADD COLUMN erro TEXT")


def _migrar_coluna_gravacao_iniciada(conn):
    """Adiciona transcricoes.gravacao_iniciada_em num banco que nao a tenha.

    E' o instante em que o microfone abriu. Sem ela, os trechos da transcricao
    tem tempo RELATIVO ("do segundo 40 ao 52") e o engajamento tem timestamp
    ABSOLUTO — os dois nunca se encontram, e nao da' pra dizer "a turma dispersou
    enquanto voce explicava X".

    Sem default: transcricao antiga fica NULL, que e' a verdade — o instante nao
    foi gravado e nao da' pra deduzir. `gerada_em` NAO serve de substituto: e' a
    hora em que o MODELO terminou, minutos ou horas depois da aula. Quem lê
    precisa tratar o NULL como "nao da' pra cruzar", nunca chutar.
    """
    colunas = {
        r["name"] for r in conn.execute("PRAGMA table_info(transcricoes)").fetchall()
    }
    if "gravacao_iniciada_em" not in colunas:
        conn.execute("ALTER TABLE transcricoes ADD COLUMN gravacao_iniciada_em TEXT")


def _migrar_coluna_descricao_da_ficha(conn):
    """Adiciona fichas_aluno.descricao num banco que ainda nao a tenha.

    Terceiro campo da ficha (29/08/2026): o professor descreve o aluno em texto
    livre, alem do tipo de apoio e do que funciona com ele.

    ADD COLUMN basta aqui — diferente das migracoes de anexo, nao ha' NOT NULL
    pra relaxar nem CHECK pra acrescentar. O DEFAULT '' faz as fichas existentes
    nascerem com descricao vazia, que e' o estado correto: ninguem escreveu uma
    ainda.

    O QUE ESTE CAMPO NAO E': espaco pra diagnostico clinico, medicacao ou
    historico medico. Vale aqui a mesma regra do resto da ficha (ver o docstring
    de gestao/fichas.py) — isso e' prontuario e vive na secretaria da escola.
    """
    colunas = {
        linha["name"]
        for linha in conn.execute("PRAGMA table_info(fichas_aluno)").fetchall()
    }
    if colunas and "descricao" not in colunas:
        conn.execute(
            "ALTER TABLE fichas_aluno ADD COLUMN descricao TEXT NOT NULL DEFAULT ''"
        )


def _migrar_tabela_fichas_aluno(conn):
    """Cria fichas_aluno num banco que nao a tenha (feature F8).

    DADO SENSIVEL: laudo de saude e' a categoria mais protegida da LGPD (art.
    5o, II). Fica em TABELA SEPARADA, e nao como coluna em `alunos`, por tres
    razoes praticas:

    1. Toda consulta que hoje le `alunos` (chamada, cadastro, reconhecimento)
       continua sem enxergar laudo nenhum — o dado sensivel nao vaza por
       descuido pra um SELECT * que ja' existia.
    2. Quem le a ficha precisa fazer um JOIN explicito, o que torna auditavel
       quem acessa o dado.
    3. Apagar a ficha (direito de eliminacao, art. 18) e' um DELETE numa linha,
       sem tocar no cadastro do aluno.

    ON DELETE CASCADE: aluno removido leva a ficha junto. Ficha orfa de dado
    sensivel e' o pior residuo possivel — sobreviveria a exclusao do titular.

    O que esta tabela NAO guarda: diagnostico clinico, medicacao, historico
    medico, nem laudo digitalizado. Isso e' prontuario e vive na secretaria.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS fichas_aluno (
            aluno_ra      TEXT PRIMARY KEY
                          REFERENCES alunos(ra) ON DELETE CASCADE,
            tipos_json    TEXT NOT NULL DEFAULT '[]',
            descricao     TEXT NOT NULL DEFAULT '',
            adaptacoes    TEXT NOT NULL DEFAULT '',
            atualizada_em TEXT
        )
        """
    )


def _migrar_colunas_tempo_da_chamada(conn):
    """Adiciona chamada.confirmada_em e sessoes.chamada_aberta_em (feature F6).

    POR QUE MEDIR O TEMPO DA CHAMADA
    --------------------------------
    O sistema de reconhecimento facial do Parana morreu exatamente aqui:
    prometeu 30 segundos, entregou 2 minutos, e 80% dos professores voltaram pro
    papel. "Automatico" nao basta — precisa ser DEMONSTRAVELMENTE mais rapido
    que a chamada manual. Se a nossa estiver lenta, e' melhor descobrirmos antes
    da escola.

    Duas colunas porque sao dois instantes diferentes:

      sessoes.chamada_aberta_em  quando o professor ABRIU a tela de chamada
      chamada.confirmada_em      quando ele confirmou CADA aluno

    O tempo total e' a diferenca entre a abertura e a ultima confirmacao. Sem a
    abertura, o primeiro clique viraria o marco zero e o tempo mediria so' do
    segundo aluno em diante — justamente o trecho que o sistema torna rapido,
    escondendo a demora de carregar a tela.

    Sem default nas duas: chamada antiga fica NULL, que e' a verdade — o
    instante nao foi gravado e nao ha como deduzir. Quem le trata NULL como
    "nao cronometrada", nunca chuta. E' o mesmo criterio de
    _migrar_coluna_gravacao_iniciada.

    A F1 (reparticao do tempo da aula) le `confirmada_em` pra faixa de
    burocracia, e zera a faixa quando a coluna nao existe — as duas features
    sao independentes de proposito.
    """
    colunas_chamada = {
        r["name"] for r in conn.execute("PRAGMA table_info(chamada)").fetchall()
    }
    if "confirmada_em" not in colunas_chamada:
        conn.execute("ALTER TABLE chamada ADD COLUMN confirmada_em TEXT")

    colunas_sessoes = {
        r["name"] for r in conn.execute("PRAGMA table_info(sessoes)").fetchall()
    }
    if "chamada_aberta_em" not in colunas_sessoes:
        conn.execute("ALTER TABLE sessoes ADD COLUMN chamada_aberta_em TEXT")


def _migrar_coluna_anexos(conn):
    """Adiciona conversa_mensagens.anexos num banco que nao a tenha.

    Sem default: mensagem antiga fica NULL, que e' a verdade — ninguem sabe se
    ela teve anexo, porque o rotulo nunca foi gravado. Melhor NULL do que uma
    string vazia que a tela leria como "nao teve anexo".
    """
    colunas = {
        r["name"]
        for r in conn.execute("PRAGMA table_info(conversa_mensagens)").fetchall()
    }
    if "anexos" not in colunas:
        conn.execute("ALTER TABLE conversa_mensagens ADD COLUMN anexos TEXT")


def _migrar_coluna_plano_aula(conn):
    """Adiciona aulas.plano num banco que ainda nao a tenha.

    Mesma tecnica das outras migracoes: SQLite nao tem 'ADD COLUMN IF NOT
    EXISTS', entao o PRAGMA e' consultado antes. Idempotente.

    Default '' e nao NULL: aula sem plano tem plano vazio, e quem le nunca
    precisa distinguir os dois casos. Mesmo criterio dos campos de
    `conteudos_aula`.
    """
    colunas = {r["name"] for r in conn.execute("PRAGMA table_info(aulas)").fetchall()}
    if "plano" not in colunas:
        conn.execute("ALTER TABLE aulas ADD COLUMN plano TEXT NOT NULL DEFAULT ''")


def _migrar_tabela_aula_anexos(conn):
    """Cria aula_anexos num banco que ainda nao a tenha.

    O CREATE ... IF NOT EXISTS do SCHEMA ja' cobre banco novo; esta funcao
    existe pra banco ANTIGO, que roda o SCHEMA inteiro na inicializacao mas
    pode ter sido criado antes desta tabela existir. Idempotente nos dois
    casos.

    NAO CRIA INDICE (03/09/2026): o unico em (aula_id) que morava aqui proibia
    dois encontros da mesma aula, que e' justamente o que a migracao de
    01/09/2026 passou a permitir. Ele rodava ANTES de
    _migrar_data_do_anexo_da_aula, quem o substitui por (aula_id, data), entao
    num banco que ja' tinha anexos em datas diferentes esta linha estourava com
    "UNIQUE constraint failed: aula_anexos.aula_id" antes de o DROP acontecer —
    18 testes de tests/test_agenda.py caiam assim. Quem cuida do indice e'
    _migrar_data_do_anexo_da_aula, e so' ela.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS aula_anexos (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            aula_id    INTEGER NOT NULL REFERENCES aulas(id) ON DELETE CASCADE,
            nome       TEXT NOT NULL,
            tipo       TEXT NOT NULL,
            tamanho    INTEGER NOT NULL,
            conteudo   BLOB NOT NULL,
            enviado_em TEXT NOT NULL
        )
        """
    )


def _migrar_tabela_lembretes(conn):
    """Cria a tabela lembretes num banco que ainda nao a tenha. Idempotente."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS lembretes (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            texto     TEXT NOT NULL,
            data      TEXT,
            feito     INTEGER NOT NULL DEFAULT 0,
            criado_em TEXT NOT NULL
        )
        """
    )


def _migrar_anexo_da_aula_com_link(conn):
    """Deixa aula_anexos aceitar LINK (29/08/2026). Irma de
    _migrar_anexo_da_agenda_com_link — mesma tecnica, mesma razao.

    As duas tabelas guardam material do professor e nasceram com `conteudo BLOB
    NOT NULL`. Corrigir so' uma deixaria a agenda aceitando link e a aula nao,
    pela mesma tela.
    """
    colunas = {
        linha["name"]
        for linha in conn.execute("PRAGMA table_info(aula_anexos)").fetchall()
    }
    if not colunas or "url" in colunas:
        return

    conn.execute(
        """
        CREATE TABLE aula_anexos_novo (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            aula_id    INTEGER NOT NULL REFERENCES aulas(id) ON DELETE CASCADE,
            nome       TEXT NOT NULL,
            tipo       TEXT NOT NULL,
            tamanho    INTEGER NOT NULL,
            conteudo   BLOB,
            url        TEXT,
            enviado_em TEXT NOT NULL,
            CHECK ((conteudo IS NULL) <> (url IS NULL))
        )
        """
    )
    conn.execute(
        """INSERT INTO aula_anexos_novo
               (id, aula_id, nome, tipo, tamanho, conteudo, url, enviado_em)
           SELECT id, aula_id, nome, tipo, tamanho, conteudo, NULL, enviado_em
             FROM aula_anexos"""
    )
    conn.execute("DROP TABLE aula_anexos")
    conn.execute("ALTER TABLE aula_anexos_novo RENAME TO aula_anexos")
    # O indice UNICO morre junto com a tabela velha e NAO e' recriado aqui
    # (03/09/2026): quem o recria e' _migrar_data_do_anexo_da_aula, logo abaixo
    # na sequencia, ja' na forma nova (aula_id, data). Recriar a forma velha
    # aqui estourava num banco com dois encontros da mesma aula — a regra que
    # a migracao de 01/09/2026 aposentou.


# Marca da migracao de conteudo-por-data.
#
# POR QUE UMA MARCA: a migracao MOVE dado, e mover duas vezes ressuscita o que o
# professor apagou. Nenhuma condicao sobre os dados serve de trava, porque os
# dados mudam depois — ver a docstring de _migrar_tabela_aula_conteudos.
#
# ⚠️ NAO E' MAIS `PRAGMA user_version` (04/09/2026). Era, e isso derrubou a tela
# "Minhas Aulas" EM PRODUCAO com HTTP 500 em /visao-geral:
#
#     OperationalError: SQL not allowed statement: PRAGMA user_version = 1
#
# O Turso (o banco na nuvem) LE o pragma mas proibe ESCREVER nele. Como
# /visao-geral roda a migracao antes de ler, toda visita a' tela estourava. Em
# SQLite local a escrita funciona — por isso os 1548 testes passavam verdes
# enquanto o site no ar estava quebrado. Ver [[validar-contra-api-real]].
#
# A marca agora mora numa TABELA nossa, que os dois bancos aceitam igual.
#
# Migracao futura que precise rodar uma vez so' incrementa este numero e confere
# `>=` na sua propria versao — o contrato nao mudou, so' onde o numero e'
# guardado.
_VERSAO_CONTEUDO_POR_DATA = 1

# A chave dentro de `schema_versao`. Uma linha por assunto migrado, em vez de um
# contador unico do banco: assim duas migracoes independentes nao disputam o
# mesmo numero.
_CHAVE_CONTEUDO_POR_DATA = "conteudo_por_data"


def _ler_versao_do_schema(conn, chave):
    """Versao ja' aplicada pra `chave`, ou 0 se nunca rodou.

    UMA VIAGEM SO' no caminho normal, e e' por isso que o SELECT vem antes de
    qualquer CREATE: esta funcao e' a unica coisa que um banco em dia paga por
    processo (ver inicializar_banco), e contra o Turso cada comando e' uma
    viagem de rede. Um `CREATE TABLE IF NOT EXISTS` defensivo aqui dobraria o
    custo permanente pra cobrir um caso que acontece uma vez na vida do banco.
    Por isso ele mora no caminho de ERRO: a tabela some da conta depois que
    existe.
    """
    try:
        linha = conn.execute(
            "SELECT versao FROM schema_versao WHERE chave = ?", (chave,)
        ).fetchone()
    except Exception:
        # Banco que ainda nao tem a tabela: e' o primeiro boot deste codigo
        # sobre ele. Criar e seguir pro fallback do pragma abaixo.
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_versao ("
            "  chave TEXT PRIMARY KEY,"
            "  versao INTEGER NOT NULL"
            ")"
        )
        linha = None

    if linha is not None:
        return linha["versao"]

    return _versao_pelo_pragma_antigo(conn, chave)


# A unica chave que o `PRAGMA user_version` antigo pode ter marcado: ate'
# 04/09/2026 ele era a marca da migracao de conteudo-por-data, e so' dela.
_CHAVES_COM_MARCA_NO_PRAGMA_ANTIGO = ("conteudo_por_data",)


def _versao_pelo_pragma_antigo(conn, chave):
    """A marca que bancos migrados antes de 04/09/2026 deixaram no pragma.

    Ignora-la faria a migracao de conteudo-por-data rodar DE NOVO num banco que
    ja' a aplicou, ressuscitando plano que o professor apagou — e' exatamente o
    que a marca existe pra impedir. Ver o commit 5c69b02.

    So' vale pras chaves que o pragma de fato marcava. Uma chave nova lendo esse
    numero herdaria uma marca que nunca foi dela: `schema_completo` num banco
    antigo veria 1 e se acharia parcialmente migrado.
    """
    if chave not in _CHAVES_COM_MARCA_NO_PRAGMA_ANTIGO:
        return 0
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    except Exception:
        # Um banco que nem ler o pragma deixe e' banco novo pra este projeto.
        return 0


def _marcar_versao_do_schema(conn, chave, versao):
    """Carimba `versao` pra `chave`. Substitui o `PRAGMA user_version = N`."""
    conn.execute(
        "INSERT INTO schema_versao (chave, versao) VALUES (?, ?) "
        "ON CONFLICT(chave) DO UPDATE SET versao = excluded.versao",
        (chave, versao),
    )


def data_do_encontro_na_semana(dia_semana, hoje=None):
    """Data "AAAA-MM-DD" em que `dia_semana` cai na semana de `hoje`.

    A semana comeca no DOMINGO, igual a' agenda do site (ver datasDaSemana em
    agenda-semana.tsx): o domingo e' a ancora, e somar o dia da semana a ele cai
    sempre no dia certo.

    `dia_semana` e' a convencao do projeto, 0=domingo..6=sabado — a mesma da
    coluna `aulas.dia_semana` e a mesma do getDay() do JavaScript. NAO e' a do
    datetime do Python, onde weekday() devolve 0=segunda; por isso o calculo usa
    isoweekday() % 7, que converte domingo (7) de volta pra 0.
    """
    hoje = hoje or datetime.date.today()
    domingo = hoje - datetime.timedelta(days=hoje.isoweekday() % 7)
    return (domingo + datetime.timedelta(days=dia_semana)).isoformat()


def _migrar_tabela_aula_conteudos(conn):
    """Cria aula_conteudos e MOVE `aulas.plano` pra semana atual (01/09/2026).

    O plano morava na aula da GRADE, que se repete toda semana — o que o
    professor escrevia numa terca reaparecia em todas as tercas. Aqui ele passa
    a pertencer a UM encontro (aula_id, data).

    PRA QUAL DATA VAI o que ja' estava gravado: o encontro daquela aula dentro
    da SEMANA EM QUE A MIGRACAO RODA (escolha do usuario em 01/09/2026). As
    outras semanas nascem vazias, que e' o comportamento pedido.

    RODA UMA VEZ SO' NA VIDA DO BANCO, marcada em `PRAGMA user_version`.

    POR QUE UMA MARCA, e nao uma condicao sobre os dados (as duas tentativas
    anteriores, as duas furadas em 01/09/2026):

    1. "so' copia com aula_conteudos vazia" — o professor apaga o plano que a
       migracao trouxe, a tabela fica vazia, e o boot seguinte RESSUSCITA o
       texto num encontro novo.
    2. "esvazia aulas.plano depois de copiar" — parecia resolver, mas
       definir_plano REESCREVE aquela coluna a cada gravacao (ela e' mantida pra
       quem le' sem saber de datas). Bastava o professor editar um plano pra
       coluna voltar a ter texto e o item 1 renascer.

    Qualquer condicao derivada dos dados falha pelo mesmo motivo: os dados
    mudam depois. `user_version` nao — e' um contador do arquivo, invisivel pro
    resto do sistema, e o SQLite o carrega junto do banco.

    A COLUNA `aulas.plano` FICA: o SQLite nao tem DROP COLUMN confiavel em
    versao antiga, e ela e' o que sustenta as rotas sem `data`. Depois desta
    migracao ela vira espelho do ultimo encontro editado, nao mais a fonte.
    """
    # A TABELA e' criada em toda passada (IF NOT EXISTS, barato e idempotente):
    # ela precisa existir mesmo num banco que ja' carrega a marca. So' a COPIA
    # abaixo e' que roda uma vez.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS aula_conteudos (
            id      INTEGER PRIMARY KEY AUTOINCREMENT,
            aula_id INTEGER NOT NULL REFERENCES aulas(id) ON DELETE CASCADE,
            data    TEXT NOT NULL,
            plano   TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_aula_conteudos_aula_data "
        "ON aula_conteudos (aula_id, data)"
    )

    if (
        _ler_versao_do_schema(conn, _CHAVE_CONTEUDO_POR_DATA)
        >= _VERSAO_CONTEUDO_POR_DATA
    ):
        return

    colunas = {
        linha["name"] for linha in conn.execute("PRAGMA table_info(aulas)").fetchall()
    }
    if "plano" in colunas:
        # So' aulas COM plano escrito: criar linha vazia pra cada aula da grade
        # encheria a tabela de nada e nao mudaria o que a tela mostra.
        pendentes = conn.execute(
            "SELECT id, dia_semana, plano FROM aulas "
            "WHERE plano IS NOT NULL AND TRIM(plano) <> ''"
        ).fetchall()
        for aula in pendentes:
            # OR IGNORE: se aquele encontro ja' tem plano, o que o professor
            # escreveu la' vale mais que o texto da grade — e' mais novo.
            conn.execute(
                "INSERT OR IGNORE INTO aula_conteudos (aula_id, data, plano) "
                "VALUES (?, ?, ?)",
                (
                    aula["id"],
                    data_do_encontro_na_semana(aula["dia_semana"]),
                    aula["plano"],
                ),
            )

    # A marca vai por ULTIMO: uma excecao no meio deixa o banco meio migrado com
    # a versao ja' carimbada, e a proxima passada pularia o que faltou. Mesma
    # logica do _MIGRACAO_APLICADA em inicializar_banco.
    _marcar_versao_do_schema(
        conn, _CHAVE_CONTEUDO_POR_DATA, _VERSAO_CONTEUDO_POR_DATA
    )


def _migrar_data_do_anexo_da_aula(conn):
    """Poe `data` em aula_anexos e troca o indice unico (01/09/2026).

    Irma de _migrar_tabela_aula_conteudos: mesma razao, mesma data de destino.
    O anexo tambem morava na aula da grade, entao a prova anexada numa terca
    aparecia em todas as tercas — e, pior que aparecer, o indice unico em
    (aula_id) fazia o anexo da terca seguinte APAGAR o da anterior.

    Duas mudancas, nesta ordem: a coluna (ALTER basta — ha' DEFAULT, nao ha'
    NOT NULL sem valor a resolver), e o indice, que sai de (aula_id) pra
    (aula_id, data). O indice velho tem que MORRER: mantido, continuaria
    proibindo dois encontros da mesma aula.

    CRIA O INDICE NOS DOIS CASOS — banco novo (a coluna ja' veio do CREATE
    TABLE do SCHEMA) e antigo (o ALTER acabou de acrescenta-la). O indice nao
    pode morar no SCHEMA: ele roda em todo boot, e num banco antigo o CREATE
    INDEX estouraria com "no such column: data" antes de esta funcao existir.
    Mesma armadilha do UNIQUE de turmas.nome — ver o comentario no SCHEMA.

    Idempotente: sem a tabela, nao faz nada; com a coluna ja' no lugar, pula
    direto pro indice, que e' IF NOT EXISTS.
    """
    colunas = {
        linha["name"]
        for linha in conn.execute("PRAGMA table_info(aula_anexos)").fetchall()
    }
    if not colunas:
        return

    if "data" not in colunas:
        conn.execute("ALTER TABLE aula_anexos ADD COLUMN data TEXT NOT NULL DEFAULT ''")

        # Os anexos que ja' estavam gravados vao pro mesmo encontro que o plano
        # (semana atual), pra que plano e material do professor nao se separem.
        anexos = conn.execute(
            "SELECT an.id AS anexo_id, a.dia_semana AS dia_semana "
            "FROM aula_anexos an JOIN aulas a ON a.id = an.aula_id"
        ).fetchall()
        for anexo in anexos:
            conn.execute(
                "UPDATE aula_anexos SET data = ? WHERE id = ?",
                (data_do_encontro_na_semana(anexo["dia_semana"]), anexo["anexo_id"]),
            )

    conn.execute("DROP INDEX IF EXISTS idx_aula_anexos_aula")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_aula_anexos_aula_data "
        "ON aula_anexos (aula_id, data)"
    )


def _migrar_anexo_da_agenda_com_link(conn):
    """Deixa agenda_anexos aceitar LINK, e nao so' arquivo (29/08/2026).

    A tabela nasceu com `conteudo BLOB NOT NULL`: todo anexo era obrigatoriamente
    um arquivo. Pra guardar link faltam duas mudancas — a coluna `url` e o
    relaxamento daquele NOT NULL.

    POR QUE RECRIAR A TABELA: o SQLite adiciona coluna com ALTER, mas nao
    remove um NOT NULL nem acrescenta um CHECK depois. A unica forma e' criar a
    tabela nova, copiar as linhas e trocar os nomes — a mesma tecnica de
    _migrar_turma_aula.

    Idempotente: se `url` ja' existe, nao ha o que fazer. Os anexos que ja'
    estavam gravados viram linhas de arquivo (url NULL), que e' o que sempre
    foram.
    """
    colunas = {
        linha["name"]
        for linha in conn.execute("PRAGMA table_info(agenda_anexos)").fetchall()
    }
    # Tabela ainda nao existe: o CREATE do SCHEMA ja' cria na forma nova.
    if not colunas or "url" in colunas:
        return

    conn.execute(
        """
        CREATE TABLE agenda_anexos_novo (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            evento_id  INTEGER NOT NULL REFERENCES agenda_eventos(id) ON DELETE CASCADE,
            nome       TEXT NOT NULL,
            tipo       TEXT NOT NULL,
            tamanho    INTEGER NOT NULL,
            conteudo   BLOB,
            url        TEXT,
            enviado_em TEXT NOT NULL,
            CHECK ((conteudo IS NULL) <> (url IS NULL))
        )
        """
    )
    conn.execute(
        """INSERT INTO agenda_anexos_novo
               (id, evento_id, nome, tipo, tamanho, conteudo, url, enviado_em)
           SELECT id, evento_id, nome, tipo, tamanho, conteudo, NULL, enviado_em
             FROM agenda_anexos"""
    )
    conn.execute("DROP TABLE agenda_anexos")
    conn.execute("ALTER TABLE agenda_anexos_novo RENAME TO agenda_anexos")
    # O indice morreu junto com a tabela velha: recriar aqui, e nao confiar no
    # SCHEMA, porque ele ja' rodou antes desta migracao.
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_agenda_anexos_evento ON agenda_anexos (evento_id)"
    )


def _migrar_tabelas_agenda(conn):
    """Cria as tabelas da agenda num banco que ainda nao as tenha. Idempotente.

    Ver o comentario de agenda_eventos no SCHEMA pra o desenho das duas camadas
    (a grade que se repete e os eventos com data).

    Os indices vem junto e nao depois: a agenda le' SEMPRE por periodo, e sem
    idx_agenda_eventos_data cada abertura da tela varre a tabela inteira.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS agenda_eventos (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            turma_id  INTEGER REFERENCES turmas(id) ON DELETE CASCADE,
            aula_id   INTEGER REFERENCES aulas(id) ON DELETE CASCADE,
            data      TEXT NOT NULL,
            tipo      TEXT NOT NULL,
            titulo    TEXT NOT NULL,
            descricao TEXT NOT NULL DEFAULT '',
            criado_em TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_agenda_eventos_data ON agenda_eventos (data)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS agenda_anexos (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            evento_id  INTEGER NOT NULL REFERENCES agenda_eventos(id) ON DELETE CASCADE,
            nome       TEXT NOT NULL,
            tipo       TEXT NOT NULL,
            tamanho    INTEGER NOT NULL,
            conteudo   BLOB,
            url        TEXT,
            enviado_em TEXT NOT NULL,
            CHECK ((conteudo IS NULL) <> (url IS NULL))
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_agenda_anexos_evento ON agenda_anexos (evento_id)"
    )


# Normaliza 'H:MM' -> 'HH:MM' em SQL puro, pra migracao copiar horario antigo ja'
# arrumado. O printf('%02d:%02d') poe o zero a' esquerda que faltava; o substr/
# instr parte a string no ':' e o CAST joga fora zero a mais ou espaco em volta.
#
# Por que em SQL e nao chamando _validar_hora do gestao/aulas.py (a fonte unica da
# verdade pra horario digitado): a dependencia do projeto e' gestao -> persistencia,
# nunca o contrario. Importar gestao aqui inverteria as camadas e criaria import
# circular (aulas.py importa deste modulo). Como aqui e' copia de dado que JA' foi
# validado quando entrou, normalizar a forma basta — nao ha' entrada nova pra
# rejeitar.
#
# Nao valida: hora impossivel ('25:00') passa. Ela nao existe no banco antigo,
# porque cadastrar_turma valida desde 11/07/2026 (Fase 8).
_SQL_HORA_NORMALIZADA = (
    "printf('%02d:%02d',"
    " CAST(substr({coluna}, 1, instr({coluna}, ':') - 1) AS INTEGER),"
    " CAST(substr({coluna}, instr({coluna}, ':') + 1) AS INTEGER))"
)


def _migrar_turma_aula(conn):
    """Converte um banco no schema antigo (turmas carregam horario, sessoes sem
    aula_id) pro novo (turma = nome+sala; aulas separadas; sessoes.aula_id).

    SQLite nao tem 'DROP COLUMN' confiavel em versoes antigas, entao pra tirar as
    colunas de horario de turmas usamos o padrao seguro: cria uma turmas_nova,
    copia id/nome/sala_id, dropa a velha e renomeia. Antes disso, cada turma
    antiga vira 1 aula com o horario que ela tinha (materia_id NULL), com o
    horario normalizado pra 'HH:MM' na copia (ver _SQL_HORA_NORMALIZADA).

    Atomicidade — a garantia real: quem da' a atomicidade aqui e' o BEGIN/COMMIT
    EXPLICITO abaixo, NAO o 'with get_connection()' de inicializar_banco. Motivo:
    o driver sqlite3 do Python (isolation_level = '', modo implicito legado) so'
    abre transacao sozinho antes de INSERT/UPDATE/DELETE — DDL (CREATE/DROP/
    ALTER) roda em autocommit, ou seja, fora de qualquer transacao. Sem o BEGIN
    explicito, matar o processo no meio deixava um DROP TABLE turmas ja' gravado
    em disco e uma turmas_nova orfa'; com ele, ou o banco migra inteiro ou fica
    exatamente como estava (medido: ROLLBACK desfaz o CREATE/DROP/RENAME tambem).

    Idempotente: se turmas ja NAO tem hora_inicio (banco novo ou ja migrado),
    retorna sem tocar em nada. E resistente a reentrada: o INSERT em aulas mora
    dentro da mesma transacao da recriacao de turmas, entao uma tentativa que
    falhou no meio nao deixa aula duplicada pra proxima tentativa.
    """
    colunas_turmas = {r["name"] for r in conn.execute("PRAGMA table_info(turmas)").fetchall()}
    if "hora_inicio" not in colunas_turmas:
        return  # ja migrado (ou banco novo criado direto no schema novo)

    # PRAGMA foreign_keys fica ligado em toda conexao (get_connection); como
    # alunos/aulas/sessoes referenciam turmas(id), o DROP TABLE la' embaixo
    # estoura IntegrityError com FK ativa. Precisamos desligar so' durante esse
    # trecho, e o PRAGMA e' IGNORADO em silencio dentro de uma transacao aberta —
    # por isso a ordem e' obrigatoriamente: commit() (fecha qualquer transacao
    # implicita pendente) -> PRAGMA OFF (ai' sim pega) -> BEGIN (a FK continua
    # desligada dentro dele) -> trabalho -> COMMIT -> PRAGMA ON.
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN")

        # Residuo de uma tentativa anterior interrompida: sem esse DROP, o CREATE
        # abaixo estouraria 'table turmas_nova already exists' pra sempre e o
        # sistema inteiro pararia de iniciar (inicializar_banco roda no main.py e
        # em toda funcao de gestao). Com ele, retentar e' sempre possivel.
        conn.execute("DROP TABLE IF EXISTS turmas_nova")

        # 1) Cada turma antiga -> 1 aula com o horario que ela tinha (materia NULL).
        # O horario e' NORMALIZADO na copia (ver _SQL_HORA_NORMALIZADA): banco
        # antigo pode ter '9:00' gravado como texto, e horario aqui e' comparado
        # como STRING no SQL — '9:00' <= '09:05' e' False, entao a aula ficaria
        # invisivel pra buscar_aula_atual e a chamada automatica nunca ligaria
        # naquela turma, em silencio.
        conn.execute(
            f"""
            INSERT INTO aulas (turma_id, dia_semana, hora_inicio, hora_fim, materia_id)
            SELECT id,
                   dia_semana,
                   {_SQL_HORA_NORMALIZADA.format(coluna="hora_inicio")},
                   {_SQL_HORA_NORMALIZADA.format(coluna="hora_fim")},
                   NULL
            FROM turmas
            """
        )

        # 2) Recria turmas sem as colunas de horario (copia id/nome/sala_id).
        conn.execute(
            """
            CREATE TABLE turmas_nova (
                id      INTEGER PRIMARY KEY AUTOINCREMENT,
                nome    TEXT NOT NULL,
                sala_id TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO turmas_nova (id, nome, sala_id) SELECT id, nome, sala_id FROM turmas"
        )
        conn.execute("DROP TABLE turmas")
        conn.execute("ALTER TABLE turmas_nova RENAME TO turmas")
        conn.execute("COMMIT")
    except BaseException:
        # Qualquer erro (inclusive KeyboardInterrupt) desfaz a migracao inteira.
        conn.execute("ROLLBACK")
        raise
    finally:
        # No 'finally' porque deixar a conexao com FK desligada apos um erro faz
        # ela aceitar linha orfa em silencio — religar tem que acontecer nos dois
        # caminhos, sucesso e excecao.
        conn.execute("PRAGMA foreign_keys = ON")


def _migrar_unique_nome_da_turma(conn):
    """Cria o indice UNIQUE de turmas.nome — mas so' se o banco puder recebe-lo.

    Nome de turma e' unico na ESCOLA (decisao do usuario em 07/08/2026), nao por
    sala: duas turmas de mesmo nome em salas diferentes nao existem no modelo
    dele. Sem esta trava o banco real acumulou duas 'Turma 8A', e o professor
    ficou preso num beco em 07/08/2026 — o assistente perguntava qual das duas
    era e nao havia resposta possivel, porque as ferramentas so' aceitavam o
    nome (ver resolver_turma_por_nome, que ganhou o desempate por sala no mesmo
    dia). O desempate destravou o uso; este indice impede a repeticao.

    COLLATE NOCASE porque resolver_turma_por_nome compara nome sem diferenciar
    caixa: um indice sensivel a caixa deixaria entrar '12a' ao lado de '12A', e
    a busca depois trataria as duas como ambiguas — o mesmo beco, pela porta do
    lado.

    ## Por que checar antes, em vez de so' rodar o CREATE

    Um banco que JA' tem nome repetido faz o CREATE UNIQUE INDEX estourar. E
    `inicializar_banco` roda no main.py e em toda funcao de gestao: uma excecao
    aqui nao seria "a migracao falhou", seria o sistema inteiro parando de
    iniciar, por causa de um dado que o professor pode nem saber que existe.

    Entao, achando duplicata, a funcao NAO cria o indice e segue — o banco fica
    exatamente como estava. E NAO apaga nem renomeia nada: qual das turmas
    homonimas sobrevive e' decisao do professor (uma delas pode ter aula, sessao
    e chamada penduradas), nunca de uma migracao que roda sozinha no boot. O
    desempate por sala mantem o sistema usavel enquanto ele nao decide.

    Idempotente pelo IF NOT EXISTS: rodar de novo com o indice ja criado nao
    faz nada.
    """
    duplicata = conn.execute(
        "SELECT 1 FROM turmas GROUP BY nome COLLATE NOCASE HAVING COUNT(*) > 1 LIMIT 1"
    ).fetchone()
    if duplicata is not None:
        return

    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_turmas_nome_unico "
        "ON turmas (nome COLLATE NOCASE)"
    )


def _migrar_tabelas_login(conn):
    """Cria as tabelas do login (fatia 1, 22/09/2026) num banco que ainda nao
    as tenha. Idempotente.

    POR QUE PRECISA SER MIGRACAO E NAO SO' SCHEMA (23/09/2026): as 4 tabelas
    tambem estao no SCHEMA bruto, mas SCHEMA so' roda inteiro em banco NOVO
    (versao 0) ou com forcar=True. Um banco que ja' estava na versao 19 antes
    desta fatia nunca executa o SCHEMA de novo, entao sem esta migracao a
    tabela `usuarios` nunca nasce — nem local, nem no Turso de producao — e o
    login quebra com "no such table: usuarios" em silencio.

    Ver o comentario de `usuarios` no SCHEMA pra o desenho das 4 tabelas.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS usuarios (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            email      TEXT NOT NULL,
            senha_hash TEXT NOT NULL,
            papel      TEXT NOT NULL CHECK (papel IN ('admin','coordenacao','professor','aluno')),
            ativo      INTEGER NOT NULL DEFAULT 1,
            criado_em  TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_usuarios_email_unico "
        "ON usuarios (email COLLATE NOCASE)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tokens_login (
            token      TEXT PRIMARY KEY,
            usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            criado_em  TEXT NOT NULL,
            usado      INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sessoes_login (
            token      TEXT PRIMARY KEY,
            usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            criado_em  TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tentativas_login_falhas (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            ip        TEXT NOT NULL,
            ocorrido_em TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_tentativas_login_ip "
        "ON tentativas_login_falhas (ip, ocorrido_em)"
    )


def _migrar_email_nas_tentativas_de_login(conn):
    """Acrescenta `email` em tentativas_login_falhas (26/09/2026). Idempotente.

    POR QUE: o rate limit do login era so' por IP. Quem troca de IP (VPN,
    botnet) tinha tentativas infinitas contra UMA conta. O limite por conta
    (gestao/usuarios.py) precisa saber de qual email veio cada tentativa.

    Migracao NOVA, e nao edicao da 20: a 20 ja' rodou em bancos reais e esta
    carimbada neles. Mudar o que ela faz nao teria efeito nenhum la' — so'
    uma migracao a mais sobe a versao e faz esses bancos migrarem de novo.

    Checa `PRAGMA table_info` antes do ALTER: ler PRAGMA e' permitido no Turso
    (o proibido e' ESCREVER `PRAGMA user_version`), e ALTER TABLE ADD COLUMN
    numa coluna que ja' existe estoura "duplicate column".

    O indice por email mora AQUI e nao no SCHEMA — ver o comentario de
    tentativas_login_falhas no SCHEMA.
    """
    colunas = {
        linha["name"]
        for linha in conn.execute("PRAGMA table_info(tentativas_login_falhas)").fetchall()
    }
    if "email" not in colunas:
        conn.execute("ALTER TABLE tentativas_login_falhas ADD COLUMN email TEXT")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_tentativas_login_email "
        "ON tentativas_login_falhas (email, ocorrido_em)"
    )


def _migrar_nome_nos_usuarios(conn):
    """Acrescenta `nome` em usuarios (27/09/2026). Idempotente.

    POR QUE: a barra lateral do app mostrava "Guilherme / Professor" fixo no
    codigo. Pra mostrar quem de fato esta logado, a conta precisa de um nome
    de exibicao. A conta admin que ja' existe no Turso ganha '' e segue
    funcionando (o app cai pro email); o nome dela e' gravado a parte.

    Migracao NOVA, e nao edicao da 20: mesmo motivo de
    _migrar_email_nas_tentativas_de_login -- a 20 ja' rodou em bancos reais.
    Mesmo cuidado tambem: ler `PRAGMA table_info` e' permitido no Turso, e
    ALTER TABLE ADD COLUMN numa coluna existente estoura "duplicate column".
    """
    colunas = {
        linha["name"] for linha in conn.execute("PRAGMA table_info(usuarios)").fetchall()
    }
    if "nome" not in colunas:
        conn.execute("ALTER TABLE usuarios ADD COLUMN nome TEXT NOT NULL DEFAULT ''")


def _migrar_indice_da_chamada(conn):
    """Indice em chamada (sessao_id, aluno_ra) (28/09/2026). Idempotente.

    POR QUE: a sincronizacao casa chamada pela chave natural, nunca pelo id —
    a subida manda um UPDATE e um INSERT ... WHERE NOT EXISTS por linha, e a
    descida apaga a linha local pela mesma chave. Sem indice, cada um desses
    comandos varre a tabela inteira, dentro de uma transacao de escrita no
    Turso (revisao final da sync, F3).

    NAO unico, de proposito (spec da sync, 6.4): um UNIQUE falharia o boot em
    qualquer banco que ja' tenha uma duplicata, e a sync nao depende da
    unicidade — so' da busca rapida. CREATE INDEX IF NOT EXISTS e' permitido
    no Turso (o proibido e' escrever PRAGMA).
    """
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_chamada_sessao_aluno ON chamada (sessao_id, aluno_ra)"
    )


# Os mesmos 6 comandos do bloco de questoes no SCHEMA (4 tabelas + 2 indices),
# sem os comentarios -- repetidos aqui porque banco existente (Turso) so' os
# ganha pela migracao, o SCHEMA so' roda pra banco NOVO.
_BLOCOS_DO_BANCO_DE_QUESTOES = (
    """
    CREATE TABLE IF NOT EXISTS questoes (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        vestibular    TEXT NOT NULL CHECK (vestibular IN ('enem','fuvest','unicamp')),
        ano           INTEGER NOT NULL,
        numero        INTEGER NOT NULL,
        area          TEXT,
        materia       TEXT,
        enunciado     TEXT NOT NULL,
        alternativas  TEXT NOT NULL,
        gabarito      TEXT NOT NULL CHECK (gabarito IN ('A','B','C','D','E')),
        fonte_dataset TEXT NOT NULL CHECK (fonte_dataset IN ('enem.dev','bluex')),
        importada_em  TEXT NOT NULL,
        etiquetada_em TEXT
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_questoes_origem ON questoes (vestibular, ano, numero)",
    """
    CREATE TABLE IF NOT EXISTS questao_assuntos (
        questao_id INTEGER NOT NULL REFERENCES questoes(id),
        assunto    TEXT NOT NULL,
        PRIMARY KEY (questao_id, assunto)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_questao_assuntos_assunto ON questao_assuntos (assunto)",
    """
    CREATE TABLE IF NOT EXISTS questao_imagens (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        questao_id INTEGER REFERENCES questoes(id),
        bytes      BLOB NOT NULL,
        tipo       TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS listas_exercicios (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        conversa_id   INTEGER,
        titulo        TEXT NOT NULL,
        questao_ids   TEXT NOT NULL,
        criada_em     TEXT NOT NULL,
        atualizada_em TEXT NOT NULL
    )
    """,
)


def _migrar_banco_de_questoes(conn):
    """Tabelas do banco de questoes e das listas + coluna na mensagem (27/09/2026).

    Idempotente. Os CREATE sao os mesmos do SCHEMA (banco novo ja' nasce com
    eles; banco existente, como o Turso, so' os ganha por aqui). A coluna
    `lista_exercicios_id` liga a resposta do Cup AI a' lista que ela montou,
    pra o cartao reaparecer quando o professor reabre a conversa.
    """
    for bloco in _BLOCOS_DO_BANCO_DE_QUESTOES:
        conn.execute(bloco)
    colunas = {
        l["name"] for l in conn.execute("PRAGMA table_info(conversa_mensagens)").fetchall()
    }
    if "lista_exercicios_id" not in colunas:
        conn.execute("ALTER TABLE conversa_mensagens ADD COLUMN lista_exercicios_id INTEGER")


_BLOCO_DOS_PLANOS_DE_AULA = """
    CREATE TABLE IF NOT EXISTS planos_de_aula (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        conversa_id   INTEGER,
        turma_id      INTEGER NOT NULL,
        aula_id       INTEGER,
        data          TEXT,
        tema          TEXT NOT NULL,
        campos_json   TEXT NOT NULL,
        criado_em     TEXT NOT NULL,
        atualizado_em TEXT NOT NULL
    )
"""


def _migrar_planos_de_aula(conn):
    """Tabela dos planos de aula + coluna na mensagem (29/09/2026).

    Idempotente. `plano_de_aula_ids` e' JSON com a LISTA de ids: um pedido do
    professor gera um plano por turma, entao uma mensagem aponta pra varios.
    """
    conn.execute(_BLOCO_DOS_PLANOS_DE_AULA)
    colunas = {
        l["name"] for l in conn.execute("PRAGMA table_info(conversa_mensagens)").fetchall()
    }
    if "plano_de_aula_ids" not in colunas:
        conn.execute("ALTER TABLE conversa_mensagens ADD COLUMN plano_de_aula_ids TEXT")


_BLOCO_DOS_ROTEIROS_DE_AULA = """
    CREATE TABLE IF NOT EXISTS roteiros_de_aula (
        plano_id      INTEGER PRIMARY KEY,
        conteudo_json TEXT NOT NULL,
        modelo        TEXT,
        gerado_em     TEXT NOT NULL
    )
"""


def _migrar_roteiros_de_aula(conn):
    """Tabela do roteiro da aula (01/10/2026). Idempotente."""
    conn.execute(_BLOCO_DOS_ROTEIROS_DE_AULA)



def _migrar_tabela_convites(conn):
    """Cria `convites` em banco que ja' existia (subprojeto A). Idempotente.

    Mesmo SQL do SCHEMA: o SCHEMA so' cria a tabela em banco NOVO; banco que
    ja' estava na versao 26 (o Turso de producao) so' a ganha por aqui.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS convites (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            token        TEXT NOT NULL,
            tipo         TEXT NOT NULL CHECK (tipo IN ('convite','nova_senha')),
            email        TEXT NOT NULL,
            papel        TEXT CHECK (papel IN ('admin','coordenacao','professor')),
            usuario_id   INTEGER REFERENCES usuarios(id),
            criado_por   INTEGER NOT NULL REFERENCES usuarios(id),
            criado_em    TEXT NOT NULL,
            expira_em    TEXT NOT NULL,
            usado_em     TEXT,
            cancelado_em TEXT
        )
        """
    )
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_convites_token ON convites (token)")


# Tabelas com dono proprio (subprojetos B+C, 03/10/2026). As filhas herdam o
# dono pelo vinculo (chamada/engajamento/transcricao pela sessao, anexo/conteudo
# pela aula...). professor_id NULL = "da administracao": visivel so' pros admins.
# E' o que faz os dados de antes desta migracao continuarem aparecendo pro admin
# sem mover linha nenhuma -- e funciona igual no notebook, que nao tem usuarios.
TABELAS_COM_DONO = (
    "aulas",
    "sessoes",
    "conversas",
    "agenda_eventos",
    "lembretes",
    "listas_exercicios",
    "planos_de_aula",
)


def _migrar_professor_id(conn):
    """Acrescenta professor_id + indice nas TABELAS_COM_DONO. Idempotente.

    Ler `PRAGMA table_info` e' permitido no Turso (escrever pragma nao e'); e
    ALTER TABLE ADD COLUMN numa coluna existente estoura "duplicate column",
    dai a conferencia antes.

    SEM `REFERENCES usuarios(id)`, de proposito: `usuarios` e' tabela so' da
    nuvem (nunca desce pro notebook), e aulas/sessoes/conversas/agenda/lembretes
    sincronizam. Com a chave estrangeira o notebook teria aula apontando pra um
    usuario que ele nao tem, e a ordem pai->filho do sync deixaria de fechar.
    """
    for tabela in TABELAS_COM_DONO:
        colunas = {
            linha["name"]
            for linha in conn.execute(f"PRAGMA table_info({tabela})").fetchall()
        }
        if "professor_id" not in colunas:
            conn.execute(
                f"ALTER TABLE {tabela} ADD COLUMN professor_id INTEGER"
            )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{tabela}_professor ON {tabela} (professor_id)"
        )

# AS MIGRACOES, NA ORDEM EM QUE RODAM.
#
# E' uma lista, e nao uma sequencia de chamadas soltas, por um motivo pratico: o
# TAMANHO dela e' a versao do schema (ver _VERSAO_DO_SCHEMA logo abaixo).
# Acrescentar uma migracao aqui ja' sobe a versao, e o banco em producao migra
# de novo sozinho no proximo deploy. Ninguem precisa lembrar de nada.
#
# ⚠️ A ORDEM E' PARTE DO CONTRATO. Tres pares dependem dela, e trocar qualquer um
# quebra em silencio — sem excecao, sem log, so' uma coluna que some:
_MIGRACOES = (
    _migrar_coluna_foto_thumb,
    _migrar_coluna_aula_id,
    _migrar_coluna_cor_materia,
    _migrar_turma_aula,
    _migrar_colunas_transcricao,
    _migrar_coluna_gravacao_iniciada,
    _migrar_colunas_tempo_da_chamada,
    _migrar_tabela_fichas_aluno,
    # Depois de _migrar_tabela_fichas_aluno: ela cria a tabela onde nao havia, e
    # esta acrescenta a coluna na que ja' existia.
    _migrar_coluna_descricao_da_ficha,
    _migrar_coluna_anexos,
    _migrar_coluna_plano_aula,
    _migrar_tabela_aula_anexos,
    _migrar_tabela_lembretes,
    _migrar_tabelas_agenda,
    # Depois de _migrar_tabelas_agenda: ela cria a tabela em banco que ainda nao
    # a tinha, e esta aqui conserta a que ja' existia.
    _migrar_anexo_da_agenda_com_link,
    _migrar_anexo_da_aula_com_link,
    # Depois de _migrar_anexo_da_aula_com_link, e nao antes: aquela RECRIA
    # aula_anexos (DROP + RENAME), e uma coluna adicionada antes morreria junto
    # com a tabela velha — sem erro nenhum pra avisar.
    _migrar_data_do_anexo_da_aula,
    _migrar_tabela_aula_conteudos,
    # Por ULTIMO, e nao em qualquer ordem: _migrar_turma_aula recria a tabela
    # turmas (DROP + RENAME), e indice criado antes dela morreria junto com a
    # tabela velha, sem erro nenhum pra avisar.
    _migrar_unique_nome_da_turma,
    _migrar_tabelas_login,
    # Depois de _migrar_tabelas_login: ela cria a tabela em banco que ainda nao
    # a tinha (sem `email`), e esta acrescenta a coluna.
    _migrar_email_nas_tentativas_de_login,
    # Depois de _migrar_tabelas_login, pelo mesmo motivo da de cima: ela cria
    # `usuarios` sem `nome` em banco que ainda nao tinha a tabela.
    _migrar_nome_nos_usuarios,
    _migrar_indice_da_chamada,
    _migrar_banco_de_questoes,
    _migrar_planos_de_aula,
    _migrar_roteiros_de_aula,
    # Depois de _migrar_tabelas_login: convites referencia usuarios(id).
    _migrar_tabela_convites,
    # Depois de _migrar_planos_de_aula: precisa de planos_de_aula existindo.
    _migrar_professor_id,
)

# A versao do schema que ESTE codigo sabe montar: uma por migracao registrada.
#
# Contada, e nao escrita a mao, de proposito. A marca no banco (ver
# inicializar_banco) faz a migracao ser PULADA quando os numeros batem — e um
# numero manual esquecido faria producao pular uma migracao nova, ficando sem a
# coluna e quebrando a tela com "no such column". Contando a lista, o numero
# sobe junto com a migracao e o esquecimento deixa de ser possivel.
_VERSAO_DO_SCHEMA = len(_MIGRACOES)

# A chave dessa marca dentro de `schema_versao`.
_CHAVE_SCHEMA_COMPLETO = "schema_completo"


# Ja' migramos nesta execucao? Ver inicializar_banco.
_MIGRACAO_APLICADA = False


def esquecer_migracao_aplicada():
    """Faz a proxima inicializar_banco() consultar o banco de novo.

    Existe pro teste: cada teste monta um banco novo (tmp_path, :memory:), e sem
    isto o segundo veria a marca de processo deixada pelo primeiro e pularia a
    criacao do schema. Producao nunca chama.

    So' apaga a marca de PROCESSO. A do banco vive no proprio banco, e como cada
    teste tem banco novo, ela nasce zerada junto.
    """
    global _MIGRACAO_APLICADA
    _MIGRACAO_APLICADA = False


def _migrar_tudo(conn):
    """Cria o schema, roda as migracoes na ordem e carimba a versao."""
    conn.executescript(SCHEMA)
    for migrar in _MIGRACOES:
        migrar(conn)
    _marcar_versao_do_schema(conn, _CHAVE_SCHEMA_COMPLETO, _VERSAO_DO_SCHEMA)


def inicializar_banco(forcar=False):
    """Cria o schema e aplica as migracoes pendentes. Uma vez por BANCO.

    POR QUE HA' TRAVA (21/08/2026): as funcoes de gestao chamam isto ANTES de
    toda leitura — lembretes.listar() e' o caso vivo, e a razao e' boa (a API nao
    migra ao subir, e um banco antigo quebraria com "no such table"). Com o
    arquivo local isso custava ~0ms e ninguem via.

    Contra o Turso o mesmo codigo virou o gargalo do site: cada `PRAGMA
    table_info` / `ALTER TABLE` / `CREATE TABLE IF NOT EXISTS` e' uma viagem de
    rede completa. Medido em 21/08/2026: /visao-geral abria 4 conexoes (~8s pela
    rede) e /aulas, que soma /turmas + /visao-geral, levava 6s no site no ar.

    SAO DUAS TRAVAS, e cada uma cobre o furo da outra:

    1. `_MIGRACAO_APLICADA` (por PROCESSO) — a segunda chamada do mesmo processo
       nao toca no banco. Cobre as varias chamadas de uma mesma requisicao.

    2. `schema_versao` (por BANCO) — a primeira chamada de um processo NOVO
       tambem nao migra, se o banco ja' esta na versao deste codigo. Custa uma
       viagem: ler a marca.

    A segunda foi medida em 05/09/2026 e e' a que doi no site no ar: o Render
    hiberna, e o processo novo que acordava pagava 56 viagens (27 comandos do
    SCHEMA + 29 das migracoes) so' pra confirmar um banco que ja' estava pronto.
    Com a marca sao 56 -> 1.

    QUANDO VOLTA A MIGRAR: quando `_VERSAO_DO_SCHEMA` (o tamanho de _MIGRACOES)
    passa a marca gravada — ou seja, no primeiro boot depois de um deploy que
    acrescentou migracao. E' automatico: a versao e' CONTADA da lista, nunca
    escrita a mao.

    forcar=True refaz mesmo assim, pra quem precisa garantir
    (preparar_banco_na_nuvem, que cria o schema num destino recem-criado onde
    nao ha marca nenhuma pra ler).
    """
    global _MIGRACAO_APLICADA
    if _MIGRACAO_APLICADA and not forcar:
        return

    with get_connection() as conn:
        if forcar:
            _migrar_tudo(conn)
        else:
            # A leitura ja' cria `schema_versao` se ela nao existir — esta e' a
            # unica viagem que um banco em dia paga.
            if _ler_versao_do_schema(conn, _CHAVE_SCHEMA_COMPLETO) < _VERSAO_DO_SCHEMA:
                _migrar_tudo(conn)

    # So' depois de tudo ter passado: uma excecao no meio deixa a marca falsa, e
    # a proxima chamada retomaria de onde parou em vez de pular um banco meio
    # migrado.
    _MIGRACAO_APLICADA = True


def buscar_aula_atual(sala_id):
    """Cruza sala + dia + horario atual pra achar a AULA em curso agora.

    Substitui buscar_turma_atual: a agenda vive nas aulas agora. Junta aulas +
    turmas (a sala e' da turma) + materias (nome, opcional). Devolve a Row com a
    aula e o contexto da turma/materia, ou None se nao ha aula agendada pra esta
    sala/horario. O main usa turma_id pra abrir a sessao e grava aula_id nela.
    """
    with get_connection() as conn:
        return conn.execute(
            """
            SELECT a.id AS aula_id,
                   a.turma_id AS turma_id,
                   t.nome AS turma_nome,
                   t.sala_id AS sala_id,
                   a.dia_semana AS dia_semana,
                   a.hora_inicio AS hora_inicio,
                   a.hora_fim AS hora_fim,
                   a.materia_id AS materia_id,
                   m.nome AS materia_nome
            FROM aulas a
            JOIN turmas t ON t.id = a.turma_id
            LEFT JOIN materias m ON m.id = a.materia_id
            WHERE t.sala_id = ?
              AND a.dia_semana = CAST(strftime('%w', 'now', 'localtime') AS INTEGER)
              AND a.hora_inicio <= strftime('%H:%M', 'now', 'localtime')
              AND a.hora_fim    >  strftime('%H:%M', 'now', 'localtime')
            -- Duas aulas na mesma sala/dia/horario nao passam por cadastrar_aula
            -- (_conflito_de_horario bloqueia), mas dado editado na mao no banco
            -- faria o LIMIT 1 escolher uma linha diferente a cada consulta. Com
            -- o ORDER BY a escolha e' sempre a mesma.
            ORDER BY a.hora_inicio, a.id
            LIMIT 1
            """,
            (sala_id,),
        ).fetchone()


def buscar_turma_por_id(turma_id):
    """Busca uma turma pelo id, ou None se nao existe.

    Serve a selecao manual de turma (o professor escolhe qual turma iniciar
    pela tela de Camera, pra apresentar). Devolve a Row da turma (id/nome/sala_id);
    o caminho automatico usa buscar_aula_atual, que devolve as colunas da AULA mais
    o contexto da turma — quem chama trata as duas formas (ver main.py).
    """
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM turmas WHERE id = ? LIMIT 1",
            (turma_id,),
        ).fetchone()


def iniciar_sessao(turma_id, aula_id=None, professor_id=None):
    """Cria a sessao e ja marca todos os alunos da turma como ausentes por padrao.

    Assim, quem nunca for detectado durante a aula fica com presente=0 explicito
    (faltou) em vez de simplesmente nao ter linha nenhuma na chamada.

    aula_id (opcional): a aula em curso quando a captura ligou automatico. Fica
    NULL na selecao manual sem aula agendada — a sessao vale pela turma escolhida,
    so' nao carrega materia/horario de uma aula especifica.

    professor_id (opcional, papeis 03/10/2026): quem ligou a camera pelo app. E'
    o dono da sessao; NULL (modo automatico, sem app) cai pro dono da aula e,
    sem aula, so' o admin ve (ver cupcam/gestao/escopo.py).
    """
    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO sessoes (turma_id, aula_id, iniciada_em, professor_id) "
            "VALUES (?, ?, datetime('now', 'localtime'), ?)",
            (turma_id, aula_id, professor_id),
        )
        sessao_id = cursor.lastrowid

        alunos = conn.execute("SELECT ra FROM alunos WHERE turma_id = ?", (turma_id,)).fetchall()
        conn.executemany(
            "INSERT INTO chamada (sessao_id, aluno_ra) VALUES (?, ?)",
            [(sessao_id, aluno["ra"]) for aluno in alunos],
        )

        return sessao_id


def ler_inicio_da_sessao(sessao_id):
    """Quando a sessao comecou (`sessoes.iniciada_em`), ou None se ela nao existe.

    Existe pro estado ao vivo da camera poder dizer ha quanto tempo a captura
    esta no ar. O valor sai da PROPRIA linha da sessao, e nao de um relogio
    paralelo no Python: o horario que a tela mostra tem que ser o mesmo que
    ficou no registro da aula.

    Funcao separada, e nao um segundo retorno de `iniciar_sessao`: aquela
    assinatura e' usada em ~50 pontos (quase todos testes), e mudar o contrato
    de todos eles por um campo a mais seria risco sem ganho.
    """
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT iniciada_em FROM sessoes WHERE id = ?", (sessao_id,)
        ).fetchone()
        return linha["iniciada_em"] if linha is not None else None


def encerrar_sessao(sessao_id):
    with get_connection() as conn:
        conn.execute(
            "UPDATE sessoes SET encerrada_em = datetime('now', 'localtime') WHERE id = ?",
            (sessao_id,),
        )
        _fechar_periodo_de_modo(conn, sessao_id)


def _fechar_periodo_de_modo(conn, sessao_id):
    """Fecha o periodo de modo em aberto da sessao, se houver. Idempotente."""
    conn.execute(
        "UPDATE sessao_modos SET encerrado_em = datetime('now', 'localtime') "
        "WHERE sessao_id = ? AND encerrado_em IS NULL",
        (sessao_id,),
    )


def registrar_modo(sessao_id, modo):
    """Abre um periodo do `modo` nesta sessao e fecha o anterior.

    Chamada na troca de modo e no inicio da sessao. O relatorio usa esses
    periodos pra explicar por que um trecho da aula nao tem engajamento (fora
    do modo Aula a atencao nao e' medida — ver cupcam/modos.py).

    Nao grava periodo repetido: pedir o modo que ja esta ativo nao faz nada,
    entao um comando reenviado pelo site nao vira duas linhas coladas.
    """
    with get_connection() as conn:
        atual = conn.execute(
            "SELECT modo FROM sessao_modos WHERE sessao_id = ? AND encerrado_em IS NULL",
            (sessao_id,),
        ).fetchone()
        if atual is not None and atual["modo"] == modo:
            return

        _fechar_periodo_de_modo(conn, sessao_id)
        conn.execute(
            "INSERT INTO sessao_modos (sessao_id, modo, iniciado_em) "
            "VALUES (?, ?, datetime('now', 'localtime'))",
            (sessao_id, modo),
        )


def listar_modos_da_sessao(sessao_id):
    """Periodos de modo da sessao, do mais antigo pro mais novo."""
    with get_connection() as conn:
        return conn.execute(
            "SELECT modo, iniciado_em, encerrado_em FROM sessao_modos "
            "WHERE sessao_id = ? ORDER BY id",
            (sessao_id,),
        ).fetchall()


def reconciliar_sessoes_abertas():
    """Fecha sessoes que ficaram sem `encerrada_em` porque o processo morreu.

    O encerramento normal passa pelo `finally` do main, que chama
    encerrar_sessao(). Quando a camera e' morta de repente — TerminateProcess
    (o SIGTERM de ultimo recurso do desligar()), queda de energia, crash — esse
    `finally` nao roda e a sessao fica aberta pra sempre. Como "em andamento" e'
    definido por `encerrada_em IS NULL`, sem limite de tempo, o site mostra a
    aula como AO VIVO indefinidamente: apareceu de verdade, com uma sessao de
    24/07 ainda piscando "AO VIVO" no dia 28/07.

    O horario de fechamento vem da ULTIMA LEITURA DE ENGAJAMENTO da sala dentro
    da janela da sessao — a ultima prova de que a camera estava viva. Sem
    nenhuma leitura (sessao que nao chegou a produzir dado), cai no proprio
    `iniciada_em`, o que da duracao zero. Deliberadamente NAO usamos
    datetime('now'): marcaria uma aula de dias atras como encerrada agora,
    inventando uma sessao de varios dias e sujando toda a analise que le
    duracao.

    So' deve ser chamada quando NAO ha camera em execucao — uma sessao aberta
    com o processo vivo esta legitimamente em andamento. Quem chama garante
    isso (ver `ligar()` em cupcam/web/camera_control.py).

    Devolve a lista de ids reconciliados (vazia quando nao havia nenhuma), pra
    quem chama poder logar o que foi corrigido.
    """
    with get_connection() as conn:
        abertas = conn.execute(
            """
            SELECT s.id, s.iniciada_em, t.sala_id
            FROM sessoes s
            JOIN turmas t ON t.id = s.turma_id
            WHERE s.encerrada_em IS NULL
            ORDER BY s.id
            """
        ).fetchall()

        reconciliadas = []
        for sessao in abertas:
            # A leitura tem que ser DESTA sessao: da sala certa e depois do
            # inicio. O limite superior e' o inicio da proxima sessao da mesma
            # sala (quando existe), senao leituras de uma sessao posterior —
            # normal, ja que a mesma sala roda varias aulas — entrariam aqui e
            # esticariam o encerramento pra frente.
            proxima = conn.execute(
                """
                SELECT MIN(s.iniciada_em) AS inicio
                FROM sessoes s
                JOIN turmas t ON t.id = s.turma_id
                WHERE t.sala_id = ? AND s.iniciada_em > ?
                """,
                (sessao["sala_id"], sessao["iniciada_em"]),
            ).fetchone()["inicio"]

            if proxima is None:
                ultima = conn.execute(
                    "SELECT MAX(registrado_em) AS fim FROM engajamento "
                    "WHERE sala_id = ? AND registrado_em >= ?",
                    (sessao["sala_id"], sessao["iniciada_em"]),
                ).fetchone()["fim"]
            else:
                ultima = conn.execute(
                    "SELECT MAX(registrado_em) AS fim FROM engajamento "
                    "WHERE sala_id = ? AND registrado_em >= ? AND registrado_em < ?",
                    (sessao["sala_id"], sessao["iniciada_em"], proxima),
                ).fetchone()["fim"]

            conn.execute(
                "UPDATE sessoes SET encerrada_em = ? WHERE id = ?",
                (ultima or sessao["iniciada_em"], sessao["id"]),
            )
            reconciliadas.append(sessao["id"])

        return reconciliadas


def marcar_presenca(sessao_id, aluno_ra):
    """Marca presente=1 na linha da chamada, criando-a se ainda nao existir.

    iniciar_sessao ja cria a linha (presente=0) pra todo mundo que estava na
    turma no inicio da aula. Mas um aluno cadastrado/movido pra turma depois
    da sessao ja ter comecado (Fase 6 — roster dinamico) nao tem essa linha
    pre-criada: sem o INSERT abaixo, o UPDATE nao acharia nenhuma linha e o
    reconhecimento seria descartado em silencio, sem erro nenhum.
    """
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT id FROM chamada WHERE sessao_id = ? AND aluno_ra = ?",
            (sessao_id, aluno_ra),
        ).fetchone()

        if linha is None:
            conn.execute(
                """
                INSERT INTO chamada (sessao_id, aluno_ra, detectado_automaticamente, presente)
                VALUES (?, ?, 1, 1)
                """,
                (sessao_id, aluno_ra),
            )
        else:
            conn.execute(
                "UPDATE chamada SET detectado_automaticamente = 1, presente = 1 WHERE id = ?",
                (linha["id"],),
            )


def confirmar_presenca_professor(sessao_id, aluno_ra, presente):
    """Grava a decisao do professor sobre a presenca de um aluno (via site/API).

    Marca confirmado_professor=1 e define presente conforme o professor decidiu
    (True/False — ele pode tanto confirmar quanto corrigir a deteccao automatica,
    inclusive marcar falta). detectado_automaticamente NAO e' tocado: a linha
    guarda as duas fontes lado a lado (o que a camera viu x o que o professor
    disse), como o schema da chamada foi desenhado pra permitir.

    Se a linha da chamada nao existe (aluno cadastrado na turma depois do inicio
    da sessao — mesmo caso do roster dinamico em marcar_presenca), cria a linha.
    sessao_id/aluno_ra inexistentes estouram sqlite3.IntegrityError (FK ligada em
    get_connection) — quem chama (a API) traduz isso pra 404.
    """
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT id FROM chamada WHERE sessao_id = ? AND aluno_ra = ?",
            (sessao_id, aluno_ra),
        ).fetchone()

        # Instante da confirmacao (feature F6). Carimbado nos DOIS caminhos: a
        # linha criada na hora (aluno cadastrado depois do inicio da sessao)
        # conta igual pro cronometro — se so' o UPDATE carimbasse, uma chamada
        # feita numa turma recem-mexida sairia mais rapida do que foi.
        #
        # datetime('now', 'localtime') no SQL, e nao datetime.now() no Python:
        # e' o padrao do resto do arquivo (iniciar_sessao, encerrar_sessao), e o
        # 'localtime' importa — um timestamp em UTC aqui ja' foi bug real neste
        # projeto, em 03/07/2026.
        if linha is None:
            conn.execute(
                """
                INSERT INTO chamada
                    (sessao_id, aluno_ra, presente, confirmado_professor, confirmada_em)
                VALUES (?, ?, ?, 1, datetime('now', 'localtime'))
                """,
                (sessao_id, aluno_ra, 1 if presente else 0),
            )
        else:
            conn.execute(
                "UPDATE chamada SET presente = ?, confirmado_professor = 1, "
                "confirmada_em = datetime('now', 'localtime') WHERE id = ?",
                (1 if presente else 0, linha["id"]),
            )


def marcar_abertura_da_chamada(sessao_id):
    """Carimba quando o professor ABRIU a tela de chamada (feature F6).

    So' grava na PRIMEIRA vez. Se ele sai da tela e volta, o marco zero continua
    sendo a primeira abertura: reabrir a tela nao "reinicia" a tarefa, e deixar
    reiniciar faria a chamada mais lenta (aquela em que ele se perdeu e voltou)
    aparecer como a mais rapida — exatamente ao contrario do que a medicao
    existe pra mostrar.

    Devolve True quando carimbou, False quando ja' havia marca. Silencioso pra
    sessao inexistente: e' instrumentacao, e nunca pode derrubar a tela de
    chamada, que e' o que o professor precisa fazer.
    """
    with get_connection() as conn:
        alteradas = conn.execute(
            "UPDATE sessoes SET chamada_aberta_em = datetime('now', 'localtime') "
            "WHERE id = ? AND chamada_aberta_em IS NULL",
            (sessao_id,),
        ).rowcount
    return alteradas > 0


def medir_tempo_da_chamada(sessao_id):
    """Quanto tempo a chamada desta sessao levou (feature F6).

    Devolve None quando nao da' pra medir — sessao inexistente, chamada nunca
    aberta, ou nenhuma confirmacao. None significa "nao cronometrada", e quem le
    NUNCA deve trocar isso por zero: uma chamada que nao foi medida apareceria
    como instantanea, que e' a mentira mais conveniente possivel aqui.

    O relogio corre da ABERTURA da tela ate' a ULTIMA confirmacao. Comecar no
    primeiro clique mediria so' do segundo aluno em diante — justamente o trecho
    que o sistema torna rapido, escondendo a demora de carregar a tela, que e' a
    parte que o professor sente.
    """
    with get_connection() as conn:
        linha = conn.execute(
            """SELECT s.chamada_aberta_em AS abertura,
                      MAX(c.confirmada_em) AS ultima,
                      COUNT(c.confirmada_em) AS confirmados,
                      (SELECT COUNT(*) FROM chamada WHERE sessao_id = s.id) AS total
                 FROM sessoes s
                 LEFT JOIN chamada c ON c.sessao_id = s.id
                WHERE s.id = ?""",
            (sessao_id,),
        ).fetchone()

    if linha is None or not linha["abertura"] or not linha["ultima"]:
        return None

    inicio = datetime.datetime.strptime(linha["abertura"], "%Y-%m-%d %H:%M:%S")
    fim = datetime.datetime.strptime(linha["ultima"], "%Y-%m-%d %H:%M:%S")
    segundos = (fim - inicio).total_seconds()
    if segundos < 0:
        # Relogio do sistema mexido no meio da chamada. Melhor dizer "nao sei"
        # que devolver duracao negativa pra tela formatar.
        return None

    return {
        "sessao_id": sessao_id,
        "segundos": round(segundos, 1),
        "alunos_confirmados": linha["confirmados"],
        "alunos_na_turma": linha["total"],
        "aberta_em": linha["abertura"],
        "ultima_confirmacao_em": linha["ultima"],
    }


def registrar_engajamento(sala_id, media_pessoas_por_frame, percentuais):
    """Grava uma leitura coletiva e anonima de engajamento (Fase 2).

    Independente de turma/sessao de chamada — engajamento e' anonimo por
    principio do projeto e continua sendo registrado mesmo sem turma agendada
    pra sala/horario atual (o que so desativa a chamada, nao o engajamento).
    """
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO engajamento (sala_id, registrado_em, media_pessoas_por_frame, percentuais_json)
            VALUES (?, datetime('now', 'localtime'), ?, ?)
            """,
            (sala_id, media_pessoas_por_frame, json.dumps(percentuais)),
        )


def registrar_insight(sala_id, sessao_id, tipo, payload):
    """Grava um insight ja calculado (Fase 8) pra o site ler depois da aula.

    gerado_em usa datetime('now', 'localtime') como todas as outras funcoes de
    escrita — o projeto ja teve bug de timestamp em UTC, entao aqui tambem
    marcamos no horario local pra bater com iniciada_em/encerrada_em das sessoes.

    ensure_ascii=False mantem acentos legiveis no JSON (o payload de recomendacao
    tem texto em portugues pro professor), em vez de virar \\uXXXX.
    """
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO insights (sala_id, sessao_id, tipo, payload_json, gerado_em)
            VALUES (?, ?, ?, ?, datetime('now', 'localtime'))
            """,
            (sala_id, sessao_id, tipo, json.dumps(payload, ensure_ascii=False)),
        )


def buscar_engajamento_da_sessao(sala_id, inicio, fim):
    """Devolve as leituras de engajamento de uma sala num intervalo de tempo.

    inicio e fim sao strings no mesmo formato de registrado_em ("YYYY-MM-DD
    HH:MM:SS"); o BETWEEN e' inclusivo nas duas pontas. Ordena por registrado_em
    porque os insights de queda de atencao dependem da ordem cronologica das
    leituras (janelas consecutivas).
    """
    with get_connection() as conn:
        return conn.execute(
            """
            SELECT * FROM engajamento
            WHERE sala_id = ?
              AND registrado_em BETWEEN ? AND ?
            ORDER BY registrado_em
            """,
            (sala_id, inicio, fim),
        ).fetchall()


def gravar_transcricao(sessao_id, texto, modelo, duracao_seg, trechos, dias_retencao=60):
    """Grava a transcricao da sessao e seus trechos. Devolve o id criado.

    `trechos`: lista de dicts {segundo_inicio, segundo_fim, texto}. Lista vazia e'
    valida (audio sem fala reconhecida).

    `dias_retencao` e' parametro em vez de constante fixa pra o teste poder criar
    uma transcricao ja expirada sem esperar 60 dias.

    NOTA: isto e' um atalho de TESTE (insere ja pronta, num INSERT so'). O
    caminho de PRODUCAO agora e' iniciar_transcricao + concluir_transcricao,
    que separa a criacao da linha (antes de transcrever) da conclusao — o que
    da' estado 'transcrevendo' enquanto roda. Esta funcao nao grava `estado`
    de proposito: a coluna tem DEFAULT 'pronta', que e' o valor certo pra uma
    transcricao que ja nasce concluida.
    """
    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO transcricoes "
            "(sessao_id, texto, modelo, duracao_seg, gerada_em, expira_em) "
            "VALUES (?, ?, ?, ?, datetime('now', 'localtime'), "
            "        datetime('now', 'localtime', ?))",
            (sessao_id, texto, modelo, duracao_seg, f"{dias_retencao} days"),
        )
        transcricao_id = cursor.lastrowid
        conn.executemany(
            "INSERT INTO transcricao_trechos "
            "(transcricao_id, segundo_inicio, segundo_fim, texto) VALUES (?, ?, ?, ?)",
            [
                (transcricao_id, t["segundo_inicio"], t["segundo_fim"], t["texto"])
                for t in trechos
            ],
        )
        return transcricao_id


def buscar_transcricao_da_sessao(sessao_id):
    """Transcricao da sessao com seus trechos, ou None se a aula nao tem audio.

    None e' resultado normal: gravar audio e' opcional e desligado por padrao.
    """
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT id, texto, modelo, duracao_seg, gerada_em, expira_em, estado, erro "
            "FROM transcricoes WHERE sessao_id = ? ORDER BY id DESC LIMIT 1",
            (sessao_id,),
        ).fetchone()
        if linha is None:
            return None

        trechos = conn.execute(
            "SELECT segundo_inicio, segundo_fim, texto FROM transcricao_trechos "
            "WHERE transcricao_id = ? ORDER BY segundo_inicio, id",
            (linha["id"],),
        ).fetchall()

    resultado = dict(linha)
    resultado["trechos"] = [dict(t) for t in trechos]
    return resultado


def apagar_transcricoes_expiradas():
    """Apaga transcricoes que passaram do prazo, com seus trechos. Devolve quantas.

    Chamada no inicio da sessao seguinte: o sistema ja passa por ali, entao a
    limpeza nao precisa de cron nem de processo extra.
    """
    with get_connection() as conn:
        expiradas = [
            linha["id"]
            for linha in conn.execute(
                "SELECT id FROM transcricoes WHERE expira_em <= datetime('now', 'localtime')"
            )
        ]
        if not expiradas:
            return 0

        marcadores = ",".join("?" for _ in expiradas)
        # Trechos primeiro: a FK aponta pra transcricoes, e o projeto liga
        # PRAGMA foreign_keys em get_connection.
        conn.execute(
            f"DELETE FROM transcricao_trechos WHERE transcricao_id IN ({marcadores})",
            expiradas,
        )
        conn.execute(f"DELETE FROM transcricoes WHERE id IN ({marcadores})", expiradas)
        return len(expiradas)


# Estados de uma transcricao. Constantes em vez de string solta pra um erro de
# digitacao virar AttributeError na hora, e nao um estado que a tela nao entende.
ESTADO_TRANSCREVENDO = "transcrevendo"
ESTADO_PRONTA = "pronta"
ESTADO_FALHOU = "falhou"

# Estados de uma lousa. Mesmo vocabulario da transcricao pela mesma razao: a
# tela precisa distinguir "ainda processando" de "processou e deu nisso".
ESTADO_LOUSA_LENDO = "lendo"
ESTADO_LOUSA_PRONTA = "pronta"
ESTADO_LOUSA_FALHOU = "falhou"


def iniciar_transcricao(
    sessao_id, duracao_seg=None, dias_retencao=60, gravacao_iniciada_em=None
):
    """Cria a linha da transcricao ANTES de transcrever. Devolve o id.

    Nasce com texto vazio e modelo vazio de proposito: o que importa neste
    momento e' existir, pra tela poder dizer "transcrevendo" em vez de "esta
    aula nao teve audio" — que eram indistinguiveis quando a linha so' nascia no
    sucesso.

    `duracao_seg` chega JA AQUI (nao so' no concluir) porque e' o unico estado em
    que o prazo de timeout de `_estado_efetivo` a consulta: enquanto ela nascia
    NULL, `duracao * FATOR_TIMEOUT_TRANSCRICAO` dava sempre zero e toda
    transcricao caia no piso de 600s. Uma aula de 90 min, que deveria ter 15h de
    folga, era exibida como "falhou" apos 10 min — e o "tentar de novo" da tela
    disparava um segundo processo em cima do mesmo WAV.

    Continua aceitando None: `_duracao_do_wav` devolve None num WAV ilegivel, e
    nesse caso o piso de 600s e' justamente a rede de seguranca.

    `expira_em` ja e' calculado aqui: o prazo conta do momento em que o audio
    foi capturado, nao de quando o modelo terminou.

    `gravacao_iniciada_em` ("YYYY-MM-DD HH:MM:SS") e' o instante em que o
    microfone abriu — a ancora que converte o tempo relativo dos trechos em
    horario de relogio. Aceita None: audio gravado antes desta coluna existir,
    ou caminho que nao sabe informar. Nesse caso o cruzamento com engajamento
    fica indisponivel pra aquela aula, e quem le trata como "nao da' pra dizer"
    em vez de estimar.
    """
    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO transcricoes "
            "(sessao_id, texto, modelo, duracao_seg, gerada_em, expira_em, estado, "
            " gravacao_iniciada_em) "
            "VALUES (?, '', '', ?, datetime('now', 'localtime'), "
            "        datetime('now', 'localtime', ?), ?, ?)",
            (
                sessao_id,
                duracao_seg,
                f"{dias_retencao} days",
                ESTADO_TRANSCREVENDO,
                gravacao_iniciada_em,
            ),
        )
        return cursor.lastrowid


def concluir_transcricao(transcricao_id, texto, modelo, duracao_seg, trechos):
    """Marca a transcricao como pronta e grava texto + trechos.

    Substitui a antiga gravar_transcricao no caminho de sucesso: agora a linha
    ja existe, entao isto e' UPDATE + INSERT dos trechos.
    """
    with get_connection() as conn:
        conn.execute(
            "UPDATE transcricoes SET texto = ?, modelo = ?, duracao_seg = ?, "
            "estado = ?, erro = NULL WHERE id = ?",
            (texto, modelo, duracao_seg, ESTADO_PRONTA, transcricao_id),
        )
        conn.executemany(
            "INSERT INTO transcricao_trechos "
            "(transcricao_id, segundo_inicio, segundo_fim, texto) VALUES (?, ?, ?, ?)",
            [
                (transcricao_id, t["segundo_inicio"], t["segundo_fim"], t["texto"])
                for t in trechos
            ],
        )


def falhar_transcricao(transcricao_id, erro):
    """Marca a transcricao como falha, guardando o motivo.

    O motivo aparece na tela pro professor: ele le isso horas depois da aula,
    sem acesso ao log, e "nao foi possivel transcrever" sozinho nao diz se
    faltou o modelo, se o WAV estava corrompido ou se o disco encheu.
    """
    with get_connection() as conn:
        conn.execute(
            "UPDATE transcricoes SET estado = ?, erro = ? WHERE id = ?",
            (ESTADO_FALHOU, str(erro), transcricao_id),
        )


# --- lousas (modo Lousa) -----------------------------------------------------
#
# A tabela `lousas` guarda a foto do quadro e o texto lido dela. Ver a nota no
# SCHEMA sobre por que esta e' a unica tabela do projeto com frame de video.


def registrar_lousa(sessao_id, imagem, dias_retencao=60):
    """Grava o quadro capturado e devolve o id. O texto vem depois.

    Nasce em 'lendo' e sem texto pelo mesmo motivo de iniciar_transcricao: a
    linha precisa EXISTIR antes de haver resposta do modelo, pra tela poder
    dizer "lendo o quadro" em vez de deixar o professor achando que a captura
    se perdeu.

    A separacao tambem e' de arquitetura: quem captura e' o processo da camera,
    que nao pode fazer chamada de rede no ciclo de frames; quem le e' a API,
    depois. Ver cupcam/ia/lousa.py.

    `expira_em` conta do momento da CAPTURA, nao de quando o modelo respondeu —
    o prazo e' sobre a imagem existir, e ela existe desde agora.
    """
    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO lousas "
            "(sessao_id, imagem, estado, capturada_em, expira_em) "
            "VALUES (?, ?, ?, datetime('now', 'localtime'), "
            "        datetime('now', 'localtime', ?))",
            (sessao_id, imagem, ESTADO_LOUSA_LENDO, f"{dias_retencao} days"),
        )
        return cursor.lastrowid


def buscar_lousa(lousa_id):
    """A lousa completa, COM a imagem. None se nao existir.

    Usada por quem precisa dos bytes: a rota da imagem e a leitura pelo Gemini.
    Pra montar a tela do relatorio use listar_lousas_da_sessao, que nao carrega
    os JPEGs.
    """
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT id, sessao_id, imagem, texto, modelo, estado, erro, "
            "       capturada_em, expira_em "
            "FROM lousas WHERE id = ?",
            (lousa_id,),
        ).fetchone()
    return dict(linha) if linha is not None else None


def listar_lousas_da_sessao(sessao_id):
    """Lousas da aula, da mais antiga pra mais nova, SEM a imagem.

    Sem a imagem de proposito: a tela mostra o texto e busca cada JPEG por uma
    rota propria, entao trazer os bytes aqui inflaria a resposta com dado que
    ninguem ia usar naquele momento.

    Ordem cronologica porque as lousas contam a evolucao do quadro ao longo da
    aula — a segunda captura continua a primeira.
    """
    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT id, sessao_id, texto, modelo, estado, erro, "
            "       capturada_em, expira_em "
            "FROM lousas WHERE sessao_id = ? ORDER BY capturada_em, id",
            (sessao_id,),
        ).fetchall()
    return [dict(linha) for linha in linhas]


def concluir_lousa(lousa_id, texto, modelo):
    """Guarda o texto lido do quadro e marca como pronta."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE lousas SET texto = ?, modelo = ?, estado = ?, erro = NULL "
            "WHERE id = ?",
            (texto, modelo, ESTADO_LOUSA_PRONTA, lousa_id),
        )


def falhar_lousa(lousa_id, erro):
    """Marca a leitura como falha, guardando o motivo pro professor ler na tela.

    A imagem CONTINUA guardada: o quadro foi capturado de verdade, e o que
    falhou foi so' a leitura. Apagar a foto aqui faria o professor perder o
    registro por causa de uma cota estourada.
    """
    with get_connection() as conn:
        conn.execute(
            "UPDATE lousas SET estado = ?, erro = ? WHERE id = ?",
            (ESTADO_LOUSA_FALHOU, str(erro), lousa_id),
        )


def apagar_lousas_expiradas():
    """Apaga lousas que passaram do prazo. Devolve quantas.

    Chamada no inicio da sessao seguinte, no mesmo gancho de
    apagar_transcricoes_expiradas: sem cron, sem processo extra.

    E' o que garante que a excecao de privacidade tem FIM — a imagem sai junto
    com a linha, porque o JPEG mora no proprio banco (coluna BLOB) e nao num
    arquivo que poderia sobreviver a ela.
    """
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM lousas WHERE expira_em <= datetime('now', 'localtime')"
        )
        return cursor.rowcount


# --- conteudos_aula (feature C) ----------------------------------------------
#
# O registro do que foi ensinado. Ver a nota no SCHEMA sobre por que esta tabela
# nao expira enquanto a transcricao que a originou expira em 60 dias.

# Fontes possiveis do registro. Constantes em vez de string solta pelo mesmo
# motivo dos ESTADO_*: erro de digitacao vira AttributeError na hora, e nao uma
# fonte que a tela nao sabe exibir.
FONTE_TRANSCRICAO = "transcricao"
FONTE_LOUSA = "lousa"
FONTE_TRANSCRICAO_E_LOUSA = "transcricao+lousa"
FONTE_NENHUMA = "nenhuma"


def registrar_conteudo(sessao_id, topicos, resumo, ate_onde, fonte, modelo=None):
    """Grava o conteudo da aula. Devolve o id, ou None se nao gravou.

    Quatro caminhos, e nenhum levanta excecao -- `pos_sessao` (aula com audio)
    e `main` (aula sem audio) podem disparar pra mesma sessao, e a segunda
    chamada precisa ser inofensiva:

    - nao ha registro                         -> cria e devolve o id novo
    - ha registro EDITADO                     -> nao toca em nada, devolve None
    - ha registro nao editado, fonte 'nenhuma' -> nao toca em nada, devolve None
    - ha registro nao editado, fonte real      -> atualiza, devolve o id existente

    O segundo caminho e' a garantia de que a correcao manual do professor
    sobrevive a um reprocessamento da transcricao.

    O terceiro caminho existe por um cenario concreto (Task 7): o `finally` do
    `main.py` grava um registro VAZIO (fonte 'nenhuma') no encerramento da
    aula sem audio, e o `pos_sessao` pode ter registrado a aula com a
    transcricao real instantes antes. Sem esta guarda, o vazio venceria e
    apagaria o conteudo bom -- um registro sem fonte e' sempre mais pobre que
    um que tem conteudo, entao ele nunca substitui um registro existente.

    `topicos` e' lista de strings; vai pro banco como JSON. ensure_ascii=False
    mantem acento legivel, igual a registrar_insight.
    """
    with get_connection() as conn:
        # SELECT previo: caminho normal, e o que distingue "existe e foi
        # editado" (segundo caminho) de "existe e pode ser atualizado"
        # (quarto caminho). O ON CONFLICT abaixo e' so' a rede de seguranca
        # pra quando dois PROCESSOS passam por este SELECT ao mesmo tempo --
        # ver a nota do indice unico no SCHEMA.
        ja_existe = conn.execute(
            "SELECT id, editado_em FROM conteudos_aula WHERE sessao_id = ? LIMIT 1",
            (sessao_id,),
        ).fetchone()
        if ja_existe is not None:
            if ja_existe["editado_em"] is not None:
                return None
            if fonte == FONTE_NENHUMA:
                return None
            conn.execute(
                "UPDATE conteudos_aula SET topicos_json = ?, resumo = ?, "
                "       ate_onde = ?, fonte = ?, modelo = ?, "
                "       gerado_em = datetime('now', 'localtime') "
                "WHERE id = ?",
                (
                    json.dumps(list(topicos or []), ensure_ascii=False),
                    resumo or "",
                    ate_onde or "",
                    fonte,
                    modelo,
                    ja_existe["id"],
                ),
            )
            return ja_existe["id"]

        # ON CONFLICT DO NOTHING: se outro processo inseriu a linha entre o
        # SELECT acima e este INSERT, o indice unico rejeita silenciosamente
        # em vez de estourar IntegrityError. `cursor.lastrowid` NAO e'
        # confiavel aqui -- em conflito ele mantem o valor da ultima insercao
        # bem-sucedida da conexao, nao zero nem None. `cursor.rowcount` e' o
        # jeito correto de saber se a linha foi mesmo inserida (1) ou
        # ignorada por conflito (0).
        cursor = conn.execute(
            "INSERT INTO conteudos_aula "
            "(sessao_id, topicos_json, resumo, ate_onde, fonte, modelo, gerado_em) "
            "VALUES (?, ?, ?, ?, ?, ?, datetime('now', 'localtime')) "
            "ON CONFLICT(sessao_id) DO NOTHING",
            (
                sessao_id,
                json.dumps(list(topicos or []), ensure_ascii=False),
                resumo or "",
                ate_onde or "",
                fonte,
                modelo,
            ),
        )
        if cursor.rowcount == 0:
            # Perdeu a corrida: outro processo ja gravou. Mesmo contrato do
            # primeiro caminho tomado por este processo -- "ja existia".
            return None
        return cursor.lastrowid


def buscar_conteudo_da_sessao(sessao_id):
    """O conteudo registrado de uma aula, ou None se ainda nao ha nenhum.

    `topicos` volta ja desserializado como lista — quem chama nunca precisa
    saber que a coluna e' JSON. JSON invalido (linha editada na mao no banco)
    vira lista vazia em vez de estourar: o resumo continua legivel, que e' o que
    o professor foi ver.
    """
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT id, sessao_id, topicos_json, resumo, ate_onde, fonte, "
            "       modelo, gerado_em, editado_em "
            "FROM conteudos_aula WHERE sessao_id = ? ORDER BY id DESC LIMIT 1",
            (sessao_id,),
        ).fetchone()
    if linha is None:
        return None

    resultado = dict(linha)
    bruto = resultado.pop("topicos_json")
    try:
        topicos = json.loads(bruto)
    except (TypeError, ValueError):
        topicos = []
    resultado["topicos"] = topicos if isinstance(topicos, list) else []
    return resultado


def editar_conteudo(sessao_id, topicos, resumo, ate_onde):
    """Grava a correcao do professor. Devolve True, ou False se nao ha registro.

    Carimbar `editado_em` e' o que protege esta versao de ser sobrescrita por
    uma geracao automatica posterior (ver registrar_conteudo).

    `fonte` e `modelo` NAO sao tocados de proposito: eles contam de onde o texto
    original veio, e essa historia continua valendo depois da edicao.
    """
    with get_connection() as conn:
        cursor = conn.execute(
            "UPDATE conteudos_aula SET topicos_json = ?, resumo = ?, "
            "       ate_onde = ?, editado_em = datetime('now', 'localtime') "
            "WHERE sessao_id = ?",
            (
                json.dumps(list(topicos or []), ensure_ascii=False),
                resumo or "",
                ate_onde or "",
                sessao_id,
            ),
        )
        return cursor.rowcount > 0


def listar_conteudos_da_turma(turma_id, limite=20, professor_id=None):
    """Conteudos registrados de uma turma, do mais recente pro mais antigo.

    E' a consulta que as features D ("onde parei nesta turma?") e I (diario de
    classe) vao consumir. Entra agora, mesmo sem consumidor imediato, pelo mesmo
    motivo de transcricao_trechos: e' trivial de escrever junto das outras e
    evita reabrir este modulo depois.

    Traz `sessao_iniciada_em` no join porque "quando foi essa aula" e' a
    primeira coisa que quem le precisa saber, e vem da sessao, nao do registro.
    Traz tambem a `materia` (nome da materia), que vem de sessoes.aula_id ->
    aulas.materia_id -> materias.nome; a chave e' None se a sessao nao tem
    aula associada (camera ligada fora da grade).

    `professor_id` (papeis, 03/10/2026): so' as sessoes de que ele e' dono
    (quem ligou a camera; sem isso, o dono da aula).
    """
    filtro, parametros = "", (turma_id, limite)
    if professor_id is not None:
        filtro = "AND COALESCE(s.professor_id, aulas.professor_id) = ? "
        parametros = (turma_id, professor_id, limite)
    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT c.id, c.sessao_id, c.topicos_json, c.resumo, c.ate_onde, "
            "       c.fonte, c.modelo, c.gerado_em, c.editado_em, "
            "       s.iniciada_em AS sessao_iniciada_em, "
            "       materias.nome AS materia "
            "FROM conteudos_aula c "
            "JOIN sessoes s ON s.id = c.sessao_id "
            "LEFT JOIN aulas ON aulas.id = s.aula_id "
            "LEFT JOIN materias ON materias.id = aulas.materia_id "
            "WHERE s.turma_id = ? "
            + filtro
            + "ORDER BY s.iniciada_em DESC, c.id DESC "
            "LIMIT ?",
            parametros,
        ).fetchall()

    resultado = []
    for linha in linhas:
        item = dict(linha)
        bruto = item.pop("topicos_json")
        try:
            topicos = json.loads(bruto)
        except (TypeError, ValueError):
            topicos = []
        item["topicos"] = topicos if isinstance(topicos, list) else []
        resultado.append(item)
    return resultado


def _linha_de_conteudo(linha):
    """Linha crua da consulta -> dict com `topicos` ja' desserializado.

    Compartilhada pelas duas consultas de conteudo por sessao: `topicos_json`
    invalido vira lista vazia em vez de estourar, porque uma aula com JSON
    corrompido nao pode derrubar o material das outras.
    """
    item = dict(linha)
    bruto = item.pop("topicos_json")
    try:
        topicos = json.loads(bruto) if bruto is not None else []
    except (TypeError, ValueError):
        topicos = []
    item["topicos"] = topicos if isinstance(topicos, list) else []
    return item


def listar_sessoes_por_id_com_conteudo(sessao_ids, turma_id=None, professor_id=None):
    """As sessoes pedidas por ID, com o conteudo registrado quando existe.

    Irma de `listar_sessoes_da_turma_com_conteudo`: mesmos campos e mesma
    semantica de `id` None ("a sessao nunca foi processada"), mas o corte vem
    de uma LISTA DE IDS em vez do "ultimas N da turma". Serve o caminho em que
    o professor ANEXA aulas especificas no chat (09/08/2026) — ele escolheu os
    chips na tela, entao nao ha "ultimas N" nenhuma pra pedir.

    `turma_id` filtra por turma quando informado. Nao e' redundante com a
    checagem de quem chama: o material sai com o nome de uma turma no topo, e
    uma sessao de outra turma dentro dele viraria materia que aquela turma
    nunca teve. Quem chama compara os tamanhos pra saber se algo foi barrado.

    A ordem e' cronologica (mais recente primeiro), NAO a ordem dos ids
    recebidos: o professor clica nos chips em qualquer ordem, e o aluno le' a
    materia na sequencia em que ela foi dada.

    Lista vazia devolve lista vazia, sem ir ao banco — um `IN ()` vazio e' erro
    de sintaxe no SQLite.
    """
    ids = list(sessao_ids or [])
    if not ids:
        return []

    # Placeholders parametrizados, nunca interpolacao: os ids chegam de fora
    # (o modelo os repassa do que a tela mandou).
    marcadores = ",".join("?" for _ in ids)
    condicao_de_turma = " AND s.turma_id = ?" if turma_id is not None else ""
    parametros = [*ids, turma_id] if turma_id is not None else list(ids)
    # Papeis (03/10/2026): sessao de outro dono some como se o id nao existisse.
    if professor_id is not None:
        condicao_de_turma += " AND COALESCE(s.professor_id, aulas.professor_id) = ?"
        parametros.append(professor_id)

    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT c.id, c.topicos_json, c.resumo, c.ate_onde, "
            "       c.fonte, c.modelo, c.gerado_em, c.editado_em, "
            "       s.id AS sessao_id, "
            "       s.iniciada_em AS sessao_iniciada_em, "
            "       materias.nome AS materia "
            "FROM sessoes s "
            "LEFT JOIN conteudos_aula c ON c.sessao_id = s.id "
            "LEFT JOIN aulas ON aulas.id = s.aula_id "
            "LEFT JOIN materias ON materias.id = aulas.materia_id "
            f"WHERE s.id IN ({marcadores}){condicao_de_turma} "
            "ORDER BY s.iniciada_em DESC, s.id DESC",
            parametros,
        ).fetchall()

    return [_linha_de_conteudo(linha) for linha in linhas]


def listar_sessoes_da_turma_com_conteudo(turma_id, limite=20, professor_id=None):
    """As N ultimas SESSOES (aulas que aconteceram) de uma turma, com o
    conteudo registrado quando existe.

    Existe separada de `listar_conteudos_da_turma` por um bug real (feature E,
    review de 06/08/2026): aquela consulta parte de `conteudos_aula` com JOIN
    simples, entao uma sessao SEM linha em `conteudos_aula` e' invisivel pra
    ela — o `LIMIT` conta linhas registradas, nao aulas ocorridas. No banco
    real, 27 das 34 sessoes nao tinham linha (e' o caso DOMINANTE, nao
    excecao: `registrar_conteudo_da_sessao` so' grava a linha vazia quando a
    leitura da sessao da certo — ver `cupcam/ia/registro_aula.py`, que devolve
    None sem gravar em tres pontos quando essa leitura falha; sessoes de antes
    da feature C tambem nunca tiveram linha nenhuma). Um consumidor que
    precisa saber "quais aulas ACONTECERAM nas ultimas N" (a feature E, que
    monta material pro aluno) usando aquela consulta acaba puxando aula velha
    demais pro lugar da que sumiu, em silencio.

    Por isso o corte aqui parte de `sessoes`, nao de `conteudos_aula`: TODA
    sessao da turma concorre pelo `LIMIT`, tenha ela linha de conteudo ou nao.

    NAO ALTERA `listar_conteudos_da_turma` de proposito — a feature D (onde
    parei) e a I (diario) dependem dela exatamente como esta, e mudar o
    comportamento dali seria regressao fora do escopo de quem precisa desta
    consulta nova.

    Mesmos campos de `listar_conteudos_da_turma` (`topicos`, `resumo`,
    `ate_onde`, `fonte`, `modelo`, `gerado_em`, `editado_em`, `materia`,
    `sessao_iniciada_em`), mais o que ela nao tinha como expressar: `id` (o id
    da LINHA de conteudo) vem None quando a sessao nao tem nenhuma — e' o
    jeito de quem le distinguir "sem linha nenhuma" (a aula nunca foi
    processada) de "linha existe, `fonte='nenhuma'`" (foi processada e nao
    achou material). Os dois sao "sem conteudo aproveitavel" do ponto de
    vista de `continuidade.aulas_uteis`, mas so' o primeiro caso nao tem nada
    que o professor possa editar na tela do relatorio.

    `professor_id` (papeis, 03/10/2026): so' as sessoes de que ele e' dono; o
    LIMIT conta as aulas DELE, nao as da turma.
    """
    filtro, parametros = "", (turma_id, limite)
    if professor_id is not None:
        filtro = "AND COALESCE(s.professor_id, aulas.professor_id) = ? "
        parametros = (turma_id, professor_id, limite)
    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT c.id, c.topicos_json, c.resumo, c.ate_onde, "
            "       c.fonte, c.modelo, c.gerado_em, c.editado_em, "
            "       s.iniciada_em AS sessao_iniciada_em, "
            "       materias.nome AS materia "
            "FROM sessoes s "
            "LEFT JOIN conteudos_aula c ON c.sessao_id = s.id "
            "LEFT JOIN aulas ON aulas.id = s.aula_id "
            "LEFT JOIN materias ON materias.id = aulas.materia_id "
            "WHERE s.turma_id = ? "
            + filtro
            + "ORDER BY s.iniciada_em DESC, s.id DESC "
            "LIMIT ?",
            parametros,
        ).fetchall()

    return [_linha_de_conteudo(linha) for linha in linhas]


def listar_sessoes_da_turma_no_periodo(turma_id, inicio, fim, professor_id=None):
    """As sessoes de uma turma entre duas datas, com o conteudo quando existe.

    Irma de `listar_sessoes_da_turma_com_conteudo`, e pela MESMA razao dela:
    parte de `sessoes`, nunca de `conteudos_aula`. Uma aula que aconteceu e nao
    teve o conteudo registrado precisa aparecer na lista — quem monta o
    rascunho do conselho (feature F2) tem que poder DIZER que ela existiu sem
    material, em vez de ela sumir e o bimestre parecer mais curto do que foi.

    A diferenca e' o recorte: la' e' "as N ultimas", aqui e' "as do periodo".
    Conselho de classe e boletim sao sempre sobre um bimestre fechado, e cortar
    por quantidade traria aula do bimestre anterior quando o atual tivesse
    poucas aulas — exatamente o erro silencioso que a irma existe pra evitar.

    `inicio` e `fim` sao datas "AAAA-MM-DD". O fim e' INCLUSIVO: a comparacao
    usa `< fim + 1 dia` em vez de `<= fim` porque `iniciada_em` carrega hora, e
    `<= '2026-08-24'` deixaria de fora toda aula daquele proprio dia.

    Ordem CRESCENTE, ao contrario da irma: o rascunho do conselho conta o
    bimestre do comeco pro fim, e inverter aqui pouparia cada consumidor de
    lembrar.

    `professor_id` (papeis, 03/10/2026): so' as sessoes de que ele e' dono.
    """
    filtro, parametros = "", (turma_id, inicio, fim)
    if professor_id is not None:
        filtro = "  AND COALESCE(s.professor_id, aulas.professor_id) = ? "
        parametros = (turma_id, inicio, fim, professor_id)
    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT c.id, c.topicos_json, c.resumo, c.ate_onde, "
            "       c.fonte, c.modelo, c.gerado_em, c.editado_em, "
            "       s.id AS sessao_id, "
            "       s.iniciada_em AS sessao_iniciada_em, "
            "       materias.nome AS materia "
            "FROM sessoes s "
            "LEFT JOIN conteudos_aula c ON c.sessao_id = s.id "
            "LEFT JOIN aulas ON aulas.id = s.aula_id "
            "LEFT JOIN materias ON materias.id = aulas.materia_id "
            "WHERE s.turma_id = ? "
            "  AND s.iniciada_em >= ? "
            "  AND s.iniciada_em < date(?, '+1 day') "
            + filtro
            + "ORDER BY s.iniciada_em ASC, s.id ASC",
            parametros,
        ).fetchall()

    registros = []
    for linha in linhas:
        registro = _linha_de_conteudo(linha)
        # `_linha_de_conteudo` nao carrega o id da SESSAO (a irma nao precisa
        # dele). O rascunho precisa: e' por ele que a tela liga cada aula
        # citada ao relatorio correspondente.
        registro["sessao_id"] = linha["sessao_id"]
        registros.append(registro)
    return registros


def ler_continuidade_em_cache(turma_id, chave_conteudo):
    """Paragrafo de continuidade ja gerado pra esta turma, se ainda vale.

    Devolve {"paragrafo", "modelo", "gerado_em"} quando o cache existe E a
    chave bate; None quando nao ha linha ou quando o material mudou desde a
    geracao. None significa "chame o modelo", e e' a resposta certa nos dois
    casos.

    A comparacao da chave acontece no WHERE, e nao em Python depois do SELECT,
    porque a unica pergunta que interessa e' "existe cache VALIDO?" — trazer a
    linha velha pra descobrir que ela nao serve so' gastaria uma volta a mais.
    """
    with get_connection() as conn:
        linha = conn.execute(
            "SELECT paragrafo, modelo, gerado_em FROM continuidade_cache "
            "WHERE turma_id = ? AND chave_conteudo = ?",
            (turma_id, chave_conteudo),
        ).fetchone()

    if linha is None:
        return None

    return {
        "paragrafo": linha["paragrafo"],
        "modelo": linha["modelo"],
        "gerado_em": linha["gerado_em"],
    }


def gravar_continuidade_em_cache(turma_id, paragrafo, modelo, chave_conteudo):
    """Guarda o paragrafo recem-gerado. Uma linha por turma, sempre.

    UPSERT em vez de DELETE+INSERT: a linha antiga da turma nao tem valor
    nenhum depois que o material mudou, e o upsert resolve numa ida so' sem
    janela em que a turma fica sem cache.

    gerado_em usa datetime('now', 'localtime') como todas as outras funcoes de
    escrita deste modulo.
    """
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO continuidade_cache
                (turma_id, paragrafo, modelo, chave_conteudo, gerado_em)
            VALUES (?, ?, ?, ?, datetime('now', 'localtime'))
            ON CONFLICT(turma_id) DO UPDATE SET
                paragrafo      = excluded.paragrafo,
                modelo         = excluded.modelo,
                chave_conteudo = excluded.chave_conteudo,
                gerado_em      = excluded.gerado_em
            """,
            (turma_id, paragrafo, modelo, chave_conteudo),
        )
