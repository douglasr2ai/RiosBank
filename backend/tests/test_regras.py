"""Um grupo de testes por bug encontrado na análise de 25/12/2026."""
import sqlite3
import time

import pytest

from database import engine

import main

INICIAL = 2_500_000


# ── 1. Negociação sem resposta ────────────────────────────────────────────

def test_negociacao_sem_resposta_e_recusada(partida):
    p = partida()
    p.dar(p.rua, 1)
    t = p.negociar(0, 1, envia=100, recebe=1_000_000, recebe_props=[p.rua]).json()["id"]
    assert p.resolver(0, t) == "pendente"  # não dá para encerrar antes do prazo
    p.passar_tempo(10)
    assert p.resolver(0, t) == "reprovada"
    assert p.dono(p.rua) == p.id(1) and p.saldo(0) == p.saldo(1) == INICIAL


def test_negociacao_aceita_da_prazo_novo_para_os_demais(partida):
    p = partida()
    p.dar(p.rua, 1)
    t = p.negociar(0, 1, envia=100_000, recebe_props=[p.rua]).json()["id"]
    p.passar_tempo(9)
    assert p.votar(1, t).json()["status"] == "pendente"
    assert p.resolver(0, t) == "pendente"
    p.passar_tempo(10)
    assert p.resolver(0, t) == "aprovada"
    assert p.dono(p.rua) == p.id(0)
    assert (p.saldo(0), p.saldo(1)) == (INICIAL - 100_000, INICIAL + 100_000)


def propor(p):
    """P0 oferece 100.000 pelo imóvel de P1."""
    p.dar(p.rua, 1)
    return p.negociar(0, 1, envia=100_000, recebe_props=[p.rua]).json()["id"]


def conferir_troca(p, feita):
    assert p.dono(p.rua) == p.id(0 if feita else 1)
    delta = 100_000 if feita else 0
    assert (p.saldo(0), p.saldo(1)) == (INICIAL - delta, INICIAL + delta)


def recusa_avisada(p, conexao, t):
    """Lê os eventos até a recusa e devolve o motivo mostrado aos jogadores."""
    while True:
        msg = conexao.receive_json()
        if msg["tipo"] == "transacao_aprovada":
            pytest.fail("a transação foi aprovada")
        if msg["tipo"] == "transacao_reprovada":
            assert msg["dados"]["transacao_id"] == t
            assert (msg["dados"]["origem_id"], msg["dados"]["destino_id"]) == (p.id(0), p.id(1))
            return msg["dados"]["motivo"]


@pytest.mark.parametrize("votos, final", [
    # um voto por jogador além dos dois envolvidos: r = reprova, a = aprova
    ("raaa", "aprovada"), ("aaar", "aprovada"), ("rraa", "aprovada"), ("rrr", "reprovada"), ("arrr", "reprovada"),
    ("a", "aprovada"), ("r", "reprovada"),
    ("ra", "aprovada"), ("rr", "reprovada"),
])
def test_negociacao_aceita_so_cai_pela_maioria_dos_demais(partida, votos, final):
    p = partida(6 if len(votos) > 2 else 2 + len(votos))
    t = propor(p)
    status = p.votar(1, t).json()["status"]
    for i, voto in enumerate(votos, start=2):
        assert status == "pendente"
        status = p.votar(i, t, {"r": "reprovado", "a": "aprovado"}[voto]).json()["status"]
    assert status == final
    conferir_troca(p, final == "aprovada")


@pytest.mark.parametrize("jogadores, reprovam", [(6, 2), (4, 1)])
def test_negociacao_aceita_com_poucas_reprovacoes_passa_no_fim_do_prazo(partida, jogadores, reprovam):
    p = partida(jogadores)
    t = propor(p)
    p.votar(1, t)
    for i in range(2, 2 + reprovam):
        assert p.votar(i, t, "reprovado").json()["status"] == "pendente"
    p.passar_tempo(10)
    assert p.resolver(0, t) == "aprovada"
    conferir_troca(p, True)


