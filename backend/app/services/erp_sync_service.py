"""Business services for API-011 ERP dual-channel sync, patrol pause (CHK-055) & downloads."""

from __future__ import annotations

from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.erp_adapter import (
    ErpDualChannelAdapter,
    ErpSnapshotRecord,
    ErpSpuExportRow,
    ExcelErpDriver,
    is_cost_package_name,
    validate_erp_package_name,
)
from app.core.audit import write_audit_log
from app.core.desensitize import can_view_cost
from app.core.exceptions import BizError, ErrorCode
from app.core.security import UserContext, record_security_audit
from app.models.channel import OpsChannelListing
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.rules.alert_engine import AlertEngine
from app.schemas.common import quantize_money
from app.schemas.erp import (
    ErpAbnormalSpuItem,
    ErpSyncAndCheckRequest,
    ErpSyncAndCheckResponse,
)
from app.services.cs_service import invalidate_cs_spu_card_cache


async def _load_spus_with_skus(
    session: AsyncSession,
    spu_codes: list[str],
) -> tuple[list[ProdSpuMaster], dict[int, list[ProdSkuMaster]]]:
    normalized = [c.strip().upper() for c in spu_codes if c and c.strip()]
    if not normalized:
        return [], {}
    spus = (
        await session.execute(
            select(ProdSpuMaster)
            .where(
                ProdSpuMaster.spu_code.in_(normalized),
                ProdSpuMaster.is_deleted.is_(False),
            )
            .order_by(ProdSpuMaster.id.asc())
        )
    ).scalars().all()
    found_codes = {s.spu_code for s in spus}
    missing = [c for c in normalized if c not in found_codes]
    if missing:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"商品主数据不存在: {', '.join(missing)}",
            http_status=status.HTTP_404_NOT_FOUND,
        )

    spu_ids = [s.id for s in spus]
    skus = (
        await session.execute(
            select(ProdSkuMaster)
            .where(ProdSkuMaster.spu_id.in_(spu_ids), ProdSkuMaster.is_deleted.is_(False))
            .order_by(ProdSkuMaster.id.asc())
        )
    ).scalars().all()
    sku_map: dict[int, list[ProdSkuMaster]] = {sid: [] for sid in spu_ids}
    for sku in skus:
        sku_map[sku.spu_id].append(sku)
    return list(spus), sku_map


def _build_export_rows(
    spus: list[ProdSpuMaster],
    sku_map: dict[int, list[ProdSkuMaster]],
    *,
    include_cost: bool,
) -> list[ErpSpuExportRow]:
    rows: list[ErpSpuExportRow] = []
    for spu in spus:
        for sku in sku_map.get(spu.id, []):
            rows.append(
                ErpSpuExportRow(
                    spu_code=spu.spu_code,
                    spu_name=spu.spu_name,
                    standard_title=spu.standard_title or spu.spu_name,
                    category_path=spu.category_path,
                    exec_standard=spu.exec_standard,
                    safety_category=spu.safety_category,
                    skc_color_code=sku.skc_color_code,
                    color_name=sku.color_name,
                    size_code=sku.size_code,
                    sku_code=sku.sku_code,
                    tag_orig_price=str(quantize_money(sku.tag_orig_price)),
                    daily_sell_price=str(quantize_money(sku.daily_sell_price)),
                    promo_floor_price=str(quantize_money(sku.promo_floor_price)),
                    unit_cost_price=(
                        str(quantize_money(sku.unit_cost_price))
                        if (include_cost and sku.unit_cost_price is not None)
                        else None
                    ),
                )
            )
    return rows


