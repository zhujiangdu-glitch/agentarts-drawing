"""VLM HTTP 客户端。

职责：
    将裁剪图编码为 base64，构造带类别提示的 prompt，调用 VLM API 并返回规整结果。

在 pipeline 中的位置：
    接收 symbol_detection 产出的 VlmJob 列表，与 OCR 并行执行，结果供 result_export 合并。
"""

from __future__ import annotations

import base64
import json
import logging
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from PIL import Image

from dimension_service.config import PipelineConfig
from dimension_service.schemas import VlmJob
from pipeline_shared.model_log import log_model_error, log_model_http_error
from pipeline_shared.openai_provider import authorization_headers

from .parser import format_raw_content_lines, normalize_vlm_output
from .prompts import build_vlm_user_message_content, build_vlm_user_text
from .crop_orient import orient_crop_for_vlm, resolve_crop_orient_enabled

logger = logging.getLogger(__name__)

# 可换 key 退避：限流、网关错误、鉴权失败（单 key 禁用时常返 403）
_RETRYABLE_STATUS = frozenset({401, 403, 429, 502, 503, 504})
_MAX_RETRY_DELAY_SEC = 60.0


class VlmRequestFailed(Exception):
    """VLM HTTP 在重试耗尽后仍失败（保留 YOLO 框，content 置空）。"""


@dataclass
class VlmResult:
    """单次 VLM 识别的完整结果。

    Attributes:
        job: 对应的裁剪任务（含检测框、类别等元信息）。
        vlm_out: 规整后的 JSON 字符串；VLM 判定「无」时为 ``"无"``；HTTP 重试耗尽时为 ``""``；其它失败为 None。
        vlm_summary: 模型输出的自然语言描述（JSON 前的文字部分）。
        raw_content: VLM API 返回的原始文本（含描述与 JSON）；请求失败时为 None。
        elapsed_sec: 本次调用耗时（秒）。
    """

    job: VlmJob
    vlm_out: Optional[str]
    vlm_summary: Optional[str]
    raw_content: Optional[str] = None
    elapsed_sec: float = 0.0


def _vlm_result_status(vlm_out: Optional[str]) -> str:
    """将 vlm_out 映射为缓存/耗时文件中的 status 字段。"""
    if vlm_out not in (None, "", "无"):
        return "ok"
    if vlm_out == "":
        return "vlm_fail"
    if vlm_out == "无":
        return "empty"
    return "error"


def _parse_vlm_json(vlm_out: Optional[str]) -> Optional[Dict[str, Any]]:
    """将规整后的 vlm_out 解析为 dict；非 JSON 时返回 None。"""
    if not vlm_out or vlm_out in ("无", ""):
        return None
    try:
        obj = json.loads(vlm_out)
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def _vlm_result_to_record(row: VlmResult) -> Dict[str, Any]:
    """构造单条 VLM 切片缓存记录（供 vlm_results.json）。"""
    det = row.job.det or {}
    return {
        "crop_name": row.job.crop_name,
        "crop_path": row.job.crop_path,
        "class_name": det.get("class_name"),
        "confidence": float(det.get("confidence", 0)),
        "xyxy": list(row.job.xyxy),
        "vlm_sec": round(float(row.elapsed_sec), 3),
        "status": _vlm_result_status(row.vlm_out),
        "raw_content": row.raw_content,
        "summary": row.vlm_summary,
        "vlm_out": row.vlm_out,
        "vlm_json": _parse_vlm_json(row.vlm_out),
    }


def write_vlm_results_json(
    rows: List[VlmResult],
    path: str,
    *,
    wall_sec: float,
    workers: int,
) -> None:
    """将全部切片 VLM 识别结果写入单个 JSON 文件。"""
    payload = {
        "wall_sec": round(wall_sec, 3),
        "workers": workers,
        "count": len(rows),
        "items": [_vlm_result_to_record(r) for r in rows],
    }
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


