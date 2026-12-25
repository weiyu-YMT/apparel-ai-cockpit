"""Homepage banner registration & dead-link/SPU-match patrol service (DEV-026 / REQ-026 / JOB-003).

Enforces:
- REQ-026 / RULE-023 / CHK-017: Probes `is_online=TRUE` banners across 4 channels for HTTP 4xx/5xx
  dead links, landing-page out-of-stock/SPU mismatch, and paused/archived target SPUs.
- Anti-bot / CAPTCHA / Timeout Safety (NEVER solves/bypasses anti-bot challenges): HTTP 403/429,
  CAPTCHA markers, or timeouts degrade cleanly to `《视觉装修岗每日巡店打卡单》` without crashing.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import cast

import httpx
from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.security import UserContext
from app.models.product import ProdSpuMaster
from app.models.visual import VisShopBannerPatrol
from app.rules.alert_engine import AlertEngine
from app.schemas.common import PaginatedData, to_shanghai_iso
from app.schemas.risk_compliance import (
    BannerManualCheckItem,
    BannerPatrolItem,
    BannerPatrolResult,
    BannerRegisterRequest,
    PatrolHitDetail,
    RiskChannelCode,
)

_ANTIBOT_STATUS_CODES: frozenset[int] = frozenset({403, 429})
_ANTIBOT_MARKERS: tuple[str, ...] = (
    "captcha",
    "验证码",
    "人机验证",
    "安全验证",
    "滑块验证",
    "access denied",
)
_OFFLINE_PAGE_MARKERS: tuple[str, ...] = (
    "商品已下架",
    "宝贝不存在",
    "页面不存在",
    "活动已结束",
    "已售罄下架",
)


@dataclass(frozen=True, slots=True)
class BannerHttpProbeResult:
    """Result of safe timeout-guarded HTTP probe on one homepage banner jump URL."""

    http_status: int | None
    body_snippet: str = ""
    anti_bot_or_timeout: bool = False
    reason: str = ""


BannerProbeCallable = Callable[[str], Awaitable[BannerHttpProbeResult]]


def _to_shanghai(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(SHANGHAI_TZ)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


async def default_banner_http_probe(url: str) -> BannerHttpProbeResult:
    """Safe, read-only HTTP probe with 5s timeout; degrades cleanly on anti-bot/CAPTCHA/timeout."""
    try:
        async with httpx.AsyncClient(
            timeout=5.0,
            follow_redirects=True,
            headers={"User-Agent": "ApparelCockpitBannerPatrol/1.0"},
        ) as client:
            resp = await client.get(url)
            body_text = (resp.text or "")[:4000]
            lower_body = body_text.lower()
            if resp.status_code in _ANTIBOT_STATUS_CODES or any(
                m in lower_body or m in body_text for m in _ANTIBOT_MARKERS
            ):
                return BannerHttpProbeResult(
                    http_status=resp.status_code,
                    body_snippet=body_text[:200],
                    anti_bot_or_timeout=True,
                    reason=f"命中平台反爬或人机验证(HTTP {resp.status_code})，已转人工巡店打卡单",
                )
            return BannerHttpProbeResult(
                http_status=resp.status_code,
                body_snippet=body_text,
                anti_bot_or_timeout=False,
            )
    except (httpx.TimeoutException, httpx.HTTPError) as exc:
        return BannerHttpProbeResult(
            http_status=None,
            anti_bot_or_timeout=True,
            reason=f"探测超时或网络不可达({type(exc).__name__})，已降级生成人工巡店打卡单",
        )


def _banner_to_dto(
    b: VisShopBannerPatrol,
    spu_code: str | None,
    *,
    degraded: bool = False,
) -> BannerPatrolItem:
    return BannerPatrolItem(
        id=b.id,
        channel_code=cast(RiskChannelCode, b.channel_code),
        shop_code=b.shop_code,
        slot_code=b.slot_code,
        banner_img_url=b.banner_img_url,
        target_jump_url=b.target_jump_url,
        expected_spu_id=b.expected_spu_id,
        expected_spu_code=spu_code,
        expected_topic_keyword=b.expected_topic_keyword,
        is_online=b.is_online,
        last_http_status=b.last_http_status,
        patrol_result=cast(BannerPatrolResult, b.patrol_result),
        last_patrol_at=to_shanghai_iso(b.last_patrol_at) if b.last_patrol_at else None,
        degraded_to_manual=degraded,
        version=b.version,
        updated_at=to_shanghai_iso(b.updated_at),
    )


async def list_shop_banners(
    session: AsyncSession,
    *,
    channel_code: str | None = None,
    patrol_result: str | None = None,
    is_online: bool | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedData[BannerPatrolItem]:
    """Paginated homepage banner slots for PAGE-010 Tab 4."""
    stmt = select(VisShopBannerPatrol).where(VisShopBannerPatrol.is_deleted.is_(False))
    if channel_code and channel_code.strip():
        stmt = stmt.where(VisShopBannerPatrol.channel_code == channel_code.strip().upper())
    if patrol_result and patrol_result.strip():
        pr = patrol_result.strip().upper()
        if pr not in ("OK", "DEAD_LINK", "TARGET_MISMATCH"):
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法海报巡检结果枚举: {patrol_result}")
        stmt = stmt.where(VisShopBannerPatrol.patrol_result == pr)
    if is_online is not None:
        stmt = stmt.where(VisShopBannerPatrol.is_online.is_(is_online))

    all_rows = (
        await session.execute(stmt.order_by(VisShopBannerPatrol.updated_at.desc(), VisShopBannerPatrol.id.desc()))
    ).scalars().all()
    total = len(all_rows)
    page_rows = all_rows[(page - 1) * page_size : page * page_size]

    spu_ids = [b.expected_spu_id for b in page_rows if b.expected_spu_id]
    spu_code_map: dict[int, str] = {}
    if spu_ids:
        pairs = (
            await session.execute(
                select(ProdSpuMaster.id, ProdSpuMaster.spu_code).where(ProdSpuMaster.id.in_(spu_ids))
            )
        ).all()
        spu_code_map = {int(sid): str(sc) for sid, sc in pairs}

    return PaginatedData[BannerPatrolItem](
        total=total,
        page=page,
        page_size=page_size,
        records=[
            _banner_to_dto(b, spu_code_map.get(b.expected_spu_id) if b.expected_spu_id else None)
            for b in page_rows
        ],
    )


async def upsert_shop_banner(
    session: AsyncSession,
    user_ctx: UserContext,
    req: BannerRegisterRequest,
    *,
    client_ip: str = "",
) -> BannerPatrolItem:
    """Register or update a shop homepage banner slot with optimistic locking & audit log."""
    expected_spu_id: int | None = None
    expected_spu_code: str | None = None
    if req.expected_spu_code and req.expected_spu_code.strip():
        norm_spu = req.expected_spu_code.strip().upper()
        spu = (
            await session.execute(
                select(ProdSpuMaster).where(
                    ProdSpuMaster.spu_code == norm_spu,
                    ProdSpuMaster.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if spu is None:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"目标商品 SPU 不存在: {norm_spu}",
                http_status=status.HTTP_404_NOT_FOUND,
            )
        expected_spu_id = spu.id
        expected_spu_code = spu.spu_code

    norm_shop = req.shop_code.strip().upper()
    norm_slot = req.slot_code.strip().upper()

    existing: VisShopBannerPatrol | None = None
    if req.banner_id is not None:
        existing = (
            await session.execute(
                select(VisShopBannerPatrol).where(
                    VisShopBannerPatrol.id == req.banner_id,
                    VisShopBannerPatrol.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"海报展位不存在: {req.banner_id}", http_status=404)
    else:
        existing = (
            await session.execute(
                select(VisShopBannerPatrol).where(
                    VisShopBannerPatrol.channel_code == req.channel_code,
                    VisShopBannerPatrol.shop_code == norm_shop,
                    VisShopBannerPatrol.slot_code == norm_slot,
                    VisShopBannerPatrol.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()

    if existing is None:
        banner = VisShopBannerPatrol(
            channel_code=req.channel_code,
            shop_code=norm_shop,
            slot_code=norm_slot,
            banner_img_url=req.banner_img_url.strip(),
            target_jump_url=req.target_jump_url.strip(),
            expected_spu_id=expected_spu_id,
            expected_topic_keyword=req.expected_topic_keyword.strip(),
            is_online=req.is_online,
            created_by=user_ctx.user_id,
            updated_by=user_ctx.user_id,
        )
        session.add(banner)
        await session.flush()
        before_snap: dict[str, object] = {}
        saved = banner
    else:
        expected_ver = req.version if req.version is not None else existing.version
        assert_version_match(
            existing,
            expected_ver,
            entity_type="vis_shop_banner_patrol",
            entity_id=f"{existing.channel_code}:{existing.slot_code}",
        )
        before_snap = serialize_audit_snapshot(existing)
        updated = await update_with_version(
            session,
            VisShopBannerPatrol,
            entity_id=existing.id,
            expected_version=expected_ver,
            values={
                "banner_img_url": req.banner_img_url.strip(),
                "target_jump_url": req.target_jump_url.strip(),
                "expected_spu_id": expected_spu_id,
                "expected_topic_keyword": req.expected_topic_keyword.strip(),
                "is_online": req.is_online,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated is not None
        saved = updated

    await write_audit_log(
        session,
        module_code="M03_BANNER_PATROL",
        action_code="SHOP_BANNER_UPSERTED",
        entity_type="vis_shop_banner_patrol",
        entity_id=f"{saved.channel_code}:{saved.shop_code}:{saved.slot_code}",
        before_snapshot=before_snap,
        after_snapshot=serialize_audit_snapshot(saved),
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()
    return _banner_to_dto(saved, expected_spu_code)


async def execute_banner_link_patrol(
    session: AsyncSession,
    *,
    channel_code: str | None = None,
    probe_live_urls: bool = False,
    dry_run: bool = False,
    actor_id: int = 0,
    job_id: str = "",
    now: datetime | None = None,
    probe_callable: BannerProbeCallable | None = None,
) -> tuple[
    int,
    list[PatrolHitDetail],
    list[BannerPatrolItem],
    bool,
    list[BannerManualCheckItem],
]:
    """Run BANNER_LINK dead-link & target-SPU patrol triggering CHK-017 + anti-bot fallback."""
    current = _to_shanghai(now)
    banner_stmt = select(VisShopBannerPatrol).where(
        VisShopBannerPatrol.is_deleted.is_(False),
        VisShopBannerPatrol.is_online.is_(True),
    )
    if channel_code:
        banner_stmt = banner_stmt.where(VisShopBannerPatrol.channel_code == channel_code)
    online_banners = (
        await session.execute(banner_stmt.order_by(VisShopBannerPatrol.id.asc()))
    ).scalars().all()

    spu_ids = [b.expected_spu_id for b in online_banners if b.expected_spu_id]
    spu_map: dict[int, ProdSpuMaster] = {}
    if spu_ids:
        spus = (
            await session.execute(
                select(ProdSpuMaster).where(
                    ProdSpuMaster.id.in_(spu_ids),
                    ProdSpuMaster.is_deleted.is_(False),
                )
            )
        ).scalars().all()
        spu_map = {s.id: s for s in spus}

    hits: list[PatrolHitDetail] = []
    dtos: list[BannerPatrolItem] = []
    manual_checklist: list[BannerManualCheckItem] = []
    any_degraded = False
    prober = probe_callable if probe_callable is not None else default_banner_http_probe
    do_probe = probe_live_urls or (probe_callable is not None)

    for banner in online_banners:
        b_spu = spu_map.get(banner.expected_spu_id) if banner.expected_spu_id else None
        spu_code_str = b_spu.spu_code if b_spu else None
        reasons: list[str] = []
        new_result: BannerPatrolResult = cast(BannerPatrolResult, banner.patrol_result)
        new_http = banner.last_http_status
        b_degraded = False

        if not banner.target_jump_url.startswith(("http://", "https://")):
            new_result = "DEAD_LINK"
            new_http = 400
            reasons.append(f"展位 {banner.slot_code} 跳转链接协议格式非法")
        elif do_probe:
            probe_res = await prober(banner.target_jump_url)
            if probe_res.anti_bot_or_timeout:
                b_degraded = True
                any_degraded = True
                if probe_res.http_status is not None:
                    new_http = probe_res.http_status
                manual_checklist.append(
                    BannerManualCheckItem(
                        banner_id=banner.id,
                        channel_code=cast(RiskChannelCode, banner.channel_code),
                        shop_code=banner.shop_code,
                        slot_code=banner.slot_code,
                        target_jump_url=banner.target_jump_url,
                        expected_spu_code=spu_code_str,
                        reason=probe_res.reason,
                    )
                )
            else:
                http_code = probe_res.http_status if probe_res.http_status is not None else 500
                new_http = http_code
                body_txt = probe_res.body_snippet or ""
                if http_code >= 400:
                    new_result = "DEAD_LINK"
                    reasons.append(f"展位 {banner.slot_code} 跳转链接返回异常状态码 HTTP {http_code}")
                elif any(mk in body_txt for mk in _OFFLINE_PAGE_MARKERS):
                    new_result = "DEAD_LINK"
                    reasons.append(f"展位 {banner.slot_code} 落地页提示商品已下架或页面不存在")
                elif body_txt and (
                    (spu_code_str and spu_code_str not in body_txt.upper())
                    or (
                        banner.expected_topic_keyword
                        and banner.expected_topic_keyword not in body_txt
                    )
                ):
                    new_result = "TARGET_MISMATCH"
                    reasons.append(
                        f"展位 {banner.slot_code} 落地页未命中预期目标"
                        f"({spu_code_str or banner.expected_topic_keyword})"
                    )
                else:
                    new_result = "OK"
        else:
            # Deterministic DB-status inspection (preserves DEV-016 tests without live network calls)
            if banner.patrol_result in ("DEAD_LINK", "TARGET_MISMATCH"):
                reasons.append(f"展位 {banner.slot_code} 跳转链接巡检异常({banner.patrol_result})")
            elif banner.last_http_status >= 400:
                new_result = "DEAD_LINK"
                reasons.append(
                    f"展位 {banner.slot_code} 跳转链接返回异常状态码 HTTP {banner.last_http_status}"
                )

        if b_spu is not None and (
            b_spu.promotion_paused or b_spu.master_status in ("ARCHIVED", "DRAFT")
        ):
            new_result = "DEAD_LINK"
            reasons.append(
                f"展位 {banner.slot_code} 目标款 {b_spu.spu_code} 当前已停推或未生效"
                f"({b_spu.master_status}/paused={b_spu.promotion_paused})"
            )

        if not dry_run and not b_degraded:
            banner.last_http_status = new_http
            banner.patrol_result = new_result
            banner.last_patrol_at = current
            banner.updated_by = actor_id

        if reasons:
            evidence = "；".join(reasons)
            ticket_id: int | None = None
            ticket_no: str | None = None
            if not dry_run:
                target_key = f"{spu_code_str or banner.slot_code}:{banner.channel_code}:BANNER_LINK"
                alert = await AlertEngine.trigger_alert(
                    session,
                    rule_code="CHK-017",
                    target_entity_type="COMPLIANCE_PATROL",
                    target_entity_key=target_key,
                    error_summary=f"[CHK-017] {spu_code_str or banner.slot_code}({banner.channel_code})：{evidence}",
                    assignee_user_id=int(banner.updated_by or banner.created_by) or actor_id,
                    ai_evidence_snapshot={
                        "job_id": job_id,
                        "scope": "BANNER_LINK",
                        "banner_id": banner.id,
                        "slot_code": banner.slot_code,
                        "channel_code": banner.channel_code,
                        "target_jump_url": banner.target_jump_url,
                        "http_status": new_http,
                        "patrol_result": new_result,
                        "evidence_snippet": evidence,
                    },
                    actor_user_id=actor_id,
                    now=current,
                )
                ticket_id = alert.id
                ticket_no = alert.ticket_no

            hits.append(
                PatrolHitDetail(
                    rule_code="CHK-017",
                    severity_level="MEDIUM",
                    scope="BANNER_LINK",
                    spu_code=spu_code_str or banner.slot_code,
                    channel_code=banner.channel_code,
                    evidence_snippet=evidence,
                    matched_terms=[banner.slot_code],
                    replacements={},
                    suggested_fix="通知视觉装修岗核实并修复首页海报跳转链接与落地商品页",
                    ticket_id=ticket_id,
                    ticket_no=ticket_no,
                )
            )

        dtos.append(_banner_to_dto(banner, spu_code_str, degraded=b_degraded))

    return len(online_banners), hits, dtos, any_degraded, manual_checklist
