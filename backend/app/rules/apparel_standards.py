"""Deterministic Chinese apparel compliance rules: GB 18401, GB/T 29862 & anti-fraud (REQ-010/011)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

# Standard code regex (e.g. GB/T 2664-2017, FZ/T 73018-2021, GB 18401-2010, QB/T 1615-2018, Q/XXX 001-2024)
EXEC_STANDARD_FORMAT_RE = re.compile(
    r"^(GB/T|GB|FZ/T|FZ|QB/T|QB|HG/T|DB\d+/T|T/[A-Z0-9]+|Q/[A-Z0-9]+)\s*[A-Z0-9.]+-\d{4}$"
)

# Current valid national/industry apparel standards
ACTIVE_EXEC_STANDARDS: dict[str, str] = {
    "GB 18401-2010": "国家纺织产品基本安全技术规范",
    "GB 31701-2015": "婴幼儿及儿童纺织产品安全技术规范",
    "GB/T 2660-2017": "衬衫",
    "GB/T 2662-2017": "棉服装",
    "GB/T 2664-2017": "男西服、大衣",
    "GB/T 2665-2017": "女西服、大衣",
    "GB/T 2666-2017": "西裤",
    "GB/T 14272-2021": "羽绒服装",
    "GB/T 18132-2016": "丝绸服装",
    "GB/T 22849-2024": "针织T恤衫",
    "GB/T 22853-2019": "针织运动服",
    "GB/T 29862-2013": "纺织品 纤维含量的标识",
    "FZ/T 43015-2021": "桑蚕丝针织服装",
    "FZ/T 73005-2021": "低含毛混纺及仿毛针织品",
    "FZ/T 73009-2021": "羊绒针织品",
    "FZ/T 73018-2021": "毛针织品",
    "FZ/T 73020-2019": "针织休闲服装",
    "FZ/T 73024-2014": "化纤针织内衣",
    "FZ/T 73026-2014": "针织裙、裙套",
    "FZ/T 81004-2022": "连衣裙、裙套",
    "FZ/T 81006-2017": "牛仔服装",
    "FZ/T 81007-2022": "单、夹服装",
    "FZ/T 81008-2021": "茄克衫",
    "FZ/T 81010-2018": "风衣",
    "QB/T 1615-2018": "皮革服装",
}

# Deprecated standards mapped to current active replacements (RULE-010 / TC-009)
DEPRECATED_EXEC_STANDARDS: dict[str, str] = {
    "GB 18401-2003": "GB 18401-2010",
    "GB/T 2660-2008": "GB/T 2660-2017",
    "GB/T 2662-2008": "GB/T 2662-2017",
    "GB/T 2664-2009": "GB/T 2664-2017",
    "GB/T 2665-2009": "GB/T 2665-2017",
    "GB/T 2666-2009": "GB/T 2666-2017",
    "GB/T 14272-2011": "GB/T 14272-2021",
    "GB/T 22849-2014": "GB/T 22849-2024",
    "FZ/T 73005-2012": "FZ/T 73005-2021",
    "FZ/T 73009-2009": "FZ/T 73009-2021",
    "FZ/T 73018-2012": "FZ/T 73018-2021",
    "FZ/T 81004-2012": "FZ/T 81004-2022",
    "FZ/T 81007-2012": "FZ/T 81007-2022",
    "FZ/T 81008-2011": "FZ/T 81008-2021",
    "FZ/T 81010-2009": "FZ/T 81010-2018",
}

# GB 18401 allowed safety classes by skin contact type
GB18401_ALLOWED_SAFETY_CLASSES: dict[str, frozenset[str]] = {
    "INFANT": frozenset({"A"}),
    "DIRECT_SKIN": frozenset({"A", "B"}),
    "NON_DIRECT": frozenset({"A", "B", "C"}),
}

# GB/T 29862 canonical academic fiber names
ACADEMIC_FIBER_NAMES: frozenset[str] = frozenset(
    {
        "绵羊毛",
        "山羊绒",
        "马海毛",
        "羊驼毛",
        "骆驼绒",
        "牦牛绒",
        "兔毛",
        "桑蚕丝",
        "柞蚕丝",
        "棉",
        "亚麻",
        "苎麻",
        "大麻",
        "聚酯纤维",
        "锦纶",
        "聚酰胺纤维",
        "粘纤",
        "粘胶纤维",
        "莱赛尔",
        "莫代尔",
        "氨纶",
        "聚氨酯弹性纤维",
        "腈纶",
        "聚丙烯腈纤维",
        "醋酯纤维",
        "三醋酯纤维",
        "铜氨纤维",
        "再生纤维素纤维",
        "聚乳酸纤维",
        "白鹅绒",
        "灰鹅绒",
        "白鸭绒",
        "灰鸭绒",
        "鹅绒",
        "鸭绒",
        "金属纤维",
        "其他纤维",
    }
)

# Non-academic colloquial aliases blocked per GB/T 29862 with exact replacement guidance
COLLOQUIAL_FIBER_ALIASES: dict[str, str] = {
    "涤纶": "聚酯纤维",
    "冰丝": "粘纤 或 莱赛尔",
    "牛奶丝": "聚酯纤维 或 再生蛋白纤维",
    "尼龙": "锦纶",
    "天丝": "莱赛尔",
    "人造棉": "粘纤",
    "人棉": "粘纤",
    "人丝": "粘纤",
    "人造丝": "粘纤",
    "纯棉": "棉",
    "全棉": "棉",
    "精梳棉": "棉",
    "羊毛": "绵羊毛",
    "澳毛": "绵羊毛",
    "羊绒": "山羊绒",
    "真丝": "桑蚕丝",
    "桑蚕真丝": "桑蚕丝",
    "莱卡": "氨纶",
    "氨纶丝": "氨纶",
    "莫代尔棉": "莫代尔 与 棉 分项标注",
    "雪纺": "聚酯纤维 或 桑蚕丝",
    "奥戴尔": "粘纤 或 莫代尔",
    "醋酸": "醋酯纤维",
    "法兰绒": "聚酯纤维 或 棉",
    "羽绒": "白鹅绒/灰鹅绒/白鸭绒/灰鸭绒（须注明绒子含量）",
}


@dataclass(frozen=True, slots=True)
class ControlledMaterialRule:
    """Mapping from marketing material keyword in product title to required GB/T 29862 fibers."""

    keyword: str
    required_fibers: frozenset[str]


# Ordered longest-first so specific terms match before shorter substrings
CONTROLLED_TITLE_MATERIALS: tuple[ControlledMaterialRule, ...] = (
    ControlledMaterialRule("山羊绒", frozenset({"山羊绒"})),
    ControlledMaterialRule("羊绒", frozenset({"山羊绒"})),
    ControlledMaterialRule("重磅真丝", frozenset({"桑蚕丝", "柞蚕丝"})),
    ControlledMaterialRule("桑蚕丝", frozenset({"桑蚕丝"})),
    ControlledMaterialRule("真丝", frozenset({"桑蚕丝", "柞蚕丝"})),
    ControlledMaterialRule("白鹅绒", frozenset({"白鹅绒"})),
    ControlledMaterialRule("鹅绒", frozenset({"白鹅绒", "灰鹅绒", "鹅绒"})),
    ControlledMaterialRule("白鸭绒", frozenset({"白鸭绒"})),
    ControlledMaterialRule("鸭绒", frozenset({"白鸭绒", "灰鸭绒", "鸭绒"})),
    ControlledMaterialRule("羽绒", frozenset({"白鹅绒", "灰鹅绒", "白鸭绒", "灰鸭绒", "鹅绒", "鸭绒"})),
    ControlledMaterialRule("绵羊毛", frozenset({"绵羊毛"})),
    ControlledMaterialRule("双面呢", frozenset({"绵羊毛", "山羊绒"})),
    ControlledMaterialRule("美利奴", frozenset({"绵羊毛"})),
    ControlledMaterialRule("澳毛", frozenset({"绵羊毛"})),
    ControlledMaterialRule("羊毛", frozenset({"绵羊毛", "山羊绒"})),
    ControlledMaterialRule("亚麻", frozenset({"亚麻"})),
    ControlledMaterialRule("苎麻", frozenset({"苎麻"})),
    ControlledMaterialRule("莱赛尔", frozenset({"莱赛尔"})),
    ControlledMaterialRule("天丝", frozenset({"莱赛尔"})),
    ControlledMaterialRule("莫代尔", frozenset({"莫代尔"})),
    ControlledMaterialRule("三醋酸", frozenset({"三醋酯纤维"})),
    ControlledMaterialRule("醋酸", frozenset({"醋酯纤维", "三醋酯纤维"})),
    ControlledMaterialRule("纯棉", frozenset({"棉"})),
    ControlledMaterialRule("全棉", frozenset({"棉"})),
)

# Advertising Law & platform extreme/forbidden marketing words
FORBIDDEN_AD_WORDS: tuple[str, ...] = (
    "全网销量第一",
    "销量第一",
    "全网第一",
    "第一品牌",
    "史上最低",
    "最顶级",
    "百分百不过敏",
    "绝无仅有",
    "包治百病",
    "永不起球",
    "永不缩水",
    "零甲醛",
    "国家级",
    "世界级",
    "顶级",
    "极品",
    "绝对",
    "包治",
    "最强",
    "最好",
    "第一",
)

_EXCLUSIVE_PREFIXES: tuple[str, ...] = ("100%", "100％", "百分百", "纯", "全")
_ONE_HUNDRED = Decimal("100.0")
_ZERO = Decimal("0.0")
_ONE_DECIMAL = Decimal("0.1")


def normalize_exec_standard(raw: str) -> str:
    """Normalize whitespace and uppercase standard code (e.g. 'gb/t  2664-2017' -> 'GB/T 2664-2017')."""
    compact = re.sub(r"\s+", " ", raw.strip().upper())
    # Ensure single space between prefix and number for GB/T, FZ/T, QB/T, GB
    return re.sub(r"^(GB/T|GB|FZ/T|FZ|QB/T|QB)\s*(\d)", r"\1 \2", compact)


@dataclass(slots=True)
class StandardCheckResult:
    """Result of REQ-010 execution standard & GB 18401 safety class validation."""

    passed: bool
    normalized_standard: str
    violations: list[str] = field(default_factory=list)
    recommended_replacement: str | None = None


@dataclass(slots=True)
class CompositionAndTitleCheckResult:
    """Result of REQ-011 GB/T 29862 composition sum, naming & title anti-fraud check."""

    passed: bool
    normalized_composition: list[dict[str, Any]] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)
    forbidden_words_hit: list[str] = field(default_factory=list)
    unverified_material_words: list[str] = field(default_factory=list)
    normalized_title_suggestion: str = ""


def validate_exec_standard_and_safety(
    *,
    exec_standard: str,
    safety_category: str,
    skin_contact_type: str,
    origin_type: str,
    customs_decl_url: str | None = None,
) -> StandardCheckResult:
    """Validate execution standard validity, GB 18401 safety class, and IMPORTED customs cert."""
    normalized_std = normalize_exec_standard(exec_standard) if exec_standard else ""
    safety_upper = (safety_category or "").strip().upper()
    skin_upper = (skin_contact_type or "").strip().upper()
    origin_upper = (origin_type or "").strip().upper()

    violations: list[str] = []
    recommended: str | None = None

    if not normalized_std:
        violations.append("服装执行标准号(exec_standard)不能为空")
    elif normalized_std in DEPRECATED_EXEC_STANDARDS:
        recommended = DEPRECATED_EXEC_STANDARDS[normalized_std]
        violations.append(
            f"执行标准 {normalized_std} 已废止，请替换为现行有效标准 {recommended}"
        )
    elif not EXEC_STANDARD_FORMAT_RE.match(normalized_std):
        violations.append(
            f"执行标准号格式不规范({normalized_std})，应为 GB/T、FZ/T、QB/T 等现行标准编号"
        )

    allowed_classes = GB18401_ALLOWED_SAFETY_CLASSES.get(skin_upper)
    if allowed_classes is None:
        violations.append(f"未知的穿着贴身属性: {skin_contact_type}")
    elif safety_upper not in allowed_classes:
        if skin_upper == "INFANT":
            violations.append(
                f"婴幼儿服饰(INFANT)安全技术类别必须为 A类，严禁选择 {safety_upper}类"
            )
        elif skin_upper == "DIRECT_SKIN":
            violations.append(
                f"直接接触皮肤服饰(DIRECT_SKIN)安全类别不得为 {safety_upper}类，须为 A类 或 B类"
            )
        else:
            violations.append(f"非法安全技术类别: {safety_category}（仅允许 A/B/C）")

    if origin_upper == "IMPORTED" and not (customs_decl_url and customs_decl_url.strip()):
        violations.append("进口商品(IMPORTED)必须上传进口报关单附件(customs_decl_url)")

    return StandardCheckResult(
        passed=(len(violations) == 0),
        normalized_standard=normalized_std,
        violations=violations,
        recommended_replacement=recommended,
    )


def _to_decimal_pct(raw_val: Any) -> Decimal | None:
    if isinstance(raw_val, bool) or raw_val is None:
        return None
    text_val = str(raw_val).strip().rstrip("%％")
    if not text_val:
        return None
    try:
        return Decimal(text_val).quantize(_ONE_DECIMAL)
    except (InvalidOperation, ValueError):
        return None


def validate_composition_and_title(
    *,
    fabric_composition: list[dict[str, Any]],
    standard_title: str,
) -> CompositionAndTitleCheckResult:
    """Validate GB/T 29862 fiber names, exact 100.0% per-part Decimal sum & title anti-fraud."""
    violations: list[str] = []
    normalized_parts: list[dict[str, Any]] = []
    all_present_fibers: set[str] = set()
    primary_part_fibers: dict[str, Decimal] = {}

    if not fabric_composition:
        violations.append("面料成分明细(fabric_composition_json)不能为空，须按部位录入纤维及占比")
    else:
        for idx, raw_part in enumerate(fabric_composition):
            part_name = str(raw_part.get("part", "")).strip()
            raw_fibers = raw_part.get("fibers")
            if not part_name:
                violations.append(f"第 {idx + 1} 个成分部位名称不能为空（如面料/里料/填充物）")
                continue
            if not isinstance(raw_fibers, list) or len(raw_fibers) == 0:
                violations.append(f"[{part_name}]部位纤维明细不能为空")
                continue

            part_sum = _ZERO
            part_fiber_map: dict[str, Decimal] = {}
            norm_fibers: list[dict[str, str]] = []

            for f_item in raw_fibers:
                if not isinstance(f_item, dict):
                    violations.append(f"[{part_name}]部位存在非法的纤维条目格式")
                    continue
                fname = str(f_item.get("name", "")).strip()
                pct = _to_decimal_pct(f_item.get("pct"))
                if not fname:
                    violations.append(f"[{part_name}]部位存在空纤维名称")
                    continue
                if fname in COLLOQUIAL_FIBER_ALIASES:
                    suggestion = COLLOQUIAL_FIBER_ALIASES[fname]
                    violations.append(
                        f"[{part_name}]禁止使用非标准纤维俗称[{fname}]，请按GB/T 29862改为[{suggestion}]"
                    )
                elif fname not in ACADEMIC_FIBER_NAMES:
                    violations.append(
                        f"[{part_name}]纤维名称[{fname}]不在GB/T 29862标准纤维学名库中"
                    )

                if pct is None or pct <= _ZERO or pct > _ONE_HUNDRED:
                    violations.append(f"[{part_name}]纤维[{fname}]占比非法({f_item.get('pct')})，须在(0, 100.0]")
                    continue

                part_sum += pct
                part_fiber_map[fname] = part_fiber_map.get(fname, _ZERO) + pct
                all_present_fibers.add(fname)
                norm_fibers.append({"name": fname, "pct": str(pct)})

            if part_sum != _ONE_HUNDRED:
                violations.append(
                    f"[{part_name}]部位百分比合计为 {part_sum}%，必须精确等于 100.0%"
                )

            if part_name == "面料" or (idx == 0 and not primary_part_fibers):
                primary_part_fibers = part_fiber_map

            normalized_parts.append({"part": part_name, "fibers": norm_fibers})

    title_clean = (standard_title or "").strip()
    forbidden_hits: list[str] = []
    unverified_materials: list[str] = []
    suggested_title = title_clean

    # 1. Advertising Law extreme/forbidden words scan
    for word in FORBIDDEN_AD_WORDS:
        if word in title_clean and not any(word in existing for existing in forbidden_hits):
            forbidden_hits.append(word)
            suggested_title = suggested_title.replace(word, "")
    if forbidden_hits:
        violations.append(
            f"商品标题命中广告法极限词/违禁词: {', '.join(forbidden_hits)}"
        )

    # 2. Controlled luxury material reverse-lookup & "纯/全/100%" 100% exclusivity check
    matched_spans: list[tuple[int, int]] = []
    for mat_rule in CONTROLLED_TITLE_MATERIALS:
        kw = mat_rule.keyword
        start = title_clean.find(kw)
        if start == -1:
            continue
        end = start + len(kw)
        # Skip shorter substring already covered by a longer matched keyword (e.g. 羊绒 inside 山羊绒)
        if any(s <= start and end <= e for s, e in matched_spans):
            continue
        matched_spans.append((start, end))

        if not (all_present_fibers & mat_rule.required_fibers):
            unverified_materials.append(kw)
            suggested_title = suggested_title.replace(kw, "")
            violations.append(
                f"标题含成分表未出现的受控材质词[{kw}]（须实际含有 {'/'.join(sorted(mat_rule.required_fibers))}）"
            )
            continue

        # Check exclusive 100% claim ("纯羊毛", "100%桑蚕丝", "全真丝", "纯棉", "全棉")
        is_exclusive_claim = kw in ("纯棉", "全棉") or any(
            f"{prefix}{kw}" in title_clean for prefix in _EXCLUSIVE_PREFIXES
        )
        if is_exclusive_claim:
            matched_primary_pct = sum(
                (primary_part_fibers.get(f, _ZERO) for f in mat_rule.required_fibers),
                _ZERO,
            )
            if matched_primary_pct != _ONE_HUNDRED:
                unverified_materials.append(f"纯/100%{kw}")
                for prefix in _EXCLUSIVE_PREFIXES:
                    suggested_title = suggested_title.replace(f"{prefix}{kw}", kw)
                violations.append(
                    f"标题宣称纯/100%[{kw}]，但主面料实际含量仅 {matched_primary_pct}%（必须为 100.0%）"
                )

    suggested_title = re.sub(r"\s{2,}", " ", suggested_title).strip()

    return CompositionAndTitleCheckResult(
        passed=(len(violations) == 0),
        normalized_composition=normalized_parts,
        violations=violations,
        forbidden_words_hit=forbidden_hits,
        unverified_material_words=unverified_materials,
        normalized_title_suggestion=suggested_title or title_clean,
    )
