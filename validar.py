#!/usr/bin/env python3
"""Testa com ffmpeg todos os links de uma lista M3U (uso: python validar.py pomfy.m3u)."""
import asyncio, sys
from pathlib import Path
import aiohttp

UA = "VLC/3.0.20 LibVLC/3.0.20"

async def testa(sess, url):
    cmd = ["ffmpeg", "-hide_banner", "-v", "error", "-user_agent", UA,
           "-headers", "Referer: https://pomfy.my/\r\n", "-i", url, "-t", "4",
           "-map", "0:v:0?", "-map", "0:a:0?", "-f", "null", "-"]
    p = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.DEVNULL,
                                             stderr=asyncio.subprocess.PIPE)
    try:
        await asyncio.wait_for(p.communicate(), 90)
        return p.returncode == 0
    except Exception:
        p.kill(); return False

async def main(path):
    linhas = Path(path).read_text(encoding="utf-8").splitlines()
    itens, nome = [], ""
    for l in linhas:
        if l.startswith("#EXTINF"):
            nome = l.split(",", 1)[-1]
        elif l.startswith("http"):
            itens.append((nome, l))
    sem = asyncio.Semaphore(4)
    async def um(n, u):
        async with sem:
            return n, await testa(None, u)
    async with aiohttp.ClientSession() as sess:
        res = await asyncio.gather(*[um(n, u) for n, u in itens])
    ok = [n for n, o in res if o]
    print(f"testados={len(res)} tocando={len(ok)} falhas={len(res)-len(ok)}")
    for n, o in res:
        if not o: print("FALHA:", n)
    return 0 if ok else 1

if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "pomfy.m3u")))
