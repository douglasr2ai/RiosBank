"""Controle da partida pelo host: ajustes diretos, sem votação, sempre registrados no feed."""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import update as sql_update
from sqlalchemy.orm import Session

import regras
from database import get_db
from models import Jogador, Recuperacao, Sala, Transacao, new_uuid
from schemas import AjusteJogador, AjustePropriedade, AjusteSaldo, RecuperacaoToken
from ws_manager import SESSAO_TRANSFERIDA, manager

router = APIRouter(tags=["controle"])

VALIDADE_RECUPERACAO = timedelta(minutes=10)


def _sala_do_host(db: Session, sala_id: str, session_token: str) -> tuple:
    sala = db.query(Sala).filter_by(id=sala_id).first()
    if not sala:
        raise HTTPException(status_code=404, detail="Sala não encontrada")
    host = db.query(Jogador).filter_by(id=sala.host_jogador_id).first()
    if not host or host.session_token != session_token:
        raise HTTPException(status_code=403, detail="Apenas o host pode ajustar a partida")
    if sala.status != "em_andamento":
        raise HTTPException(status_code=400, detail="Partida não está em andamento")
    return sala, host


def _jogador(db: Session, sala: Sala, jogador_id: str) -> Jogador:
    jogador = db.query(Jogador).filter_by(id=jogador_id, sala_id=sala.id).first()
    if not jogador:
        raise HTTPException(status_code=404, detail="Jogador não encontrado nesta partida")
    return jogador


def _recusar_se(erro):
    if erro:
        raise HTTPException(status_code=400, detail=erro)


async def _registrar(db: Session, sala: Sala, texto: str, **campos):
    """Grava o ajuste no feed junto com a mudança e avisa a mesa."""
    agora = datetime.now(timezone.utc)
    sala.ultima_atividade = agora
    db.add(Transacao(
        sala_id=sala.id, tipo="ajuste_host", descricao=texto, status="aprovada", resolvida_em=agora,
        **{"valor": 0, **campos},
    ))
    db.commit()
    await manager.broadcast(sala.id, {"tipo": "ajuste_host", "dados": {"descricao": texto}})


def _conferir_presenca_do_host(sala_id: str):
    from main import _atualizar_sucessao_host
    _atualizar_sucessao_host(sala_id)


# ── Ajustes ───────────────────────────────────────────────────────────────

@router.post("/salas/{sala_id}/controle/propriedade")
async def ajustar_propriedade(sala_id: str, body: AjustePropriedade, db: Session = Depends(get_db)):
    sala, host = _sala_do_host(db, sala_id, body.session_token)
    posse = regras.buscar_posse(db, sala_id, body.propriedade_id)
    if not posse:
        raise HTTPException(status_code=404, detail="Imóvel não encontrado nesta partida")

    antes = regras.descrever_posse(posse)
    _recusar_se(regras.ajustar_posse(posse, sala, body.jogador_id, body.nivel, body.hipotecada, db))
    db.flush()
    db.refresh(posse)
    texto = f"Ajuste do host {host.nome}: {posse.propriedade.nome} · {antes} → {regras.descrever_posse(posse)}"
    await _registrar(db, sala, texto, propriedade_id=posse.propriedade_id)
    return {"ok": True}


@router.post("/salas/{sala_id}/controle/saldo")
async def ajustar_saldo(sala_id: str, body: AjusteSaldo, db: Session = Depends(get_db)):
    sala, host = _sala_do_host(db, sala_id, body.session_token)
    jogador = _jogador(db, sala, body.jogador_id)
    antes = jogador.saldo
    _recusar_se(regras.ajustar_saldo(jogador, body.valor))
    texto = (
        f"Ajuste do host {host.nome}: saldo de {jogador.nome} · "
        f"{regras.reais(antes)} → {regras.reais(jogador.saldo)}"
    )
    lado = "destino_id" if body.valor > 0 else "origem_id"
    await _registrar(db, sala, texto, valor=abs(body.valor), **{lado: jogador.id})
    return {"ok": True}


@router.post("/salas/{sala_id}/controle/reativar")
async def reativar_jogador(sala_id: str, body: AjusteJogador, db: Session = Depends(get_db)):
    sala, host = _sala_do_host(db, sala_id, body.session_token)
    jogador = _jogador(db, sala, body.jogador_id)
    antes = regras.NOMES_STATUS[jogador.status]
    _recusar_se(regras.reativar(jogador, sala))
    await _registrar(db, sala, f"Ajuste do host {host.nome}: {jogador.nome} · {antes} → na partida")
    return {"ok": True}


