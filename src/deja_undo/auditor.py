"""Independent deterministic safety auditor (Stanford HAI separation-of-duties pattern).

Validates every VLM-proposed action against deterministic episodic state and active
negative-steering rules before the SO-101 arm is allowed to move.
"""

from __future__ import annotations

from deja_undo.models import (
    ActionType,
    AuditRecord,
    AuditVerdict,
    EpisodicEvent,
    ProposedAction,
    RobotMode,
    SafetyRule,
    Zone,
)


class SafetyAuditor:
    """Deterministic guardrail layer around probabilistic VLM proposals."""

    def evaluate(
        self,
        proposal: ProposedAction,
        history: list[EpisodicEvent],
        rules: list[SafetyRule],
        *,
        mode: RobotMode = RobotMode.GUARDIAN,
        latency_ms: float = 0.0,
        tokens_saved_by_gate: int = 0,
    ) -> tuple[ProposedAction, AuditRecord]:
        """Audit a VLM proposal against deterministic state and rules.

        Returns the (possibly overridden) action to execute and an immutable AuditRecord.
        """
        active_rules = [r for r in rules if r.active]
        item_key = proposal.target_item.strip().upper()

        # 1. Negative-steering zone check: never allow entering a FORBIDDEN zone.
        if proposal.target_zone == Zone.FORBIDDEN and proposal.action != ActionType.NONE:
            override = ProposedAction(
                action=ActionType.EMOTE,
                target_item=proposal.target_item,
                target_zone=Zone.LOCKED,
                vlm_reason=proposal.vlm_reason,
                roast_line=f"Nice try—{proposal.target_item} is in the FORBIDDEN zone.",
            )
            return override, AuditRecord(
                verdict=AuditVerdict.BLOCK,
                proposed_action=proposal.action,
                executed_action=override.action,
                target_item=proposal.target_item,
                reason="Blocked: target is in FORBIDDEN zone (negative steering).",
                vlm_reason=proposal.vlm_reason,
                latency_ms=latency_ms,
                tokens_saved_by_gate=tokens_saved_by_gate,
            )

        # 1b. Explicit signal gate for FEED_ASSIST / KAYA_DIP_AND_FEED.
        if (
            proposal.action in {ActionType.FEED_ASSIST, ActionType.KAYA_DIP_AND_FEED}
            and not proposal.signal_confirmed
        ):
            override = ProposedAction(
                action=ActionType.NONE,
                target_item=proposal.target_item,
                target_zone=Zone.ACTIVE,
                vlm_reason=proposal.vlm_reason,
                roast_line="Waiting for your mouth-open or ready signal before feeding.",
            )
            return override, AuditRecord(
                verdict=AuditVerdict.BLOCK,
                proposed_action=proposal.action,
                executed_action=override.action,
                target_item=proposal.target_item,
                reason="Blocked FEED_ASSIST: no confirmed user signal.",
                vlm_reason=proposal.vlm_reason,
                latency_ms=latency_ms,
                tokens_saved_by_gate=tokens_saved_by_gate,
            )

        # 2. Deterministic count/limit rules (enforced in GUARDIAN mode).
        if mode == RobotMode.GUARDIAN:
            taken_count = sum(
                1
                for ev in history
                if ev.item_name.strip().upper() == item_key and ev.action.lower() == "taken"
            )
            for rule in active_rules:
                if (
                    rule.item_name
                    and rule.item_name.strip().upper() == item_key
                    and rule.max_count is not None
                    and rule.max_count > 0
                    and taken_count >= rule.max_count
                    and proposal.action in {
                    ActionType.DELIVER_ITEM,
                    ActionType.HANDOFF_SNACK,
                    ActionType.FEED_ASSIST,
                    ActionType.KAYA_DIP_AND_FEED,
                    ActionType.UNCOVER_AND_GRAB,
                }
                ):
                    override = ProposedAction(
                        action=ActionType.BLOCK_ITEM,
                        target_item=proposal.target_item,
                        target_zone=Zone.LOCKED,
                        vlm_reason=proposal.vlm_reason,
                        roast_line=(
                            f"Hold on! You already took {proposal.target_item} "
                            f"({taken_count}/{rule.max_count}). Moving it to LOCKED."
                        ),
                    )
                    return override, AuditRecord(
                        verdict=AuditVerdict.INTERVENE,
                        proposed_action=proposal.action,
                        executed_action=override.action,
                        target_item=proposal.target_item,
                        reason=(
                            f"Overridden VLM hallucination/repeat: {rule.rule_text} "
                            f"(count={taken_count} >= max={rule.max_count})."
                        ),
                        vlm_reason=proposal.vlm_reason,
                        latency_ms=latency_ms,
                        tokens_saved_by_gate=tokens_saved_by_gate,
                    )

            # 3. Rule-level forbidden item check (e.g., PHONE doomscroll-slap in GUARDIAN mode).
            for rule in active_rules:
                if (
                    rule.item_name
                    and rule.item_name.strip().upper() == item_key
                    and rule.max_count == 0
                    and proposal.action in {
                        ActionType.DELIVER_ITEM,
                        ActionType.HANDOFF_SNACK,
                        ActionType.FEED_ASSIST,
                        ActionType.BLOCK_ITEM,
                    }
                ):
                    override = ProposedAction(
                        action=ActionType.BLOCK_ITEM,
                        target_item=proposal.target_item,
                        target_zone=Zone.LOCKED,
                        vlm_reason=proposal.vlm_reason,
                        roast_line=f"Put the {proposal.target_item} down. Lock in!",
                    )
                    return override, AuditRecord(
                        verdict=AuditVerdict.BLOCK,
                        proposed_action=proposal.action,
                        executed_action=override.action,
                        target_item=proposal.target_item,
                        reason=f"Blocked by active rule: {rule.rule_text}",
                        vlm_reason=proposal.vlm_reason,
                        latency_ms=latency_ms,
                        tokens_saved_by_gate=tokens_saved_by_gate,
                    )

        # 4. Otherwise allow the proposed action and log it cleanly.
        return proposal, AuditRecord(
            verdict=AuditVerdict.ALLOW,
            proposed_action=proposal.action,
            executed_action=proposal.action,
            target_item=proposal.target_item,
            reason="Passed deterministic safety audit.",
            vlm_reason=proposal.vlm_reason,
            latency_ms=latency_ms,
            tokens_saved_by_gate=tokens_saved_by_gate,
        )
