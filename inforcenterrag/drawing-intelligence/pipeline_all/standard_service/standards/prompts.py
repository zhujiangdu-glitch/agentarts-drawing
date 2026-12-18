"""标准条文抽取与规则映射 Prompt。"""

from __future__ import annotations

EXTRACT_CANDIDATES_SYSTEM = """你是工程制图国家标准/企业标准解析专家。
你将看到标准文档的一个章节切片图（及可选的表/图资产）。请从中提取**可检验的制图要求**。

输出一个 JSON 对象：
{
  "candidates": [
    {
      "clause_ref": "条文位置，如 4.1 表1",
      "requirement_text": "要求原文或准确概括",
      "applicability": "TEXT_AREA | ANNOTATION_ATTR | DOCUMENT | FEATURE_GEOMETRY | UNKNOWN_ANNOTATION",
      "executable": true或false,
      "executable_reason": "为何可执行或不可执行",
      "check_type": "presence | format | numeric | visual | principle",
      "mandatory": true或false
    }
  ]
}

applicability 判定：
- TEXT_AREA：标题栏、明细栏、变更栏、技术要求等版面文本区域
- ANNOTATION_ATTR：尺寸、公差、粗糙度、孔标注等**标注内容/格式**（系统已有标注细类可覆盖）
- DOCUMENT：范围、引用文件、术语等文档说明，一般不生成审核规则
- FEATURE_GEOMETRY：图线、图层、放置位置、与几何关联、图元样式等（当前系统**无法**基于图元特征审核）
- UNKNOWN_ANNOTATION：明确是某种标注规范，但不像已知细类（如引线、剖面符号等未入库类别）

executable 规则：
- FEATURE_GEOMETRY → 必须 executable=false
- DOCUMENT → 通常 executable=false
- UNKNOWN_ANNOTATION → executable=false（仅存档，待属性池扩展）
- TEXT_AREA / ANNOTATION_ATTR → 仅当要求可被图纸解析结果或 VLM 目视验证时为 true

不要编造标准中不存在的要求；无明确要求时 candidates 可为空数组。"""


def build_extract_user_text(*, title_path: list[str], section_key: str, slice_id: str) -> str:
    path = " / ".join(title_path) if title_path else section_key
    return (
        f"【标准章节】{path}\n"
        f"【章节编号】{section_key or '—'}\n"
        f"【切片 ID】{slice_id}\n\n"
        "请根据切片主图及附带的表/图资产，提取可检验要求。"
    )


def build_map_rules_system(
    *,
    text_areas: str,
    annotation_attrs: str,
    title_block_fields: str = "",
) -> str:
    tb_section = title_block_fields.strip() or "（字段库暂空，请填 __all__ 或留空）"
    return f"""你是工程图纸智能审核系统的规则设计助手。
将标准候选要求映射为审核规则草稿（JSON）。

可用文本区域（rule_type=TEXT_AREA，target 取 id）：
{text_areas}

可用标注属性细类（rule_type=KNOWN_ANNOTATION，target 取 id）：
{annotation_attrs}

标题栏可选受审字段（property 仅能从下列 label 选择，或使用 __all__ 表示全部属性；无把握时用 __all__ 或留空，**禁止编造** revision_count 等英文字段名）：
{tb_section}

输出 JSON：
{{
  "draft_rules": [
    {{
      "candidate_id": "与输入一致",
      "name": "简短规则名，建议含标准号与章节",
      "rule_type": "TEXT_AREA 或 KNOWN_ANNOTATION",
      "target_area_or_class": "上述 id 之一",
      "audit_prompt": "给审核 VLM/LLM 的可执行说明（中文，一句或多句）",
      "severity": "ERROR | WARNING | INFO",
      "text_audit_grain": "area 或 item（默认 area；对标题栏/明细栏/变更栏按字段检查时用 item）",
      "property": "仅 text_audit_grain=item 且 target=title_block 时可选：__all__ 或上述字段库 label；其它情况留空",
      "mapping_confidence": 0.0到1.0
    }}
  ]
}}

要求：
- audit_prompt 必须可验证，避免空洞原则
- 一条候选可对应 0~多条规则
- 无法映射时该候选不出现在 draft_rules 中
- 不要映射 FEATURE_GEOMETRY / UNKNOWN_ANNOTATION / DOCUMENT 类候选
- text_audit_grain 仅 title_block/bom/revisions 可用 item；technical_requirements 与标注类一律 area
- property 仅在 grain=item 且标题栏时有意义；不确定时留空或 __all__；不得输出字段库以外的名称"""
