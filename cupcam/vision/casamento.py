"""Leva um resultado calculado sobre caixas antigas pras caixas do frame atual.

Com pose e rosto rodando em segundo plano (ver cupcam/concorrencia.py), o
rotulo "atento" chega alguns frames depois do frame que o gerou. Nesse meio
tempo o YOLO ja achou as caixas de novo — as pessoas se mexeram um pouco, e a
ORDEM da lista pode ter mudado. Casar pelo indice (o que o main fazia antes,
`rotulos[:len(boxes)]`) pintaria a cor de um aluno na caixa do vizinho.

O casamento e' por sobreposicao (IoU): cada caixa atual herda o valor da caixa
antiga que mais se sobrepoe a ela, uma pra uma. Isso vive so' em memoria, entre
dois frames, e nao identifica ninguem — mesma natureza do rastreamento anonimo
que o CLAUDE.md ja permite.
"""

# Abaixo disso as caixas sao consideradas pessoas diferentes. 0.3 tolera o
# movimento normal de quem esta sentado entre dois ciclos de analise (~100 ms)
# e ainda separa dois alunos lado a lado, que quase nao se sobrepoem.
SOBREPOSICAO_MINIMA = 0.3


def sobreposicao(caixa_a, caixa_b):
    """IoU entre duas caixas (x1, y1, x2, y2): area em comum / area da uniao."""
    ax1, ay1, ax2, ay2 = caixa_a
    bx1, by1, bx2, by2 = caixa_b
    largura = min(ax2, bx2) - max(ax1, bx1)
    altura = min(ay2, by2) - max(ay1, by1)
    if largura <= 0 or altura <= 0:
        return 0.0
    comum = largura * altura
    uniao = (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - comum
    return comum / uniao if uniao > 0 else 0.0


def herdar_por_sobreposicao(caixas_atuais, caixas_origem, valores, minimo=SOBREPOSICAO_MINIMA):
    """Devolve uma lista alinhada a `caixas_atuais` com o valor herdado ou None.

    `caixas_origem` e `valores` andam juntos (valor i pertence a caixa i). Se as
    listas tiverem tamanhos diferentes, so' os pares completos contam — o
    classificador pode devolver menos rotulos que caixas.

    Guloso pelo maior IoU: bom o bastante pra poucas dezenas de caixas e nunca
    da' o mesmo valor pra duas caixas atuais.
    """
    pares = list(zip(caixas_origem, valores))
    candidatos = sorted(
        (
            (sobreposicao(atual, origem), i, j)
            for i, atual in enumerate(caixas_atuais)
            for j, (origem, _) in enumerate(pares)
        ),
        reverse=True,
    )

    herdados = [None] * len(caixas_atuais)
    atual_usada = set()
    origem_usada = set()
    for iou, i, j in candidatos:
        if iou < minimo:
            break
        if i in atual_usada or j in origem_usada:
            continue
        herdados[i] = pares[j][1]
        atual_usada.add(i)
        origem_usada.add(j)
    return herdados