def test_recusa_do_destinatario_encerra_e_diz_quem_foi(partida):
    p = partida(6)
    with ws(p, 0) as tela:
        t = propor(p)
        assert p.votar(2, t).status_code == 400  # os demais só votam depois do aceite
        assert p.votar(1, t, "reprovado").json()["status"] == "reprovada"
        assert recusa_avisada(p, tela, t) == "P1 recusou a negociação"
    conferir_troca(p, False)


def test_silencio_do_destinatario_diz_que_nao_respondeu(partida):
    p = partida(6)
    with ws(p, 0) as tela:
        t = propor(p)
        p.passar_tempo(10)
        assert p.resolver(3, t) == "reprovada"
        assert recusa_avisada(p, tela, t) == "P1 não respondeu a tempo"
    conferir_troca(p, False)


def test_reprovacao_pela_maioria_diz_os_nomes(partida):
    p = partida(6)
    with ws(p, 0) as tela:
        t = propor(p)
        p.votar(1, t)
        p.votar(4, t)
        for i in (5, 2, 3):
            p.votar(i, t, "reprovado")
        assert recusa_avisada(p, tela, t) == "Negociação reprovada pela maioria: P2, P3, P5"
        t = p.pedir(0, "transferencia", valor=500, destino_id=p.id(1)).json()["id"]
        for i in (2, 3, 4):
            p.votar(i, t, "reprovado")
        assert recusa_avisada(p, tela, t) == "Transação reprovada pela maioria: P2, P3, P4"
    conferir_troca(p, False)


def test_negociacao_sem_saldo_na_hora_de_aplicar_diz_o_motivo(partida):
    p = partida(3)
    with ws(p, 0) as tela:
        t = propor(p)
        p.votar(1, t)
        p.set_saldo(0, 10)
        assert p.votar(2, t).json()["status"] == "reprovada"
        assert recusa_avisada(p, tela, t) == "Negociação cancelada: P0 não tem saldo suficiente"
    assert p.dono(p.rua) == p.id(1) and (p.saldo(0), p.saldo(1)) == (10, INICIAL)


def test_silencio_ainda_aprova_as_demais_transacoes(partida):
    p = partida()
    assert p.fazer(0, "transferencia", valor=500, destino_id=p.id(1))[1] == "aprovada"
    assert p.saldo(1) == INICIAL + 500


# ── 2. Casas e hotel ──────────────────────────────────────────────────────

@pytest.mark.parametrize("vender, casas", [(1, 4), (3, 2), (5, 0)])
def test_vender_hotel_paga_so_o_que_foi_vendido(partida, vender, casas):
    p = partida()
    p.dar(p.rua, 0, tem_hotel=True)
    p.fazer(0, "venda_casa", quantidade=vender, valor=99_999_999, propriedade_id=p.rua["id"])
    posse = p.posse(p.rua)
    assert (posse["num_casas"], posse["tem_hotel"]) == (casas, False)
    assert p.saldo(0) == INICIAL + vender * p.rua["custo_casa"] // 2


def test_comprar_casas_e_hotel(partida):
    p = partida()
    p.dar(p.rua, 0)
    t, _ = p.fazer(0, "compra_casa", quantidade=5, valor=1, propriedade_id=p.rua["id"])
    assert p.posse(p.rua)["tem_hotel"] and p.saldo(0) == INICIAL - 5 * p.rua["custo_casa"]
    p.recusado(0, "compra_casa", propriedade_id=p.rua["id"])
    assert p.estornar(t).status_code == 200
    assert p.saldo(0) == INICIAL and p.posse(p.rua)["num_casas"] == 0 and not p.posse(p.rua)["tem_hotel"]


