import hashlib
import os
import psycopg
from psycopg.rows import dict_row
from config import (
    DATABASE_URL,
    CATEGORIAS_INICIAIS,
    ADMIN_EMAIL,
    ADMIN_SENHA,
    ADMIN_NOME,
    ADMIN_BAIRRO,
)


def _gerar_hash(senha: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", senha.encode(), bytes.fromhex(salt), 100_000
    ).hex()


# ───────────────────────── Banco (PostgreSQL na Nuvem) ─────────────────────────
class Banco:
    def __init__(self, url: str = DATABASE_URL):
        self.conn = psycopg.connect(url, row_factory=dict_row)
        self._criar_tabelas()
        self._popular_categorias()
        self._migrar_registros_legados()
        self._popular_admin()

    def _criar_tabelas(self):
        with self.conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS usuarios (
                    id         SERIAL PRIMARY KEY,
                    nome       TEXT NOT NULL,
                    email      TEXT NOT NULL UNIQUE,
                    senha_hash TEXT NOT NULL,
                    salt       TEXT NOT NULL,
                    bairro     TEXT NOT NULL,
                    pontos     INTEGER NOT NULL DEFAULT 0,
                    is_admin   BOOLEAN NOT NULL DEFAULT FALSE
                );
                ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS is_admin BOOLEAN NOT NULL DEFAULT FALSE;

                CREATE TABLE IF NOT EXISTS categorias (
                    id        SERIAL PRIMARY KEY,
                    nome      TEXT NOT NULL UNIQUE,
                    lixeira   TEXT NOT NULL,
                    pontos    INTEGER NOT NULL,
                    instrucao TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS registros (
                    id           SERIAL PRIMARY KEY,
                    usuario_id   INTEGER NOT NULL REFERENCES usuarios(id),
                    categoria_id INTEGER NOT NULL REFERENCES categorias(id),
                    quantidade   INTEGER NOT NULL,
                    pontos       INTEGER NOT NULL,
                    data         TEXT NOT NULL
                );
                ALTER TABLE registros
                    ADD COLUMN IF NOT EXISTS categoria_id INTEGER REFERENCES categorias(id);
                """
            )
        self.conn.commit()

    def _popular_categorias(self):
        with self.conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO categorias (nome, lixeira, pontos, instrucao) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (nome) DO NOTHING",
                CATEGORIAS_INICIAIS,
            )
        self.conn.commit()

    def _migrar_registros_legados(self):
        with self.conn.cursor() as cur:
            cur.execute(
                """
                DO $$
                BEGIN
                    IF EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = 'public'
                          AND table_name = 'registros'
                          AND column_name = 'item_id'
                    ) THEN
                        ALTER TABLE registros ALTER COLUMN item_id DROP NOT NULL;

                        IF EXISTS (
                            SELECT 1 FROM information_schema.tables
                            WHERE table_schema = 'public'
                              AND table_name = 'itens'
                        ) THEN
                            UPDATE registros r
                            SET categoria_id = COALESCE(
                                (
                                    SELECT c.id
                                    FROM itens i
                                    JOIN categorias c ON LOWER(c.nome) = LOWER(i.tipo)
                                    WHERE i.id = r.item_id
                                    LIMIT 1
                                ),
                                (
                                    SELECT c.id
                                    FROM itens i
                                    JOIN categorias c ON LOWER(c.lixeira) = LOWER(i.lixeira)
                                    WHERE i.id = r.item_id
                                    LIMIT 1
                                ),
                                (SELECT id FROM categorias ORDER BY id LIMIT 1)
                            )
                            WHERE r.categoria_id IS NULL;
                        END IF;
                    END IF;
                END $$;
                """
            )
        self.conn.commit()

    def _popular_admin(self):
        salt = os.urandom(16).hex()
        senha_hash = _gerar_hash(ADMIN_SENHA, salt)
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO usuarios (nome, email, senha_hash, salt, bairro, pontos, is_admin)
                VALUES (%s, %s, %s, %s, %s, 0, TRUE)
                ON CONFLICT (email) DO NOTHING
                """,
                (ADMIN_NOME, ADMIN_EMAIL.strip().lower(), senha_hash, salt, ADMIN_BAIRRO),
            )
        self.conn.commit()

    def fechar(self):
        self.conn.close()