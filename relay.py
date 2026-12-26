#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pomfy — resolvedor LOCAL.

O CDN do Pomfy amarra o link HLS ao IP de quem pediu o playback. Por isso um
link gerado no GitHub Actions (ou em outra rede) dá 404 no seu VLC.
Este script resolve o link usando o SEU IP (o mesmo do VLC/SS IPTV) e
redireciona (302) para o stream.

Modos de uso:
  python relay.py                      # servidor em http://127.0.0.1:8765
  python relay.py --host 0.0.0.0       # libera para a TV na mesma rede local
  python relay.py --gerar lista_local.m3u [--limite N]
                                       # gera M3U com links diretos (valem ~3h)

No VLC: abra http://127.0.0.1:8765/lista.m3u
No SS IPTV: adicione a URL acima (ou http://IP-DO-PC:8765/lista.m3u com --host 0.0.0.0)
"""
import argparse
import asyncio
import json
import time
from pathlib import Path

import aiohttp
from aiohttp import web

import coletor as C

AQUI = Path(__file__).resolve().parent


class Relay:
    def __init__(self, estado_path: Path, ttl: int = 3600):
        self.estado_path = Path(estado_path)
        self.estado = json.loads(self.estado_path.read_text(encoding="utf-8"))
        self.ttl = ttl
        self.cache = {}
        self.coletor = C.Coletor(concorrencia=4, ffmpeg_conc=2)
        self._sess = None

    async def sessao(self) -> aiohttp.ClientSession:
        if self._sess is None or self._sess.closed:
            self._sess = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=60),
                headers={"User-Agent": C.UA})
        return self._sess

    async def url_do_filme(self, mid: str) -> str:
        c = self.cache.get(mid)
        if c and c[1] > time.time():
            return c[0]
        item = self.estado["canais"].get(str(mid))
        if not item:
            return ""
        sess = await self.sessao()
        code = item.get("codigo") or ""
        url = ""
        if code:
            url = await self.coletor.resolver_stream(sess, code)
        if not url:
            code = await self.coletor.codigo_player(sess, int(mid))
            if code:
                url = await self.coletor.resolver_stream(sess, code)
        if url:
            self.cache[mid] = (url, time.time() + self.ttl)
        return url

    async def play(self, request: web.Request):
        mid = request.match_info["id"]
        try:
            url = await self.url_do_filme(mid)
        except Exception:
            url = ""
        if not url:
            return web.Response(status=404, text="link indisponivel")
        raise web.HTTPFound(url)

    async def lista(self, request: web.Request):
        host = request.host
        linhas = ["#EXTM3U"]
        for k, v in sorted(self.estado["canais"].items(),
                           key=lambda kv: (kv[1].get("categoria", ""), kv[1].get("nome", ""))):
            nome = C._limpar(v.get("nome", ""))
            cat = C._limpar(v.get("categoria", "Filmes"))
            linhas.append(
                f'#EXTINF:-1 tvg-id="tmdb-{k}" tvg-name="{nome}" tvg-logo="{v.get("logo", "")}" '
                f'group-title="{cat}" content-type="video",{nome}')
            linhas.append("#EXTSIZE:medium")
            linhas.append(f"http://{host}/play/{k}")
        corpo = "\n".join(linhas) + "\n"
        return web.Response(text=corpo, headers={"Content-Type": "audio/x-mpegurl"})

    async def index(self, request: web.Request):
        host = request.host
        html = (
            "<!doctype html><meta charset='utf-8'><title>Pomfy relay</title>"
            "<h1>Pomfy relay</h1>"
            f"<p>Lista: <a href='http://{host}/lista.m3u'>http://{host}/lista.m3u</a></p>"
            f"<p>Filmes: {len(self.estado['canais'])}</p>")
        return web.Response(text=html, content_type="text/html")


def gerar_lista_local(estado_path: Path, saida: Path, limite: int = 0):
    estado = json.loads(Path(estado_path).read_text(encoding="utf-8"))
    itens = [v for v in estado["canais"].values() if v.get("codigo")]
    if limite:
        itens = itens[:limite]

    async def run():
        c = C.Coletor(concorrencia=8, ffmpeg_conc=4)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60),
                                         headers={"User-Agent": C.UA}) as sess:
            sem = asyncio.Semaphore(6)
            out = []

            async def um(v):
                async with sem:
                    url = await c.resolver_stream(sess, v["codigo"])
                    if not url:
                        return None
                    return {**v, "url": url, "ativo": True}

            res = await asyncio.gather(*[um(v) for v in itens], return_exceptions=True)
            for r in res:
                if isinstance(r, dict) and r.get("url"):
                    out.append(r)
        return out

    ativos = asyncio.run(run())
    C.gerar_m3u(ativos, Path(saida))
    print(f"lista gerada: {saida} ({len(ativos)} filmes)")


def main():
    ap = argparse.ArgumentParser(description="Pomfy relay local")
    ap.add_argument("--porta", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--estado", default=str(AQUI / "data" / "estado.json"))
    ap.add_argument("--gerar", default="", help="gera uma M3U local com links diretos e sai")
    ap.add_argument("--limite", type=int, default=0)
    a = ap.parse_args()
    if a.gerar:
        gerar_lista_local(Path(a.estado), Path(a.gerar), a.limite)
        return
    relay = Relay(Path(a.estado))
    app = web.Application()
    app.router.add_get("/", relay.index)
    app.router.add_get("/lista.m3u", relay.lista)
    app.router.add_get("/play/{id}", relay.play)
    print(f"Relay Pomfy em http://{a.host}:{a.porta}/lista.m3u")
    web.run_app(app, host=a.host, port=a.porta, print=None)


if __name__ == "__main__":
    main()
