"""Quem pode o que na aba Equipe (subprojeto A, 27/09/2026).

Funcoes PURAS, sem banco: recebem quem age (ator), sobre quem (alvo) e a
acao, e devolvem sim ou nao. Ficam isoladas pra que a tabela da spec vire um
teste por linha (tests/test_gestao_equipe.py), e pra que as rotas da API
consultem UM lugar so' -- o app-cupcam so' esconde botoes, quem barra de
verdade e' a rota, com base nesta regra.
"""

PAPEIS_DE_EQUIPE = ("admin", "coordenacao")

# Ordem fixa: e' a ordem das opcoes no <select> do convite.
_CONVIDAVEIS_POR_PAPEL = {
    "admin": ("admin", "coordenacao", "professor"),
    # Admin so' nasce pelo admin: coordenacao convidando admin daria a ela um
    # jeito de promover a si mesma (convida um email proprio).
    "coordenacao": ("coordenacao", "professor"),
}

_ACOES_SOBRE_PESSOA = frozenset({"nova_senha", "desativar", "reativar"})


def pode_ver_equipe(papel_ator):
    return papel_ator in PAPEIS_DE_EQUIPE


def papeis_que_pode_convidar(papel_ator):
    return _CONVIDAVEIS_POR_PAPEL.get(papel_ator, ())


def pode_convidar(papel_ator, papel_convidado):
    """Tambem vale pra CANCELAR convite: so' cancela quem poderia te-lo feito."""
    return papel_convidado in papeis_que_pode_convidar(papel_ator)


def pode_gerenciar_pessoa(ator, alvo, acao, admins_ativos):
    """Link de nova senha, desativar ou reativar `alvo`.

    Travas, na ordem:
      - so' admin e coordenacao agem;
      - ninguem age sobre si mesmo (desativar a propria conta tranca a
        pessoa fora; nova senha pra si tem a tela Conta);
      - coordenacao nunca age sobre admin;
      - o ULTIMO admin ativo nao pode ser desativado -- a escola ficaria sem
        ninguem capaz de convidar outro admin.
    """
    if acao not in _ACOES_SOBRE_PESSOA:
        return False
    if not pode_ver_equipe(ator["papel"]):
        return False
    if ator["id"] == alvo["id"]:
        return False
    if ator["papel"] == "coordenacao" and alvo["papel"] not in ("coordenacao", "professor"):
        return False
    if (
        acao == "desativar"
        and alvo["papel"] == "admin"
        and alvo.get("ativo", True)
        and admins_ativos <= 1
    ):
        return False
    return True
