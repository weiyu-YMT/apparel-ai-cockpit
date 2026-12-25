"""Pure-Decimal calculation engine for DEV-022 sales completion (API-005) & ad ROI funnel (API-007).

Zero floating-point arithmetic anywhere: pure `Decimal` (`ROUND_HALF_UP` to `0.01`) with strict
zero-division protection (`target==0`, `cost==0`, `impressions==0`, `clicks==0`).
Implements Spec 01 RULE-006, RULE-008 & §7.4 worked examples #2 and #3.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

SalesChannelCode = Literal["DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU"]
AdPlatformCode = Literal["QIANCHUAN_CARD", "ZHITONGCHE", "YINLI_MOFANG", "WECHAT_HEAT"]
SalesStatusTag = Literal["EXCEEDED", "NORMAL", "WARNING", "CRITICAL", "NO_TARGET"]
FunnelIssueTag = Literal[
    "HEALTHY",
    "ZERO_CONVERSION",
    "LOW_CTR_CREATIVE",
    "LOW_CVR_LANDING",
    "BELOW_ROI_TARGET",
    "NO_SPEND",
]

SALES_CHANNELS_ORDERED: tuple[SalesChannelCode, ...] = (
    "DOUYIN",
    "TMALL",
    "WECHAT_VIDEO",
    "XIAOHONGSHU",
)
SALES_CHANNEL_LABELS: dict[str, str] = {
    "DOUYIN": "抖音旗舰店",
    "TMALL": "天猫旗舰店",
    "WECHAT_VIDEO": "视频号小店",
    "XIAOHONGSHU": "小红书店铺",
}

AD_PLATFORMS_ORDERED: tuple[AdPlatformCode, ...] = (
    "QIANCHUAN_CARD",
    "ZHITONGCHE",
    "YINLI_MOFANG",
    "WECHAT_HEAT",
)
AD_PLATFORM_LABELS: dict[str, str] = {
    "QIANCHUAN_CARD": "千川商品卡",
    "ZHITONGCHE": "直通车",
    "YINLI_MOFANG": "引力魔方",
    "WECHAT_HEAT": "视频号加热",
}
DEFAULT_ROI_TARGETS: dict[str, Decimal] = {
    "QIANCHUAN_CARD": Decimal("35.00"),
    "ZHITONGCHE": Decimal("15.00"),
    "YINLI_MOFANG": Decimal("15.00"),
    "WECHAT_HEAT": Decimal("15.00"),
}

_TWO_DP = Decimal("0.01")
_ZERO = Decimal("0.00")
_HUNDRED = Decimal("100")


def q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO_DP, rounding=ROUND_HALF_UP)


@dataclass(frozen=True, slots=True)
class SalesChannelOutcome:
    """Exact pure-Decimal sales completion & gap result for one channel (RULE-006)."""

    channel_code: SalesChannelCode
    channel_label: str
    target_amt: Decimal
    gross_gmv_amt: Decimal
    refund_amt: Decimal
    net_sales_amt: Decimal
    completion_rate: Decimal | None
    gap_amount: Decimal
    excess_amount: Decimal
    status_tag: SalesStatusTag


def calc_sales_channel_metric(
    *,
    channel_code: SalesChannelCode,
    target_amt: Decimal,
    gross_gmv_amt: Decimal,
    refund_amt: Decimal,
) -> SalesChannelOutcome:
    """Compute net sales, completion rate (None if target==0), gap & status badge (Spec 01 §7.4 #2)."""
    target = q2(Decimal(str(target_amt)))
    gmv = q2(Decimal(str(gross_gmv_amt)))
    refund = q2(Decimal(str(refund_amt)))
    net = q2(gmv - refund)

    if target <= _ZERO:
        return SalesChannelOutcome(
            channel_code=channel_code,
            channel_label=SALES_CHANNEL_LABELS.get(channel_code, channel_code),
            target_amt=_ZERO,
            gross_gmv_amt=gmv,
            refund_amt=refund,
            net_sales_amt=net,
            completion_rate=None,
            gap_amount=_ZERO,
            excess_amount=_ZERO,
            status_tag="NO_TARGET",
        )

    rate = q2((net / target) * _HUNDRED)
    gap = q2(max(target - net, _ZERO))
    excess = q2(max(net - target, _ZERO))

    if rate >= _HUNDRED:
        tag: SalesStatusTag = "EXCEEDED"
    elif rate >= Decimal("80.00"):
        tag = "NORMAL"
    elif rate >= Decimal("60.00"):
        tag = "WARNING"
    else:
        tag = "CRITICAL"

    return SalesChannelOutcome(
        channel_code=channel_code,
        channel_label=SALES_CHANNEL_LABELS.get(channel_code, channel_code),
        target_amt=target,
        gross_gmv_amt=gmv,
        refund_amt=refund,
        net_sales_amt=net,
        completion_rate=rate,
        gap_amount=gap,
        excess_amount=excess,
        status_tag=tag,
    )


@dataclass(frozen=True, slots=True)
class AdPlatformRawInput:
    """Aggregated raw spend/funnel totals for one ad platform."""

    platform_code: AdPlatformCode
    cost: Decimal
    gmv: Decimal
    impressions: int
    clicks: int
    paid_orders: int


@dataclass(frozen=True, slots=True)
class AdPlatformOutcome:
    """Exact pure-Decimal ROI & CTR/CVR funnel diagnosis for one ad platform (RULE-008)."""

    platform_code: AdPlatformCode
    platform_label: str
    cost: Decimal
    gmv: Decimal
    impressions: int
    clicks: int
    paid_orders: int
    actual_roi: Decimal | None
    target_roi: Decimal
    roi_diff: Decimal | None
    is_below_target: bool
    is_zero_conversion: bool
    ctr: Decimal | None
    cvr: Decimal | None
    funnel_issue_tag: FunnelIssueTag


def calc_ad_platform_metrics(
    raw_items: Mapping[AdPlatformCode, AdPlatformRawInput],
    roi_targets: Mapping[str, Decimal],
) -> list[AdPlatformOutcome]:
    """Compute ROI/CTR/CVR across all 4 ad platforms with zero-div guards & funnel diagnosis."""
    # Pass 1: compute raw CTR/CVR across platforms with traffic to get channel-average baseline
    ctrs: list[Decimal] = []
    cvrs: list[Decimal] = []
    precalc: dict[AdPlatformCode, tuple[Decimal | None, Decimal | None, Decimal | None]] = {}

    for plat in AD_PLATFORMS_ORDERED:
        item = raw_items.get(plat)
        if item is None:
            precalc[plat] = (None, None, None)
            continue
        cost = q2(item.cost)
        gmv = q2(item.gmv)
        roi: Decimal | None = None if cost <= _ZERO else q2(gmv / cost)
        ctr: Decimal | None = (
            None
            if item.impressions <= 0
            else q2((Decimal(item.clicks) / Decimal(item.impressions)) * _HUNDRED)
        )
        cvr: Decimal | None = (
            None
            if item.clicks <= 0
            else q2((Decimal(item.paid_orders) / Decimal(item.clicks)) * _HUNDRED)
        )
        precalc[plat] = (roi, ctr, cvr)
        if ctr is not None:
            ctrs.append(ctr)
        if cvr is not None:
            cvrs.append(cvr)

    avg_ctr = q2(sum(ctrs, _ZERO) / Decimal(len(ctrs))) if ctrs else Decimal("2.50")
    avg_cvr = q2(sum(cvrs, _ZERO) / Decimal(len(cvrs))) if cvrs else Decimal("1.50")

    outcomes: list[AdPlatformOutcome] = []
    for plat in AD_PLATFORMS_ORDERED:
        item = raw_items.get(plat)
        target = q2(Decimal(str(roi_targets.get(plat, DEFAULT_ROI_TARGETS[plat]))))
        if item is None:
            outcomes.append(
                AdPlatformOutcome(
                    platform_code=plat,
                    platform_label=AD_PLATFORM_LABELS[plat],
                    cost=_ZERO,
                    gmv=_ZERO,
                    impressions=0,
                    clicks=0,
                    paid_orders=0,
                    actual_roi=None,
                    target_roi=target,
                    roi_diff=None,
                    is_below_target=False,
                    is_zero_conversion=False,
                    ctr=None,
                    cvr=None,
                    funnel_issue_tag="NO_SPEND",
                )
            )
            continue

        cost = q2(item.cost)
        gmv = q2(item.gmv)
        roi, ctr, cvr = precalc[plat]
        roi_diff = q2(roi - target) if roi is not None else None
        is_zero_conv = cost > _ZERO and gmv <= _ZERO
        is_below = cost > _ZERO and roi is not None and roi < target

        if cost <= _ZERO:
            issue: FunnelIssueTag = "NO_SPEND"
        elif is_zero_conv:
            issue = "ZERO_CONVERSION"
        elif is_below:
            if ctr is not None and ctr < avg_ctr:
                issue = "LOW_CTR_CREATIVE"
            elif cvr is not None and cvr < avg_cvr:
                issue = "LOW_CVR_LANDING"
            else:
                issue = "BELOW_ROI_TARGET"
        else:
            issue = "HEALTHY"

        outcomes.append(
            AdPlatformOutcome(
                platform_code=plat,
                platform_label=AD_PLATFORM_LABELS[plat],
                cost=cost,
                gmv=gmv,
                impressions=item.impressions,
                clicks=item.clicks,
                paid_orders=item.paid_orders,
                actual_roi=roi,
                target_roi=target,
                roi_diff=roi_diff,
                is_below_target=is_below,
                is_zero_conversion=is_zero_conv,
                ctr=ctr,
                cvr=cvr,
                funnel_issue_tag=issue,
            )
        )
    return outcomes
