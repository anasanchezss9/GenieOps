#!/bin/bash
# Copia o bundle da esteira para dentro do app (o app usa a cópia como modelo em cada promoção).
set -euo pipefail
cd "$(dirname "$0")"
rm -rf pipeline_bundle
rsync -a --exclude build --exclude .databricks --exclude __pycache__ --exclude "*.geniespace.json" ../bundle/ pipeline_bundle/
echo "pipeline_bundle atualizado:"; ls pipeline_bundle
