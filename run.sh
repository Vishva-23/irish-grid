#!/bin/bash
set -euo pipefail
cd /opt/grid
exec runtime/bin/python -u pipeline.py "$@"
