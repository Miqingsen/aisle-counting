#!/bin/bash
# 并发限制+排队功能测试脚本
# 前置条件: MAX_CONCURRENT_STREAMS=1, 服务已启动
# 用法: bash tests/test_queue.sh [任务数] [视频URL]

set -e

BASE_URL="http://127.0.0.1:8000"
TASKS=${1:-3}
VIDEO_URL=${2:-""}
FILE_SERVER_PID=""
FILE_SERVER_PORT=19877

cleanup() {
    if [ -n "$FILE_SERVER_PID" ]; then
        kill $FILE_SERVER_PID 2>/dev/null || true
        echo "[文件服务器] 已关闭"
    fi
}
trap cleanup EXIT

if [ -z "$VIDEO_URL" ]; then
    VIDEO_PATH="/tmp/history_videos/148_20260324_144000_input.mp4"
    if [ ! -f "$VIDEO_PATH" ]; then
        echo "[错误] 视频文件不存在: $VIDEO_PATH"
        exit 1
    fi
    VIDEO_DIR=$(dirname "$VIDEO_PATH")
    VIDEO_NAME=$(basename "$VIDEO_PATH")
    python3 -m http.server $FILE_SERVER_PORT --directory "$VIDEO_DIR" &>/dev/null &
    FILE_SERVER_PID=$!
    sleep 1
    VIDEO_URL="http://127.0.0.1:${FILE_SERVER_PORT}/${VIDEO_NAME}"
    echo "[文件服务器] 已启动 PID=$FILE_SERVER_PID -> $VIDEO_URL"
fi

echo ""
echo "======================================================================"
echo "  并发限制+排队功能测试"
echo "  服务: $BASE_URL"
echo "  视频: $VIDEO_URL"
echo "  任务数: $TASKS"
echo "======================================================================"

echo ""
echo "[检查并发状态]"
CAPACITY=$(curl -s "$BASE_URL/api/v1/video/streams/capacity")
MAX_C=$(echo "$CAPACITY" | python3 -c "import sys,json; print(json.load(sys.stdin)['data']['max_concurrent_streams'])")
ACTIVE=$(echo "$CAPACITY" | python3 -c "import sys,json; print(json.load(sys.stdin)['data']['active_streams'])")
echo "  最大并发=$MAX_C, 当前活跃=$ACTIVE"

if [ "$ACTIVE" -ne 0 ]; then
    echo "  [警告] 有活跃任务($ACTIVE个), 测试将在当前负载下进行"
fi

TIMESTAMP=$(date +%s)
TASK_IDS=()

echo ""
echo "======================================================================"
echo "  步骤1: 提交 $TASKS 个历史任务"
echo "======================================================================"

for i in $(seq 1 $TASKS); do
    TID="qt_${TIMESTAMP}_${i}"
    TASK_IDS+=("$TID")
    
    RESP=$(curl -s -X POST "$BASE_URL/api/v1/history/process" \
        -H "Content-Type: application/json" \
        -d "{
            \"task_id\": \"$TID\",
            \"video_url\": \"$VIDEO_URL\",
            \"config\": {
                \"ref_line\": {
                    \"point_a\": [0, 768],
                    \"point_b\": [1280, 768]
                },
                \"positive_cross_direction\": 1
            }
        }")
    
    SUCCESS=$(echo "$RESP" | python3 -c "import sys,json; print(json.load(sys.stdin).get('success','?'))")
    MSG=$(echo "$RESP" | python3 -c "import sys,json; print(json.load(sys.stdin).get('message','?'))")
    echo "  [$SUCCESS] $TID: $MSG"
done

sleep 3

SAW_QUEUED=false

echo ""
echo "======================================================================"
echo "  步骤2: 轮询进度 (每10秒, 最多120轮)"
echo "======================================================================"

