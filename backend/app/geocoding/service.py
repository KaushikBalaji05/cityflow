import asyncio
from collections import OrderedDict
import logging
import time
from app.geocoding.models import Place, SearchMeta, SearchResponse
from app.geocoding.providers import ProviderError
from app.geocoding.relevance import normalize, query_variants, rank_unique, suitable

logger = logging.getLogger(__name__)


class _L1Entry:
    __slots__ = ("response", "expires_at", "exhaustive")

    def __init__(self, response: SearchResponse, expires_at: float, exhaustive: bool):
        self.response = response
        self.expires_at = expires_at
        self.exhaustive = exhaustive


class GeocodingService:
    def __init__(
        self,
        primary,
        fallback,
        cache,
        overall=0.85,
        street=0.65,
        building=0.85,
        timeout=3.0,
        l1_ttl=0.0,
        l1_maxsize=512,
    ):
        self.primary, self.fallback, self.cache = primary, fallback, cache
        self.thresholds = (overall, street, building)
        self.inflight: dict[str, asyncio.Task] = {}
        self.timeout = timeout
        self.fallback_timeout = min(float(timeout), 1.5)
        self.l1_ttl = l1_ttl
        self.l1_maxsize = l1_maxsize
        self._l1: OrderedDict[str, _L1Entry] = OrderedDict()

    def _l1_get(self, key: str) -> SearchResponse | None:
        if self.l1_ttl <= 0:
            return None
        entry = self._l1.get(key)
        if entry is None:
            return None
        if time.monotonic() > entry.expires_at:
            self._l1.pop(key, None)
            return None
        self._l1.move_to_end(key)
        return entry.response

    def _l1_prefix_get(self, prefix_base: str, normalized: str) -> SearchResponse | None:
        if self.l1_ttl <= 0:
            return None
        now = time.monotonic()
        # Only reuse exhaustive prefix results (provider returned < 10 items, not degraded)
        # within 4 chars of the typed query so incremental typing stays safe and accurate.
        min_len = max(3, len(normalized) - 4)
        for end in range(len(normalized) - 1, min_len - 1, -1):
            p_norm = normalized[:end].strip()
            if len(p_norm) < 3:
                continue
            p_key = f"{prefix_base}{p_norm}"
            entry = self._l1.get(p_key)
            if entry is None or now > entry.expires_at or not entry.exhaustive:
                continue
            filtered = rank_unique(normalized, list(entry.response.results))
            if filtered:
                return SearchResponse(
                    results=filtered,
                    meta=entry.response.meta.model_copy(update={"cache_hit": True}),
                )
        return None

    def _l1_put(self, key: str, response: SearchResponse, exhaustive: bool) -> None:
        if self.l1_ttl <= 0 or (response.meta.degraded and not response.results):
            return
        self._l1[key] = _L1Entry(
            response=response,
            expires_at=time.monotonic() + self.l1_ttl,
            exhaustive=exhaustive,
        )
        self._l1.move_to_end(key)
        while len(self._l1) > self.l1_maxsize:
            self._l1.popitem(last=False)

    async def _call(self, provider, query: str, timeout: float | None = None) -> list[Place]:
        try:
            return await asyncio.wait_for(provider.autocomplete(query, 10), timeout or self.timeout)
        except (TimeoutError, asyncio.TimeoutError):
            raise ProviderError("Geocoding provider timed out") from None

    async def autocomplete(self, query: str, limit: int = 6):
        t0 = time.perf_counter()
        normalized = normalize(query)
        if len(normalized) < 3:
            raise ValueError("Enter at least three searchable characters")
        # Policy version covers region, language, thresholds and provider result limit.
        prefix_base = f"v1:en:{self.thresholds}:"
        key = f"{prefix_base}{normalized}"

        l1_hit = self._l1_get(key)
        if l1_hit is not None:
            total_ms = round((time.perf_counter() - t0) * 1000, 2)
            meta = l1_hit.meta.model_copy(
                update={
                    "query": query,
                    "cache_hit": True,
                    "timings_ms": {"total_ms": total_ms, "l1_cache_ms": total_ms},
                }
            )
            return SearchResponse(results=l1_hit.results[:limit], meta=meta)

        prefix_hit = self._l1_prefix_get(prefix_base, normalized)
        if prefix_hit is not None:
            total_ms = round((time.perf_counter() - t0) * 1000, 2)
            meta = prefix_hit.meta.model_copy(
                update={
                    "query": query,
                    "cache_hit": True,
                    "timings_ms": {"total_ms": total_ms, "l1_cache_ms": total_ms, "prefix_reused": 1.0},
                }
            )
            return SearchResponse(results=prefix_hit.results[:limit], meta=meta)

        if key not in self.inflight:
            if len(self.inflight) >= 100:
                raise ProviderError("Location search is busy")
            task = asyncio.create_task(self._search(normalized, key))
            self.inflight[key] = task
            task.add_done_callback(
                lambda t: (
                    self.inflight.pop(key, None),
                    t.exception() if not t.cancelled() else None,
                )
            )
        response = await asyncio.shield(self.inflight[key])
        total_ms = round((time.perf_counter() - t0) * 1000, 2)
        timings = dict(response.meta.timings_ms or {})
        timings["total_ms"] = total_ms
        return SearchResponse(
            results=response.results[:limit],
            meta=response.meta.model_copy(update={"query": query, "timings_ms": timings}),
        )

    async def _search(self, query: str, key: str) -> SearchResponse:
        # Cache failures must not turn provider success into a user-facing error.
        resolved = None
        timings: dict[str, float] = {}
        try:
            t_cache = time.perf_counter()
            async with self.cache.session(key) as cache:
                cached = await cache.get(key)
                timings["cache_lookup_ms"] = round((time.perf_counter() - t_cache) * 1000, 2)
                resolved, exhaustive = await self._resolve(query, cached, timings)
                if not resolved.meta.cache_hit:
                    t_put = time.perf_counter()
                    await cache.put(key, resolved.results)
                    timings["cache_write_ms"] = round((time.perf_counter() - t_put) * 1000, 2)
            self._l1_put(key, resolved, exhaustive)
            logger.info(
                "geocode q=%r hit=%s fb=%s degraded=%s timings=%s",
                query,
                resolved.meta.cache_hit,
                resolved.meta.fallback_triggered,
                resolved.meta.degraded,
                timings,
            )
            return resolved
        except ProviderError:
            raise
        except Exception:
            logger.warning("Geocoding cache unavailable; using providers without persistence")
            if resolved is not None:
                return resolved
            resolved, exhaustive = await self._resolve(query, None, timings)
            self._l1_put(key, resolved, exhaustive)
            return resolved

    async def _resolve(self, query: str, cached: list[Place] | None, timings: dict[str, float]) -> tuple[SearchResponse, bool]:
        failed = 0
        primary = cached
        primary_raw_count = len(cached) if cached is not None else 0
        if primary is None:
            t_primary = time.perf_counter()
            try:
                primary = await self._call(self.primary, query, self.timeout)
                primary_raw_count = len(primary)
            except ProviderError:
                failed += 1
                primary = []
                logger.warning("Primary geocoder unavailable")
            timings["primary_ms"] = round((time.perf_counter() - t_primary) * 1000, 2)

        fallback_triggered = not suitable(query, primary, *self.thresholds)
        candidates = list(primary)
        fallback_raw_count = 0
        if fallback_triggered:
            t_fb = time.perf_counter()
            try:
                fb_main = await self._call(self.fallback, query, self.fallback_timeout)
                fallback_raw_count = len(fb_main)
                candidates.extend(fb_main)
                variants = query_variants(query)[:3]
                if variants:
                    variant_results = await asyncio.gather(
                        *(self._call(self.fallback, v, self.fallback_timeout) for v in variants),
                        return_exceptions=True,
                    )
                    for res in variant_results:
                        if isinstance(res, list):
                            candidates.extend(res)
            except ProviderError:
                failed += 1
                logger.warning("Fallback geocoder unavailable")
            timings["fallback_ms"] = round((time.perf_counter() - t_fb) * 1000, 2)

        if failed == 2:
            raise ProviderError("Location search temporarily unavailable")

        degraded = failed > 0
        exhaustive = (
            not degraded
            and primary_raw_count < 10
            and (not fallback_triggered or fallback_raw_count < 10)
        )
        return (
            SearchResponse(
                results=rank_unique(query, candidates),
                meta=SearchMeta(
                    query=query,
                    cache_hit=cached is not None,
                    fallback_triggered=fallback_triggered,
                    degraded=degraded,
                    timings_ms=timings,
                ),
            ),
            exhaustive,
        )