class _KeyRateLimiter:
    """按 key 的滑动窗口限流（线程安全）。"""

    def __init__(self, n_keys: int, limit: int, window_sec: float) -> None:
        self._limit = max(1, limit)
        self._window = max(1.0, window_sec)
        self._times: List[List[float]] = [[] for _ in range(max(1, n_keys))]
        self._lock = threading.Lock()

    def acquire(self, key_idx: int) -> None:
        """在发起请求前等待，直至该 key 在窗口内未超限。"""
        key_idx %= len(self._times)
        while True:
            with self._lock:
                now = time.monotonic()
                bucket = self._times[key_idx]
                bucket[:] = [t for t in bucket if now - t < self._window]
                if len(bucket) < self._limit:
                    bucket.append(now)
                    return
                wait = self._window - (now - bucket[0]) + 0.05
            time.sleep(max(0.05, wait))


def _encode_pil_to_data_uri(img: Image.Image) -> str:
    buf = BytesIO()
    img.save(buf, format="PNG")
    encoded_string = base64.b64encode(buf.getvalue()).decode("utf-8")
    return f"data:image/png;base64,{encoded_string}"


def encode_reference_image_to_base64(image_path: str | Path) -> str:
    """参考对照图编码（不做竖长旋转校正）。"""
    path = Path(image_path)
    if not path.is_file():
        raise FileNotFoundError(f"参考图不存在: {path}")
    img = Image.open(path).convert("RGB")
    return _encode_pil_to_data_uri(img)