@pytest.mark.parametrize("contador", [0, -7, 132])
def test_banco_nao_limita_construcoes(partida, contador):
    """Partidas antigas guardam um contador de peças; nenhum valor dele pode atrapalhar."""
    p = partida()
    p.set_estoque(casas_disponiveis=contador, hoteis_disponiveis=contador)
    p.dar(p.rua, 0)

    def construir(tipo, quantidade):
        t, status = p.fazer(0, tipo, quantidade=quantidade, propriedade_id=p.rua["id"])
        assert status == "aprovada"
        return t

    def casas_e_hotel():
        posse = p.posse(p.rua)
        return posse["num_casas"], posse["tem_hotel"]

    construir("compra_casa", 4)
    assert casas_e_hotel() == (4, False)
    hotel = construir("compra_casa", 1)
    assert casas_e_hotel() == (0, True)
    assert p.estornar(hotel).status_code == 200 and casas_e_hotel() == (4, False)
    construir("compra_casa", 1)
    venda = construir("venda_casa", 1)  # vender o hotel deixa 4 casas
    assert casas_e_hotel() == (4, False)
    assert p.estornar(venda).status_code == 200 and casas_e_hotel() == (0, True)
    p.recusado(0, "compra_casa", propriedade_id=p.rua["id"])  # o limite por imóvel continua


# ── 3. Leilão ─────────────────────────────────────────────────────────────

def leiloar(p, dono, comprador, prop):
    leilao = p.c.post("/leiloes", json={"sala_id": p.sala_id, **p.token(dono), "propriedade_id": prop["id"]}).json()
    lance = p.c.post(f"/leiloes/{leilao['id']}/lance", json={**p.token(comprador), "incremento": 100_000}).json()["lance_atual"]
    return leilao["id"], lance


def encerrar(p, i, leilao):
    return p.c.post(f"/leiloes/{leilao}/encerrar", params=p.token(i)).json()


def test_leilao_paga_o_dono_e_pode_ser_estornado(partida):
    p = partida()
    p.dar(p.rua, 0)
    leilao, lance = leiloar(p, 0, 1, p.rua)
    assert encerrar(p, 1, leilao)["status"] == "ativo"  # ninguém encerra antes da hora
    p.recusado(0, "venda_banco", propriedade_id=p.rua["id"])
    p.passar_tempo(60)
    assert encerrar(p, 1, leilao)["vencedor_id"] == p.id(1)
    assert (p.saldo(0), p.saldo(1), p.dono(p.rua)) == (INICIAL + lance, INICIAL - lance, p.id(1))

    t = next(x for x in p.c.get(f"/transacoes/sala/{p.sala_id}").json() if x["tipo"] == "leilao")
    assert p.estornar(t["id"]).status_code == 200
    assert (p.saldo(0), p.saldo(1), p.dono(p.rua)) == (INICIAL, INICIAL, p.id(0))


def test_leilao_cancelado_se_vencedor_gastou_o_dinheiro(partida):
    p = partida()
    p.dar(p.rua, 0)
    leilao, _ = leiloar(p, 0, 1, p.rua)
    p.set_saldo(1, 100)
    p.passar_tempo(60)
    r = encerrar(p, 0, leilao)
    assert r["vencedor_id"] is None and r["motivo"]
    assert p.dono(p.rua) == p.id(0) and p.saldo(1) == 100


def test_so_o_dono_leiloa(partida):
    p = partida()
    p.dar(p.rua, 0)
    r = p.c.post("/leiloes", json={"sala_id": p.sala_id, **p.token(1), "propriedade_id": p.rua["id"]})
    assert r.status_code == 403


# ── 4. Compra sem saldo ───────────────────────────────────────────────────

def test_comprar_sem_saldo_e_bloqueado(partida):
    p = partida()
    p.set_saldo(0, 1000)
    assert "saldo" in p.recusado(0, "compra_propriedade", propriedade_id=p.rua["id"])
    assert p.jogador(0)["status"] == "ativo" and p.saldo(0) == 1000 and p.dono(p.rua) is None


def test_saldo_gasto_durante_a_votacao_cancela_a_compra(partida):
    p = partida()
    t = p.pedir(0, "compra_propriedade", propriedade_id=p.rua["id"]).json()["id"]
    p.set_saldo(0, 1000)
    p.passar_tempo(10)
    assert p.resolver(0, t) == "reprovada"
    assert p.jogador(0)["status"] == "ativo" and p.dono(p.rua) is None


