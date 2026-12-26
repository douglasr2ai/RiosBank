<template>
  <div ref="raiz" class="selecao" @keydown="tecla">
    <button
      type="button"
      class="sel-botao"
      :class="{ aberto }"
      role="combobox"
      aria-haspopup="listbox"
      :aria-expanded="aberto"
      :aria-controls="idLista"
      :aria-label="rotulo"
      :aria-activedescendant="aberto && foco >= 0 ? `${idLista}-${foco}` : undefined"
      @click="aberto ? fechar() : abrir()"
    >
      <span v-if="atual?.cor" class="sel-cor" :style="{ background: atual.cor }" />
      <span class="sel-texto" :class="{ vazio: !atual }">{{ atual?.texto ?? placeholder }}</span>
      <span v-if="atual?.detalhe" class="sel-detalhe mono">{{ atual.detalhe }}</span>
      <svg class="sel-seta" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
        <polyline points="6 9 12 15 18 9"/>
      </svg>
    </button>

    <div v-if="aberto" :id="idLista" ref="lista" class="sel-lista" role="listbox" :aria-label="rotulo">
      <template v-for="(o, i) in opcoes" :key="String(o.valor)">
        <p v-if="o.grupo && o.grupo !== opcoes[i - 1]?.grupo" class="sel-grupo" role="presentation">{{ o.grupo }}</p>
        <div
          :id="`${idLista}-${i}`"
          class="sel-opcao"
          :class="{ marcada: o.valor === modelValue, foco: i === foco }"
          role="option"
          :aria-selected="o.valor === modelValue"
          @click="escolher(o)"
          @pointermove="foco = i"
        >
          <span v-if="o.cor" class="sel-cor" :style="{ background: o.cor }" />
          <span class="sel-texto">{{ o.texto }}</span>
          <span v-if="o.detalhe" class="sel-detalhe mono">{{ o.detalhe }}</span>
        </div>
      </template>
      <p v-if="!opcoes.length" class="sel-grupo">Nenhuma opção</p>
    </div>
  </div>
</template>

<script>
let proximoId = 0
</script>

<script setup>
import { ref, computed, nextTick, onMounted, onUnmounted } from 'vue'

// opcoes: [{ valor, texto, detalhe?, cor?, grupo? }], com as do mesmo grupo em sequência
const props = defineProps({
  modelValue: { type: [String, Number, null], default: '' },
  opcoes: { type: Array, required: true },
  placeholder: { type: String, default: 'Selecione' },
  rotulo: { type: String, required: true },
})
const emit = defineEmits(['update:modelValue', 'change'])

const idLista = `selecao-${++proximoId}`
const raiz = ref(null)
const lista = ref(null)
const aberto = ref(false)
const foco = ref(-1)
const atual = computed(() => props.opcoes.find(o => o.valor === props.modelValue))

async function mostrarFoco() {
  await nextTick()
  lista.value?.querySelector('.foco')?.scrollIntoView({ block: 'nearest' })
}

async function abrir() {
  foco.value = Math.max(0, props.opcoes.findIndex(o => o.valor === props.modelValue))
  aberto.value = true
  await nextTick()
  lista.value?.scrollIntoView({ block: 'nearest' })
  mostrarFoco()
}

function fechar() { aberto.value = false }

function escolher(o) {
  fechar()
  if (!o || o.valor === props.modelValue) return
  emit('update:modelValue', o.valor)
  emit('change', o.valor)
}

function tecla(e) {
  if (e.key === 'Tab') return fechar()
  if (e.key === 'Escape' && aberto.value) {
    e.stopPropagation()
    return fechar()
  }
  if (!['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(e.key)) return
  e.preventDefault()
  if (!aberto.value) return abrir()
  if (e.key === 'Enter' || e.key === ' ') return escolher(props.opcoes[foco.value])
  foco.value = Math.min(props.opcoes.length - 1, Math.max(0, foco.value + (e.key === 'ArrowDown' ? 1 : -1)))
  mostrarFoco()
}

// No click, não no pointerdown: fechar antes move a folha e o toque cairia em outro lugar
function cliqueFora(e) {
  if (!raiz.value?.contains(e.target)) fechar()
}
onMounted(() => document.addEventListener('click', cliqueFora))
onUnmounted(() => document.removeEventListener('click', cliqueFora))
</script>

<style scoped>
.selecao { flex-shrink: 0; min-width: 0; }
.sel-botao {
  width: 100%; display: flex; align-items: center; gap: 10px;
  background: rgba(255, 255, 255, .04);
  border: 1px solid rgba(255, 255, 255, .08);
  border-radius: var(--radius-sm);
  padding: 13px 14px;
  font: 500 14px 'Manrope', sans-serif;
  color: var(--text); text-align: left; cursor: pointer; outline: none;
  transition: border-color .2s, background .2s;
}
.sel-botao:focus-visible, .sel-botao.aberto {
  border-color: rgba(46, 204, 113, .45);
  background: rgba(46, 204, 113, .05);
  box-shadow: 0 0 0 3px rgba(46, 204, 113, .08);
}
.sel-texto { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sel-texto.vazio { color: var(--text-2); }
.sel-detalhe { font-size: 12px; color: var(--text-2); white-space: nowrap; }
.sel-cor { width: 10px; height: 10px; border-radius: 3px; flex-shrink: 0; }
.sel-seta { width: 16px; height: 16px; flex-shrink: 0; color: var(--text-2); transition: transform .2s; }
.aberto .sel-seta { transform: rotate(180deg); color: var(--green); }

/* Abre no fluxo da página, para não ser cortada pelas folhas com rolagem */
.sel-lista {
  margin-top: 6px; padding: 6px;
  max-height: 232px; overflow-y: auto; overscroll-behavior: contain;
  background: #0D1A10;
  border: 1px solid rgba(46, 204, 113, .22);
  border-radius: var(--radius-sm);
  box-shadow: 0 8px 24px rgba(0, 0, 0, .4);
  scrollbar-width: thin; scrollbar-color: rgba(46, 204, 113, .3) transparent;
}
.sel-grupo {
  padding: 8px 10px 4px;
  font-size: 11px; font-weight: 700; color: var(--text-2);
}
.sel-opcao {
  display: flex; align-items: center; gap: 10px;
  min-height: 44px; padding: 8px 10px; border-radius: 8px;
  font-size: 14px; font-weight: 500; cursor: pointer;
}
.sel-opcao.foco { background: rgba(255, 255, 255, .06); }
.sel-opcao.marcada { background: var(--green-dim); color: var(--green); font-weight: 700; }
</style>
