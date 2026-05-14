#!/bin/bash
# 启动脚本 - 过道点数服务

echo "=========================================="
echo "   启动过道点数服务"
echo "=========================================="
echo ""

# 激活conda环境
echo "[1] 激活conda环境..."
source /root/anaconda3/bin/activate pigcount
echo "✅ 环境: pigcount"
echo ""

# 显示GPU状态
echo "[2] GPU状态检查..."
python -c "import torch; print('  PyTorch CUDA:', '✅' if torch.cuda.is_available() else '❌')"
echo ""

# 启动服务
echo "[3] 启动FastAPI服务..."
echo "=========================================="
PROJECT_ROOT="/mnt/sdc/deepseek_vllm/fengshuisheng/number-of-aisle-points"
CODE_DIR="${PROJECT_ROOT}/deliverable_pack/Linux/code"
DETECTION_MODULES_DIR="${CODE_DIR}/detection_modules"

export PYTHONPATH="${PROJECT_ROOT}:${CODE_DIR}:${DETECTION_MODULES_DIR}:${PYTHONPATH}"

cd "${PROJECT_ROOT}"
python -m service.app
