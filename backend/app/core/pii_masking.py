"""Reusable buyer PII masking engine enforcing RULE-036 & Redline #1 BEFORE DB persistence.

Strictly masks mainland China mobile numbers (including hyphen/space-separated variants),
landline phone numbers, 15/18-digit Resident IDs, WeChat/QQ handles, detailed street/building/room
addresses, and buyer nicknames prior to PostgreSQL storage, AI calls, audit logs, or HTTP responses.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# 1. Mainland China mobile numbers: 13812348888, +8613987654321, 8613987654321, +86 139-8765-4321
_CN_MOBILE_RE = re.compile(
    r"(?<!\d)(?:(?:\+|00)?86[\s-]?)?(1[3-9]\d)[\s-]?(\d{4})[\s-]?(\d{4})(?!\d)"
)

# 2. Landline / fixed-line telephone numbers: 0571-88886666, (0571)88123456, （0571）88123456, 0571 88123456
_CN_LANDLINE_RE = re.compile(
    r"(?<!\d)([\(（]?0\d{2,3}[\)）]?[\s-]?)(\d{3,4})[\s-]?(\d{4})(?!\d)"
)

# 3. 18-digit / 15-digit Chinese Resident ID card numbers
_CN_ID18_RE = re.compile(r"(?<!\d)(\d{4})\d{10}(\d{3}[\dXx])(?!\d)")
_CN_ID15_RE = re.compile(r"(?<!\d)(\d{4})\d{8}(\d{3})(?!\d)")

# 4. WeChat / QQ / social handle after explicit contact cues (including vx/VX/威信/薇信/+V/加V)
_WECHAT_CUE_RE = re.compile(
    r"((?:微信号|微信|威信|薇信|V信|v信|加[Vv]|\+[Vv]|wx|WX|Wx|vx|VX|Vx|vX|WeChat|wechat|QQ号|QQ|qq)"
    r"[:：\s=]*)([A-Za-z0-9_-]{5,24})"
)

# 5. Detailed Chinese postal/street/community/building/room addresses
_CN_FULL_ADDRESS_RE = re.compile(
    r"(?:[\u4e00-\u9fa5]{2,8}(?:省|自治区|市|区|县|镇|乡))+"
    r"[\u4e00-\u9fa5A-Za-z0-9-]{1,24}"
    r"(?:路|街道|街|大道|巷|弄|胡同|小区|花园|大厦|广场|苑|里|号院|新村|村)"
    r"[\u4e00-\u9fa5A-Za-z0-9#-]{0,24}"
)
_CN_BUILDING_ROOM_RE = re.compile(
    r"(?:[\u4e00-\u9fa5]{2,12}(?:小区|花园|大厦|广场|苑|公馆|公寓|写字楼|新村))?"
    r"(?:\d{1,4}[号栋幢座期][\s-]*)?"
    r"(?:\d{1,3}单元[\s-]*)?"
    r"(?:\d{1,4}(?:室|房|户|楼\d{1,4}室?))"
)
_CN_STREET_NO_RE = re.compile(
    r"[\u4e00-\u9fa5]{2,10}(?:路|街|大道|巷|弄|胡同)\d{1,5}号(?:[\u4e00-\u9fa5A-Za-z0-9-]{0,16})?"
)


@dataclass(frozen=True, slots=True)
class PiiMaskResult:
    """Result of masking one buyer text field."""

    masked_text: str
    masked_phone_cnt: int
    masked_id_cnt: int
    masked_address_cnt: int
    masked_wechat_cnt: int
    redacted_types: tuple[str, ...]


def mask_pii_text(text: str) -> PiiMaskResult:
    """Mask all raw PII inside free-form review/complaint text before persistence or display."""
    if not text:
        return PiiMaskResult(
            masked_text="",
            masked_phone_cnt=0,
            masked_id_cnt=0,
            masked_address_cnt=0,
            masked_wechat_cnt=0,
            redacted_types=(),
        )

    cur = text
    redacted: list[str] = []

    # Step 1: ID numbers first (18-digit contains 11-digit substrings if matched later!)
    cur, id18_cnt = _CN_ID18_RE.subn(r"\1**********\2", cur)
    cur, id15_cnt = _CN_ID15_RE.subn(r"\1********\2", cur)
    id_cnt = id18_cnt + id15_cnt
    if id_cnt > 0:
        redacted.append("ID_CARD")

    # Step 2: Mobile & landline phone numbers
    cur, mob_cnt = _CN_MOBILE_RE.subn(r"\1****\3", cur)
    cur, land_cnt = _CN_LANDLINE_RE.subn(r"\1****\3", cur)
    phone_cnt = mob_cnt + land_cnt
    if phone_cnt > 0:
        redacted.append("PHONE")

    # Step 3: WeChat / QQ handles
    cur, wx_cnt = _WECHAT_CUE_RE.subn(r"\1[联系方式已脱敏]", cur)
    if wx_cnt > 0:
        redacted.append("WECHAT_QQ")

    # Step 4: Detailed addresses (full postal -> street+number -> building/unit/room)
    cur, addr1_cnt = _CN_FULL_ADDRESS_RE.subn("[详细地址已脱敏]", cur)
    cur, addr2_cnt = _CN_STREET_NO_RE.subn("[详细地址已脱敏]", cur)
    cur, addr3_cnt = _CN_BUILDING_ROOM_RE.subn("[详细地址已脱敏]", cur)
    addr_cnt = addr1_cnt + addr2_cnt + addr3_cnt
    if addr_cnt > 0:
        redacted.append("ADDRESS")

    return PiiMaskResult(
        masked_text=cur,
        masked_phone_cnt=phone_cnt,
        masked_id_cnt=id_cnt,
        masked_address_cnt=addr_cnt,
        masked_wechat_cnt=wx_cnt,
        redacted_types=tuple(redacted),
    )


def mask_buyer_nickname(raw_nick: str | None) -> tuple[str, bool]:
    """Mask buyer nickname into `张**` or `张***3` / `a***z`, ensuring zero raw phone survival.

    Returns `(masked_nick, was_masked)`.
    """
    cleaned = (raw_nick or "").strip()
    if not cleaned:
        return "匿名买家", False

    # Mask any embedded phone / ID first so a phone-used-as-nick never leaks middle digits
    if _CN_MOBILE_RE.search(cleaned):
        masked_phone = _CN_MOBILE_RE.sub(r"\1****\3", cleaned)
        if masked_phone == cleaned:
            return f"{cleaned[0]}***{cleaned[-1]}", True
        return masked_phone, True

    if len(cleaned) == 1:
        return f"{cleaned[0]}**", True
    if len(cleaned) == 2:
        return f"{cleaned[0]}**", True
    return f"{cleaned[0]}***{cleaned[-1]}", True


def contains_raw_pii(text: str) -> bool:
    """Defensive helper verifying no raw Chinese mobile/landline/WeChat/ID/detailed address remains."""
    if not text:
        return False
    return bool(
        _CN_MOBILE_RE.search(text)
        or _CN_LANDLINE_RE.search(text)
        or _WECHAT_CUE_RE.search(text)
        or _CN_ID18_RE.search(text)
        or _CN_FULL_ADDRESS_RE.search(text)
        or _CN_BUILDING_ROOM_RE.search(text)
    )
