"""
Estimated cost of usage, in USD, for the operator only: never shown to a customer.

Every price is an ESTIMATE from .audit/billing-plan.md §2, read on 2026-11-29 from
https://developers.openai.com/api/docs/pricing and the AWS ap-south-1 price list. Each can be replaced without a
release by an environment variable `COST_<FIELD>` (e.g. `COST_REALTIME_AUDIO_IN=10` for gpt-realtime-mini).

Pure: a period's counters (app/tenancy/usage.py) in, a breakdown out.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass, fields, replace
from typing import Any, Self

M = 1_000_000
GB = 1024**3


@dataclass(frozen=True, slots=True)
class Prices:
    # gpt-realtime, USD per 1M tokens (billing-plan §2: audio $32 / $0.40 cached / $64 out; text $4 / $0.40 /
    # $16; image $5 / $0.50 cached).
    realtime_audio_in: float = 32.0
    realtime_audio_in_cached: float = 0.40
    realtime_audio_out: float = 64.0
    realtime_text_in: float = 4.0
    realtime_text_in_cached: float = 0.40
    realtime_text_out: float = 16.0
    realtime_image_in: float = 5.0
    realtime_image_in_cached: float = 0.50
    # Used for calls whose page reported no tokens: the typical report, $0.125 of voice for 180 s (§2.2).
    realtime_per_minute_fallback: float = 0.042
    # gpt-4o-mini-transcribe, about $0.003 a minute of user speech; about half a call is the user speaking (§2.1).
    transcription_per_minute: float = 0.003
    transcription_share: float = 0.5
    # gpt-4o-mini, the ticket summary: $0.15 in / $0.60 out per 1M tokens.
    summary_in: float = 0.15
    summary_out: float = 0.60
    # S3 Standard $0.025 per GB-month, held for the default 90 days; PUTs and egress are noise (§2.2).
    s3_gb_month: float = 0.025
    storage_months: float = 3.0
    # SES $0.10 per 1,000 emails, about two notification emails a report.
    ses_per_email: float = 0.0001
    emails_per_report: float = 2.0

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Self:
        env = os.environ if env is None else env
        changed: dict[str, float] = {}
        for f in fields(cls):
            raw = env.get(f"COST_{f.name.upper()}")
            if raw:
                try:
                    changed[f.name] = float(raw)
                except ValueError:
                    raise ValueError(f"COST_{f.name.upper()} must be a number") from None
        return replace(cls(), **changed)


def _n(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def estimate(counters: Mapping[str, Any], prices: Prices | None = None) -> dict[str, float]:
    """The period's estimated cost by line, and `total`, in USD (rounded to 0.0001)."""
    p = prices or Prices()
    tokens = counters.get("voice_tokens") or {}
    minutes = _n(counters.get("voice_seconds")) / 60
    by_tokens = (
        _n(tokens.get("audio_in")) * p.realtime_audio_in
        + _n(tokens.get("audio_in_cached")) * p.realtime_audio_in_cached
        + _n(tokens.get("audio_out")) * p.realtime_audio_out
        + _n(tokens.get("text_in")) * p.realtime_text_in
        + _n(tokens.get("text_in_cached")) * p.realtime_text_in_cached
        + _n(tokens.get("text_out")) * p.realtime_text_out
        + _n(tokens.get("image_in")) * p.realtime_image_in
        + _n(tokens.get("image_in_cached")) * p.realtime_image_in_cached
    ) / M
    lines = {
        "voice": by_tokens if by_tokens > 0 else minutes * p.realtime_per_minute_fallback,
        "transcription": minutes * p.transcription_share * p.transcription_per_minute,
        "summary": (
            _n(counters.get("ai_prompt_tokens")) * p.summary_in
            + _n(counters.get("ai_completion_tokens")) * p.summary_out
        )
        / M,
        "storage": _n(counters.get("storage_bytes")) / GB * p.s3_gb_month * p.storage_months,
        "email": _n(counters.get("reports")) * p.emails_per_report * p.ses_per_email,
    }
    lines["total"] = sum(lines.values())
    return {k: round(v, 4) for k, v in lines.items()}


def per_report(total: float, reports: Any) -> float | None:
    count = _n(reports)
    return round(total / count, 4) if count else None


def margin(price: Any, cost: float) -> float | None:
    """Gross margin as a fraction of the plan's price; None for a free plan."""
    revenue = _n(price)
    return round((revenue - cost) / revenue, 4) if revenue > 0 else None
