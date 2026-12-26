import router from '../router'
import { useJogadorStore } from './jogadorStore'
import { usePartidaStore } from './partidaStore'
import { useWsStore } from './wsStore'

// Recebe a resposta de entrar/reconectar/recuperar e leva o jogador à tela certa
export async function abrirPartida({ sala, jogador }) {
  const partida = usePartidaStore()
  useJogadorStore().setJogador(jogador)
  partida.setSala(sala)
  useWsStore().connect(sala.id, jogador.session_token)
  await Promise.all([
    partida.carregarPropriedades(sala.id),
    partida.carregarTransacoes(sala.id),
  ])
  let name = 'dashboard'
  if (sala.status === 'lobby') name = 'lobby'
  else if (jogador.status === 'falido') name = 'espectador'
  router.push({ name, params: { salaId: sala.id } })
}
