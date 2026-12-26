"""Controle da partida pelo host: imóveis, saldo, volta de jogadores, acesso e cargo de host."""
import hashlib
from datetime import timedelta

import pytest

from database import SessionLocal
from models import Jogador, Recuperacao, Sala, Transacao
from routers.transacoes import TIPOS_VALIDOS
from test_regras import INICIAL, leiloar, receber_fechamento, ws


def ajustar(p, acao, por=0, **dados):
    return p.c.post(f"/salas/{p.sala_id}/controle/{acao}", json={**p.token(por), **dados})


def ok(r):
    assert r.status_code == 200, r.json()
    return r.json()


def recusa(r, trecho, codigo=400):
    assert r.status_code == codigo and trecho in r.json()["detail"], r.json()


def imovel(p, prop, i=None, por=0, **dados):
    return ajustar(p, "propriedade", por, propriedade_id=prop["id"], jogador_id=None if i is None else p.id(i), **dados)


def estado(p, prop):
    x = p.posse(prop)
    return x["jogador_id"], 5 if x["tem_hotel"] else x["num_casas"], x["hipotecada"]


def feed(p):
    return p.c.get(f"/transacoes/sala/{p.sala_id}").json()


def expulsar(p, i, por=0):
    ok(p.c.delete(f"/salas/{p.sala_id}/jogadores/{p.id(i)}", params=p.token(por)))


def sair(p, i):
    ok(p.c.post(f"/salas/{p.sala_id}/sair", params=p.token(i)))


def link(p, i, por=0):
    return ok(ajustar(p, "recuperacao", por, jogador_id=p.id(i)))["token"]


def usar(p, token, i=None):
    r = p.c.post("/recuperacao/usar", json={"token": token})
    if i is not None:  # o aparelho novo passa a ser o do jogador i
        p.j[i] = ok(r)["jogador"]
    return r


def reconectar(p, sessao):
    return p.c.post("/jogadores/reconnect", json=sessao).status_code


# ── Permissão ─────────────────────────────────────────────────────────────

def test_so_o_host_controla_e_so_com_a_partida_em_andamento(partida):
    p = partida()
    tentativas = [
        ("propriedade", {"propriedade_id": p.rua["id"], "jogador_id": p.id(1)}),
        ("saldo", {"jogador_id": p.id(1), "valor": 100}),
        ("reativar", {"jogador_id": p.id(2)}),
        ("host", {"jogador_id": p.id(1)}),
        ("recuperacao", {"jogador_id": p.id(0)}),
    ]
    for acao, dados in tentativas:
        assert ajustar(p, acao, por=1, **dados).status_code == 403
        assert p.c.post(f"/salas/{p.sala_id}/controle/{acao}", json={"session_token": "x", **dados}).status_code == 403
    assert feed(p) == [] and p.saldo(1) == INICIAL and p.dono(p.rua) is None

    p.c.post(f"/salas/{p.sala_id}/encerrar", params=p.token(0))
    for acao, dados in tentativas:
        assert ajustar(p, acao, **dados).status_code == 400


def test_jogador_de_outra_partida_nao_e_alcancado(partida):
    p, outra = partida(), partida()
    for acao, extra in (("saldo", {"valor": 5}), ("reativar", {}), ("host", {}), ("recuperacao", {})):
        assert ajustar(p, acao, jogador_id=outra.id(1), **extra).status_code == 404
    recusa(ajustar(p, "propriedade", propriedade_id=p.rua["id"], jogador_id=outra.id(1)), "novo dono")


# ── Imóveis ───────────────────────────────────────────────────────────────

def test_dar_construir_hipotecar_e_tirar(partida):
    p = partida()
    ok(imovel(p, p.rua, 1, nivel=3))
    assert estado(p, p.rua) == (p.id(1), 3, False)
    ok(imovel(p, p.rua, 2, nivel=5))
    assert estado(p, p.rua) == (p.id(2), 5, False)
    ok(imovel(p, p.rua, 2, nivel=0, hipotecada=True))
    assert estado(p, p.rua) == (p.id(2), 0, True)
    ok(imovel(p, p.rua, 2, nivel=2, hipotecada=False))
    ok(imovel(p, p.rua, None, nivel=4, hipotecada=True))  # no banco não há casas nem hipoteca
    assert estado(p, p.rua) == (None, 0, False)
    assert [p.saldo(i) for i in range(3)] == [INICIAL] * 3
    recusa(imovel(p, p.rua), "Nada mudou")


