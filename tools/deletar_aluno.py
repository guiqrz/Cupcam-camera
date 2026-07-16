from cupcam.gestao.alunos import HistoricoExistente, deletar_aluno


def _obter_ra():
    return input("RA do aluno a deletar: ").strip()


def main():
    ra = _obter_ra()

    try:
        nome = deletar_aluno(ra)
    except HistoricoExistente as erro:
        resposta = input(
            f"{erro.nome} (RA {ra}) tem {erro.total} registro(s) de presenca. "
            f"Deletar tambem remove esse historico. Continuar? (s/n): "
        ).strip().lower()
        if resposta != "s":
            print("Cancelado.")
            return
        nome = deletar_aluno(ra, confirmar_historico=True)
    except ValueError as erro:
        print(f"Erro: {erro}")
        return

    print(f"Aluno {nome} (RA {ra}) deletado.")


if __name__ == "__main__":
    main()
