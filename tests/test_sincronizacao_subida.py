import datetime

import pytest

import cupcam.persistencia.sincronizacao.subida as subida
from apoio_sincronizacao import (
    NuvemQueContaViagens,
    banco_completo,
    popular_cadastro,
    popular_sessao,
)
from cupcam.persistencia.sincronizacao.descida import descer
from cupcam.persistencia.sincronizacao.erros import ErroDeSincronizacao
from cupcam.persistencia.sincronizacao.subida import subir

AGORA = datetime.datetime(2026, 9, 28, 16, 0, 0)


@pytest.fixture
def local():
    conn = banco_completo()
    yield conn
    conn.close()


@pytest.fixture
def nuvem():
    conn = banco_completo()
    popular_cadastro(conn)
    yield conn
    conn.close()


def _contar(conn, tabela, onde="1=1", args=()):
    return conn.execute('SELECT COUNT(*) FROM "{}" WHERE {}'.format(tabela, onde), args).fetchone()[0]


def _aula_no_notebook(local, nuvem, sessao_id=1):
    """Fluxo real: desce o cadastro, a camera grava uma sessao."""
    descer(local, nuvem)
    popular_sessao(local, sessao_id)


def test_aula_nao_apaga_o_que_o_site_gravou(local, nuvem):
    """O BUG DE 27/09/2026. No codigo antigo este teste falha: a subida
    apagava conversas, agenda e lembretes da nuvem e regravava a copia do notebook."""
    _aula_no_notebook(local, nuvem)
    nuvem.execute("INSERT INTO conversas (id, titulo, criada_em, atualizada_em) VALUES (60, 'Prova', 'x', 'x')")
    nuvem.execute(
        "INSERT INTO agenda_eventos (turma_id, data, tipo, titulo, criado_em)"
        " VALUES (1, '2026-10-01', 'prova', 'Prova de Biologia', 'x')"
    )
    nuvem.execute("INSERT INTO lembretes (texto, data, feito, criado_em) VALUES ('ligar', '2026-10-01', 0, 'x')")
    nuvem.commit()

    subir(local, nuvem, [1], agora=AGORA)

    assert _contar(nuvem, "conversas", "id = 60") == 1
    assert _contar(nuvem, "agenda_eventos") == 1
    assert _contar(nuvem, "lembretes") == 1
    assert _contar(nuvem, "sessoes", "id = 1") == 1
    assert _contar(nuvem, "chamada", "sessao_id = 1") == 1
    assert _contar(nuvem, "engajamento") == 1


def test_sessao_pendente_sobe_sem_ser_pedida(local, nuvem):
    """A aula de terca que ficou sem Wi-Fi sobe junto com a de quarta."""
    _aula_no_notebook(local, nuvem, 1)
    subir(local, nuvem, [1], agora=AGORA)
    popular_sessao(local, 2)

    subir(local, nuvem, agora=AGORA)

    assert _contar(nuvem, "sessoes", "id = 2") == 1


def _envelhecer(conn, sessao_id, iniciada_em="2026-07-01 14:00:00"):
    """89 dias antes de AGORA: fora da janela de 60 dias da subida sem ids."""
    conn.execute("UPDATE sessoes SET iniciada_em = ? WHERE id = ?", (iniciada_em, sessao_id))
    conn.commit()


def test_subida_sem_ids_nao_reenvia_sessao_velha_que_ja_esta_na_nuvem(local, nuvem):
    """Revisao final F3: "todas" reenviava toda sessao da historia a cada
    ligar da camera, 2 comandos por linha de chamada, numa transacao so'."""
    _aula_no_notebook(local, nuvem, 1)
    popular_sessao(local, 2)
    _envelhecer(local, 1)
    subir(local, nuvem, [1, 2], agora=AGORA)

    enviadas = subir(local, nuvem, agora=AGORA)

    assert enviadas["sessoes"] == 1  # so' a 2, recente
    assert enviadas["chamada"] == 1


def test_subida_sem_ids_leva_sessao_velha_ausente_na_nuvem(local, nuvem):
    """Pendente nao tem prazo: aula velha que nunca subiu sobe mesmo assim."""
    _aula_no_notebook(local, nuvem, 1)
    _envelhecer(local, 1)

    enviadas = subir(local, nuvem, agora=AGORA)

    assert enviadas["sessoes"] == 1
    assert _contar(nuvem, "sessoes", "id = 1") == 1


