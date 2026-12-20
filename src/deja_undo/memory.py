"""Supabase episodic memory + audit log store with automatic local fallback."""

from __future__ import annotations

import os
from typing import Any

from deja_undo.models import AuditRecord, EpisodicEvent, SafetyRule, Zone


class MemoryStore:
    """Stores episodic events, negative-steering rules, and safety audit records."""

    def __init__(self, url: str | None = None, key: str | None = None) -> None:
        self._url = url or os.getenv("SUPABASE_URL")
        self._key = key or os.getenv("SUPABASE_KEY")
        self._client: Any = None
        if self._url and self._key and "your-project" not in self._url:
            from supabase import create_client

            self._client = create_client(self._url, self._key)

        # Local in-memory mirror (also acts as offline fallback for tests/demos)
        self._events: list[EpisodicEvent] = []
        self._rules: list[SafetyRule] = [
            SafetyRule(
                rule_text="Max 1 MORNING DOSE (MED_A / Prop A) per session",
                item_name="MED_A",
                max_count=1,
            ),
            SafetyRule(
                rule_text="Max 1 MORNING DOSE (Prop A) per session",
                item_name="A",
                max_count=1,
            ),
            SafetyRule(
                rule_text="Max 1 EVENING DOSE (MED_B) per session",
                item_name="MED_B",
                max_count=1,
            ),
            SafetyRule(
                rule_text="CONTRAINDICATED: Never deliver ALLERGY_X",
                item_name="ALLERGY_X",
                max_count=0,
            ),
            SafetyRule(
                rule_text="Max 2 COFFEE per session",
                item_name="COFFEE",
                max_count=2,
            ),
            SafetyRule(
                rule_text="No PHONE in ACTIVE zone",
                item_name="PHONE",
                max_count=0,
            ),
            SafetyRule(
                rule_text="Max 4 KAYA_TOAST bites per session",
                item_name="KAYA_TOAST",
                max_count=4,
            ),
            SafetyRule(
                rule_text="Max 4 TUNA_SANDWICH bites per session",
                item_name="TUNA_SANDWICH",
                max_count=4,
            ),
            SafetyRule(
                rule_text="Never enter FORBIDDEN zone (hot red mug)",
                forbidden_zone=Zone.FORBIDDEN,
            ),
        ]
        self._audits: list[AuditRecord] = []

    @property
    def is_remote(self) -> bool:
        return self._client is not None

    def log_event(self, event: EpisodicEvent) -> EpisodicEvent:
        self._events.append(event)
        if self._client is not None:
            self._client.table("episodic_memory").insert(
                {
                    "item_name": event.item_name,
                    "action": event.action,
                    "location_note": event.location_zone.value,
                    "summary": event.summary,
                }
            ).execute()
        return event

    def get_events(self, limit: int = 50) -> list[EpisodicEvent]:
        if self._client is not None:
            res = (
                self._client.table("episodic_memory")
                .select("item_name,action,location_note,summary,created_at")
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
            return [
                EpisodicEvent(
                    item_name=row["item_name"],
                    action=row["action"],
                    location_zone=Zone(row.get("location_note") or "ACTIVE"),
                    summary=row["summary"],
                )
                for row in reversed(res.data or [])
            ]
        return list(self._events[-limit:])

    def get_rules(self) -> list[SafetyRule]:
        return list(self._rules)

    def add_rule(self, rule: SafetyRule) -> SafetyRule:
        self._rules.append(rule)
        if self._client is not None:
            self._client.table("safety_rules").insert(
                {"rule_text": rule.rule_text, "active": rule.active}
            ).execute()
        return rule

    def log_audit(self, record: AuditRecord) -> AuditRecord:
        self._audits.append(record)
        if self._client is not None:
            self._client.table("audit_logs").insert(
                {
                    "verdict": record.verdict.value,
                    "proposed_action": record.proposed_action.value,
                    "executed_action": record.executed_action.value,
                    "target_item": record.target_item,
                    "reason": record.reason,
                    "latency_ms": record.latency_ms,
                    "tokens_saved_by_gate": record.tokens_saved_by_gate,
                }
            ).execute()
        return record

    def get_audits(self) -> list[AuditRecord]:
        return list(self._audits)