def encode_image_to_base64(
    image_path: str,
    *,
    class_name: str = "",
    crop_orient_enabled: bool = False,
    crop_orient_tall_ratio_threshold: float = 1.2,
    crop_orient_skip_classes: frozenset[str] | set[str] = frozenset(),
) -> str:
    """将本地图片编码为 VLM API 所需的 data URI。

    非正方形图片会居中填充白边为正方形，避免模型对长宽比敏感。
    若启用 crop_orient 且 h > w * threshold，会先顺时针旋转 90° 再编码（不改磁盘原图）。
    class_name 在 crop_orient.skip_classes 内时不旋转。

    Args:
        image_path: 裁剪图本地路径。
        class_name: YOLO 检测类别名，用于判断是否跳过旋转。
        crop_orient_enabled: 全局是否允许竖长切片旋转。
        crop_orient_tall_ratio_threshold: 触发旋转的高宽比阈值（h > w * threshold）。
        crop_orient_skip_classes: 不做旋转的类别集合。

    Returns:
        ``data:image/png;base64,...`` 格式的字符串。

    Raises:
        FileNotFoundError: 图片文件不存在。
    """
    if not Path(image_path).is_file():
        raise FileNotFoundError(f"图片文件不存在: {image_path}")

    orient_enabled = resolve_crop_orient_enabled(
        class_name,
        global_enabled=crop_orient_enabled,
        skip_classes=crop_orient_skip_classes,
    )
    img = Image.open(image_path)
    img, _rotated = orient_crop_for_vlm(
        img,
        enabled=orient_enabled,
        tall_ratio_threshold=crop_orient_tall_ratio_threshold,
    )
    w, h = img.size
    # 与 standard/audit 一致：限制像素预算，避免网关 400
    import math

    max_side = int(math.sqrt(8_000_000))
    side = max(w, h)
    if side > max_side:
        scale = max_side / float(side)
        w = max(1, int(round(w * scale)))
        h = max(1, int(round(h * scale)))
        img = img.resize((w, h), Image.Resampling.LANCZOS)
        side = max(w, h)
    if w != h:
        # 居中贴到白色正方形画布，保持原图比例
        square = Image.new("RGB", (side, side), color=(255, 255, 255))
        square.paste(img, ((side - w) // 2, (side - h) // 2))
        img = square

    return _encode_pil_to_data_uri(img)


def _assign_token_indices(n_jobs: int, n_tokens: int, per_token_limit: int) -> List[int]:
    """为每个 VLM 任务分配 api_token 下标（单 key 在本批次内不超过 per_token_limit）。"""
    if n_jobs <= 0:
        return []
    if n_tokens <= 0:
        return [0] * n_jobs
    limit = max(1, per_token_limit)
    counts = [0] * n_tokens
    plan: List[int] = []
    ti = 0
    for _ in range(n_jobs):
        chosen = ti % n_tokens
        for attempt in range(n_tokens):
            idx = (ti + attempt) % n_tokens
            if counts[idx] < limit:
                chosen = idx
                break
        plan.append(chosen)
        counts[chosen] += 1
        ti = (chosen + 1) % n_tokens
    return plan


class VlmClient:
    """VLM 识别客户端，支持多 API Key、滑动窗口限流与 429 退避重试。"""

    def __init__(self, cfg: PipelineConfig) -> None:
        self.cfg = cfg
        self._tokens = list(cfg.vlm_api_tokens)
        if not self._tokens:
            raise ValueError("未配置 VLM API Token：请在配置 vlm.api_token 中设置")
        self._rate_limiter = _KeyRateLimiter(
            len(self._tokens),
            cfg.vlm_requests_per_token_per_minute,
            cfg.vlm_rate_limit_window_sec,
        )

    def recognize_one(
        self,
        job: VlmJob,
        *,
        token_index: int = 0,
        verbose: bool = False,
    ) -> VlmResult:
        """对单张裁剪图执行 VLM 识别。

        失败时捕获异常并返回空结果，不向上抛出。

        Args:
            job: 裁剪任务，含图片路径与 YOLO 检测元信息。
            verbose: 是否在日志中输出识别详情。

        Returns:
            包含规整 JSON 与描述文本的 VlmResult。
        """
        t0 = time.perf_counter()
        try:
            out, summary, raw_content = self._call_http_with_retry(job, token_index)
            elapsed = time.perf_counter() - t0
            if verbose:
                self._log_result(job.crop_name, out, summary, job.det.get("class_name", ""), elapsed)
            return VlmResult(
                job=job,
                vlm_out=out,
                vlm_summary=summary,
                raw_content=raw_content,
                elapsed_sec=elapsed,
            )
        except VlmRequestFailed as e:
            elapsed = time.perf_counter() - t0
            logger.warning(
                "VLM 重试耗尽 [%s]: %s (%.2fs)，保留 YOLO 框、content 为空",
                job.crop_name,
                e,
                elapsed,
            )
            return VlmResult(
                job=job, vlm_out="", vlm_summary=None, raw_content=None, elapsed_sec=elapsed
            )
        except Exception as e:
            elapsed = time.perf_counter() - t0
            logger.warning("VLM 失败 [%s]: %s (%.2fs)", job.crop_name, e, elapsed)
            return VlmResult(
                job=job, vlm_out=None, vlm_summary=None, raw_content=None, elapsed_sec=elapsed
            )

    def _build_request(
        self, job: VlmJob
    ) -> Tuple[str, str, Dict[str, Any], str]:
        """构造单次请求的 URL、user_text、payload（不含 Authorization）与 YOLO 类别。"""
        det = job.det
        cls = str(det.get("class_name", "") or "").strip()
        conf = float(det.get("confidence", 0))
        task_text = self.cfg.vlm_prompts_by_class.get(cls, self.cfg.vlm_prompt_default)
        user_text = build_vlm_user_text(
            class_name=cls,
            confidence=conf,
            task_text=task_text,
            prefix_template=self.cfg.vlm_user_prompt_prefix,
            prefix_separator=self.cfg.vlm_user_prompt_separator,
            class_name_labels=self.cfg.vlm_class_name_labels,
        )
        crop_url = encode_image_to_base64(
            job.crop_path,
            class_name=cls,
            crop_orient_enabled=self.cfg.vlm_crop_orient_enabled,
            crop_orient_tall_ratio_threshold=self.cfg.vlm_crop_orient_tall_ratio_threshold,
            crop_orient_skip_classes=self.cfg.vlm_crop_orient_skip_classes,
        )
        reference_images = list(self.cfg.vlm_prompt_reference_images.get(cls, ()))
        user_content = build_vlm_user_message_content(
            user_text=user_text,
            crop_image_url=crop_url,
            reference_images=reference_images,
            encode_reference_image=lambda p: encode_reference_image_to_base64(p),
        )
        url = f"{self.cfg.vlm_api_base_url.rstrip('/')}/chat/completions"
        payload: Dict[str, Any] = {
            "model": self.cfg.vlm_model_name,
            "temperature": self.cfg.vlm_temperature,
            "top_p": self.cfg.vlm_top_p,
            "messages": [
                {
                    "role": "user",
                    "content": user_content,
                }
            ],
            "max_tokens": self.cfg.vlm_max_tokens,
            "stream": False,
            "chat_template_kwargs": {"enable_thinking": self.cfg.vlm_enable_thinking},
            "enable_thinking": self.cfg.vlm_enable_thinking
        }
        return url, user_text, payload, cls

    def _retry_delay_sec(self, response: Optional[requests.Response], attempt: int) -> float:
        """计算重试等待：优先 Retry-After；否则固定间隔或指数退避（与 text-extract 对齐）。"""
        cap = max(1.0, float(getattr(self.cfg, "vlm_retry_max_interval_sec", _MAX_RETRY_DELAY_SEC)))
        if response is not None:
            raw = response.headers.get("Retry-After")
            if raw:
                try:
                    return min(cap, max(0.5, float(raw)))
                except ValueError:
                    pass
        base = max(0.5, float(self.cfg.vlm_retry_backoff_sec))
        if bool(getattr(self.cfg, "vlm_retry_exponential_backoff", False)):
            delay = base * (2**attempt)
            # 轻微抖动，避免多 crop 同步撞 429
            delay = delay * (0.85 + random.random() * 0.3)
        else:
            delay = base
        return min(cap, delay)

    def _call_http_with_retry(
        self, job: VlmJob, start_token_index: int
    ) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        """发起 HTTP 请求；限流/鉴权/网关/网络错误时换 key 并退避，最多重试 retry_max 次。"""
        url, _user_text, payload, cls = self._build_request(job)
        n_tokens = len(self._tokens)
        token_idx = start_token_index % n_tokens
        max_attempts = max(1, int(self.cfg.vlm_retry_max)) + 1
        last_err: Optional[BaseException] = None

        for attempt in range(max_attempts):
            self._rate_limiter.acquire(token_idx)
            headers = {"Content-Type": "application/json"}
            headers.update(
                authorization_headers(
                    self._tokens[token_idx],
                    os.getenv("DIMENSION_VLM_ACCESS", os.getenv("VLM_ACCESS", "direct")),
                    os.getenv(
                        "DIMENSION_VLM_API_KEY_HEADER",
                        os.getenv("VLM_API_KEY_HEADER", "Authorization"),
                    ),
                )
            )
            try:
                r = requests.post(
                    url, json=payload, headers=headers, timeout=self.cfg.vlm_timeout_sec
                )
                r.raise_for_status()
                body = r.json()
                content = (body.get("choices") or [{}])[0].get("message", {}).get("content") or ""
                out, summary = normalize_vlm_output(
                    content,
                    cls,
                    self.cfg.vlm_output_schema,
                    validate_output_schema=self.cfg.vlm_validate_output_schema,
                )
                return out, summary, content or None
            except requests.HTTPError as e:
                last_err = e
                status = e.response.status_code if e.response is not None else 0
                if e.response is not None:
                    log_model_http_error(
                        logger,
                        e.response,
                        kind="dimension_vlm",
                        model=self.cfg.vlm_model_name,
                    )
                else:
                    log_model_error(
                        logger,
                        kind="dimension_vlm",
                        url=url,
                        model=self.cfg.vlm_model_name,
                        detail=str(e),
                    )
                is_retryable = status in _RETRYABLE_STATUS
                exhausted = attempt + 1 >= max_attempts
                if is_retryable and not exhausted:
                    delay = self._retry_delay_sec(e.response, attempt)
                    time.sleep(delay)
                    token_idx = (token_idx + 1) % n_tokens
                    continue
                if is_retryable and exhausted:
                    raise VlmRequestFailed(
                        f"HTTP {status} 重试耗尽，共尝试 {attempt + 1} 次"
                    ) from e
                raise
            except (requests.Timeout, requests.ConnectionError, requests.RequestException) as e:
                last_err = e
                log_model_error(
                    logger,
                    kind="dimension_vlm",
                    url=url,
                    model=self.cfg.vlm_model_name,
                    detail=str(e),
                )
                exhausted = attempt + 1 >= max_attempts
                if exhausted:
                    raise VlmRequestFailed(
                        f"网络错误重试耗尽，共尝试 {attempt + 1} 次: {e}"
                    ) from e
                delay = self._retry_delay_sec(None, attempt)
                time.sleep(delay)
                token_idx = (token_idx + 1) % n_tokens

        raise VlmRequestFailed(f"重试耗尽: {last_err}")

    def recognize_batch(
        self,
        jobs: List[VlmJob],
        *,
        max_workers: Optional[int] = None,
        timing_json_path: Optional[str] = None,
        results_json_path: Optional[str] = None,
        verbose: bool = True,
    ) -> List[VlmResult]:
        """并发批量识别多张裁剪图。

        Args:
            jobs: 裁剪任务列表（通常来自 symbol_detection）。
            max_workers: 最大并发线程数；默认取配置值与任务数的较小者。
            timing_json_path: 若指定，将各次调用耗时写入该 JSON 文件。
            results_json_path: 若指定，将全部切片的原始响应、描述与规整 JSON 写入该 JSON 文件。
            verbose: 是否在完成后逐条打印识别日志。

        Returns:
            与输入 jobs 顺序对应的 VlmResult 列表。
        """
        if not jobs:
            return []

        n_tokens = len(self._tokens)
        per_token = self.cfg.vlm_requests_per_token_per_minute
        workers = min(max_workers or self.cfg.vlm_max_workers, len(jobs))
        token_plan = _assign_token_indices(len(jobs), n_tokens, per_token)

        logger.info(
            "VLM 批量: jobs=%d keys=%d per_key_limit=%d window=%ds max_workers=%d retry_max=%d",
            len(jobs),
            n_tokens,
            per_token,
            self.cfg.vlm_rate_limit_window_sec,
            workers,
            self.cfg.vlm_retry_max,
        )

        results: List[Optional[VlmResult]] = [None] * len(jobs)
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {
                ex.submit(
                    self.recognize_one,
                    job,
                    token_index=token_plan[i],
                    verbose=False,
                ): i
                for i, job in enumerate(jobs)
            }
            done = 0
            for fut in as_completed(futs):
                idx = futs[fut]
                row = fut.result()
                results[idx] = row
                done += 1
                if verbose and row is not None:
                    cls = str(row.job.det.get("class_name") or "")
                    # 完成一张即打日志，便于长任务观察进度（并发下顺序不定）
                    logger.info("VLM 进度 %d/%d", done, len(jobs))
                    self._log_result(
                        row.job.crop_name,
                        row.vlm_out,
                        row.vlm_summary,
                        cls,
                        row.elapsed_sec,
                    )
        wall_sec = time.perf_counter() - t0
        rows = [r for r in results if r is not None]
        n_vlm_fail = sum(1 for r in rows if r.vlm_out == "")
        logger.info("VLM 并发完成 wall=%.2fs workers=%d n=%d", wall_sec, workers, len(rows))
        if n_vlm_fail:
            logger.warning(
                "VLM 批量: %d 条重试耗尽，保留 YOLO 框、content 为空",
                n_vlm_fail,
            )
        if timing_json_path:
            timing_payload = {
                "wall_sec": round(wall_sec, 3),
                "workers": workers,
                "calls": [
                    {
                        "crop_name": r.job.crop_name,
                        "vlm_sec": round(float(r.elapsed_sec), 3),
                        "status": _vlm_result_status(r.vlm_out),
                    }
                    for r in rows
                ],
            }
            Path(timing_json_path).parent.mkdir(parents=True, exist_ok=True)
            Path(timing_json_path).write_text(
                json.dumps(timing_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        if results_json_path:
            write_vlm_results_json(rows, results_json_path, wall_sec=wall_sec, workers=workers)
            logger.info("VLM 结果已保存: %s (%d 条)", results_json_path, len(rows))
        return rows

    @staticmethod
    def _log_result(
        label: str,
        out: Optional[str],
        summary: Optional[str],
        yolo_cls: str,
        elapsed: float,
    ) -> None:
        """将单次识别结果格式化写入日志。

        Args:
            label: 裁剪图文件名，用作日志标识。
            out: 规整后的 JSON 字符串或 ``"无"``。
            summary: 模型描述文本。
            yolo_cls: YOLO 检测类别，用于格式化原始内容行。
            elapsed: 调用耗时（秒）。
        """
        logger.info("VLM [%s] %.2fs", label, elapsed)
        if summary:
            logger.info("【描述】%s", summary)
        if out == "":
            logger.info("VLM 重试耗尽，content 为空（保留 YOLO 分类）")
            return
        if not out or out == "无":
            logger.info("无")
            return
        parsed = json.loads(out)
        raw_lines = format_raw_content_lines(parsed, yolo_cls)
        if raw_lines:
            logger.info("【原始内容】\n%s", "\n".join(raw_lines))
