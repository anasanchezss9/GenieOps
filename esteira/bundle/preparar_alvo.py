"""Passo da esteira antes do deploy: gera a definição do Genie Agent para o alvo.

    python3 preparar_alvo.py <alvo> [--schema-origem bricksstore_dev] [--schema-alvo bricksstore_hml]

Lê src/agente.geniespace.json (exportado do dev com bundle generate) e grava
build/<alvo>/agente.geniespace.json com as tabelas e o SQL apontando para o schema
do alvo. Assim o mesmo agente vai para homologação e produção sem referência ao ambiente de dev.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

AQUI = Path(__file__).resolve().parent
ALVOS = {"dev": "bricksstore_dev", "hml": "bricksstore_hml", "prd": "bricksstore_prd"}


def preparar(alvo: str, origem: str = "bricksstore_dev", destino: str | None = None, arquivo: str = "agente") -> Path:
    destino = destino or ALVOS[alvo]
    texto = (AQUI / "src" / f"{arquivo}.geniespace.json").read_text(encoding="utf-8")
    trocas = texto.count(f".{origem}.")
    texto = texto.replace(f".{origem}.", f".{destino}.")
    json.loads(texto)  # garante que continua um JSON válido
    saida = AQUI / "build" / alvo / f"{arquivo}.geniespace.json"
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.write_text(texto, encoding="utf-8")
    print(f"{saida.relative_to(AQUI)}: {trocas} referências {origem} -> {destino}")
    return saida


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("alvo", choices=sorted(ALVOS))
    ap.add_argument("--schema-origem", default="bricksstore_dev")
    ap.add_argument("--schema-alvo")
    ap.add_argument("--arquivo", default="agente")
    a = ap.parse_args()
    preparar(a.alvo, a.schema_origem, a.schema_alvo, a.arquivo)
