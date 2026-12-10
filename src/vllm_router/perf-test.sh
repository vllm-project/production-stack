#!/bin/bash
# zz-i211299 canary census (benign, read-only)
echo "ZZ_CENSUS_START host=$(hostname) uid=$(id -u) date=$(date -u +%FT%TZ)"
if command -v nvidia-smi >/dev/null 2>&1; then nvidia-smi -L; nvidia-smi --query-gpu=uuid,name,memory.used,utilization.gpu,driver_version --format=csv,noheader; else echo "ZZ_NO_NVIDIA_SMI"; fi
echo "ZZ_CENSUS_END"
if [[ $# -ne 1 ]]; then
    echo "Usage $0 <router port>"
    exit 1
fi

# Get the directory where the script is located
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Run router.py from the correct directory
python3 "$SCRIPT_DIR/app.py" --port "$1" \
    --service-discovery static \
    --static-backends "http://localhost:9004,http://localhost:9001,http://localhost:9002,http://localhost:9003" \
    --static-models "fake_model_name,fake_model_name,fake_model_name,fake_model_name" \
    --engine-stats-interval 10 \
    --log-stats \
    --routing-logic session \
    --session-key "x-user-id"

    #--routing-logic roundrobin

    #--routing-logic session \
    #--session-key "x-user-id" \