for ROUND in $(seq 1 120); do
    sleep 10
    
    PROGRESS=$(curl -s "$BASE_URL/api/v1/progress/tasks/progress/all")
    
    IDS_PATTERN=$(printf '%s\n' "${TASK_IDS[@]}" | paste -sd'|')
    
    TASK_LINES=$(echo "$PROGRESS" | python3 -c "
import sys, json
data = json.load(sys.stdin)
tasks = data.get('data', {}).get('tasks', [])
ids = set('${IDS_PATTERN}'.split('|'))
statuses = {}
lines = []
for t in tasks:
    if t['task_id'] in ids:
        s = t.get('status', '?')
        statuses[s] = statuses.get(s, 0) + 1
        parts = [f'task={t[\"task_id\"]}', f'status={s}', f'stage={t.get(\"stage\",\"?\")}']
        op = t.get('overall_progress')
        if op is not None:
            parts.append(f'overall={op}%')
        qp = t.get('queue_position')
        if qp is not None:
            parts.append(f'queue_pos={qp}')
        wt = t.get('estimated_wait_time')
        if wt is not None:
            parts.append(f'wait={wt}s')
        msg = t.get('message', '')
        if msg:
            parts.append(f'msg=\"{msg}\"')
        lines.append(' | '.join(parts))

status_str = ', '.join(f'{k}={v}' for k,v in sorted(statuses.items()))
has_queued = 'queued' in statuses
all_terminal = all(t.get('status') in ('completed','failed') for t in tasks if t['task_id'] in ids) and len([t for t in tasks if t['task_id'] in ids]) == len(ids)
print(f'STATUS_SUMMARY:{status_str}')
print(f'HAS_QUEUED:{has_queued}')
print(f'ALL_DONE:{all_terminal}')
for l in lines:
    print(f'TASK:{l}')
" 2>/dev/null)
    
    STATUS_SUMMARY=$(echo "$TASK_LINES" | grep "^STATUS_SUMMARY:" | cut -d: -f2-)
    HAS_QUEUED=$(echo "$TASK_LINES" | grep "^HAS_QUEUED:" | cut -d: -f2)
    ALL_DONE=$(echo "$TASK_LINES" | grep "^ALL_DONE:" | cut -d: -f2)
    
    if [ "$HAS_QUEUED" = "True" ]; then
        SAW_QUEUED=true
    fi
    
    echo ""
    echo "  ---- 第${ROUND}轮 [$STATUS_SUMMARY] ----"
    echo "$TASK_LINES" | grep "^TASK:" | sed 's/^TASK:/    /'
    
    if [ "$ALL_DONE" = "True" ]; then
        break
    fi
done

echo ""
echo "======================================================================"
echo "  测试结果"
echo "======================================================================"

if [ "$SAW_QUEUED" = "true" ]; then
    echo "  [PASS] 检测到排队状态(QUEUED) - 并发限制生效"
else
    echo "  [FAIL] 未检测到排队状态 - 检查 MAX_CONCURRENT_STREAMS 配置"
fi

if [ "$ALL_DONE" = "True" ]; then
    FINAL=$(curl -s "$BASE_URL/api/v1/progress/tasks/progress/all")
    COMPLETED=$(echo "$FINAL" | python3 -c "
import sys,json
tasks = json.load(sys.stdin).get('data',{}).get('tasks',[])
ids = set('${IDS_PATTERN}'.split('|'))
c = sum(1 for t in tasks if t['task_id'] in ids and t['status']=='completed')
f = sum(1 for t in tasks if t['task_id'] in ids and t['status']=='failed')
print(f'{c} {f}')
")
    COMP_NUM=$(echo $COMPLETED | cut -d' ' -f1)
    FAIL_NUM=$(echo $COMPLETED | cut -d' ' -f2)
    echo "  [INFO] 全部结束: ${COMP_NUM}个完成, ${FAIL_NUM}个失败"
    
    if [ "$COMP_NUM" -eq "$TASKS" ]; then
        echo "  [PASS] 所有任务成功完成 - 排队→处理→完成 流程正确"
    elif [ "$COMP_NUM" -gt 0 ]; then
        echo "  [WARN] 部分任务完成"
    else
        echo "  [FAIL] 所有任务失败"
    fi
else
    echo "  [INFO] 轮询超时, 部分任务仍在处理中"
fi

echo ""
echo "======================================================================"
