<template>
  <div class="page">
    <div class="header">
      <div class="brand">Rios<span>Bank</span></div>
    </div>

    <div class="wrap">
      <!-- Tabs -->
      <div class="tabs">
        <button class="tab" :class="{ active: aba === 'feed' }" @click="aba = 'feed'">Partida</button>
        <button class="tab" :class="{ active: aba === 'extrato' }" @click="aba = 'extrato'">Extrato</button>
      </div>

      <!-- ── FEED: tudo que aconteceu ── -->
      <template v-if="aba === 'feed'">
        <div class="feed">
          <template v-for="(grupo, idx) in feedAgrupado" :key="idx">
            <div class="time-divider"><span>{{ grupo.label }}</span></div>
            <div
              v-for="t in grupo.items"
              :key="t.id"
              class="feed-item"
              :class="{ 'pending': t.status === 'pendente', 'mine': isMine(t) }"
            >
              <div class="feed-icon" :class="iconClass(t)">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
                  <line x1="12" y1="1" x2="12" y2="23"/>
                  <path d="M17 5H9.5a3.5 3.5 0 000 7h5a3.5 3.5 0 010 7H6"/>
                </svg>
              </div>
              <div class="feed-body">
                <p class="feed-text" v-html="feedTexto(t)" />
                <p v-if="t.status === 'reprovada'" class="feed-recusada">Não aprovada · nada mudou de mãos</p>
                <div v-if="t.status === 'pendente'" class="timer-bar">
                  <div class="timer-fill" />
                </div>
                <p class="feed-time">{{ timeAgo(t.criada_em) }}</p>
              </div>
            </div>
          </template>

          <div v-if="!partida.transacoes.length" class="empty text-muted">
            Nenhuma movimentação ainda.
          </div>
        </div>
      </template>

      <!-- ── EXTRATO: só o que aconteceu comigo ── -->
      <template v-else>
        <div class="feed">
          <template v-for="(grupo, idx) in extratoAgrupado" :key="idx">
            <div class="time-divider"><span>{{ grupo.label }}</span></div>
            <div v-for="t in grupo.items" :key="t.id" class="feed-item extrato-item">
              <div class="feed-icon" :class="extratoIconClass(t)">
                <svg v-if="valorExtrato(t) >= 0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
                  <line x1="12" y1="5" x2="12" y2="19"/><polyline points="19 12 12 19 5 12"/>
                </svg>
                <svg v-else viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
                  <line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/>
                </svg>
              </div>
              <div class="feed-body">
                <p class="feed-text">{{ extratoDescricao(t) }}</p>
                <p class="feed-time">{{ timeAgo(t.criada_em) }}</p>
              </div>
              <span v-if="SEM_EFEITO[t.status]" class="extrato-valor text-muted">{{ SEM_EFEITO[t.status] }}</span>
              <span v-else class="extrato-valor" :class="valorExtrato(t) < 0 ? 'val-neg' : 'val-pos'">
                {{ valorExtrato(t) < 0 ? '-' : '+' }}{{ formatMoney(Math.abs(valorExtrato(t))) }}
              </span>
            </div>
          </template>

          <div v-if="!extratoItems.length" class="empty text-muted">
            Nenhuma movimentação sua ainda.
          </div>
        </div>
      </template>
    </div>

    <BottomNav :sala-id="salaId" />
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { useJogadorStore } from '../stores/jogadorStore'
import { usePartidaStore } from '../stores/partidaStore'
import BottomNav from '../components/BottomNav.vue'

const route = useRoute()
const salaId = computed(() => route.params.salaId)
const jogador = useJogadorStore()
const partida = usePartidaStore()

const aba = ref('feed')

const nomeJog = (id) => {
  if (!id) return 'Banco'
  return partida.jogadores.find(j => j.id === id)?.nome || '?'
}

