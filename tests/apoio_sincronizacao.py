"""Pecas comuns dos testes da sincronizacao.

Bancos em memoria com o schema COMPLETO (SCHEMA + todas as migracoes): o
SCHEMA sozinho nao tem fichas_aluno, nem as tabelas do login, nem colunas como
chamada.confirmada_em — testar sem elas deixaria passar exatamente o tipo de
furo que este pacote existe pra fechar.
"""

import sqlite3

from cupcam.persistencia import banco


def banco_completo():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    banco._migrar_tudo(conn)
    conn.commit()
    return conn


def popular_cadastro(conn):
    """O cadastro minimo que o site grava: turma, materia, aula, aluno com rosto."""
    conn.execute("INSERT INTO turmas (id, nome, sala_id) VALUES (1, '8A', 'sala_32A')")
    conn.execute("INSERT INTO materias (id, nome) VALUES (1, 'Biologia')")
    conn.execute(
        "INSERT INTO aulas (id, turma_id, materia_id, dia_semana, hora_inicio,"
        " hora_fim, plano) VALUES (1, 1, 1, 1, '14:00', '15:00', '')"
    )
    conn.execute("INSERT INTO alunos (ra, nome, turma_id) VALUES ('RA1', 'Ana', 1)")
    conn.execute("INSERT INTO faces_cadastradas (aluno_ra, embedding) VALUES ('RA1', X'01')")
    conn.commit()


def popular_sessao(conn, sessao_id, turma_id=1, aula_id=1, encerrada_em=None):
    """Uma aula dada: sessao + chamada da Ana + um engajamento."""
    conn.execute(
        "INSERT INTO sessoes (id, turma_id, aula_id, iniciada_em, encerrada_em)"
        " VALUES (?, ?, ?, '2026-09-28 14:00:00', ?)",
        (sessao_id, turma_id, aula_id, encerrada_em),
    )
    conn.execute(
        "INSERT INTO chamada (sessao_id, aluno_ra, detectado_automaticamente, presente)"
        " VALUES (?, 'RA1', 1, 1)",
        (sessao_id,),
    )
    conn.execute(
        "INSERT INTO engajamento (sala_id, registrado_em, media_pessoas_por_frame,"
        " percentuais_json) VALUES ('sala_32A', '2026-09-28 14:05:00', 1.0, '{}')"
    )
    conn.commit()


class NuvemQueContaViagens:
    """SQLite em memoria se passando por conexao do Turso.

    Imita `_session.execute_pipeline`, o caminho real contra o Turso, e conta
    as viagens. `comandos` guarda todo SQL recebido, pra teste que precisa
    provar o que NAO foi mandado. Usa encode/decode da propria biblioteca: um
    codificador escrito a mao aqui testaria a si mesmo, nao o protocolo.

    `como_hrana=True` (fix round 1, achado da revisao): o modo padrao usa o
    sqlite3 comum, que abre transacao implicita sozinho e mascarava a falta
    de um BEGIN explicito em `subida.subir`. O Hrana de verdade e' autocommit
    puro (cada passo do batch comita sozinho, SEM transacao) e um passo que
    falha NAO aborta os seguintes — so' fica marcado em `step_errors`. Este
    modo reproduz as duas coisas pra provar que o BEGIN e' de fato necessario.
    """

    def __init__(self, conn, como_hrana=False):
        self.viagens = 0
        self.comandos = []
        self._interno = conn
        self._session = self
        self._como_hrana = como_hrana
        if como_hrana:
            # Sem isolation_level=None o proprio driver Python abriria uma
            # transacao implicita no primeiro DML, e o BEGIN que estamos
            # testando ficaria redundante — o bug nao apareceria.
            conn.isolation_level = None

    @property
    def in_transaction(self):
        """Delegado pro sqlite3 interno, nos dois modos (fix round 1)."""
        return self._interno.in_transaction

    def execute_pipeline(self, requisicoes):
        from turso_serverless.protocol import decode_value, encode_value

        self.viagens += 1
        saida = []
        for requisicao in requisicoes:
            resultados = []
            erros = []
            for passo in requisicao["batch"]["steps"]:
                comando = passo["stmt"]
                self.comandos.append(comando["sql"])
                argumentos = [decode_value(a) for a in comando.get("args", [])]
                try:
                    cursor = self._interno.execute(comando["sql"], argumentos)
                except Exception as erro:
                    if not self._como_hrana:
                        raise
                    # Hrana de verdade: o passo que falha fica marcado em
                    # step_errors, e o batch CONTINUA pros passos seguintes
                    # (sem transacao explicita, os anteriores ja' comitaram
                    # sozinhos — e' exatamente o que expoe o bug).
                    resultados.append({"cols": [], "rows": []})
                    erros.append(str(erro))
                    continue
                if comando.get("want_rows"):
                    colunas = [{"name": d[0]} for d in (cursor.description or [])]
                    linhas = [[encode_value(v) for v in tuple(l)] for l in cursor.fetchall()]
                else:
                    colunas, linhas = [], []
                resultados.append({"cols": colunas, "rows": linhas})
                erros.append(None)
            saida.append(
                {
                    "type": "ok",
                    "response": {
                        "type": "batch",
                        "result": {
                            "step_results": resultados,
                            "step_errors": erros,
                        },
                    },
                }
            )
        return saida

    def execute(self, sql, parametros=()):
        self.comandos.append(sql)
        return self._interno.execute(sql, parametros)

    def commit(self):
        self._interno.commit()

    def rollback(self):
        self._interno.rollback()

    def close(self):
        self._interno.close()
