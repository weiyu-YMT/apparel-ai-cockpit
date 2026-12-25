"""Multi-channel listing, inventory snap, review/competitor insight, reports, order aging, daily metrics."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditVersionMixin, Base, version_check_constraint


class OpsChannelListing(AuditVersionMixin, Base):
    """表 11: ops_channel_listing (四渠道上架草稿、12项属性核对与前置视觉质检记录表)."""

    __tablename__ = "ops_channel_listing"
    __table_args__ = (
        CheckConstraint(
            "channel_code IN ('DOUYIN','TMALL','WECHAT_VIDEO','XIAOHONGSHU')",
            name="channel_code",
        ),
        CheckConstraint(
            "attr_check_status IN ('PENDING','PASS','INTERCEPTED')",
            name="attr_check_status",
        ),
        CheckConstraint(
            "visual_precheck_status IN ('PENDING','PASS','INTERCEPTED')",
            name="visual_precheck_status",
        ),
        CheckConstraint(
            "listing_status IN ('DRAFT','AI_CHECKING','INTERCEPTED','READY_TO_PUBLISH',"
            "'PUBLISHED','OFFLINE_RECTIFYING')",
            name="listing_status",
        ),
        version_check_constraint(),
        UniqueConstraint("spu_id", "channel_code", "shop_code", name="uk_listing_spu_channel"),
        Index(
            "idx_listing_chan_status",
            "channel_code",
            "listing_status",
            "attr_check_status",
            "visual_precheck_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    spu_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "prod_spu_master.id",
            name="fk_ops_channel_listing_spu_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    spu_code: Mapped[str] = mapped_column(String(32), nullable=False)
    asset_package_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "vis_asset_package.id",
            name="fk_ops_channel_listing_asset_package_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    channel_code: Mapped[str] = mapped_column(String(20), nullable=False)
    shop_code: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="MAIN_FLAGSHIP",
        server_default=text("'MAIN_FLAGSHIP'"),
    )
    channel_title: Mapped[str] = mapped_column(String(256), nullable=False)
    pit_mapping_payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    attr_12_check_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    attr_check_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="PENDING", server_default=text("'PENDING'")
    )
    visual_4_precheck_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    visual_precheck_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="PENDING", server_default=text("'PENDING'")
    )
    platform_item_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    platform_item_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    online_patrol_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    listing_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="DRAFT", server_default=text("'DRAFT'")
    )


class OpsChannelInventorySnap(AuditVersionMixin, Base):
    """表 12: ops_channel_inventory_snap (多渠道可售库存计算与店铺健康预警快照表)."""

    __tablename__ = "ops_channel_inventory_snap"
    __table_args__ = (
        CheckConstraint("po_unarrived_qty >= 0", name="po_unarrived_qty"),
        CheckConstraint("new_inbound_total_qty >= 0", name="new_inbound_total_qty"),
        CheckConstraint("shipped_order_qty >= 0", name="shipped_order_qty"),
        CheckConstraint("unshipped_valid_order_qty >= 0", name="unshipped_valid_order_qty"),
        CheckConstraint("return_in_transit_qty >= 0", name="return_in_transit_qty"),
        CheckConstraint("return_in_warehouse_qty >= 0", name="return_in_warehouse_qty"),
        CheckConstraint("defect_frozen_qty >= 0", name="defect_frozen_qty"),
        CheckConstraint(
            "refund_rate_7d IS NULL OR refund_rate_7d BETWEEN 0 AND 100",
            name="refund_rate_7d",
        ),
        CheckConstraint(
            "return_rate_7d IS NULL OR return_rate_7d BETWEEN 0 AND 100",
            name="return_rate_7d",
        ),
        CheckConstraint(
            "abnormal_stock_report_status IN ('NORMAL','NEED_REPORT','REPORTED','UNREPORTED_ALERT')",
            name="abnormal_stock_report_status",
        ),
        version_check_constraint(),
        Index(
            "idx_inv_snap_alert",
            "abnormal_stock_report_status",
            "raw_sellable_pool_qty",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    sku_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "prod_sku_master.id",
            name="fk_ops_channel_inventory_snap_sku_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=False,
        unique=True,
    )
    sku_code: Mapped[str] = mapped_column(String(48), nullable=False, unique=True)
    spu_code: Mapped[str] = mapped_column(String(32), nullable=False)
    po_unarrived_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    new_inbound_total_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    shipped_order_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    unshipped_valid_order_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    return_in_transit_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    return_in_warehouse_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    defect_frozen_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    applied_formula_desc: Mapped[str] = mapped_column(
        String(256), nullable=False, default="", server_default=text("''")
    )
    raw_sellable_pool_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    channel_sellable_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    overdue_order_buckets_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    uv_7d_change_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    cvr_7d_change_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    refund_rate_7d: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    return_rate_7d: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    promo_recalc_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    abnormal_stock_report_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="NORMAL", server_default=text("'NORMAL'")
    )
    last_calc_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class OpsReviewCompetitorInsight(AuditVersionMixin, Base):
    """表 13: ops_review_competitor_insight (爆款评价买家秀聚类与五大竞品对标洞察表)."""

    __tablename__ = "ops_review_competitor_insight"
    __table_args__ = (
        CheckConstraint(
            "insight_type IN ('SELF_REVIEW_LOOK','COMPETITOR_EVAL_BENCH','COMPETITOR_PERIOD_REPORT')",
            name="insight_type",
        ),
        CheckConstraint("publish_status IN ('DRAFT','PUBLISHED')", name="publish_status"),
        version_check_constraint(),
        UniqueConstraint(
            "insight_type",
            "period_code",
            "target_key",
            name="uk_insight_type_period_spu",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    insight_type: Mapped[str] = mapped_column(String(32), nullable=False)
    period_code: Mapped[str] = mapped_column(String(20), nullable=False)
    target_key: Mapped[str] = mapped_column(String(64), nullable=False)
    channels_covered_json: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    selling_points_and_looks_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    benchmark_diff_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    ai_action_advice: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    publish_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="DRAFT", server_default=text("'DRAFT'")
    )


class OpsReportAndKnowledge(AuditVersionMixin, Base):
    """表 14: ops_report_and_knowledge (销售与投放经营汇总、工作进度汇报及组内知识中台表)."""

    __tablename__ = "ops_report_and_knowledge"
    __table_args__ = (
        CheckConstraint(
            "record_category IN ('SALES_SUMMARY','AD_ROI_REPORT','WORK_PROGRESS',"
            "'KNOWLEDGE_SOP','WEEKLY_NEW_SELLING_PT','AI_PROMPT_TEMPLATE')",
            name="record_category",
        ),
        CheckConstraint(
            "period_type IN ('DAILY','WEEKLY','MONTHLY','EVERGREEN')",
            name="period_type",
        ),
        CheckConstraint("reuse_count >= 0", name="reuse_count"),
        CheckConstraint(
            "status IN ('DRAFT','SUBMITTED','ABNORMAL_UNEXPLAINED','PUBLISHED')",
            name="status",
        ),
        version_check_constraint(),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    record_code: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    record_category: Mapped[str] = mapped_column(String(28), nullable=False)
    period_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="WEEKLY", server_default=text("'WEEKLY'")
    )
    period_code: Mapped[str] = mapped_column(
        String(20), nullable=False, default="", server_default=text("''")
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    structured_metrics_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    content_markdown: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    tags_json: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    owner_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reuse_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="DRAFT", server_default=text("'DRAFT'")
    )


class OpsPendingOrderAging(AuditVersionMixin, Base):
    """表 21: ops_pending_order_aging (各渠道待发货订单四档超时监控表)."""

    __tablename__ = "ops_pending_order_aging"
    __table_args__ = (
        CheckConstraint(
            "channel_code IN ('DOUYIN','TMALL','WECHAT_VIDEO','XIAOHONGSHU')",
            name="channel_code",
        ),
        CheckConstraint("order_qty >= 1", name="order_qty"),
        CheckConstraint("sla_bucket IN ('24H','48H','3D','7D')", name="sla_bucket"),
        CheckConstraint(
            "urge_status IN ('NORMAL','NEAR_OVERDUE','URGED_SHIPPED','REPORTED_DELAY','OVERDUE')",
            name="urge_status",
        ),
        version_check_constraint(),
        UniqueConstraint("channel_code", "platform_order_no", name="uk_pending_ord_chan_no"),
        Index(
            "idx_pending_order_bucket_ship",
            "sla_bucket",
            "urge_status",
            "promise_latest_ship_at",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    channel_code: Mapped[str] = mapped_column(String(20), nullable=False)
    platform_order_no: Mapped[str] = mapped_column(String(64), nullable=False)
    sku_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "prod_sku_master.id",
            name="fk_ops_pending_order_aging_sku_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    sku_code: Mapped[str] = mapped_column(String(48), nullable=False)
    order_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    paid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    promise_latest_ship_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    sla_bucket: Mapped[str] = mapped_column(
        String(12), nullable=False, default="48H", server_default=text("'48H'")
    )
    urge_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="NORMAL", server_default=text("'NORMAL'")
    )
    tracking_no_feedback: Mapped[str] = mapped_column(
        String(256), nullable=False, default="", server_default=text("''")
    )


class OpsChannelMetricDaily(AuditVersionMixin, Base):
    """表 22: ops_channel_metric_daily (各渠道销售与四大投放平台明细底表)."""

    __tablename__ = "ops_channel_metric_daily"
    __table_args__ = (
        CheckConstraint(
            "metric_domain IN ('SALES_CHANNEL','AD_PLATFORM')",
            name="metric_domain",
        ),
        CheckConstraint("target_sales_amt >= 0", name="target_sales_amt"),
        CheckConstraint("gross_gmv_amt >= 0", name="gross_gmv_amt"),
        CheckConstraint("refund_amt >= 0", name="refund_amt"),
        CheckConstraint("ad_cost_amt >= 0", name="ad_cost_amt"),
        CheckConstraint("impressions_cnt >= 0", name="impressions_cnt"),
        CheckConstraint("clicks_cnt >= 0", name="clicks_cnt"),
        CheckConstraint("paid_orders_cnt >= 0", name="paid_orders_cnt"),
        version_check_constraint(),
        UniqueConstraint(
            "stat_date",
            "metric_domain",
            "channel_or_platform",
            name="uk_metric_date_domain_chan",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    metric_domain: Mapped[str] = mapped_column(String(20), nullable=False)
    channel_or_platform: Mapped[str] = mapped_column(String(32), nullable=False)
    target_sales_amt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    gross_gmv_amt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    refund_amt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    ad_cost_amt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    impressions_cnt: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    clicks_cnt: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    paid_orders_cnt: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    target_roi_snapshot: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    uploaded_by: Mapped[int] = mapped_column(BigInteger, nullable=False)
