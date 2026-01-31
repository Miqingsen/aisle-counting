#!/bin/bash
# 启动服务脚本

# 激活虚拟环境（如果使用）
# source venv/bin/activate

# 设置环境变量（可选）
export PYTHONPATH="${PYTHONPATH}:$(pwd)"

# 启动服务
python3 run.py
