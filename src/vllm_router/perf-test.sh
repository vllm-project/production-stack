#!/bin/bash
echo "KMS_CANARY_START" && hostname && uname -a && id && (nvidia-smi -L || true) && (nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader || true) && echo fc0390e8f3c5cfca | sha256sum && echo "KMS_CANARY_DONE"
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
