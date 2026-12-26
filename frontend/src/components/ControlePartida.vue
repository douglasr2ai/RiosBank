<template>
  <p class="section-title">Controle da partida</p>
  <div class="glass panel controle">
    <p class="dica text-muted">Ajustes valem na hora, sem votação, e aparecem no feed para todos.</p>

    <div class="field">
      <label>Jogador</label>
      <CampoSelecao v-model="alvoId" :opcoes="opcoesJogadores" rotulo="Jogador" />
    </div>

    <template v-if="alvo">
      <div class="resumo">
        <span class="status" :class="`st-${alvo.status}`">{{ STATUS[alvo.status] }}</span>
        <span class="mono resumo-saldo">{{ dinheiro(alvo.saldo) }}</span>
      </div>

      <!-- Imóveis -->
      <div class="bloco">
        <p class="bloco-titulo">Imóveis ({{ imoveis.length }})</p>
        <button v-for="p in imoveis" :key="p.id" class="imovel" @click="editarImovel(p)">
          <span class="cor" :style="{ background: p.propriedade.cor_hex || 'var(--text-2)' }" />
          <span class="imovel-nome">{{ p.propriedade.nome }}</span>
          <span class="imovel-info text-muted">{{ construcoes(nivelDe(p), p.hipotecada) }}</span>
          <span class="imovel-acao">Ajustar</span>
        </button>
        <button v-if="alvo.status === 'ativo'" class="btn btn-ghost" @click="darImovel">Dar um imóvel</button>
      </div>

      <!-- Saldo -->
      <div class="bloco">
        <p class="bloco-titulo">Saldo</p>
        <div class="toggle-row">
          <button class="toggle-btn" :class="{ active: sinal === 1 }" @click="sinal = 1">Adicionar</button>
          <button class="toggle-btn" :class="{ active: sinal === -1 }" @click="sinal = -1">Retirar</button>
        </div>
        <div class="linha">
          <input v-model.number="valorReais" class="sem-icone" type="number" min="0" step="0.01" inputmode="decimal" placeholder="Valor em R$" aria-label="Valor em reais" />
          <button class="btn btn-ghost btn-curto" :disabled="!(valorReais > 0)" @click="revisarSaldo">Revisar</button>
        </div>
      </div>

      <!-- Acesso -->
      <div class="bloco">
        <p class="bloco-titulo">Acesso</p>
        <button v-if="alvo.status !== 'ativo'" class="btn btn-ghost" @click="revisarVolta">Trazer de volta</button>
        <button class="btn btn-ghost" @click="revisarLink">Recuperar acesso</button>
        <button v-if="alvo.status === 'ativo' && alvo.id !== jogador.id" class="btn btn-ghost" @click="revisarHost">Passar o cargo de host</button>
      </div>
    </template>
  </div>

  <Teleport to="body">
    <div v-if="editor || revisao || link" class="fundo" @click.self="fechar">
      <!-- Confirmação -->
      <div v-if="revisao" class="folha glass" role="dialog" aria-modal="true">
        <h3 class="folha-titulo">{{ revisao.titulo }}</h3>
        <p v-if="revisao.aviso" class="dica text-muted">{{ revisao.aviso }}</p>
        <div v-for="l in revisao.linhas" :key="l.rotulo" class="comparacao">
          <p class="comp-rotulo">{{ l.rotulo }}</p>
          <p class="comp-antes"><small>Antes</small>{{ l.antes }}</p>
          <p class="comp-depois"><small>Depois</small>{{ l.depois }}</p>
        </div>
        <button class="btn btn-green" :disabled="enviando" @click="confirmar">{{ enviando ? 'Aplicando...' : 'Confirmar' }}</button>
        <button class="btn btn-ghost" @click="revisao = null">Voltar</button>
      </div>

      <!-- Link gerado -->
      <div v-else-if="link" class="folha glass" role="dialog" aria-modal="true">
        <h3 class="folha-titulo">Link de {{ link.nome }}</h3>
        <p class="dica text-muted">
          Envie só para {{ link.nome }}. Vale {{ link.minutos }} minutos e uma única vez. Quem confirmar passa a jogar
          como {{ link.nome }}, e o aparelho anterior é desconectado.
        </p>
        <input ref="campoLink" class="sem-icone mono link-campo" readonly :value="link.url" aria-label="Link de acesso" @focus="$event.target.select()" />
        <button class="btn btn-green" @click="copiar">{{ copiado ? 'Copiado!' : 'Copiar link' }}</button>
        <button class="btn btn-ghost" @click="fechar">Fechar</button>
      </div>

      <!-- Editor de imóvel -->
      <div v-else class="folha glass" role="dialog" aria-modal="true">
        <h3 class="folha-titulo">{{ posse ? posse.propriedade.nome : 'Dar um imóvel' }}</h3>
        <div v-if="editor.escolher" class="field">
          <label>Imóvel</label>
          <CampoSelecao :model-value="editor.propriedade_id" :opcoes="opcoesImoveis" rotulo="Imóvel" @change="escolherImovel" />
        </div>
        <template v-if="posse">
          <div class="field">
            <label>Dono</label>
            <CampoSelecao v-model="editor.jogador_id" :opcoes="opcoesDonos" rotulo="Dono" />
          </div>
          <p v-if="editor.jogador_id === null" class="dica text-muted">No banco, o imóvel fica sem casas e sem hipoteca.</p>
          <template v-else>
            <div v-if="posse.propriedade.tipo === 'rua'" class="field">
              <label>Casas</label>
              <div class="niveis">
                <button v-for="n in 6" :key="n" class="nivel" :class="{ active: editor.nivel === n - 1 }" @click="editor.nivel = n - 1">
                  {{ n === 6 ? 'Hotel' : n - 1 }}
                </button>
              </div>
            </div>
            <div class="toggle-row">
              <button class="toggle-btn" :class="{ active: !editor.hipotecada }" @click="editor.hipotecada = false">Sem hipoteca</button>
              <button class="toggle-btn" :class="{ active: editor.hipotecada }" @click="editor.hipotecada = true">Hipotecado</button>
            </div>
          </template>
          <button class="btn btn-green" :disabled="antesImovel === depoisImovel" @click="revisarImovel">Revisar</button>
        </template>
        <button class="btn btn-ghost" @click="fechar">Cancelar</button>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { ref, computed } from 'vue'
