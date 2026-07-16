from cupcam.gestao.alunos import cadastrar_aluno, gerar_embedding


def _obter_dados():
    caminho_foto = input("Caminho da foto do aluno: ").strip()
    ra = input("RA do aluno: ").strip()
    nome = input("Nome do aluno: ").strip()
    nome_turma = input("Nome da turma (ex.: 32TB - Biologia): ").strip()
    return caminho_foto, ra, nome, nome_turma


def main():
    caminho_foto, ra, nome, nome_turma = _obter_dados()

    try:
        embedding = gerar_embedding(caminho_foto)
    except ValueError as erro:
        print(f"Erro: {erro}")
        return

    try:
        turma_anterior = cadastrar_aluno(ra, nome, nome_turma, embedding)
    except ValueError as erro:
        print(f"Erro: {erro}")
        return

    if turma_anterior is not None:
        print(f"Aviso: RA {ra} ja estava cadastrado na turma '{turma_anterior}'. Movendo para '{nome_turma}'.")

    print(f"Aluno {nome} (RA {ra}) cadastrado na turma '{nome_turma}'. Foto nao foi salva.")


if __name__ == "__main__":
    main()
