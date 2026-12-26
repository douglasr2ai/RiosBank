import asyncio
import json
import logging
from typing import Dict, List
from fastapi import WebSocket

logger = logging.getLogger(__name__)

CONEXAO_SUBSTITUIDA = 4000  # o mesmo jogador conectou em outra aba; esta não deve reconectar
SESSAO_TRANSFERIDA = 4003  # a conta foi levada para outro aparelho pelo link do host


class WSManager:
    def __init__(self):
        self._fechando: set[asyncio.Task] = set()
        # sala_id -> list of (session_token, websocket)
        self._rooms: Dict[str, List[tuple]] = {}

    def _get_room(self, sala_id: str) -> List[tuple]:
        return self._rooms.setdefault(sala_id, [])

    async def connect(self, websocket: WebSocket, sala_id: str, session_token: str):
        await websocket.accept()
        self.fechar(sala_id, session_token, CONEXAO_SUBSTITUIDA)
        self._get_room(sala_id).append((session_token, websocket))

    def fechar(self, sala_id: str, session_token: str, codigo: int):
        """Tira da sala as conexões deste token e as fecha."""
        room = self._get_room(sala_id)
        self._rooms[sala_id] = [(t, ws) for t, ws in room if t != session_token]
        for ws in (ws for t, ws in room if t == session_token):
            # Em segundo plano: um celular que sumiu da rede demora a confirmar o fechamento
            tarefa = asyncio.create_task(self._fechar(ws, codigo))
            self._fechando.add(tarefa)
            tarefa.add_done_callback(self._fechando.discard)

    @staticmethod
    async def _fechar(ws: WebSocket, codigo: int):
        try:
            await ws.close(code=codigo)
        except Exception:
            pass  # já estava morta

    def disconnect(self, websocket: WebSocket, sala_id: str):
        if sala_id in self._rooms:
            self._rooms[sala_id] = [(t, ws) for t, ws in self._rooms[sala_id] if ws is not websocket]

    async def broadcast(self, sala_id: str, payload: dict):
        message = json.dumps(payload)
        dead = []
        for token, ws in self._get_room(sala_id):
            try:
                await ws.send_text(message)
            except Exception:
                dead.append(ws)
        if dead:
            self._rooms[sala_id] = [(t, ws) for t, ws in self._rooms[sala_id] if ws not in dead]

    async def send_to(self, sala_id: str, session_token: str, payload: dict):
        message = json.dumps(payload)
        for token, ws in self._get_room(sala_id):
            if token == session_token:
                try:
                    await ws.send_text(message)
                except Exception as exc:
                    logger.warning("send_to falhou para token %s: %s", session_token[:8], exc)
                    self._rooms[sala_id] = [(t, w) for t, w in self._rooms[sala_id] if w is not ws]
                return

    def connected_tokens(self, sala_id: str) -> List[str]:
        return [t for t, _ in self._get_room(sala_id)]


manager = WSManager()
