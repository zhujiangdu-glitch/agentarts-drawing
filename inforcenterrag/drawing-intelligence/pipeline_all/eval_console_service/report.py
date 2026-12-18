"""实验报告：定量汇总（A/T/E/C + 耗时）+ GT-C 明细。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, TYPE_CHECKING

from eval_console_service.latency import latency_from_manifest

if TYPE_CHECKING:
    from eval_console_service.runs import RunStore

_AREA_ZH = {
    "title_block": "标题栏",
    "bom": "明细栏",
    "revisions": "变更栏",
    "additional_block": "附加栏",
    "technical_requirements": "技术要求",
}


def compare_gt_c(pred_status: str, expected_status: str) -> bool:
    return (pred_status or "").upper() == (expected_status or "").upper()


def _pct(v: Any) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v) * 100:.1f}%"
    except (TypeError, ValueError):
        return "—"


def _match_block(block: Optional[Dict[str, Any]]) -> str:
    if not block or not block.get("total"):
        return "—"
    m, n = int(block.get("match") or 0), int(block.get("total") or 0)
    if not n:
        return "—"
    return f"{_pct(block.get('rate'))}（{m}/{n}）"


def _tag_wrong_rate(t_micro: Dict[str, Any]) -> Optional[float]:
    scored = int(t_micro.get("scored_n") or 0)
    exact = int(t_micro.get("exact_n") or 0)
    if not scored:
        return None
    return (scored - exact) / scored


def _render_metrics_summary(m: Dict[str, Any]) -> List[str]:
    """由 run_metrics_summary 渲染 §2 定量汇总。"""
    cov = m.get("coverage") or {}
    gt_a = m.get("gt_a") or {}
    gt_t = m.get("gt_t") or {}
    gt_e = m.get("gt_e") or {}
    gt_c = m.get("gt_c") or {}
    timing = m.get("timing") or {}
    a_micro = (gt_a.get("micro") or {}) if isinstance(gt_a.get("micro"), dict) else {}
    a_table = (gt_a.get("table") or {}) if isinstance(gt_a.get("table"), dict) else {}
    t_micro = (gt_t.get("micro") or {}) if isinstance(gt_t.get("micro"), dict) else {}
    e_micro = (gt_e.get("micro") or {}) if isinstance(gt_e.get("micro"), dict) else {}
    e_cell = (e_micro.get("cell") or {}) if isinstance(e_micro.get("cell"), dict) else {}
    t_wrong = _tag_wrong_rate(t_micro)
    t_wrong_n = max(0, int(t_micro.get("scored_n") or 0) - int(t_micro.get("exact_n") or 0))

    lines: List[str] = [
        "## 2. 定量结果汇总",
        "",
        "> 与控制台「D 量化结果」同口径。无对应真值的图纸/条目**不计入分母**，仍可在控制台按图查看。",
        "",
        "链路：**版面检测 → 语义标签确认 → 字段结构化 → 审核对错**（各环节真值不同，勿混看）。",
        "",
        "### 2.0 全流程耗时",
        "",
    ]
    run_sec = timing.get("run_total_sec")
    if run_sec is not None:
        lines.append(f"- **墙钟总耗时**：{run_sec} 秒")
    else:
        lines.append("- **墙钟总耗时**：—（Run 未完成或未记录）")
    lines.append(f"- **运行条件**：{timing.get('mode_zh') or '—'}")
    if timing.get("note"):
        lines.append(f"- {timing.get('note')}")
    lines.extend(
        [
            "",
            f"- 本批图纸：**{cov.get('drawings_total', 0)}** 张；失败 **{cov.get('drawings_failed', 0)}** 张",
            "",
            "### 2.1 版面检测（版面真值 · GT-A）",
            "",
            f"- 查全率：**{_pct(a_micro.get('recall'))}**（抽对 {a_micro.get('tp', 0)} · 漏检 {a_micro.get('fn', 0)}）",
            f"- 查准率：**{_pct(a_micro.get('precision'))}**（抽对 {a_micro.get('tp', 0)} · 多检 {a_micro.get('fp', 0)}）",
            f"- 表格漏检率：**{_pct(a_table.get('miss_rate'))}**（{a_table.get('fn', 0)}/{a_table.get('gt_n', 0)}）",
            f"- 已有版面真值：**{(cov.get('gt_a') or {}).get('with_gt', 0)}** 张",
            "",
            "### 2.2 语义标签确认（打标真值 · GT-T）",
            "",
            f"- 完全正确：**{_pct(t_micro.get('exact_rate'))}**（{t_micro.get('exact_n', 0)}/{t_micro.get('scored_n', 0)}）",
            f"- 完全没选对：**{_pct(t_micro.get('none_correct_rate'))}**（{t_micro.get('none_correct_n', 0)}）",
            f"- 少选或多选：**{_pct(t_micro.get('partial_rate'))}**（{t_micro.get('partial_n', 0)}）",
            f"- 已有打标真值：**{(cov.get('gt_t') or {}).get('with_gt', 0)}** 张",
            "",
            "> 可标标签：标题栏、明细栏、明细续列、变更栏、附加栏、杂质/其它；注记固定「技术要求」。",
            "> 明细组组内互斥；变更一律「变更栏」（空表头也算；历史「变更仅表头」读时并入）；杂质/与其它业务标签互斥。",
            "",
            "### 2.3 字段结构化（字段真值 · GT-E）",
            "",
            "> 全链路 pred vs GT-E；行/字段级 micro 为主，附格子级。无「按图平均」。",
            "",
            f"- 行 F1：**{_pct(e_micro.get('f1'))}** · Precision：**{_pct(e_micro.get('precision'))}** · Recall：**{_pct(e_micro.get('recall'))}**",
            f"- 格 F1：**{_pct(e_cell.get('f1'))}** · P：**{_pct(e_cell.get('precision'))}** · R：**{_pct(e_cell.get('recall'))}**",
            f"- 已有字段真值：**{(cov.get('gt_e') or {}).get('with_gt', 0)}** 张",
            "",
        ]
    )
    by_area = (gt_e.get("by_area") or {}) if isinstance(gt_e.get("by_area"), dict) else {}
    if by_area:
        lines.extend(
            [
                "| 区域 | 行 F1 | Precision | Recall | 格 F1 |",
                "|------|-------|-----------|--------|-------|",
            ]
        )
        for k, label in _AREA_ZH.items():
            block = by_area.get(k) or {}
            mi = block.get("micro") if isinstance(block.get("micro"), dict) else block
            if not isinstance(mi, dict):
                mi = {}
            cell = block.get("cell") if isinstance(block.get("cell"), dict) else {}
            lines.append(
                f"| {label} | {_pct(mi.get('f1'))} | {_pct(mi.get('precision'))} | "
                f"{_pct(mi.get('recall'))} | {_pct(cell.get('f1'))} |"
            )
        lines.append("")

    lines.extend(
        [
            "### 2.4 审核对错（审核真值 · GT-C 汇总）",
            "",
            f"- 文本规则：**{_match_block(gt_c.get('text'))}**",
            f"- 标注类规则：**{_match_block(gt_c.get('annotation'))}**",
            f"- 已有审核真值：**{(cov.get('gt_c') or {}).get('with_gt', 0)}** 张",
            "",
        ]
    )
    slots = m.get("audit_slots") if isinstance(m.get("audit_slots"), dict) else None
    if slots and slots.get("slots_n"):
        lines.extend(
            [
                f"- 审核判断总次数：**{slots.get('slots_n')}**"
                f"（{slots.get('drawings_n', 0)} 张 × {slots.get('rules_n', 0)} 条文本规则）",
                f"- 实际送审：**{slots.get('audited_n', 0)}**"
                f"（通过 {slots.get('pass_n', 0)} · 不通过 {slots.get('fail_n', 0)}）"
                f" · 跳过：**{slots.get('skip_n', 0)}**",
                "",
            ]
        )
    lines.extend(
        [
            "明细见 **§6**（逐图 × 逐规则）。",
            "",
        ]
    )
    oracle = m.get("gt_c_oracle") if isinstance(m.get("gt_c_oracle"), dict) else None
    if oracle and oracle.get("scored_n") is not None:
        is_oracle_run = str(m.get("audit_source") or "").strip().lower() in {"gt_e", "gt_ann"}
        if is_oracle_run:
            is_ann = str(m.get("audit_source") or "").strip().lower() == "gt_ann"
            if is_ann:
                lines.extend(
                    [
                        "### 2.5 审核节点（标注真值送审 vs GT-C · 实例级）",
                        "",
                        "> 输入为标注解析全量包；NL 吃切图，结构化吃 recognition。无 GT-C 不计分母。",
                        "",
                        f"- 已评条数：**{oracle.get('scored_n', 0)}**（未标 {oracle.get('unlabeled_n', 0)}）",
                        f"- 缺：**{oracle.get('missing_n', 0)}**（该审却跳过）",
                        f"- 多：**{oracle.get('extra_n', 0)}**（该跳却送审）",
                        f"- 该跳过：**{oracle.get('skip_ok_n', 0)}**",
                        f"- 内容对：**{oracle.get('content_ok_n', 0)}** · 错：**{oracle.get('content_wrong_n', 0)}**",
                        "",
                    ]
                )
            else:
                lines.extend(
                    [
                        "### 2.5 审核节点（文本真值送审 vs GT-C）",
                        "",
                        "> 输入为字段真值 GT-E，不含上游推理误差。无 GT-C 的规则不计分母。",
                        "",
                        f"- 已评条数：**{oracle.get('scored_n', 0)}**（未标 {oracle.get('unlabeled_n', 0)}）",
                        f"- 缺：**{oracle.get('missing_n', 0)}**（该审却跳过）",
                        f"- 多：**{oracle.get('extra_n', 0)}**（该跳却送审）",
                        f"- 该跳过：**{oracle.get('skip_ok_n', 0)}**",
                        f"- 内容对：**{oracle.get('content_ok_n', 0)}** · 错：**{oracle.get('content_wrong_n', 0)}**",
                        "",
                    ]
                )
        else:
            lines.extend(
                [
                    "### 2.5 链路审核细分（推理结论 vs GT-C）",
                    "",
                    "> 消费推理解析后的审核结论相对 GT-C；**含上游误差**，不是审核模块单独的分。"
                    " 无 GT-C 的规则不计分母。评审核节点请看真值送审 Run。",
                    "",
                    f"- 已评条数：**{oracle.get('scored_n', 0)}**（未标 {oracle.get('unlabeled_n', 0)}）",
                    f"- 漏审：**{oracle.get('missing_n', 0)}**（该审却跳过）",
                    f"- 多审：**{oracle.get('extra_n', 0)}**（该跳却送审）",
                    f"- 该跳过：**{oracle.get('skip_ok_n', 0)}**",
                    f"- 内容对：**{oracle.get('content_ok_n', 0)}** · 内容错：**{oracle.get('content_wrong_n', 0)}**",
                    "",
                ]
            )
    return lines


def render_gt_c_report(store: "RunStore", man: Dict[str, Any]) -> str:
    run_id = man.get("run_id")
    dataset_id = man.get("dataset_id")
    model = man.get("model") if isinstance(man.get("model"), dict) else {}
    llm = model.get("llm") if isinstance(model.get("llm"), dict) else {}
    vlm = model.get("vlm") if isinstance(model.get("vlm"), dict) else {}
    provider_id = str(model.get("provider_id") or llm.get("provider") or vlm.get("provider") or "—")
    llm_model = str(llm.get("model_name") or "—")
    vlm_model = str(vlm.get("model_name") or "—")
    llm_base = str(llm.get("api_base_url") or "—")
    vlm_base = str(vlm.get("api_base_url") or "—")
    lines: List[str] = [
        "# 图纸智能审核 · 量化实验报告",
        "",
        "> 由 eval-console 自动生成。缺 GT 的环节保留占位，不编造指标。",
        "",
        "## 0. 摘要",
        "",
        f"- **run_id**: `{run_id}`",
        f"- **name**: `{man.get('name') or run_id}`",
        f"- **dataset_id**: `{dataset_id}`",
        f"- **status**: `{man.get('status')}`",
        f"- **platform**: `{provider_id}`",
        f"- **llm_model**: `{llm_model}`",
        f"- **vlm_model**: `{vlm_model}`",
        f"- **package_ids**: `{man.get('package_ids')}`",
        f"- **package_names**: `{man.get('package_names') or man.get('package_ids')}`",
        f"- **reuse_parse**: `{bool(man.get('reuse_parse'))}`",
        f"- **audit_source**: `{man.get('audit_source') or 'pred'}`"
        + ("（真值送审：审核吃 GT-E）" if str(man.get("audit_source") or "") == "gt_e" else ""),
        f"- **rules_hash**: `{man.get('rules_hash') or 'N/A'}`",
        f"- **created_at**: `{man.get('created_at')}`",
        "",
        "## 1. 实验设置",
        "",
        "| 项 | 值 |",
        "|----|----|",
        f"| run_id | `{run_id}` |",
        f"| dataset_id | `{dataset_id}` |",
        f"| 平台 provider | `{provider_id}` |",
        f"| LLM 模型 | `{llm_model}` |",
        f"| LLM 端点 | `{llm_base}` |",
        f"| VLM 模型 | `{vlm_model}` |",
        f"| VLM 端点 | `{vlm_base}` |",
        f"| rule_ids 数 | {len(man.get('rule_ids') or [])} |",
        f"| drawings | {len(man.get('drawings') or [])} |",
        "",
        "### 1.2 链路环节对照",
        "",
        "| 环节 | 真值 | 报告章节 |",
        "|------|------|----------|",
        "| 版面检测 | 版面真值 (GT-A) | §2.1 |",
        "| 语义标签确认 | 打标真值 (GT-T) | §2.2 |",
        "| 字段结构化 | 字段真值 (GT-E) | §2.3 |",
        "| 模型审核 | 审核真值 (GT-C) | §2.4 / §6 |",
        "",
    ]

    metrics_block: List[str] = []
    try:
        summary = store.run_metrics_summary(str(run_id))
        metrics_block = _render_metrics_summary(summary)
    except Exception as exc:  # noqa: BLE001
        metrics_block = [
            "## 2. 定量结果汇总",
            "",
            f"（汇总计算失败: {exc}）",
            "",
        ]
    lines.extend(metrics_block)

    lines.extend(
        [
            "## 6. 审核明细（GT-C）",
            "",
            "| drawing_id | rule_id | pred | expected | match |",
            "|------------|---------|------|----------|-------|",
        ]
    )
    total = matched = missing_gt = 0
    details: List[str] = []
    error_cases: List[str] = []
    for entry in man.get("drawings") or []:
        did = str(entry.get("drawing_id"))
        fc = entry.get("failure_class") or ""
        if entry.get("status") == "FAILED":
            details.append(f"- `{did}` run 失败 class=`{fc}`: {entry.get('error')}")
            continue
        try:
            trace = store.drawing_trace(str(run_id), did)
        except Exception as exc:  # noqa: BLE001
            details.append(f"- `{did}` 读取失败: {exc}")
            continue
        pred = trace.get("pred_report") or {}
        results = pred.get("results") or []
        gt_map: Dict[str, Any] = trace.get("gt_c") or {}
        if not results:
            details.append(f"- `{did}` 无 pred 审核结果（status={entry.get('status')}）")
            continue
        for r in results:
            rid = str(r.get("rule_id") or "")
            pred_st = str(r.get("audit_status") or "")
            gt = gt_map.get(rid)
            if not gt:
                missing_gt += 1
                lines.append(f"| `{did}` | `{rid}` | {pred_st} | _(无GT)_ | — |")
                continue
            exp = str(gt.get("expected_status") or "")
            ok = compare_gt_c(pred_st, exp)
            total += 1
            if ok:
                matched += 1
            else:
                error_cases.append(f"- `{did}` / `{rid}`: pred={pred_st} expected={exp}")
            lines.append(
                f"| `{did}` | `{rid}` | {pred_st} | {exp} | {'✓' if ok else '✗'} |"
            )
    acc = f"{(matched / total * 100):.1f}%" if total else "N/A（尚无 GT-C）"
    lines.extend(
        [
            "",
            f"- 有 GT 比对条数: **{total}**",
            f"- 命中条数: **{matched}**",
            f"- GT-C 准确率: **{acc}**",
            f"- 缺少 GT 的 pred 条数: **{missing_gt}**",
            "",
            "> 审核内容 FAIL（规则未通过）≠ 控制台/infra 失败。",
            "",
            "## 7. 耗时（不依赖 GT）",
            "",
        ]
    )
    lat = latency_from_manifest(man)
    active = lat.get("active") or lat.get("wall_clock") or {}
    queue = lat.get("queue_wait") or {}
    with_q = lat.get("with_queue") or {}
    lines.extend(
        [
            "单图耗时说明：",
            "",
            "- **有效**：进入该图 wait 到完成（解析+审核，不含本地并发排队）",
            "- **排队**：入队后等到开始 wait 的时间",
            "- **含排队合计**：有效 + 排队（更接近端到端墙钟）",
            "",
            "### 7.0 汇总",
            "",
            "| 口径 | 样本数 | 均值 | P50 | P95 | max |",
            "|------|--------|------|-----|-----|-----|",
            f"| 有效 | {active.get('count', 0)} | {active.get('mean')} | {active.get('p50')} | {active.get('p95')} | {active.get('max')} |",
            f"| 排队 | {queue.get('count', 0)} | {queue.get('mean')} | {queue.get('p50')} | {queue.get('p95')} | {queue.get('max')} |",
            f"| 含排队合计 | {with_q.get('count', 0)} | {with_q.get('mean')} | {with_q.get('p50')} | {with_q.get('p95')} | {with_q.get('max')} |",
            "",
            f"- **本次实验总耗时（Run 墙钟）**: `{lat.get('run_total_sec')}` s（created_at → finished_at）",
            "",
        ]
    )
    stage_labels = {
        "parse_text_sec": "文本区域解析",
        "parse_ann_sec": "标注信息解析",
        "audit_text_sec": "文本轨审核",
        "audit_ann_sec": "标注轨审核",
        "parse_sec": "解析合计",
        "audit_sec": "审核合计",
    }
    if lat.get("stages"):
        lines.append("### 7.1 分轨（跳过/复用不计时）")
        lines.append("")
        lines.append("| 阶段 | count | mean | p50 | p95 |")
        lines.append("|------|-------|------|-----|-----|")
        for k, s in (lat.get("stages") or {}).items():
            label = stage_labels.get(k, k)
            lines.append(
                f"| {label} (`{k}`) | {s.get('count')} | {s.get('mean')} | {s.get('p50')} | {s.get('p95')} |"
            )
        lines.append("")

    per = lat.get("per_drawing") or []
    if per:
        lines.append("### 7.2 分图纸明细")
        lines.append("")
        lines.append(
            "| drawing_id | 有效 | 排队 | 含排队 | 文本解析 | 标注解析 | 文本审核 | 标注审核 | 备注 |"
        )
        lines.append("|------------|------|------|--------|----------|----------|----------|----------|------|")
        for row in per:
            note_bits = []
            if row.get("reuse_parse"):
                note_bits.append("复用解析")
            if row.get("failure_class"):
                note_bits.append(str(row.get("failure_class")))
            lines.append(
                "| `{did}` | {a} | {q} | {wq} | {pt} | {pa} | {at} | {aa} | {note} |".format(
                    did=row.get("drawing_id") or "",
                    a=row.get("active_sec") if row.get("active_sec") is not None else "—",
                    q=row.get("queue_wait_sec") if row.get("queue_wait_sec") is not None else "—",
                    wq=row.get("elapsed_with_queue_sec")
                    if row.get("elapsed_with_queue_sec") is not None
                    else "—",
                    pt=row.get("parse_text_sec") if row.get("parse_text_sec") is not None else "—",
                    pa=row.get("parse_ann_sec") if row.get("parse_ann_sec") is not None else "—",
                    at=row.get("audit_text_sec") if row.get("audit_text_sec") is not None else "—",
                    aa=row.get("audit_ann_sec") if row.get("audit_ann_sec") is not None else "—",
                    note=" · ".join(note_bits) or "—",
                )
            )
        lines.append("")

    lines.extend(
        [
            "## 8. 错误 case（GT-C 不一致）",
            "",
        ]
    )
    if error_cases:
        lines.extend(error_cases)
    else:
        lines.append("（无，或尚无 GT-C）")
    lines.append("")
    if details:
        lines.append("## 备注")
        lines.append("")
        lines.extend(details)
        lines.append("")
    return "\n".join(lines)
