import json
from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import update as sql_update
from sqlalchemy.orm import Session

import regras
from database import get_db
from models import Transacao, Voto, Jogador, Sala, PossePropriedade
from schemas import TransacaoCreate, VotoCreate
from ws_manager import manager

router = APIRouter(prefix="/transacoes", tags=["transacoes"])

# Tipos que um jogador pode pedir. Leilão e estorno são criados só pelo servidor.
TIPOS_VALIDOS = {
    "transferencia", "compra_propriedade", "aluguel", "hipoteca",
    "recuperar_hipoteca", "compra_casa", "venda_casa",
    "pagamento_banco", "venda_banco", "negociacao",
}

TIPOS_COM_INSOLVENCIA = {"aluguel", "transferencia", "leilao", "pagamento_banco"}


async def _auto_encerrar_se_necessario(sala_id: str, db: Session):
    """Encerra a partida se restar 0 ou 1 jogador ativo após falências."""
    from routers.salas import _encerrar_sala_auto
    sala = db.query(Sala).filter_by(id=sala_id).first()
    if not sala or sala.status != "em_andamento":
        return
    ativos = [j for j in sala.jogadores if j.status == "ativo"]
    if len(ativos) <= 1:
        await _encerrar_sala_auto(sala, db)


def _liquidar_forcado(
    devedor: Jogador,
    valor_divida: int,
    credor_id: Optional[str],
    sala_id: str,
    db: Session,
) -> dict:
    """Liquida propriedades do devedor para abater dívida. Retorna resultado."""
    credor = db.query(Jogador).filter_by(id=credor_id).first() if credor_id else None

    posses = db.query(PossePropriedade).filter_by(sala_id=sala_id, jogador_id=devedor.id).all()
    posses_ordenadas = sorted(posses, key=lambda p: p.propriedade.valor_compra)

    propriedades_liquidadas = []

    for posse in posses_ordenadas:
        if devedor.saldo >= valor_divida:
            break

        prop = posse.propriedade
        item = {
            "nome": prop.nome,
            "hipotecada": posse.hipotecada,
            "casas_vendidas": 0,
            "hotel_vendido": False,
            "valor_abatido": 0,
            "transferida_para": None,
        }

        if posse.hipotecada:
            if credor:
                # Credor assume a propriedade hipotecada (com casas intactas) pelo valor da hipoteca + 20%
                custo_assumir = int(prop.valor_hipoteca * 1.2)
                posse.jogador_id = credor.id
                credor.saldo -= custo_assumir
                devedor.saldo += custo_assumir
                item["valor_abatido"] = custo_assumir
                item["transferida_para"] = credor.nome
            else:
                # Banco recupera a propriedade hipotecada sem pagamento adicional
                posse.jogador_id = None
                item["valor_abatido"] = 0
                item["transferida_para"] = "Banco"
        else:
            valor_abatido = 0
            if posse.tem_hotel:
                half = (prop.custo_hotel or 0) // 2
                devedor.saldo += half
                valor_abatido += half
                item["hotel_vendido"] = True
                posse.tem_hotel = False
            if posse.num_casas > 0:
                half_casa = (prop.custo_casa or 0) // 2
                total_casas = posse.num_casas * half_casa
                devedor.saldo += total_casas
                valor_abatido += total_casas
                item["casas_vendidas"] = posse.num_casas
                posse.num_casas = 0
            # Imóvel vendido ao banco pelo valor de hipoteca (metade do valor de compra)
            devedor.saldo += prop.valor_hipoteca
            valor_abatido += prop.valor_hipoteca
            item["valor_abatido"] = valor_abatido
            posse.jogador_id = None

        propriedades_liquidadas.append(item)

    # Pagar dívida com o arrecadado
    falido = False
    if devedor.saldo >= valor_divida:
        devedor.saldo -= valor_divida
        if credor:
            credor.saldo += valor_divida
    else:
        pagamento = devedor.saldo
        devedor.saldo = 0
        devedor.status = "falido"
        if credor:
            credor.saldo += pagamento
        falido = True

    return {
        "falido": falido,
        "saldo_final": devedor.saldo,
        "propriedades_liquidadas": propriedades_liquidadas,
    }


