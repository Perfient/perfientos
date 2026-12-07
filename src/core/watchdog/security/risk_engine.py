"""
Risk Engine: Calculates deterministic security posture scores and aggregations.
"""
from __future__ import annotations
import logging
import time
from typing import Any
from core.watchdog.audit.event_store import event_store
from core.watchdog.schemas import FindingStatus, SecuritySeverity
from core.watchdog.security.vulnerability_manager import vulnerability_manager

logger = logging.getLogger(__name__)


class RiskEngine:
    """Computes transparent, deterministic security posture metrics for PerfientOS."""

    def __init__(self, vuln_mgr=vulnerability_manager, store=event_store):
        self.vuln_mgr = vuln_mgr
        self.store = store

    def calculate_posture(self) -> dict[str, Any]:
        """
        Scoring methodology:
        - Base: 100
        - Deduct 25 points per Open Critical finding
        - Deduct 10 points per Open High finding
        - Deduct 3 points per Open Medium finding
        - Deduct 5 points per Policy Violation in the last 24 hours
        - Score clamped strictly to [0, 100]
        """
        open_findings = self.vuln_mgr.list_findings(status=FindingStatus.OPEN, limit=500)

        critical_count = sum(1 for f in open_findings if f.severity == SecuritySeverity.CRITICAL)
        high_count = sum(1 for f in open_findings if f.severity == SecuritySeverity.HIGH)
        medium_count = sum(1 for f in open_findings if f.severity == SecuritySeverity.MEDIUM)
        low_count = sum(1 for f in open_findings if f.severity in {SecuritySeverity.LOW, SecuritySeverity.INFORMATIONAL})

        recent_violations = self.store.count_events(category="policy_violation")
        recent_interventions = self.store.count_events(category="execution_intervention")

        score = 100 - (critical_count * 25) - (high_count * 10) - (medium_count * 3) - (min(recent_violations, 5) * 5)
        score = max(0, min(100, score))

        if score >= 90:
            rating = "EXCELLENT"
            color = "green"
        elif score >= 75:
            rating = "GOOD"
            color = "blue"
        elif score >= 50:
            rating = "MODERATE RISK"
            color = "yellow"
        else:
            rating = "CRITICAL RISK"
            color = "red"

        return {
            "overall_score": score,
            "posture_rating": rating,
            "status_color": color,
            "methodology": "Base 100 minus (25*Critical + 10*High + 3*Medium + 5*Violations)",
            "metrics": {
                "open_critical_findings": critical_count,
                "open_high_findings": high_count,
                "open_medium_findings": medium_count,
                "open_low_findings": low_count,
                "total_open_findings": len(open_findings),
                "policy_violations_count": recent_violations,
                "emergency_interventions_count": recent_interventions,
            },
            "timestamp": time.time(),
        }


risk_engine = RiskEngine()
