#!/usr/bin/env python3
"""Idempotent live-dev demo data seeder for Apparel AI Cockpit (PAGE-001 ~ PAGE-014).

Usage:
    cd backend
    uv run python scripts/seed_demo_data.py           # Idempotently seed all demo showcase data
    uv run python scripts/seed_demo_data.py --clear   # Cleanly remove DEMO-* & demo user data
    uv run python scripts/seed_demo_data.py --reset   # Clear then re-seed cleanly

Design guarantees:
- Normal seeding runs strictly via `DATABASE_APP_URL` (`app_rw_user`, zero physical `DELETE`).
- `--clear` uses `DATABASE_ADMIN_URL` ONLY to purge explicitly tagged demo rows in reverse FK order
  and removes demo objects from MinIO `biz-assets` (never touches WORM `raw-vault` objects).
- All 7 demo accounts use Argon2id (`app.core.security.hash_password`) with password `Demo@2026`.
- Pure `Decimal` arithmetic (`ROUND_HALF_UP`), `Asia/Shanghai` timestamps, pre-persistence PII masking,
  anti-hallucination 5-competitor report (4 collected + `moco` `NOT_COLLECTED`), and real MinIO +
  `pgvector` HNSW indexed garment assets so all 14 frontend pages render rich live data.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

# Ensure `backend/` is on sys.path regardless of caller working directory
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

# ruff: noqa: E402

from PIL import Image, ImageDraw
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.database import dispose_db_engine, get_session_factory
from app.core.logging import SHANGHAI_TZ
from app.core.redis_client import close_redis, get_redis
from app.core.security import UserContext, build_user_context, hash_password
from app.core.storage import get_storage
from app.models.channel import (
    OpsChannelInventorySnap,
    OpsChannelListing,
    OpsPendingOrderAging,
    OpsReportAndKnowledge,
    OpsReviewCompetitorInsight,
)
from app.models.customer_service import CsScriptAndQcReview
from app.models.governance import GovAlertTicket, SysUser
from app.models.procurement import ProcPurchaseInboundDiff, ProcPurchaseOrder
from app.models.product import (
    ProdLiveScheduleItem,
    ProdSampleGarment,
    ProdSampleLoanLog,
    ProdSkuMaster,
    ProdSpuMaster,
)
from app.models.supplier import SupFulfillmentIncident, SupSupplierProfile
from app.models.visual import VisAssetPackage, VisImageVectorIndex, VisShopBannerPatrol
from app.schemas.common import to_shanghai_iso
from app.schemas.cs import CsVisualVectorIndexRequest
from app.schemas.ops_insight_progress import (
    RawReviewInput,
    ReviewClusterRequest,
    TeamProgressAndKnowledgeRequest,
    WorkProgressTaskInput,
)
from app.schemas.reports import (
    AdMetricRowInput,
    AdRoiAnalyzeOrConfirmRequest,
    CompetitorRecordInput,
    CompetitorReportGenerateRequest,
    SalesMetricRowInput,
    SalesReportUploadRequest,
)
from app.schemas.visual_listing import WhiteBgPipelineRequest
from app.services.competitor_report_service import generate_competitor_report
from app.services.cs_image_search_service import index_visual_package_vectors
from app.services.ops_insight_progress_service import (
    run_review_cluster_and_benchmark,
    run_team_progress_and_knowledge,
)
from app.services.reports_service import (
    analyze_or_confirm_ad_roi,
    upload_and_summarize_sales,
)
from app.services.visual_fidelity_service import (
    archive_raw_photo_bytes,
    execute_white_bg_pipeline,
)

DEMO_PASSWORD = "Demo@2026"
DEMO_USERNAMES: tuple[str, ...] = (
    "gm",
    "ops_head",
    "prod_spec",
    "proc_spec",
    "designer",
    "cs_spec",
    "warehouse_qc",
)
DEMO_SUPPLIER_CODES: tuple[str, ...] = (
    "SUP-DEMO-001",
    "SUP-DEMO-002",
    "SUP-DEMO-003",
)
DEMO_SPU_CODES: tuple[str, ...] = (
    "SPU-DEMO-26AW-001",
    "SPU-DEMO-26AW-002",
    "SPU-DEMO-26AW-003",
    "SPU-DEMO-26AW-004",
)
DEMO_TICKET_NOS: tuple[str, ...] = (
    "TKT-DEMO-001",
    "TKT-DEMO-002",
    "TKT-DEMO-003",
    "TKT-DEMO-004",
    "TKT-DEMO-005",
)


def _now_shanghai() -> datetime:
    return datetime.now(SHANGHAI_TZ).replace(microsecond=0)


def _iso_week_code(dt: datetime) -> str:
    iso = dt.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _build_studio_garment_png(
    *,
    primary_rgb: tuple[int, int, int],
    accent_rgb: tuple[int, int, int],
    trim_rgb: tuple[int, int, int],
    style: str = "coat",
    size: int = 800,
) -> bytes:
    """Render a crisp studio apparel photo PNG with clean studio backdrop and woven garment texture."""
    bg_rgb = (245, 244, 241)
    img = Image.new("RGB", (size, size), bg_rgb)
    draw = ImageDraw.Draw(img)

    cx = size // 2
    # Main silhouette
    if style == "coat":
        torso = [
            (cx - 125, 115),
            (cx + 125, 115),
            (cx + 165, 690),
            (cx - 165, 690),
        ]
        left_sleeve = [
            (cx - 125, 120),
            (cx - 245, 435),
            (cx - 185, 460),
            (cx - 115, 245),
        ]
        right_sleeve = [
            (cx + 125, 120),
            (cx + 245, 435),
            (cx + 185, 460),
            (cx + 115, 245),
        ]
        draw.polygon(left_sleeve, fill=primary_rgb)
        draw.polygon(right_sleeve, fill=primary_rgb)
        draw.polygon(torso, fill=primary_rgb)
        # Subtle woven diagonal texture stripes inside torso
        for y in range(135, 675, 12):
            draw.line([(cx - 120, y), (cx + 120, y)], fill=accent_rgb, width=1)
        # Lapels & waist belt & horn buttons
        draw.polygon([(cx - 58, 115), (cx, 285), (cx - 92, 235)], fill=accent_rgb)
        draw.polygon([(cx + 58, 115), (cx, 285), (cx + 92, 235)], fill=accent_rgb)
        draw.rectangle([cx - 145, 355, cx + 145, 392], fill=trim_rgb)
        for by in (305, 430, 505):
            draw.ellipse([cx - 34, by, cx - 16, by + 18], fill=trim_rgb)
            draw.ellipse([cx + 16, by, cx + 34, by + 18], fill=trim_rgb)
    else:
        # Evening lace dress silhouette
        bodice = [(cx - 95, 125), (cx + 95, 125), (cx + 75, 310), (cx - 75, 310)]
        skirt = [(cx - 75, 310), (cx + 75, 310), (cx + 215, 695), (cx - 215, 695)]
        draw.polygon(bodice, fill=primary_rgb)
        draw.polygon(skirt, fill=primary_rgb)
        for y in range(150, 680, 18):
            draw.line([(cx - 140, y), (cx + 140, y)], fill=accent_rgb, width=2)
        for x in range(cx - 120, cx + 121, 24):
            draw.ellipse([x - 6, 330, x + 6, 342], outline=trim_rgb, width=2)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _upload_biz_asset_bytes(object_key: str, data: bytes, content_type: str = "image/png") -> str:
    """Idempotently upload a demo image into MinIO `biz-assets` and return its `s3://` URI."""
    storage = get_storage()
    bucket = get_settings().S3_BUCKET_BIZ_ASSETS
    client = storage.default_client
    client.put_object(
        Bucket=bucket,
        Key=object_key,
        Body=data,
        ContentType=content_type,
    )
    return f"s3://{bucket}/{object_key}"


async def _seed_users(session: AsyncSession) -> dict[str, SysUser]:
    """Seed the 7 demo accounts idempotently with Argon2id hashes."""
    pw_hash = hash_password(DEMO_PASSWORD)
    all_channels = ["DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU"]
    specs: list[dict[str, Any]] = [
        {
            "username": "gm",
            "real_name": "林总 · 总经理",
            "dept_code": "GM_OFFICE",
            "tier_level": "GM",
            "role_codes_json": ["ROLE_GM"],
            "managed_channels_json": all_channels,
        },
        {
            "username": "ops_head",
            "real_name": "陈主管 · 运营主管",
            "dept_code": "OPS",
            "tier_level": "MANAGEMENT",
            "role_codes_json": ["ROLE_DEPT_HEAD"],
            "managed_channels_json": all_channels,
        },
        {
            "username": "prod_spec",
            "real_name": "周专员 · 商品专员",
            "dept_code": "PROD",
            "tier_level": "EMPLOYEE",
            "role_codes_json": ["ROLE_PROD_SPEC"],
            "managed_channels_json": all_channels,
        },
        {
            "username": "proc_spec",
            "real_name": "吴专员 · 采购专员",
            "dept_code": "PROC",
            "tier_level": "EMPLOYEE",
            "role_codes_json": ["ROLE_PROC_SPEC"],
            "managed_channels_json": all_channels,
        },
        {
            "username": "designer",
            "real_name": "许设计师 · 视觉设计师",
            "dept_code": "VISUAL",
            "tier_level": "EMPLOYEE",
            "role_codes_json": ["ROLE_DESIGNER"],
            "managed_channels_json": all_channels,
        },
        {
            "username": "cs_spec",
            "real_name": "郑客服 · 一线客服",
            "dept_code": "CS",
            "tier_level": "EMPLOYEE",
            "role_codes_json": ["ROLE_CS_SPEC"],
            "managed_channels_json": all_channels,
        },
        {
            "username": "warehouse_qc",
            "real_name": "赵仓管 · 后道仓管",
            "dept_code": "WAREHOUSE",
            "tier_level": "EMPLOYEE",
            "role_codes_json": ["ROLE_WAREHOUSE_QC"],
            "managed_channels_json": all_channels,
        },
    ]

    users: dict[str, SysUser] = {}
    for spec in specs:
        existing = (
            await session.execute(
                select(SysUser).where(SysUser.username == spec["username"])
            )
        ).scalar_one_or_none()
        if existing is None:
            user = SysUser(
                username=spec["username"],
                real_name=spec["real_name"],
                password_hash=pw_hash,
                dept_code=spec["dept_code"],
                tier_level=spec["tier_level"],
                role_codes_json=spec["role_codes_json"],
                managed_channels_json=spec["managed_channels_json"],
                account_status="ACTIVE",
                created_by=0,
                updated_by=0,
            )
            session.add(user)
            await session.flush()
            users[spec["username"]] = user
        else:
            users[spec["username"]] = existing

    await session.commit()
    return users


async def _seed_suppliers_and_incident(
    session: AsyncSession,
    users: dict[str, SysUser],
    now: datetime,
) -> dict[str, SupSupplierProfile]:
    """Seed 3 showcase suppliers + 1 PENDING_GM serial dual-sign incident (PAGE-006)."""
    today = now.date()
    proc_id = users["proc_spec"].id
    ops_head_id = users["ops_head"].id

    supplier_specs: list[dict[str, Any]] = [
        {
            "supplier_code": "SUP-DEMO-001",
            "supplier_name": "杭州丝韵服饰有限公司",
            "supplier_type": "EXISTING",
            "credit_code": "91330100MADEMO001A",
            "license_url": ["s3://biz-assets/demo/licenses/SUP-DEMO-001-biz.pdf"],
            "license_expire_date": today + timedelta(days=540),
            "main_category": "高端双面羊绒大衣 / 22姆米重缎真丝衬衫",
            "weekly_capacity_qty": 800,
            "standard_lead_days": 7,
            "settlement_terms_json": {
                "mode": "月结30天",
                "deposit_pct": 30,
                "return_defect_clause": "次品包退换并承担双向运费",
            },
            "qc_contact_info": "林厂长 · 杭州市临平区艺尚小镇产研基地",
            "completeness_rate": 100,
            "profile_status": "ACTIVE",
        },
        {
            "supplier_code": "SUP-DEMO-002",
            "supplier_name": "桐乡臻绒毛衫厂",
            "supplier_type": "EXISTING",
            "credit_code": "91330483MADEMO002B",
            "license_url": ["s3://biz-assets/demo/licenses/SUP-DEMO-002-biz.pdf"],
            "license_expire_date": today + timedelta(days=365),
            "main_category": "澳洲美利奴精纺针织 / 羊绒毛衫",
            "weekly_capacity_qty": 1200,
            "standard_lead_days": 6,
            "settlement_terms_json": {
                "mode": "月结45天",
                "deposit_pct": 20,
                "return_defect_clause": "入库容差超过3%按次品比例扣减",
            },
            "qc_contact_info": "张品控 · 桐乡市濮院镇毛衫智造园",
            "completeness_rate": 100,
            "profile_status": "ACTIVE",
        },
        {
            "supplier_code": "SUP-DEMO-003",
            "supplier_name": "嘉兴轻奢精工坊",
            "supplier_type": "NEW",
            "credit_code": "91330400MADEMO003C",
            "license_url": ["s3://biz-assets/demo/licenses/SUP-DEMO-003-biz.pdf"],
            "license_expire_date": today + timedelta(days=45),
            "main_category": "高定镂空蕾丝连衣裙 / 重工礼服",
            "weekly_capacity_qty": 350,
            "standard_lead_days": 10,
            "settlement_terms_json": {
                "mode": "货到验收15天结算",
                "deposit_pct": 30,
            },
            "qc_contact_info": "王总监 · 嘉兴秀洲高新区轻奢工坊",
            "completeness_rate": 72,
            "profile_status": "INCOMPLETE_WARNING",
        },
    ]

    suppliers: dict[str, SupSupplierProfile] = {}
    for spec in supplier_specs:
        existing = (
            await session.execute(
                select(SupSupplierProfile).where(
                    SupSupplierProfile.supplier_code == spec["supplier_code"]
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            sup = SupSupplierProfile(**spec, created_by=proc_id, updated_by=proc_id)
            session.add(sup)
            await session.flush()
            suppliers[spec["supplier_code"]] = sup
        else:
            suppliers[spec["supplier_code"]] = existing

    # 1 PENDING_GM major-matter incident for serial dual-sign stepper (PAGE-006 Tab 2)
    inc_no = "INC-DEMO-202612-001"
    existing_inc = (
        await session.execute(
            select(SupFulfillmentIncident).where(SupFulfillmentIncident.incident_no == inc_no)
        )
    ).scalar_one_or_none()
    if existing_inc is None:
        session.add(
            SupFulfillmentIncident(
                incident_no=inc_no,
                supplier_id=suppliers["SUP-DEMO-003"].id,
                related_spu_code="SPU-DEMO-26AW-003",
                related_po_no="PO-DEMO-202612-001",
                incident_type="DELIVERY_DELAY",
                incident_desc=(
                    "首批《高定镂空蕾丝连衣裙》延误交期 4 天，导致大促预热直播坑位临时调整，"
                    "依据履约扣款条款发起重大扣款双签审批。"
                ),
                rectify_result="工厂已加开两条晚班重工车缝产线并补发顺丰特快直达总仓。",
                major_change_type="DEDUCTION",
                deduction_amount=Decimal("6800.00"),
                change_payload_json={
                    "deduction_reason": "延迟交付 4 天导致大促预热缺货，部门主管已初审核定扣款 6800 元",
                    "delay_days": 4,
                    "dept_head_comment": "已核对物流签收时间与合同约定，同意扣款 6800 元并呈报总经理终审。",
                },
                dept_head_approver_id=ops_head_id,
                dept_head_approved_at=now - timedelta(hours=3),
                incident_status="PENDING_GM",
                created_by=proc_id,
                updated_by=ops_head_id,
            )
        )

    await session.commit()
    return suppliers


async def _seed_products(
    session: AsyncSession,
    users: dict[str, SysUser],
    suppliers: dict[str, SupSupplierProfile],
) -> tuple[dict[str, ProdSpuMaster], dict[str, ProdSkuMaster]]:
    """Seed 4 showcase SPUs + 8 SKUs with 4-tier prices & 100.0% fabric composition (PAGE-004)."""
    prod_id = users["prod_spec"].id

    spu_specs: list[dict[str, Any]] = [
        {
            "spu_code": "SPU-DEMO-26AW-001",
            "spu_name": "阿尔巴斯山羊绒双面大衣",
            "standard_title": "26秋冬新款100%阿尔巴斯山羊绒双面手工缝制系带中长款大衣",
            "category_path": "女装/毛呢大衣/双面羊绒大衣",
            "skin_contact_type": "NON_DIRECT",
            "origin_type": "DOMESTIC",
            "craft_complexity_tag": "REGULAR",
            "exec_standard": "FZ/T 73009-2021",
            "safety_category": "C",
            "qc_report_url": "s3://biz-assets/demo/qc/SPU-DEMO-26AW-001-qc.pdf",
            "hangtag_img_url": "s3://biz-assets/demo/hangtag/SPU-DEMO-26AW-001-tag.png",
            "fabric_composition_json": [{"fiber_name": "山羊绒", "ratio_pct": "100.0"}],
            "size_table_json": {
                "unit": "cm",
                "rows": [
                    {"size": "S", "length": "108", "bust": "106", "sleeve": "69", "weight_kg": "45-55"},
                    {"size": "M", "length": "111", "bust": "110", "sleeve": "71", "weight_kg": "55-65"},
                ],
            },
            "care_and_selling_json": {
                "wash_care": "建议专业干洗，不可水洗漂白，低温垫布蒸汽熨烫",
                "core_selling_points": [
                    "100%内蒙古阿尔巴斯白山羊绒，克重高达680g双面手工撬边",
                    "H型利落落肩显瘦版型，配同色系腰带两穿切换通勤与轻奢场合",
                ],
            },
            "primary_supplier_id": suppliers["SUP-DEMO-001"].id,
            "default_ship_window": "48H",
            "erp_spu_code": "ERP-26AW-001",
            "erp_sync_status": "SYNCED",
            "master_status": "VALIDATED_ACTIVE",
            "skus": [
                (
                    "SKU-DEMO-26AW-001-OAT-S", "SKC-DEMO-001-OAT", "燕麦色", "S",
                    "NEW_INBOUND", "3299.00", "2499.00", "2199.00", "880.00",
                ),
                (
                    "SKU-DEMO-26AW-001-OAT-M", "SKC-DEMO-001-OAT", "燕麦色", "M",
                    "NEW_INBOUND", "3299.00", "2499.00", "2199.00", "880.00",
                ),
            ],
        },
        {
            "spu_code": "SPU-DEMO-26AW-002",
            "spu_name": "22姆米真丝重缎法式衬衫",
            "standard_title": "22姆米6A级重磅桑蚕丝光泽法式飘带醋酸扣长袖衬衫",
            "category_path": "女装/衬衫/桑蚕丝衬衫",
            "skin_contact_type": "DIRECT_SKIN",
            "origin_type": "DOMESTIC",
            "craft_complexity_tag": "REGULAR",
            "exec_standard": "GB/T 18132-2016",
            "safety_category": "B",
            "qc_report_url": "s3://biz-assets/demo/qc/SPU-DEMO-26AW-002-qc.pdf",
            "hangtag_img_url": "s3://biz-assets/demo/hangtag/SPU-DEMO-26AW-002-tag.png",
            "fabric_composition_json": [{"fiber_name": "桑蚕丝", "ratio_pct": "100.0"}],
            "size_table_json": {
                "unit": "cm",
                "rows": [
                    {"size": "S", "length": "64", "bust": "98", "sleeve": "59", "weight_kg": "45-53"},
                    {"size": "M", "length": "66", "bust": "102", "sleeve": "60", "weight_kg": "53-62"},
                ],
            },
            "care_and_selling_json": {
                "wash_care": "使用真丝专用中性洗涤剂30℃以下冷水轻柔手洗，阴凉处悬挂晾干",
                "core_selling_points": [
                    "22姆米高密重磅弹力素绉缎，抗皱垂顺不易透",
                    "天然贝母扣配法式微灯笼袖，单穿叠穿羊绒大衣皆宜",
                ],
            },
            "primary_supplier_id": suppliers["SUP-DEMO-001"].id,
            "default_ship_window": "48H",
            "erp_spu_code": "ERP-26AW-002",
            "erp_sync_status": "SYNCED",
            "master_status": "VALIDATED_ACTIVE",
            "skus": [
                (
                    "SKU-DEMO-26AW-002-IVY-S", "SKC-DEMO-002-IVY", "象牙白", "S",
                    "NEW_INBOUND", "1599.00", "1199.00", "999.00", "360.00",
                ),
                (
                    "SKU-DEMO-26AW-002-IVY-M", "SKC-DEMO-002-IVY", "象牙白", "M",
                    "NEW_INBOUND", "1599.00", "1199.00", "999.00", "360.00",
                ),
            ],
        },
        {
            "spu_code": "SPU-DEMO-26AW-003",
            "spu_name": "高定镂空蕾丝连衣裙",
            "standard_title": "法式重工水溶镂空蕾丝收腰显瘦宴会小黑裙连衣裙",
            "category_path": "女装/连衣裙/重工蕾丝连衣裙",
            "skin_contact_type": "DIRECT_SKIN",
            "origin_type": "DOMESTIC",
            "craft_complexity_tag": "HOLLOW_LACE",
            "exec_standard": "FZ/T 81004-2022",
            "safety_category": "B",
            "qc_report_url": "s3://biz-assets/demo/qc/SPU-DEMO-26AW-003-qc.pdf",
            "hangtag_img_url": "s3://biz-assets/demo/hangtag/SPU-DEMO-26AW-003-tag.png",
            "fabric_composition_json": [
                {"fiber_name": "锦纶", "ratio_pct": "65.0"},
                {"fiber_name": "棉", "ratio_pct": "35.0"},
            ],
            "size_table_json": {
                "unit": "cm",
                "rows": [
                    {"size": "S", "length": "112", "bust": "86", "waist": "68", "weight_kg": "44-52"},
                    {"size": "M", "length": "114", "bust": "90", "waist": "72", "weight_kg": "52-60"},
                ],
            },
            "care_and_selling_json": {
                "wash_care": "重工镂空蕾丝请干洗或放入细网洗衣袋冷水轻柔手洗，防勾丝",
                "core_selling_points": [
                    "定制法式水溶立体镂空蕾丝花型，内搭亲肤全棉防走光里布",
                    "高腰鱼骨收腰剪裁，适合年会、约会及轻礼服场景",
                ],
            },
            "primary_supplier_id": suppliers["SUP-DEMO-003"].id,
            "default_ship_window": "3D",
            "erp_spu_code": "ERP-26AW-003",
            "erp_sync_status": "PENDING_CONFIRM",
            "master_status": "VALIDATED_ACTIVE",
            "skus": [
                (
                    "SKU-DEMO-26AW-003-BLK-S", "SKC-DEMO-003-BLK", "曜石黑", "S",
                    "PURCHASE_UNARRIVED", "2299.00", "1799.00", "1599.00", "520.00",
                ),
                (
                    "SKU-DEMO-26AW-003-BLK-M", "SKC-DEMO-003-BLK", "曜石黑", "M",
                    "PURCHASE_UNARRIVED", "2299.00", "1799.00", "1599.00", "520.00",
                ),
            ],
        },
        {
            "spu_code": "SPU-DEMO-26AW-004",
            "spu_name": "澳洲美利奴精纺针织开衫",
            "standard_title": "进口澳洲超细美利奴羊毛拼羊绒圆领通勤针织开衫",
            "category_path": "女装/针织衫/美利奴羊毛开衫",
            "skin_contact_type": "DIRECT_SKIN",
            "origin_type": "IMPORTED",
            "craft_complexity_tag": "REGULAR",
            "exec_standard": "FZ/T 73018-2021",
            "safety_category": "B",
            "qc_report_url": "s3://biz-assets/demo/qc/SPU-DEMO-26AW-004-qc.pdf",
            "customs_decl_url": "s3://biz-assets/demo/customs/SPU-DEMO-26AW-004-decl.pdf",
            "hangtag_img_url": "s3://biz-assets/demo/hangtag/SPU-DEMO-26AW-004-tag.png",
            "fabric_composition_json": [
                {"fiber_name": "绵羊毛", "ratio_pct": "92.0"},
                {"fiber_name": "山羊绒", "ratio_pct": "8.0"},
            ],
            "size_table_json": {
                "unit": "cm",
                "rows": [
                    {"size": "S", "length": "57", "bust": "94", "sleeve": "58", "weight_kg": "45-54"},
                    {"size": "M", "length": "59", "bust": "98", "sleeve": "59", "weight_kg": "54-63"},
                ],
            },
            "care_and_selling_json": {
                "wash_care": "羊毛专用洗剂冷水手洗，平铺阴干避免拉扯变形",
                "core_selling_points": [
                    "16.5微米澳洲进口超细美利奴羊毛+8%山羊绒黄金配比，贴身不扎肤",
                    "德国斯托尔14针精纺密织，通勤百搭不挑身材",
                ],
            },
            "primary_supplier_id": suppliers["SUP-DEMO-002"].id,
            "default_ship_window": "48H",
            "erp_spu_code": "ERP-26AW-004",
            "erp_sync_status": "SYNCED",
            "master_status": "VALIDATED_ACTIVE",
            "skus": [
                (
                    "SKU-DEMO-26AW-004-CAM-S", "SKC-DEMO-004-CAM", "驼色", "S",
                    "OLD_RETURN_STOCK", "1299.00", "899.00", "749.00", "265.00",
                ),
                (
                    "SKU-DEMO-26AW-004-CAM-M", "SKC-DEMO-004-CAM", "驼色", "M",
                    "NEW_INBOUND", "1299.00", "899.00", "749.00", "265.00",
                ),
            ],
        },
    ]

    spus: dict[str, ProdSpuMaster] = {}
    skus: dict[str, ProdSkuMaster] = {}

    for spec in spu_specs:
        sku_list = spec.pop("skus")
        existing_spu = (
            await session.execute(
                select(ProdSpuMaster).where(ProdSpuMaster.spu_code == spec["spu_code"])
            )
        ).scalar_one_or_none()
        if existing_spu is None:
            spu = ProdSpuMaster(**spec, created_by=prod_id, updated_by=prod_id)
            session.add(spu)
            await session.flush()
            spus[spec["spu_code"]] = spu
        else:
            spus[spec["spu_code"]] = existing_spu

        spu_row = spus[spec["spu_code"]]
        for (
            sku_code,
            skc_code,
            color_name,
            size_code,
            stage_type,
            tag_p,
            daily_p,
            floor_p,
            cost_p,
        ) in sku_list:
            existing_sku = (
                await session.execute(
                    select(ProdSkuMaster).where(ProdSkuMaster.sku_code == sku_code)
                )
            ).scalar_one_or_none()
            if existing_sku is None:
                sku = ProdSkuMaster(
                    spu_id=spu_row.id,
                    spu_code=spu_row.spu_code,
                    skc_color_code=skc_code,
                    color_name=color_name,
                    size_code=size_code,
                    sku_code=sku_code,
                    stock_stage_type=stage_type,
                    oversell_factor_k=Decimal("3.00"),
                    safety_stock_threshold=15,
                    tag_orig_price=Decimal(tag_p),
                    daily_sell_price=Decimal(daily_p),
                    promo_floor_price=Decimal(floor_p),
                    unit_cost_price=Decimal(cost_p),
                    created_by=prod_id,
                    updated_by=prod_id,
                )
                session.add(sku)
                await session.flush()
                skus[sku_code] = sku
            else:
                skus[sku_code] = existing_sku

    await session.commit()
    return spus, skus


async def _seed_samples_and_live_schedules(
    session: AsyncSession,
    users: dict[str, SysUser],
    suppliers: dict[str, SupSupplierProfile],
    spus: dict[str, ProdSpuMaster],
    now: datetime,
) -> None:
    """Seed 3 sample garments (+ loan logs) and 2 live schedule items (PAGE-005 / PAGE-007)."""
    prod_id = users["prod_spec"].id
    ops_head_id = users["ops_head"].id
    designer_id = users["designer"].id

    sample_specs: list[dict[str, Any]] = [
        {
            "sample_code": "SMP-DEMO-001",
            "spu_id": spus["SPU-DEMO-26AW-001"].id,
            "temp_style_name": "阿尔巴斯山羊绒双面大衣·燕麦S样衣",
            "supplier_id": suppliers["SUP-DEMO-001"].id,
            "storage_zone": "A区-羊绒大衣架-01",
            "sample_status": "IN_LIBRARY",
            "current_holder_id": None,
            "expected_return_at": None,
            "logs": [
                ("INBOUND", prod_id, "入库建档", "PENDING_CONFIRM", "IN_LIBRARY", "吊牌及成分洗标核对无误入库"),
            ],
        },
        {
            "sample_code": "SMP-DEMO-002",
            "spu_id": spus["SPU-DEMO-26AW-002"].id,
            "temp_style_name": "22姆米真丝重缎法式衬衫·象牙白S样衣",
            "supplier_id": suppliers["SUP-DEMO-001"].id,
            "storage_zone": "B区-真丝衬衫架-04",
            "sample_status": "BORROWED_LIVE",
            "current_holder_id": ops_head_id,
            "expected_return_at": now + timedelta(hours=36),
            "logs": [
                ("INBOUND", prod_id, "入库建档", "PENDING_CONFIRM", "IN_LIBRARY", "样衣检验合格入库"),
                ("BORROW", ops_head_id, "LIVE_STREAM", "IN_LIBRARY", "BORROWED_LIVE", "抖音大促专场直播借出"),
            ],
        },
        {
            "sample_code": "SMP-DEMO-003",
            "spu_id": spus["SPU-DEMO-26AW-003"].id,
            "temp_style_name": "高定镂空蕾丝连衣裙·曜石黑S样衣",
            "supplier_id": suppliers["SUP-DEMO-003"].id,
            "storage_zone": "C区-重工礼服柜-02",
            "sample_status": "BORROWED_LIVE",
            "current_holder_id": designer_id,
            "expected_return_at": now - timedelta(hours=52),
            "abnormal_detected_at": now - timedelta(hours=28),
            "abnormal_follow_note": "视觉棚拍超时未归还，系统已触发升级提醒至视觉主管跟进",
            "escalated_to_head": True,
            "logs": [
                ("INBOUND", prod_id, "入库建档", "PENDING_CONFIRM", "IN_LIBRARY", "蕾丝样衣核检建档"),
                ("BORROW", designer_id, "STUDIO_SHOOT", "IN_LIBRARY", "BORROWED_LIVE", "棚拍详情页细节图借出"),
                (
                    "REMIND",
                    prod_id,
                    "OVERDUE_REMIND",
                    "BORROWED_LIVE",
                    "BORROWED_LIVE",
                    "超期未归还，已发送催还提醒并升级主管",
                ),
            ],
        },
    ]

    for spec in sample_specs:
        logs = spec.pop("logs")
        existing = (
            await session.execute(
                select(ProdSampleGarment).where(
                    ProdSampleGarment.sample_code == spec["sample_code"]
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            sample = ProdSampleGarment(**spec, created_by=prod_id, updated_by=prod_id)
            session.add(sample)
            await session.flush()
            for action_t, borrower_id, purpose, from_s, to_s, remark in logs:
                session.add(
                    ProdSampleLoanLog(
                        sample_id=sample.id,
                        action_type=action_t,
                        borrower_user_id=borrower_id,
                        loan_purpose=purpose,
                        from_status=from_s,
                        to_status=to_s,
                        condition_remark=remark,
                        created_by=prod_id,
                        updated_by=prod_id,
                    )
                )

    # 2 Live Schedule entries (1 APPROVED_FOR_LIVE + 1 RETURNED_FIX)
    sched_code = "LIVE-DEMO-26AW-W52"
    live_specs: list[dict[str, Any]] = [
        {
            "schedule_code": sched_code,
            "channel_code": "DOUYIN",
            "live_start_at": now + timedelta(days=2),
            "submit_deadline": now + timedelta(days=1),
            "spu_id": spus["SPU-DEMO-26AW-001"].id,
            "live_planned_price": Decimal("2299.00"),
            "planned_stock_qty": 180,
            "handcard_selling_points": (
                "100%阿尔巴斯山羊绒双面手工大衣；680g高克重挺括显瘦；"
                "直播间专属礼遇价¥2299（严格高于破价底线¥2199），48小时顺丰保价发货。"
            ),
            "supplier_weekly_capacity": 800,
            "field_completion_rate": 100,
            "consistency_check_json": {
                "checked_at": to_shanghai_iso(now),
                "field_completion_rate": 100,
                "missing_fields": [],
                "master_active_ok": True,
                "price_ok": True,
                "allowed_floor_price": "2199.00",
                "welfare_active": False,
                "stock_ok": True,
                "available_sellable_qty": 145,
                "inventory_snapshot_available": True,
                "handcard_ok": True,
                "handcard_violations": [],
                "is_overdue": False,
                "warnings": [],
                "reject_reasons": [],
            },
            "audit_status": "APPROVED_FOR_LIVE",
            "post_live_net_sold_qty": 146,
            "sales_tier_label": "HOT_EXPLOSIVE",
            "ops_tier_confirmed": True,
        },
        {
            "schedule_code": sched_code,
            "channel_code": "DOUYIN",
            "live_start_at": now + timedelta(days=2),
            "submit_deadline": now - timedelta(hours=4),
            "spu_id": spus["SPU-DEMO-26AW-003"].id,
            "live_planned_price": Decimal("1699.00"),
            "planned_stock_qty": 90,
            "handcard_selling_points": "法式重工镂空蕾丝收腰小黑裙，年会轻礼服爆款推荐。",
            "supplier_weekly_capacity": 350,
            "field_completion_rate": 78,
            "consistency_check_json": {
                "checked_at": to_shanghai_iso(now),
                "field_completion_rate": 78,
                "missing_fields": ["手卡卖点缺少锦纶65%/棉35%实测洗护提示"],
                "master_active_ok": True,
                "price_ok": True,
                "allowed_floor_price": "1599.00",
                "welfare_active": False,
                "stock_ok": False,
                "available_sellable_qty": 0,
                "inventory_snapshot_available": False,
                "handcard_ok": False,
                "handcard_violations": ["未标明锦纶/棉混纺实测洗涤与防勾丝提示"],
                "is_overdue": True,
                "warnings": ["主图白底图尚在视觉设计师精修队列(HOLLOW_LACE)"],
                "reject_reasons": [
                    "手卡卖点未补齐锦纶65%/棉35%成分洗护规范",
                    "已超过直播资料提交截止时间，退回商品专员补齐",
                ],
                "ticket_no": "TKT-DEMO-004",
            },
            "audit_status": "RETURNED_FIX",
            "post_live_net_sold_qty": None,
            "sales_tier_label": None,
            "ops_tier_confirmed": False,
        },
    ]

    for spec in live_specs:
        existing = (
            await session.execute(
                select(ProdLiveScheduleItem).where(
                    ProdLiveScheduleItem.schedule_code == spec["schedule_code"],
                    ProdLiveScheduleItem.spu_id == spec["spu_id"],
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(ProdLiveScheduleItem(**spec, created_by=prod_id, updated_by=ops_head_id))

    await session.commit()


async def _seed_visual_packages_listings_banners(
    session: AsyncSession,
    users: dict[str, SysUser],
    user_ctxs: dict[str, UserContext],
    spus: dict[str, ProdSpuMaster],
    now: datetime,
) -> dict[str, VisAssetPackage]:
    """Seed 2 visual packages (real MinIO assets + pgvector HNSW), 3 channel listings & 2 banners."""
    designer_ctx = user_ctxs["designer"]
    ops_id = users["ops_head"].id
    designer_id = users["designer"].id

    packages: dict[str, VisAssetPackage] = {}

    # 1. SPU-DEMO-26AW-001 (REGULAR): real raw archive + locked-texture white-bg + 5-slot COMPLETE + pgvector HNSW
    spu1 = spus["SPU-DEMO-26AW-001"]
    pkg1 = (
        await session.execute(
            select(VisAssetPackage).where(
                VisAssetPackage.spu_id == spu1.id,
                VisAssetPackage.is_current.is_(True),
            )
        )
    ).scalar_one_or_none()

    if pkg1 is None or pkg1.package_complete_status != "COMPLETE":
        coat_png = _build_studio_garment_png(
            primary_rgb=(196, 173, 145),
            accent_rgb=(176, 150, 120),
            trim_rgb=(112, 86, 62),
            style="coat",
            size=800,
        )
        coat_3x4 = Image.open(io.BytesIO(coat_png)).resize((750, 1000))
        buf_3x4 = io.BytesIO()
        coat_3x4.save(buf_3x4, format="PNG")
        coat_3x4_bytes = buf_3x4.getvalue()

        if pkg1 is None or not pkg1.raw_archive_urls_json:
            # Archive raw studio photo into WORM `raw-vault`
            await archive_raw_photo_bytes(
                session,
                designer_ctx,
                spu_code=spu1.spu_code,
                files=[("SPU-DEMO-26AW-001-studio-raw.png", coat_png, "image/png")],
                now=now,
            )
        if pkg1 is None or not pkg1.white_bg_urls_json:
            # Execute real locked-texture white-bg pipeline (generates aligned_master + 4 platform crops in biz-assets!)
            await execute_white_bg_pipeline(
                session,
                designer_ctx,
                WhiteBgPipelineRequest(action="RUN_WHITE_BG", spu_code=spu1.spu_code),
                now=now,
            )

        # Upload 1:1 / 3:4 / SKC / detail slots into MinIO biz-assets so all 5 slots are COMPLETE
        url_1x1 = _upload_biz_asset_bytes(f"demo/{spu1.spu_code}/main_1x1_01.png", coat_png)
        url_3x4 = _upload_biz_asset_bytes(f"demo/{spu1.spu_code}/main_3x4_01.png", coat_3x4_bytes)
        url_skc = _upload_biz_asset_bytes(f"demo/{spu1.spu_code}/skc_oatmeal.png", coat_png)
        url_det = _upload_biz_asset_bytes(f"demo/{spu1.spu_code}/detail_size_chart.png", coat_3x4_bytes)

        pkg1 = (
            await session.execute(
                select(VisAssetPackage).where(
                    VisAssetPackage.spu_id == spu1.id,
                    VisAssetPackage.is_current.is_(True),
                )
            )
        ).scalar_one()
        pkg1.main_1x1_urls_json = [{"url": url_1x1, "width": 800, "height": 800}]
        pkg1.main_3x4_urls_json = [{"url": url_3x4, "width": 750, "height": 1000}]
        pkg1.skc_color_imgs_json = {
            "SKC-DEMO-001-OAT": {"url": url_skc, "color_name": "燕麦色", "width": 800, "height": 800}
        }
        pkg1.detail_slices_json = [
            {"url": url_det, "width": 750, "height": 1000, "is_size_chart": True, "label": "面料与尺码说明"}
        ]
        pkg1.measured_delta_e = Decimal("1.35")
        pkg1.texture_ssim_score = Decimal("0.9942")
        pkg1.color_audit_status = "APPROVED"
        pkg1.package_complete_status = "COMPLETE"
        pkg1.updated_by = designer_id
        await session.commit()

    # Ensure real 512-dim multi-scale vectors exist in PG16 pgvector HNSW (`vis_image_vector_index`)
    vec_cnt = (
        await session.execute(
            select(VisImageVectorIndex.id).where(
                VisImageVectorIndex.spu_code == spu1.spu_code,
                VisImageVectorIndex.is_deleted.is_(False),
            ).limit(1)
        )
    ).scalar_one_or_none()
    if vec_cnt is None:
        await index_visual_package_vectors(
            session,
            designer_ctx,
            CsVisualVectorIndexRequest(spu_code=spu1.spu_code),
            now=now,
        )

    packages[spu1.spu_code] = pkg1

    # 2. SPU-DEMO-26AW-003 (HOLLOW_LACE): raw photo archived + routed to MANUAL_DESIGNER queue!
    spu3 = spus["SPU-DEMO-26AW-003"]
    pkg3 = (
        await session.execute(
            select(VisAssetPackage).where(
                VisAssetPackage.spu_id == spu3.id,
                VisAssetPackage.is_current.is_(True),
            )
        )
    ).scalar_one_or_none()

    if pkg3 is None:
        lace_png = _build_studio_garment_png(
            primary_rgb=(36, 34, 42),
            accent_rgb=(72, 68, 82),
            trim_rgb=(162, 152, 174),
            style="lace_dress",
            size=800,
        )
        await archive_raw_photo_bytes(
            session,
            designer_ctx,
            spu_code=spu3.spu_code,
            files=[("SPU-DEMO-26AW-003-lace-raw.png", lace_png, "image/png")],
            now=now,
        )
        # Running white-bg on HOLLOW_LACE automatically routes to MANUAL_DESIGNER queue!
        await execute_white_bg_pipeline(
            session,
            designer_ctx,
            WhiteBgPipelineRequest(action="RUN_WHITE_BG", spu_code=spu3.spu_code),
            now=now,
        )
        pkg3 = (
            await session.execute(
                select(VisAssetPackage).where(
                    VisAssetPackage.spu_id == spu3.id,
                    VisAssetPackage.is_current.is_(True),
                )
            )
        ).scalar_one()

    packages[spu3.spu_code] = pkg3

    # 3 Channel Listings across DOUYIN, TMALL, XIAOHONGSHU (PAGE-009)
    listing_specs: list[dict[str, Any]] = [
        {
            "spu_id": spu1.id,
            "spu_code": spu1.spu_code,
            "asset_package_id": pkg1.id,
            "channel_code": "DOUYIN",
            "shop_code": "MAIN_FLAGSHIP",
            "channel_title": "【26秋冬顶奢】100%阿尔巴斯山羊绒双面大衣手工缝制系带显瘦外套",
            "pit_mapping_payload_json": {
                "channel_code": "DOUYIN",
                "spu_code": spu1.spu_code,
                "category_path": spu1.category_path,
                "default_ship_window": "48H",
                "ship_template_id": "TPL-DY-48H",
            },
            "attr_12_check_json": {"passed_count": 12, "total_count": 12, "failed_labels": []},
            "attr_check_status": "PASS",
            "visual_4_precheck_json": {
                "degraded_to_manual": False,
                "passed_count": 4,
                "checks": [
                    {"key": "ad_law", "passed": True, "detail": "无绝对化极限违禁词"},
                    {"key": "fabric_hangtag", "passed": True, "detail": "详情页100%山羊绒与吊牌一致"},
                    {"key": "color_delta_e", "passed": True, "detail": "ΔE2000=1.35 <= 2.50"},
                    {"key": "logo_clean", "passed": True, "detail": "无竞品水印与违规牛皮癣"},
                ],
            },
            "visual_precheck_status": "PASS",
            "platform_item_id": "DY-ITEM-26AW001",
            "platform_item_url": "https://haohuo.jinritemai.com/ecommerce/trade/detail/index.html?id=DY26AW001",
            "listing_status": "PUBLISHED",
        },
        {
            "spu_id": spu1.id,
            "spu_code": spu1.spu_code,
            "asset_package_id": pkg1.id,
            "channel_code": "TMALL",
            "shop_code": "MAIN_FLAGSHIP",
            "channel_title": "26AW阿尔巴斯山羊绒双面大衣女中长款气质系带羊毛呢外套",
            "pit_mapping_payload_json": {
                "channel_code": "TMALL",
                "spu_code": spu1.spu_code,
                "category_path": spu1.category_path,
                "default_ship_window": "48H",
                "ship_template_id": "TPL-TM-48H",
            },
            "attr_12_check_json": {"passed_count": 12, "total_count": 12, "failed_labels": []},
            "attr_check_status": "PASS",
            "visual_4_precheck_json": {"degraded_to_manual": False, "passed_count": 4, "checks": []},
            "visual_precheck_status": "PASS",
            "platform_item_id": "TM-ITEM-26AW001",
            "platform_item_url": "https://detail.tmall.com/item.htm?id=TM26AW001",
            "listing_status": "READY_TO_PUBLISH",
        },
        {
            "spu_id": spu3.id,
            "spu_code": spu3.spu_code,
            "asset_package_id": pkg3.id,
            "channel_code": "XIAOHONGSHU",
            "shop_code": "MAIN_FLAGSHIP",
            "channel_title": "法式高定水溶镂空蕾丝连衣裙收腰显瘦年会礼服裙",
            "pit_mapping_payload_json": {
                "channel_code": "XIAOHONGSHU",
                "spu_code": spu3.spu_code,
                "category_path": spu3.category_path,
                "default_ship_window": "3D",
                "ship_template_id": "TPL-XHS-3D",
            },
            "attr_12_check_json": {
                "passed_count": 10,
                "total_count": 12,
                "failed_labels": ["⑤面料成分与吊牌一致性存疑", "⑩纯白底图尚未由设计师精修交付"],
            },
            "attr_check_status": "INTERCEPTED",
            "visual_4_precheck_json": {
                "degraded_to_manual": False,
                "passed_count": 2,
                "checks": [
                    {
                        "key": "fabric_hangtag",
                        "passed": False,
                        "detail": "详情页描述与水洗标锦纶65%/棉35%存在偏差，触发CHK-021红灯硬拦截",
                    },
                ],
            },
            "visual_precheck_status": "INTERCEPTED",
            "listing_status": "INTERCEPTED",
        },
    ]

    for spec in listing_specs:
        existing = (
            await session.execute(
                select(OpsChannelListing).where(
                    OpsChannelListing.spu_id == spec["spu_id"],
                    OpsChannelListing.channel_code == spec["channel_code"],
                    OpsChannelListing.shop_code == spec["shop_code"],
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(OpsChannelListing(**spec, created_by=ops_id, updated_by=ops_id))

    # 2 Shop Banner Patrol entries (PAGE-010 Tab 3)
    banner_specs: list[dict[str, Any]] = [
        {
            "channel_code": "DOUYIN",
            "shop_code": "MAIN_FLAGSHIP",
            "slot_code": "SLOT-DEMO-HERO-01",
            "banner_img_url": "s3://biz-assets/demo/banners/dy-hero-cashmere.png",
            "target_jump_url": "https://haohuo.jinritemai.com/ecommerce/trade/detail/index.html?id=DY26AW001",
            "expected_spu_id": spu1.id,
            "expected_topic_keyword": "山羊绒双面大衣",
            "is_online": True,
            "last_http_status": 200,
            "patrol_result": "OK",
            "last_patrol_at": now - timedelta(minutes=25),
        },
        {
            "channel_code": "TMALL",
            "shop_code": "MAIN_FLAGSHIP",
            "slot_code": "SLOT-DEMO-HERO-02",
            "banner_img_url": "s3://biz-assets/demo/banners/tm-hero-silk.png",
            "target_jump_url": "https://detail.tmall.com/item.htm?id=TM26AW002-OLD",
            "expected_spu_id": spus["SPU-DEMO-26AW-002"].id,
            "expected_topic_keyword": "22姆米真丝重缎",
            "is_online": True,
            "last_http_status": 200,
            "patrol_result": "TARGET_MISMATCH",
            "last_patrol_at": now - timedelta(minutes=18),
        },
    ]
    for spec in banner_specs:
        existing = (
            await session.execute(
                select(VisShopBannerPatrol).where(
                    VisShopBannerPatrol.channel_code == spec["channel_code"],
                    VisShopBannerPatrol.shop_code == spec["shop_code"],
                    VisShopBannerPatrol.slot_code == spec["slot_code"],
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(VisShopBannerPatrol(**spec, created_by=designer_id, updated_by=designer_id))

    await session.commit()
    return packages


async def _seed_alerts(
    session: AsyncSession,
    users: dict[str, SysUser],
    now: datetime,
) -> None:
    """Seed active Red/Yellow/Blue alert tickets across all 5 departments (PAGE-001 / PAGE-003)."""
    gm_id = users["gm"].id
    ops_id = users["ops_head"].id
    prod_id = users["prod_spec"].id
    proc_id = users["proc_spec"].id
    designer_id = users["designer"].id
    wh_id = users["warehouse_qc"].id

    alert_specs: list[dict[str, Any]] = [
        {
            "ticket_no": "TKT-DEMO-001",
            "rule_code": "CHK-021",
            "dept_name": "视觉组",
            "severity_level": "HIGH",
            "target_entity_type": "SPU",
            "target_entity_key": "SPU-DEMO-26AW-003",
            "error_summary": (
                "【防职业打假硬拦截】SPU-DEMO-26AW-003 高定镂空蕾丝连衣裙详情页材质描述与吊牌"
                "（锦纶65%/棉35%）存在偏差，小红书渠道草稿已拦截禁止发布。"
            ),
            "ai_evidence_snapshot_json": {
                "spu_code": "SPU-DEMO-26AW-003",
                "channel_code": "XIAOHONGSHU",
                "hangtag_composition": "锦纶 65.0% / 棉 35.0%",
                "detail_ocr_excerpt": "法式全棉蕾丝网纱（缺少锦纶主成分说明）",
                "risk_level": "职业打假退一赔三高危风险",
            },
            "hit_count": 1,
            "assignee_user_id": designer_id,
            "notify_roles_snapshot": "总经理+合规",
            "gm_supervised_flag": False,
            "sla_deadline": now + timedelta(hours=2, minutes=30),
            "is_overdue": False,
            "ticket_status": "DISPATCHED",
        },
        {
            "ticket_no": "TKT-DEMO-002",
            "rule_code": "CHK-045",
            "dept_name": "采购组",
            "severity_level": "HIGH",
            "target_entity_type": "PO",
            "target_entity_key": "PO-DEMO-202612-001",
            "error_summary": (
                "【采购虚高红灯拦截】PO-DEMO-202612-001（阿尔巴斯山羊绒双面大衣）手工下单 300 件"
                "较 AI 三要素建议量 200 件虚高 +50.00%，且 S 码尺码比例严重偏离历史均值。"
            ),
            "ai_evidence_snapshot_json": {
                "po_no": "PO-DEMO-202612-001",
                "spu_code": "SPU-DEMO-26AW-001",
                "ai_suggest_qty": 200,
                "manual_order_qty": 300,
                "over_order_rate_pct": "50.00",
                "hist_price_diff_rate_pct": "6.25",
            },
            "hit_count": 1,
            "assignee_user_id": proc_id,
            "notify_roles_snapshot": "采购主管+总经理",
            "gm_supervised_flag": True,
            "supervise_instruction": (
                "请采购与商品组今日 18:00 前联合复核历史尺码占比与杭州丝韵周产能，"
                "未完成核减前禁止向供应商正式下发采购单。"
            ),
            "sla_deadline": now + timedelta(hours=3),
            "is_overdue": False,
            "ticket_status": "RECTIFYING",
        },
        {
            "ticket_no": "TKT-DEMO-003",
            "rule_code": "CHK-006",
            "dept_name": "运营组",
            "severity_level": "MEDIUM",
            "target_entity_type": "SKU",
            "target_entity_key": "SKU-DEMO-26AW-001-OAT-M",
            "error_summary": (
                "【库存负池预警】SKU-DEMO-26AW-001-OAT-M（燕麦色/M）四渠道汇总可售池跌至 -12 件，"
                "对外可售数已强制截断为 0 防超卖，需采购提报紧急追单。"
            ),
            "ai_evidence_snapshot_json": {
                "sku_code": "SKU-DEMO-26AW-001-OAT-M",
                "raw_sellable_pool_qty": -12,
                "clamped_external_qty": 0,
                "safety_stock_threshold": 15,
            },
            "hit_count": 2,
            "assignee_user_id": ops_id,
            "notify_roles_snapshot": "采购+运营主管+总经理",
            "gm_supervised_flag": False,
            "sla_deadline": now + timedelta(hours=14),
            "is_overdue": False,
            "ticket_status": "DISPATCHED",
        },
        {
            "ticket_no": "TKT-DEMO-004",
            "rule_code": "CHK-054",
            "dept_name": "商品组",
            "severity_level": "LOW",
            "target_entity_type": "LIVE_SCHEDULE",
            "target_entity_key": "LIVE-DEMO-26AW-W52:SPU-DEMO-26AW-003",
            "error_summary": (
                "【直播表审核退回】LIVE-DEMO-26AW-W52 直播排期款 SPU-DEMO-26AW-003 资料完整度 78%，"
                "缺少成分洗护提示并超出截止提交时间，请商品专员及时补全。"
            ),
            "ai_evidence_snapshot_json": {
                "schedule_code": "LIVE-DEMO-26AW-W52",
                "spu_code": "SPU-DEMO-26AW-003",
                "field_completion_rate": 78,
            },
            "hit_count": 1,
            "assignee_user_id": prod_id,
            "notify_roles_snapshot": "商品主管+总经理",
            "gm_supervised_flag": False,
            "sla_deadline": now + timedelta(hours=48),
            "is_overdue": False,
            "ticket_status": "DISPATCHED",
        },
        {
            "ticket_no": "TKT-DEMO-005",
            "rule_code": "CHK-036",
            "dept_name": "客服组",
            "severity_level": "MEDIUM",
            "target_entity_type": "QC_DEFECT",
            "target_entity_key": "QC-DEMO-202612-001",
            "error_summary": (
                "【次品高频款品控双闭环】SPU-DEMO-26AW-002 领口车线开线次品率环比由 2.10% 升至 4.75%，"
                "待后道仓管签收品控预警单 WH-WARN-DEMO-001 并绑定生效话术。"
            ),
            "ai_evidence_snapshot_json": {
                "entry_code": "QC-DEMO-202612-001",
                "spu_code": "SPU-DEMO-26AW-002",
                "curr_defect_rate_pct": "4.75",
                "prev_defect_rate_pct": "2.10",
                "warehouse_warn_no": "WH-WARN-DEMO-001",
            },
            "hit_count": 1,
            "assignee_user_id": wh_id,
            "notify_roles_snapshot": "客服主管+后道仓管（采购需知会）",
            "gm_supervised_flag": False,
            "sla_deadline": now + timedelta(hours=18),
            "is_overdue": False,
            "ticket_status": "DISPATCHED",
        },
    ]

    for spec in alert_specs:
        existing = (
            await session.execute(
                select(GovAlertTicket).where(GovAlertTicket.ticket_no == spec["ticket_no"])
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(GovAlertTicket(**spec, created_by=gm_id, updated_by=gm_id))

    await session.commit()


async def _seed_reports(
    session: AsyncSession,
    user_ctxs: dict[str, UserContext],
    now: datetime,
) -> None:
    """Seed API-005 sales (DAILY + WEEKLY), API-006 5-competitor (4+1 NOT_COLLECTED), API-007 Ad ROI."""
    ops_ctx = user_ctxs["ops_head"]
    today = now.date()
    week_code = _iso_week_code(now)

    # 1. API-005 Sales Summary (7 consecutive days across 4 channels -> DAILY + WEEKLY reports)
    existing_weekly_sales = (
        await session.execute(
            select(OpsReportAndKnowledge).where(
                OpsReportAndKnowledge.record_category == "SALES_SUMMARY",
                OpsReportAndKnowledge.period_type == "WEEKLY",
                OpsReportAndKnowledge.period_code == week_code,
                OpsReportAndKnowledge.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()

    if existing_weekly_sales is None:
        daily_rows_7d: list[SalesMetricRowInput] = []
        channel_profiles = [
            ("DOUYIN", Decimal("180000.00"), Decimal("208500.00"), Decimal("22400.00")),
            ("TMALL", Decimal("150000.00"), Decimal("144200.00"), Decimal("18600.00")),
            ("WECHAT_VIDEO", Decimal("90000.00"), Decimal("104800.00"), Decimal("9200.00")),
            ("XIAOHONGSHU", Decimal("65000.00"), Decimal("54900.00"), Decimal("6100.00")),
        ]
        # Scale factors for a realistic 7-day curve
        day_multipliers = [
            Decimal("0.88"),
            Decimal("0.94"),
            Decimal("1.02"),
            Decimal("0.97"),
            Decimal("1.11"),
            Decimal("1.18"),
            Decimal("1.06"),
        ]
        for offset, mult in enumerate(day_multipliers):
            d = today - timedelta(days=6 - offset)
            for ch, base_t, base_g, base_r in channel_profiles:
                daily_rows_7d.append(
                    SalesMetricRowInput(
                        stat_date=d,
                        channel_code=ch,  # type: ignore[arg-type]
                        target_sales_amt=(base_t * mult).quantize(Decimal("0.01")),
                        gross_gmv_amt=(base_g * mult).quantize(Decimal("0.01")),
                        refund_amt=(base_r * mult).quantize(Decimal("0.01")),
                    )
                )

        # Weekly summary (7 days aggregated with trend_points)
        await upload_and_summarize_sales(
            session,
            ops_ctx,
            SalesReportUploadRequest(
                period_type="WEEKLY",
                period_code=week_code,
                rows=daily_rows_7d,
                publish=True,
            ),
            now=now,
        )
        # Daily summary for today so default DAILY tab loads rich data immediately
        today_rows = [r for r in daily_rows_7d if r.stat_date == today]
        await upload_and_summarize_sales(
            session,
            ops_ctx,
            SalesReportUploadRequest(
                period_type="DAILY",
                period_code=today.isoformat(),
                rows=today_rows,
                publish=True,
            ),
            now=now,
        )

    # 2. API-007 4-Platform Ad ROI Weekly Report (renders ECharts funnel + ROI comparison bar)
    existing_ad_roi = (
        await session.execute(
            select(OpsReportAndKnowledge).where(
                OpsReportAndKnowledge.record_category == "AD_ROI_REPORT",
                OpsReportAndKnowledge.period_code == week_code,
                OpsReportAndKnowledge.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()

    if existing_ad_roi is None:
        ad_rows = [
            AdMetricRowInput(
                stat_date=today,
                platform_code="QIANCHUAN_CARD",
                ad_cost_amt=Decimal("24500.00"),
                gross_gmv_amt=Decimal("960400.00"),
                impressions_cnt=412000,
                clicks_cnt=15680,
                paid_orders_cnt=428,
            ),
            AdMetricRowInput(
                stat_date=today,
                platform_code="ZHITONGCHE",
                ad_cost_amt=Decimal("18200.00"),
                gross_gmv_amt=Decimal("232960.00"),
                impressions_cnt=368000,
                clicks_cnt=4210,
                paid_orders_cnt=126,
            ),
            AdMetricRowInput(
                stat_date=today,
                platform_code="YINLI_MOFANG",
                ad_cost_amt=Decimal("14800.00"),
                gross_gmv_amt=Decimal("168720.00"),
                impressions_cnt=295000,
                clicks_cnt=8920,
                paid_orders_cnt=74,
            ),
            AdMetricRowInput(
                stat_date=today,
                platform_code="WECHAT_HEAT",
                ad_cost_amt=Decimal("12000.00"),
                gross_gmv_amt=Decimal("222000.00"),
                impressions_cnt=186000,
                clicks_cnt=6850,
                paid_orders_cnt=132,
            ),
        ]
        await analyze_or_confirm_ad_roi(
            session,
            ops_ctx,
            AdRoiAnalyzeOrConfirmRequest(
                action="IMPORT_ANALYZE",
                period_code=week_code,
                ad_rows=ad_rows,
            ),
            now=now,
        )

    # 3. API-006 5-Competitor Anti-Hallucination Report (4 collected + moco strictly NOT_COLLECTED!)
    existing_comp = (
        await session.execute(
            select(OpsReviewCompetitorInsight).where(
                OpsReviewCompetitorInsight.insight_type == "COMPETITOR_PERIOD_REPORT",
                OpsReviewCompetitorInsight.period_code == week_code,
                OpsReviewCompetitorInsight.target_key == "FIVE_BRANDS_WEEKLY",
                OpsReviewCompetitorInsight.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()

    if existing_comp is None:
        comp_records = [
            CompetitorRecordInput(
                record_id="OBS-DEMO-JNBY-01",
                shop_name="JNBY官方旗舰店",
                new_spu_cnt=24,
                avg_price=Decimal("1860.00"),
                price_band="1299-3299元",
                top_hot_sales_qty=840,
                promo_mechanism="满2000减200 + 会员积分兑换真丝丝巾",
                negative_keywords=["起球", "码数偏大", "发货偏慢"],
                observation_note="本周主推设计师廓形双面羊毛大衣，短视频种草频次提升显著。",
                collected_at=now - timedelta(hours=5),
            ),
            CompetitorRecordInput(
                record_id="OBS-DEMO-AP-01",
                shop_name="AP官方旗舰店",
                new_spu_cnt=19,
                avg_price=Decimal("2150.00"),
                price_band="1580-3680元",
                top_hot_sales_qty=610,
                promo_mechanism="早鸟预售立减150 + 顺丰次日达",
                negative_keywords=["色差明显", "袖长偏短"],
                observation_note="法式真丝衬衫与羊绒针织套装主推高客单组合装。",
                collected_at=now - timedelta(hours=4),
            ),
            CompetitorRecordInput(
                record_id="OBS-DEMO-ZZ-01",
                shop_name="致知服饰旗舰店",
                new_spu_cnt=15,
                avg_price=Decimal("1680.00"),
                price_band="990-2690元",
                top_hot_sales_qty=720,
                promo_mechanism="直播间老客专享92折 + 赠定制衣架防尘袋",
                negative_keywords=["领口变形", "预售周期长"],
                observation_note="强调老钱风实拍视频与面料克重可视化对比，转化率高。",
                collected_at=now - timedelta(hours=4),
            ),
            CompetitorRecordInput(
                record_id="OBS-DEMO-MM-01",
                shop_name="麦檬官方旗舰店",
                new_spu_cnt=28,
                avg_price=Decimal("980.00"),
                price_band="599-1699元",
                top_hot_sales_qty=1150,
                promo_mechanism="跨店满300减50 + 2件9折叠券",
                negative_keywords=["线头较多", "易起静电"],
                observation_note="高频上新平价通勤羊毛开衫，以走量拉动店铺动销。",
                collected_at=now - timedelta(hours=3),
            ),
            # Intentionally omit `moco官方旗舰店` to showcase anti-hallucination `NOT_COLLECTED`!
        ]
        await generate_competitor_report(
            session,
            ops_ctx,
            CompetitorReportGenerateRequest(
                period_type="WEEKLY",
                period_code=week_code,
                competitor_records=comp_records,
                publish=True,
            ),
            now=now,
        )


async def _seed_inventory_orders_and_procurement(
    session: AsyncSession,
    users: dict[str, SysUser],
    suppliers: dict[str, SupSupplierProfile],
    spus: dict[str, ProdSpuMaster],
    skus: dict[str, ProdSkuMaster],
    now: datetime,
) -> None:
    """Seed 4 inventory snapshots, 3 pending orders (24H/48H/3D) & 2 POs + inbound diffs."""
    ops_id = users["ops_head"].id
    proc_id = users["proc_spec"].id
    today = now.date()

    # 4 Inventory Snapshots (1 negative deficit clamped to 0 + 1 NEED_REPORT low stock + 2 healthy)
    inv_specs: list[dict[str, Any]] = [
        {
            "sku": skus["SKU-DEMO-26AW-001-OAT-S"],
            "po_unarrived_qty": 80,
            "new_inbound_total_qty": 220,
            "shipped_order_qty": 65,
            "unshipped_valid_order_qty": 22,
            "return_in_transit_qty": 6,
            "return_in_warehouse_qty": 12,
            "defect_frozen_qty": 2,
            "applied_formula_desc": "新品入库期: (新入库220 - 已发65 - 未发22 + 退货在仓12) = 145",
            "raw_sellable_pool_qty": 145,
            "channel_sellable_json": {"DOUYIN": 55, "TMALL": 45, "WECHAT_VIDEO": 25, "XIAOHONGSHU": 20},
            "overdue_order_buckets_json": {"24H": 0, "48H": 0, "3D": 0, "7D": 0},
            "uv_7d_change_pct": Decimal("12.40"),
            "cvr_7d_change_pct": Decimal("4.15"),
            "refund_rate_7d": Decimal("8.20"),
            "return_rate_7d": Decimal("11.50"),
            "abnormal_stock_report_status": "NORMAL",
        },
        {
            "sku": skus["SKU-DEMO-26AW-001-OAT-M"],
            "po_unarrived_qty": 120,
            "new_inbound_total_qty": 140,
            "shipped_order_qty": 98,
            "unshipped_valid_order_qty": 54,
            "return_in_transit_qty": 4,
            "return_in_warehouse_qty": 0,
            "defect_frozen_qty": 0,
            "applied_formula_desc": "新品入库期: (新入库140 - 已发98 - 未发54) = -12 [对外物理截断=0]",
            "raw_sellable_pool_qty": -12,
            "channel_sellable_json": {"DOUYIN": 0, "TMALL": 0, "WECHAT_VIDEO": 0, "XIAOHONGSHU": 0},
            "overdue_order_buckets_json": {"24H": 1, "48H": 0, "3D": 0, "7D": 0},
            "uv_7d_change_pct": Decimal("-18.50"),
            "cvr_7d_change_pct": Decimal("-6.20"),
            "refund_rate_7d": Decimal("14.20"),
            "return_rate_7d": Decimal("19.80"),
            "promo_recalc_snapshot_json": {
                "abnormal_report": {
                    "abnormal_reason": "直播爆单导致 M 码可售池出现 -12 件负缺口，对外库存已截断为 0",
                    "disposal_plan": "等待 PO-DEMO-202612-001 复核放行后 48 小时内加急补库",
                }
            },
            "abnormal_stock_report_status": "NEED_REPORT",
        },
        {
            "sku": skus["SKU-DEMO-26AW-002-IVY-S"],
            "po_unarrived_qty": 60,
            "new_inbound_total_qty": 160,
            "shipped_order_qty": 58,
            "unshipped_valid_order_qty": 18,
            "return_in_transit_qty": 3,
            "return_in_warehouse_qty": 4,
            "defect_frozen_qty": 0,
            "applied_formula_desc": "新品入库期: (新入库160 - 已发58 - 未发18 + 退货在仓4) = 88",
            "raw_sellable_pool_qty": 88,
            "channel_sellable_json": {"DOUYIN": 32, "TMALL": 28, "WECHAT_VIDEO": 16, "XIAOHONGSHU": 12},
            "overdue_order_buckets_json": {"24H": 0, "48H": 1, "3D": 0, "7D": 0},
            "uv_7d_change_pct": Decimal("6.80"),
            "cvr_7d_change_pct": Decimal("1.90"),
            "refund_rate_7d": Decimal("9.40"),
            "return_rate_7d": Decimal("13.20"),
            "abnormal_stock_report_status": "NORMAL",
        },
        {
            "sku": skus["SKU-DEMO-26AW-004-CAM-S"],
            "po_unarrived_qty": 0,
            "new_inbound_total_qty": 0,
            "shipped_order_qty": 42,
            "unshipped_valid_order_qty": 14,
            "return_in_transit_qty": 9,
            "return_in_warehouse_qty": 22,
            "defect_frozen_qty": 6,
            "applied_formula_desc": "老品退货仓期: (退货在仓22 - 未发14) = 8 [低于安全库存15]",
            "raw_sellable_pool_qty": 8,
            "channel_sellable_json": {"DOUYIN": 3, "TMALL": 3, "WECHAT_VIDEO": 1, "XIAOHONGSHU": 1},
            "overdue_order_buckets_json": {"24H": 0, "48H": 0, "3D": 0, "7D": 0},
            "uv_7d_change_pct": Decimal("-24.10"),
            "cvr_7d_change_pct": Decimal("-9.40"),
            "refund_rate_7d": Decimal("21.30"),
            "return_rate_7d": Decimal("26.80"),
            "promo_recalc_snapshot_json": {
                "abnormal_report": {
                    "abnormal_reason": "老品退货仓次品冻结偏高，可售仅余 8 件低于安全库存阈值 15 件",
                }
            },
            "abnormal_stock_report_status": "NEED_REPORT",
        },
    ]

    for spec in inv_specs:
        sku = spec.pop("sku")
        existing = (
            await session.execute(
                select(OpsChannelInventorySnap).where(
                    OpsChannelInventorySnap.sku_code == sku.sku_code
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                OpsChannelInventorySnap(
                    sku_id=sku.id,
                    sku_code=sku.sku_code,
                    spu_code=sku.spu_code,
                    last_calc_at=now - timedelta(minutes=15),
                    created_by=ops_id,
                    updated_by=ops_id,
                    **spec,
                )
            )

    # 3 Pending Orders across 24H / 48H / 3D (PAGE-011 Tab 2)
    order_specs: list[dict[str, Any]] = [
        {
            "channel_code": "DOUYIN",
            "platform_order_no": "ORD-DEMO-DY-24H-001",
            "sku": skus["SKU-DEMO-26AW-001-OAT-M"],
            "order_qty": 2,
            "paid_at": now - timedelta(hours=22),
            "promise_latest_ship_at": now + timedelta(hours=2),
            "sla_bucket": "24H",
            "urge_status": "NEAR_OVERDUE",
            "tracking_no_feedback": "已催促仓库优先拣货，等待顺丰揽收单号回填",
        },
        {
            "channel_code": "TMALL",
            "platform_order_no": "ORD-DEMO-TM-48H-002",
            "sku": skus["SKU-DEMO-26AW-002-IVY-S"],
            "order_qty": 1,
            "paid_at": now - timedelta(hours=54),
            "promise_latest_ship_at": now - timedelta(hours=6),
            "sla_bucket": "48H",
            "urge_status": "OVERDUE",
            "tracking_no_feedback": "超时 6 小时未发出，已升级客服主动致电买家并申请免罚报备",
        },
        {
            "channel_code": "WECHAT_VIDEO",
            "platform_order_no": "ORD-DEMO-WX-3D-003",
            "sku": skus["SKU-DEMO-26AW-004-CAM-M"],
            "order_qty": 1,
            "paid_at": now - timedelta(hours=30),
            "promise_latest_ship_at": now + timedelta(hours=42),
            "sla_bucket": "3D",
            "urge_status": "NORMAL",
            "tracking_no_feedback": "正常排单打包中，预计明日上午出库",
        },
    ]

    for spec in order_specs:
        sku = spec.pop("sku")
        existing = (
            await session.execute(
                select(OpsPendingOrderAging).where(
                    OpsPendingOrderAging.channel_code == spec["channel_code"],
                    OpsPendingOrderAging.platform_order_no == spec["platform_order_no"],
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                OpsPendingOrderAging(
                    sku_id=sku.id,
                    sku_code=sku.sku_code,
                    created_by=ops_id,
                    updated_by=ops_id,
                    **spec,
                )
            )

    # 2 Purchase Orders (1 RISK_INTERCEPTED inflated PO + 1 PARTIAL_INBOUND in-transit PO with inbound diff)
    po1_no = "PO-DEMO-202612-001"
    existing_po1 = (
        await session.execute(
            select(ProcPurchaseOrder).where(ProcPurchaseOrder.po_no == po1_no)
        )
    ).scalar_one_or_none()
    if existing_po1 is None:
        session.add(
            ProcPurchaseOrder(
                po_no=po1_no,
                order_type="REORDER_CHASE",
                spu_id=spus["SPU-DEMO-26AW-001"].id,
                spu_code="SPU-DEMO-26AW-001",
                supplier_id=suppliers["SUP-DEMO-001"].id,
                forecast_three_factors_json={
                    "avg_daily_sales": "24.50",
                    "lead_days": 7,
                    "safety_stock_days": 5,
                    "curr_sellable_qty": 94,
                    "formula_note": "三要素建议量 = 24.5 × (7+5) - 94 = 200 件",
                },
                sku_order_lines_json=[
                    {
                        "sku_code": "SKU-DEMO-26AW-001-OAT-S",
                        "ai_suggest_qty": 90,
                        "manual_qty": 210,
                        "hist_size_ratio": "45.00",
                    },
                    {
                        "sku_code": "SKU-DEMO-26AW-001-OAT-M",
                        "ai_suggest_qty": 110,
                        "manual_qty": 90,
                        "hist_size_ratio": "55.00",
                    },
                ],
                ai_total_suggest_qty=200,
                manual_total_order_qty=300,
                over_order_rate=Decimal("50.00"),
                is_ratio_abnormal=True,
                unit_cost_price=Decimal("880.00"),
                total_order_amount=Decimal("264000.00"),
                hist_price_diff_rate=Decimal("6.25"),
                coop_mode_snapshot="月结30天 · 首付30%定金 · 次品包退换",
                capacity_verified_flag=False,
                capacity_verify_note="待确认杭州丝韵本周 800 件排产档期与尺码核减方案",
                promised_delivery_date=today + timedelta(days=9),
                latest_eta_date=today + timedelta(days=11),
                po_status="RISK_INTERCEPTED",
                created_by=proc_id,
                updated_by=proc_id,
            )
        )

    po2_no = "PO-DEMO-202612-002"
    existing_po2 = (
        await session.execute(
            select(ProcPurchaseOrder).where(ProcPurchaseOrder.po_no == po2_no)
        )
    ).scalar_one_or_none()
    if existing_po2 is None:
        po2 = ProcPurchaseOrder(
            po_no=po2_no,
            order_type="REORDER_CHASE",
            spu_id=spus["SPU-DEMO-26AW-002"].id,
            spu_code="SPU-DEMO-26AW-002",
            supplier_id=suppliers["SUP-DEMO-001"].id,
            forecast_three_factors_json={
                "avg_daily_sales": "18.00",
                "lead_days": 7,
                "safety_stock_days": 4,
                "curr_sellable_qty": 88,
                "formula_note": "三要素建议量 = 18.0 × (7+4) - 88 = 110 件（实下120件，偏差+9.09%合规）",
            },
            sku_order_lines_json=[
                {
                    "sku_code": "SKU-DEMO-26AW-002-IVY-S",
                    "ai_suggest_qty": 55,
                    "manual_qty": 60,
                    "hist_size_ratio": "50.00",
                },
                {
                    "sku_code": "SKU-DEMO-26AW-002-IVY-M",
                    "ai_suggest_qty": 55,
                    "manual_qty": 60,
                    "hist_size_ratio": "50.00",
                },
            ],
            ai_total_suggest_qty=110,
            manual_total_order_qty=120,
            over_order_rate=Decimal("9.09"),
            is_ratio_abnormal=False,
            unit_cost_price=Decimal("360.00"),
            total_order_amount=Decimal("43200.00"),
            hist_price_diff_rate=Decimal("0.00"),
            coop_mode_snapshot="月结30天 · 首付30%定金 · 严控针脚品控",
            capacity_verified_flag=True,
            capacity_verify_note="已核验杭州丝韵本周产能充足，首批已发顺丰快运",
            promised_delivery_date=today + timedelta(days=3),
            latest_eta_date=today + timedelta(days=4),
            po_status="PARTIAL_INBOUND",
            created_by=proc_id,
            updated_by=proc_id,
        )
        session.add(po2)
        await session.flush()

        session.add_all(
            [
                ProcPurchaseInboundDiff(
                    po_id=po2.id,
                    po_no=po2_no,
                    sku_code="SKU-DEMO-26AW-002-IVY-S",
                    ordered_qty=60,
                    supplier_shipped_qty=60,
                    logistics_signed_at=now - timedelta(hours=18),
                    first_inbound_at=now - timedelta(hours=12),
                    is_inbound_timeout=False,
                    warehouse_inbound_good_qty=59,
                    purchase_return_out_qty=0,
                    net_inbound_qty=59,
                    tolerance_diff_rate=Decimal("-1.67"),
                    applied_tolerance_limit_pct=Decimal("3.00"),
                    reconcile_status="MATCHED",
                    follow_and_diff_remark="实收 59 件在 ±3% 容差内，已入良品库",
                    created_by=proc_id,
                    updated_by=proc_id,
                ),
                ProcPurchaseInboundDiff(
                    po_id=po2.id,
                    po_no=po2_no,
                    sku_code="SKU-DEMO-26AW-002-IVY-M",
                    ordered_qty=60,
                    supplier_shipped_qty=54,
                    logistics_signed_at=now - timedelta(hours=16),
                    first_inbound_at=now - timedelta(hours=10),
                    is_inbound_timeout=False,
                    warehouse_inbound_good_qty=50,
                    purchase_return_out_qty=2,
                    net_inbound_qty=48,
                    tolerance_diff_rate=Decimal("-20.00"),
                    applied_tolerance_limit_pct=Decimal("3.00"),
                    reconcile_status="SHIP_RECV_DIFF",
                    follow_and_diff_remark="工厂实发少发6件且质检退次2件，已通知工厂尾货补齐",
                    created_by=proc_id,
                    updated_by=proc_id,
                ),
            ]
        )

    await session.commit()


async def _seed_ops_insights_progress_kb_and_cs(
    session: AsyncSession,
    users: dict[str, SysUser],
    user_ctxs: dict[str, UserContext],
    spus: dict[str, ProdSpuMaster],
    now: datetime,
) -> None:
    """Seed API-028 masked review cluster, API-029 progress + 2 KB SOPs, and PAGE-014 CS scripts & QC dual-loop."""
    ops_ctx = user_ctxs["ops_head"]
    cs_id = users["cs_spec"].id
    gm_id = users["gm"].id
    week_code = _iso_week_code(now)
    review_month = now.strftime("%Y-%m")
    spu1 = spus["SPU-DEMO-26AW-001"]
    spu2 = spus["SPU-DEMO-26AW-002"]

    # 1. API-028 Masked Self Review Cluster (`SELF_REVIEW_LOOK` on SPU-DEMO-26AW-001)
    existing_self = (
        await session.execute(
            select(OpsReviewCompetitorInsight).where(
                OpsReviewCompetitorInsight.insight_type == "SELF_REVIEW_LOOK",
                OpsReviewCompetitorInsight.period_code == week_code,
                OpsReviewCompetitorInsight.target_key == spu1.spu_code,
                OpsReviewCompetitorInsight.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()

    if existing_self is None:
        raw_reviews = [
            RawReviewInput(
                review_id="REV-DEMO-001",
                channel_code="DOUYIN",
                buyer_nick="林小桃爱羊绒",
                content=(
                    "100%羊绒手感超级柔软糯滑，上身非常显瘦高级！燕麦色无色差，"
                    "联系我13812345678还可以发穿搭买家秀，强烈回购。"
                ),
                rating=5,
                reviewed_at=now - timedelta(days=2),
                likes_cnt=42,
            ),
            RawReviewInput(
                review_id="REV-DEMO-002",
                channel_code="TMALL",
                buyer_nick="陈安琪在上海",
                content=(
                    "面料版型非常满意，双面手工撬边很精致，保暖性很好；就是S码袖长稍微偏长一点，"
                    "微信号chenanqi8899客服响应很快帮我换了腰带。"
                ),
                rating=4,
                reviewed_at=now - timedelta(days=1),
                likes_cnt=19,
            ),
            RawReviewInput(
                review_id="REV-DEMO-003",
                channel_code="WECHAT_VIDEO",
                buyer_nick="周女士高端衣橱",
                content=(
                    "质感和专柜五千多的一模一样，垂坠感很棒不起静电，送货地址杭州市西湖区文三路88号"
                    "顺丰次日达包装特别有仪式感。"
                ),
                rating=5,
                reviewed_at=now - timedelta(hours=14),
                likes_cnt=27,
            ),
            RawReviewInput(
                review_id="REV-DEMO-004",
                channel_code="DOUYIN",
                buyer_nick="王静静",
                content="衣服版型很显高，唯一不足是领口挂标稍微硬了一点，希望下一批改良。",
                rating=4,
                reviewed_at=now - timedelta(hours=8),
                likes_cnt=8,
            ),
        ]
        await run_review_cluster_and_benchmark(
            session,
            ops_ctx,
            ReviewClusterRequest(
                mode="SELF_CLUSTER",
                spu_code=spu1.spu_code,
                period_code=week_code,
                channel_codes=["DOUYIN", "TMALL", "WECHAT_VIDEO"],
                reviews_payload=raw_reviews,
                publish_now=True,
            ),
            now=now,
        )

    # 2. API-029 Weekly Work Progress Report (`WORK_PROGRESS`)
    existing_wp = (
        await session.execute(
            select(OpsReportAndKnowledge).where(
                OpsReportAndKnowledge.record_category == "WORK_PROGRESS",
                OpsReportAndKnowledge.period_code == week_code,
                OpsReportAndKnowledge.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()

    if existing_wp is None:
        await run_team_progress_and_knowledge(
            session,
            ops_ctx,
            TeamProgressAndKnowledgeRequest(
                domain="WORK_PROGRESS",
                action="SUBMIT",
                period_type="WEEKLY",
                period_code=week_code,
                channel_code="TMALL",
                title=f"{week_code} 天猫与多渠道运营周度工作进度汇报",
                tasks=[
                    WorkProgressTaskInput(
                        task_id="T-DEMO-01",
                        task_title="完成 26AW 阿尔巴斯双面羊绒大衣四渠道全量主图与卖点齐套上架",
                        completion_status="COMPLETED",
                        result_summary="抖音/天猫 12项属性与4项视觉前置质检全部通过，首周净销达成率超 103%。",
                    ),
                    WorkProgressTaskInput(
                        task_id="T-DEMO-02",
                        task_title="推进高定镂空蕾丝连衣裙小红书与抖音专场视觉重修过审",
                        completion_status="IN_PROGRESS",
                        result_summary="已提交实拍原图至不可篡改原图库并进入设计师精修队列。",
                        unfinished_reason=(
                            "因该款属于 HOLLOW_LACE 重工镂空蕾丝工艺，须由视觉设计师人工精修白底图"
                            "并复核锦纶65%/棉35%吊牌成分一致性后方可放行上架。"
                        ),
                        expected_finish_date=(now.date() + timedelta(days=2)).isoformat(),
                        upstream_ticket_no="TKT-DEMO-001",
                        next_action_plan="明日 14:00 前联合视觉设计师与合规复核详情页文字并重跑预检。",
                    ),
                ],
            ),
            now=now,
        )

    # 3. API-029 Knowledge Base (`KNOWLEDGE_SOP` + `WEEKLY_NEW_SELLING_PT`)
    kb_specs: list[dict[str, Any]] = [
        {
            "title": "大促前高危面料成分与吊牌一致性三级复核 SOP（防职业打假）",
            "knowledge_category": "SOP_REVIEW",
            "period_type": "EVERGREEN",
            "period_code": "EVERGREEN",
            "tags": ["防职业打假", "面料成分", "CHK-021", "大促规范"],
            "linked_rule_codes": ["CHK-021"],
            "applicable_channels": ["DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU"],
            "content_markdown": (
                "### 适用范围\n覆盖全渠道高单价羊绒、桑蚕丝、混纺蕾丝款式上架前合规自查。\n\n"
                "### 三级复核步骤\n"
                "1. **商品专员**：上传检测报告与水洗标原图，确认纤维成分百分比精确汇总等于 100.0%。\n"
                "2. **视觉设计师**：详情页卖点文案严禁将混纺简写为“全棉/纯丝”，主图与吊牌逐字对齐。\n"
                "3. **上架专员**：触发 AI 12 项属性核对与 4 项视觉预检，红灯拦截款一律不得强行发布。"
            ),
            "target_reuse": 5,
        },
        {
            "title": "26AW 阿尔巴斯双面羊绒大衣高转化卖点与买家需求话术清单",
            "knowledge_category": "WEEKLY_SELLING_POINT",
            "period_type": "WEEKLY",
            "period_code": week_code,
            "tags": ["新品卖点", "羊绒大衣", "直播手卡", "高转化"],
            "linked_rule_codes": ["CHK-014", "CHK-054"],
            "applicable_channels": ["DOUYIN", "TMALL", "WECHAT_VIDEO"],
            "spu_code": spu1.spu_code,
            "content_markdown": (
                "### 核心高转化卖点（基于三渠道脱敏买家秀聚类）\n"
                "- **克重与保暖**：680g 100% 阿尔巴斯山羊绒，轻盈不压肩。\n"
                "- **显瘦版型**：微落肩 H 版型配合系带两穿，小个子友好不拖沓。\n"
                "- **差异化应对**：针对竞品普遍反馈的起球/色差痛点，主图突出 ΔE2000=1.35 零色差实拍保真。"
            ),
            "target_reuse": 3,
        },
    ]

    for spec in kb_specs:
        existing_kb = (
            await session.execute(
                select(OpsReportAndKnowledge).where(
                    OpsReportAndKnowledge.title == spec["title"],
                    OpsReportAndKnowledge.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if existing_kb is None:
            target_reuse = spec.pop("target_reuse")
            res = await run_team_progress_and_knowledge(
                session,
                ops_ctx,
                TeamProgressAndKnowledgeRequest(
                    domain="KNOWLEDGE_BASE",
                    action="PUBLISH",
                    **spec,
                ),
                now=now,
            )
            if res.record_id is not None and target_reuse > 0:
                kb_row = (
                    await session.execute(
                        select(OpsReportAndKnowledge).where(OpsReportAndKnowledge.id == res.record_id)
                    )
                ).scalar_one()
                kb_row.reuse_count = target_reuse
                await session.commit()

    # 4. PAGE-014: 2 APPROVED standard CS scripts for SPU-DEMO-26AW-001 + 1 DUAL_LOOP_OPEN CHK-036 defect
    script_specs: list[dict[str, Any]] = [
        {
            "entry_code": "SCR-DEMO-001",
            "entry_type": "CS_SCRIPT",
            "spu_id": spu1.id,
            "spu_code": spu1.spu_code,
            "issue_theme_tag": "尺码版型与显瘦选码建议",
            "ai_draft_text": json.dumps(
                {
                    "question_text": "身高162cm体重54kg穿S码还是M码更显瘦？里面会叠穿厚毛衣。",
                    "empathy_part": "您好，这款阿尔巴斯双面羊绒大衣采用微落肩 H 型剪裁，上身线条利落很显高挑。",
                    "explanation_part": (
                        "S码胸围106cm适合45-55kg日常内搭羊绒衫；"
                        "M码胸围110cm更适合叠穿较厚毛衣或偏好松弛感。"
                    ),
                    "solution_part": (
                        "结合您162cm/54kg且会叠穿厚毛衣，推荐首选M码穿着更舒展；"
                        "收到试穿如觉得偏宽松支持7天无理由免费换码。"
                    ),
                    "full_draft": (
                        "您好，这款阿尔巴斯双面羊绒大衣采用微落肩H型剪裁，上身利落显高。"
                        "结合您162cm/54kg且内搭厚毛衣，推荐首选M码（胸围110cm）活动更舒展；"
                        "若偏好合身通勤感可选S码，收货后均支持7天无理由换码服务。"
                    ),
                },
                ensure_ascii=False,
            ),
            "approved_standard_text": (
                "您好，这款100%阿尔巴斯山羊绒双面大衣为微落肩H型显瘦版型。"
                "S码衣长108cm/胸围106cm建议45-55kg，M码衣长111cm/胸围110cm建议55-65kg。"
                "如冬季习惯叠穿较厚针织衫，推荐选择M码更显松弛大气；支持收货7天无理由调换尺码。"
            ),
            "approval_status": "APPROVED",
        },
        {
            "entry_code": "SCR-DEMO-002",
            "entry_type": "CS_SCRIPT",
            "spu_id": spu1.id,
            "spu_code": spu1.spu_code,
            "issue_theme_tag": "100%山羊绒洗护保养与起球说明",
            "ai_draft_text": json.dumps(
                {
                    "question_text": "纯羊绒大衣平时怎么清洗打理？穿久了会起球吗？",
                    "empathy_part": "感谢您的细心询问，天然100%山羊绒纤维细腻软糯，正确养护可以穿很多年。",
                    "explanation_part": (
                        "纯羊绒属天然蛋白纤维，在高频摩擦部位（如腋下、背包处）"
                        "产生轻微浮毛属正常物理特性。"
                    ),
                    "solution_part": (
                        "建议换季时送专业干洗，日常穿着间隔1-2天让纤维回弹，"
                        "并用附赠软毛羊绒刷顺纹理轻刷护理。"
                    ),
                    "full_draft": (
                        "感谢您的咨询！天然100%阿尔巴斯山羊绒在高频摩擦处偶有轻微浮毛属正常纤维特性。"
                        "建议日常穿着后间隔1-2天悬挂回弹，用软毛羊绒刷顺毛轻刷，换季送专业干洗店养护即可保持蓬松光泽。"
                    ),
                },
                ensure_ascii=False,
            ),
            "approved_standard_text": (
                "您好，天然100%阿尔巴斯山羊绒纤维柔软细腻，在背包或袖口高频摩擦处偶有轻微浮毛属正常物理现象。"
                "建议连续穿着1-2天后悬挂静置回弹，配合软毛刷顺纹理轻理，换季请送专业干洗（不可水洗机洗），"
                "日常如有护理疑问随时联系在线客服为您提供保养指导。"
            ),
            "approval_status": "APPROVED",
        },
    ]

    for spec in script_specs:
        existing = (
            await session.execute(
                select(CsScriptAndQcReview).where(
                    CsScriptAndQcReview.entry_code == spec["entry_code"]
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                CsScriptAndQcReview(
                    **spec,
                    warehouse_sign_status="NOT_REQUIRED",
                    created_by=cs_id,
                    updated_by=gm_id,
                )
            )

    # 1 DUAL_LOOP_OPEN CHK-036 defect review item (SPU-DEMO-26AW-002)
    qc_code = "QC-DEMO-202612-001"
    existing_qc = (
        await session.execute(
            select(CsScriptAndQcReview).where(CsScriptAndQcReview.entry_code == qc_code)
        )
    ).scalar_one_or_none()
    if existing_qc is None:
        session.add(
            CsScriptAndQcReview(
                entry_code=qc_code,
                entry_type="QC_DEFECT_REVIEW",
                spu_id=spu2.id,
                spu_code=spu2.spu_code,
                issue_theme_tag="领口车线开线与线头次品",
                ai_draft_text=json.dumps(
                    {
                        "shipped_qty": 400,
                        "is_high_freq": True,
                        "is_major_defect": True,
                        "is_repeated_prev_month": True,
                        "chk036_ticket_no": "TKT-DEMO-005",
                        "cc_procurement_notified": True,
                        "rework_plan": "待后道仓管签收并启动真丝领口100%全检与剪线返修",
                    },
                    ensure_ascii=False,
                ),
                review_month=review_month,
                defect_qty=19,
                curr_defect_rate_pct=Decimal("4.75"),
                prev_defect_rate_pct=Decimal("2.10"),
                linked_standard_script_id=None,
                warehouse_warn_no="WH-WARN-DEMO-001",
                warehouse_sign_status="UNSIGNED",
                approval_status="DUAL_LOOP_OPEN",
                created_by=cs_id,
                updated_by=cs_id,
            )
        )

    await session.commit()


async def _evict_demo_redis_cache() -> None:
    """Clear stale Redis card caches for demo SPUs so fresh data is served immediately."""
    try:
        client = get_redis()
        keys = [k async for k in client.scan_iter(match="cs:spu_card:SPU-DEMO-*")]
        if keys:
            await client.delete(*keys)
    except Exception:
        pass


async def clear_demo_data() -> None:
    """Remove all DEMO-* entities & demo users cleanly using DATABASE_ADMIN_URL (admin DELETE)."""
    settings = get_settings()
    admin_engine = create_async_engine(
        settings.DATABASE_ADMIN_URL,
        pool_pre_ping=True,
        connect_args={"server_settings": {"timezone": settings.TZ}},
    )
    admin_factory = async_sessionmaker(bind=admin_engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with admin_factory() as session:
            # Resolve demo user IDs first so we can clean demo audit logs & owned records accurately
            user_rows = (
                await session.execute(
                    text("SELECT id FROM sys_user WHERE username = ANY(:usernames)"),
                    {"usernames": list(DEMO_USERNAMES)},
                )
            ).all()
            demo_user_ids = [int(r[0]) for r in user_rows]

            spu_rows = (
                await session.execute(
                    text("SELECT id FROM prod_spu_master WHERE spu_code LIKE 'SPU-DEMO-%'")
                )
            ).all()
            demo_spu_ids = [int(r[0]) for r in spu_rows]

            sup_rows = (
                await session.execute(
                    text("SELECT id FROM sup_supplier_profile WHERE supplier_code LIKE 'SUP-DEMO-%'")
                )
            ).all()
            demo_sup_ids = [int(r[0]) for r in sup_rows]

            # Delete in strict reverse FK dependency order
            await session.execute(
                text("DELETE FROM vis_image_vector_index WHERE spu_code LIKE 'SPU-DEMO-%'")
            )
            await session.execute(
                text("DELETE FROM ops_channel_listing WHERE spu_code LIKE 'SPU-DEMO-%'")
            )
            await session.execute(
                text("DELETE FROM vis_shop_banner_patrol WHERE slot_code LIKE 'SLOT-DEMO-%'")
            )
            await session.execute(
                text("DELETE FROM vis_asset_package WHERE spu_code LIKE 'SPU-DEMO-%'")
            )
            await session.execute(
                text("DELETE FROM ops_pending_order_aging WHERE platform_order_no LIKE 'ORD-DEMO-%'")
            )
            await session.execute(
                text("DELETE FROM ops_channel_inventory_snap WHERE spu_code LIKE 'SPU-DEMO-%'")
            )
            await session.execute(
                text("DELETE FROM proc_purchase_inbound_diff WHERE po_no LIKE 'PO-DEMO-%'")
            )
            await session.execute(
                text("DELETE FROM proc_purchase_order WHERE po_no LIKE 'PO-DEMO-%'")
            )
            await session.execute(
                text(
                    "DELETE FROM cs_script_and_qc_review "
                    "WHERE entry_code LIKE 'SCR-DEMO-%' OR entry_code LIKE 'QC-DEMO-%' "
                    "OR spu_code LIKE 'SPU-DEMO-%'"
                )
            )
            if demo_spu_ids:
                await session.execute(
                    text(
                        "DELETE FROM prod_sample_loan_log WHERE sample_id IN "
                        "(SELECT id FROM prod_sample_garment WHERE sample_code LIKE 'SMP-DEMO-%')"
                    )
                )
                await session.execute(
                    text("DELETE FROM prod_sample_garment WHERE sample_code LIKE 'SMP-DEMO-%'")
                )
                await session.execute(
                    text("DELETE FROM prod_live_schedule_item WHERE schedule_code LIKE 'LIVE-DEMO-%'")
                )
                await session.execute(
                    text("DELETE FROM prod_sku_master WHERE spu_id = ANY(:spu_ids)"),
                    {"spu_ids": demo_spu_ids},
                )
                await session.execute(
                    text("DELETE FROM prod_spu_master WHERE id = ANY(:spu_ids)"),
                    {"spu_ids": demo_spu_ids},
                )
            if demo_sup_ids:
                await session.execute(
                    text(
                        "DELETE FROM sup_fulfillment_incident "
                        "WHERE incident_no LIKE 'INC-DEMO-%' OR supplier_id = ANY(:sup_ids)"
                    ),
                    {"sup_ids": demo_sup_ids},
                )
                await session.execute(
                    text("DELETE FROM sup_supplier_profile WHERE id = ANY(:sup_ids)"),
                    {"sup_ids": demo_sup_ids},
                )

            await session.execute(
                text("DELETE FROM gov_alert_ticket WHERE ticket_no LIKE 'TKT-DEMO-%'")
            )
            await session.execute(
                text(
                    "DELETE FROM ops_review_competitor_insight "
                    "WHERE target_key LIKE 'SPU-DEMO-%' "
                    "OR (insight_type = 'COMPETITOR_PERIOD_REPORT' AND created_by = ANY(:uids))"
                ),
                {"uids": demo_user_ids or [-1]},
            )
            if demo_user_ids:
                await session.execute(
                    text("DELETE FROM ops_report_and_knowledge WHERE owner_user_id = ANY(:uids)"),
                    {"uids": demo_user_ids},
                )
                await session.execute(
                    text("DELETE FROM ops_channel_metric_daily WHERE uploaded_by = ANY(:uids)"),
                    {"uids": demo_user_ids},
                )
                await session.execute(
                    text("DELETE FROM gov_audit_log WHERE operator_id = ANY(:uids)"),
                    {"uids": demo_user_ids},
                )
                await session.execute(
                    text("DELETE FROM sys_user WHERE id = ANY(:uids)"),
                    {"uids": demo_user_ids},
                )

            await session.commit()
    finally:
        await admin_engine.dispose()

    # Clean demo objects from `biz-assets` (NEVER touch WORM `raw-vault`)
    try:
        storage = get_storage()
        bucket = get_settings().S3_BUCKET_BIZ_ASSETS
        client = storage.default_client
        for prefix in ("demo/", "white_bg/SPU-DEMO-"):
            resp = client.list_objects_v2(Bucket=bucket, Prefix=prefix)
            contents = resp.get("Contents") or []
            if contents:
                client.delete_objects(
                    Bucket=bucket,
                    Delete={"Objects": [{"Key": obj["Key"]} for obj in contents]},
                )
    except Exception:
        pass

    await _evict_demo_redis_cache()
    print("[seed_demo_data] Cleared all DEMO-* records, demo users, and demo biz-assets cleanly.")


async def seed_all() -> dict[str, int]:
    """Idempotently seed all showcase entities using least-privilege `app_rw_user`."""
    now = _now_shanghai()
    factory = get_session_factory()

    async with factory() as session:
        users = await _seed_users(session)
        user_ctxs = {uname: build_user_context(u) for uname, u in users.items()}
        suppliers = await _seed_suppliers_and_incident(session, users, now)
        spus, skus = await _seed_products(session, users, suppliers)
        await _seed_samples_and_live_schedules(session, users, suppliers, spus, now)
        await _seed_visual_packages_listings_banners(session, users, user_ctxs, spus, now)
        await _seed_alerts(session, users, now)
        await _seed_reports(session, user_ctxs, now)
        await _seed_inventory_orders_and_procurement(session, users, suppliers, spus, skus, now)
        await _seed_ops_insights_progress_kb_and_cs(session, users, user_ctxs, spus, now)

        # Collect final live counts for verification printout
        table_names = (
            "sys_user",
            "sup_supplier_profile",
            "sup_fulfillment_incident",
            "prod_spu_master",
            "prod_sku_master",
            "prod_sample_garment",
            "prod_live_schedule_item",
            "vis_asset_package",
            "vis_image_vector_index",
            "ops_channel_listing",
            "vis_shop_banner_patrol",
            "gov_alert_ticket",
            "ops_channel_metric_daily",
            "ops_report_and_knowledge",
            "ops_review_competitor_insight",
            "ops_channel_inventory_snap",
            "ops_pending_order_aging",
            "proc_purchase_order",
            "proc_purchase_inbound_diff",
            "cs_script_and_qc_review",
        )
        counts: dict[str, int] = {}
        for tbl in table_names:
            val = (await session.execute(text(f"SELECT COUNT(*) FROM {tbl}"))).scalar_one()
            counts[tbl] = int(val)

    await _evict_demo_redis_cache()
    return counts


async def _main_async(args: argparse.Namespace) -> None:
    try:
        if args.clear:
            await clear_demo_data()
            return
        if args.reset:
            await clear_demo_data()
        counts = await seed_all()
        print("[seed_demo_data] Live dev PG16 seeded successfully (app_rw_user). Table counts:")
        for tbl, cnt in counts.items():
            print(f"  - {tbl:32s}: {cnt}")
    finally:
        await close_redis()
        await dispose_db_engine()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Idempotent live-dev demo data seeder for Apparel AI Cockpit."
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--clear",
        action="store_true",
        help="Remove DEMO-* showcase rows and the 7 demo accounts cleanly via admin connection.",
    )
    group.add_argument(
        "--reset",
        action="store_true",
        help="Run --clear followed immediately by a fresh idempotent seed.",
    )
    asyncio.run(_main_async(parser.parse_args()))


if __name__ == "__main__":
    main()
