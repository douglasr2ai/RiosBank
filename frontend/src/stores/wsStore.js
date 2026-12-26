import { defineStore } from 'pinia'
import { ref } from 'vue'
import { usePartidaStore } from './partidaStore'
import { useJogadorStore } from './jogadorStore'
import { useToastStore } from './toastStore'
import router from '../router'

function resolveWsBase() {
  if (import.meta.env.VITE_WS_URL) return import.meta.env.VITE_WS_URL
  if (typeof window !== 'undefined') {
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    return `${proto}//${window.location.host}`
  }
  return 'ws://localhost:8000'
}

const WS_BASE = resolveWsBase()

export const useWsStore = defineStore('ws', () => {
  const connected = ref(false)
  let ws = null
  let pingInterval = null
  let reconnectTimer = null
  let salaId = null

  // Aposenta o socket atual. Sem tirar os handlers, o onclose dele agendaria uma reconexão,
  // que fecharia o socket seguinte, e assim por diante sem parar.
  function descartarSocket() {
    clearInterval(pingInterval)
    clearTimeout(reconnectTimer)
    if (ws) {
      ws.onopen = ws.onclose = ws.onmessage = null
      ws.close()
      ws = null
    }
    connected.value = false
  }

  function connect(sala_id, session_token) {
    descartarSocket()
    salaId = sala_id
    ws = new WebSocket(`${WS_BASE}/ws/${sala_id}/${session_token}`)

    ws.onopen = () => {
      connected.value = true
      pingInterval = setInterval(() => {
        if (ws?.readyState === WebSocket.OPEN) ws.send('ping')
      }, 25_000)
      // Re-sincroniza estado ao (re)conectar para não perder eventos perdidos
      usePartidaStore().carregarSala(sala_id).catch(() => {})
      usePartidaStore().carregarTransacoes(sala_id).catch(() => {})
    }

    ws.onclose = (e) => {
      descartarSocket()
      if (e.code === 4001 || e.code === 4003) {
        // Expulso, ou a conta foi levada para outro aparelho pelo link do host
        useJogadorStore().clear()
        usePartidaStore().clear()
        salaId = null
        if (e.code === 4003) useToastStore().add('Sua conta foi aberta em outro aparelho.')
        router.push({ name: 'entrar' })
        return
      }
      if (e.code === 4002) {
        // Partida encerrada
        salaId = null
        return
      }
      if (e.code === 4000) {
        // Aberta em outra aba; esta reassume quando voltar a ser usada (visibilitychange)
        useToastStore().add('Partida aberta em outra aba ou janela.')
        return
      }
      reconnectTimer = setTimeout(reconectar, 3_000)
    }

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data)
        handleMessage(msg).catch(console.error)
      } catch {}
    }
  }

  function reconectar() {
    const { sessionToken } = useJogadorStore()
    if (salaId && sessionToken) connect(salaId, sessionToken)
  }

  // Ao desbloquear o celular ou voltar para a aba, não espera o próximo ciclo
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && !ws) reconectar()
  })

  function disconnect() {
    descartarSocket()
    salaId = null
  }

  async function recarregar() {
    if (!salaId) return
    const partida = usePartidaStore()
    const jogador = useJogadorStore()
    await partida.carregarSala(salaId)
    await Promise.all([
      partida.carregarPropriedades(salaId),
      partida.carregarTransacoes(salaId),
    ])
    const eu = partida.jogadores.find(j => j.id === jogador.id)
    if (!eu) return
    jogador.updateSaldo(eu.saldo)
    jogador.updateStatus(eu.status)
    if (eu.status === 'ativo' && router.currentRoute.value.name === 'espectador') {
      router.push({ name: 'dashboard', params: { salaId } }) // o host trouxe de volta
    }
  }

  async function handleMessage(msg) {
    const partida = usePartidaStore()
    const jogador = useJogadorStore()

    switch (msg.tipo) {
      case 'jogador_conectado':
        partida.upsertJogador(msg.dados)
        break

      case 'jogador_desconectado':
        partida.updateJogador(msg.dados.jogador_id, { online: msg.dados.online })
        break

      case 'partida_iniciada':
        partida.setSala(msg.dados)
        router.push({ name: 'dashboard', params: { salaId: msg.dados.id } })
        break

      case 'host_alterado':
        if (partida.sala) partida.sala.host_jogador_id = msg.dados.novo_host_id
        break

      case 'jogador_expulso':
        if (msg.dados.jogador_id === jogador.id) {
          jogador.clear()
          partida.clear()
          disconnect()
          router.push({ name: 'entrar' })
        } else {
          partida.updateJogador(msg.dados.jogador_id, { status: 'expulso' })
        }
        break

      case 'aprovacao_solicitada':
        partida.addAprovacao(msg.dados)
        break

      case 'transacao_voto_registrado':
        partida.registrarVoto(msg.dados.transacao_id, msg.dados.jogador_id, msg.dados.voto)
        break

      case 'negociacao_destinatario_aceitou':
        partida.marcarNegociacaoAceita(msg.dados.transacao_id)
        break

      case 'sala_encerrada':
        // Lobby fechado por falta de jogadores
        jogador.clear()
        partida.clear()
        disconnect()
        router.push({ name: 'entrar' })
        break

      case 'transacao_aprovada':
      case 'transacao_reprovada':
      case 'transacao_estornada': {
        partida.removerAprovacao(msg.dados.transacao_id)
        if (msg.dados.motivo) {
          // Quem fez parte da transação tem mais tempo para ler
          const envolvido = [msg.dados.origem_id, msg.dados.destino_id].includes(jogador.id)
          useToastStore().add(msg.dados.motivo, 'error', envolvido ? 8000 : 3500)
        }
        await recarregar()
        break
      }

      case 'ajuste_host':
        // O host já vê o resultado no painel, e o aviso cobriria os botões dele
        if (partida.sala?.host_jogador_id !== jogador.id) useToastStore().add(msg.dados.descricao, 'info', 5000)
        await recarregar()
        break

      case 'jogador_falido':
        partida.updateJogador(msg.dados.jogador_id, { status: 'falido' })
        if (msg.dados.jogador_id === jogador.id) {
          partida.clearInsolvencia()
          jogador.updateStatus('falido')
        }
        break

      case 'devedor_insolvente':
        partida.setInsolvenciaAviso(msg.dados)
        break

      case 'liquidacao_forcada':
        partida.setLiquidacaoInfo(msg.dados)
        await recarregar()
        break

      case 'leilao_iniciado':
        partida.setLeilaoAtivo(msg.dados)
        break

      case 'lance_registrado':
        if (partida.leilaoAtivo) {
          partida.leilaoAtivo.lance_atual = msg.dados.lance_atual
          partida.leilaoAtivo.lider_id = msg.dados.lider_id
          partida.leilaoAtivo.lider_nome = msg.dados.lider_nome
        }
        break

      case 'leilao_encerrado':
        partida.clearLeilao()
        if (msg.dados.motivo) useToastStore().add(`Leilão cancelado: ${msg.dados.motivo}`)
        await recarregar()
        break

      case 'partida_encerrada':
        partida.clear()
        disconnect()
        router.push({ name: 'historico-resumo', params: { linkToken: msg.dados.link_token } })
        break
    }
  }

  return { connected, connect, disconnect }
})
