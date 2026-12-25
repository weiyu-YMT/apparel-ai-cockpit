"""Global 5-digit business error code registry (Spec 02: 40101~50301) and FastAPI handlers."""

from __future__ import annotations

import logging
from enum import IntEnum
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.orm.exc import StaleDataError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import get_trace_id

logger = logging.getLogger(__name__)


class ErrorCode(IntEnum):
    """Spec 02 five-digit business error codes."""

    # 401 Unauthorized
    TOKEN_EXPIRED_OR_INVALID = 40101

    # 403 Forbidden
    RBAC_FORBIDDEN = 40301
    GM_ONLY_ROI_LOCK = 40302
    SOD_SELF_REVIEW_FORBIDDEN = 40303
    MISSING_DUAL_SIGN_APPROVAL = 40304
    WELFARE_PRICE_UNAPPROVED = 40305

    # 409 Conflict
    OPTIMISTIC_LOCK_CONFLICT = 40901
    DUPLICATE_SPU_OR_SKU = 40902
    DUPLICATE_CREDIT_CODE = 40903
    DUPLICATE_SAMPLE_SEQUENCE = 40904
    SAMPLE_ALREADY_BORROWED = 40905

    # 422 Domain & Validation Errors (Spec 02 maps 40001~40003 & 42901 under HTTP 422)
    INVALID_PARAM_OR_ENUM = 40001
    PROMO_TIER_CONFLICT = 40002
    MISSING_ORDER_PROMISED_SHIP_AT = 40003
    RED_SLA_OUT_OF_WINDOW = 42201
    EXCEL_TEMPLATE_INVALID = 42202
    TARGET_NOT_CONFIGURED = 42203
    COMPETITOR_SHOP_NOT_WHITELISTED = 42204
    INVALID_AD_SPEND_OR_IMPRESSION = 42205
    RED_ALERT_MISSING_EVIDENCE = 42206
    CHK036_DUAL_LOOP_INCOMPLETE = 42207
    MISSING_SPEC_OR_SIZE_CHART = 42208
    SAFETY_CLASS_OR_STD_INVALID = 42209
    FABRIC_COMPOSITION_OR_TITLE_INVALID = 42210
    PROMOTION_PAUSED_SPU_BLOCKED = 42211
    SPU_MASTER_NOT_ACTIVE = 42212
    RAW_PHOTO_REQUIRED_BEFORE_WHITE_BG = 42213
    DELTA_E_EXCEEDED_WITHOUT_APPROVAL = 42214
    LISTING_PRECONDITION_UNMET = 42215
    INTERCEPTED_DRAFT_IN_PUBLISH_BATCH = 42216
    ABNORMAL_INVENTORY_REPORT_INCOMPLETE = 42217
    REVIEW_CHANNEL_MAPPING_MISMATCH = 42218
    PROGRESS_INCOMPLETE_REASON_TOO_SHORT = 42219
    SUPPLIER_CAPACITY_NOT_VERIFIED = 42220
    SUPPLIER_NOT_ACTIVE = 42221
    PO_DELAY_MISSING_NEW_ETA = 42222
    DEFECT_REPORT_MISSING_COLUMNS = 42223
    FULL_SCAN_RATE_LIMITED = 42901

    # 5xx Server / Upstream / Dependency Errors
    INTERNAL_SERVER_ERROR = 50001
    EXTERNAL_ERP_TIMEOUT = 50201
    DEPENDENCY_OR_AI_UNAVAILABLE = 50301