def test_dois_compram_o_mesmo_imovel_so_o_primeiro_leva(partida):
    p = partida()
    a = p.pedir(0, "compra_propriedade", propriedade_id=p.rua["id"]).json()["id"]
    b = p.pedir(1, "compra_propriedade", propriedade_id=p.rua["id"]).json()["id"]
    p.passar_tempo(10)
    assert (p.resolver(0, a), p.resolver(0, b)) == ("aprovada", "reprovada")
    assert p.dono(p.rua) == p.id(0) and p.saldo(1) == INICIAL


# ── 5. Valores inválidos ──────────────────────────────────────────────────

@pytest.mark.parametrize("valor", [-1_000_000, 0])
def test_valor_negativo_ou_zero_e_recusado(partida, valor):
    p = partida(2)
    p.recusado(0, "transferencia", valor=valor, destino_id=p.id(1))
    p.recusado(0, "pagamento_banco", valor=valor, destino_id=p.id(1))
    assert p.negociar(0, 1, envia=-5, recebe=5).status_code == 422
    assert p.saldo(0) == p.saldo(1) == INICIAL


def test_tipos_internos_nao_podem_ser_pedidos(partida):
    p = partida(2)
    for tipo in ("leilao", "estorno", "falencia", "troca"):
        p.recusado(0, tipo, valor=100, destino_id=p.id(1))


# ── 6. Estorno de negociação ──────────────────────────────────────────────

def test_estorno_de_negociacao_devolve_tudo(partida):
    p = partida(2)
    p.dar(p.rua, 0)
    p.dar(p.rua2, 1)
    t = p.negociar(0, 1, envia=300, recebe=1000, envia_props=[p.rua], recebe_props=[p.rua2]).json()["id"]
    assert p.votar(1, t).json()["status"] == "aprovada"
    assert (p.saldo(0), p.dono(p.rua), p.dono(p.rua2)) == (INICIAL + 700, p.id(1), p.id(0))
    assert p.estornar(t).status_code == 200
    assert p.saldo(0) == p.saldo(1) == INICIAL
    assert (p.dono(p.rua), p.dono(p.rua2)) == (p.id(0), p.id(1))


def test_estorno_impossivel_nao_altera_nada(partida):
    p = partida(3)
    p.dar(p.rua, 0)
    t = p.negociar(0, 1, recebe=1000, envia_props=[p.rua]).json()["id"]
    p.votar(1, t)
    p.votar(2, t)
    p.dar(p.rua, 2)  # o imóvel seguiu adiante
    assert p.estornar(t).status_code == 400
    assert p.saldo(0) == INICIAL + 1000 and p.dono(p.rua) == p.id(2)


@pytest.mark.parametrize("tipo, antes", [
    ("compra_propriedade", None), ("venda_banco", {}), ("hipoteca", {}), ("recuperar_hipoteca", {"hipotecada": True}),
])
def test_estorno_volta_ao_estado_anterior(partida, tipo, antes):
    p = partida()
    if antes is not None:
        p.dar(p.rua, 0, **antes)
    original = p.posse(p.rua)
    t, status = p.fazer(0, tipo, propriedade_id=p.rua["id"])
    assert status == "aprovada" and p.posse(p.rua) != original and p.saldo(0) != INICIAL
    assert p.estornar(t).status_code == 200
    assert p.posse(p.rua) == original and p.saldo(0) == INICIAL


# ── 7. Host ───────────────────────────────────────────────────────────────

def ws(p, i):
    return p.c.websocket_connect(f"/ws/{p.sala_id}/{p.j[i]['session_token']}")


def esperar_host(p, i, prazo=3):
    fim = time.time() + prazo
    while time.time() < fim:
        if p.sala()["host_jogador_id"] == p.id(i):
            return True
        time.sleep(0.05)
    return False


