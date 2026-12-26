<template>
  <div class="page">
    <div class="wrap">
      <div class="brand">Rios<span>Bank</span></div>
      <div class="glass card">
        <h2 class="card-title">Voltar à partida</h2>
        <p v-if="carregando" class="texto text-muted">Conferindo o link...</p>
        <template v-else-if="convite">
          <p class="texto">Este link abre a conta de <strong>{{ convite.nome }}</strong> na partida <strong>{{ convite.sala }}</strong>.</p>
          <p class="texto text-muted">Confirme no aparelho e navegador que você vai usar para jogar. O aparelho anterior será desconectado.</p>
          <p v-if="jogador.sessionToken" class="texto text-amber">
            Este navegador já está como {{ jogador.nome }}. Ao confirmar, ele passa a jogar como {{ convite.nome }}.
          </p>
          <p v-if="erro" class="texto text-danger">{{ erro }}</p>
          <button class="btn btn-green" :disabled="enviando" @click="confirmar">
            {{ enviando ? 'Entrando...' : `Entrar como ${convite.nome}` }}
          </button>
        </template>
        <template v-else>
          <p class="texto text-danger">{{ erro }}</p>
          <a v-if="jogador.sessionToken" class="btn btn-green continuar" href="/">Continuar como {{ jogador.nome }}</a>
          <button class="btn btn-ghost" @click="ver">Tentar de novo</button>
        </template>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../stores/api'
import { useJogadorStore } from '../stores/jogadorStore'
import { abrirPartida } from '../stores/abrirPartida'

const route = useRoute()
const jogador = useJogadorStore()
const convite = ref(null)
const erro = ref('')
const carregando = ref(true)
const enviando = ref(false)

const token = () => route.hash.slice(1)

// Só mostra de quem é o link; quem o consome é o botão. Assim prévias de mensagem não o gastam.
async function ver() {
  carregando.value = true
  convite.value = null
  erro.value = ''
  try {
    if (!token()) throw new Error('Link incompleto. Peça outro ao host.')
    convite.value = await api.post('/recuperacao/ver', { token: token() })
  } catch (e) {
    erro.value = e.message
  } finally {
    carregando.value = false
  }
}

async function confirmar() {
  enviando.value = true
  erro.value = ''
  try {
    await abrirPartida(await api.post('/recuperacao/usar', { token: token() }))
  } catch (e) {
    erro.value = e.message
  } finally {
    enviando.value = false
  }
}

watch(() => route.hash, ver, { immediate: true })
</script>

<style scoped>
.page { min-height: 100dvh; display: flex; align-items: center; justify-content: center; padding: 32px 20px; position: relative; }
.wrap { width: 100%; max-width: 360px; display: flex; flex-direction: column; gap: 16px; position: relative; z-index: 1; }
.brand { font-size: 28px; font-weight: 800; text-align: center; }
.brand span { color: var(--green); }
.card { padding: 24px 20px; display: flex; flex-direction: column; gap: 14px; }
.card-title { font-size: 18px; font-weight: 800; }
.texto { font-size: 14px; line-height: 1.5; }
.btn:disabled { opacity: .5; }
.continuar { text-decoration: none; }
</style>
