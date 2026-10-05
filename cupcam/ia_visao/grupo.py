"""Varias chamadas ao Gemini no ar ao mesmo tempo, cada uma na sua thread.

Por que nao um trabalhador so': no plano gratis, 1 chamada em cada 2-5 fica
presa ate' o timeout de 10 s (medido 05/10/2026). Com um trabalhador so', cada
uma dessas segurava a foto seguinte, e a janela ficava ~12 s sem atualizar.
Aqui a foto nova sai no horario mesmo com outra presa; quem descarta a resposta
que voltar atrasada e' o EstadoIaVisao (pela hora da foto).

Mesma cara do TrabalhadorEmSegundoPlano (enviar/coletar/ocupado/encerrar), pra
o ciclo nao saber com qual dos dois esta' falando.
"""

from cupcam.concorrencia import TrabalhadorEmSegundoPlano


class GrupoDeTrabalhadores:
    def __init__(self, funcao, nome, tamanho, em_thread=True):
        self._trabalhadores = [
            TrabalhadorEmSegundoPlano(funcao, f"{nome}-{i + 1}", em_thread=em_thread) for i in range(tamanho)
        ]

    @property
    def ocupado(self):
        """True so' quando NENHUM trabalhador pode aceitar foto nova."""
        return all(t.ocupado for t in self._trabalhadores)

    def enviar(self, *args):
        """Entrega ao primeiro livre. False = todos ocupados, pedido descartado."""
        for trabalhador in self._trabalhadores:
            if not trabalhador.ocupado and trabalhador.enviar(*args):
                return True
        return False

    def coletar(self):
        """Um resultado pronto por vez (None = nada novo). Chamar ate' dar None:
        duas respostas podem chegar entre dois frames."""
        for trabalhador in self._trabalhadores:
            resultado = trabalhador.coletar()
            if resultado is not None:
                return resultado
        return None

    def encerrar(self, espera_maxima=5.0):
        for trabalhador in self._trabalhadores:
            trabalhador.encerrar(espera_maxima=espera_maxima)
