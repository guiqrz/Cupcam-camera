from cupcam.gestao.turmas import DIAS_SEMANA, cadastrar_turma


def _obter_dados():
    nome = input("Nome da turma (ex.: 32TB - Biologia): ").strip()
    sala_id = input("ID da sala (ex.: sala_32A): ").strip()
    dia_semana = input("Dia da semana (0=domingo ... 6=sabado): ").strip()
    hora_inicio = input("Hora de inicio (HH:MM): ").strip()
    hora_fim = input("Hora de fim (HH:MM): ").strip()
    return nome, sala_id, dia_semana, hora_inicio, hora_fim


def main():
    nome, sala_id, dia_semana_texto, hora_inicio, hora_fim = _obter_dados()

    if not dia_semana_texto.isdigit():
        print("Erro: dia da semana deve ser um numero de 0 (domingo) a 6 (sabado).")
        return
    dia_semana = int(dia_semana_texto)

    try:
        turma_id = cadastrar_turma(nome, sala_id, dia_semana, hora_inicio, hora_fim)
    except ValueError as erro:
        print(f"Erro: {erro}")
        return

    print(
        f"Turma '{nome}' cadastrada (id={turma_id}) — sala {sala_id}, "
        f"{DIAS_SEMANA[dia_semana]}, {hora_inicio} as {hora_fim}."
    )


if __name__ == "__main__":
    main()
