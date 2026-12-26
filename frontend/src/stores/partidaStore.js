import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { api } from './api'

// Votações mais antigas que isso são restos de sessões interrompidas; não reabre.
const VOTACAO_RECENTE_MS = 2 * 60 * 1000

export const usePartidaStore = defineStore('partida', () => {
  const sala = ref(null)
  const jogadores = ref([])
  const posses = ref([])
  const transacoes = ref([])
  // Fila de votações: a tela mostra uma por vez, na ordem em que chegaram
  const aprovacoes = ref([])
  const aprovacaoPendente = computed(() => aprovacoes.value[0] ?? null)
  const resolvidas = new Set()
  const leilaoAtivo = ref(null)
  const insolvenciaAviso = ref(null)
  const liquidacaoInfo = ref(null)

  const jogadoresAtivos = computed(() =>
    jogadores.value.filter(j => j.status === 'ativo')
  )

  const possesDe = (jogadorId) => posses.value.filter(p => p.jogador_id === jogadorId)

  const propriedadesDisponiveis = computed(() =>
    posses.value.filter(p => !p.jogador_id)
  )

  function setSala(data) {
    sala.value = data
    if (data.jogadores) {
      jogadores.value = data.jogadores
    }
  }

  function addTransacao(t) {
    const idx = transacoes.value.findIndex(x => x.id === t.id)
    if (idx >= 0) {
      transacoes.value[idx] = t
    } else {
      transacoes.value.unshift(t)
    }
  }

  function updateJogador(jogadorId, updates) {
    const idx = jogadores.value.findIndex(j => j.id === jogadorId)
    if (idx >= 0) {
      jogadores.value[idx] = { ...jogadores.value[idx], ...updates }
    }
  }

  function upsertJogador(dados) {
    const idx = jogadores.value.findIndex(j => j.id === dados.jogador_id)
    const entrada = {
      id: dados.jogador_id,
      nome: dados.nome,
      saldo: dados.saldo,
      status: dados.status,
      ordem_entrada: dados.ordem_entrada,
      online: dados.online,
    }
    if (idx >= 0) {
      jogadores.value[idx] = { ...jogadores.value[idx], ...entrada }
    } else {
      jogadores.value.push(entrada)
      jogadores.value.sort((a, b) => a.ordem_entrada - b.ordem_entrada)
    }
  }

  function addAprovacao(dados) {
    const id = dados.transacao_id
    if (resolvidas.has(id) || aprovacoes.value.some(a => a.transacao_id === id)) return
    aprovacoes.value.push({ votos: {}, ...dados })
  }

  function registrarVoto(transacaoId, jogadorId, voto) {
    const a = aprovacoes.value.find(x => x.transacao_id === transacaoId)
    if (a) a.votos = { ...a.votos, [jogadorId]: voto }
  }

  function marcarNegociacaoAceita(transacaoId) {
    const a = aprovacoes.value.find(x => x.transacao_id === transacaoId)
    if (a) a.destinatario_aceitou = true
  }

  function removerAprovacao(transacaoId) {
    resolvidas.add(transacaoId)
    aprovacoes.value = aprovacoes.value.filter(a => a.transacao_id !== transacaoId)
  }

  // Recoloca na fila votações abertas enquanto este celular estava desconectado
  function recuperarAprovacoes(lista) {
    const abertas = lista.filter(t =>
      t.status === 'pendente' && Date.now() - new Date(t.criada_em).getTime() < VOTACAO_RECENTE_MS
    )
    for (const t of abertas.reverse()) {
      const negociacao = t.tipo === 'negociacao'
      addAprovacao({
        transacao_id: t.id,
        tipo: t.tipo,
        valor: t.valor,
        origem_id: t.origem_id,
        destino_id: t.destino_id,
        propriedade_id: t.propriedade_id,
        descricao: t.descricao,
        negociacao_dados: negociacao ? JSON.parse(t.descricao || '{}') : null,
        votos: t.votos || {},
        destinatario_aceitou: negociacao && t.votos?.[t.destino_id] === 'aprovado',
      })
    }
  }

  function setLeilaoAtivo(dados) {
    leilaoAtivo.value = dados
  }

  function clearLeilao() {
    leilaoAtivo.value = null
  }

  function setInsolvenciaAviso(dados) {
    insolvenciaAviso.value = dados
    liquidacaoInfo.value = null
  }

  function setLiquidacaoInfo(dados) {
    liquidacaoInfo.value = dados
    insolvenciaAviso.value = null
  }

  function clearInsolvencia() {
    insolvenciaAviso.value = null
    liquidacaoInfo.value = null
  }

  function updatePosse(posseId, updates) {
    const idx = posses.value.findIndex(p => p.id === posseId)
    if (idx >= 0) {
      posses.value[idx] = { ...posses.value[idx], ...updates }
    }
  }

  async function carregarSala(salaId) {
    const data = await api.get(`/salas/${salaId}`)
    setSala(data)
    return data
  }

  async function carregarPropriedades(salaId) {
    const data = await api.get(`/salas/${salaId}/propriedades`)
    posses.value = data
  }

  async function carregarTransacoes(salaId) {
    const data = await api.get(`/transacoes/sala/${salaId}`)
    transacoes.value = data
    recuperarAprovacoes(data)
  }

  function clear() {
    sala.value = null
    jogadores.value = []
    posses.value = []
    transacoes.value = []
    aprovacoes.value = []
    resolvidas.clear()
    leilaoAtivo.value = null
    insolvenciaAviso.value = null
    liquidacaoInfo.value = null
  }

  return {
    sala, jogadores, posses, transacoes, aprovacoes, aprovacaoPendente, leilaoAtivo,
    insolvenciaAviso, liquidacaoInfo,
    jogadoresAtivos, possesDe, propriedadesDisponiveis,
    setSala, addTransacao, updateJogador, upsertJogador, addAprovacao, registrarVoto, marcarNegociacaoAceita, removerAprovacao,
    setLeilaoAtivo, clearLeilao, updatePosse,
    setInsolvenciaAviso, setLiquidacaoInfo, clearInsolvencia,
    carregarSala, carregarPropriedades, carregarTransacoes, clear,
  }
})
