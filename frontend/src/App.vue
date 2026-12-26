<template>
  <div>
    <div class="bg-glow" />
    <div class="bg-noise" />
    <RouterView />
    <AprovacaoModal
      v-if="partida.aprovacaoPendente"
      :key="partida.aprovacaoPendente.transacao_id"
    />
    <LeilaoOverlay v-if="partida.leilaoAtivo" />
    <InsolvenciaModal />
    <FalidoOverlay />
    <ToastContainer />
  </div>
</template>

<script setup>
import { onMounted } from 'vue'
import { RouterView, useRouter } from 'vue-router'
import { useJogadorStore } from './stores/jogadorStore'
import { usePartidaStore } from './stores/partidaStore'
import { useWsStore } from './stores/wsStore'
import { abrirPartida } from './stores/abrirPartida'
import AprovacaoModal from './components/AprovacaoModal.vue'
import LeilaoOverlay from './components/LeilaoOverlay.vue'
import InsolvenciaModal from './components/InsolvenciaModal.vue'
import FalidoOverlay from './components/FalidoOverlay.vue'
import ToastContainer from './components/ToastContainer.vue'

const router = useRouter()
const jogador = useJogadorStore()
const partida = usePartidaStore()
const ws = useWsStore()

onMounted(async () => {
  await router.isReady()
  // O link de acesso precisa abrir mesmo se este aparelho já tiver uma sessão
  if (router.currentRoute.value.name === 'recuperar') return
  if (jogador.sessionToken) {
    let result = await jogador.reconnect()
    while (result === null && !ws.connected) {
      await new Promise(r => setTimeout(r, 3000))
      result = await jogador.reconnect()
    }
    if (result) await abrirPartida(result)
  }
})
</script>
