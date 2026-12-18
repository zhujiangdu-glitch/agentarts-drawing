"""Gateway HTTP 客户端：推理与规则只走 :8080，避免浏览器跨域。"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests


class GatewayClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout_sec: float = 120,
        poll_interval_sec: float = 2.0,
        poll_timeout_sec: float = 7200,
        internal_token: str = "",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_sec = timeout_sec
        self.poll_interval_sec = poll_interval_sec
        self.poll_timeout_sec = poll_timeout_sec
        self._s = requests.Session()
        token = (internal_token or os.environ.get("REVIEW_INTERNAL_TOKEN") or "").strip()
        if token:
            self._s.headers["X-Review-Internal-Token"] = token

    def health(self) -> Dict[str, Any]:
        r = self._s.get(f"{self.base_url}/health", timeout=min(10, self.timeout_sec))
        r.raise_for_status()
        return r.json() if r.content else {"status": "ok"}

    def list_rule_packages(self) -> List[Dict[str, Any]]:
        r = self._s.get(f"{self.base_url}/api/rule-packages", timeout=self.timeout_sec)
        r.raise_for_status()
        data = r.json()
        return list(data) if isinstance(data, list) else []

    def list_rules(self) -> List[Dict[str, Any]]:
        r = self._s.get(f"{self.base_url}/api/rules", timeout=self.timeout_sec)
        r.raise_for_status()
        data = r.json()
        return list(data) if isinstance(data, list) else []

    def resolve_package_rule_ids(self, package_ids: List[str], *, enabled_only: bool = True) -> List[str]:
        """与 RuleRegistry / Demo 前端逻辑对齐：本地展开规则包。"""
        rules = self.list_rules()
        ids: List[str] = []
        seen = set()
        for pkg in package_ids or []:
            if pkg == "all_rules":
                for rule in rules:
                    if enabled_only and not rule.get("enabled", True):
                        continue
                    rid = str(rule.get("rule_id") or "")
                    if rid and rid not in seen:
                        seen.add(rid)
                        ids.append(rid)
                continue
            for rule in rules:
                if enabled_only and not rule.get("enabled", True):
                    continue
                pkg_ids = rule.get("package_ids")
                if isinstance(pkg_ids, list) and pkg_ids:
                    belongs = pkg in pkg_ids
                else:
                    belongs = (rule.get("package_id") or "all_rules") == pkg
                if not belongs:
                    continue
                rid = str(rule.get("rule_id") or "")
                if rid and rid not in seen:
                    seen.add(rid)
                    ids.append(rid)
        return ids

    def create_job_from_path(
        self,
        image_path: str | Path,
        rule_ids: List[str],
        *,
        pages: str = "1",
        parse_tracks: Optional[List[str]] = None,
        source_filename: str = "",
        task_name: str = "",
        origin: str = "eval",
    ) -> Dict[str, Any]:
        """JSON 创建：路径须对本机 gateway 可见（同机 eval 数据集绝对路径）。

        parse_tracks 显式传入时只解析所列轨（不预跑另一轨）。
        origin=eval 时 8080 历史/报告默认不展示。
        """
        payload: Dict[str, Any] = {
            "image_path": str(Path(image_path).resolve()),
            "rule_ids": list(rule_ids),
            "pages": pages or "1",
            "origin": str(origin or "eval").strip().lower() or "eval",
        }
        if parse_tracks is not None:
            payload["parse_tracks"] = list(parse_tracks)
        if source_filename:
            payload["source_filename"] = str(source_filename)
        if task_name:
            payload["task_name"] = str(task_name)
        r = self._s.post(
            f"{self.base_url}/api/jobs",
            json=payload,
            timeout=self.timeout_sec,
        )
        if r.status_code >= 400:
            raise RuntimeError(f"创建任务失败 HTTP {r.status_code}: {r.text[:500]}")
        return r.json()

    def get_job(self, job_id: str) -> Dict[str, Any]:
        r = self._s.get(f"{self.base_url}/api/jobs/{job_id}", timeout=self.timeout_sec)
        if r.status_code == 404:
            raise FileNotFoundError(f"gateway 任务不存在: {job_id}")
        if r.status_code >= 400:
            raise RuntimeError(f"读取任务失败 HTTP {r.status_code}: {r.text[:300]}")
        return r.json()

    def create_job_from_text_areas(
        self,
        image_path: str | Path,
        rule_ids: List[str],
        text_areas: Dict[str, Any],
        *,
        pages: str = "1",
        source_filename: str = "",
        task_name: str = "",
        origin: str = "eval",
    ) -> Dict[str, Any]:
        """真值送审：把 GT-E 四块当作解析结果，只入队审核。"""
        payload: Dict[str, Any] = {
            "image_path": str(Path(image_path).resolve()),
            "rule_ids": list(rule_ids),
            "pages": pages or "1",
            "text_areas": text_areas or {},
            "origin": str(origin or "eval").strip().lower() or "eval",
        }
        if source_filename:
            payload["source_filename"] = str(source_filename)
        if task_name:
            payload["task_name"] = str(task_name)
        r = self._s.post(
            f"{self.base_url}/api/jobs/audit-from-text",
            json=payload,
            timeout=self.timeout_sec,
        )
        if r.status_code >= 400:
            raise RuntimeError(f"真值送审入队失败 HTTP {r.status_code}: {r.text[:500]}")
        return r.json()

    def create_job_from_annotations(
        self,
        image_path: str | Path,
        rule_ids: List[str],
        annotations: List[Dict[str, Any]],
        *,
        pages: str = "1",
        materialize_crops: bool = True,
        source_filename: str = "",
        task_name: str = "",
        origin: str = "eval",
    ) -> Dict[str, Any]:
        """标注真值送审：注入 annotations，只入队审核。"""
        payload: Dict[str, Any] = {
            "image_path": str(Path(image_path).resolve()),
            "rule_ids": list(rule_ids),
            "pages": pages or "1",
            "annotations": list(annotations or []),
            "materialize_crops": bool(materialize_crops),
            "origin": str(origin or "eval").strip().lower() or "eval",
        }
        if source_filename:
            payload["source_filename"] = str(source_filename)
        if task_name:
            payload["task_name"] = str(task_name)
        r = self._s.post(
            f"{self.base_url}/api/jobs/audit-from-annotations",
            json=payload,
            timeout=self.timeout_sec,
        )
        if r.status_code >= 400:
            raise RuntimeError(f"标注真值送审入队失败 HTTP {r.status_code}: {r.text[:500]}")
        return r.json()

    def clone_audit(self, source_job_id: str, rule_ids: List[str]) -> Dict[str, Any]:
        """克隆源 job 解析缓存到新任务，仅入队审核（不改写源 job）。"""
        r = self._s.post(
            f"{self.base_url}/api/jobs/{source_job_id}/clone-audit",
            json={"rule_ids": list(rule_ids)},
            timeout=self.timeout_sec,
        )
        if r.status_code == 404:
            raise FileNotFoundError(f"gateway 源任务不存在: {source_job_id}")
        if r.status_code >= 400:
            raise RuntimeError(f"克隆审核失败 HTTP {r.status_code}: {r.text[:500]}")
        return r.json()

    def table_tag(self, job_id: str, *, timeout_sec: Optional[float] = None) -> Dict[str, Any]:
        """旁路仅打标：复用 job crops，调用 gateway → text-extract Stage4a。"""
        to = float(timeout_sec if timeout_sec is not None else max(self.timeout_sec, 360))
        # (connect, read)：避免对端半关闭后 read 无限挂起
        r = self._s.post(
            f"{self.base_url}/api/jobs/{job_id}/table-tag",
            timeout=(min(30.0, to), to),
        )
        if r.status_code == 404:
            raise FileNotFoundError(f"gateway 任务不存在: {job_id}")
        if r.status_code >= 400:
            raise RuntimeError(f"table-tag 失败 HTTP {r.status_code}: {r.text[:500]}")
        data = r.json() if r.content else {}
        if not isinstance(data, dict):
            raise RuntimeError("table-tag 返回非 JSON 对象")
        return data

    def table_tag_dir(self, text_coord_dir: str, *, timeout_sec: Optional[float] = None) -> Dict[str, Any]:
        """旁路仅打标：直接指定 text_coord 目录（job 已删但产物仍在时）。"""
        to = float(timeout_sec if timeout_sec is not None else max(self.timeout_sec, 360))
        r = self._s.post(
            f"{self.base_url}/api/table-tag",
            json={"text_coord_dir": text_coord_dir, "write_stage4": False},
            timeout=(min(30.0, to), to),
        )
        if r.status_code >= 400:
            raise RuntimeError(f"table-tag-dir 失败 HTTP {r.status_code}: {r.text[:500]}")
        data = r.json() if r.content else {}
        if not isinstance(data, dict):
            raise RuntimeError("table-tag-dir 返回非 JSON 对象")
        return data

    def table_extract_dir(
        self,
        text_coord_dir: str,
        *,
        tags_by_crop: Optional[Dict[str, Any]] = None,
        timeout_sec: Optional[float] = None,
    ) -> Dict[str, Any]:
        """旁路结构化：预设 tags → OCR + Stage4b 抽取。"""
        to = float(timeout_sec if timeout_sec is not None else max(self.timeout_sec, 900))
        r = self._s.post(
            f"{self.base_url}/api/table-extract",
            json={
                "text_coord_dir": text_coord_dir,
                "tags_by_crop": tags_by_crop or {},
            },
            timeout=(min(30.0, to), to),
        )
        if r.status_code >= 400:
            raise RuntimeError(f"table-extract-dir 失败 HTTP {r.status_code}: {r.text[:500]}")
        data = r.json() if r.content else {}
        if not isinstance(data, dict):
            raise RuntimeError("table-extract-dir 返回非 JSON 对象")
        return data

    def get_parse(self, job_id: str) -> Dict[str, Any]:
        r = self._s.get(f"{self.base_url}/api/jobs/{job_id}/parse", timeout=self.timeout_sec)
        r.raise_for_status()
        return r.json()

    def wait_job(
        self,
        job_id: str,
        *,
        ok_statuses: Optional[set] = None,
        on_tick: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """轮询至 DONE/FAILED 或超时。"""
        terminal = ok_statuses or {"DONE", "FAILED"}
        t0 = time.time()
        last: Dict[str, Any] = {}
        consecutive_err = 0
        while True:
            try:
                last = self.get_job(job_id)
                consecutive_err = 0
            except FileNotFoundError:
                raise
            except Exception as exc:  # noqa: BLE001
                consecutive_err += 1
                if consecutive_err >= 5:
                    raise RuntimeError(f"连续读取任务失败: {exc}") from exc
                time.sleep(self.poll_interval_sec)
                continue
            status = str(last.get("status") or "").upper()
            if on_tick:
                on_tick(last)
            if status in terminal:
                return last
            if time.time() - t0 > self.poll_timeout_sec:
                raise TimeoutError(f"等待任务 {job_id} 超时 status={status}")
            time.sleep(self.poll_interval_sec)

    def export_full_url(self, job_id: str) -> str:
        return f"{self.base_url}/api/jobs/{job_id}/export-full"