def test_host_que_volta_no_prazo_mantem_o_cargo(partida, monkeypatch):
    monkeypatch.setattr(main, "TOLERANCIA_HOST", 0.6)
    p = partida()
    with ws(p, 1):
        with ws(p, 0):
            pass
        time.sleep(0.2)
        assert p.sala()["host_jogador_id"] == p.id(0)
        with ws(p, 0):
            time.sleep(1)
            assert p.sala()["host_jogador_id"] == p.id(0)


def test_host_ausente_e_substituido_depois_do_prazo(partida, monkeypatch):
    monkeypatch.setattr(main, "TOLERANCIA_HOST", 0.3)
    p = partida()
    with ws(p, 2):
        with ws(p, 0):
            pass
        assert esperar_host(p, 2)


# ── 8. Pedidos simultâneos ────────────────────────────────────────────────

def test_pedidos_simultaneos_sao_listados_com_votos(partida):
    """A fila fica no frontend; o servidor precisa devolver tudo para remontá-la."""
    p = partida(4)
    a = p.pedir(0, "transferencia", valor=100, destino_id=p.id(1)).json()["id"]
    b = p.pedir(1, "transferencia", valor=200, destino_id=p.id(2)).json()["id"]
    p.votar(2, a)
    lista = {t["id"]: t for t in p.c.get(f"/transacoes/sala/{p.sala_id}").json()}
    assert lista[a]["status"] == lista[b]["status"] == "pendente"
    assert lista[a]["votos"] == {p.id(2): "aprovado"} and lista[b]["votos"] == {}
    assert lista[a]["criada_em"].endswith("+00:00")  # sem fuso, o celular erraria o horário
    p.passar_tempo(10)
    assert p.resolver(3, a) == p.resolver(3, b) == "aprovada"


# ── 9. Avisos de cobrança ─────────────────────────────────────────────────

def cobrar(p, valor):
    return p.fazer(0, "pagamento_banco", valor=valor, origem_id_override=p.id(1))[1]


def avisos(p):
    from database import SessionLocal
    from models import Jogador
    with SessionLocal() as db:
        return db.get(Jogador, p.id(1)).avisos_cobranca


def test_quitar_a_divida_zera_os_avisos(partida):
    p = partida()
    p.dar(p.rua, 1)
    p.set_saldo(1, 1000)
    assert [cobrar(p, 5000), cobrar(p, 5000)] == ["reprovada", "reprovada"] and avisos(p) == 2
    assert cobrar(p, 500) == "aprovada" and avisos(p) == 2  # dívida menor não zera
    p.set_saldo(1, 9000)
    assert cobrar(p, 5000) == "aprovada" and avisos(p) == 0
    assert cobrar(p, 8000) == "reprovada" and avisos(p) == 1  # volta a ser só um aviso
    assert p.dono(p.rua) == p.id(1)


def test_terceiro_aviso_ainda_liquida(partida):
    p = partida()
    p.dar(p.rua, 1)
    p.set_saldo(1, 0)
    cobrar(p, 5000), cobrar(p, 5000), cobrar(p, 5000)
    assert p.dono(p.rua) is None and avisos(p) == 0
    assert p.saldo(1) == p.rua["valor_hipoteca"] - 5000


