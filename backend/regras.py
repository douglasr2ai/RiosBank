"""Regras do jogo que o servidor calcula e valida, sem confiar no que o celular envia."""
import json
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.orm import Session

from models import Jogador, Leilao, PossePropriedade, Sala, Transacao

PRAZO_VOTACAO = 10  # segundos
PRAZO_LEILAO = 60
TOLERANCIA = 1  # folga para diferença de relógio entre o timer do celular e o servidor

HOTEL = 5  # nível de construção: 0 a 4 casas, 5 = hotel

TIPOS_QUE_EXIGEM_SALDO = {"compra_propriedade", "compra_casa", "recuperar_hipoteca"}
TIPOS_DO_DONO = {"hipoteca", "recuperar_hipoteca", "compra_casa", "venda_casa", "venda_banco", "aluguel"}


# ── Tempo ─────────────────────────────────────────────────────────────────

def em_utc(dt: datetime) -> datetime:
    """O SQLite devolve datas sem fuso; todas são gravadas em UTC."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def passou(desde: datetime, segundos: int) -> bool:
    return (datetime.now(timezone.utc) - em_utc(desde)).total_seconds() >= segundos - TOLERANCIA


# ── Construções ───────────────────────────────────────────────────────────

def nivel(posse: PossePropriedade) -> int:
    return HOTEL if posse.tem_hotel else posse.num_casas


def erro_nivel(novo: int) -> Optional[str]:
    """O único limite é o do imóvel (4 casas e depois hotel); o banco tem peças sem fim."""
    return None if 0 <= novo <= HOTEL else "Quantidade de casas inválida"


def aplicar_nivel(posse: PossePropriedade, novo: int):
    posse.tem_hotel = novo == HOTEL
    posse.num_casas = 0 if posse.tem_hotel else novo


def _custo_degrau(prop, n: int) -> int:
    """Custo de ir do nível n-1 para n."""
    if n == HOTEL:
        return prop.custo_hotel or prop.custo_casa or 0
    return prop.custo_casa or 0


def valor_construcao(posse: PossePropriedade, quantidade: int, venda: bool) -> int:
    """Quanto custa subir (ou quanto rende descer) `quantidade` níveis."""
    atual = nivel(posse)
    if venda:
        return sum(_custo_degrau(posse.propriedade, n) // 2 for n in range(atual - quantidade + 1, atual + 1))
    return sum(_custo_degrau(posse.propriedade, n) for n in range(atual + 1, atual + quantidade + 1))


# ── Aluguel e hipoteca ────────────────────────────────────────────────────

def valor_aluguel(posse: PossePropriedade, soma_dados: Optional[int]) -> int:
    prop = posse.propriedade
    if prop.tipo == "acao":
        return (soma_dados or 0) * (prop.multiplicador_dado or 0)
    return [
        prop.aluguel_sem_casa, prop.aluguel_1_casa, prop.aluguel_2_casas,
        prop.aluguel_3_casas, prop.aluguel_4_casas, prop.aluguel_hotel,
    ][nivel(posse)] or 0


def valor_resgate(prop) -> int:
    return round(prop.valor_hipoteca * 1.2)


# ── Validação de transações ───────────────────────────────────────────────

def buscar_posse(db: Session, sala_id: str, propriedade_id: int) -> Optional[PossePropriedade]:
    return db.query(PossePropriedade).filter_by(sala_id=sala_id, propriedade_id=propriedade_id).first()


def _em_leilao(db: Session, sala_id: str, propriedade_id: int) -> bool:
    return db.query(Leilao).filter_by(
        sala_id=sala_id, propriedade_id=propriedade_id, status="ativo"
    ).first() is not None


def validar(t: Transacao, db: Session) -> Optional[str]:
    """Motivo pelo qual a transação não pode acontecer agora, ou None se pode.

    Roda ao criar e de novo ao aprovar, porque saldo e donos mudam durante a votação.
    """
    if t.valor < 0 or (t.valor == 0 and t.tipo != "negociacao"):
        return "O valor precisa ser maior que zero"

    pessoas = {}
    for jogador_id in (t.origem_id, t.destino_id):
        if jogador_id is None:
            continue
        j = db.query(Jogador).filter_by(id=jogador_id, sala_id=t.sala_id).first()
        if not j or j.status != "ativo":
            return "Jogador inválido ou fora da partida"
        pessoas[jogador_id] = j
    if t.origem_id and t.origem_id == t.destino_id:
        return "Escolha outro jogador"
    if not pessoas or (t.tipo in ("transferencia", "aluguel", "negociacao") and len(pessoas) < 2):
        return "Escolha um jogador"

    if t.tipo in TIPOS_QUE_EXIGEM_SALDO and pessoas[t.origem_id].saldo < t.valor:
        return f"{pessoas[t.origem_id].nome} não tem saldo suficiente"

    if t.tipo == "negociacao":
        return _validar_negociacao(t, pessoas, db)

    if t.tipo != "compra_propriedade" and t.tipo not in TIPOS_DO_DONO:
        return None

    posse = buscar_posse(db, t.sala_id, t.propriedade_id) if t.propriedade_id else None
    if not posse:
        return "Escolha um imóvel desta partida"

    if t.tipo == "compra_propriedade":
        if posse.jogador_id is not None:
            return "Este imóvel já tem dono"
    else:
        # O dono paga nas compras; no aluguel, na hipoteca e nas vendas ele recebe.
        dono_id = t.origem_id if t.tipo in TIPOS_QUE_EXIGEM_SALDO else t.destino_id
        if posse.jogador_id != dono_id:
            return "Este imóvel não é seu"
        if t.tipo == "recuperar_hipoteca":
            if not posse.hipotecada:
                return "Este imóvel não está hipotecado"
        elif posse.hipotecada:
            return "Este imóvel está hipotecado"

    if t.tipo != "aluguel" and _em_leilao(db, t.sala_id, t.propriedade_id):
        return "Este imóvel está em leilão"

    if t.tipo == "venda_banco" and nivel(posse) > 0:
        return "Venda as casas e o hotel antes de vender o imóvel ao banco"

    if t.tipo in ("compra_casa", "venda_casa"):
        if posse.propriedade.tipo != "rua":
            return "Este imóvel não aceita casas"
        passo = t.quantidade if t.tipo == "compra_casa" else -t.quantidade
        erro = erro_nivel(nivel(posse) + passo)
        if not erro and t.valor != valor_construcao(posse, t.quantidade, venda=t.tipo == "venda_casa"):
            erro = "As casas deste imóvel mudaram durante a votação; peça de novo"
        return erro

    return None


def _validar_negociacao(t: Transacao, pessoas: dict, db: Session) -> Optional[str]:
    dados = json.loads(t.descricao or "{}")
    lados = (
        (t.origem_id, dados.get("dinheiro_enviado", 0), dados.get("propriedades_enviadas") or []),
        (t.destino_id, dados.get("dinheiro_recebido", 0), dados.get("propriedades_recebidas") or []),
    )
    if not any(dinheiro or imoveis for _, dinheiro, imoveis in lados):
        return "A negociação está vazia"
    for jogador_id, dinheiro, imoveis in lados:
        nome = pessoas[jogador_id].nome
        if dinheiro < 0:
            return "O valor não pode ser negativo"
        if pessoas[jogador_id].saldo < dinheiro:
            return f"{nome} não tem saldo suficiente"
        for propriedade_id in imoveis:
            posse = buscar_posse(db, t.sala_id, propriedade_id)
            if not posse or posse.jogador_id != jogador_id:
                return f"Um dos imóveis não pertence a {nome}"
            if posse.hipotecada:
                return f"{posse.propriedade.nome} está hipotecado"
            if _em_leilao(db, t.sala_id, propriedade_id):
                return f"{posse.propriedade.nome} está em leilão"
    return None


# ── Vagas e ajustes do host ───────────────────────────────────────────────

MAX_JOGADORES = 8
NOMES_STATUS = {"ativo": "na partida", "falido": "falido", "expulso": "fora da partida"}


def reais(centavos: int) -> str:
    texto = f"{centavos / 100:,.2f}".translate(str.maketrans(",.", ".,"))
    return "R$ " + texto.removesuffix(",00")


def erro_vaga(sala: Sala, nome: str, jogador: Optional[Jogador] = None) -> Optional[str]:
    """Por que alguém com este nome não pode entrar na sala (ou voltar, se `jogador` já existe)."""
    outros = [j for j in sala.jogadores if j.status != "expulso" and j is not jogador]
    if len(outros) >= MAX_JOGADORES:
        return f"Sala cheia (máximo {MAX_JOGADORES} jogadores)"
    if any(j.nome.strip().casefold() == nome.strip().casefold() for j in outros):
        if jogador:
            return f"Já existe outro jogador chamado {nome} na partida. Expulse-o antes de trazer este de volta"
        return (
            f"Já existe um jogador chamado {nome} nesta sala. Se é você, volte pelo mesmo navegador "
            "em que entrou ou peça ao host um link de acesso; se não, escolha outro apelido."
        )
    return None


def reativar(jogador: Jogador, sala: Sala) -> Optional[str]:
    """Traz de volta quem faliu ou saiu, com o saldo e os imóveis que tinha."""
    if jogador.status == "ativo":
        return f"{jogador.nome} já está na partida"
    erro = erro_vaga(sala, jogador.nome, jogador)
    if erro:
        return erro
    jogador.status = "ativo"
    jogador.avisos_cobranca = 0
    jogador.divida_aviso = 0
    return None


def ajustar_saldo(jogador: Jogador, valor: int) -> Optional[str]:
    if valor == 0:
        return "Informe um valor"
    if jogador.saldo + valor < 0:
        return f"{jogador.nome} só tem {reais(jogador.saldo)}; o saldo não pode ficar negativo"
    jogador.saldo += valor
    return None


def descrever_posse(posse: PossePropriedade) -> str:
    partes = [posse.jogador.nome if posse.jogador else "Banco"]
    n = nivel(posse)
    if n:
        partes.append("hotel" if n == HOTEL else f"{n} casa{'s' if n > 1 else ''}")
    if posse.hipotecada:
        partes.append("hipotecado")
    return ", ".join(partes)


def ajustar_posse(
    posse: PossePropriedade, sala: Sala, dono_id: Optional[str], novo_nivel: int, hipotecada: bool, db: Session
) -> Optional[str]:
    """Põe o imóvel no estado pedido. Devolve o motivo se não der; nesse caso nada é alterado."""
    if _em_leilao(db, sala.id, posse.propriedade_id):
        return "Este imóvel está em leilão"
    if dono_id is None:
        novo_nivel, hipotecada = 0, False
    elif dono_id != posse.jogador_id:
        dono = db.query(Jogador).filter_by(id=dono_id, sala_id=sala.id).first()
        if not dono or dono.status != "ativo":
            return "O novo dono precisa estar na partida"
    if novo_nivel and posse.propriedade.tipo != "rua":
        return "Este imóvel não aceita casas"
    if (dono_id, novo_nivel, hipotecada) == (posse.jogador_id, nivel(posse), posse.hipotecada):
        return "Nada mudou neste imóvel"
    erro = erro_nivel(novo_nivel)
    if erro:
        return erro
    aplicar_nivel(posse, novo_nivel)
    posse.jogador_id = dono_id
    posse.hipotecada = hipotecada
    return None


# ── Estorno ───────────────────────────────────────────────────────────────

def _quantidade(t: Transacao, posse: PossePropriedade) -> int:
    """Transações antigas não guardavam a quantidade; nelas, deduz pelo valor."""
    if t.quantidade:
        return t.quantidade
    custo = posse.propriedade.custo_casa or 0
    unidade = custo if t.tipo == "compra_casa" else custo // 2
    return max(1, round(t.valor / unidade)) if unidade else 1


def desfazer(t: Transacao, db: Session) -> Optional[str]:
    """Reverte dinheiro e imóveis de uma transação aprovada.

    Devolve o motivo se não der para reverter; nesse caso nada é alterado.
    """
    origem = db.query(Jogador).filter_by(id=t.origem_id).first() if t.origem_id else None
    destino = db.query(Jogador).filter_by(id=t.destino_id).first() if t.destino_id else None
    volta_origem, volta_destino = t.valor, 0  # quanto cada um recebe de volta
    mudancas = []  # funções que alteram imóveis, só executadas se tudo for válido
    mudou = "O imóvel mudou depois desta transação; não dá para estornar"

    def trocar_dono(posse, novo_dono):
        mudancas.append(lambda: setattr(posse, "jogador_id", novo_dono))

    if t.tipo == "negociacao":
        dados = json.loads(t.descricao or "{}")
        volta_origem = dados.get("dinheiro_enviado", 0)
        volta_destino = dados.get("dinheiro_recebido", 0)
        for ids, atual, anterior in (
            (dados.get("propriedades_enviadas"), t.destino_id, t.origem_id),
            (dados.get("propriedades_recebidas"), t.origem_id, t.destino_id),
        ):
            for propriedade_id in ids or []:
                posse = buscar_posse(db, t.sala_id, propriedade_id)
                if not posse or posse.jogador_id != atual or _em_leilao(db, t.sala_id, propriedade_id):
                    return mudou
                trocar_dono(posse, anterior)

    elif t.propriedade_id and t.tipo != "aluguel":
        posse = buscar_posse(db, t.sala_id, t.propriedade_id)
        dono_esperado = {
            "compra_propriedade": t.origem_id, "leilao": t.origem_id,
            "compra_casa": t.origem_id, "recuperar_hipoteca": t.origem_id,
            "venda_casa": t.destino_id, "hipoteca": t.destino_id,
        }.get(t.tipo)
        if not posse or posse.jogador_id != dono_esperado or _em_leilao(db, t.sala_id, t.propriedade_id):
            return mudou

        if t.tipo == "compra_propriedade":
            if nivel(posse) > 0 or posse.hipotecada:
                return mudou
            trocar_dono(posse, None)
        elif t.tipo == "leilao":
            trocar_dono(posse, t.destino_id)  # sem vendedor, volta ao banco
        elif t.tipo == "venda_banco":
            trocar_dono(posse, t.destino_id)
        elif t.tipo in ("hipoteca", "recuperar_hipoteca"):
            depois = t.tipo == "hipoteca"
            if posse.hipotecada != depois:
                return mudou
            mudancas.append(lambda: setattr(posse, "hipotecada", not depois))
        elif t.tipo in ("compra_casa", "venda_casa"):
            passo = _quantidade(t, posse) * (-1 if t.tipo == "compra_casa" else 1)
            novo = nivel(posse) + passo
            erro = erro_nivel(novo)
            if erro:
                return erro
            mudancas.append(lambda: aplicar_nivel(posse, novo))

    for jogador, devolve, recebe in ((destino, volta_origem, volta_destino), (origem, volta_destino, volta_origem)):
        if jogador and jogador.saldo + recebe < devolve:
            return f"{jogador.nome} não tem saldo para devolver"

    if origem:
        origem.saldo += volta_origem - volta_destino
        if origem.status == "falido" and origem.saldo > 0:
            origem.status = "ativo"
    if destino:
        destino.saldo += volta_destino - volta_origem
    for mudar in mudancas:
        mudar()
    return None
