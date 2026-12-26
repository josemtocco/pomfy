#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pomfy -> M3U (SS IPTV)
Coleta todo o catálogo de filmes de https://pomfy.my/filmes, resolve o link
HLS real de cada título pelo player (pomfy-cdn.shop), testa a reprodução com
ffmpeg, mantém estado entre atualizações (mantém ativos, remove inativos,
acrescenta novos) e gera a lista M3U otimizada para SS IPTV.
"""
import argparse
import asyncio
import base64
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import aiohttp
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

AQUI = Path(__file__).resolve().parent
POW_SOLVER = AQUI / "pow_solver.mjs"

BASE_SITE = "https://pomfy.my"
BASE_PLAYER = "https://pomfy-cdn.shop"
TMDB = "https://api.themoviedb.org/3"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
UA_VLC = "VLC/3.0.20 LibVLC/3.0.20"

# Chaves públicas do TMDB que o próprio site usa no navegador (rotação em 429)
TMDB_KEYS = [
    "fb7bb23f03b6994dafc674c074d01761", "e55425032d3d0f371fc776f302e7c09b",
    "8301a21598f8b45668d5711a814f01f6", "8cf43ad9c085135b9479ad5cf6bbcbda",
    "da63548086e399ffc910fbc08526df05", "13e53ff644a8bd4ba37b3e1044ad24f3",
    "269890f657dddf4635473cf4cf456576", "a2f888b27315e62e471b2d587048f32e",
    "8476a7ab80ad76f0936744df0430e67c", "5622cafbfe8f8cfe358a29c53e19bba0",
    "ae4bd1b6fce2a5648671bfc171d15ba4", "257654f35e3dff105574f97fb4b97035",
    "2f4038e83265214a0dcd6ec2eb3276f5", "9e43f45f94705cc8e1d5a0400d19a7b7",
    "af6887753365e14160254ac7f4345dd2", "06f10fc8741a672af455421c239a1ffc",
    "09ad8ace66eec34302943272db0e8d2c",
]


def agora_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def b64u_enc(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def b64u_dec(s: str) -> bytes:
    s = s.strip()
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def cabecalhos_player() -> dict:
    return {
        "User-Agent": UA,
        "Accept": "*/*",
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
        "Content-Type": "application/json",
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "cross-site",
        "X-Embed-Origin": "https://pomfy.my",
        "X-Embed-Referer": "https://pomfy.my/",
        "X-Embed-Parent": "https://pomfy.my",
        "Origin": "https://pomfy.my",
        "Referer": "https://pomfy-cdn.shop/",
    }


def decifrar_playback(pb: dict) -> dict:
    """Decifra o payload AES-256-GCM devolvido pelo player."""
    parts = pb.get("key_parts") or []
    ver = str(pb.get("version") or "").strip()
    if ver.isdigit():
        r = int(ver)
        sel = [parts[i - 1] for i in (r, 31 - r) if 1 <= i <= len(parts)]
        if sel:
            parts = sel
    chave = b"".join(b64u_dec(p) for p in parts)
    return json.loads(AESGCM(chave).decrypt(b64u_dec(pb["iv"]), b64u_dec(pb["payload"]), None))


def escolher_fonte(sources: list) -> str:
    """Prefere HLS (m3u8) de maior bitrate; senão o primeiro com URL."""
    hls = [s for s in sources if "mpegurl" in (s.get("mime_type") or "").lower()
           or ".m3u8" in (s.get("url") or "")]
    if hls:
        hls.sort(key=lambda s: (s.get("bitrate_kbps") or 0), reverse=True)
        return hls[0]["url"]
    for s in sources:
        if s.get("url"):
            return s["url"]
    return ""


class Coletor:
    def __init__(self, limite: int = 0, concorrencia: int = 20, max_falhas: int = 1,
                 ffmpeg_conc: int = 16):
        self.limite = limite
        self.sem = asyncio.Semaphore(concorrencia)                 # metadados / filme-data
        self.sem_resolver = asyncio.Semaphore(max(2, concorrencia // 2))  # player (captcha/playback)
        self.sem_ffmpeg = asyncio.Semaphore(ffmpeg_conc)           # teste de reprodução
        self.max_falhas = max_falhas
        self._feitos = 0
        self._key_idx = 0
        self._fp = None
        self._fp_lock = asyncio.Lock()
        self.gen_cat = None
        self.gen_cache = {}
        self.stats = {"catalogo": 0, "novos": 0, "ativos": 0, "inativos": 0,
                      "removidos": 0, "falhas_resolucao": 0, "falhas_reproducao": 0}

    # ---------------- catálogo ----------------
    async def catalogo(self, sess) -> list:
        async with sess.get(f"{BASE_SITE}/api/catalogo-movies") as r:
            r.raise_for_status()
            d = await r.json()
        ids = [int(e["id"]) for e in d.get("entries", []) if e.get("id")]
        return ids

    async def generos(self, sess) -> dict:
        if self.gen_cache:
            return self.gen_cache
        for i in range(len(TMDB_KEYS)):
            k = TMDB_KEYS[(self._key_idx + i) % len(TMDB_KEYS)]
            try:
                async with sess.get(f"{TMDB}/genre/movie/list",
                                    params={"api_key": k, "language": "pt-BR"}) as r:
                    if r.status == 200:
                        d = await r.json()
                        self.gen_cache = {g["id"]: g["name"] for g in d.get("genres", [])}
                        return self.gen_cache
                    if r.status == 429:
                        continue
            except Exception:
                continue
        return {}

    async def tmdb_filme(self, sess, mid: int) -> dict:
        for i in range(len(TMDB_KEYS)):
            k = TMDB_KEYS[(self._key_idx + i) % len(TMDB_KEYS)]
            try:
                async with sess.get(f"{TMDB}/movie/{mid}",
                                    params={"api_key": k, "language": "pt-BR"}) as r:
                    if r.status == 200:
                        return await r.json()
                    if r.status == 429:
                        self._key_idx = (self._key_idx + i + 1) % len(TMDB_KEYS)
                        await asyncio.sleep(0.5)
                        continue
                    if r.status == 404:
                        return {}
            except Exception:
                await asyncio.sleep(0.3)
        return {}

    async def codigo_player(self, sess, mid: int) -> str:
        try:
            async with sess.get(f"{BASE_SITE}/api/filme-data", params={"id": mid},
                                headers={"Referer": f"{BASE_SITE}/filme/{mid}"}) as r:
                if r.status != 200:
                    return ""
                d = await r.json()
            url = (d.get("playerUrl") or "").rstrip("/")
            if "/e/" in url:
                return url.split("/e/")[-1]
        except Exception:
            pass
        return ""

    # ---------------- atestado (fingerprint) ----------------
    async def atestar(self, sess) -> dict:
        chave = ec.generate_private_key(ec.SECP256R1())
        pub = chave.public_key().public_numbers()
        jwk = {"kty": "EC", "crv": "P-256",
               "x": b64u_enc(pub.x.to_bytes(32, "big")),
               "y": b64u_enc(pub.y.to_bytes(32, "big")), "ext": True}
        async with sess.post(f"{BASE_PLAYER}/api/videos/access/challenge",
                             headers=cabecalhos_player()) as r:
            r.raise_for_status()
            ch = await r.json()
        der = chave.sign(ch["nonce"].encode(), ec.ECDSA(hashes.SHA256()))
        rr, ss = decode_dss_signature(der)
        sig = rr.to_bytes(32, "big") + ss.to_bytes(32, "big")
        client = {
            "user_agent": UA, "languages": ["pt-BR", "pt", "en"],
            "timezone": "America/Sao_Paulo", "hardware_concurrency": 8,
            "screen_width": 1920, "screen_height": 1080, "color_depth": 24,
            "pixel_ratio": 1, "touch_points": 0, "platform": "Win32",
            "webgl_vendor": "Google Inc. (Intel)",
            "webgl_renderer": "ANGLE (Intel, Intel(R) UHD Graphics 620 Direct3D11 vs_5_0 ps_5_0, D3D11)",
            "extra": {"vendor": "Google Inc.", "appVersion": UA.replace("Mozilla/", "")},
            "environment": {"wd": "missing", "gl": 0, "pt": 0, "pf": "Win32",
                            "ow": 1920, "oh": 1080, "av": True, "sc": True,
                            "wk": {"ua": UA, "pf": "Win32"}},
        }
        corpo = {"viewer_id": "", "device_id": "", "challenge_id": ch["challenge_id"],
                 "nonce": ch["nonce"], "signature": b64u_enc(sig), "public_key": jwk,
                 "client": client, "storage": {}, "attributes": {"entropy": "low"}}
        async with sess.post(f"{BASE_PLAYER}/api/videos/access/attest",
                             headers=cabecalhos_player(), json=corpo) as r:
            r.raise_for_status()
            att = await r.json()
        return {"token": att["token"], "viewer_id": att["viewer_id"],
                "device_id": att["device_id"], "confidence": att.get("confidence", 0),
                "_exp": time.time() + 240}

    async def fingerprint(self, sess) -> dict:
        async with self._fp_lock:
            if self._fp and self._fp.get("_exp", 0) > time.time():
                return self._fp
            self._fp = await self.estar_fingerprint(sess)
            return self._fp

    async def fingerprint(self, sess) -> dict:
        async with self._fp_lock:
            if self._fp and self._fp.get("_exp", 0) > time.time():
                return self._fp
            ultimo = None
            for tentativa in range(3):
                try:
                    self._fp = await self.atestar(sess)
                    return self._fp
                except Exception as e:
                    ultimo = e
                    await asyncio.sleep(1 + tentativa)
            raise RuntimeError(f"nao foi possivel obter atestado do player: {ultimo}")

    # ---------------- PoW (Node) ----------------
    async def resolver_pow(self, nonce: str, dificuldade: int) -> str:
        proc = await asyncio.create_subprocess_exec(
            "node", str(POW_SOLVER), nonce, str(dificuldade),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(), timeout=60)
        if proc.returncode != 0:
            raise RuntimeError("pow falhou: " + err.decode()[:200])
        return json.loads(out.decode())["solution"]

    # ---------------- resolução do stream ----------------
    async def resolver_stream(self, sess, code: str) -> str:
        H = cabecalhos_player()
        try:
            async with sess.get(f"{BASE_PLAYER}/api/videos/{code}/embed/settings",
                                headers=H) as r:
                if r.status != 200:
                    return ""
                st = await r.json()
        except Exception:
            return ""
        token_captcha = ""
        if st.get("captcha_required"):
            try:
                async with sess.post(f"{BASE_PLAYER}/api/videos/{code}/embed/captcha",
                                     headers=H, json={}) as r:
                    if r.status != 200:
                        return ""
                    cap = await r.json()
                sol = await self.resolver_pow(cap["pow_nonce"], int(cap["pow_difficulty"]))
                async with sess.post(f"{BASE_PLAYER}/api/videos/{code}/embed/captcha/verify",
                                     headers=H,
                                     json={"pow_token": cap["pow_token"], "solution": sol}) as r:
                    if r.status != 200:
                        return ""
                    ver = await r.json()
                token_captcha = ver.get("token") or ""
                if not token_captcha:
                    return ""
            except Exception:
                return ""
        fp = await self.fingerprint(sess)
        hh = dict(H)
        if token_captcha:
            hh["X-Captcha-Token"] = token_captcha
        corpo = {"fingerprint": {"token": fp["token"], "viewer_id": fp["viewer_id"],
                                 "device_id": fp["device_id"],
                                 "confidence": fp.get("confidence", 0)}}
        try:
            async with sess.post(f"{BASE_PLAYER}/api/videos/{code}/embed/playback",
                                 headers=hh, json=corpo) as r:
                if r.status != 200:
                    return ""
                pb = await r.json()
            dados = decifrar_playback(pb.get("playback") or {})
            return escolher_fonte(dados.get("sources") or [])
        except Exception:
            return ""

    # ---------------- teste real de reprodução ----------------
    async def toca(self, url: str) -> bool:
        cmd = ["ffmpeg", "-hide_banner", "-v", "error", "-user_agent", UA_VLC,
               "-headers", "Referer: https://pomfy.my/\r\n",
               "-probesize", "2000000", "-analyzeduration", "2000000",
               "-i", url, "-t", "2", "-map", "0:v:0?", "-map", "0:a:0?",
               "-f", "null", "-"]
        async with self.sem_ffmpeg:
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd, stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE)
                _, err = await asyncio.wait_for(proc.communicate(), timeout=60)
                return proc.returncode == 0
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
                return False

    # ---------------- pipeline de um filme ----------------
    async def meta(self, sess, mid: int, cache: dict) -> dict:
        m = cache.get(str(mid))
        if m and m.get("nome"):
            return m
        info = await self.tmdb_filme(sess, mid)
        nome = (info.get("title") or info.get("name") or "").strip() or f"Filme {mid}"
        gens = info.get("genres") or []
        cat = gens[0]["name"] if gens else "Filmes"
        logo = ""
        if info.get("poster_path"):
            logo = f"https://image.tmdb.org/t/p/w500{info['poster_path']}"
        m = {"nome": nome, "categoria": cat, "logo": logo}
        cache[str(mid)] = m
        return m

    async def _tentar_resolver(self, sess, code: str) -> str:
        for t in range(2):
            async with self.sem_resolver:
                url = await self.resolver_stream(sess, code)
            if url:
                return url
            await asyncio.sleep(0.8 + t)
        return ""

    async def processar(self, sess, mid: int, estado: dict, meta_cache: dict) -> dict:
        async with self.sem:
            m = await self.meta(sess, mid, meta_cache)
        antigo = estado["canais"].get(str(mid)) or {}
        code = antigo.get("codigo") or ""
        if not code:
            async with self.sem:
                code = await self.codigo_player(sess, mid)
        url = await self._tentar_resolver(sess, code) if code else ""
        if not url:
            # código pode ter mudado no site: confere de novo o filme-data
            async with self.sem:
                novo = await self.codigo_player(sess, mid)
            if novo and novo != code:
                code = novo
                url = await self._tentar_resolver(sess, code)
        ok = False
        if url:
            ok = await self.toca(url)
        agora = agora_iso()
        item = {
            "id": mid, "nome": m["nome"], "categoria": m["categoria"], "logo": m["logo"],
            "codigo": code, "url": url if ok else (antigo.get("url") or ""),
            "ativo": bool(ok),
            "primeiro_visto": antigo.get("primeiro_visto") or agora,
            "ultimo_ok": agora if ok else antigo.get("ultimo_ok", ""),
            "falhas": 0 if ok else int(antigo.get("falhas", 0)) + 1,
            "ultimo_teste": agora,
        }
        self._feitos += 1
        if self._feitos % 50 == 0:
            print(f"[{self._feitos}] processados...", flush=True)
        return item

    # ---------------- execução ----------------
    async def executar(self, saida: Path, estado_path: Path, relatorio_path: Path):
        meta_path = estado_path.parent / "meta.json"
        meta_cache = {}
        if meta_path.exists():
            try:
                meta_cache = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta_cache = {}
        estado = {"versao": 1, "canais": {}}
        if estado_path.exists():
            try:
                estado = json.loads(estado_path.read_text(encoding="utf-8"))
                estado.setdefault("canais", {})
            except Exception:
                estado = {"versao": 1, "canais": {}}

        timeout = aiohttp.ClientTimeout(total=60)
        conn = aiohttp.TCPConnector(limit=32, ttl_dns_cache=300)
        async with aiohttp.ClientSession(timeout=timeout, connector=conn,
                                         headers={"User-Agent": UA}) as sess:
            ids = await self.catalogo(sess)
            self.stats["catalogo"] = len(ids)
            if self.limite:
                ids = ids[: self.limite]
            await self.generos(sess)

            tarefas = [self.processar(sess, i, estado, meta_cache) for i in ids]
            resultados = await asyncio.gather(*tarefas, return_exceptions=True)

        novos = 0
        for r in resultados:
            if isinstance(r, Exception):
                continue
            chave = str(r["id"])
            if chave not in estado["canais"]:
                novos += 1
            estado["canais"][chave] = r
        self.stats["novos"] = novos

        # remove inativos (falhas >= max_falhas) e mantém ativos
        remover = [k for k, v in estado["canais"].items()
                   if (not v.get("ativo")) and int(v.get("falhas", 0)) >= self.max_falhas]
        for k in remover:
            estado["canais"].pop(k, None)
        self.stats["removidos"] = len(remover)
        self.stats["ativos"] = sum(1 for v in estado["canais"].values() if v.get("ativo"))
        self.stats["inativos"] = sum(1 for v in estado["canais"].values() if not v.get("ativo"))
        estado["atualizado_em"] = agora_iso()

        estado_path.parent.mkdir(parents=True, exist_ok=True)
        estado_path.write_text(json.dumps(estado, ensure_ascii=False, indent=1), encoding="utf-8")
        meta_path.write_text(json.dumps(meta_cache, ensure_ascii=False), encoding="utf-8")

        ativos = [v for v in estado["canais"].values() if v.get("ativo") and v.get("url")]
        gerar_m3u(ativos, saida)
        gerar_m3u_relay(ativos, saida.with_name("pomfy_relay.m3u"))

        rel = dict(self.stats)
        rel["gerado_em"] = estado["atualizado_em"]
        rel["total_na_lista"] = len(ativos)
        relatorio_path.parent.mkdir(parents=True, exist_ok=True)
        relatorio_path.write_text(json.dumps(rel, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(rel, ensure_ascii=False))


def _limpar(s: str) -> str:
    return (s or "").replace('"', "'").replace("\n", " ").strip()


def gerar_m3u(canais: list, saida: Path):
    linhas = ["#EXTM3U"]
    for c in sorted(canais, key=lambda x: (x.get("categoria", ""), x.get("nome", ""))):
        nome = _limpar(c["nome"])
        cat = _limpar(c.get("categoria", "Filmes"))
        logo = c.get("logo", "")
        linhas.append(
            f'#EXTINF:-1 tvg-id="tmdb-{c["id"]}" tvg-name="{nome}" tvg-logo="{logo}" '
            f'group-title="{cat}" content-type="video",{nome}')
        linhas.append("#EXTSIZE:medium")
        linhas.append(f"#EXTVLCOPT:http-user-agent={UA_VLC}")
        linhas.append("#EXTVLCOPT:http-referrer=https://pomfy.my/")
        linhas.append(c["url"])
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.write_text("\n".join(linhas) + "\n", encoding="utf-8")


def gerar_m3u_relay(canais: list, saida: Path, host: str = "127.0.0.1:8765"):
    """Lista que aponta para o relay.py local (resolve o link com o SEU IP)."""
    linhas = ["#EXTM3U"]
    for c in sorted(canais, key=lambda x: (x.get("categoria", ""), x.get("nome", ""))):
        nome = _limpar(c["nome"])
        cat = _limpar(c.get("categoria", "Filmes"))
        logo = c.get("logo", "")
        linhas.append(
            f'#EXTINF:-1 tvg-id="tmdb-{c["id"]}" tvg-name="{nome}" tvg-logo="{logo}" '
            f'group-title="{cat}" content-type="video",{nome}')
        linhas.append("#EXTSIZE:medium")
        linhas.append(f"http://{host}/play/{c['id']}")
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.write_text("\n".join(linhas) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="Coletor Pomfy -> M3U para SS IPTV")
    ap.add_argument("--limite", type=int, default=0, help="processa só os N primeiros (0 = todos)")
    ap.add_argument("--concorrencia", type=int, default=20,
                    help="requisições simultâneas (metadados/catálogo)")
    ap.add_argument("--ffmpeg-conc", type=int, default=16,
                    help="testes de reprodução simultâneos")
    ap.add_argument("--max-falhas", type=int, default=1,
                    help="nº de atualizações seguidas falhando antes de remover o canal")
    ap.add_argument("--saida", default=str(AQUI / "pomfy.m3u"))
    ap.add_argument("--estado", default=str(AQUI / "data" / "estado.json"))
    ap.add_argument("--relatorio", default=str(AQUI / "data" / "relatorio.json"))
    a = ap.parse_args()
    c = Coletor(limite=a.limite, concorrencia=a.concorrencia, max_falhas=a.max_falhas, ffmpeg_conc=a.ffmpeg_conc)
    asyncio.run(c.executar(Path(a.saida), Path(a.estado), Path(a.relatorio)))


if __name__ == "__main__":
    main()