def _resolve_transacao(transacao: Transacao, db: Session) -> tuple:
    """Aplica efeitos financeiros de uma transação aprovada.
    Retorna (falidos, aviso_dict | None).
    aviso_dict["aviso"]=True → cobrança bloqueada (aviso de insolvência).
    aviso_dict["liquidacao"]=True → liquidação forçada executada.
    aviso_dict["cancelada"]=True → deixou de ser possível durante a votação; nada foi aplicado.
    """
    erro = regras.validar(transacao, db)
    if erro:
        transacao.status = "reprovada"
        transacao.resolvida_em = datetime.now(timezone.utc)
        return [], {"cancelada": True, "motivo": erro}

    falidos = []
    destino_ja_pago = False

    if transacao.tipo == "negociacao":
        dados = json.loads(transacao.descricao or "{}")
        proponente = db.query(Jogador).filter_by(id=transacao.origem_id).first()
        destinatario = db.query(Jogador).filter_by(id=transacao.destino_id).first()
        dinheiro_enviado = dados.get("dinheiro_enviado", 0)
        dinheiro_recebido = dados.get("dinheiro_recebido", 0)
        if proponente:
            proponente.saldo -= dinheiro_enviado
            proponente.saldo += dinheiro_recebido
        if destinatario:
            destinatario.saldo += dinheiro_enviado
            destinatario.saldo -= dinheiro_recebido
        for prop_id in (dados.get("propriedades_enviadas") or []):
            posse = db.query(PossePropriedade).filter_by(sala_id=transacao.sala_id, propriedade_id=prop_id).first()
            if posse and destinatario:
                posse.jogador_id = destinatario.id
        for prop_id in (dados.get("propriedades_recebidas") or []):
            posse = db.query(PossePropriedade).filter_by(sala_id=transacao.sala_id, propriedade_id=prop_id).first()
            if posse and proponente:
                posse.jogador_id = proponente.id
        sala_obj = db.query(Sala).filter_by(id=transacao.sala_id).first()
        if sala_obj:
            sala_obj.ultima_atividade = datetime.now(timezone.utc)
        return [], None

    if transacao.tipo in (
        "transferencia", "aluguel", "compra_propriedade",
        "leilao", "pagamento_banco", "compra_casa",
        "venda_casa", "hipoteca", "recuperar_hipoteca", "troca", "venda_banco"
    ):
        if transacao.origem_id:
            origem = db.query(Jogador).filter_by(id=transacao.origem_id).first()
            if origem:
                insolvente = (
                    transacao.tipo in TIPOS_COM_INSOLVENCIA
                    and origem.saldo < transacao.valor
                )
                if insolvente:
                    posses_ativas = db.query(PossePropriedade).filter_by(
                        sala_id=transacao.sala_id, jogador_id=origem.id
                    ).all()

                    if not posses_ativas:
                        # Falência imediata — paga o que tem
                        credor = (
                            db.query(Jogador).filter_by(id=transacao.destino_id).first()
                            if transacao.destino_id else None
                        )
                        if credor:
                            credor.saldo += origem.saldo
                        destino_ja_pago = True
                        origem.saldo = 0
                        origem.status = "falido"
                        falidos.append(origem.id)

                    elif origem.avisos_cobranca < 2:
                        # Aviso 1 ou 2 — não aplica a cobrança
                        origem.avisos_cobranca += 1
                        origem.divida_aviso = max(origem.divida_aviso, transacao.valor)
                        transacao.status = "reprovada"
                        transacao.resolvida_em = datetime.now(timezone.utc)
                        credor = (
                            db.query(Jogador).filter_by(id=transacao.destino_id).first()
                            if transacao.destino_id else None
                        )
                        return falidos, {
                            "aviso": True,
                            "num": origem.avisos_cobranca,
                            "jogador_id": origem.id,
                            "nome": origem.nome,
                            "valor": transacao.valor,
                            "credor_id": transacao.destino_id,
                            "credor_nome": credor.nome if credor else "Banco",
                        }

                    else:
                        # 3º aviso → liquidação forçada
                        resultado = _liquidar_forcado(
                            origem, transacao.valor, transacao.destino_id, transacao.sala_id, db
                        )
                        destino_ja_pago = True
                        origem.avisos_cobranca = 0
                        origem.divida_aviso = 0
                        if resultado["falido"]:
                            falidos.append(origem.id)
                        sala_obj = db.query(Sala).filter_by(id=transacao.sala_id).first()
                        if sala_obj:
                            sala_obj.ultima_atividade = datetime.now(timezone.utc)
                        return falidos, {
                            "liquidacao": True,
                            "jogador_id": origem.id,
                            "nome": origem.nome,
                            "falido": resultado["falido"],
                            "saldo_final": resultado["saldo_final"],
                            "propriedades_liquidadas": resultado["propriedades_liquidadas"],
                        }
                else:
                    origem.saldo -= transacao.valor
                    # Quitou uma cobrança do tamanho da que gerou os avisos: recomeça a contagem.
                    # Pagar uma dívida menor não zera, senão daria para adiar a grande para sempre.
                    if transacao.tipo in TIPOS_COM_INSOLVENCIA and transacao.valor >= origem.divida_aviso:
                        origem.avisos_cobranca = 0
                        origem.divida_aviso = 0

        if transacao.destino_id and not destino_ja_pago:
            destino = db.query(Jogador).filter_by(id=transacao.destino_id).first()
            if destino:
                destino.saldo += transacao.valor

        if transacao.tipo == "compra_propriedade" and transacao.propriedade_id and transacao.origem_id:
            posse = db.query(PossePropriedade).filter_by(
                sala_id=transacao.sala_id,
                propriedade_id=transacao.propriedade_id,
            ).first()
            if posse:
                posse.jogador_id = transacao.origem_id

        if transacao.tipo == "venda_banco" and transacao.propriedade_id:
            posse = db.query(PossePropriedade).filter_by(
                sala_id=transacao.sala_id,
                propriedade_id=transacao.propriedade_id,
            ).first()
            if posse:
                posse.jogador_id = None

        if transacao.tipo == "hipoteca" and transacao.propriedade_id:
            posse = db.query(PossePropriedade).filter_by(
                sala_id=transacao.sala_id,
                propriedade_id=transacao.propriedade_id,
            ).first()
            if posse:
                posse.hipotecada = True

        if transacao.tipo == "recuperar_hipoteca" and transacao.propriedade_id:
            posse = db.query(PossePropriedade).filter_by(
                sala_id=transacao.sala_id,
                propriedade_id=transacao.propriedade_id,
            ).first()
            if posse:
                posse.hipotecada = False

        if transacao.tipo in ("compra_casa", "venda_casa"):
            posse = regras.buscar_posse(db, transacao.sala_id, transacao.propriedade_id)
            passo = transacao.quantidade if transacao.tipo == "compra_casa" else -transacao.quantidade
            regras.aplicar_nivel(posse, regras.nivel(posse) + passo)

    sala_obj = db.query(Sala).filter_by(id=transacao.sala_id).first()
    if sala_obj:
        sala_obj.ultima_atividade = datetime.now(timezone.utc)

    return falidos, None


