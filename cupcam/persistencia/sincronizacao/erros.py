"""O erro da sincronizacao, num modulo proprio pra ninguem importar em circulo."""


class ErroDeSincronizacao(Exception):
    """Falha ao descer ou subir. Quem chama decide se e' fatal (nunca e', na camera)."""
