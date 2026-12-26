import os
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone, timedelta
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Depends
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from database import engine, get_db, Base, SessionLocal
from models import Jogador, Sala
from ws_manager import manager
from seed import seed_propriedades

from routers import salas, jogadores, transacoes, propriedades, leiloes, historico, controle


INATIVIDADE_LIMITE = timedelta(minutes=20)
INTERVALO_VERIFICACAO = 300  # 5 minutos
TOLERANCIA_HOST = 60  # segundos que o host tem para voltar antes de perder o cargo

_sucessoes: dict = {}  # sala_id -> tarefa aguardando o host voltar


async def _tarefa_encerramento_inativo():
    """Encerra partidas em andamento sem atividade por INATIVIDADE_LIMITE."""
    while True:
        await asyncio.sleep(INTERVALO_VERIFICACAO)
        db = SessionLocal()
        try:
            agora = datetime.now(timezone.utc)
            salas_ativas = db.query(Sala).filter_by(status="em_andamento").all()
            for sala in salas_ativas:
                ult = sala.ultima_atividade
                if ult and ult.tzinfo is None:
                    ult = ult.replace(tzinfo=timezone.utc)
                if not ult or (agora - ult) >= INATIVIDADE_LIMITE:
                    try:
                        await salas._encerrar_sala_auto(sala, db)
                    except Exception as exc:
                        print(f"[auto-close] sala {sala.id}: {exc}")
        except Exception as exc:
            print(f"[auto-close] erro geral: {exc}")
        finally:
            db.close()


def _aplicar_migrations():
    """Aplica colunas novas em bancos já existentes (create_all não altera tabelas)."""
    with engine.connect() as conn:
        cols_jogadores = {row[1] for row in conn.execute(text("PRAGMA table_info(jogadores)"))}
        if "avisos_cobranca" not in cols_jogadores:
            conn.execute(text("ALTER TABLE jogadores ADD COLUMN avisos_cobranca INTEGER NOT NULL DEFAULT 0"))
            conn.commit()

        if "divida_aviso" not in cols_jogadores:
            conn.execute(text("ALTER TABLE jogadores ADD COLUMN divida_aviso INTEGER NOT NULL DEFAULT 0"))
            conn.commit()

        cols_transacoes = {row[1] for row in conn.execute(text("PRAGMA table_info(transacoes)"))}
        if "quantidade" not in cols_transacoes:
            conn.execute(text("ALTER TABLE transacoes ADD COLUMN quantidade INTEGER"))
            conn.commit()

        cols_salas = {row[1] for row in conn.execute(text("PRAGMA table_info(salas)"))}
        if "ultima_atividade" not in cols_salas:
            conn.execute(text("ALTER TABLE salas ADD COLUMN ultima_atividade DATETIME"))
            conn.commit()
        if "codigo" not in cols_salas:
            conn.execute(text("ALTER TABLE salas ADD COLUMN codigo VARCHAR(6)"))
            conn.commit()

        cols_historico = {row[1] for row in conn.execute(text("PRAGMA table_info(historico_partidas)"))}
        if "codigo" not in cols_historico:
            conn.execute(text("ALTER TABLE historico_partidas ADD COLUMN codigo VARCHAR(6)"))
            conn.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    os.makedirs("data", exist_ok=True)
    Base.metadata.create_all(bind=engine)
    _aplicar_migrations()
    db = next(get_db())
    try:
        seed_propriedades(db)
    finally:
        db.close()
    task = asyncio.create_task(_tarefa_encerramento_inativo())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