def _votantes(transacao: Transacao, db: Session) -> list:
    """Jogadores ativos que não participam da transação."""
    sala = db.query(Sala).filter_by(id=transacao.sala_id).first()
    return [
        j for j in sala.jogadores
        if j.status == "ativo" and j.id not in (transacao.origem_id, transacao.destino_id)
    ]


def _votos(transacao: Transacao, db: Session) -> dict:
    return {v.jogador_id: v.voto for v in db.query(Voto).filter_by(transacao_id=transacao.id).all()}


def _check_resultado_votos(transacao: Transacao, db: Session) -> Optional[str]:
    """Retorna 'aprovada', 'reprovada' ou None se ainda indeciso."""
    votos = _votos(transacao, db)
    if transacao.tipo == "negociacao":
        # Fase 1: só o destinatário decide. Fase 2, depois do aceite: maioria dos demais, como nas outras.
        resposta = votos.get(transacao.destino_id)
        if resposta != "aprovado":
            return "reprovada" if resposta else None

    votantes = _votantes(transacao, db)
    if not votantes:
        return "aprovada"

    dos_votantes = [votos[j.id] for j in votantes if j.id in votos]
    if dos_votantes.count("reprovado") >= len(votantes) // 2 + 1:
        return "reprovada"
    if len(dos_votantes) == len(votantes):
        return "aprovada"
    return None


