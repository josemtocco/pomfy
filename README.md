# Pomfy M3U — lista para SS IPTV / VLC (atualização automática a cada 3h)

Projeto que coleta **todo o catálogo de filmes** de https://pomfy.my/filmes,
resolve o **link HLS real** de cada título no player do site, **testa a
reprodução com ffmpeg** e gera as listas M3U. Roda no GitHub Actions a cada
3 horas e mantém o estado entre execuções.

## ⚠️ Por que a lista do GitHub não toca no seu VLC

O CDN do Pomfy (SprintCDN) **amarra o link HLS ao IP de quem pediu o playback**.
O link gerado no GitHub Actions (IP do runner) ou em outra máquina devolve
**404** quando aberto no seu VLC — não é erro da lista, é o bloqueio do CDN.
O próprio player do site só toca porque pede o link na hora, do IP do usuário.

**Solução:** o `relay.py` roda na sua rede. Ele pede o link usando o **seu IP**
(o mesmo do VLC/SS IPTV) e redireciona (302) para o stream.

## Como assistir

```bash
pip install -r requirements.txt      # precisa de Node.js (captcha) e ffmpeg
git clone <seu-repo> && cd <seu-repo> # o repo já tem data/estado.json

# 1) Modo servidor (recomendado — link sempre fresco)
python relay.py                       # http://127.0.0.1:8765/lista.m3u
python relay.py --host 0.0.0.0        # libera para a TV na mesma rede: http://IP-DO-PC:8765/lista.m3u

# 2) Modo "uma vez" (gera M3U com links diretos, válidos ~3h, amarrados ao seu IP)
python relay.py --gerar lista_local.m3u
python relay.py --gerar lista_local.m3u --limite 50
```

- **VLC (no PC):** Abrir fluxo de rede → `http://127.0.0.1:8765/lista.m3u`
- **SS IPTV (TV):** adicionar `http://IP-DO-PC:8765/lista.m3u` (use `--host 0.0.0.0`)
- **Lista estática:** abra `lista_local.m3u` gerada pelo modo 2 (vale ~3h; rode de novo depois).

## O que o GitHub Actions faz a cada 3 horas

1. Lê o catálogo completo (`/api/catalogo-movies` — 1.137 filmes).
2. Busca nome, gênero e capa (TMDB pt-BR, com cache em `data/meta.json`).
3. Obtém o código do player de cada filme (`/api/filme-data?id=`).
4. Resolve o link HLS (atestado ECDSA + captcha PoW + playback + AES-256-GCM)
   e testa a reprodução com ffmpeg.
5. Atualiza `data/estado.json`: mantém ativos, remove inativos
   (`--max-falhas N`, padrão 1), acrescenta novos.
6. Gera `pomfy.m3u` (links diretos do CDN) e `pomfy_relay.m3u` (links
   `http://127.0.0.1:8765/play/ID` para usar com o `relay.py`).

## Arquivos

| Arquivo | Função |
|---|---|
| `coletor.py` | coletor assíncrono + resolução + teste ffmpeg + geração das M3U |
| `relay.py` | resolvedor local: pede o link com o SEU IP e redireciona VLC/SS IPTV |
| `pow_solver.mjs` | resolve o captcha PoW do player (Node.js) |
| `validar.py` | re-testa os links de uma M3U (`python validar.py lista.m3u`) |
| `data/estado.json` | estado entre atualizações (código, ativo, falhas, datas) |
| `data/meta.json` | cache de nome/gênero/capa |
| `.github/workflows/atualizar.yml` | agenda de 3h + Pages (com `enablement` e `continue-on-error`) |

## Implantar no GitHub

1. Envie os arquivos (mantendo `.github/workflows`).
2. **Settings → Pages → Source: GitHub Actions** (o workflow também tenta
   habilitar sozinho com `enablement: true`; se falhar, não derruba o job).
3. **Actions → Atualizar playlist M3U (Pomfy) → Run workflow** (depois roda
   sozinho a cada 3h).
4. Para assistir, clone o repo (ou baixe `data/estado.json`) e rode o
   `relay.py` na sua rede.

## Parâmetros úteis

```bash
python coletor.py --limite 5 --concorrencia 20 --ffmpeg-conc 16
python coletor.py --max-falhas 3     # só remove após 3 atualizações falhando
python validar.py pomfy.m3u
```

## Observações

- **Validade do link:** a URL do CDN tem assinatura de 3h (`e=10800`), por isso
  a atualização é a cada 3h e o relay renova o link a cada ~1h de cache.
- **Desempenho:** 20 filmes em 22s (~1,1 s/filme) → catálogo completo em
  ~20–25 min no runner (limite do job: 120 min).
- **Teste realizado:** 3, 8 e 20 filmes → todos resolvidos e tocando no
  ffmpeg (1080p H.264 + AAC); relay testado de ponta a ponta (302 → m3u8 → OK).