@pytest.mark.parametrize("contador", [0, -7])
def test_host_da_casas_e_hotel_sem_limite_do_banco(partida, contador):
    p = partida()
    p.set_estoque(casas_disponiveis=contador, hoteis_disponiveis=contador)
    for nivel in (3, 5, 4):  # casas, hotel e de volta do hotel para 4 casas
        ok(imovel(p, p.rua, 1, nivel=nivel))
        assert estado(p, p.rua) == (p.id(1), nivel, False)


def test_imovel_respeita_nivel_e_tipo(partida):
    p = partida()
    recusa(imovel(p, p.acao, 1, nivel=1), "não aceita casas")
    assert imovel(p, p.rua, 1, nivel=6).status_code == 422
    assert estado(p, p.rua) == estado(p, p.acao) == (None, 0, False)
    ok(imovel(p, p.acao, 1, hipotecada=True))


def test_imovel_em_leilao_nao_e_ajustado(partida):
    p = partida()
    p.dar(p.rua, 0)
    leiloar(p, 0, 1, p.rua)
    recusa(imovel(p, p.rua, 2), "leilão")
    assert p.dono(p.rua) == p.id(0)
    ok(imovel(p, p.rua2, 2))


def test_imovel_preso_com_quem_saiu_e_liberado(partida):
    p = partida(4)
    p.dar(p.rua, 2)
    p.dar(p.rua2, 3)
    ok(imovel(p, p.rua, 2, nivel=4))
    expulsar(p, 2)
    sair(p, 3)
    assert {j["id"] for j in p.sala()["fora"]} == {p.id(2), p.id(3)}
    recusa(imovel(p, p.acao, 2), "novo dono")  # não dá para dar mais nada a quem saiu
    ok(imovel(p, p.rua, None))
    ok(imovel(p, p.rua2, 1))
    assert estado(p, p.rua) == (None, 0, False) and p.dono(p.rua2) == p.id(1)


# ── Saldo ─────────────────────────────────────────────────────────────────

def test_ajuste_de_saldo(partida):
    p = partida()
    ok(ajustar(p, "saldo", jogador_id=p.id(1), valor=50_050))
    ok(ajustar(p, "saldo", jogador_id=p.id(1), valor=-50))
    assert p.saldo(1) == INICIAL + 50_000
    recusa(ajustar(p, "saldo", jogador_id=p.id(1), valor=-(INICIAL + 50_001)), "negativo")
    recusa(ajustar(p, "saldo", jogador_id=p.id(1), valor=0), "Informe um valor")
    ok(ajustar(p, "saldo", jogador_id=p.id(1), valor=-(INICIAL + 50_000)))
    assert p.saldo(1) == 0 and p.jogador(1)["status"] == "ativo"


# ── Registro e avisos ─────────────────────────────────────────────────────

def test_ajuste_aparece_no_feed_avisa_a_mesa_e_nao_e_estornavel(partida):
    p = partida()
    p._mudar(Sala, {"id": p.sala_id}, {"ultima_atividade": None})
    with ws(p, 2) as tela:
        ok(ajustar(p, "saldo", jogador_id=p.id(1), valor=-100_050))
        while (msg := tela.receive_json())["tipo"] != "ajuste_host":
            pass
    texto = "Ajuste do host P0: saldo de P1 · R$ 25.000 → R$ 23.999,50"
    t = feed(p)[0]
    assert msg["dados"]["descricao"] == t["descricao"] == texto
    assert (t["tipo"], t["status"], t["valor"], t["origem_id"], t["destino_id"]) == (
        "ajuste_host", "aprovada", 100_050, p.id(1), None)
    recusa(p.estornar(t["id"]), "outro ajuste")
    assert p.saldo(1) == INICIAL - 100_050
    with SessionLocal() as db:
        assert db.get(Sala, p.sala_id).ultima_atividade is not None

    ok(imovel(p, p.rua, 1, nivel=1))
    ok(imovel(p, p.rua, 2, nivel=5, hipotecada=True))
    assert f"Ajuste do host P0: {p.rua['nome']} · P1, 1 casa → P2, hotel, hipotecado" in [t["descricao"] for t in feed(p)]
    assert "ajuste_host" not in TIPOS_VALIDOS