def _motivo_recusa(transacao: Transacao, db: Session) -> str:
    """Quem recusou, para mostrar aos jogadores."""
    votos = _votos(transacao, db)
    if transacao.tipo == "negociacao" and votos.get(transacao.destino_id) != "aprovado":
        nome = transacao.destino.nome
        return f"{nome} recusou a negociação" if transacao.destino_id in votos else f"{nome} não respondeu a tempo"
    nomes = ", ".join(j.nome for j in _votantes(transacao, db) if votos.get(j.id) == "reprovado")
    return f"{_rotulo(transacao)} reprovada pela maioria: {nomes}"


def _rotulo(transacao: Transacao) -> str:
    return "Negociação" if transacao.tipo == "negociacao" else "Transação"


async def _broadcast_resultado(transacao: Transacao, aviso: Optional[dict], falidos: list, motivo: Optional[str] = None):
    """Faz broadcasts após resolução de transação."""
    sala_id = transacao.sala_id
    for falido_id in falidos:
        await manager.broadcast(sala_id, {"tipo": "jogador_falido", "dados": {"jogador_id": falido_id}})

    dados = {"transacao_id": transacao.id, "status": transacao.status}
    if aviso and aviso.get("cancelada"):
        motivo = f"{_rotulo(transacao)} cancelada: {aviso['motivo']}"
    if motivo:
        dados.update(motivo=motivo, origem_id=transacao.origem_id, destino_id=transacao.destino_id)
    await manager.broadcast(sala_id, {"tipo": f"transacao_{transacao.status}", "dados": dados})

    if aviso and aviso.get("aviso"):
        await manager.broadcast(sala_id, {"tipo": "devedor_insolvente", "dados": aviso})
    elif aviso and aviso.get("liquidacao"):
        await manager.broadcast(sala_id, {"tipo": "liquidacao_forcada", "dados": aviso})