def test_liquidacao_vende_as_construcoes(partida):
    p = partida()
    p.dar(p.rua, 1, num_casas=3)
    p.dar(p.rua2, 1, tem_hotel=True)
    p.set_saldo(1, 0)
    total = (
        p.rua["valor_hipoteca"] + 3 * (p.rua["custo_casa"] // 2)
        + p.rua2["valor_hipoteca"] + p.rua2["custo_hotel"] // 2
    )
    cobrar(p, total), cobrar(p, total), cobrar(p, total)
    for prop in (p.rua, p.rua2):
        posse = p.posse(prop)
        assert (posse["jogador_id"], posse["num_casas"], posse["tem_hotel"]) == (None, 0, False)
    assert p.saldo(1) == 0 and p.jogador(1)["status"] == "ativo"


# ── 10. O servidor confere dono e valor ───────────────────────────────────

def test_aluguel_e_calculado_pelo_servidor(partida):
    p = partida(2)
    p.dar(p.rua, 0, num_casas=2)
    p.fazer(0, "aluguel", valor=99_999_999, destino_id=p.id(1), propriedade_id=p.rua["id"])
    assert p.saldo(1) == INICIAL - p.rua["aluguel_2_casas"]
    p.set_saldo(1, INICIAL)
    p.dar(p.acao, 0)
    p.recusado(0, "aluguel", destino_id=p.id(1), propriedade_id=p.acao["id"])
    p.recusado(0, "aluguel", destino_id=p.id(1), propriedade_id=p.acao["id"], soma_dados=13)
    p.fazer(0, "aluguel", destino_id=p.id(1), propriedade_id=p.acao["id"], soma_dados=7)
    assert p.saldo(1) == INICIAL - 7 * p.acao["multiplicador_dado"]


@pytest.mark.parametrize("tipo", ["aluguel", "hipoteca", "recuperar_hipoteca", "compra_casa", "venda_casa", "venda_banco"])
def test_ninguem_mexe_no_imovel_dos_outros(partida, tipo):
    p = partida()
    p.dar(p.rua, 1, num_casas=1)
    extra = {"destino_id": p.id(2)} if tipo == "aluguel" else {}
    assert p.recusado(0, tipo, propriedade_id=p.rua["id"], **extra) == "Este imóvel não é seu"
    assert p.recusado(0, "compra_propriedade", propriedade_id=p.rua["id"]) == "Este imóvel já tem dono"


# ── 11. Imóvel hipotecado ─────────────────────────────────────────────────

def test_imovel_hipotecado_nao_cobra_aluguel(partida):
    p = partida()
    p.dar(p.rua, 0, hipotecada=True)
    assert "hipotecado" in p.recusado(0, "aluguel", destino_id=p.id(1), propriedade_id=p.rua["id"])


# ── 12. Saldo na negociação ───────────────────────────────────────────────

def test_negociacao_nao_deixa_saldo_negativo(partida):
    p = partida(2)
    p.dar(p.rua, 0)
    assert p.negociar(0, 1, envia=INICIAL + 1, recebe=1).status_code == 400
    assert p.negociar(0, 1, recebe=INICIAL + 1, envia_props=[p.rua]).status_code == 400
    t = p.negociar(0, 1, recebe=1000, envia_props=[p.rua]).json()["id"]
    p.set_saldo(1, 10)
    assert p.votar(1, t).json()["status"] == "reprovada"
    assert p.saldo(1) == 10 and p.dono(p.rua) == p.id(0)


# ── Conexões ──────────────────────────────────────────────────────────────

def receber_fechamento(conexao):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect) as e:
        while True:
            conexao.receive_text()
    return e.value.code


def test_nova_conexao_substitui_a_antiga_sem_avisar_que_saiu(partida):
    p = partida()
    with ws(p, 1) as observador:
        with ws(p, 0) as antiga:
            with ws(p, 0):
                assert receber_fechamento(antiga) == 4000
                p.fazer(2, "transferencia", valor=100, destino_id=p.id(0))  # marca o fim da leitura
                tipos = []
                while "transacao_aprovada" not in tipos:
                    tipos.append(observador.receive_json()["tipo"])
                assert "jogador_desconectado" not in tipos


def test_conexao_recusada_informa_o_motivo(partida):
    p = partida()
    p.c.delete(f"/salas/{p.sala_id}/jogadores/{p.id(2)}", params=p.token(0))
    with ws(p, 2) as expulso:
        assert receber_fechamento(expulso) == 4001
    p.c.post(f"/salas/{p.sala_id}/encerrar", params=p.token(0))
    with ws(p, 1) as atrasado:
        assert receber_fechamento(atrasado) == 4002


