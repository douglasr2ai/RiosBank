"""Cada execução usa um banco novo numa pasta temporária (o caminho do banco é relativo)."""
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import event

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
_pasta = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.chdir(_pasta.name)
os.makedirs("data", exist_ok=True)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from routers import salas  # noqa: E402
from database import SessionLocal, engine  # noqa: E402
from models import Jogador, Leilao, PossePropriedade, Sala, Transacao, Voto  # noqa: E402


# Só para os testes andarem rápido: senha com hash barato e banco sem esperar o disco
salas.pwd_context.update(bcrypt__rounds=4)


@event.listens_for(engine, "connect")
def _sem_fsync(conexao, _):
    conexao.execute("PRAGMA synchronous=OFF")


def pytest_unconfigure():
    engine.dispose()
    os.chdir(BACKEND)
    _pasta.cleanup()


@pytest.fixture(scope="session")
def client():
    with TestClient(main.app) as c:
        yield c


class Partida:
    def __init__(self, client, jogadores):
        self.c = client
        r = client.post("/salas", json={"nome": "t", "senha": "1", "nome_jogador": "P0"}).json()
        self.sala_id = r["sala"]["id"]
        self.j = [r["jogador"]]
        for i in range(1, jogadores):
            link = r["sala"]["link_token"]
            self.j.append(client.post(f"/salas/join/{link}", json={"link_token": link, "nome_jogador": f"P{i}"}).json()["jogador"])
        client.post(f"/salas/{self.sala_id}/start", params=self.token(0)).raise_for_status()
        catalogo = client.get("/propriedades").json()
        self.rua, self.rua2 = [p for p in catalogo if p["tipo"] == "rua"][:2]
        self.acao = next(p for p in catalogo if p["tipo"] == "acao")

    def token(self, i):
        return {"session_token": self.j[i]["session_token"]}

    def id(self, i):
        return self.j[i]["id"]

    # ── estado ──
    def sala(self):
        return self.c.get(f"/salas/{self.sala_id}").json()

    def jogador(self, i):
        return next(x for x in self.sala()["jogadores"] if x["id"] == self.id(i))

    def saldo(self, i):
        return self.jogador(i)["saldo"]

    def posse(self, prop):
        return next(p for p in self.c.get(f"/salas/{self.sala_id}/propriedades").json() if p["propriedade_id"] == prop["id"])

    def dono(self, prop):
        return self.posse(prop)["jogador_id"]

    # ── preparar cenário direto no banco ──
    def _mudar(self, modelo, filtro, campos):
        with SessionLocal() as db:
            for obj in db.query(modelo).filter_by(**filtro).all():
                for k, v in campos.items():
                    setattr(obj, k, v)
            db.commit()

    def dar(self, prop, i, **campos):
        self._mudar(PossePropriedade, {"sala_id": self.sala_id, "propriedade_id": prop["id"]}, {"jogador_id": self.id(i), **campos})

    def set_saldo(self, i, valor):
        self._mudar(Jogador, {"id": self.id(i)}, {"saldo": valor})

    def set_estoque(self, **campos):
        self._mudar(Sala, {"id": self.sala_id}, campos)

    def passar_tempo(self, segundos):
        with SessionLocal() as db:
            for modelo, campo, filtro in (
                (Transacao, "criada_em", Transacao.sala_id == self.sala_id),
                (Leilao, "iniciado_em", Leilao.sala_id == self.sala_id),
                (Voto, "criado_em", Voto.jogador_id.in_([j["id"] for j in self.j])),
            ):
                for obj in db.query(modelo).filter(filtro).all():
                    setattr(obj, campo, getattr(obj, campo) - timedelta(seconds=segundos))
            db.commit()

    # ── ações ──
    def pedir(self, i, tipo, **dados):
        return self.c.post("/transacoes", json={"sala_id": self.sala_id, "tipo": tipo, **self.token(i), **dados})

    def votar(self, i, t, voto="aprovado"):
        return self.c.post(f"/transacoes/{t}/votar", json={**self.token(i), "voto": voto})

    def resolver(self, i, t):
        return self.c.post(f"/transacoes/{t}/resolver", params=self.token(i)).json()["status"]

    def fazer(self, i, tipo, **dados):
        """Pede e deixa o prazo de votação vencer. Devolve (id, status final)."""
        r = self.pedir(i, tipo, **dados)
        assert r.status_code == 201, r.json()
        t, status = r.json()["id"], r.json()["status"]
        if status == "pendente":
            self.passar_tempo(10)
            status = self.resolver(i, t)
        return t, status

    def recusado(self, i, tipo, **dados):
        r = self.pedir(i, tipo, **dados)
        assert r.status_code in (400, 422), r.json()
        return r.json()["detail"]

    def estornar(self, t):
        return self.c.post(f"/transacoes/{t}/estornar", params=self.token(0))

    def negociar(self, de, para, envia=0, recebe=0, envia_props=(), recebe_props=()):
        return self.pedir(de, "negociacao", destino_id=self.id(para), negociacao_dados={
            "dinheiro_enviado": envia, "dinheiro_recebido": recebe,
            "propriedades_enviadas": [p["id"] for p in envia_props],
            "propriedades_recebidas": [p["id"] for p in recebe_props],
        })


@pytest.fixture
def partida(client):
    return lambda jogadores=3: Partida(client, jogadores)
