import hashlib
import hmac
import os
import re
import psycopg
from datetime import datetime
from database import Banco
from models import Usuario, Categoria


# ───────────────────────── Autenticação ─────────────────────────
class AuthService:
    def __init__(self, banco: Banco):
        self.db = banco.conn

    @staticmethod
    def _hash(senha: str, salt: str) -> str:
        return hashlib.pbkdf2_hmac(
            "sha256", senha.encode(), bytes.fromhex(salt), 100_000
        ).hex()

    def cadastrar(self, nome: str, email: str, senha: str, bairro: str) -> Usuario:
        email = email.strip().lower()
        if not nome.strip() or not bairro.strip():
            raise ValueError("Nome e bairro são obrigatórios.")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ValueError("Formato de e-mail inválido.")
        if len(senha) < 6:
            raise ValueError("A senha deve ter pelo menos 6 caracteres.")

        salt = os.urandom(16).hex()
        try:
            with self.db.cursor() as cur:
                cur.execute(
                    "INSERT INTO usuarios (nome, email, senha_hash, salt, bairro) "
                    "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                    (nome.strip(), email, self._hash(senha, salt), salt, bairro.strip()),
                )
                novo_id = cur.fetchone()["id"]
            self.db.commit()
        except psycopg.errors.UniqueViolation:
            self.db.rollback()
            raise ValueError("Já existe uma conta cadastrada com esse e-mail.")
        return Usuario(novo_id, nome.strip(), email, bairro.strip(), 0, False)

    def login(self, email: str, senha: str) -> Usuario:
        with self.db.cursor() as cur:
            cur.execute(
                "SELECT * FROM usuarios WHERE email = %s", (email.strip().lower(),)
            )
            row = cur.fetchone()
        if row is None or not hmac.compare_digest(
            row["senha_hash"], self._hash(senha, row["salt"])
        ):
            raise ValueError("E-mail ou senha incorretos.")
        return Usuario(
            row["id"],
            row["nome"],
            row["email"],
            row["bairro"],
            row["pontos"],
            bool(row.get("is_admin", False)),
        )


# ───────────────────────── Reciclagem (Regras de Negócio) ─────────────────────────
class ReciclagemService:
    def __init__(self, banco: Banco):
        self.db = banco.conn

    def listar_categorias(self) -> list[Categoria]:
        with self.db.cursor() as cur:
            cur.execute("SELECT * FROM categorias ORDER BY id")
            rows = cur.fetchall()
        return [Categoria(**r) for r in rows]

    def registrar(self, usuario: Usuario, categoria: Categoria, quantidade: int) -> int:
        if quantidade < 1:
            raise ValueError("A quantidade deve ser pelo menos 1.")
        pontos = categoria.pontos * quantidade
        try:
            with self.db.cursor() as cur:
                cur.execute(
                    "INSERT INTO registros (usuario_id, categoria_id, quantidade, pontos, data) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (
                        usuario.id,
                        categoria.id,
                        quantidade,
                        pontos,
                        datetime.now().strftime("%d/%m/%Y %H:%M"),
                    ),
                )
                cur.execute(
                    "UPDATE usuarios SET pontos = pontos + %s WHERE id = %s",
                    (pontos, usuario.id),
                )
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        usuario.pontos += pontos
        return pontos

    def historico(self, usuario: Usuario, limite: int = 10):
        try:
            with self.db.cursor() as cur:
                cur.execute(
                    "SELECT c.nome AS categoria, r.quantidade, r.pontos, r.data "
                    "FROM registros r "
                    "JOIN categorias c ON c.id = r.categoria_id "
                    "WHERE r.usuario_id = %s "
                    "ORDER BY r.id DESC LIMIT %s",
                    (usuario.id, int(limite)),
                )
                return cur.fetchall()
        except Exception:
            self.db.rollback()
            raise

    def ranking_bairros(self):
        with self.db.cursor() as cur:
            cur.execute(
                "SELECT INITCAP(TRIM(bairro)) AS bairro, "
                "SUM(pontos) AS total, COUNT(*) AS moradores "
                "FROM usuarios "
                "GROUP BY INITCAP(TRIM(bairro)) "
                "ORDER BY total DESC"
            )
            return cur.fetchall()

    def adicionar_categoria(
        self, usuario: Usuario, nome: str, lixeira: str, pontos: int, instrucao: str
    ) -> Categoria:
        if not usuario.is_admin:
            raise PermissionError("Apenas administradores podem adicionar categorias.")
        nome_limpo = nome.strip()
        lixeira_limpa = lixeira.strip()
        instrucao_limpa = instrucao.strip()
        if not nome_limpo or not lixeira_limpa or not instrucao_limpa:
            raise ValueError("Nome, lixeira e instrução são obrigatórios.")
        if pontos < 1:
            raise ValueError("A pontuação deve ser pelo menos 1.")

        try:
            with self.db.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO categorias (nome, lixeira, pontos, instrucao)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id, nome, lixeira, pontos, instrucao
                    """,
                    (nome_limpo, lixeira_limpa, pontos, instrucao_limpa),
                )
                row = cur.fetchone()
            self.db.commit()
        except psycopg.errors.UniqueViolation:
            self.db.rollback()
            raise ValueError("Já existe uma categoria com esse nome.")
        return Categoria(**row)

    def excluir_categoria(self, usuario: Usuario, categoria_id: int) -> None:
        if not usuario.is_admin:
            raise PermissionError("Apenas administradores podem excluir categorias.")
        with self.db.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS total FROM registros WHERE categoria_id = %s",
                (categoria_id,),
            )
            qtd_registros = cur.fetchone()["total"]
            if qtd_registros > 0:
                raise ValueError(
                    "Não é possível excluir: existem descartes registrados nessa categoria."
                )
            cur.execute("DELETE FROM categorias WHERE id = %s", (categoria_id,))
            if cur.rowcount == 0:
                raise ValueError("Categoria não encontrada.")
        self.db.commit()