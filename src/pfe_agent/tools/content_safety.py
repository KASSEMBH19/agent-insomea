from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from ..settings import Settings

log = logging.getLogger("pfe_agent.content_safety")


@dataclass(frozen=True)
class ContentSafetyResult:
    allowed: bool
    severity_max: int
    per_category: dict[str, int]
    raw: dict[str, Any] | None = None


def _threshold_to_min_severity(threshold: str) -> int:
    # Azure Content Safety returns 0..7 severity (higher is worse). We map to a conservative cutoff.
    t = (threshold or "").strip().lower()
    if t == "low":
        return 2
    if t == "high":
        return 6
    # medium
    return 4


def analyze_output_text(*, settings: Settings, text: str) -> ContentSafetyResult:
    """
    Analyze output text with Azure AI Content Safety.
    If disabled/unconfigured, returns allowed=True without calling the service.
    """
    if not settings.content_safety_enabled:
        return ContentSafetyResult(allowed=True, severity_max=0, per_category={}, raw=None)
    if not settings.azure_content_safety_endpoint:
        raise RuntimeError("Missing AZURE_CONTENT_SAFETY_ENDPOINT")
    if not settings.azure_content_safety_key:
        raise RuntimeError("Missing AZURE_CONTENT_SAFETY_KEY")

    try:
        from azure.ai.contentsafety import ContentSafetyClient
        from azure.ai.contentsafety.models import AnalyzeTextOptions
        from azure.core.credentials import AzureKeyCredential
    except Exception as e:
        raise RuntimeError("Content Safety enabled but dependencies missing: install azure-ai-contentsafety") from e

    client = ContentSafetyClient(
        endpoint=settings.azure_content_safety_endpoint.strip(),
        credential=AzureKeyCredential(settings.azure_content_safety_key.strip()),
    )

    resp = client.analyze_text(AnalyzeTextOptions(text=text))

    per_category: dict[str, int] = {}
    severity_max = 0
    for item in getattr(resp, "categories_analysis", []) or []:
        cat = str(getattr(item, "category", "") or "")
        sev = int(getattr(item, "severity", 0) or 0)
        if cat:
            per_category[cat] = sev
        severity_max = max(severity_max, sev)

    min_sev = _threshold_to_min_severity(settings.content_safety_block_threshold)
    allowed = severity_max < min_sev

    raw = {
        "severity_max": severity_max,
        "per_category": per_category,
        "threshold": settings.content_safety_block_threshold,
        "min_severity": min_sev,
    }
    log.debug("ContentSafety analyze_output_text severity_max=%s allowed=%s", severity_max, allowed)
    return ContentSafetyResult(allowed=allowed, severity_max=severity_max, per_category=per_category, raw=raw)

