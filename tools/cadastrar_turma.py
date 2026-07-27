"""Wrapper interativo de cadastro de turma (conveniencia de desenvolvimento).

A turma virou so' IDENTIDADE (nome + sala): dia e horario sairam daqui e viraram
AULAS (cupcam/gestao/aulas.py), que uma turma tem varias ao longo da semana.
Este script cadastra so' a turma; montar a grade de aulas e' feito pela tela
Coordenacao do site (POST /admin/turmas/{id}/aulas) — deliberadamente NAO
duplicado aqui pra este wrapper continuar fino.
"""

from cupcam.gestao.turmas import cadastrar_turma


def _obter_dados():
    nome = input("Nome da turma (ex.: 32TB - Biologia): ").strip()
    sala_id = input("ID da sala (ex.: sala_32A): ").strip()
    return nome, sala_id


def main():
    nome, sala_id = _obter_dados()

    try:
        turma_id = cadastrar_turma(nome, sala_id)
    except ValueError as erro:
        print(f"Erro: {erro}")
        return

    print(f"Turma '{nome}' cadastrada (id={turma_id}) — sala {sala_id}.")
    print("Cadastre as aulas (dia + horario + materia) pela tela Coordenacao do site.")


if __name__ == "__main__":
    main()