@router.post("", status_code=201)
async def criar_transacao(body: TransacaoCreate, db: Session = Depends(get_db)):
    sala = db.query(Sala).filter_by(id=body.sala_id).first()
    if not sala or sala.status != "em_andamento":
        raise HTTPException(status_code=400, detail="Sala inválida ou partida não iniciada")

    jogador = db.query(Jogador).filter_by(
        session_token=body.session_token, sala_id=body.sala_id
    ).first()
    if not jogador or jogador.status != "ativo":
        raise HTTPException(status_code=403, detail="Jogador inativo ou sessão inválida")

    if body.tipo not in TIPOS_VALIDOS:
        raise HTTPException(status_code=400, detail="Tipo de transação inválido")

    # Quem paga (origem), quem recebe (destino) e quanto. None = banco.
    origem, destino, valor, descricao = jogador.id, None, body.valor, body.descricao
    posse = regras.buscar_posse(db, body.sala_id, body.propriedade_id) if body.propriedade_id else None
    if body.tipo not in ("transferencia", "pagamento_banco", "negociacao") and not posse:
        raise HTTPException(status_code=400, detail="Escolha um imóvel desta partida. Se já escolheu, recarregue a página")

    if body.tipo == "transferencia":
        destino = body.destino_id
    elif body.tipo == "pagamento_banco":
        if sala.host_jogador_id != jogador.id:
            raise HTTPException(status_code=403, detail="Apenas o host pode solicitar pagamento ao banco")
        origem = body.origem_id_override
        destino = None if origem else body.destino_id
    elif body.tipo == "compra_propriedade":
        valor = posse.propriedade.valor_compra
    elif body.tipo == "recuperar_hipoteca":
        valor = regras.valor_resgate(posse.propriedade)
    elif body.tipo == "compra_casa":
        valor = regras.valor_construcao(posse, body.quantidade, venda=False)
    elif body.tipo == "venda_casa":
        origem, destino = None, jogador.id
        valor = regras.valor_construcao(posse, body.quantidade, venda=True)
    elif body.tipo in ("hipoteca", "venda_banco"):
        origem, destino = None, jogador.id
        valor = posse.propriedade.valor_hipoteca
    elif body.tipo == "aluguel":
        if posse.propriedade.tipo == "acao" and body.soma_dados is None:
            raise HTTPException(status_code=400, detail="Informe a soma dos dados")
        origem, destino = body.destino_id, jogador.id
        valor = regras.valor_aluguel(posse, body.soma_dados)
    elif body.tipo == "negociacao":
        if not body.negociacao_dados:
            raise HTTPException(status_code=400, detail="Negociação sem proposta")
        destino = body.destino_id
        valor = body.negociacao_dados.dinheiro_enviado
        descricao = json.dumps(body.negociacao_dados.model_dump())

    transacao = Transacao(
        sala_id=body.sala_id,
        tipo=body.tipo,
        valor=valor,
        quantidade=body.quantidade if body.tipo in ("compra_casa", "venda_casa") else None,
        origem_id=origem,
        destino_id=destino,
        propriedade_id=body.propriedade_id,
        descricao=descricao,
        status="pendente",
    )
    erro = regras.validar(transacao, db)
    if erro:
        raise HTTPException(status_code=400, detail=erro)

    db.add(transacao)
    db.commit()
    db.refresh(transacao)

    if transacao.tipo == "negociacao":
        # Na negociação o destinatário responde primeiro — sempre envia o WS de aprovacao_solicitada
        await manager.broadcast(body.sala_id, {
            "tipo": "aprovacao_solicitada",
            "dados": {
                "transacao_id": transacao.id,
                "tipo": transacao.tipo,
                "valor": transacao.valor,
                "origem_id": transacao.origem_id,
                "destino_id": transacao.destino_id,
                "propriedade_id": transacao.propriedade_id,
                "descricao": transacao.descricao,
                "negociacao_dados": json.loads(transacao.descricao) if transacao.descricao else None,
            },
        })
    else:
        if not _votantes(transacao, db):
            transacao.status = "aprovada"
            transacao.resolvida_em = datetime.now(timezone.utc)
            falidos, aviso = _resolve_transacao(transacao, db)
            db.commit()
            await _broadcast_resultado(transacao, aviso, falidos)
            if falidos:
                await _auto_encerrar_se_necessario(body.sala_id, db)
        else:
            await manager.broadcast(body.sala_id, {
                "tipo": "aprovacao_solicitada",
                "dados": {
                    "transacao_id": transacao.id,
                    "tipo": transacao.tipo,
                    "valor": transacao.valor,
                    "origem_id": transacao.origem_id,
                    "destino_id": transacao.destino_id,
                    "propriedade_id": transacao.propriedade_id,
                    "descricao": transacao.descricao,
                    "negociacao_dados": None,
                },
            })

    return {"id": transacao.id, "status": transacao.status}


