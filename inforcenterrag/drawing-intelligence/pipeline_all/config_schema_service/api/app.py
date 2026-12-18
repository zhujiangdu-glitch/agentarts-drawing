"""[SERVICE-SHELL][SHARED-DATA] config-schema-service FastAPI。

薄封装 TemplateConfigManager；核心逻辑在 config_schema_service.template_config。
data_dir 与 gateway 共用 drawing_review_service/data/（template_config、style_config）。
对外 /v1/template-config/*；gateway 代理为 /api/template-config/*。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List

from fastapi import FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.logging.job_context import setup_job_logging_from_config
from config_schema_service.template_config.manager import TemplateConfigManager
from config_schema_service.style_config.manager import StyleConfigManager
from config_schema_service.config import load_config

_cfg = load_config()
setup_job_logging_from_config(_cfg)
_manager = TemplateConfigManager(_cfg)
_style_manager = StyleConfigManager(_cfg)

app = FastAPI(title="config-schema-service", version="0.1.0")


class TemplateFieldsUpdateRequest(BaseModel):
    area: str = Field(..., description="title_block | bom | revisions")
    fields: List[str] | None = None
    add_field: str | None = None
    clear: bool = False


class StyleFontWriteRequest(BaseModel):
    name: str = Field(..., description="字体名称（审核直接比对）")


class StyleFontUpdateRequest(BaseModel):
    name: str | None = None


class StyleColorWriteRequest(BaseModel):
    color: str = Field(..., description="#RRGGBB 或 r=255,g=0,b=0")


class StyleColorUpdateRequest(BaseModel):
    color: str | None = None


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok", "service": "config-schema-service"}


@app.get("/v1/template-config")
def get_template_config() -> Dict[str, Any]:
    return _manager.api_payload()


@app.post("/v1/template-config/upload")
async def upload_template_config(files: List[UploadFile] = File(...)) -> Dict[str, Any]:
    if not files:
        raise HTTPException(status_code=400, detail="请上传至少一个 PDF / 图片文件")
    from drawing_review_service.parse.input_resolver import IMAGE_EXTENSIONS

    allowed = {".pdf"} | {ext.lower() for ext in IMAGE_EXTENSIONS}
    batch: List[tuple[str, bytes]] = []
    for f in files:
        name = f.filename or ""
        suffix = Path(name).suffix.lower() if name else ""
        if not name or suffix not in allowed:
            raise HTTPException(
                status_code=400,
                detail=f"仅支持 PDF / 图片（{', '.join(sorted(allowed))}）: {name or '未知文件'}",
            )
        content = await f.read()
        if not content:
            raise HTTPException(status_code=400, detail=f"文件为空: {f.filename}")
        batch.append((f.filename, content))
    try:
        return _manager.upload_templates(batch)
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.patch("/v1/template-config/fields")
def update_template_fields(req: TemplateFieldsUpdateRequest) -> Dict[str, Any]:
    try:
        return _manager.update_fields(
            req.area,
            fields=req.fields,
            add_field=req.add_field,
            clear=req.clear,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.delete("/v1/template-config/templates/{template_id}")
def delete_template_config_record(template_id: str) -> Dict[str, Any]:
    try:
        return _manager.delete_template(template_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.get("/v1/style-config")
def get_style_config() -> Dict[str, Any]:
    return _style_manager.api_payload()


@app.post("/v1/style-config/fonts")
def add_style_font(req: StyleFontWriteRequest) -> Dict[str, Any]:
    try:
        return _style_manager.add_font(name=req.name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.patch("/v1/style-config/fonts/{entry_id}")
def update_style_font(entry_id: str, req: StyleFontUpdateRequest) -> Dict[str, Any]:
    try:
        return _style_manager.update_font(
            entry_id,
            name=req.name,
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.delete("/v1/style-config/fonts/{entry_id}")
def delete_style_font(entry_id: str) -> Dict[str, Any]:
    try:
        return _style_manager.remove_font(entry_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.post("/v1/style-config/colors")
def add_style_color(req: StyleColorWriteRequest) -> Dict[str, Any]:
    try:
        return _style_manager.add_color(color=req.color)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.patch("/v1/style-config/colors/{entry_id}")
def update_style_color(entry_id: str, req: StyleColorUpdateRequest) -> Dict[str, Any]:
    try:
        return _style_manager.update_color(
            entry_id,
            color=req.color,
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.delete("/v1/style-config/colors/{entry_id}")
def delete_style_color(entry_id: str) -> Dict[str, Any]:
    try:
        return _style_manager.remove_color(entry_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
