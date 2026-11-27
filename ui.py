import re
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

import questionary
from questionary import Choice, Separator, Style as QStyle
from rich import box
from rich.align import Align
from rich.console import Console, Group
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.table import Table
from rich.text import Text

from config import LIXEIRAS
from database import Banco
from models import Categoria, Usuario
from services import AuthService, ReciclagemService

console = Console()

README_PATH = Path(__file__).resolve().parent / "README.md"

# ───────────────────────── Design Tokens (Semânticos) ─────────────────────────
TOKENS = {
    "brand": "#22c55e",
    "brand_bright": "#4ade80",
    "brand_soft": "#86efac",
    "brand_deep": "#16a34a",
    "info": "#38bdf8",
    "warn": "#f59e0b",
    "danger": "#ef4444",
    "earth": "#c08457",
    "ink": "#f8fafc",
    "ink_secondary": "#cbd5e1",
    "muted": "#94a3b8",
    "border": "#475569",
}

Q_STYLE = QStyle(
    [
        ("qmark", f"fg:{TOKENS['brand']} bold"),
        ("question", f"bold fg:{TOKENS['ink']}"),
        ("answer", f"fg:{TOKENS['brand']} bold"),
        ("pointer", f"fg:{TOKENS['brand']} bold"),
        ("highlighted", f"fg:{TOKENS['brand_bright']} bold"),
        ("selected", f"fg:{TOKENS['info']} bold"),
        ("separator", f"fg:{TOKENS['border']}"),
        ("instruction", f"fg:{TOKENS['muted']} italic"),
        ("text", f"fg:{TOKENS['ink_secondary']}"),
        ("disabled", f"fg:{TOKENS['muted']} italic"),
    ]
)

# Cor + símbolo geométrico distinto (nunca depender apenas de cor)
ESTILO_LIXEIRA = {
    "Azul": ("bold #60a5fa", "●"),
    "Vermelha": ("bold #f87171", "◆"),
    "Verde": ("bold #4ade80", "▲"),
    "Amarela": ("bold #facc15", "■"),
    "Marrom": ("bold #d97706", "◉"),
    "Cinza": ("bold #cbd5e1", "○"),
    "Laranja": ("bold #fb923c", "◈"),
}

TRILHA_PATENTES = [
    (1, "Iniciante Verde", 0, TOKENS["brand_bright"]),
    (2, "Coletor Ativo", 100, TOKENS["brand"]),
    (3, "Guardião Urbano", 200, TOKENS["info"]),
    (4, "Embaixador Eco", 300, TOKENS["warn"]),
    (5, "Lenda Sustentável", 400, TOKENS["warn"]),
]

PATENTES = {nivel: (nome, cor) for nivel, nome, _, cor in TRILHA_PATENTES}

EMAIL_REGEX = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
MARCADOR_MENU = "•"
VOLTAR = "__voltar__"


# ───────────────────────── Formatação pt-BR & Texto ─────────────────────────
def fmt_int(valor: int) -> str:
    return f"{valor:,}".replace(",", ".")


def fmt_decimal(valor: float, casas: int = 2) -> str:
    return f"{valor:,.{casas}f}".replace(",", "_").replace(".", ",").replace("_", ".")


def truncar(texto: str, limite: int) -> str:
    texto = texto.strip()
    if len(texto) <= limite:
        return texto
    return texto[: max(limite - 1, 1)].rstrip() + "…"


def obter_iniciais(nome: str) -> str:
    partes = [p for p in nome.strip().split() if p]
    if not partes:
        return "EC"
    if len(partes) == 1:
        return partes[0][:2].upper()
    return f"{partes[0][0]}{partes[-1][0]}".upper()


# ───────────────────────── Header do README.md (Menu Inicial) ─────────────────────────
def carregar_arte_readme(caminho: Path = README_PATH) -> list[str]:
    """Lê o header ASCII/Braille diretamente do README.md removendo cercas Markdown."""
    if not caminho.exists():
        return ["ECO LOGIC"]

    linhas_brutas = caminho.read_text(encoding="utf-8").splitlines()
    dentro_bloco = False
    linhas_bloco: list[str] = []

    for linha in linhas_brutas:
        if linha.strip().startswith("```"):
            if not dentro_bloco:
                dentro_bloco = True
                continue
            break
        if dentro_bloco:
            linhas_bloco.append(linha)

    linhas = linhas_bloco if linhas_bloco else linhas_brutas

    while linhas and not linhas[0].strip():
        linhas.pop(0)
    while linhas and not linhas[-1].strip():
        linhas.pop()

    return linhas or ["ECO LOGIC"]


def renderizar_header_readme(caminho: Path = README_PATH) -> Text:
    """Estiliza a arte do README.md com a árvore toda verde e alinhamento preservado."""
    linhas = carregar_arte_readme(caminho)
    total_linhas = max(len(linhas), 1)

    tons_verde = [
        TOKENS["brand_soft"],
        TOKENS["brand_bright"],
        TOKENS["brand"],
        TOKENS["brand_deep"],
    ]
    texto = Text()

    for idx, linha in enumerate(linhas):
        if idx > 0:
            texto.append("\n")

        faixa = min(
            len(tons_verde) - 1,
            int((idx / total_linhas) * len(tons_verde)),
        )
        cor_verde = tons_verde[faixa]

        for ch in linha:
            codigo = ord(ch)
            if 0x2800 <= codigo <= 0x28FF:
                texto.append(ch, style=f"bold {cor_verde}")
            elif ch == " ":
                texto.append(ch)
            else:
                texto.append(ch, style=f"bold {TOKENS['ink']}")

    return texto


# ───────────────────────── Helpers Questionary ─────────────────────────
def _opcao(rotulo: str, value) -> Choice:
    # Questionary converte value=None para o próprio texto do título; usa sentinela explícito.
    valor_seguro = VOLTAR if value is None else value
    return Choice(f"{MARCADOR_MENU}  {rotulo}", value=valor_seguro)