def test_conteudo_gerado_depois_da_subida_sobe_sem_ids(local, nuvem):
    """pos_sessao sem Wi-Fi: a sessao ja' estava na nuvem, o conteudo nao.
    A subida do inicio da camera (sem ids) precisa leva-lo antes da descida."""
    _aula_no_notebook(local, nuvem)
    subir(local, nuvem, [1], agora=AGORA)
    local.execute(
        "INSERT INTO conteudos_aula (sessao_id, resumo, fonte, gerado_em) VALUES (1, 'fotossintese', 'transcricao', 'x')"
    )
    local.commit()

    subir(local, nuvem, agora=AGORA)
    descer(local, nuvem)

    assert nuvem.execute("SELECT resumo FROM conteudos_aula WHERE sessao_id = 1").fetchone()[0] == "fotossintese"
    assert local.execute("SELECT resumo FROM conteudos_aula WHERE sessao_id = 1").fetchone()[0] == "fotossintese"


def test_sessao_existente_atualiza_o_fim_mas_nao_o_aula_id(local, nuvem):
    _aula_no_notebook(local, nuvem)
    subir(local, nuvem, [1], agora=AGORA)
    nuvem.execute("UPDATE sessoes SET aula_id = NULL WHERE id = 1")  # professor apagou a aula
    nuvem.commit()
    local.execute("UPDATE sessoes SET encerrada_em = '2026-09-28 15:00:00' WHERE id = 1")
    local.commit()

    subir(local, nuvem, [1], agora=AGORA)

    aula_id, fim = nuvem.execute("SELECT aula_id, encerrada_em FROM sessoes WHERE id = 1").fetchone()
    assert aula_id is None
    assert fim == "2026-09-28 15:00:00"


def test_subida_nunca_reabre_sessao_encerrada_na_nuvem(local, nuvem):
    """Revisao final F1: a API do notebook encerra sessao orfa DIRETO no Turso
    (reconciliar_sessoes_abertas), e main/pos_sessao podem correr. Um NULL
    local em encerrada_em nao pode reabrir ('AO VIVO' eterno no site)."""
    _aula_no_notebook(local, nuvem)
    subir(local, nuvem, [1], agora=AGORA)
    nuvem.execute("UPDATE sessoes SET encerrada_em = '2026-09-28 15:00:00' WHERE id = 1")
    nuvem.commit()

    subir(local, nuvem, [1], agora=AGORA)  # local ainda com encerrada_em NULL

    assert nuvem.execute("SELECT encerrada_em FROM sessoes WHERE id = 1").fetchone()[0] == "2026-09-28 15:00:00"


def test_confirmacao_do_professor_vence_a_camera(local, nuvem):
    _aula_no_notebook(local, nuvem)
    subir(local, nuvem, [1], agora=AGORA)
    nuvem.execute("UPDATE chamada SET presente = 0, confirmado_professor = 1 WHERE sessao_id = 1")
    nuvem.commit()

    subir(local, nuvem, [1], agora=AGORA)  # a segunda subida, do pos_sessao

    presente, confirmado, detectado = nuvem.execute(
        "SELECT presente, confirmado_professor, detectado_automaticamente FROM chamada WHERE sessao_id = 1"
    ).fetchone()
    assert (presente, confirmado, detectado) == (0, 1, 1)


def test_chamada_nova_nao_duplica_nem_colide_id(local, nuvem):
    popular_sessao(nuvem, 1)  # chamada da nuvem com id 1
    descer(local, nuvem)
    popular_sessao(local, 2)  # chamada nova no notebook

    subir(local, nuvem, [2], agora=AGORA)
    subir(local, nuvem, [2], agora=AGORA)

    assert _contar(nuvem, "chamada", "sessao_id = 2") == 1
    assert _contar(nuvem, "chamada") == 2


def test_conteudo_editado_pelo_professor_nao_e_sobrescrito(local, nuvem):
    _aula_no_notebook(local, nuvem)
    local.execute(
        "INSERT INTO conteudos_aula (sessao_id, resumo, fonte, gerado_em) VALUES (1, 'da IA', 'transcricao', 'x')"
    )
    local.commit()
    subir(local, nuvem, [1], agora=AGORA)
    nuvem.execute("UPDATE conteudos_aula SET resumo = 'do professor', editado_em = 'y' WHERE sessao_id = 1")
    nuvem.commit()
    local.execute("UPDATE conteudos_aula SET resumo = 'da IA de novo' WHERE sessao_id = 1")
    local.commit()

    subir(local, nuvem, [1], agora=AGORA)

    assert nuvem.execute("SELECT resumo FROM conteudos_aula WHERE sessao_id = 1").fetchone()[0] == "do professor"


def test_conteudo_nao_editado_e_atualizado(local, nuvem):
    _aula_no_notebook(local, nuvem)
    local.execute(
        "INSERT INTO conteudos_aula (sessao_id, resumo, fonte, gerado_em) VALUES (1, 'vazio', 'nenhuma', 'x')"
    )
    local.commit()
    subir(local, nuvem, [1], agora=AGORA)
    local.execute("UPDATE conteudos_aula SET resumo = 'fotossintese', fonte = 'transcricao' WHERE sessao_id = 1")
    local.commit()

    subir(local, nuvem, [1], agora=AGORA)

    assert nuvem.execute("SELECT resumo FROM conteudos_aula WHERE sessao_id = 1").fetchone()[0] == "fotossintese"