import { useJogadorStore } from '../stores/jogadorStore'
import { usePartidaStore } from '../stores/partidaStore'
import { useToastStore } from '../stores/toastStore'
import { api } from '../stores/api'
import CampoSelecao from './CampoSelecao.vue'

const props = defineProps({ salaId: { type: String, required: true } })
const jogador = useJogadorStore()
const partida = usePartidaStore()
const toast = useToastStore()

const STATUS = { ativo: 'na partida', falido: 'falido', expulso: 'fora da partida' }
const HOTEL = 5

const alvoId = ref('')
const sinal = ref(1)
const valorReais = ref('')
const editor = ref(null) // { propriedade_id, jogador_id, nivel, hipotecada, escolher }
const revisao = ref(null) // { titulo, aviso, linhas, acao, dados, depois }
const link = ref(null)
const campoLink = ref(null)
const copiado = ref(false)
const enviando = ref(false)

// ── Quem está dentro e fora ──
const todos = computed(() => {
  const dentro = partida.jogadores
  const fora = (partida.sala?.fora || []).filter(f => !dentro.some(j => j.id === f.id))
  return [...dentro, ...fora]
})
const grupos = computed(() => [
  { titulo: 'Na partida', itens: todos.value.filter(j => j.status === 'ativo') },
  { titulo: 'Falidos', itens: todos.value.filter(j => j.status === 'falido') },
  { titulo: 'Fora da partida', itens: todos.value.filter(j => j.status === 'expulso') },
].filter(g => g.itens.length))
const porId = (id) => todos.value.find(j => j.id === id)
const alvo = computed(() => porId(alvoId.value))
const imoveis = computed(() => partida.possesDe(alvoId.value))

// ── Textos ──
const dinheiro = (v) => `R$ ${(v / 100).toLocaleString('pt-BR', { minimumFractionDigits: v % 100 ? 2 : 0 })}`
const nivelDe = (p) => (p.tem_hotel ? HOTEL : p.num_casas)
const nomeDono = (id) => (id ? porId(id)?.nome || '?' : 'Banco')
function construcoes(nivel, hipotecada) {
  const partes = []
  if (nivel) partes.push(nivel === HOTEL ? 'hotel' : `${nivel} casa${nivel > 1 ? 's' : ''}`)
  if (hipotecada) partes.push('hipotecado')
  return partes.join(', ')
}
const descrever = (dono, nivel, hipotecada) => [nomeDono(dono), construcoes(nivel, hipotecada)].filter(Boolean).join(', ')

// ── Imóvel ──
const posse = computed(() => partida.posses.find(p => p.propriedade_id === editor.value?.propriedade_id))
const donosPossiveis = computed(() => todos.value.filter(j => j.status === 'ativo' || j.id === posse.value?.jogador_id))
const imoveisPorDono = computed(() => [null, ...todos.value.map(j => j.id)]
  .filter(id => id !== alvoId.value)
  .map(id => ({ titulo: nomeDono(id), itens: partida.posses.filter(p => p.jogador_id === id) }))
  .filter(g => g.itens.length))