def test_pedido_em_votacao_e_revalidado_depois_do_ajuste(partida):
    p = partida()
    compra = p.pedir(1, "compra_propriedade", propriedade_id=p.rua["id"]).json()["id"]
    ok(imovel(p, p.rua, 2))
    p.dar(p.rua2, 1)
    casa = p.pedir(1, "compra_casa", propriedade_id=p.rua2["id"]).json()["id"]
    ok(imovel(p, p.rua2, 1, nivel=4))  # a próxima "casa" seria um hotel pelo preço de uma casa
    if p.rua2["custo_hotel"] == p.rua2["custo_casa"]:
        ok(imovel(p, p.rua2, 1, nivel=5))
    p.passar_tempo(10)
    assert p.resolver(1, compra) == p.resolver(1, casa) == "reprovada"
    assert p.dono(p.rua) == p.id(2) and p.saldo(1) == INICIAL


# ── Trazer de volta ───────────────────────────────────────────────────────

def test_falido_e_expulso_voltam_com_o_que_tinham(partida):
    p = partida(4)
    p.dar(p.rua, 2)
    p.set_saldo(2, 777)
    expulsar(p, 2)
    p._mudar(Jogador, {"id": p.id(3)}, {"status": "falido", "saldo": 0, "avisos_cobranca": 2})
    ok(ajustar(p, "reativar", jogador_id=p.id(2)))
    ok(ajustar(p, "reativar", jogador_id=p.id(3)))
    assert (p.saldo(2), p.jogador(2)["status"], p.dono(p.rua)) == (777, "ativo", p.id(2))
    assert (p.saldo(3), p.jogador(3)["status"]) == (0, "ativo") and p.sala()["fora"] == []
    recusa(ajustar(p, "reativar", jogador_id=p.id(2)), "já está na partida")


@pytest.mark.parametrize("acao", ["reativar", "recuperacao"])
def test_volta_respeita_nome_e_limite_de_jogadores(partida, acao):
    p = partida(8)
    expulsar(p, 7)
    convite = p.sala()["link_token"]
    novo = ok(p.c.post(f"/salas/join/{convite}", json={"link_token": convite, "nome_jogador": "Outro"}))["jogador"]
    recusa(ajustar(p, acao, jogador_id=p.id(7)), "cheia")
    ok(p.c.delete(f"/salas/{p.sala_id}/jogadores/{novo['id']}", params=p.token(0)))
    novo = ok(p.c.post(f"/salas/join/{convite}", json={"link_token": convite, "nome_jogador": "p7"}))["jogador"]
    expulsar(p, 6)
    recusa(ajustar(p, acao, jogador_id=p.id(7)), "Já existe outro jogador")
    ok(p.c.delete(f"/salas/{p.sala_id}/jogadores/{novo['id']}", params=p.token(0)))
    ok(ajustar(p, acao, jogador_id=p.id(7)))


# ── Recuperar acesso ──────────────────────────────────────────────────────

def test_link_move_o_jogador_e_vale_uma_vez(partida):
    p = partida()
    antiga = p.token(1)
    p.set_saldo(1, 4321)
    r = ok(ajustar(p, "recuperacao", jogador_id=p.id(1)))
    token = r["token"]
    assert antiga["session_token"] not in str(r) and r["minutos"] == 10
    for _ in range(2):  # ver não consome
        assert ok(p.c.post("/recuperacao/ver", json={"token": token})) == {"nome": "P1", "sala": "t"}
    with ws(p, 1) as aparelho_antigo:
        usar(p, token, 1)
        assert receber_fechamento(aparelho_antigo) == 4003
    assert p.token(1) != antiga and p.saldo(1) == 4321 and len(p.sala()["jogadores"]) == 3
    assert (reconectar(p, antiga), reconectar(p, p.token(1))) == (404, 200)
    assert p.c.post("/transacoes", json={
        "sala_id": p.sala_id, **antiga, "tipo": "transferencia", "valor": 1, "destino_id": p.id(0)}).status_code == 403
    assert p.pedir(1, "transferencia", valor=1, destino_id=p.id(0)).status_code == 201
    recusa(usar(p, token), "já foi usado", 410)
    assert p.c.post("/recuperacao/ver", json={"token": token}).status_code == 410


