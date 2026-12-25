"""SQLAlchemy 2.0 ORM registry exporting Base and all 22 PostgreSQL 16 domain models."""

from __future__ import annotations

from app.models.base import AuditVersionMixin, Base
from app.models.channel import (
    OpsChannelInventorySnap,
    OpsChannelListing,
    OpsChannelMetricDaily,
    OpsPendingOrderAging,
    OpsReportAndKnowledge,
    OpsReviewCompetitorInsight,
)
from app.models.customer_service import CsScriptAndQcReview
from app.models.governance import (
    CfgCheckRuleDict,
    GovAlertTicket,
    GovAuditLog,
    SysUser,
)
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

ALL_ORM_MODELS: tuple[type[Base], ...] = (
    SysUser,
    CfgCheckRuleDict,
    SupSupplierProfile,
    SupFulfillmentIncident,
    ProdSpuMaster,
    ProdSkuMaster,
    ProdLiveScheduleItem,
    ProdSampleGarment,
    ProdSampleLoanLog,
    VisAssetPackage,
    OpsChannelListing,
    OpsChannelInventorySnap,
    OpsReviewCompetitorInsight,
    OpsReportAndKnowledge,
    ProcPurchaseOrder,
    ProcPurchaseInboundDiff,
    CsScriptAndQcReview,
    GovAlertTicket,
    GovAuditLog,
    VisShopBannerPatrol,
    VisImageVectorIndex,
    OpsPendingOrderAging,
    OpsChannelMetricDaily,
)

__all__ = [
    "ALL_ORM_MODELS",
    "AuditVersionMixin",
    "Base",
    "CfgCheckRuleDict",
    "CsScriptAndQcReview",
    "GovAlertTicket",
    "GovAuditLog",
    "OpsChannelInventorySnap",
    "OpsChannelListing",
    "OpsChannelMetricDaily",
    "OpsPendingOrderAging",
    "OpsReportAndKnowledge",
    "OpsReviewCompetitorInsight",
    "ProcPurchaseInboundDiff",
    "ProcPurchaseOrder",
    "ProdLiveScheduleItem",
    "ProdSampleGarment",
    "ProdSampleLoanLog",
    "ProdSkuMaster",
    "ProdSpuMaster",
    "SupFulfillmentIncident",
    "SupSupplierProfile",
    "SysUser",
    "VisAssetPackage",
    "VisImageVectorIndex",
    "VisShopBannerPatrol",
]