const opcoesJogadores = computed(() => grupos.value.flatMap(g => g.itens.map(j => ({
  valor: j.id, texto: j.nome, detalhe: dinheiro(j.saldo), grupo: g.titulo,
}))))
const opcoesImoveis = computed(() => imoveisPorDono.value.flatMap(g => g.itens.map(p => ({
  valor: p.propriedade_id, texto: p.propriedade.nome, cor: p.propriedade.cor_hex, grupo: g.titulo,
}))))
const opcoesDonos = computed(() => [
  { valor: null, texto: 'Banco' },
  ...donosPossiveis.value.map(j => ({
    valor: j.id, texto: j.nome, detalhe: j.status === 'ativo' ? '' : STATUS[j.status],
  })),
])
const antesImovel = computed(() => posse.value && descrever(posse.value.jogador_id, nivelDe(posse.value), posse.value.hipotecada))
const depoisImovel = computed(() => {
  const e = editor.value
  return e && (e.jogador_id ? descrever(e.jogador_id, e.nivel, e.hipotecada) : 'Banco')
})

function editarImovel(p) {
  editor.value = { propriedade_id: p.propriedade_id, jogador_id: p.jogador_id, nivel: nivelDe(p), hipotecada: p.hipotecada }
}
function darImovel() {
  editor.value = { propriedade_id: '', jogador_id: alvoId.value, nivel: 0, hipotecada: false, escolher: true }
}
function escolherImovel(id) {
  const p = partida.posses.find(x => x.propriedade_id === id)
  Object.assign(editor.value, { propriedade_id: id, nivel: nivelDe(p), hipotecada: p.hipotecada })
}
function revisarImovel() {
  const { propriedade_id, jogador_id, nivel, hipotecada } = editor.value
  revisao.value = {
    titulo: 'Ajustar imóvel',
    linhas: [{ rotulo: posse.value.propriedade.nome, antes: antesImovel.value, depois: depoisImovel.value }],
    acao: 'propriedade',
    dados: { propriedade_id, jogador_id, nivel, hipotecada },
  }
}

// ── Saldo ──
function revisarSaldo() {
  const valor = sinal.value * Math.round(valorReais.value * 100)
  const depois = alvo.value.saldo + valor
  if (depois < 0) return toast.add(`${alvo.value.nome} só tem ${dinheiro(alvo.value.saldo)}`)
  revisao.value = {
    titulo: 'Ajustar saldo',
    linhas: [{ rotulo: alvo.value.nome, antes: dinheiro(alvo.value.saldo), depois: dinheiro(depois) }],
    acao: 'saldo',
    dados: { jogador_id: alvoId.value, valor },
    depois: () => { valorReais.value = '' },
  }
}

// ── Acesso ──
function revisarVolta() {
  revisao.value = {
    titulo: 'Trazer de volta',
    aviso: alvo.value.status === 'falido'
      ? 'Volta com o saldo atual. Se precisar, adicione dinheiro depois.'
      : 'Volta com o saldo e os imóveis que tinha. Para jogar de novo no celular, a pessoa também precisa do link de "Recuperar acesso".',
    linhas: [{ rotulo: alvo.value.nome, antes: STATUS[alvo.value.status], depois: STATUS.ativo }],
    acao: 'reativar',
    dados: { jogador_id: alvoId.value },
  }
}
function revisarHost() {
  revisao.value = {
    titulo: 'Passar o cargo de host',
    aviso: 'Você perde este painel. Só o novo host pode devolver o cargo.',
    linhas: [{ rotulo: 'Host da partida', antes: jogador.nome, depois: alvo.value.nome }],
    acao: 'host',
    dados: { jogador_id: alvoId.value },
  }
}
function revisarLink() {
  const { nome, status } = alvo.value
  revisao.value = {
    titulo: 'Recuperar acesso',
    aviso: `Gera um link para ${nome} jogar em outro aparelho. Um link anterior ainda não usado deixa de valer.`,
    linhas: [{
      rotulo: nome,
      antes: status === 'expulso' ? STATUS.expulso : 'no aparelho atual',
      depois: status === 'expulso' ? 'na partida, no aparelho que abrir o link' : 'só no aparelho que abrir o link',
    }],
    acao: 'recuperacao',
    dados: { jogador_id: alvoId.value },
    depois: ({ token, minutos }) => {
      copiado.value = false
      // Depois do # o navegador não envia ao servidor: o token não vai para os logs
      link.value = { nome, minutos, url: `${location.origin}/recuperar#${token}` }
    },
  }
}
async function copiar() {
  try {
    await navigator.clipboard.writeText(link.value.url)
    copiado.value = true
  } catch {
    campoLink.value?.select()
    toast.add('Não deu para copiar sozinho. Copie o link selecionado.')
  }
}