app = FastAPI(title="RiosBank API", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(salas.router)
app.include_router(jogadores.router)
app.include_router(transacoes.router)
app.include_router(propriedades.router)
app.include_router(leiloes.router)
app.include_router(historico.router)
app.include_router(controle.router)


@app.get("/health")
def health():
    return {"status": "ok"}


# ── WebSocket ─────────────────────────────────────────────────────────────

@app.websocket("/ws/{sala_id}/{session_token}")
async def websocket_endpoint(
    websocket: WebSocket,
    sala_id: str,
    session_token: str,
    db: Session = Depends(get_db),
):
    jogador = db.query(Jogador).filter_by(
        session_token=session_token, sala_id=sala_id
    ).first()

    if not jogador or jogador.status == "expulso":
        await websocket.accept()  # sem aceitar antes, o celular não recebe o código
        await websocket.close(code=4001)
        return

    sala = db.query(Sala).filter_by(id=sala_id).first()
    if not sala or sala.status == "encerrada":
        await websocket.accept()
        await websocket.close(code=4002)
        return

    db.close()  # senão cada celular prende uma conexão do banco enquanto estiver na partida
    await manager.connect(websocket, sala_id, session_token)

    # Notificar sala que jogador conectou/reconectou
    await manager.broadcast(sala_id, {
        "tipo": "jogador_conectado",
        "dados": {
            "jogador_id": jogador.id,
            "nome": jogador.nome,
            "saldo": jogador.saldo,
            "status": jogador.status,
            "ordem_entrada": jogador.ordem_entrada,
            "online": True,
        },
    })

    _atualizar_sucessao_host(sala_id)

    try:
        while True:
            # Mensagens client → server (ping/keep-alive)
            await websocket.receive_text()
    except (WebSocketDisconnect, RuntimeError):  # RuntimeError: fechada pelo próprio servidor
        manager.disconnect(websocket, sala_id)
        with SessionLocal() as consulta:  # o token pode ter mudado de aparelho
            atual = consulta.query(Jogador.session_token).filter_by(id=jogador.id).scalar()
        if atual in manager.connected_tokens(sala_id):
            return  # já voltou por outra conexão; esta era a antiga

        # Notificar sala que jogador desconectou
        await manager.broadcast(sala_id, {
            "tipo": "jogador_desconectado",
            "dados": {"jogador_id": jogador.id, "nome": jogador.nome, "online": False},
        })

        _atualizar_sucessao_host(sala_id)


def _host_online(sala_id: str, sala: Sala, db: Session) -> bool:
    host = db.query(Jogador).filter_by(id=sala.host_jogador_id).first()
    return bool(host) and host.session_token in manager.connected_tokens(sala_id)


def _atualizar_sucessao_host(sala_id: str):
    """Host ausente: começa a contar o prazo para ele voltar. Host presente: cancela a contagem."""
    db = SessionLocal()
    try:
        sala = db.query(Sala).filter_by(id=sala_id).first()
        ausente = bool(sala) and sala.status != "encerrada" and not _host_online(sala_id, sala, db)
    finally:
        db.close()

    if not ausente:
        tarefa = _sucessoes.pop(sala_id, None)
        if tarefa:
            tarefa.cancel()
    elif sala_id not in _sucessoes:
        _sucessoes[sala_id] = asyncio.create_task(_suceder_host(sala_id))


async def _suceder_host(sala_id: str):
    await asyncio.sleep(TOLERANCIA_HOST)
    _sucessoes.pop(sala_id, None)

    db = SessionLocal()
    try:
        sala = db.query(Sala).filter_by(id=sala_id).first()
        if not sala or sala.status == "encerrada" or _host_online(sala_id, sala, db):
            return
        online = manager.connected_tokens(sala_id)
        ativos = (
            db.query(Jogador)
            .filter_by(sala_id=sala_id, status="ativo")
            .order_by(Jogador.ordem_entrada)
            .all()
        )
        candidato = next((j for j in ativos if j.session_token in online), None)
        if not candidato:
            return  # ninguém online; a próxima conexão recomeça a contagem
        sala.host_jogador_id = candidato.id
        db.commit()
        await manager.broadcast(sala_id, {
            "tipo": "host_alterado",
            "dados": {"novo_host_id": candidato.id, "nome": candidato.nome},
        })
    finally:
        db.close()
