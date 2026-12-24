"""Industry intelligence: ClinicalTrials.gov v2 (free, keyless).

FDA announcements are covered by the RSS connector with the official FDA feed.
Patent databases, government tenders and defence contracts need dedicated
official APIs/keys; they are registered as unavailable rather than faked.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.connectors.base import (
    BaseConnector,
    NormalizedDocument,
    ProviderCapabilities,
    clean_text,
    truncate,
)


CLINICALTRIALS_STUDIES = "https://clinicaltrials.gov/api/v2/studies"


class ClinicalTrialsConnector(BaseConnector):
    key = "clinicaltrials"
    display_name = "ClinicalTrials.gov studies"
    capabilities = ProviderCapabilities(
        realtime=False,
        delayed=True,
        historical=True,
        notes="Official registry metadata; updates lag registrations.",
    )
    default_reliability = "A"

    async def fetch_updates(self, since: datetime | None = None, limit: int = 50) -> list[NormalizedDocument]:
        query = self.config.get("query", "oncology")
        params = {
            "query.term": query,
            "pageSize": str(min(limit, 100)),
            "format": "json",
            "sort": "LastUpdatePostDate:desc",
        }
        response = await self._http_get(
            CLINICALTRIALS_STUDIES, params=params, provider="ClinicalTrials.gov"
        )
        payload = self._parse_json(response, "ClinicalTrials.gov")
        studies = payload.get("studies", []) if isinstance(payload, dict) else []
        self.records_received = len(studies)

        docs: list[NormalizedDocument] = []
        for study in studies[:limit]:
            try:
                doc = self.normalize(study)
            except Exception:
                self.records_rejected += 1
                continue
            if since and doc.published_at < since:
                continue
            if self.validate(doc):
                self.records_rejected += 1
                continue
            docs.append(doc)
        self._mark_success()
        return self.deduplicate(docs)

    def normalize(self, raw: dict[str, Any]) -> NormalizedDocument:
        protocol = raw.get("protocolSection") or {}
        identification = protocol.get("identificationModule") or {}
        status_module = protocol.get("statusModule") or {}
        sponsors = (protocol.get("sponsorCollaboratorsModule") or {}).get("leadSponsor") or {}
        nct_id = identification.get("nctId") or ""
        title = identification.get("briefTitle") or identification.get("officialTitle") or "(trial)"
        overall = status_module.get("overallStatus") or "UNKNOWN"
        last_update = (
            (status_module.get("lastUpdatePostDateStruct") or {}).get("date")
            or (status_module.get("studyFirstPostDateStruct") or {}).get("date")
        )
        published = datetime.now(timezone.utc)
        if last_update:
            try:
                published = datetime.strptime(str(last_update), "%Y-%m-%d").replace(tzinfo=timezone.utc)
            except ValueError:
                pass
        conditions = (protocol.get("conditionsModule") or {}).get("conditions") or []
        summary = truncate(
            clean_text(
                f"Trial {nct_id} ({overall}) sponsored by {sponsors.get('name', 'unknown')}. "
                f"Conditions: {', '.join(conditions[:5]) or 'n/a'}"
            ),
            600,
        )
        return NormalizedDocument(
            external_id=f"{nct_id}:{last_update}:{overall}"[:255],
            url=f"https://clinicaltrials.gov/study/{nct_id}" if nct_id else None,
            title=f"Clinical trial update: {clean_text(title)}",
            summary=summary,
            published_at=published,
            published_at_original=last_update,
            original_timezone="UTC",
            payload={
                "nct_id": nct_id,
                "status": overall,
                "conditions": conditions[:10],
                "sponsor": sponsors.get("name"),
                "connector": self.key,
            },
        )