def test_aluno_apagado_no_site_nao_trava_a_aula(local, nuvem):
    _aula_no_notebook(local, nuvem)
    nuvem.execute("DELETE FROM faces_cadastradas WHERE aluno_ra = 'RA1'")
    nuvem.execute("DELETE FROM alunos WHERE ra = 'RA1'")
    nuvem.commit()

    subir(local, nuvem, [1], agora=AGORA)

    assert _contar(nuvem, "sessoes", "id = 1") == 1
    assert _contar(nuvem, "chamada") == 0


def test_aula_apagada_no_site_sobe_sessao_com_aula_id_nulo(local, nuvem):
    _aula_no_notebook(local, nuvem)
    nuvem.execute("DELETE FROM aulas WHERE id = 1")
    nuvem.commit()

    subir(local, nuvem, [1], agora=AGORA)

    assert nuvem.execute("SELECT aula_id FROM sessoes WHERE id = 1").fetchone()[0] is None


def test_sessao_de_turma_sumida_nao_trava_as_outras(local, nuvem):
    _aula_no_notebook(local, nuvem, 1)
    local.execute("INSERT INTO turmas (id, nome, sala_id) VALUES (9, '9Z', 'sala_x')")
    local.commit()
    popular_sessao(local, 2, turma_id=9, aula_id=None)

    subir(local, nuvem, agora=AGORA)

    assert _contar(nuvem, "sessoes", "id = 1") == 1
    assert _contar(nuvem, "sessoes", "id = 2") == 0


def test_transcricao_que_muda_de_estado_chega_pronta(local, nuvem):
    """Regressao 21/08/2026: sessao 60 presa em 'transcrevendo' na nuvem."""
    _aula_no_notebook(local, nuvem)
    local.execute(
        "INSERT INTO transcricoes (id, sessao_id, texto, modelo, gerada_em, expira_em, estado)"
        " VALUES (1, 1, '', 'parakeet', 'x', '2026-11-27 14:00:00', 'transcrevendo')"
    )
    local.commit()
    subir(local, nuvem, [1], agora=AGORA)
    local.execute("UPDATE transcricoes SET estado = 'pronta', texto = 'a aula toda' WHERE id = 1")
    local.execute(
        "INSERT INTO transcricao_trechos (transcricao_id, segundo_inicio, segundo_fim, texto) VALUES (1, 0, 5, 'a aula')"
    )
    local.commit()

    subir(local, nuvem, [1], agora=AGORA)

    assert tuple(nuvem.execute("SELECT estado, texto FROM transcricoes WHERE id = 1").fetchone()) == (
        "pronta",
        "a aula toda",
    )
    assert _contar(nuvem, "transcricao_trechos") == 1


def test_limpeza_usa_o_relogio_do_notebook(local, nuvem):
    """Privacidade + relogio: o Turso roda em UTC. Expirado pelo relogio do
    notebook some; o que vence daqui a 1h fica (em UTC ja' teria sumido)."""
    _aula_no_notebook(local, nuvem)
    subir(local, nuvem, [1], agora=AGORA)
    nuvem.execute(
        "INSERT INTO transcricoes (id, sessao_id, texto, modelo, gerada_em, expira_em)"
        " VALUES (10, 1, 'velha', 'p', 'x', '2026-09-28 15:59:59')"
    )
    nuvem.execute(
        "INSERT INTO transcricao_trechos (transcricao_id, segundo_inicio, segundo_fim, texto) VALUES (10, 0, 1, 'x')"
    )
    nuvem.execute(
        "INSERT INTO transcricoes (id, sessao_id, texto, modelo, gerada_em, expira_em)"
        " VALUES (11, 1, 'nova', 'p', 'x', '2026-09-28 17:00:00')"
    )
    nuvem.execute(
        "INSERT INTO lousas (sessao_id, imagem, capturada_em, expira_em) VALUES (1, X'00', 'x', '2026-09-28 15:00:00')"
    )
    nuvem.commit()

    subir(local, nuvem, agora=AGORA)

    assert [l[0] for l in nuvem.execute("SELECT id FROM transcricoes")] == [11]
    assert _contar(nuvem, "transcricao_trechos") == 0
    assert _contar(nuvem, "lousas") == 0