def test_link_vencido_substituido_ou_inventado_nao_vale(partida):
    p = partida()
    velho = link(p, 1)
    token = link(p, 1)
    de_outro = link(p, 2)
    assert usar(p, velho).status_code == 410  # gerar outro cancela o anterior
    with SessionLocal() as db:
        rec = db.query(Recuperacao).filter_by(jogador_id=p.id(1)).one()
        rec.expira_em -= timedelta(minutes=10)
        db.commit()
    assert usar(p, token).status_code == usar(p, "inventado").status_code == 410
    assert reconectar(p, p.token(1)) == 200
    usar(p, de_outro, 2)  # o link de outra pessoa não foi afetado


def test_token_do_link_so_existe_como_hash(partida, capfd, caplog):
    p = partida()
    token = link(p, 1)
    with SessionLocal() as db:
        rec = db.query(Recuperacao).filter_by(jogador_id=p.id(1)).one()
        assert rec.token_hash == hashlib.sha256(token.encode()).hexdigest()
        assert not any(token in (t.descricao or "") for t in db.query(Transacao).all())
    p.c.post("/recuperacao/ver", json={"token": token})
    usar(p, token, 1)
    saida = capfd.readouterr()
    assert token not in saida.out + saida.err + caplog.text


def test_link_traz_de_volta_quem_saiu(partida):
    p = partida(4)
    p.dar(p.rua, 2)
    sair(p, 2)
    assert reconectar(p, p.token(2)) == 403
    usar(p, link(p, 2), 2)
    assert p.jogador(2)["status"] == "ativo" and p.dono(p.rua) == p.id(2)
    assert reconectar(p, p.token(2)) == 200


def test_link_recusado_na_volta_nao_e_gasto(partida):
    p = partida(4)
    expulsar(p, 2)
    token = link(p, 2)
    convite = p.sala()["link_token"]
    intruso = ok(p.c.post(f"/salas/join/{convite}", json={"link_token": convite, "nome_jogador": "P2"}))["jogador"]
    recusa(usar(p, token), "Já existe outro jogador")
    ok(p.c.delete(f"/salas/{p.sala_id}/jogadores/{intruso['id']}", params=p.token(0)))
    usar(p, token, 2)


def test_link_nao_vale_depois_do_fim_da_partida(partida):
    p = partida()
    token = link(p, 1)
    p.c.post(f"/salas/{p.sala_id}/encerrar", params=p.token(0))
    assert usar(p, token).status_code == 410


# ── Cargo de host ─────────────────────────────────────────────────────────

def test_host_passa_o_cargo(partida):
    p = partida(4)
    expulsar(p, 3)
    recusa(ajustar(p, "host", jogador_id=p.id(3)), "precisa estar na partida")
    recusa(ajustar(p, "host", jogador_id=p.id(0)), "já é o host")
    with ws(p, 2) as tela:
        ok(ajustar(p, "host", jogador_id=p.id(1)))
        while (msg := tela.receive_json())["tipo"] != "host_alterado":
            pass
    assert msg["dados"]["novo_host_id"] == p.sala()["host_jogador_id"] == p.id(1)
    assert feed(p)[0]["descricao"] == "Host da partida · P0 → P1"
    assert ajustar(p, "saldo", jogador_id=p.id(0), valor=1).status_code == 403
    ok(ajustar(p, "saldo", por=1, jogador_id=p.id(0), valor=1))


def test_host_que_saiu_volta_pelo_link_e_recebe_o_cargo_de_volta(partida):
    p = partida()
    p.dar(p.rua, 0)
    sair(p, 0)
    assert p.sala()["host_jogador_id"] == p.id(1)
    usar(p, link(p, 0, por=1), 0)
    assert p.sala()["host_jogador_id"] == p.id(1)  # voltar não devolve o cargo sozinho
    ok(ajustar(p, "host", por=1, jogador_id=p.id(0)))
    ok(imovel(p, p.rua, 2))
    assert p.dono(p.rua) == p.id(2)


def test_host_que_troca_de_aparelho_mantem_o_cargo(partida):
    p = partida()
    usar(p, link(p, 0), 0)
    ok(ajustar(p, "saldo", jogador_id=p.id(1), valor=1))
