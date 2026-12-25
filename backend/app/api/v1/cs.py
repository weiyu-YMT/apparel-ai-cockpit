"""Customer service AI assistant & instant SPU knowledge card routes (API-032 / PAGE-014 / DEV-012)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import UserContext, require_perms
from app.schemas.common import ApiResponse
from app.schemas.cs import (
    CsAssistantActionRequest,
    CsAssistantResponse,
    CsChannelCode,
    CsSpuSearchCandidate,
)
from app.services.cs_service import get_cs_spu_card, search_cs_spu_candidates

router = APIRouter(prefix="/cs", tags=["customer-service"])


@router.post("/assistant-and-qc-loop", response_model=ApiResponse[CsAssistantResponse])
async def api_032_cs_assistant_and_qc_loop(
    body: CsAssistantActionRequest,
    _user_ctx: UserContext = Depends(require_perms("cs:assistant:use")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[CsAssistantResponse]:
    """API-032: CS instant SPU knowledge card lookup (V1.0 GET_SPU_CARD branch; 0 cost/supplier leak)."""
    data = await get_cs_spu_card(
        session,
        spu_code=body.spu_code,
        keyword=body.keyword,
        channel_code=body.channel_code,
        include_general_scripts=body.include_general_scripts,
    )
    return ApiResponse[CsAssistantResponse](data=data)


@router.get("/spu-cards/search", response_model=ApiResponse[list[CsSpuSearchCandidate]])
async def search_cs_spu_cards(
    keyword: str = Query(default="", max_length=128, description="按货号/SKU/商品简称/平台商品ID检索"),
    limit: int = Query(default=10, ge=1, le=20),
    _user_ctx: UserContext = Depends(require_perms("cs:assistant:use")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[list[CsSpuSearchCandidate]]:
    """Debounced candidate lookup for PAGE-014 search input (0 cost/supplier fields)."""
    candidates = await search_cs_spu_candidates(session, keyword=keyword, limit=limit)
    return ApiResponse[list[CsSpuSearchCandidate]](data=candidates)


@router.get("/spu-cards/{spu_code}", response_model=ApiResponse[CsAssistantResponse])
async def get_cs_spu_card_by_code(
    spu_code: str,
    channel_code: CsChannelCode | None = Query(default=None, description="可选接待渠道高亮"),
    include_general_scripts: bool = Query(default=True, description="是否包含全店通用已审话术"),
    _user_ctx: UserContext = Depends(require_perms("cs:assistant:use")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[CsAssistantResponse]:
    """Direct RESTful GET alias for API-032 GET_SPU_CARD (shares Redis hot cache & strict allowlist)."""
    data = await get_cs_spu_card(
        session,
        spu_code=spu_code,
        channel_code=channel_code,
        include_general_scripts=include_general_scripts,
    )
    return ApiResponse[CsAssistantResponse](data=data)