@router.post("/{transacao_id}/votar")
async def votar(transacao_id: str, body: VotoCreate, db: Session = Depends(get_db)):
    transacao = db.query(Transacao).filter_by(id=transacao_id).first()
    if not transacao:
        raise HTTPException(status_code=404, detail="Transação não encontrada")
    if transacao.status != "pendente":
        raise HTTPException(status_code=400, detail="Transação já resolvida")

    jogador = db.query(Jogador).filter_by(
        session_token=body.session_token, sala_id=transacao.sala_id
    ).first()
    if not jogador or jogador.status != "ativo":
        raise HTTPException(status_code=403, detail="Jogador inativo ou sessão inválida")
    if transacao.tipo == "negociacao":
        if jogador.id == transacao.origem_id:
            raise HTTPException(status_code=400, detail="Você não pode votar na própria negociação")
        if jogador.id != transacao.destino_id:
            # Outros só podem votar após destino aceitar
            voto_destino = db.query(Voto).filter_by(
                transacao_id=transacao_id, jogador_id=transacao.destino_id
            ).first()
            if not voto_destino or voto_destino.voto != "aprovado":
                raise HTTPException(status_code=400, detail="Aguardando o destinatário aceitar primeiro")
    else:
        if jogador.id in (transacao.origem_id, transacao.destino_id):
            raise HTTPException(status_code=400, detail="Você não pode votar na própria transação")

    existente = db.query(Voto).filter_by(
        transacao_id=transacao_id, jogador_id=jogador.id
    ).first()
    if existente:
        raise HTTPException(status_code=400, detail="Você já votou")

    voto = Voto(transacao_id=transacao_id, jogador_id=jogador.id, voto=body.voto)
    db.add(voto)
    db.flush()

    resultado = _check_resultado_votos(transacao, db)
    falidos = []
    aviso = None
    motivo = _motivo_recusa(transacao, db) if resultado == "reprovada" else None
    if resultado:
        transacao.status = resultado
        transacao.resolvida_em = datetime.now(timezone.utc)
        if resultado == "aprovada":
            falidos, aviso = _resolve_transacao(transacao, db)

    db.commit()

    negociacao_fase2 = (
        transacao.tipo == "negociacao"
        and jogador.id == transacao.destino_id
        and body.voto == "aprovado"
        and resultado is None
    )

    if resultado:
        await _broadcast_resultado(transacao, aviso, falidos, motivo)
        if falidos:
            await _auto_encerrar_se_necessario(transacao.sala_id, db)
    elif negociacao_fase2:
        await manager.broadcast(transacao.sala_id, {
            "tipo": "negociacao_destinatario_aceitou",
            "dados": {"transacao_id": transacao_id},
        })
    else:
        await manager.broadcast(transacao.sala_id, {
            "tipo": "transacao_voto_registrado",
            "dados": {"transacao_id": transacao_id, "jogador_id": jogador.id, "voto": body.voto},
        })

    return {"status": transacao.status}


@router.post("/{transacao_id}/resolver")
async def resolver_por_timeout(transacao_id: str, session_token: str, db: Session = Depends(get_db)):
    """Chamado pelo frontend quando o timer de 10s expira."""
    transacao = db.query(Transacao).filter_by(id=transacao_id).first()
    if not transacao or transacao.status != "pendente":
        return {"status": transacao.status if transacao else "not_found"}

    jogador = db.query(Jogador).filter_by(
        session_token=session_token, sala_id=transacao.sala_id
    ).first()
    if not jogador:
        raise HTTPException(status_code=403, detail="Sessão inválida")

    resultado = _check_resultado_votos(transacao, db)
    if resultado is None:
        # Silêncio dos outros aprova, mas o destinatário de uma negociação precisa aceitar.
        aguardando_desde = transacao.criada_em
        resultado = "aprovada"
        if transacao.tipo == "negociacao":
            aceite = db.query(Voto).filter_by(
                transacao_id=transacao_id, jogador_id=transacao.destino_id
            ).first()
            if aceite:
                aguardando_desde = aceite.criado_em
            else:
                resultado = "reprovada"
        if not regras.passou(aguardando_desde, regras.PRAZO_VOTACAO):
            return {"status": "pendente"}
    agora = datetime.now(timezone.utc)

    # UPDATE atômico para evitar race condition
    updated = db.execute(
        sql_update(Transacao)
        .where(Transacao.id == transacao_id, Transacao.status == "pendente")
        .values(status=resultado, resolvida_em=agora)
    )
    if updated.rowcount == 0:
        db.rollback()
        return {"status": transacao.status}

    falidos = []
    aviso = None
    motivo = _motivo_recusa(transacao, db) if resultado == "reprovada" else None
    if resultado == "aprovada":
        transacao.status = resultado
        transacao.resolvida_em = agora
        falidos, aviso = _resolve_transacao(transacao, db)

    db.commit()

    await _broadcast_resultado(transacao, aviso, falidos, motivo)
    if falidos:
        await _auto_encerrar_se_necessario(transacao.sala_id, db)
    return {"status": transacao.status}


