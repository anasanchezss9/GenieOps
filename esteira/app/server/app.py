"""Servidor HTTP (biblioteca padrão) do app da esteira de Genie Agents."""

from __future__ import annotations

import json
import mimetypes
import re
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import config, genieops, pipeline
from .db import STORE

WEB = config.ROOT / "web"
mimetypes.add_type("font/ttf", ".ttf")
mimetypes.add_type("text/javascript", ".js")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stdout.write(f"{self.command} {self.path.split('?')[0]}\n")

    def _send(self, code, body: bytes, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, code=200):
        self._send(code, json.dumps(data, ensure_ascii=False, default=str).encode(), "application/json; charset=utf-8")

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def _user(self):
        email = self.headers.get("X-Forwarded-Email") or config.CURADORA_EMAIL
        return email, self.headers.get("X-Forwarded-Access-Token")

    def _papel(self):
        return "techlead" if self.headers.get("X-Papel") == "techlead" else "curadora"

    def do_GET(self):
        self._go("GET")

    def do_POST(self):
        self._go("POST")

    def _go(self, method):
        url = urlparse(self.path)
        try:
            if url.path.startswith("/api/"):
                return self._api(method, url.path, {k: v[0] for k, v in parse_qs(url.query).items()})
            rel = "index.html" if url.path in ("", "/") else url.path.lstrip("/")
            alvo = (WEB / rel).resolve()
            if WEB.resolve() not in alvo.parents or not alvo.is_file():
                alvo = WEB / "index.html"
            ctype = mimetypes.guess_type(str(alvo))[0] or "application/octet-stream"
            self._send(200, alvo.read_bytes(), ctype + ("; charset=utf-8" if ctype.startswith("text/") else ""))
        except KeyError as exc:
            self._json({"error": f"Não encontrado: {exc}"}, 404)
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._json({"error": f"Erro interno: {exc}"}, 500)

    def _api(self, method, path, qs):
        email, token = self._user()
        m = lambda pat: re.fullmatch(pat, path)  # noqa: E731
        GET, POST = method == "GET", method == "POST"
        if path == "/api/eu" and GET:
            return self._json({"email": email, "curadora": {"nome": config.CURADORA_NOME, "email": config.CURADORA_EMAIL},
                               "techlead": {"nome": config.TECHLEAD_NOME, "email": config.TECHLEAD_EMAIL},
                               "empresa": config.EMPRESA, "limiar": config.LIMIAR, "etapas": pipeline.ETAPAS,
                               "pasta_dev": config.PASTA_DEV, "obo": bool(token)})
        if path == "/api/agentes" and GET:
            return self._json({"agentes": pipeline.meus_agentes(email, token)})
        g = m(r"/api/agentes/([\w]+)/promover")
        if g and POST:
            return self._json(pipeline.resumo(pipeline.nova_promocao(g.group(1), email, token)), 202)
        if path == "/api/promocoes" and GET:
            escopo = qs.get("escopo", "minhas")
            ps = sorted(STORE.promocoes.values(), key=lambda p: p["criado_em"], reverse=True)
            if escopo == "pendentes":
                ps = [p for p in ps if p["status"] == "AGUARDANDO_APROVACAO"]
            elif escopo == "decididas":
                ps = [p for p in ps if p.get("aprovacao")]
            elif escopo == "producao":
                ps = [p for p in ps if p["status"] == "CERTIFICADO"]
            return self._json({"promocoes": [pipeline.resumo(p) for p in ps]})
        g = m(r"/api/promocoes/([\w]+)")
        if g and GET:
            return self._json(STORE.promocoes[g.group(1)])
        g = m(r"/api/promocoes/([\w]+)/decidir")
        if g and POST:
            if self._papel() != "techlead":
                raise ValueError("Só o tech lead pode aprovar ou recusar.")
            b = self._body()
            return self._json(pipeline.decidir(g.group(1), b.get("decisao", "aprovar"), b.get("comentario", "")))
        g = m(r"/api/promocoes/([\w]+)/sugestoes")
        if g and POST:
            return self._json(genieops.analisar(g.group(1)))
        g = m(r"/api/promocoes/([\w]+)/simular-uso")
        if g and POST:
            genieops.simular_uso(g.group(1))
            return self._json({"ok": True}, 202)
        g = m(r"/api/promocoes/([\w]+)/monitorar")
        if g and POST:
            genieops.monitorar(g.group(1))
            return self._json({"ok": True}, 202)
        if path == "/api/notificacoes" and GET:
            ns = sorted(STORE.notificacoes.values(), key=lambda n: n["criado_em"], reverse=True)
            if qs.get("pendentes"):
                ns = [n for n in ns if not n.get("enviado_em")]
            return self._json({"notificacoes": ns})
        g = m(r"/api/notificacoes/([\w]+)/enviada")
        if g and POST:
            STORE.marcar_enviada(g.group(1))
            return self._json({"ok": True})
        if path == "/api/demo/reiniciar" and POST:
            return self._json({"removidos": pipeline.destruir_tudo()})
        raise KeyError(path)


def main():
    STORE.init()
    pipeline.retomar()
    print(f"Esteira de Genie Agents na porta {config.PORT}")
    ThreadingHTTPServer(("0.0.0.0", config.PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
