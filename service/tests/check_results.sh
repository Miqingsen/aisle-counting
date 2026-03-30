#!/bin/bash
# 检查测试结果

echo "=========================================="
echo "遮挡检测测试结果查看"
echo "=========================================="
echo ""

TASK_ID="test_local_occlusion"

echo "📊 1. 检查异常帧文件"
echo "=========================================="
ABNORMAL_DIR="service/output/videos/abnormal_frames"

if [ -d "$ABNORMAL_DIR" ]; then
    FILES=$(ls -1 "$ABNORMAL_DIR/${TASK_ID}"_*.jpg 2>/dev/null)
    
    if [ -n "$FILES" ]; then
        COUNT=$(echo "$FILES" | wc -l)
        echo "✅ 找到 $COUNT 张异常帧:"
        echo ""
        ls -lh "$ABNORMAL_DIR/${TASK_ID}"_*.jpg | awk '{print "   " $9 " (" $5 ")"}'
        
        echo ""
        echo "📸 图片详情:"
        for img in $ABNORMAL_DIR/${TASK_ID}_*.jpg; do
            if [ -f "$img" ]; then
                filename=$(basename "$img")
                echo "   - $filename"
                identify "$img" 2>/dev/null || echo "     (无法获取详细信息)"
            fi
        done
    else
        echo "⚠️ 未找到 ${TASK_ID} 的异常帧"
    fi
else
    echo "⚠️ 异常帧目录不存在: $ABNORMAL_DIR"
fi

echo ""
echo "=========================================="
echo "📹 2. 检查输出视频"
echo "=========================================="
VIDEO_DIR="service/output/videos"
VIDEOS=$(ls -1 "$VIDEO_DIR/${TASK_ID}"_*.mp4 2>/dev/null | grep -v "\.temp\.mp4")

if [ -n "$VIDEOS" ]; then
    echo "✅ 找到输出视频:"
    echo ""
    ls -lh $VIDEO_DIR/${TASK_ID}_*.mp4 | grep -v "\.temp\.mp4" | awk '{print "   " $9 " (" $5 ")"}'
else
    echo "⚠️ 未找到输出视频"
fi

echo ""
echo "=========================================="
echo "📝 3. 查看最近的遮挡检测日志"
echo "=========================================="

# 从终端文件中提取遮挡相关日志
TERMINAL_FILE=$(ls -t /root/.cursor/projects/mnt-sdc-deepseek-vllm/terminals/*.txt | grep -v "9.txt" | head -1)

if [ -f "$TERMINAL_FILE" ]; then
    echo "最近的遮挡检测:"
    echo ""
    grep "保存异常帧" "$TERMINAL_FILE" | tail -10
    
    echo ""
    echo "处理进度:"
    grep "处理进度" "$TERMINAL_FILE" | tail -3
else
    echo "⚠️ 未找到测试日志"
fi

echo ""
echo "=========================================="
echo "🌐 4. 访问URL"
echo "=========================================="

if [ -n "$FILES" ]; then
    echo "异常帧URL:"
    for img in $ABNORMAL_DIR/${TASK_ID}_*.jpg; do
        filename=$(basename "$img")
        echo "   http://192.168.3.159:8000/videos/abnormal_frames/$filename"
    done
fi

echo ""
echo "=========================================="