@router.post("/{transacao_id}/estornar")
async def estornar(transacao_id: str, session_token: str, db: Session = Depends(get_db)):
    transacao = db.query(Transacao).filter_by(id=transacao_id).first()
    if not transacao or transacao.status != "aprovada":
        raise HTTPException(status_code=400, detail="Transação não encontrada ou não aprovada")

    sala = db.query(Sala).filter_by(id=transacao.sala_id).first()
    host = db.query(Jogador).filter_by(id=sala.host_jogador_id).first()
    if not host or host.session_token != session_token:
        raise HTTPException(status_code=403, detail="Apenas o host pode estornar")

    if sala.status != "em_andamento":
        raise HTTPException(status_code=400, detail="Partida não está em andamento")
    if transacao.tipo == "estorno":
        raise HTTPException(status_code=400, detail="Um estorno não pode ser estornado")
    if transacao.tipo == "ajuste_host":
        raise HTTPException(status_code=400, detail="Ajustes do host não são estornados; faça outro ajuste")

    erro = regras.desfazer(transacao, db)
    if erro:
        raise HTTPException(status_code=400, detail=erro)
    sala.ultima_atividade = datetime.now(timezone.utc)

    transacao.status = "estornada"

    estorno = Transacao(
        sala_id=transacao.sala_id,
        tipo="estorno",
        valor=transacao.valor,
        origem_id=transacao.destino_id,
        destino_id=transacao.origem_id,
        estorno_de=transacao.id,
        descricao=f"Estorno de transação {transacao.id[:8]}",
        status="aprovada",
        resolvida_em=datetime.now(timezone.utc),
    )
    db.add(estorno)
    db.commit()

    await manager.broadcast(transacao.sala_id, {
        "tipo": "transacao_estornada",
        "dados": {"transacao_id": transacao_id},
    })
    return {"ok": True}


@router.get("/sala/{sala_id}")
def listar_transacoes(sala_id: str, db: Session = Depends(get_db)):
    transacoes = (
        db.query(Transacao)
        .filter_by(sala_id=sala_id)
        .order_by(Transacao.criada_em.desc())
        .limit(50)
        .all()
    )
    pendentes = [t.id for t in transacoes if t.status == "pendente"]
    votos = {}
    for v in db.query(Voto).filter(Voto.transacao_id.in_(pendentes)).all():
        votos.setdefault(v.transacao_id, {})[v.jogador_id] = v.voto
    return [
        {
            "id": t.id,
            "tipo": t.tipo,
            "valor": t.valor,
            "origem_id": t.origem_id,
            "destino_id": t.destino_id,
            "propriedade_id": t.propriedade_id,
            "status": t.status,
            "descricao": t.descricao,
            "criada_em": regras.em_utc(t.criada_em).isoformat(),
            "resolvida_em": regras.em_utc(t.resolvida_em).isoformat() if t.resolvida_em else None,
            "votos": votos.get(t.id, {}),
        }
        for t in transacoes
    ]