// O feed usa v-html; apelidos e descrições são digitados pelos jogadores
const texto = (s) => String(s).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`)
const nomeHtml = (id) => texto(nomeJog(id))

const formatMoney = (val) => {
  if (!val && val !== 0) return 'R$0'
  return `R$ ${(val / 100).toLocaleString('pt-BR', { minimumFractionDigits: 0 })}`
}

// ── Feed (partida inteira) ──

const isMine = (t) => t.origem_id === jogador.id || t.destino_id === jogador.id

const iconClass = (t) => {
  if (t.status === 'pendente') return 'fi-amber'
  if (t.status === 'reprovada') return 'fi-red'
  if (t.destino_id === jogador.id) return 'fi-green'
  if (t.origem_id === jogador.id) return 'fi-red'
  return 'fi-blue'
}

const feedTexto = (t) => {
  if (t.tipo === 'negociacao') {
    try {
      const nd = JSON.parse(t.descricao || '{}')
      const envia = []
      if (nd.dinheiro_enviado > 0) envia.push(`<span class="val">${formatMoney(nd.dinheiro_enviado)}</span>`)
      if (nd.propriedades_enviadas?.length) envia.push(`${nd.propriedades_enviadas.length} imóvel(is)`)
      const recebe = []
      if (nd.dinheiro_recebido > 0) recebe.push(`<span class="val">${formatMoney(nd.dinheiro_recebido)}</span>`)
      if (nd.propriedades_recebidas?.length) recebe.push(`${nd.propriedades_recebidas.length} imóvel(is)`)
      const oferta = envia.length ? envia.join(' + ') : '—'
      const pedido = recebe.length ? recebe.join(' + ') : '—'
      return `<b>${nomeHtml(t.origem_id)}</b> negociou com <b>${nomeHtml(t.destino_id)}</b> · enviou ${oferta} por ${pedido}`
    } catch {
      return `<b>${nomeHtml(t.origem_id)}</b> negociou com <b>${nomeHtml(t.destino_id)}</b>`
    }
  }
  if (t.descricao) return texto(t.descricao)
  const mapa = {
    transferencia: `<b>${nomeHtml(t.origem_id)}</b> transferiu <span class="val">${formatMoney(t.valor)}</span> para <b>${nomeHtml(t.destino_id)}</b>`,
    aluguel: `<b>${nomeHtml(t.destino_id)}</b> recebeu aluguel de <b>${nomeHtml(t.origem_id)}</b> · <span class="val-pos">+${formatMoney(t.valor)}</span>`,
    compra_propriedade: `<b>${nomeHtml(t.origem_id)}</b> comprou imóvel · <span class="val-neg">-${formatMoney(t.valor)}</span>`,
    leilao: `Leilão encerrado · <span class="val">${formatMoney(t.valor)}</span>`,
    hipoteca: `<b>${nomeHtml(t.destino_id)}</b> hipotecou imóvel`,
    recuperar_hipoteca: `<b>${nomeHtml(t.origem_id)}</b> recuperou hipoteca`,
    compra_casa: `<b>${nomeHtml(t.origem_id)}</b> comprou casa/hotel`,
    venda_casa: `<b>${nomeHtml(t.origem_id)}</b> vendeu casa/hotel`,
    estorno: `Transação estornada · <span class="val">${formatMoney(t.valor)}</span>`,
    falencia: `<b>${nomeHtml(t.origem_id)}</b> foi à falência`,
    pagamento_banco: `Pagamento do banco para <b>${nomeHtml(t.destino_id)}</b>`,
  }
  return mapa[t.tipo] || t.tipo
}

// ── Extrato (só minhas transações) ──

const extratoItems = computed(() =>
  partida.transacoes.filter(t =>
    t.origem_id === jogador.id || t.destino_id === jogador.id
  )
)

const isEntrada = (t) => t.destino_id === jogador.id

// Nesses estados o dinheiro não mudou de mãos
const SEM_EFEITO = { pendente: 'Pendente', reprovada: 'Não aprovada' }

// Positivo = entrou na minha conta. Na negociação pode ir dinheiro nos dois sentidos.
const valorExtrato = (t) => {
  let valor = t.valor
  if (t.tipo === 'negociacao') {
    try {
      const nd = JSON.parse(t.descricao)
      valor = (nd.dinheiro_enviado || 0) - (nd.dinheiro_recebido || 0)
    } catch { /* sem detalhes: fica o valor da transação */ }
  }
  return isEntrada(t) ? valor : -valor
}

const extratoIconClass = (t) => {
  if (t.status === 'pendente') return 'fi-amber'
  return t.status !== 'reprovada' && valorExtrato(t) >= 0 ? 'fi-green' : 'fi-red'
}

const extratoDescricao = (t) => {
  const outro = isEntrada(t) ? nomeJog(t.origem_id) : nomeJog(t.destino_id)
  const mapa = {
    transferencia: isEntrada(t) ? `Transferência recebida de ${outro}` : `Transferência enviada para ${outro}`,
    aluguel: isEntrada(t) ? `Aluguel cobrado de ${outro}` : `Aluguel pago para ${outro}`,
    compra_propriedade: `Compra de imóvel`,
    leilao: isEntrada(t) ? `Leilão ganho` : `Pagamento de leilão`,
    hipoteca: `Hipoteca recebida do banco`,
    recuperar_hipoteca: `Hipoteca quitada ao banco`,
    compra_casa: `Compra de casa/hotel`,
    venda_casa: `Venda de casa/hotel`,
    estorno: `Estorno`,
    falencia: `Falência`,
    pagamento_banco: isEntrada(t) ? `Recebimento do banco` : `Pagamento ao banco`,
    ajuste_host: 'Ajuste do host',
    negociacao: isEntrada(t) ? `Negociação com ${outro}` : `Negociação com ${outro}`,
  }
  return mapa[t.tipo] || t.tipo
}

// ── Agrupamento por tempo ──

const agrupar = (items) => {
  if (!items.length) return []
  const grupos = []
  let lastLabel = null
  for (const t of items) {
    const label = timeAgo(t.criada_em)
    if (label !== lastLabel) {
      grupos.push({ label, items: [t] })
      lastLabel = label
    } else {
      grupos[grupos.length - 1].items.push(t)
    }
  }
  return grupos
}

const timeAgo = (iso) => {
  if (!iso) return ''
  const diff = Date.now() - new Date(iso).getTime()
  const m = Math.floor(diff / 60000)
  if (m < 1) return 'agora mesmo'
  if (m < 60) return `há ${m} min`
  return `há ${Math.floor(m / 60)}h`
}

const feedAgrupado = computed(() => agrupar([...partida.transacoes]))
const extratoAgrupado = computed(() => agrupar([...extratoItems.value]))

onMounted(async () => {
  if (!partida.transacoes.length) await partida.carregarTransacoes(salaId.value)
})
</script>

<style scoped>
.page { min-height: 100dvh; display: flex; flex-direction: column; align-items: center; padding: 0 20px calc(var(--nav-h) + 24px); position: relative; }
.header { width: 100%; max-width: 360px; display: flex; align-items: center; justify-content: space-between; padding: 20px 0 16px; position: relative; z-index: 1; }
.brand { font-size: 20px; font-weight: 800; letter-spacing: -.5px; }
.brand span { color: var(--green); }
.wrap { width: 100%; max-width: 360px; display: flex; flex-direction: column; gap: 8px; position: relative; z-index: 1; }

/* ── Tabs ── */
.tabs {
  display: flex;
  background: var(--glass-bg);
  border: 1px solid var(--glass-br);
  border-radius: var(--radius-sm);
  padding: 4px;
  gap: 4px;
}
.tab {
  flex: 1;
  padding: 8px;
  border-radius: 9px;
  border: none;
  background: none;
  font-size: 13px;
  font-weight: 700;
  font-family: 'Manrope', sans-serif;
  color: var(--text-2);
  cursor: pointer;
  transition: background .15s, color .15s;
}
.tab.active {
  background: var(--green-dim);
  color: var(--green);
}

/* ── Feed ── */
.feed { display: flex; flex-direction: column; gap: 8px; }

.time-divider { display: flex; align-items: center; gap: 10px; margin: 2px 0; }
.time-divider::before, .time-divider::after { content: ''; flex: 1; height: 1px; background: rgba(255,255,255,.06); }
.time-divider span { font-size: 10px; font-family: 'JetBrains Mono', monospace; color: var(--text-2); opacity: .6; }

.feed-item {
  background: var(--glass-bg);
  backdrop-filter: blur(24px);
  border: 1px solid var(--glass-br);
  border-radius: var(--radius-sm);
  padding: 12px 14px;
  display: flex; align-items: flex-start; gap: 12px;
}
.feed-item.pending { border-color: rgba(246,173,85,.2); background: rgba(246,173,85,.05); }
.feed-item.mine    { border-color: rgba(46,204,113,.15); background: rgba(46,204,113,.04); }

/* Extrato: alinha valor à direita */
.extrato-item { align-items: center; }

.extrato-valor {
  font-family: 'JetBrains Mono', monospace;
  font-size: 13px;
  font-weight: 700;
  white-space: nowrap;
  flex-shrink: 0;
}
.val-pos { color: var(--green); }
.val-neg { color: var(--danger); }

.feed-icon { width: 36px; height: 36px; border-radius: 50%; display: flex; align-items: center; justify-content: center; flex-shrink: 0; }
.feed-icon svg { width: 16px; height: 16px; }
.fi-green  { background: rgba(46,204,113,.15); color: var(--green); }
.fi-red    { background: rgba(224,84,84,.15);  color: var(--danger); }
.fi-blue   { background: rgba(99,179,237,.15); color: var(--blue); }
.fi-amber  { background: rgba(246,173,85,.15); color: var(--amber); }

.feed-body { flex: 1; min-width: 0; }
.feed-text { font-size: 13px; font-weight: 600; line-height: 1.45; margin-bottom: 4px; }
.feed-recusada { font-size: 12px; font-weight: 600; color: var(--danger); margin-bottom: 4px; }
.feed-time { font-size: 10px; font-family: 'JetBrains Mono', monospace; color: var(--text-2); opacity: .6; }

.timer-bar { height: 2px; background: rgba(246,173,85,.15); border-radius: 2px; margin: 4px 0; overflow: hidden; }
.timer-fill { height: 100%; width: 100%; background: var(--amber); animation: shrink 10s linear forwards; }
@keyframes shrink { to { width: 0; } }

.empty { font-size: 13px; text-align: center; padding: 32px 0; }

.feed-text :deep(b) { color: var(--text); }
.feed-text :deep(.val)     { font-family: 'JetBrains Mono', monospace; color: var(--text); }
.feed-text :deep(.val-pos) { font-family: 'JetBrains Mono', monospace; color: var(--green); }
.feed-text :deep(.val-neg) { font-family: 'JetBrains Mono', monospace; color: var(--danger); }
</style>