ERROR_CODE_HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.TOKEN_EXPIRED_OR_INVALID: status.HTTP_401_UNAUTHORIZED,
    ErrorCode.RBAC_FORBIDDEN: status.HTTP_403_FORBIDDEN,
    ErrorCode.GM_ONLY_ROI_LOCK: status.HTTP_403_FORBIDDEN,
    ErrorCode.SOD_SELF_REVIEW_FORBIDDEN: status.HTTP_403_FORBIDDEN,
    ErrorCode.MISSING_DUAL_SIGN_APPROVAL: status.HTTP_403_FORBIDDEN,
    ErrorCode.WELFARE_PRICE_UNAPPROVED: status.HTTP_403_FORBIDDEN,
    ErrorCode.OPTIMISTIC_LOCK_CONFLICT: status.HTTP_409_CONFLICT,
    ErrorCode.DUPLICATE_SPU_OR_SKU: status.HTTP_409_CONFLICT,
    ErrorCode.DUPLICATE_CREDIT_CODE: status.HTTP_409_CONFLICT,
    ErrorCode.DUPLICATE_SAMPLE_SEQUENCE: status.HTTP_409_CONFLICT,
    ErrorCode.SAMPLE_ALREADY_BORROWED: status.HTTP_409_CONFLICT,
    ErrorCode.INVALID_PARAM_OR_ENUM: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.PROMO_TIER_CONFLICT: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.MISSING_ORDER_PROMISED_SHIP_AT: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.RED_SLA_OUT_OF_WINDOW: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.EXCEL_TEMPLATE_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.TARGET_NOT_CONFIGURED: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.COMPETITOR_SHOP_NOT_WHITELISTED: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.INVALID_AD_SPEND_OR_IMPRESSION: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.RED_ALERT_MISSING_EVIDENCE: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.CHK036_DUAL_LOOP_INCOMPLETE: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.MISSING_SPEC_OR_SIZE_CHART: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.SAFETY_CLASS_OR_STD_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.FABRIC_COMPOSITION_OR_TITLE_INVALID: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.PROMOTION_PAUSED_SPU_BLOCKED: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.SPU_MASTER_NOT_ACTIVE: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.RAW_PHOTO_REQUIRED_BEFORE_WHITE_BG: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.DELTA_E_EXCEEDED_WITHOUT_APPROVAL: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.LISTING_PRECONDITION_UNMET: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.INTERCEPTED_DRAFT_IN_PUBLISH_BATCH: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.ABNORMAL_INVENTORY_REPORT_INCOMPLETE: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.REVIEW_CHANNEL_MAPPING_MISMATCH: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.PROGRESS_INCOMPLETE_REASON_TOO_SHORT: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.SUPPLIER_CAPACITY_NOT_VERIFIED: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.SUPPLIER_NOT_ACTIVE: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.PO_DELAY_MISSING_NEW_ETA: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.DEFECT_REPORT_MISSING_COLUMNS: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.FULL_SCAN_RATE_LIMITED: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ErrorCode.INTERNAL_SERVER_ERROR: status.HTTP_500_INTERNAL_SERVER_ERROR,
    ErrorCode.EXTERNAL_ERP_TIMEOUT: status.HTTP_502_BAD_GATEWAY,
    ErrorCode.DEPENDENCY_OR_AI_UNAVAILABLE: status.HTTP_503_SERVICE_UNAVAILABLE,
}


class BizError(Exception):
    """Domain business exception rendered in Spec 02 unified JSON envelope."""

    def __init__(
        self,
        code: ErrorCode | int,
        message: str,
        *,
        http_status: int | None = None,
        data: Any = None,
    ) -> None:
        super().__init__(message)
        self.code = int(code)
        self.message = message
        self.data = data
        if http_status is not None:
            self.http_status = http_status
        else:
            try:
                enum_code = ErrorCode(self.code)
                self.http_status = ERROR_CODE_HTTP_STATUS.get(
                    enum_code, status.HTTP_422_UNPROCESSABLE_CONTENT
                )
            except ValueError:
                self.http_status = status.HTTP_422_UNPROCESSABLE_CONTENT


def _build_error_response(
    http_status: int,
    code: int,
    message: str,
    data: Any = None,
) -> JSONResponse:
    trace_id = get_trace_id()
    return JSONResponse(
        status_code=http_status,
        content={
            "code": code,
            "message": message,
            "trace_id": trace_id,
            "data": data,
        },
        headers={"X-Request-Id": trace_id},
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach global exception handlers returning Spec 02 unified envelope."""

    @app.exception_handler(BizError)
    async def handle_biz_error(_request: Request, exc: BizError) -> JSONResponse:
        return _build_error_response(exc.http_status, exc.code, exc.message, exc.data)

    @app.exception_handler(StaleDataError)
    async def handle_stale_data_error(_request: Request, _exc: StaleDataError) -> JSONResponse:
        return _build_error_response(
            status.HTTP_409_CONFLICT,
            int(ErrorCode.OPTIMISTIC_LOCK_CONFLICT),
            "记录已被他人更新，请刷新获取最新状态后再操作",
            data={"reason": "optimistic_lock_stale_data"},
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {
                "loc": list(err.get("loc", ())),
                "msg": err.get("msg", "参数校验失败"),
                "type": err.get("type", "validation_error"),
            }
            for err in exc.errors()
        ]
        return _build_error_response(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            int(ErrorCode.INVALID_PARAM_OR_ENUM),
            "请求参数校验失败",
            data={"errors": errors},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        _request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        status_to_code = {
            status.HTTP_401_UNAUTHORIZED: int(ErrorCode.TOKEN_EXPIRED_OR_INVALID),
            status.HTTP_403_FORBIDDEN: int(ErrorCode.RBAC_FORBIDDEN),
            status.HTTP_409_CONFLICT: int(ErrorCode.OPTIMISTIC_LOCK_CONFLICT),
            status.HTTP_502_BAD_GATEWAY: int(ErrorCode.EXTERNAL_ERP_TIMEOUT),
            status.HTTP_503_SERVICE_UNAVAILABLE: int(ErrorCode.DEPENDENCY_OR_AI_UNAVAILABLE),
        }
        biz_code = status_to_code.get(exc.status_code, exc.status_code * 100 + 1)
        message = str(exc.detail) if exc.detail else "HTTP 请求异常"
        return _build_error_response(exc.status_code, biz_code, message)

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled server exception: %s", exc)
        return _build_error_response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            int(ErrorCode.INTERNAL_SERVER_ERROR),
            "服务器内部异常，请凭 trace_id 联系运维排查",
        )