def test_muitos_celulares_conectados_nao_travam_o_servidor(partida):
    """Cada WebSocket segurava uma conexão do banco; com 15 abertos, tudo parava."""
    from contextlib import ExitStack
    with ExitStack() as pilha:
        for _ in range(3):
            p = partida(6)
            for i in range(6):
                pilha.enter_context(ws(p, i))
        assert engine.pool.checkedout() == 0
        assert p.saldo(0) > 0


# ── Jogador duplicado ─────────────────────────────────────────────────────

def entrar(p, nome, i=None, codigo=False):
    sessao = p.token(i) if i is not None else {}
    if codigo:
        return p.c.post("/salas/entrar", json={"codigo": p.sala()["codigo"], "senha": "1", "nome_jogador": nome, **sessao})
    link = p.sala()["link_token"]
    return p.c.post(f"/salas/join/{link}", json={"link_token": link, "nome_jogador": nome, **sessao})


@pytest.mark.parametrize("codigo", [False, True])
def test_quem_ja_tem_sessao_volta_ao_mesmo_jogador(partida, codigo):
    p = partida()
    p.set_saldo(1, 777)
    r = entrar(p, "Outro nome", 1, codigo).json()["jogador"]
    assert (r["id"], r["nome"], r["saldo"]) == (p.id(1), "P1", 777)
    assert len(p.sala()["jogadores"]) == 3


@pytest.mark.parametrize("codigo", [False, True])
def test_apelido_repetido_e_recusado(partida, codigo):
    p = partida()
    r = entrar(p, " p1 ", codigo=codigo)
    assert r.status_code == 409 and "Já existe" in r.json()["detail"]
    assert len(p.sala()["jogadores"]) == 3
    assert entrar(p, "Novo", codigo=codigo).status_code == 200


def test_sessao_de_outra_sala_ou_de_expulso_nao_vale(partida):
    p, outra = partida(), partida()
    assert entrar(p, "P1", None).status_code == 409
    link = p.sala()["link_token"]
    r = p.c.post(f"/salas/join/{link}", json={"link_token": link, "nome_jogador": "P1", **outra.token(1)})
    assert r.status_code == 409  # não assume a conta de ninguém
    p.c.delete(f"/salas/{p.sala_id}/jogadores/{p.id(2)}", params=p.token(0))
    volta = entrar(p, "P2", 2).json()["jogador"]
    assert volta["id"] != p.id(2)


# ── Banco de uma versão anterior ──────────────────────────────────────────

def test_migracao_de_banco_antigo(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    arquivo = tmp_path / "antigo.db"
    con = sqlite3.connect(arquivo)
    con.executescript("""
        CREATE TABLE jogadores (id VARCHAR PRIMARY KEY, avisos_cobranca INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE transacoes (id VARCHAR PRIMARY KEY, valor INTEGER NOT NULL);
        CREATE TABLE salas (id VARCHAR PRIMARY KEY, ultima_atividade DATETIME, codigo VARCHAR(6));
        CREATE TABLE historico_partidas (id VARCHAR PRIMARY KEY, codigo VARCHAR(6));
        INSERT INTO jogadores VALUES ('a', 1); INSERT INTO transacoes VALUES ('t', 5);
    """)
    con.close()
    antigo = create_engine(f"sqlite:///{arquivo}")
    monkeypatch.setattr(main, "engine", antigo)
    main.Base.metadata.create_all(bind=antigo)  # cria as tabelas novas, como na inicialização
    main._aplicar_migrations()
    main._aplicar_migrations()  # rodar de novo não pode falhar
    antigo.dispose()
    con = sqlite3.connect(arquivo)
    assert con.execute("SELECT avisos_cobranca, divida_aviso FROM jogadores").fetchall() == [(1, 0)]
    assert con.execute("SELECT valor, quantidade FROM transacoes").fetchall() == [(5, None)]
    assert con.execute("SELECT jogador_id, token_hash, expira_em, usada_em FROM recuperacoes").fetchall() == []
    con.close()