async def execute_erp_sync_and_check(
    session: AsyncSession,
    user_ctx: UserContext | None,
    req: ErpSyncAndCheckRequest,
    *,
    client_ip: str = "",
    adapter: ErpDualChannelAdapter | None = None,
) -> ErpSyncAndCheckResponse:
    """API-011: Dual-channel ERP sync, manual receipt confirm, and published-SPU CHK-055 patrol."""
    effective_adapter = adapter if adapter is not None else ErpDualChannelAdapter()
    actor_id = user_ctx.user_id if user_ctx is not None else 0
    include_cost = can_view_cost(user_ctx) if user_ctx is not None else False

    # ------------------------------------------------------------------
    # Mode 1: PUSH_SINGLE (generate ERP draft & push via OpenAPI or Excel)
    # ------------------------------------------------------------------
    if req.mode == "PUSH_SINGLE":
        if not req.spu_codes:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "PUSH_SINGLE 模式须指定至少1个 spu_code")

        spus, sku_map = await _load_spus_with_skus(session, req.spu_codes)
        inactive = [s.spu_code for s in spus if s.master_status != "VALIDATED_ACTIVE"]
        if inactive:
            raise BizError(
                ErrorCode.SPU_MASTER_NOT_ACTIVE,
                f"以下商品主数据尚未校验生效(VALIDATED_ACTIVE)，禁止同步至ERP: {', '.join(inactive)}",
                data={"inactive_spu_codes": inactive},
            )

        rows = _build_export_rows(spus, sku_map, include_cost=include_cost)
        if not rows:
            raise BizError(ErrorCode.MISSING_SPEC_OR_SIZE_CHART, "选中商品缺少有效SKU明细，无法生成ERP录入单")

        draft_preview = [r.to_payload_dict(include_cost=include_cost) for r in rows]
        if not req.manual_confirm:
            return ErpSyncAndCheckResponse(
                mode="PUSH_SINGLE",
                adapter_mode=effective_adapter.mode,
                preview_only=True,
                erp_draft_preview=draft_preview,
            )

        push_res = await effective_adapter.push_spus(rows, include_cost=include_cost)
        synced_codes: list[str] = []
        unpaused_codes: list[str] = []

        if push_res.synced:
            for spu in spus:
                spu.erp_spu_code = push_res.erp_spu_codes.get(spu.spu_code, f"ERP-{spu.spu_code}")
                spu.erp_sync_status = "SYNCED"
                if spu.promotion_paused:
                    spu.promotion_paused = False
                    unpaused_codes.append(spu.spu_code)
                spu.updated_by = actor_id
                synced_codes.append(spu.spu_code)
            action_code = "ERP_PUSH_SYNCED"
        else:
            for spu in spus:
                if spu.erp_sync_status != "DIFF_ABNORMAL":
                    spu.erp_sync_status = "PENDING_CONFIRM"
                spu.updated_by = actor_id
            action_code = (
                "ERP_PUSH_FALLBACK_EXCEL" if push_res.degraded_to_excel else "ERP_PUSH_EXCEL_EXPORTED"
            )

        await session.flush()
        audit_row = await write_audit_log(
            session,
            module_code="M02_ERP_SYNC",
            action_code=action_code,
            entity_type="prod_spu_master",
            entity_id=",".join(s.spu_code for s in spus[:5])[:64],
            before_snapshot={},
            after_snapshot={
                "mode_used": push_res.mode_used,
                "synced_spu_codes": synced_codes,
                "unpaused_spu_codes": unpaused_codes,
                "degraded_to_excel": push_res.degraded_to_excel,
                "export_package_name": push_res.export_package_name,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            operator_name_role="JOB-004(SYSTEM)" if user_ctx is None else None,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        await invalidate_cs_spu_card_cache([s.spu_code for s in spus])

        return ErpSyncAndCheckResponse(
            mode="PUSH_SINGLE",
            adapter_mode=push_res.mode_used,
            preview_only=False,
            synced_count=len(synced_codes),
            synced_spu_codes=synced_codes,
            unpaused_spu_codes=unpaused_codes,
            degraded_to_excel=push_res.degraded_to_excel,
            fallback_error_code=push_res.fallback_error_code,
            fallback_reason=push_res.fallback_reason,
            erp_export_file_url=push_res.export_file_url,
            erp_export_package_name=push_res.export_package_name,
            erp_draft_preview=draft_preview,
            audit_log_id=audit_row.id,
        )

    # ------------------------------------------------------------------
    # Mode 2: CONFIRM_MANUAL_RECEIPT (write back erp_spu_code after Excel)
    # ------------------------------------------------------------------
    if req.mode == "CONFIRM_MANUAL_RECEIPT":
        if not req.manual_erp_receipts:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                "CONFIRM_MANUAL_RECEIPT 模式须传入 manual_erp_receipts ({spu_code: erp_spu_code})",
            )
        norm_receipts: dict[str, str] = {}
        for k, v in req.manual_erp_receipts.items():
            ck = k.strip().upper()
            cv = v.strip()
            if not ck or not cv:
                raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "手工回填的货号与ERP编码均不可为空")
            norm_receipts[ck] = cv[:64]

        spus, _ = await _load_spus_with_skus(session, list(norm_receipts.keys()))
        inactive = [s.spu_code for s in spus if s.master_status != "VALIDATED_ACTIVE"]
        if inactive:
            raise BizError(
                ErrorCode.SPU_MASTER_NOT_ACTIVE,
                f"以下商品主数据尚未校验生效(VALIDATED_ACTIVE)，禁止确认ERP回执: {', '.join(inactive)}",
            )

        synced_codes = []
        unpaused_codes = []
        for spu in spus:
            spu.erp_spu_code = norm_receipts[spu.spu_code]
            spu.erp_sync_status = "SYNCED"
            if spu.promotion_paused:
                spu.promotion_paused = False
                unpaused_codes.append(spu.spu_code)
            spu.updated_by = actor_id
            synced_codes.append(spu.spu_code)

        await session.flush()
        audit_row = await write_audit_log(
            session,
            module_code="M02_ERP_SYNC",
            action_code="ERP_MANUAL_RECEIPT_CONFIRMED",
            entity_type="prod_spu_master",
            entity_id=",".join(synced_codes[:5])[:64],
            before_snapshot={},
            after_snapshot={
                "receipts": norm_receipts,
                "unpaused_spu_codes": unpaused_codes,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        await invalidate_cs_spu_card_cache(synced_codes)

        return ErpSyncAndCheckResponse(
            mode="CONFIRM_MANUAL_RECEIPT",
            adapter_mode=effective_adapter.mode,
            synced_count=len(synced_codes),
            synced_spu_codes=synced_codes,
            unpaused_spu_codes=unpaused_codes,
            audit_log_id=audit_row.id,
        )

    # ------------------------------------------------------------------
    # Mode 3: BATCH_PATROL (TC-012 / RULE-013 / JOB-004 daily ERP check)
    # ------------------------------------------------------------------
    if req.spu_codes:
        target_spus, sku_map = await _load_spus_with_skus(session, req.spu_codes)
    else:
        published_spu_ids = (
            await session.execute(
                select(OpsChannelListing.spu_id)
                .where(
                    OpsChannelListing.listing_status == "PUBLISHED",
                    OpsChannelListing.is_deleted.is_(False),
                )
                .distinct()
            )
        ).scalars().all()
        if not published_spu_ids:
            return ErpSyncAndCheckResponse(
                mode="BATCH_PATROL",
                adapter_mode=effective_adapter.mode,
                synced_count=0,
            )
        spus_found = (
            await session.execute(
                select(ProdSpuMaster)
                .where(
                    ProdSpuMaster.id.in_(published_spu_ids),
                    ProdSpuMaster.is_deleted.is_(False),
                )
                .order_by(ProdSpuMaster.id.asc())
            )
        ).scalars().all()
        target_spus = list(spus_found)
        skus_found = (
            await session.execute(
                select(ProdSkuMaster)
                .where(
                    ProdSkuMaster.spu_id.in_([s.id for s in target_spus]),
                    ProdSkuMaster.is_deleted.is_(False),
                )
                .order_by(ProdSkuMaster.id.asc())
            )
        ).scalars().all()
        sku_map = {s.id: [] for s in target_spus}
        for sku in skus_found:
            sku_map[sku.spu_id].append(sku)

    snapshot_map: dict[str, ErpSnapshotRecord] | None = None
    if req.erp_snapshots is not None:
        snapshot_map = {
            snap.spu_code.strip().upper(): ErpSnapshotRecord(
                spu_code=snap.spu_code.strip().upper(),
                erp_spu_code=snap.erp_spu_code.strip() if snap.erp_spu_code else None,
                spu_name=snap.spu_name.strip(),
                sku_prices={
                    k.strip().upper(): quantize_money(v) for k, v in snap.sku_prices.items()
                },
            )
            for snap in req.erp_snapshots
        }
    elif effective_adapter.mode in ("OPEN_API", "DUAL_CHANNEL"):
        snapshot_map = await effective_adapter.open_api_driver.fetch_erp_snapshots(
            [s.spu_code for s in target_spus]
        )

    synced_codes = []
    unpaused_codes = []
    abnormal_items: list[ErpAbnormalSpuItem] = []

    for spu in target_spus:
        reasons: list[str] = []
        skus = sku_map.get(spu.id, [])

        if snapshot_map is not None:
            snap_rec = snapshot_map.get(spu.spu_code)
            if snap_rec is None or not snap_rec.erp_spu_code:
                reasons.append("已上架新款在ERP中尚未录入")
            else:
                if snap_rec.spu_name and snap_rec.spu_name != spu.spu_name.strip():
                    reasons.append(
                        f"ERP品名({snap_rec.spu_name})与主数据品名({spu.spu_name})不一致"
                    )
                for sku in skus:
                    erp_price = snap_rec.sku_prices.get(sku.sku_code)
                    local_price = quantize_money(sku.daily_sell_price)
                    if erp_price is None:
                        reasons.append(f"ERP缺少SKU编码 {sku.sku_code}")
                    elif erp_price != local_price:
                        reasons.append(
                            f"SKU {sku.sku_code} ERP售价({erp_price})与主数据售价({local_price})不一致"
                        )
                if not reasons:
                    spu.erp_spu_code = snap_rec.erp_spu_code
                    spu.erp_sync_status = "SYNCED"
        else:
            if spu.erp_sync_status != "SYNCED" or not spu.erp_spu_code:
                reasons.append(
                    f"已上架新款尚未完成ERP一致录入(erp_sync_status={spu.erp_sync_status})"
                )

        if reasons:
            diff_reason = "；".join(reasons)
            spu.erp_sync_status = "DIFF_ABNORMAL"
            spu.promotion_paused = True
            spu.updated_by = actor_id
            assignee_id = actor_id if actor_id > 0 else int(spu.updated_by or spu.created_by or 0)
            alert_res = await AlertEngine.trigger_alert(
                session,
                rule_code="CHK-055",
                target_entity_type="SPU",
                target_entity_key=spu.spu_code,
                error_summary=f"{spu.spu_code} ERP录入进度异常已自动暂停推广：{diff_reason}",
                assignee_user_id=assignee_id,
                ai_evidence_snapshot={"spu_code": spu.spu_code, "diff_reasons": reasons},
                actor_user_id=actor_id,
            )
            abnormal_items.append(
                ErpAbnormalSpuItem(
                    spu_code=spu.spu_code,
                    diff_reason=diff_reason,
                    promotion_paused=True,
                    ticket_no=alert_res.ticket_no,
                )
            )
        else:
            synced_codes.append(spu.spu_code)
            if spu.promotion_paused:
                spu.promotion_paused = False
                spu.updated_by = actor_id
                unpaused_codes.append(spu.spu_code)

    await session.flush()
    audit_row = await write_audit_log(
        session,
        module_code="M02_ERP_SYNC",
        action_code="ERP_BATCH_PATROL_EXECUTED",
        entity_type="prod_spu_master",
        entity_id="BATCH_PATROL",
        before_snapshot={},
        after_snapshot={
            "checked_count": len(target_spus),
            "synced_count": len(synced_codes),
            "abnormal_count": len(abnormal_items),
            "abnormal_spu_codes": [a.spu_code for a in abnormal_items],
            "unpaused_spu_codes": unpaused_codes,
        },
        user_ctx=user_ctx,
        operator_id=actor_id,
        operator_name_role="JOB-004(SYSTEM)" if user_ctx is None else None,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()
    await invalidate_cs_spu_card_cache(
        [a.spu_code for a in abnormal_items] + unpaused_codes
    )

    return ErpSyncAndCheckResponse(
        mode="BATCH_PATROL",
        adapter_mode=effective_adapter.mode,
        synced_count=len(synced_codes),
        synced_spu_codes=synced_codes,
        unpaused_spu_codes=unpaused_codes,
        diff_abnormal_spus=abnormal_items,
        audit_log_id=audit_row.id,
    )


async def download_erp_package(
    session: AsyncSession,
    user_ctx: UserContext,
    package_name: str,
    *,
    client_ip: str = "",
    excel_driver: ExcelErpDriver | None = None,
) -> tuple[str, bytes]:
    """Stream `.xlsx` ERP package from MinIO enforcing RULE-036 cost-package access control."""
    valid_name = validate_erp_package_name(package_name)
    if is_cost_package_name(valid_name) and not can_view_cost(user_ctx):
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="erp_export_package",
            entity_id=valid_name,
            user_ctx=user_ctx,
            detail={
                "reason": "rule_036_cost_excel_download_denied",
                "user_roles": list(user_ctx.roles),
            },
            client_ip=client_ip,
        )
        raise BizError(
            ErrorCode.RBAC_FORBIDDEN,
            "当前岗位角色无权下载包含采购成本字段的 ERP 导出包",
        )

    driver = excel_driver if excel_driver is not None else ExcelErpDriver()
    data: Any = await driver.download_export_package(valid_name)
    return valid_name, bytes(data)