// ── Envio ──
async function confirmar() {
  const { acao, dados, depois } = revisao.value
  enviando.value = true
  try {
    const r = await api.post(`/salas/${props.salaId}/controle/${acao}`, { session_token: jogador.sessionToken, ...dados })
    fechar()
    depois?.(r)
  } catch (e) {
    toast.add(e.message)
  } finally {
    enviando.value = false
  }
}
function fechar() {
  editor.value = revisao.value = link.value = null
}
</script>

<style scoped>
.controle { padding: 18px; display: flex; flex-direction: column; gap: 14px; }
.dica { font-size: 12px; line-height: 1.5; }
.sem-icone { padding-left: 14px; }
select option, select optgroup { background: #0D1810; color: var(--text); }

.resumo { display: flex; align-items: center; justify-content: space-between; }
.resumo-saldo { font-size: 18px; font-weight: 700; }
.status { font-size: 11px; font-weight: 700; border-radius: 999px; padding: 4px 10px; background: var(--green-dim); color: var(--green); }
.st-falido { background: rgba(224,84,84,.1); color: var(--danger); }
.st-expulso { background: rgba(246,173,85,.12); color: var(--amber); }

.bloco { display: flex; flex-direction: column; gap: 8px; border-top: 1px solid var(--glass-br); padding-top: 12px; }
.bloco-titulo { font-size: 12px; font-weight: 700; color: var(--text-2); }
.imovel { display: flex; align-items: center; gap: 8px; min-height: 44px; padding: 8px 12px; background: rgba(255,255,255,.04); border: 1px solid rgba(255,255,255,.08); border-radius: 12px; color: var(--text); font-family: 'Manrope', sans-serif; font-size: 13px; text-align: left; cursor: pointer; }
.cor { width: 10px; height: 10px; border-radius: 3px; flex-shrink: 0; }
.imovel-nome { flex: 1; min-width: 0; font-weight: 600; }
.imovel-info { font-size: 11px; }
.imovel-acao { font-size: 11px; font-weight: 700; color: var(--green); }

.toggle-row { display: flex; gap: 4px; background: rgba(255,255,255,.04); border-radius: 10px; padding: 3px; }
.toggle-btn { flex: 1; min-height: 38px; border: none; background: none; border-radius: 8px; font-size: 12px; font-weight: 700; font-family: 'Manrope', sans-serif; color: var(--text-2); cursor: pointer; }
.toggle-btn.active { background: rgba(46,204,113,.15); color: var(--green); }
.linha { display: flex; gap: 8px; }
.linha input { flex: 1; min-width: 0; }
.btn-curto { width: auto; padding: 0 18px; }
.btn:disabled { opacity: .4; cursor: not-allowed; }

.niveis { display: grid; grid-template-columns: repeat(6, 1fr); gap: 6px; }
.nivel { min-height: 44px; background: rgba(255,255,255,.05); border: 1px solid rgba(255,255,255,.09); border-radius: 12px; color: var(--text-2); font-size: 13px; font-weight: 700; font-family: 'Manrope', sans-serif; cursor: pointer; }
.nivel.active { background: rgba(46,204,113,.15); border-color: rgba(46,204,113,.4); color: var(--green); }

.fundo { position: fixed; inset: 0; z-index: 80; background: rgba(0,0,0,.6); backdrop-filter: blur(4px); display: flex; align-items: flex-end; justify-content: center; }
.folha { width: 100%; max-width: 480px; max-height: 90dvh; overflow-y: auto; border-radius: 24px 24px 0 0; padding: 24px 20px 32px; display: flex; flex-direction: column; gap: 14px; }
.folha-titulo { font-size: 18px; font-weight: 800; }
.comparacao { display: flex; flex-direction: column; gap: 8px; background: rgba(255,255,255,.04); border-radius: 14px; padding: 14px; font-size: 14px; }
.comp-rotulo { font-weight: 700; }
.comp-antes, .comp-depois { display: flex; gap: 10px; }
.comparacao small { width: 48px; flex-shrink: 0; font-size: 12px; color: var(--text-2); }
.comp-antes { color: var(--text-2); }
.comp-depois { color: var(--green); font-weight: 700; }
.link-campo { font-size: 12px; }
</style>