def _sep(rotulo: str = "") -> Separator:
    largura = min(max(console.size.width - 24, 18), 26)
    if not rotulo:
        return Separator("─" * largura)
    texto = f" {rotulo} "
    laterais = max((largura - len(texto)) // 2, 2)
    return Separator(f"{'─' * laterais}{texto}{'─' * laterais}")


def _q_select(
    mensagem: str,
    choices: list,
    instrucao: str = "(↑/↓ navegar · Enter confirmar · Ctrl+C voltar)",
):
    return questionary.select(
        mensagem,
        choices=choices,
        style=Q_STYLE,
        pointer="❯",
        qmark="◆",
        instruction=instrucao,
        use_shortcuts=False,
    ).ask(kbi_msg="")


def _q_text(
    mensagem: str,
    default: str = "",
    validate=None,
    instrucao: str | None = None,
) -> str | None:
    kwargs = {
        "default": default,
        "style": Q_STYLE,
        "qmark": "›",
    }
    if validate is not None:
        kwargs["validate"] = validate
    if instrucao is not None:
        kwargs["instruction"] = instrucao
    return questionary.text(mensagem, **kwargs).ask(kbi_msg="")


def _q_password(mensagem: str, validate=None) -> str | None:
    kwargs = {
        "style": Q_STYLE,
        "qmark": "›",
    }
    if validate is not None:
        kwargs["validate"] = validate
    return questionary.password(mensagem, **kwargs).ask(kbi_msg="")


def _q_confirm(mensagem: str, default: bool = True) -> bool | None:
    return questionary.confirm(
        mensagem,
        default=default,
        style=Q_STYLE,
        qmark="?",
    ).ask(kbi_msg="")


def _q_pausar(mensagem: str = "Pressione qualquer tecla para voltar…"):
    console.print()
    questionary.press_any_key_to_continue(mensagem, style=Q_STYLE).ask(kbi_msg="")


# ───────────────────────── Motor Visual (Rich Full-Block CLI) ─────────────────────────
class UI:
    @staticmethod
    def limpar():
        console.clear()

    @staticmethod
    def largura_util() -> int:
        return max(console.size.width, 60)

    @staticmethod
    def badge_lixeira(lixeira: str) -> str:
        estilo, simbolo = ESTILO_LIXEIRA.get(lixeira, (f"bold {TOKENS['ink']}", "●"))
        return f"[{estilo}]{simbolo} {lixeira}[/]"

    @staticmethod
    def badge_papel(is_admin: bool) -> str:
        if is_admin:
            return f"[bold #0f172a on {TOKENS['warn']}] Admin [/]"
        return f"[bold #0f172a on {TOKENS['brand']}] Morador [/]"

    @staticmethod
    def barra_progresso(percentual: int, largura: int, cor: str = TOKENS["brand"]) -> str:
        pct = max(0, min(100, percentual))
        cheios = int((pct / 100) * largura)
        vazios = largura - cheios
        return f"[{cor}]{'━' * cheios}[/][{TOKENS['border']}]{'─' * vazios}[/]"

    @staticmethod
    def calcular_progresso(pontos: int) -> tuple[int, int, float, str, str]:
        nivel = (pontos // 100) + 1
        progresso = pontos % 100
        co2 = pontos * 0.12
        patente, cor = PATENTES.get(nivel, ("Lenda Sustentável", TOKENS["warn"]))
        return nivel, progresso, co2, patente, cor

    @classmethod
    @contextmanager
    def carregando(cls, texto: str):
        """Exibe spinner apenas durante operações reais de rede/banco."""
        with Progress(
            SpinnerColumn(spinner_name="dots", style=f"bold {TOKENS['brand']}"),
            TextColumn(f"[{TOKENS['info']}]{texto}[/]"),
            transient=True,
            console=console,
        ) as progress:
            progress.add_task(description=texto, total=None)
            yield

    @classmethod
    def divisor(cls, cor: str = TOKENS["border"], largura: int = 52):
        tamanho = min(console.size.width, largura)
        console.print(Text("─" * tamanho, style=cor))

    @classmethod
    def bloco(
        cls,
        conteudo,
        titulo: str = "",
        subtitulo: str = "",
        cor_borda: str = TOKENS["border"],
        padding: tuple[int, int] = (0, 2),
        altura: int | None = None,
    ) -> Panel:
        return Panel(
            conteudo,
            title=f"[bold {TOKENS['ink']}]{titulo}[/]" if titulo else None,
            title_align="left",
            subtitle=f"[{TOKENS['muted']}]{subtitulo}[/]" if subtitulo else None,
            subtitle_align="right",
            border_style=cor_borda,
            box=box.ROUNDED,
            padding=padding,
            height=altura,
            expand=True,
        )

    @classmethod
    def grade_blocos(
        cls,
        blocos: list[tuple[Panel, int]],
        largura_minima: int = 84,
    ):
        """Compõe blocos lado a lado com bordas simétricas ou empilha em telas estreitas."""
        if cls.largura_util() < largura_minima or len(blocos) <= 1:
            for painel, _ in blocos:
                console.print(painel)
            return

        grade = Table.grid(expand=True, pad_edge=False)
        for idx, (_, peso) in enumerate(blocos):
            grade.add_column(ratio=peso)
            if idx < len(blocos) - 1:
                grade.add_column(width=2)

        linha: list = []
        for idx, (painel, _) in enumerate(blocos):
            linha.append(painel)
            if idx < len(blocos) - 1:
                linha.append("")
        grade.add_row(*linha)
        console.print(grade)

    @classmethod
    def cabecalho_inicial(cls):
        """Exibe o header do README.md exclusivamente no menu inicial."""
        cls.limpar()
        arte = renderizar_header_readme()
        subtitulo = Text(
            "Reciclagem urbana com pontuação e ranking por bairro",
            style=TOKENS["muted"],
        )

        console.print()
        console.print(arte)
        console.print()
        console.print(subtitulo)
        console.print()
        cls.divisor(TOKENS["border"], largura=52)
        console.print()

    @classmethod
    def cabecalho_bloco(
        cls,
        titulo: str,
        subtitulo: str = "",
        breadcrumb: str = "",
        usuario: Usuario | None = None,
        passo: str = "",
        cor_borda: str = TOKENS["brand"],
    ):
        """Bloco de topo unificado para todos os submenus (sem o header do README.md)."""
        cls.limpar()
        topo = Table.grid(expand=True)
        topo.add_column(justify="left")
        topo.add_column(justify="right")

        esq_meta = f"[{TOKENS['muted']}]EcoLogic[/]"
        if breadcrumb:
            esq_meta += f"  [{TOKENS['border']}]›[/]  [{TOKENS['muted']}]{breadcrumb}[/]"

        dir_meta = ""
        if passo:
            dir_meta = f"[{TOKENS['info']}]{passo}[/]"
        elif usuario is not None:
            dir_meta = (
                f"[{TOKENS['ink_secondary']}]{truncar(usuario.nome, 22)}[/]  "
                f"[{TOKENS['border']}]│[/]  "
                f"[bold {TOKENS['brand_bright']}]{fmt_int(usuario.pontos)} pts[/]"
            )

        topo.add_row(esq_meta, dir_meta)
        topo.add_row(
            f"[bold {TOKENS['ink']}]{titulo}[/]",
            f"[{TOKENS['muted']}]{truncar(usuario.bairro, 22)}[/]" if (usuario and not passo) else "",
        )

        conteudo = Group(topo, Text(subtitulo, style=TOKENS["muted"])) if subtitulo else topo

        console.print(
            Panel(
                conteudo,
                border_style=cor_borda,
                box=box.ROUNDED,
                padding=(0, 2),
                expand=True,
            )
        )
        console.print()

    @classmethod
    def bloco_identidade_usuario(
        cls,
        usuario: Usuario,
        patente: str,
        cor_patente: str,
        posicao_bairro: str = "—",
        titulo: str = "Perfil do usuário",
        cor_borda: str = TOKENS["brand"],
    ) -> Panel:
        """Bloco completo de identidade do usuário com monograma, status e resumo."""
        iniciais = obter_iniciais(usuario.nome)
        cor_avatar = TOKENS["warn"] if usuario.is_admin else TOKENS["brand"]
        avatar = Panel(
            Align.center(f"[bold {TOKENS['ink']}]{iniciais}[/]"),
            border_style=cor_avatar,
            box=box.ROUNDED,
            width=8,
            padding=(0, 1),
        )

        nivel, progresso, co2, _, _ = cls.calcular_progresso(usuario.pontos)

        info_esq = Table.grid(padding=(0, 0))
        info_esq.add_row(
            f"[bold {TOKENS['ink']}]{truncar(usuario.nome, 30)}[/]  {cls.badge_papel(usuario.is_admin)}"
        )
        info_esq.add_row(f"[{TOKENS['muted']}]{usuario.email}[/]")
        info_esq.add_row(
            f"[{cor_patente}]{patente}[/]  [{TOKENS['border']}]│[/]  "
            f"[{TOKENS['muted']}]ID #{usuario.id:03d}[/]  [{TOKENS['border']}]│[/]  "
            f"[{TOKENS['muted']}]Nível {nivel} ({progresso}%)[/]"
        )

        bloco_esq = Table.grid(padding=(0, 2))
        bloco_esq.add_column(width=8)
        bloco_esq.add_column()
        bloco_esq.add_row(avatar, info_esq)

        info_dir = Table.grid(padding=(0, 2))
        info_dir.add_column(justify="right", style=TOKENS["muted"])
        info_dir.add_column(justify="right")
        info_dir.add_row("Bairro", f"[bold {TOKENS['info']}]{truncar(usuario.bairro, 20)}[/]")
        info_dir.add_row("Ranking bairro", f"[bold {TOKENS['warn']}]{posicao_bairro}[/]")
        info_dir.add_row("CO₂ evitado", f"[bold {TOKENS['brand_bright']}]{fmt_decimal(co2)} kg[/]")

        if cls.largura_util() < 78:
            corpo = Group(bloco_esq, Text(""), info_dir)
        else:
            corpo = Table.grid(expand=True)
            corpo.add_column(justify="left", ratio=3)
            corpo.add_column(justify="right", ratio=2)
            corpo.add_row(bloco_esq, Align.right(info_dir))

        return cls.bloco(
            corpo,
            titulo=titulo,
            subtitulo=f"{fmt_int(usuario.pontos)} pts acumulados",
            cor_borda=cor_borda,
            padding=(1, 2),
        )

    @classmethod
    def alerta_sucesso(cls, titulo: str, detalhes: str = ""):
        corpo = f"[bold {TOKENS['brand_bright']}]✔ {titulo}[/]"
        if detalhes:
            corpo += f"\n[{TOKENS['ink_secondary']}]{detalhes}[/]"
        console.print(
            Panel(
                corpo,
                border_style=TOKENS["brand"],
                box=box.ROUNDED,
                padding=(0, 2),
                expand=True,
            )
        )

    @classmethod
    def alerta_erro(cls, mensagem: str, orientacao: str = ""):
        corpo = f"[bold {TOKENS['danger']}]✖ {mensagem}[/]"
        if orientacao:
            corpo += f"\n[{TOKENS['muted']}]{orientacao}[/]"
        console.print(
            Panel(
                corpo,
                border_style=TOKENS["danger"],
                box=box.ROUNDED,
                padding=(0, 2),
                expand=True,
            )
        )

    @classmethod
    def alerta_aviso(cls, mensagem: str, orientacao: str = ""):
        corpo = f"[bold {TOKENS['warn']}]▲ {mensagem}[/]"
        if orientacao:
            corpo += f"\n[{TOKENS['muted']}]{orientacao}[/]"
        console.print(
            Panel(
                corpo,
                border_style=TOKENS["warn"],
                box=box.ROUNDED,
                padding=(0, 2),
                expand=True,
            )
        )

    @classmethod
    def tabela_categorias(cls, categorias: list[Categoria]) -> Table:
        tabela = Table(
            box=box.SIMPLE_HEAD,
            border_style=TOKENS["border"],
            header_style=f"bold {TOKENS['ink_secondary']}",
            expand=True,
            pad_edge=False,
        )
        tabela.add_column("Categoria", style=f"bold {TOKENS['ink']}", min_width=14)
        tabela.add_column("Lixeira", width=15)
        tabela.add_column("Pontos/un", justify="right", style=f"bold {TOKENS['warn']}", width=11)
        tabela.add_column("Preparo para descarte", style=TOKENS["muted"])

        for cat in categorias:
            tabela.add_row(
                cat.nome,
                cls.badge_lixeira(cat.lixeira),
                f"+{fmt_int(cat.pontos)} pts",
                cat.instrucao,
            )
        return tabela

    @classmethod
    def cards_metricas(cls, itens: list[tuple[str, str, str, str]]):
        """Renderiza cards em grade simétrica ou empilhados conforme a largura do terminal."""
        blocos = [
            (
                Panel(
                    Group(
                        Align.center(f"[bold {cor}]{valor}[/]"),
                        Align.center(f"[{TOKENS['muted']}]{rotulo}[/]"),
                    ),
                    title=f"[{TOKENS['muted']}] {titulo} [/]",
                    border_style=TOKENS["border"],
                    box=box.ROUNDED,
                    padding=(0, 1),
                    expand=True,
                ),
                1,
            )
            for titulo, valor, rotulo, cor in itens
        ]
        cls.grade_blocos(blocos, largura_minima=70)


# ───────────────────────── Interface Interativa (Rich + Questionary) ─────────────────────────
class AppConsole:
    def __init__(self, banco: Banco | None = None):
        self.banco: Banco | None = banco
        self.auth: AuthService | None = None
        self.servico: ReciclagemService | None = None
        self.usuario: Usuario | None = None

        if self.banco is None:
            UI.limpar()
            try:
                with UI.carregando("Conectando ao EcoLogic…"):
                    self.banco = Banco()
            except Exception as exc:
                UI.alerta_erro(
                    "Não foi possível conectar ao servidor de dados.",
                    f"Verifique sua conexão com a internet e tente novamente. ({exc})",
                )
                return

        self.auth = AuthService(self.banco)
        self.servico = ReciclagemService(self.banco)

    def executar(self):
        if self.banco is None or self.auth is None or self.servico is None:
            return

        try:
            while True:
                if self.usuario is None:
                    if not self._menu_inicial():
                        break
                else:
                    self._menu_principal()
        except KeyboardInterrupt:
            pass
        finally:
            self.banco.fechar()
            UI.limpar()
            console.print(
                UI.bloco(
                    Align.center(
                        f"[bold {TOKENS['brand_bright']}]Sessão encerrada.[/]\n"
                        f"[{TOKENS['muted']}]Continue reciclando e acompanhando o impacto do seu bairro no EcoLogic.[/]"
                    ),
                    titulo="EcoLogic",
                    cor_borda=TOKENS["border"],
                    padding=(1, 3),
                )
            )

    # ───────────────── Dados Agregados para Perfil & Dashboard ─────────────────
    def _coletar_resumo_perfil(self, usuario: Usuario) -> dict:
        historico: list[dict] = []
        ranking: list[dict] = []
        mapa_lixeira: dict[str, str] = {}

        try:
            historico = self.servico.historico(usuario, limite=500) or []
        except Exception:
            historico = []

        try:
            ranking = self.servico.ranking_bairros() or []
        except Exception:
            ranking = []

        try:
            for cat in self.servico.listar_categorias() or []:
                mapa_lixeira[cat.nome.strip().lower()] = cat.lixeira
        except Exception:
            mapa_lixeira = {}

        total_descartes = len(historico)
        total_unidades = sum(r["quantidade"] for r in historico)
        total_pontos_hist = sum(r["pontos"] for r in historico)
        media_pts = (total_pontos_hist / total_descartes) if total_descartes else 0.0

        por_categoria: dict[str, dict] = defaultdict(lambda: {"qtd": 0, "pontos": 0, "registros": 0})
        for r in historico:
            nome_cat = r.get("categoria") or r.get("nome") or "Outros"
            por_categoria[nome_cat]["qtd"] += r["quantidade"]
            por_categoria[nome_cat]["pontos"] += r["pontos"]
            por_categoria[nome_cat]["registros"] += 1

        distribuicao = sorted(
            [
                {
                    "categoria": nome,
                    "qtd": d["qtd"],
                    "pontos": d["pontos"],
                    "registros": d["registros"],
                    "lixeira": mapa_lixeira.get(nome.strip().lower(), ""),
                }
                for nome, d in por_categoria.items()
            ],
            key=lambda x: x["pontos"],
            reverse=True,
        )

        categoria_favorita = distribuicao[0]["categoria"] if distribuicao else "Nenhuma ainda"

        bairro_alvo = usuario.bairro.strip().lower()
        posicao_bairro = "Sem ranking"
        total_bairro = 0
        moradores_bairro = 1
        for pos, r in enumerate(ranking, 1):
            if r["bairro"].strip().lower() == bairro_alvo:
                posicao_bairro = f"{pos}º de {len(ranking)}"
                total_bairro = r["total"]
                moradores_bairro = r["moradores"]
                break

        participacao_bairro = (
            min(100.0, (usuario.pontos / total_bairro) * 100.0) if total_bairro > 0 else 0.0
        )

        return {
            "recentes": historico[:4],
            "total_descartes": total_descartes,
            "total_unidades": total_unidades,
            "media_pts": media_pts,
            "distribuicao": distribuicao,
            "categoria_favorita": categoria_favorita,
            "posicao_bairro": posicao_bairro,
            "total_bairro": total_bairro,
            "moradores_bairro": moradores_bairro,
            "participacao_bairro": participacao_bairro,
        }

    # ───────────────── Menu Inicial (Único com header do README.md) ─────────────────
    def _menu_inicial(self) -> bool:
        UI.cabecalho_inicial()

        escolha = _q_select(
            "Escolha uma opção:",
            choices=[
                _opcao("Entrar na conta", "login"),
                _opcao("Criar conta", "cadastro"),
                _opcao("Consultar guia das lixeiras", "guia"),
                _sep(),
                _opcao("Sair", "sair"),
            ],
            instrucao="(↑/↓ navegar · Enter confirmar)",
        )

        if escolha == "login":
            self._tela_login()
        elif escolha == "cadastro":
            self._tela_cadastro()
        elif escolha == "guia":
            self._tela_guia(breadcrumb="Guia das lixeiras")
        elif escolha in ("sair", None):
            return False
        return True

    # ───────────────── Autenticação (Submenus em Bloco) ─────────────────
    def _tela_login(self):
        email_salvo = ""
        erro_atual = ""

        while True:
            UI.cabecalho_bloco(
                "Entrar na conta",
                "Use o e-mail e a senha cadastrados para acessar seu painel",
                breadcrumb="Acesso › Entrar",
            )

            if erro_atual:
                UI.alerta_erro(
                    erro_atual,
                    "Revise o e-mail ou tente outra senha. Pressione Ctrl+C para voltar.",
                )
            else:
                console.print(
                    UI.bloco(
                        f"[{TOKENS['ink_secondary']}]Preencha suas credenciais abaixo.[/] "
                        f"[{TOKENS['muted']}]Pressione Ctrl+C a qualquer momento para voltar ao menu inicial.[/]",
                        titulo="Credenciais",
                        cor_borda=TOKENS["border"],
                    )
                )
            console.print()

            email = _q_text(
                "E-mail:",
                default=email_salvo,
                validate=lambda val: (
                    True
                    if EMAIL_REGEX.fullmatch(val.strip())
                    else "Informe um e-mail válido (ex: nome@dominio.com)."
                ),
            )
            if email is None:
                return
            email_salvo = email.strip()

            senha = _q_password(
                "Senha:",
                validate=lambda val: True if len(val) > 0 else "Informe sua senha.",
            )
            if senha is None:
                return

            console.print()
            try:
                with UI.carregando("Autenticando…"):
                    self.usuario = self.auth.login(email_salvo, senha)
                return
            except ValueError as exc:
                erro_atual = str(exc)

    def _tela_cadastro(self):
        dados = {"nome": "", "email": "", "bairro": ""}
        erro_atual = ""

        while True:
            UI.cabecalho_bloco(
                "Criar conta",
                "Cadastre-se para registrar descartes e acompanhar seu bairro",
                breadcrumb="Acesso › Criar conta",
                passo="Etapa 1 de 2 · Dados",
                cor_borda=TOKENS["info"],
            )

            if erro_atual:
                UI.alerta_erro(
                    erro_atual,
                    "Os dados preenchidos foram mantidos abaixo para correção.",
                )
            else:
                console.print(
                    UI.bloco(
                        f"[{TOKENS['ink_secondary']}]Todos os campos são obrigatórios.[/] "
                        f"[{TOKENS['muted']}]A senha precisa ter pelo menos 6 caracteres. Ctrl+C cancela.[/]",
                        titulo="Informações da conta",
                        cor_borda=TOKENS["border"],
                    )
                )
            console.print()

            nome = _q_text(
                "Nome completo:",
                default=dados["nome"],
                validate=lambda val: True if val.strip() else "Informe seu nome completo.",
            )
            if nome is None:
                if self._confirmar_descarte_rascunho(dados):
                    return
                continue
            dados["nome"] = nome.strip()

            email = _q_text(
                "E-mail:",
                default=dados["email"],
                validate=lambda val: (
                    True
                    if EMAIL_REGEX.fullmatch(val.strip())
                    else "Informe um e-mail válido (ex: nome@dominio.com)."
                ),
            )
            if email is None:
                if self._confirmar_descarte_rascunho(dados):
                    return
                continue
            dados["email"] = email.strip().lower()

            bairro = _q_text(
                "Bairro:",
                default=dados["bairro"],
                validate=lambda val: True if val.strip() else "Informe o nome do seu bairro.",
            )
            if bairro is None:
                if self._confirmar_descarte_rascunho(dados):
                    return
                continue
            dados["bairro"] = bairro.strip()

            senha = _q_password(
                "Senha (mínimo 6 caracteres):",
                validate=lambda val: (
                    True if len(val) >= 6 else "Use pelo menos 6 caracteres."
                ),
            )
            if senha is None:
                if self._confirmar_descarte_rascunho(dados):
                    return
                continue

            confirmar_senha = _q_password(
                "Confirmar senha:",
                validate=lambda val: True if val == senha else "As senhas não coincidem.",
            )
            if confirmar_senha is None:
                if self._confirmar_descarte_rascunho(dados):
                    return
                continue

            UI.cabecalho_bloco(
                "Criar conta",
                "Confira seus dados antes de finalizar o cadastro",
                breadcrumb="Acesso › Criar conta",
                passo="Etapa 2 de 2 · Revisão",
                cor_borda=TOKENS["info"],
            )

            resumo = Table.grid(padding=(0, 3))
            resumo.add_row(f"[{TOKENS['muted']}]Nome[/]", f"[bold {TOKENS['ink']}]{dados['nome']}[/]")
            resumo.add_row(f"[{TOKENS['muted']}]E-mail[/]", f"[{TOKENS['info']}]{dados['email']}[/]")
            resumo.add_row(f"[{TOKENS['muted']}]Bairro[/]", f"[{TOKENS['brand_bright']}]{dados['bairro']}[/]")
            console.print(UI.bloco(resumo, titulo="Resumo do cadastro", cor_borda=TOKENS["info"], padding=(1, 2)))
            console.print()

            acao = _q_select(
                "Como deseja prosseguir?",
                choices=[
                    _opcao("Criar conta", "salvar"),
                    _opcao("Editar dados", "editar"),
                    _opcao("Cancelar cadastro", "cancelar"),
                ],
            )
            if acao == "editar":
                erro_atual = ""
                continue
            if acao in ("cancelar", None):
                return

            try:
                with UI.carregando("Criando conta…"):
                    self.usuario = self.auth.cadastrar(
                        dados["nome"], dados["email"], senha, dados["bairro"]
                    )
                UI.alerta_sucesso("Conta criada.", "Você já está conectado ao painel.")
                _q_pausar("Pressione qualquer tecla para abrir o painel…")
                return
            except ValueError as exc:
                erro_atual = str(exc)

    @staticmethod
    def _confirmar_descarte_rascunho(dados: dict[str, str]) -> bool:
        if not any(v.strip() for v in dados.values()):
            return True
        console.print()
        resp = _q_confirm("Descartar os dados preenchidos e voltar?", default=False)
        return resp is True or resp is None

    # ───────────────── Painel Principal (Layout Completo Bento em CLI) ─────────────────
    def _menu_principal(self):
        u = self.usuario
        nivel, progresso, co2, patente, cor_patente = UI.calcular_progresso(u.pontos)
        resumo = self._coletar_resumo_perfil(u)

        UI.limpar()

        # Bloco 1: Identidade completa do usuário (Full-width)
        console.print(
            UI.bloco_identidade_usuario(
                u,
                patente=patente,
                cor_patente=cor_patente,
                posicao_bairro=resumo["posicao_bairro"],
                titulo="EcoLogic · Painel do usuário",
                cor_borda=TOKENS["brand"],
            )
        )

        # Bloco 2A: Progresso e Métricas
        faltam = 100 - progresso
        largura_barra = 26 if UI.largura_util() >= 90 else 20
        barra = UI.barra_progresso(progresso, largura_barra, TOKENS["brand"])

        kpis = Table.grid(expand=True, pad_edge=False)
        kpis.add_column(ratio=1)
        kpis.add_column(ratio=1)
        kpis.add_column(ratio=1)
        kpis.add_row(
            f"[{TOKENS['muted']}]Pontos[/]",
            f"[{TOKENS['muted']}]Nível[/]",
            f"[{TOKENS['muted']}]Descartes[/]",
        )
        kpis.add_row(
            f"[bold {TOKENS['brand_bright']}]{fmt_int(u.pontos)} pts[/]",
            f"[bold {TOKENS['warn']}]Nível {nivel}[/]",
            f"[bold {TOKENS['ink']}]{fmt_int(resumo['total_descartes'])} reg.[/]",
        )
        kpis.add_row("", "", "")
        kpis.add_row(
            f"[{TOKENS['muted']}]Unidades[/]",
            f"[{TOKENS['muted']}]Média/reg.[/]",
            f"[{TOKENS['muted']}]Mais reciclado[/]",
        )
        kpis.add_row(
            f"[bold {TOKENS['info']}]{fmt_int(resumo['total_unidades'])} un[/]",
            f"[bold {TOKENS['ink_secondary']}]{fmt_decimal(resumo['media_pts'], 1)} pts[/]",
            f"[bold {TOKENS['brand_bright']}]{truncar(resumo['categoria_favorita'], 16)}[/]",
        )

        bloco_metricas = UI.bloco(
            Group(
                kpis,
                Text(""),
                Text.from_markup(
                    f"[{TOKENS['muted']}]Rumo ao Nível {nivel + 1}[/]  "
                    f"[bold {TOKENS['ink']}]{progresso}%[/]  "
                    f"[{TOKENS['muted']}](faltam {faltam} pts)[/]"
                ),
                Text.from_markup(barra),
            ),
            titulo="Progresso e métricas",
            cor_borda=TOKENS["border"],
            padding=(1, 2),
            altura=12,
        )

        # Bloco 2B: Atividade recente + Comunidade
        if resumo["recentes"]:
            tab_rec = Table(
                box=None,
                show_header=True,
                header_style=f"bold {TOKENS['muted']}",
                expand=True,
                pad_edge=False,
            )
            tab_rec.add_column("Data", style=TOKENS["muted"], width=6)
            tab_rec.add_column("Material", style=TOKENS["ink"])
            tab_rec.add_column("Pts", justify="right", style=f"bold {TOKENS['brand_bright']}", width=7)
            for r in resumo["recentes"][:3]:
                data_curta = r["data"][:5]
                nome_cat = truncar(r.get("categoria") or r.get("nome") or "—", 15)
                tab_rec.add_row(data_curta, nome_cat, f"+{fmt_int(r['pontos'])}")
            conteudo_rec = Group(
                tab_rec,
                Text(""),
                Text.from_markup(
                    f"[{TOKENS['muted']}]Bairro {truncar(u.bairro, 12)}:[/] "
                    f"[bold {TOKENS['warn']}]{resumo['posicao_bairro']}[/] "
                    f"[{TOKENS['muted']}]· {fmt_int(resumo['total_bairro'])} pts[/]"
                ),
            )
        else:
            conteudo_rec = Group(
                Text.from_markup(
                    f"[{TOKENS['muted']}]Nenhum descarte registrado ainda.[/]\n"
                    f"[{TOKENS['ink_secondary']}]Selecione 'Registrar descarte' abaixo para pontuar.[/]"
                ),
                Text(""),
                Text.from_markup(
                    f"[{TOKENS['muted']}]Bairro {truncar(u.bairro, 12)}:[/] "
                    f"[bold {TOKENS['warn']}]{resumo['posicao_bairro']}[/]"
                ),
            )

        bloco_atividade = UI.bloco(
            conteudo_rec,
            titulo="Atividade recente",
            cor_borda=TOKENS["border"],
            padding=(1, 2),
            altura=12,
        )

        UI.grade_blocos([(bloco_metricas, 3), (bloco_atividade, 2)], largura_minima=86)
        console.print()

        opcoes: list = [
            _opcao("Perfil do usuário", "perfil"),
            _opcao("Registrar descarte", "registrar"),
            _opcao("Ver histórico de descartes", "historico"),
            _opcao("Ver ranking de bairros", "ranking"),
            _opcao("Consultar guia das lixeiras", "guia"),
        ]

        if u.is_admin:
            opcoes.append(_sep("Administração"))
            opcoes.append(_opcao("Gerenciar categorias", "admin"))

        opcoes.append(_sep("Sessão"))
        opcoes.append(_opcao("Encerrar sessão", "logout"))

        escolha = _q_select("O que deseja fazer?", choices=opcoes)

        if escolha == "perfil":
            self._tela_perfil()
        elif escolha == "registrar":
            self._tela_registrar()
        elif escolha == "historico":
            self._tela_historico()
        elif escolha == "ranking":
            self._tela_ranking()
        elif escolha == "guia":
            self._tela_guia(breadcrumb="Painel › Guia das lixeiras")
        elif escolha == "admin" and u.is_admin:
            self._menu_admin()
        elif escolha in ("logout", None):
            console.print()
            if _q_confirm("Encerrar sessão e voltar à tela inicial?", default=False):
                self.usuario = None

    # ───────────────── Submenu Dedicado: Perfil do Usuário (Blocos Inteiros) ─────────────────
    def _tela_perfil(self):
        while True:
            u = self.usuario
            nivel, progresso, co2, patente, cor_patente = UI.calcular_progresso(u.pontos)
            resumo = self._coletar_resumo_perfil(u)

            UI.cabecalho_bloco(
                "Perfil do usuário",
                "Resumo completo de identidade, conquistas e distribuição de reciclagem",
                breadcrumb="Painel › Perfil do usuário",
                usuario=u,
                cor_borda=TOKENS["brand"],
            )

            # Bloco 1: Cartão de Identidade
            console.print(
                UI.bloco_identidade_usuario(
                    u,
                    patente=patente,
                    cor_patente=cor_patente,
                    posicao_bairro=resumo["posicao_bairro"],
                    titulo="Identidade e conta",
                    cor_borda=TOKENS["brand"],
                )
            )

            # Bloco 2A: Estatísticas detalhadas
            tab_stats = Table.grid(expand=True, padding=(0, 2))
            tab_stats.add_column(justify="left", style=TOKENS["muted"])
            tab_stats.add_column(justify="right")
            tab_stats.add_row("Saldo acumulado", f"[bold {TOKENS['brand_bright']}]{fmt_int(u.pontos)} pts[/]")
            tab_stats.add_row("Descartes registrados", f"[bold {TOKENS['ink']}]{fmt_int(resumo['total_descartes'])}[/]")
            tab_stats.add_row("Unidades recicladas", f"[bold {TOKENS['info']}]{fmt_int(resumo['total_unidades'])} un[/]")
            tab_stats.add_row("Média por descarte", f"[bold {TOKENS['ink_secondary']}]{fmt_decimal(resumo['media_pts'], 1)} pts[/]")
            tab_stats.add_row("Impacto ambiental", f"[bold {TOKENS['info']}]{fmt_decimal(co2)} kg CO₂[/]")
            tab_stats.add_row("Categoria principal", f"[bold {TOKENS['brand_bright']}]{truncar(resumo['categoria_favorita'], 20)}[/]")
            tab_stats.add_row(
                f"Participação em {truncar(u.bairro, 14)}",
                f"[bold {TOKENS['warn']}]{fmt_decimal(resumo['participacao_bairro'], 1)}%[/]",
            )

            bloco_stats = UI.bloco(
                tab_stats,
                titulo="Estatísticas de reciclagem",
                cor_borda=TOKENS["border"],
                padding=(1, 2),
                altura=11,
            )

            # Bloco 2B: Trilha de patentes
            tab_trilha = Table.grid(expand=True, padding=(0, 1))
            tab_trilha.add_column(width=3)
            tab_trilha.add_column(justify="left")
            tab_trilha.add_column(justify="right", width=12)

            for nv, nome_pat, min_pts, cor_pat in TRILHA_PATENTES:
                eh_atual = (nv == nivel) or (nv == 5 and nivel >= 5)
                concluida = nivel > nv and not eh_atual
                if concluida:
                    marcador = f"[{TOKENS['brand']}]✔[/]"
                    rotulo = f"[{TOKENS['ink_secondary']}]{nome_pat}[/]"
                    meta = f"[{TOKENS['muted']}]{fmt_int(min_pts)}+ pts[/]"
                elif eh_atual:
                    marcador = f"[bold {cor_pat}]❯[/]"
                    rotulo = f"[bold {cor_pat}]{nome_pat}[/]"
                    meta = f"[bold {TOKENS['ink']}]Atual[/]"
                else:
                    marcador = f"[{TOKENS['border']}]○[/]"
                    rotulo = f"[{TOKENS['muted']}]{nome_pat}[/]"
                    meta = f"[{TOKENS['muted']}]{fmt_int(min_pts)} pts[/]"
                tab_trilha.add_row(marcador, rotulo, meta)

            barra_trilha = UI.barra_progresso(progresso, 22, TOKENS["brand"])
            bloco_trilha = UI.bloco(
                Group(
                    tab_trilha,
                    Text(""),
                    Text.from_markup(
                        f"[{TOKENS['muted']}]Nível {nivel} → {nivel + 1}[/]  "
                        f"{barra_trilha}  [bold {TOKENS['ink']}]{progresso}%[/]"
                    ),
                ),
                titulo="Trilha de patentes",
                cor_borda=TOKENS["border"],
                padding=(1, 2),
                altura=11,
            )

            UI.grade_blocos([(bloco_stats, 1), (bloco_trilha, 1)], largura_minima=84)

            # Bloco 3: Distribuição por categoria (Full-width)
            if resumo["distribuicao"]:
                max_pts_cat = max(d["pontos"] for d in resumo["distribuicao"]) or 1
                tab_dist = Table(
                    box=box.SIMPLE_HEAD,
                    border_style=TOKENS["border"],
                    header_style=f"bold {TOKENS['ink_secondary']}",
                    expand=True,
                    pad_edge=False,
                )
                tab_dist.add_column("Categoria", style=f"bold {TOKENS['ink']}", min_width=14)
                tab_dist.add_column("Lixeira", width=15)
                tab_dist.add_column("Unid.", justify="right", style=TOKENS["info"], width=7)
                tab_dist.add_column("Participação", width=18)
                tab_dist.add_column("Pontos", justify="right", style=f"bold {TOKENS['brand_bright']}", width=11)

                for item in resumo["distribuicao"][:6]:
                    preenchido = max(1, int((item["pontos"] / max_pts_cat) * 14))
                    barra_cat = (
                        f"[{TOKENS['brand']}]{'█' * preenchido}[/]"
                        f"[{TOKENS['border']}]{'░' * (14 - preenchido)}[/]"
                    )
                    lixeira_txt = (
                        UI.badge_lixeira(item["lixeira"])
                        if item["lixeira"]
                        else f"[{TOKENS['muted']}]—[/]"
                    )
                    tab_dist.add_row(
                        item["categoria"],
                        lixeira_txt,
                        f"{fmt_int(item['qtd'])}x",
                        barra_cat,
                        f"+{fmt_int(item['pontos'])} pts",
                    )

                console.print(
                    UI.bloco(
                        tab_dist,
                        titulo="Distribuição por categoria",
                        subtitulo=f"{len(resumo['distribuicao'])} categoria(s) reciclada(s)",
                        cor_borda=TOKENS["border"],
                    )
                )
            else:
                console.print(
                    UI.bloco(
                        f"[{TOKENS['muted']}]Ainda não há categorias recicladas no seu histórico. "
                        f"Registre seu primeiro descarte para visualizar a distribuição.[/]",
                        titulo="Distribuição por categoria",
                        cor_borda=TOKENS["border"],
                    )
                )

            console.print()
            acao = _q_select(
                "Ações do perfil:",
                choices=[
                    _opcao("Registrar descarte", "registrar"),
                    _opcao("Ver histórico de descartes", "historico"),
                    _opcao("Ver ranking de bairros", "ranking"),
                    _sep(),
                    _opcao("Voltar ao painel", "voltar"),
                ],
            )
            if acao == "registrar":
                self._tela_registrar()
            elif acao == "historico":
                self._tela_historico()
            elif acao == "ranking":
                self._tela_ranking()
            else:
                return

    # ───────────────── Registrar Descarte (Blocos Inteiros) ─────────────────
    def _tela_registrar(self):
        while True:
            UI.cabecalho_bloco(
                "Registrar descarte",
                "Selecione a categoria do material reciclado",
                breadcrumb="Painel › Registrar descarte",
                usuario=self.usuario,
                passo="Etapa 1 de 2 · Categoria",
            )

            try:
                with UI.carregando("Carregando categorias…"):
                    categorias = self.servico.listar_categorias()
            except Exception as exc:
                UI.alerta_erro("Não foi possível carregar as categorias.", str(exc))
                _q_pausar()
                return

            if not categorias:
                UI.alerta_aviso(
                    "Nenhuma categoria disponível.",
                    "Um administrador precisa cadastrar categorias antes de registrar descartes.",
                )
                _q_pausar()
                return

            console.print(
                UI.bloco(
                    f"[{TOKENS['ink_secondary']}]Escolha uma das [bold {TOKENS['ink']}]{len(categorias)} categorias[/] abaixo.[/] "
                    f"[{TOKENS['muted']}]A instrução de preparo aparece na próxima etapa antes da confirmação.[/]",
                    titulo="Seleção de material",
                    subtitulo=f"Saldo atual: {fmt_int(self.usuario.pontos)} pts",
                    cor_borda=TOKENS["border"],
                )
            )
            console.print()

            largura_nome = min(max(len(c.nome) for c in categorias), 24)
            opcoes = [
                _opcao(
                    f"{truncar(cat.nome, largura_nome):<{largura_nome}}  "
                    f"│  Lixeira {cat.lixeira:<9}  │  +{fmt_int(cat.pontos)} pts/un",
                    cat,
                )
                for cat in categorias
            ]
            opcoes.append(_sep())
            opcoes.append(_opcao("Voltar ao painel", VOLTAR))

            categoria = _q_select("Qual material você reciclou?", choices=opcoes)
            if categoria in (None, VOLTAR):
                return

            UI.cabecalho_bloco(
                f"Registrar {categoria.nome}",
                "Informe a quantidade descartada e confirme o lançamento",
                breadcrumb="Painel › Registrar descarte › Quantidade",
                usuario=self.usuario,
                passo="Etapa 2 de 2 · Quantidade",
            )

            detalhes_cat = Table.grid(padding=(0, 3))
            detalhes_cat.add_row(f"[{TOKENS['muted']}]Categoria[/]", f"[bold {TOKENS['ink']}]{categoria.nome}[/]")
            detalhes_cat.add_row(f"[{TOKENS['muted']}]Lixeira[/]", UI.badge_lixeira(categoria.lixeira))
            detalhes_cat.add_row(f"[{TOKENS['muted']}]Pontuação[/]", f"[bold {TOKENS['warn']}]+{fmt_int(categoria.pontos)} pts/un[/]")
            detalhes_cat.add_row(f"[{TOKENS['muted']}]Preparo[/]", f"[{TOKENS['ink_secondary']}]{categoria.instrucao}[/]")

            console.print(
                UI.bloco(
                    detalhes_cat,
                    titulo="Material selecionado",
                    subtitulo=f"Saldo atual: {fmt_int(self.usuario.pontos)} pts",
                    cor_borda=TOKENS["brand"],
                    padding=(1, 2),
                )
            )
            console.print()

            qtd_str = _q_text(
                f"Quantidade de unidades de {categoria.nome}:",
                default="1",
                validate=lambda val: (
                    True
                    if val.strip().isdigit() and int(val.strip()) >= 1
                    else "Digite um número inteiro a partir de 1."
                ),
            )
            if qtd_str is None:
                continue

            qtd = int(qtd_str.strip())
            pontos_previstos = categoria.pontos * qtd

            if not _q_confirm(
                f"Registrar {fmt_int(qtd)}x {categoria.nome} (+{fmt_int(pontos_previstos)} pts)?",
                default=True,
            ):
                continue

            nivel_antes, _, _, _, _ = UI.calcular_progresso(self.usuario.pontos)
            try:
                with UI.carregando("Registrando descarte…"):
                    pontos = self.servico.registrar(self.usuario, categoria, qtd)
            except ValueError as exc:
                UI.alerta_erro(str(exc), "Ajuste os dados e tente novamente.")
                _q_pausar()
                continue
            except Exception as exc:
                UI.alerta_erro("Não foi possível registrar o descarte.", str(exc))
                _q_pausar()
                continue

            nivel_depois, _, _, patente_nova, _ = UI.calcular_progresso(self.usuario.pontos)

            detalhes = (
                f"+{fmt_int(pontos)} pts adicionados  "
                f"(novo saldo: {fmt_int(self.usuario.pontos)} pts)\n"
                f"Descarte na lixeira {categoria.lixeira}: {categoria.instrucao}"
            )
            if nivel_depois > nivel_antes:
                detalhes += (
                    f"\n\n[bold {TOKENS['warn']}]★ Novo nível alcançado: "
                    f"Nível {nivel_depois} ({patente_nova})[/]"
                )

            console.print()
            UI.alerta_sucesso("Descarte registrado.", detalhes)
            console.print()

            proxima = _q_select(
                "Próximo passo:",
                choices=[
                    _opcao("Registrar outro descarte", "outro"),
                    _opcao("Ver perfil do usuário", "perfil"),
                    _opcao("Voltar ao painel", "voltar"),
                ],
            )
            if proxima == "perfil":
                self._tela_perfil()
                return
            if proxima != "outro":
                return

    # ───────────────── Histórico (Blocos Inteiros) ─────────────────
    def _tela_historico(self):
        limite = 10
        while True:
            UI.cabecalho_bloco(
                "Histórico de descartes",
                f"Exibindo até os últimos {limite} registros",
                breadcrumb="Painel › Histórico",
                usuario=self.usuario,
                cor_borda=TOKENS["info"],
            )

            try:
                with UI.carregando("Carregando histórico…"):
                    linhas = self.servico.historico(self.usuario, limite=limite)
            except Exception as exc:
                UI.alerta_erro("Não foi possível carregar o histórico.", str(exc))
                _q_pausar()
                return

            if not linhas:
                UI.alerta_aviso(
                    "Nenhum descarte registrado ainda.",
                    "Registre seu primeiro material reciclável para começar a pontuar.",
                )
                console.print()
                acao_vazia = _q_select(
                    "O que deseja fazer?",
                    choices=[
                        _opcao("Registrar primeiro descarte", "registrar"),
                        _opcao("Voltar ao painel", "voltar"),
                    ],
                )
                if acao_vazia == "registrar":
                    self._tela_registrar()
                return

            total_itens = sum(r["quantidade"] for r in linhas)
            total_pts = sum(r["pontos"] for r in linhas)

            UI.cards_metricas(
                [
                    ("Registros", fmt_int(len(linhas)), "Exibidos agora", TOKENS["ink"]),
                    ("Unidades", f"{fmt_int(total_itens)} un", "No recorte atual", TOKENS["info"]),
                    ("Pontos", f"+{fmt_int(total_pts)} pts", "Acumulados no recorte", TOKENS["brand_bright"]),
                ]
            )

            tabela = Table(
                box=box.SIMPLE_HEAD,
                border_style=TOKENS["border"],
                header_style=f"bold {TOKENS['ink_secondary']}",
                expand=True,
                pad_edge=False,
            )
            tabela.add_column("Data e hora", style=TOKENS["muted"], width=18)
            tabela.add_column("Categoria", style=f"bold {TOKENS['ink']}")
            tabela.add_column("Qtd", justify="right", style=TOKENS["info"], width=8)
            tabela.add_column("Pontos", justify="right", style=f"bold {TOKENS['brand_bright']}", width=12)

            for r in linhas:
                nome_cat = r.get("categoria") or r.get("nome") or "—"
                tabela.add_row(
                    r["data"],
                    nome_cat,
                    f"{fmt_int(r['quantidade'])}x",
                    f"+{fmt_int(r['pontos'])} pts",
                )

            console.print(
                UI.bloco(
                    tabela,
                    titulo="Registros recentes",
                    subtitulo=f"Limite atual: {limite}",
                    cor_borda=TOKENS["border"],
                )
            )
            console.print()

            acoes = []
            if limite < 50 and len(linhas) >= limite:
                proximo = 25 if limite == 10 else 50
                acoes.append(_opcao(f"Carregar até {proximo} registros", proximo))
            if limite > 10:
                acoes.append(_opcao("Mostrar últimos 10 registros", 10))
            acoes.append(_opcao("Voltar ao painel", VOLTAR))

            escolha = _q_select("Opções do histórico:", choices=acoes)
            if escolha in (None, VOLTAR) or not isinstance(escolha, int):
                return
            limite = escolha

    # ───────────────── Ranking de Bairros (Blocos Inteiros) ─────────────────
    def _tela_ranking(self):
        UI.cabecalho_bloco(
            "Ranking de bairros",
            "Pontuação acumulada por comunidade na plataforma",
            breadcrumb="Painel › Ranking de bairros",
            usuario=self.usuario,
            cor_borda=TOKENS["warn"],
        )

        try:
            with UI.carregando("Carregando ranking…"):
                ranking = self.servico.ranking_bairros()
        except Exception as exc:
            UI.alerta_erro("Não foi possível carregar o ranking.", str(exc))
            _q_pausar()
            return

        if not ranking:
            UI.alerta_aviso(
                "Nenhum bairro pontuou ainda.",
                "Registre um descarte para colocar seu bairro na liderança.",
            )
            console.print()
            acao = _q_select(
                "O que deseja fazer?",
                choices=[
                    _opcao("Registrar descarte", "registrar"),
                    _opcao("Voltar ao painel", "voltar"),
                ],
            )
            if acao == "registrar":
                self._tela_registrar()
            return

        estilos_podio = [
            ("1º lugar", TOKENS["warn"]),
            ("2º lugar", TOKENS["ink_secondary"]),
            ("3º lugar", TOKENS["earth"]),
        ]
        itens_podio = [
            (
                estilos_podio[idx][0],
                truncar(r["bairro"], 20),
                f"{fmt_int(r['total'])} pts ({fmt_int(r['moradores'])} mor.)",
                estilos_podio[idx][1],
            )
            for idx, r in enumerate(ranking[:3])
        ]
        UI.cards_metricas(itens_podio)

        max_pontos = max((r["total"] for r in ranking), default=1) or 1
        bairro_usuario = self.usuario.bairro.strip().lower() if self.usuario else ""

        tabela = Table(
            box=box.SIMPLE_HEAD,
            border_style=TOKENS["border"],
            header_style=f"bold {TOKENS['ink_secondary']}",
            expand=True,
            pad_edge=False,
        )
        tabela.add_column("Pos", justify="right", width=6)
        tabela.add_column("Bairro", style=f"bold {TOKENS['ink']}")
        tabela.add_column("Moradores", justify="right", style=TOKENS["info"], width=10)
        tabela.add_column("Proporção", width=16)
        tabela.add_column("Total", justify="right", style=f"bold {TOKENS['brand_bright']}", width=12)

        for pos, r in enumerate(ranking, 1):
            if pos == 1:
                pos_txt = f"[bold {TOKENS['warn']}]1º[/]"
            elif pos == 2:
                pos_txt = f"[bold {TOKENS['ink']}]2º[/]"
            elif pos == 3:
                pos_txt = f"[bold {TOKENS['earth']}]3º[/]"
            else:
                pos_txt = f"[{TOKENS['muted']}]{pos}º[/]"

            eh_meu = r["bairro"].strip().lower() == bairro_usuario
            nome_bairro = (
                f"[bold {TOKENS['brand_bright']}]{r['bairro']} (seu bairro)[/]"
                if eh_meu
                else r["bairro"]
            )
            preenchido = max(1, int((r["total"] / max_pontos) * 12)) if r["total"] > 0 else 0
            barra = f"[{TOKENS['brand']}]{'█' * preenchido}[/][{TOKENS['border']}]{'░' * (12 - preenchido)}[/]"

            tabela.add_row(
                pos_txt,
                nome_bairro,
                fmt_int(r["moradores"]),
                barra,
                f"{fmt_int(r['total'])} pts",
            )

        console.print(
            UI.bloco(
                tabela,
                titulo="Classificação geral",
                subtitulo=f"{len(ranking)} bairro(s) participantes",
                cor_borda=TOKENS["border"],
            )
        )
        _q_pausar()

    # ───────────────── Guia de Coleta Seletiva (Blocos Inteiros) ─────────────────
    def _tela_guia(self, breadcrumb: str = "Guia das lixeiras"):
        UI.cabecalho_bloco(
            "Guia de coleta seletiva",
            "Padrão oficial de cores das lixeiras e orientações de preparo",
            breadcrumb=breadcrumb,
            usuario=self.usuario,
            cor_borda=TOKENS["brand"],
        )

        tab_lixeiras = Table(
            box=box.SIMPLE_HEAD,
            border_style=TOKENS["border"],
            header_style=f"bold {TOKENS['ink_secondary']}",
            expand=True,
            pad_edge=False,
        )
        tab_lixeiras.add_column("Lixeira", width=16)
        tab_lixeiras.add_column("Materiais aceitos", style=TOKENS["ink_secondary"])

        for cor, tipo, _ in LIXEIRAS:
            tab_lixeiras.add_row(UI.badge_lixeira(cor), tipo)

        bloco_lixeiras = UI.bloco(
            tab_lixeiras,
            titulo="Cores oficiais das lixeiras",
            subtitulo=f"{len(LIXEIRAS)} tipos",
            cor_borda=TOKENS["border"],
        )

        try:
            categorias = self.servico.listar_categorias()
        except Exception:
            categorias = []

        if categorias:
            bloco_cats = UI.bloco(
                UI.tabela_categorias(categorias),
                titulo="Pontuação e preparo por categoria",
                subtitulo=f"{len(categorias)} categorias ativas",
                cor_borda=TOKENS["border"],
            )
            UI.grade_blocos([(bloco_lixeiras, 2), (bloco_cats, 3)], largura_minima=132)
        else:
            console.print(bloco_lixeiras)

        _q_pausar()

    # ───────────────── Administração de Categorias (Blocos Inteiros) ─────────────────
    def _menu_admin(self):
        while True:
            UI.cabecalho_bloco(
                "Gerenciar categorias",
                "Adicione ou remova categorias disponíveis para reciclagem",
                breadcrumb="Painel › Administração",
                usuario=self.usuario,
                cor_borda=TOKENS["warn"],
            )

            try:
                with UI.carregando("Carregando categorias…"):
                    categorias = self.servico.listar_categorias()
            except Exception as exc:
                UI.alerta_erro("Não foi possível carregar as categorias.", str(exc))
                _q_pausar()
                return

            if categorias:
                console.print(
                    UI.bloco(
                        UI.tabela_categorias(categorias),
                        titulo="Catálogo atual",
                        subtitulo=f"{len(categorias)} categoria(s)",
                        cor_borda=TOKENS["border"],
                    )
                )
            else:
                UI.alerta_aviso(
                    "Nenhuma categoria cadastrada.",
                    "Adicione a primeira categoria para liberar registros de descarte.",
                )
            console.print()

            opcoes: list = [_opcao("Adicionar categoria", "add")]
            if categorias:
                opcoes.append(_opcao("Excluir categoria", "del"))
            opcoes.append(_sep())
            opcoes.append(_opcao("Voltar ao painel", "voltar"))

            escolha = _q_select("Ação administrativa:", choices=opcoes)

            if escolha == "add":
                self._tela_adicionar_categoria()
            elif escolha == "del" and categorias:
                self._tela_excluir_categoria(categorias)
            else:
                return

    def _tela_adicionar_categoria(self):
        dados = {"nome": "", "lixeira": "", "pontos": "10", "instrucao": ""}
        erro_atual = ""

        while True:
            UI.cabecalho_bloco(
                "Adicionar categoria",
                "Defina nome, cor da lixeira, pontuação e preparo",
                breadcrumb="Painel › Administração › Adicionar",
                usuario=self.usuario,
                passo="Etapa 1 de 2 · Definição",
                cor_borda=TOKENS["warn"],
            )

            if erro_atual:
                UI.alerta_erro(
                    erro_atual,
                    "Os valores preenchidos foram mantidos abaixo para ajuste.",
                )
            else:
                console.print(
                    UI.bloco(
                        f"[{TOKENS['ink_secondary']}]Preencha os parâmetros da nova categoria.[/] "
                        f"[{TOKENS['muted']}]Pressione Ctrl+C a qualquer momento para cancelar.[/]",
                        titulo="Nova categoria",
                        cor_borda=TOKENS["border"],
                    )
                )
            console.print()

            nome = _q_text(
                "Nome da categoria (ex: Óleo de cozinha, Tecidos):",
                default=dados["nome"],
                validate=lambda val: True if val.strip() else "Informe o nome da categoria.",
            )
            if nome is None:
                if self._confirmar_descarte_rascunho({"nome": dados["nome"], "instrucao": dados["instrucao"]}):
                    return
                continue
            dados["nome"] = nome.strip()

            lixeira = _q_select(
                "Cor da lixeira:",
                choices=[_opcao(f"{cor:<10} │ {desc}", cor) for cor, desc, _ in LIXEIRAS],
            )
            if lixeira is None:
                if self._confirmar_descarte_rascunho({"nome": dados["nome"], "instrucao": dados["instrucao"]}):
                    return
                continue
            dados["lixeira"] = lixeira

            pontos_str = _q_text(
                "Pontos por unidade:",
                default=dados["pontos"],
                validate=lambda val: (
                    True
                    if val.strip().isdigit() and int(val.strip()) >= 1
                    else "Digite um número inteiro a partir de 1."
                ),
            )
            if pontos_str is None:
                if self._confirmar_descarte_rascunho({"nome": dados["nome"], "instrucao": dados["instrucao"]}):
                    return
                continue
            dados["pontos"] = pontos_str.strip()
            pontos = int(dados["pontos"])

            instrucao = _q_text(
                "Orientação de preparo/descarte:",
                default=dados["instrucao"],
                validate=lambda val: True if val.strip() else "Informe uma orientação de preparo.",
            )
            if instrucao is None:
                if self._confirmar_descarte_rascunho({"nome": dados["nome"], "instrucao": dados["instrucao"]}):
                    return
                continue
            dados["instrucao"] = instrucao.strip()

            UI.cabecalho_bloco(
                "Adicionar categoria",
                "Revise os detalhes antes de publicar no catálogo",
                breadcrumb="Painel › Administração › Adicionar",
                usuario=self.usuario,
                passo="Etapa 2 de 2 · Confirmação",
                cor_borda=TOKENS["warn"],
            )

            preview = Table.grid(padding=(0, 3))
            preview.add_row(f"[{TOKENS['muted']}]Nome[/]", f"[bold {TOKENS['ink']}]{dados['nome']}[/]")
            preview.add_row(f"[{TOKENS['muted']}]Lixeira[/]", UI.badge_lixeira(dados["lixeira"]))
            preview.add_row(f"[{TOKENS['muted']}]Pontuação[/]", f"[bold {TOKENS['warn']}]+{fmt_int(pontos)} pts/un[/]")
            preview.add_row(f"[{TOKENS['muted']}]Preparo[/]", f"[{TOKENS['ink_secondary']}]{dados['instrucao']}[/]")

            console.print(
                UI.bloco(preview, titulo="Pré-visualização da categoria", cor_borda=TOKENS["warn"], padding=(1, 2))
            )
            console.print()

            acao = _q_select(
                "Confirmar nova categoria?",
                choices=[
                    _opcao("Adicionar categoria", "salvar"),
                    _opcao("Editar campos", "editar"),
                    _opcao("Cancelar", "cancelar"),
                ],
            )
            if acao == "editar":
                erro_atual = ""
                continue
            if acao in ("cancelar", None):
                return

            try:
                with UI.carregando("Salvando categoria…"):
                    nova = self.servico.adicionar_categoria(
                        self.usuario,
                        dados["nome"],
                        dados["lixeira"],
                        pontos,
                        dados["instrucao"],
                    )
                UI.alerta_sucesso(f"Categoria '{nova.nome}' adicionada.")
                _q_pausar()
                return
            except (ValueError, PermissionError) as exc:
                erro_atual = str(exc)

    def _tela_excluir_categoria(self, categorias: list[Categoria]):
        UI.cabecalho_bloco(
            "Excluir categoria",
            "Apenas categorias sem descartes registrados podem ser removidas",
            breadcrumb="Painel › Administração › Excluir",
            usuario=self.usuario,
            cor_borda=TOKENS["danger"],
        )

        console.print(
            UI.bloco(
                f"[{TOKENS['ink_secondary']}]Selecione abaixo a categoria que deseja remover do catálogo.[/] "
                f"[{TOKENS['muted']}]Categorias vinculadas a descartes existentes são protegidas.[/]",
                titulo="Remoção de categoria",
                cor_borda=TOKENS["border"],
            )
        )
        console.print()

        largura_nome = min(max(len(c.nome) for c in categorias), 24)
        opcoes = [
            _opcao(
                f"{truncar(cat.nome, largura_nome):<{largura_nome}}  "
                f"│  Lixeira {cat.lixeira:<9}  │  +{fmt_int(cat.pontos)} pts/un",
                cat,
            )
            for cat in categorias
        ]
        opcoes.append(_sep())
        opcoes.append(_opcao("Cancelar", VOLTAR))

        cat = _q_select("Qual categoria deseja excluir?", choices=opcoes)
        if cat in (None, VOLTAR):
            return

        console.print()
        UI.alerta_aviso(
            f"Ação irreversível: excluir '{cat.nome}'.",
            "A categoria deixará de aparecer para todos os moradores.",
        )
        console.print()

        if not _q_confirm(f"Excluir '{cat.nome}' permanentemente?", default=False):
            return

        try:
            with UI.carregando("Excluindo categoria…"):
                self.servico.excluir_categoria(self.usuario, cat.id)
            UI.alerta_sucesso(f"Categoria '{cat.nome}' excluída.")
        except (ValueError, PermissionError) as exc:
            UI.alerta_erro(str(exc), "Categorias com histórico de descartes não podem ser removidas.")
        _q_pausar()
