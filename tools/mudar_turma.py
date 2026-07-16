from cupcam.gestao.alunos import mudar_turma


def _obter_dados():
    ra = input("RA do aluno: ").strip()
    nome_turma_novo = input("Nome da nova turma (ex.: 32TB - Biologia): ").strip()
    return ra, nome_turma_novo


def main():
    ra, nome_turma_novo = _obter_dados()

    try:
        nome_aluno, turma_anterior = mudar_turma(ra, nome_turma_novo)
    except ValueError as erro:
        print(f"Erro: {erro}")
        return

    print(f"{nome_aluno} (RA {ra}) movido da turma '{turma_anterior}' para '{nome_turma_novo}'.")


if __name__ == "__main__":
    main()
