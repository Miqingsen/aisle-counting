from __future__ import annotations

from typing import Any

import httpx
import time

from aisle_count.core.config import settings
from aisle_count.core.logger import get_logger

logger = get_logger("callbacks")


def normalize_platform_task_id(task_id: str) -> int | None:
    task_id_text = str(task_id).strip()
    return int(task_id_text) if task_id_text.isdigit() else None


async def send_finish_callback(
    task_id: str,
    count_actual: int,
    video_url: str = "",
    img_urls: list[str] | None = None,
    status: int | None = None,
    error: str = "",
    history_mv_name: str = "",
) -> None:
    platform_task_id = normalize_platform_task_id(task_id)
    if platform_task_id is None:
        logger.info("跳过任务完成回调: task_id=%s 不是数字平台任务ID", task_id)
        return

    callback_url = settings.callback_url_online if settings.callback_env == "online" else settings.callback_url_beta
    if not str(callback_url or "").strip():
        logger.info("未配置完成回调地址，跳过主动回调: task_id=%s", task_id)
        return
    payload: dict[str, Any] = {
        "taskId": platform_task_id,
        "countActual": abs(int(count_actual)),
        "videoUrl": video_url or "",
        "imgUrls": img_urls or [],
    }
    if history_mv_name:
        payload["historyMvName"] = str(history_mv_name)
    if status is not None:
        payload["status"] = int(status)
    if error:
        payload["error"] = error

    logger.info("发送回调: task_id=%s type=finish URL=%s data=%s", task_id, callback_url, payload)
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(callback_url, json=payload, headers={"Content-Type": "application/json"})
        elapsed_ms = (time.perf_counter() - started) * 1000
        logger.info("回调HTTP完成: task_id=%s type=finish status=%s elapsed_ms=%.1f", task_id, response.status_code, elapsed_ms)
        if response.status_code != 200:
            logger.error("回调HTTP请求失败: task_id=%s status_code=%s, response=%s", task_id, response.status_code, response.text[:200])
            return
        try:
            result = response.json()
        except Exception:
            logger.warning("回调响应解析失败, 原始内容: %s", response.text[:200])
            return
        logger.info("回调响应: %s", result)
        if result.get("code") != 200:
            logger.warning("回调业务失败: code=%s, msg=%s", result.get("code"), result.get("msg") or result.get("message"))
    except Exception as exc:
        logger.error("发送回调失败: %s", exc, exc_info=True)


async def send_view_url_callback(task_id: str, view_url: str) -> None:
    if not view_url:
        logger.info("跳过预览地址回调: task_id=%s 未配置可访问的viewUrl", task_id)
        return
    platform_task_id = normalize_platform_task_id(task_id)
    if platform_task_id is None:
        logger.info("跳过预览地址回调: task_id=%s 不是数字平台任务ID, view_url=%s", task_id, view_url)
        return

    callback_url = settings.view_url_callback_url_online if settings.callback_env == "online" else settings.view_url_callback_url_beta
    if not str(callback_url or "").strip():
        logger.info("未配置预览地址回调地址，跳过主动回调: task_id=%s", task_id)
        return
    payload = {"taskId": platform_task_id, "viewUrl": view_url or ""}
    logger.info("发送回调: task_id=%s type=view URL=%s data=%s", task_id, callback_url, payload)
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(callback_url, json=payload, headers={"Content-Type": "application/json"})
        elapsed_ms = (time.perf_counter() - started) * 1000
        logger.info("回调HTTP完成: task_id=%s type=view status=%s elapsed_ms=%.1f", task_id, response.status_code, elapsed_ms)
        if response.status_code != 200:
            logger.error("预览地址回调HTTP请求失败: task_id=%s status_code=%s, response=%s", task_id, response.status_code, response.text[:200])
            return
        try:
            result = response.json()
        except Exception:
            logger.warning("预览地址回调响应解析失败, 原始内容: %s", response.text[:200])
            return
        logger.info("预览地址回调响应: %s", result)
        if result.get("code") != 200:
            logger.warning("预览地址回调业务失败: code=%s, msg=%s", result.get("code"), result.get("msg") or result.get("message"))
    except Exception as exc:
        logger.error("发送预览地址回调失败: %s", exc, exc_info=True)
