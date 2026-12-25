"""Unit tests for DEV-031 deterministic 512-dim multi-scale apparel embedding engine."""

from __future__ import annotations

import asyncio
import io
import math
import random
import time

import pytest
from PIL import Image

from app.ai_engine.image_embedding_engine import (
    EMBEDDING_DIM,
    QueryEmbeddingResult,
    extract_multiscale_slice_embeddings_sync,
    extract_query_embedding_sync,
    extract_query_embedding_with_timeout,
    format_pgvector_literal,
)
from app.core.config import Settings


def _cosine_sim(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _make_patterned_garment(
    pattern: str,
    size: tuple[int, int] = (180, 220),
) -> Image.Image:
    """Create visually distinct apparel garment images on pure-white studio backdrop."""
    w, h = size
    img = Image.new("RGB", (w, h), (255, 255, 255))
    px = img.load()
    assert px is not None
    x0, x1 = w // 6, w - (w // 6)
    y0, y1 = h // 10, h - (h // 10)

    for y in range(y0, y1):
        for x in range(x0, x1):
            if pattern == "camel_twill":
                d = 18 if ((x * 2 + y) % 6 < 3) else -16
                px[x, y] = (176 + d, 130 + d, 84 + d)
            elif pattern == "navy_stripe":
                if (y // 8) % 2 == 0:
                    px[x, y] = (26, 50, 108)
                else:
                    px[x, y] = (232, 236, 244)
            elif pattern == "crimson_silk":
                shimmer = int(12 * math.sin(x * 0.25))
                px[x, y] = (max(0, min(245, 170 + shimmer)), 26, 46)
            elif pattern == "emerald_plaid":
                is_bar = (x % 14 < 3) or (y % 14 < 3)
                px[x, y] = (16, 72, 42) if is_bar else (34, 136, 84)
            else:  # charcoal_rib
                rib = 18 if (x % 4 < 2) else -14
                px[x, y] = (56 + rib, 58 + rib, 64 + rib)
    return img


def _to_png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.unit
def test_embedding_512_dim_unit_norm_and_local_detail_patch_recall() -> None:
    """Cropped local collar/cuff/plaid patches recall their exact parent garment at Rank #1."""
    patterns = ("camel_twill", "navy_stripe", "crimson_silk", "emerald_plaid", "charcoal_rib")
    images = {p: _make_patterned_garment(p) for p in patterns}

    t0 = time.perf_counter()
    catalog: dict[str, list[tuple[str, tuple[float, ...]]]] = {}
    for p, im in images.items():
        slices = extract_multiscale_slice_embeddings_sync(
            _to_png_bytes(im),
            base_slice_key=f"{p}_wb",
            primary_slice_type="WHITE_BG",
            source_url=f"s3://biz-assets/white-bg/{p}.png",
        )
        assert len(slices) == 6
        for sl in slices:
            assert len(sl.vector) == EMBEDDING_DIM
            norm = math.sqrt(sum(v * v for v in sl.vector))
            assert abs(norm - 1.0) < 1e-4
            assert sl.vector_literal.startswith("[")
            assert sl.vector_literal.endswith("]")
            assert len(sl.vector_literal.split(",")) == EMBEDDING_DIM
        catalog[p] = [(sl.slice_type, sl.vector) for sl in slices]

    # Verify cropped local cuff/collar/plaid detail screenshots recall exact parent at Rank #1
    detail_crops = {
        "camel_twill": images["camel_twill"].crop((40, 135, 100, 195)),  # lower cuff patch
        "navy_stripe": images["navy_stripe"].crop((55, 25, 125, 95)),   # upper collar patch
        "emerald_plaid": images["emerald_plaid"].crop((60, 80, 120, 140)),  # center plaid patch
    }

    for expected_parent, patch_im in detail_crops.items():
        q_res = extract_query_embedding_sync(_to_png_bytes(patch_im))
        assert q_res.degraded_to_manual is False
        assert q_res.vector is not None
        assert len(q_res.vector) == EMBEDDING_DIM

        scored = sorted(
            (
                (max(_cosine_sim(q_res.vector, v) for _, v in vecs), pat)
                for pat, vecs in catalog.items()
            ),
            reverse=True,
        )
        top_sim, top_pat = scored[0]
        assert top_pat == expected_parent, f"Expected {expected_parent}, got {scored}"
        assert top_sim >= 0.82
        assert top_sim - scored[1][0] >= 0.12

    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert elapsed_ms < 2500.0


@pytest.mark.unit
def test_unrelated_neon_noise_image_yields_low_similarity() -> None:
    """Foreign neon-noise non-apparel image must stay below low-confidence threshold (0.6500)."""
    catalog_vecs = []
    for p in ("camel_twill", "navy_stripe", "crimson_silk", "emerald_plaid", "charcoal_rib"):
        catalog_vecs.extend(
            sl.vector
            for sl in extract_multiscale_slice_embeddings_sync(
                _to_png_bytes(_make_patterned_garment(p)),
                base_slice_key=p,
                primary_slice_type="WHITE_BG",
            )
        )

    rng = random.Random(20261226)
    noise = Image.new("RGB", (96, 96))
    npx = noise.load()
    assert npx is not None
    for y in range(96):
        for x in range(96):
            # Neon magenta/cyan chaotic random noise absent from natural apparel catalog
            if rng.random() < 0.5:
                npx[x, y] = (245, 10, 240)
            else:
                npx[x, y] = (10, 240, 235)

    q_res = extract_query_embedding_sync(_to_png_bytes(noise))
    assert q_res.vector is not None
    max_sim = max(_cosine_sim(q_res.vector, v) for v in catalog_vecs)
    assert max_sim < 0.65


@pytest.mark.unit
@pytest.mark.asyncio
async def test_corrupt_bytes_and_timeout_degrade_cleanly_to_manual() -> None:
    """Corrupt screenshot & timeout degrade cleanly to manual guidance without raising."""
    bad = await extract_query_embedding_with_timeout(b"not-a-valid-image-payload")
    assert bad.degraded_to_manual is True
    assert bad.vector is None
    assert "人工" in bad.manual_guidance_tip

    async def _slow_extract(_raw: bytes) -> QueryEmbeddingResult:
        await asyncio.sleep(0.25)
        return QueryEmbeddingResult()

    fast_cfg = Settings(AI_ENGINE_TIMEOUT_SEC=0.05)
    to = await extract_query_embedding_with_timeout(
        b"dummy",
        settings=fast_cfg,
        extract_callable=_slow_extract,
    )
    assert to.degraded_to_manual is True
    assert "超时" in to.degraded_reason
    assert len(to.manual_guidance_tip) > 10

    with pytest.raises(ValueError):
        format_pgvector_literal([0.1, 0.2])
