"""Ensaio da demo: coloca o Genie Agent de dev no estado "com lacuna" ou "corrigido".

    DATABRICKS_CONFIG_PROFILE=<perfil> python3 esteira/scripts/ajustar_genie_dev.py <space_id> --modo lacuna|corrigido

No vídeo, a correção é feita pela curadora com o Genie Code; este script serve para ensaiar o
fluxo e para voltar o agente ao estado inicial antes de gravar.
"""

from __future__ import annotations

import argparse
import json

from criar_genie_dev import montar
from sql_util import client


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("space_id")
    ap.add_argument("--modo", choices=["lacuna", "corrigido"], required=True)
    a = ap.parse_args()
    w = client()
    body = {"serialized_space": json.dumps(montar(a.modo == "corrigido"), ensure_ascii=False)}
    w.api_client.do("PATCH", f"/api/2.0/genie/spaces/{a.space_id}", body=body)
    d = w.api_client.do("GET", f"/api/2.0/genie/spaces/{a.space_id}", query={"include_serialized_space": "true"})
    ins = json.loads(d["serialized_space"])["instructions"]["text_instructions"][0]["content"]
    print(f"modo {a.modo}: {len(ins)} linhas de instrução")


if __name__ == "__main__":
    main()
