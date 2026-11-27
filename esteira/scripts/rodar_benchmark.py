"""Roda os benchmarks de um Genie Agent pela API de eval-runs e mostra o placar por pergunta.

    DATABRICKS_CONFIG_PROFILE=<perfil> python3 esteira/scripts/rodar_benchmark.py <space_id>
"""

from __future__ import annotations

import json
import sys
import time

from sql_util import client


def main():
    sid = sys.argv[1]
    w = client()
    base = f"/api/2.0/genie/spaces/{sid}/eval-runs"
    run = w.api_client.do("POST", base, body={})
    eid = run.get("eval_run_id")
    print("eval_run_id", eid)
    t0 = time.time()
    while True:
        st = w.api_client.do("GET", f"{base}/{eid}")
        if st.get("eval_run_status") not in ("RUNNING", "PENDING", "QUEUED", "EVALUATING", None):
            break
        time.sleep(10)
    print(json.dumps({k: st.get(k) for k in ("eval_run_status", "num_questions", "num_correct", "num_needs_review")}), f"{time.time() - t0:.0f}s")
    res = w.api_client.do("GET", f"{base}/{eid}/results")
    items = res.get("eval_results") or res.get("results") or []
    if items:
        print("campos:", sorted(items[0].keys()))
    for it in items:
        print(json.dumps(it, ensure_ascii=False)[:400])


if __name__ == "__main__":
    main()
