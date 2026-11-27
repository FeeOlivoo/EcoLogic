from dataclasses import dataclass


# ───────────────────────── Modelos ─────────────────────────
@dataclass
class Usuario:
    id: int
    nome: str
    email: str
    bairro: str
    pontos: int
    is_admin: bool = False


@dataclass
class Categoria:
    id: int
    nome: str
    lixeira: str
    pontos: int
    instrucao: str