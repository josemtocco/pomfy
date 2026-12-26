# Pomfy M3U — lista para SS IPTV (atualização automática a cada 6h)

Projeto que coleta **todo o catálogo de filmes** de https://pomfy.my/filmes,
resolve o **link HLS real** de cada título no player do site, **testa a
reprodução com ffmpeg**, e gera uma lista `pomfy.m3u` otimizada para SS IPTV.
Roda no GitHub Actions **a cada 3 horas** (os links do CDN valem 3h), mantendo
o estado entre execuções.

## O que ele faz em cada atualização

1. **Catálogo completo**: lê `https://pomfy.my/api/catalogo-movies` (todos os
   1.137 filmes cadastrados, sem paginação — a lista já vem inteira).
2. **Nome e categoria como no site**: busca título em pt-BR e gênero no TMDB
   (mesmas chaves públicas que o site usa no navegador), com rotação de chave
   em caso de limite de requisições.
3. **Link real do player**: para cada filme chama
   `https://pomfy.my/api/filme-data?id=ID` → obtém o código do player
   (`pomfy-cdn.shop/e/CODIGO`), executa o fluxo do player:
   atestado do dispositivo (ECDSA P-256) → captcha (PoW resolvido pelo
   `pow_solver.mjs` em Node) → playback → decifra o payload AES-256-GCM e
   extrai a URL `.m3u8` (HLS, com áudio e legendas em português).
4. **Teste de reprodução**: cada link é decodificado por ffmpeg
   (`-t 4`, vídeo + áudio). Só entra na lista o que toca de verdade.
5. **Estado persistente** (`data/estado.json`): mantém os canais ativos,
   remove os inativos (configurável com `--max-falhas N`, padrão 1) e
   acrescenta os novos encontrados.
6. **Gera `pomfy.m3u`** com:
   - `content-type="video"` (barra de progresso no SS IPTV)
   - `#EXTSIZE:medium` (botões médios)
   - `group-title` = categoria/gênero do site
   - `tvg-logo`, `tvg-name`, `tvg-id`
   - `#EXTVLCOPT:http-user-agent` e `#EXTVLCOPT:http-referrer` (o CDN exige)

## Arquivos

| Arquivo | Função |
|---|---|
| `coletor.py` | coletor assíncrono (aiohttp) + resolução + teste ffmpeg + geração da M3U |
| `pow_solver.mjs` | resolve o captcha PoW do player (Node.js) |
| `validar.py` | re-testa todos os links de uma M3U já gerada (`python validar.py pomfy.m3u`) |
| `data/estado.json` | estado entre atualizações (ativo/inativo, falhas, datas) |
| `data/relatorio.json` | resumo de cada execução |
| `.github/workflows/atualizar.yml` | agenda de 6h + publicação no GitHub Pages |
| `requirements.txt` | `aiohttp`, `cryptography` |

## Implantar no GitHub

1. Crie um repositório e envie todos os arquivos (mantendo a pasta
   `.github/workflows`).
2. Em **Settings → Pages**, escolha **Source: GitHub Actions**.
3. Em **Actions**, abra “Atualizar playlist M3U (Pomfy)” → **Run workflow**
   para a primeira execução (a partir daí roda sozinho a cada 3h).
   O workflow tenta habilitar o Pages automaticamente (`enablement: true`); se
   o repositório não permitir, ele **não falha** — a playlist continua sendo
   salva no repositório (`pomfy.m3u`). Nesse caso, use o link “raw” do arquivo
   ou ative o Pages manualmente em Settings → Pages → GitHub Actions.
4. A lista fica em `pomfy.m3u` no repositório e publicada no Pages
   (`https://SEU-USUARIO.github.io/SEU-REPO/pomfy.m3u`) — cole essa URL no
   SS IPTV.

## Rodar localmente

```bash
pip install -r requirements.txt
# precisa de ffmpeg e node instalados
python coletor.py                      # catálogo inteiro
python coletor.py --limite 5           # teste rápido com 5 filmes
python validar.py pomfy.m3u            # re-testa os links da lista
```

## Observações importantes

- **Validade dos links**: a URL do CDN carrega assinatura com `e=10800`
  (3 horas). Por isso a atualização roda a cada 3h (cron `0 */3 * * *`), para
  a lista estar sempre dentro da validade.
- **Desempenho**: o coletor usa concorrência separada para metadados (20),
  fluxo do player (10) e testes ffmpeg (16), cache de metadados em
  `data/meta.json` e reaproveita o código do player já conhecido. Medi
  20 filmes em 22s (~1,1 s/filme) → o catálogo completo (1.137 filmes) leva
  cerca de 20–25 min no runner do GitHub Actions (limite do job: 120 min).
- **Anti-bot do player**: o player exige captcha (PoW) e atestado de
  dispositivo. O projeto replica esse fluxo; se o site mudar, a resolução
  falha e o canal é marcado como inativo (não entra na lista).
- **Teste realizado**: execuções reais com 3, 8 e 20 filmes → 20/20 links
  resolvidos e tocando (ffmpeg decodificou vídeo 1080p H.264 + áudio AAC),
  com 8 categorias distintas.
