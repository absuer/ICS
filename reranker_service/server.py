"""Standalone Reranker HTTP service using FlagEmbedding + FastAPI.

Start: uvicorn server:app --host 0.0.0.0 --port 1237
"""
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
)
logger = logging.getLogger("reranker-service")

# ---------------------------------------------------------------------------
# Config (override via env vars)
# ---------------------------------------------------------------------------
import os
import torch

MODEL_NAME = os.getenv("RERANKER_MODEL", "BAAI/bge-reranker-v2-m3")
_has_cuda = torch.cuda.is_available()
DEVICE = os.getenv("RERANKER_DEVICE", "cuda" if _has_cuda else "cpu")
USE_FP16 = os.getenv("RERANKER_USE_FP16", "true" if _has_cuda else "false").lower() == "true"

# ---------------------------------------------------------------------------
# Model holder
# ---------------------------------------------------------------------------
_reranker = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _reranker
    t0 = time.time()
    logger.info("Loading reranker model: %s (device=%s, use_fp16=%s)", MODEL_NAME, DEVICE, USE_FP16)
    from FlagEmbedding import FlagReranker
    _reranker = FlagReranker(MODEL_NAME, use_fp16=USE_FP16, device=DEVICE)
    logger.info("Model loaded in %.1fs", time.time() - t0)
    yield
    _reranker = None


app = FastAPI(title="Reranker Service", lifespan=lifespan)

# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------

class RerankRequest(BaseModel):
    model: str = "bge-reranker-v2-m3"
    query: str
    documents: list[str]


class RerankResultItem(BaseModel):
    index: int
    relevance_score: float


class RerankResponse(BaseModel):
    results: list[RerankResultItem]


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
async def health():
    return {
        "status": "ok",
        "model": MODEL_NAME,
        "device": DEVICE,
    }


@app.post("/v1/rerank")
async def rerank(req: RerankRequest):
    if not req.documents:
        raise HTTPException(status_code=400, detail="documents must not be empty")

    if _reranker is None:
        raise HTTPException(status_code=503, detail="Model not loaded yet")

    t0 = time.time()
    pairs = [[req.query, doc] for doc in req.documents]
    scores = _reranker.compute_score(pairs)

    # compute_score returns a scalar for a single pair
    if not isinstance(scores, list):
        scores = [scores]

    # Build results sorted by score descending
    indexed = sorted(enumerate(scores), key=lambda x: x[1], reverse=True)
    results = [
        RerankResultItem(index=idx, relevance_score=float(score))
        for idx, score in indexed
    ]

    logger.info(
        "POST /v1/rerank: %d docs -> %d results in %.2fs (top score: %.4f)",
        len(req.documents),
        len(results),
        time.time() - t0,
        results[0].relevance_score if results else 0.0,
    )
    return RerankResponse(results=results)