@router.post("/salas/{sala_id}/controle/host")
async def passar_host(sala_id: str, body: AjusteJogador, db: Session = Depends(get_db)):
    sala, host = _sala_do_host(db, sala_id, body.session_token)
    jogador = _jogador(db, sala, body.jogador_id)
    if jogador.id == host.id:
        raise HTTPException(status_code=400, detail="Este jogador já é o host")
    if jogador.status != "ativo":
        raise HTTPException(status_code=400, detail="O host precisa estar na partida")
    sala.host_jogador_id = jogador.id
    await _registrar(db, sala, f"Host da partida · {host.nome} → {jogador.nome}")
    await manager.broadcast(sala_id, {
        "tipo": "host_alterado",
        "dados": {"novo_host_id": jogador.id, "nome": jogador.nome},
    })
    _conferir_presenca_do_host(sala_id)
    return {"ok": True}


# ── Recuperação de acesso ─────────────────────────────────────────────────

def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@router.post("/salas/{sala_id}/controle/recuperacao")
async def gerar_recuperacao(sala_id: str, body: AjusteJogador, db: Session = Depends(get_db)):
    """Só o hash fica gravado; o token aparece uma única vez, nesta resposta."""
    sala, host = _sala_do_host(db, sala_id, body.session_token)
    jogador = _jogador(db, sala, body.jogador_id)
    if jogador.status == "expulso":
        _recusar_se(regras.erro_vaga(sala, jogador.nome, jogador))

    agora = datetime.now(timezone.utc)
    db.query(Recuperacao).filter_by(jogador_id=jogador.id, usada_em=None).delete()  # vale só o último link
    token = secrets.token_urlsafe(32)
    db.add(Recuperacao(
        jogador_id=jogador.id, criada_por=host.id, token_hash=_hash(token),
        expira_em=agora + VALIDADE_RECUPERACAO,
    ))
    await _registrar(db, sala, f"Host {host.nome} gerou um link de acesso para {jogador.nome}")
    return {"token": token, "minutos": int(VALIDADE_RECUPERACAO.total_seconds() // 60)}


def _recuperacao_valida(db: Session, token: str) -> tuple:
    rec = db.query(Recuperacao).filter_by(token_hash=_hash(token)).first()
    if not rec or rec.usada_em or regras.em_utc(rec.expira_em) <= datetime.now(timezone.utc):
        raise HTTPException(status_code=410, detail="Este link já foi usado ou venceu. Peça outro ao host")
    jogador = db.query(Jogador).filter_by(id=rec.jogador_id).first()
    if jogador.sala.status != "em_andamento":
        raise HTTPException(status_code=410, detail="Esta partida já foi encerrada")
    return rec, jogador


@router.post("/recuperacao/ver")
def ver_recuperacao(body: RecuperacaoToken, db: Session = Depends(get_db)):
    _, jogador = _recuperacao_valida(db, body.token)
    return {"nome": jogador.nome, "sala": jogador.sala.nome}


@router.post("/recuperacao/usar")
async def usar_recuperacao(body: RecuperacaoToken, db: Session = Depends(get_db)):
    from routers.salas import _sessao
    rec, jogador = _recuperacao_valida(db, body.token)
    sala = jogador.sala
    if jogador.status == "expulso":
        _recusar_se(regras.reativar(jogador, sala))

    usada = db.execute(
        sql_update(Recuperacao)
        .where(Recuperacao.id == rec.id, Recuperacao.usada_em.is_(None))
        .values(usada_em=datetime.now(timezone.utc))
    )
    if usada.rowcount == 0:
        db.rollback()
        raise HTTPException(status_code=410, detail="Este link já foi usado ou venceu. Peça outro ao host")

    token_antigo, jogador.session_token = jogador.session_token, new_uuid()
    quem = db.query(Jogador).filter_by(id=rec.criada_por).first()
    db.flush()
    manager.fechar(sala.id, token_antigo, SESSAO_TRANSFERIDA)
    await _registrar(db, sala, f"{jogador.nome} entrou por outro aparelho com o link do host {quem.nome}")
    _conferir_presenca_do_host(sala.id)
    return _sessao(sala, jogador)