def test_lousas_nao_volta_pra_lendo_quando_o_site_ja_leu(local, nuvem):
    """Fix round 1: ia/lousa.py (o site) grava texto/estado na MESMA linha
    depois do OCR. Upsert completo devolvia a linha pra 'lendo' a cada subida
    (agora todas as sessoes, sempre) e o Gemini lia o quadro de novo."""
    _aula_no_notebook(local, nuvem)
    local.execute(
        "INSERT INTO lousas (sessao_id, imagem, capturada_em, expira_em) VALUES (1, X'00', 'x', '2026-11-27 14:00:00')"
    )
    local.commit()
    subir(local, nuvem, [1], agora=AGORA)
    nuvem.execute("UPDATE lousas SET estado = 'pronta', texto = 'fotossintese' WHERE sessao_id = 1")
    nuvem.commit()

    subir(local, nuvem, agora=AGORA)  # local ainda 'lendo': e' o que a camera sempre sobe agora

    estado, texto = nuvem.execute("SELECT estado, texto FROM lousas WHERE sessao_id = 1").fetchone()
    assert (estado, texto) == ("pronta", "fotossintese")


def test_subida_so_apaga_o_que_a_regra_permite(local):
    """Trava contra a volta do bug: todo DELETE enviado tem que ser um dos permitidos."""
    interno = banco_completo()
    popular_cadastro(interno)
    nuvem = NuvemQueContaViagens(interno)
    descer(local, nuvem)
    popular_sessao(local, 1)

    subir(local, nuvem, [1], agora=AGORA)

    permitidos = (
        "DELETE FROM transcricao_trechos WHERE transcricao_id IN (SELECT id FROM transcricoes WHERE expira_em <= ?)",
        "DELETE FROM transcricoes WHERE expira_em <= ?",
        "DELETE FROM lousas WHERE expira_em <= ?",
        'DELETE FROM "engajamento"',
    )
    apagamentos = [c for c in nuvem.comandos if c.lstrip().upper().startswith("DELETE")]
    assert apagamentos
    assert all(c in permitidos for c in apagamentos), apagamentos


def test_subida_cabe_em_poucas_viagens(local):
    interno = banco_completo()
    popular_cadastro(interno)
    nuvem = NuvemQueContaViagens(interno)
    descer(local, nuvem)
    popular_sessao(local, 1)
    antes = nuvem.viagens

    subir(local, nuvem, [1], agora=AGORA)

    assert nuvem.viagens - antes <= 2  # referencias + escrita


def test_falha_no_meio_nao_deixa_a_nuvem_pela_metade(local, nuvem, monkeypatch):
    _aula_no_notebook(local, nuvem)

    def explodir(*args, **kwargs):
        raise RuntimeError("rede caiu")

    monkeypatch.setattr(subida, "_enfileirar_limpeza_por_prazo", explodir)

    with pytest.raises(ErroDeSincronizacao):
        subir(local, nuvem, [1], agora=AGORA)

    assert _contar(nuvem, "sessoes") == 0


def test_falha_no_meio_do_batch_hrana_desfaz_os_passos_anteriores(local, monkeypatch):
    """Fix round 1: prova o BEGIN explicito. O Hrana de verdade manda cada
    passo do batch em AUTOCOMMIT, e um passo que falha NAO aborta os que vem
    depois — so' fica marcado em step_errors. Sem transacao explicita, os
    passos que rodaram ANTES do que falhou (sessao, chamada, engajamento...)
    ja' teriam comitado, e o rollback() do bloco except vira no-op. O sqlite3
    comum do resto da suite abre transacao implicita sozinho e mascarava
    esse bug — por isso aqui o teste usa `como_hrana=True`."""
    interno = banco_completo()
    popular_cadastro(interno)
    nuvem = NuvemQueContaViagens(interno, como_hrana=True)
    _aula_no_notebook(local, nuvem)

    def explodir(acumulador, agora):
        # Substitui a limpeza por prazo por um passo invalido DENTRO do MESMO
        # batch dos passos anteriores: todos so' viajam juntos no
        # acumulador.enviar() no fim de subir().
        acumulador.adicionar("INSERT INTO tabela_que_nao_existe VALUES (1)")

    monkeypatch.setattr(subida, "_enfileirar_limpeza_por_prazo", explodir)

    with pytest.raises(ErroDeSincronizacao):
        subir(local, nuvem, [1], agora=AGORA)

    assert _contar(nuvem, "sessoes") == 0
    assert _contar(nuvem, "engajamento") == 0


def test_contas_do_login_ficam_intocadas(local, nuvem):
    nuvem.execute(
        "INSERT INTO usuarios (id, email, senha_hash, papel, ativo, criado_em, nome)"
        " VALUES (1, 'prof@escola', 'hash-da-nuvem', 'admin', 1, 'x', 'Prof')"
    )
    nuvem.commit()
    _aula_no_notebook(local, nuvem)

    subir(local, nuvem, [1], agora=AGORA)

    assert nuvem.execute("SELECT senha_hash FROM usuarios").fetchone()[0] == "hash-da-nuvem"
