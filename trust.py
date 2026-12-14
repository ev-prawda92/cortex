"""
CORTEX Trust Ladder — agents earn autonomy by proving reliability.
═══════════════════════════════════════════════════════════════════

Every agent sits on one rung of a five-rung ladder. The rung sets a *ceiling*
on what the authority profile may allow: trust can only make a decision more
restrictive, never less. An agent that the authority profile blocks stays
blocked no matter how trusted it is.

    0  OBSERVE      Watch only. Proposed actions are recorded, never executed.
    1  SUGGEST      Every action waits for a human.
    2  SUPERVISED   Low-risk actions run; everything else waits for a human.
    3  BOUNDED      Actions run within the profile's limits, under post-action review.
    4  AUTONOMOUS   The authority profile alone decides.

Agents move along the ladder from evidence, not opinion:

    * Promotion needs enough runs at the current rung, a high enough success
      rate, a low enough error rate, enough time at the rung, no policy
      violations in the window, and no behavioural drift.
    * Demotion is immediate and one rung at a time when the error rate spikes,
      a policy violation appears, or the adaptive runtime reports drift.
    * Automatic promotion stops at `auto_promote_max` (SUPERVISED by default).
      Climbing higher takes a named human. Nothing climbs past `max_level`.

This module is framework-free, like authorization.py: the API layer gathers
metrics and persists state; this engine only computes.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import IntEnum
from typing import Any


class TrustLevel(IntEnum):
    OBSERVE = 0
    SUGGEST = 1
    SUPERVISED = 2
    BOUNDED = 3
    AUTONOMOUS = 4


LEVEL_INFO = {
    TrustLevel.OBSERVE: ("Observe", "Watch only. Proposed actions are recorded, never executed."),
    TrustLevel.SUGGEST: ("Suggest", "Every action waits for a human to approve it."),
    TrustLevel.SUPERVISED: ("Supervised", "Low-risk actions run on their own; everything else waits for a human."),
    TrustLevel.BOUNDED: ("Bounded", "Actions run within policy limits and are sampled for review afterwards."),
    TrustLevel.AUTONOMOUS: ("Autonomous", "The authority profile alone decides."),
}

# Ordered from least to most restrictive.
DECISION_ORDER = ["ALLOW", "ALLOW_WITH_LIMITS", "REQUEST_MORE_EVIDENCE", "HUMAN_REVIEW", "BLOCK"]

RISK_LEVELS = ("low", "medium", "high")

# Requirements to be promoted *out of* each level, keyed by the current level.
DEFAULT_POLICY: dict[str, Any] = {
    "promotion": {
        "0": {"min_runs": 20, "min_success_rate": 0.90, "max_error_rate": 0.05, "min_days": 1},
        "1": {"min_runs": 50, "min_success_rate": 0.93, "max_error_rate": 0.04, "min_days": 3},
        "2": {"min_runs": 100, "min_success_rate": 0.95, "max_error_rate": 0.03, "min_days": 7},
        "3": {"min_runs": 200, "min_success_rate": 0.97, "max_error_rate": 0.02, "min_days": 14},
    },
    "demotion": {
        "max_error_rate": 0.15,     # error rate in the window above this drops a rung
        "min_runs_for_rate": 10,    # don't judge an error rate on fewer runs than this
        "max_violations": 0,        # prohibited/out-of-bounds attempts tolerated in the window
        "demote_on_drift": True,
    },
    "bounded_review_obligation": "Sample this action for post-action human review",
}


def level_info(level: int) -> dict[str, Any]:
    lvl = TrustLevel(int(level))
    name, description = LEVEL_INFO[lvl]
    return {"level": int(lvl), "key": lvl.name.lower(), "name": name, "description": description}


def ladder() -> list[dict[str, Any]]:
    return [level_info(lvl) for lvl in TrustLevel]


def merged_policy(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Deep-merge per-agent overrides onto the default policy."""
    policy = {
        "promotion": {k: dict(v) for k, v in DEFAULT_POLICY["promotion"].items()},
        "demotion": dict(DEFAULT_POLICY["demotion"]),
        "bounded_review_obligation": DEFAULT_POLICY["bounded_review_obligation"],
    }
    for key, value in (overrides or {}).items():
        if key == "promotion" and isinstance(value, dict):
            for lvl, reqs in value.items():
                policy["promotion"].setdefault(str(lvl), {}).update(reqs or {})
        elif key == "demotion" and isinstance(value, dict):
            policy["demotion"].update(value)
        else:
            policy[key] = value
    return policy


def validate_state(state: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for field in ("level", "max_level", "auto_promote_max"):
        if field in state:
            try:
                TrustLevel(int(state[field]))
            except (ValueError, TypeError):
                errors.append(f"{field} must be an integer from 0 to 4")
    if not errors:
        level = int(state.get("level", 0))
        max_level = int(state.get("max_level", TrustLevel.AUTONOMOUS))
        if level > max_level:
            errors.append("level cannot exceed max_level")
    return errors


def _more_restrictive(a: str, b: str) -> str:
    ia = DECISION_ORDER.index(a) if a in DECISION_ORDER else len(DECISION_ORDER) - 1
    ib = DECISION_ORDER.index(b) if b in DECISION_ORDER else len(DECISION_ORDER) - 1
    return DECISION_ORDER[max(ia, ib)]


def action_risk(privilege: dict[str, Any] | None, request: dict[str, Any]) -> str:
    """Risk of one action: an explicit privilege setting wins, else inferred."""
    explicit = (privilege or {}).get("risk")
    if explicit in RISK_LEVELS:
        return explicit
    if (request.get("financial_impact") or 0) > 0:
        return "high"
    if (privilege or {}).get("max_financial_impact") is not None:
        return "high"
    return "medium"


def apply_trust(level: int, authority: dict[str, Any], request: dict[str, Any],
                privilege: dict[str, Any] | None = None,
                policy: dict[str, Any] | None = None) -> dict[str, Any]:
    """Cap an authority decision by the agent's trust level.

    Returns a new result dict with `decision`, `reasons`, `obligations` and a
    `trust` block describing what the ladder did. Never loosens a decision.
    """
    policy = merged_policy(policy)
    lvl = TrustLevel(int(level))
    decision = authority.get("decision", "BLOCK")
    reasons = list(authority.get("reasons", []))
    obligations = list(authority.get("obligations", []))
    approved = (request.get("approval") or {}).get("status") == "approved"
    risk = action_risk(privilege, request)
    imposed = None
    note = ""

    if lvl == TrustLevel.OBSERVE:
        imposed = "BLOCK"
        note = "Agent is in Observe mode: the action was recorded but not executed"
    elif lvl == TrustLevel.SUGGEST:
        if not approved:
            imposed = "HUMAN_REVIEW"
            note = "Agent is at Suggest: every action needs a human's approval"
    elif lvl == TrustLevel.SUPERVISED:
        if risk != "low" and not approved:
            imposed = "HUMAN_REVIEW"
            note = f"Agent is Supervised: {risk}-risk actions need a human's approval"
    elif lvl == TrustLevel.BOUNDED:
        if decision == "ALLOW":
            imposed = "ALLOW_WITH_LIMITS"
            note = "Agent is Bounded: the action runs under post-action review"

    final = decision
    if imposed:
        final = _more_restrictive(decision, imposed)
    changed = final != decision
    if changed:
        reasons.append(note)
        if final == "HUMAN_REVIEW":
            obligations.append("Obtain approval from an authorized reviewer")
        if final == "ALLOW_WITH_LIMITS":
            obligations.append(policy["bounded_review_obligation"])

    return {
        "decision": final,
        "reasons": reasons,
        "obligations": obligations,
        "trust": {
            **level_info(lvl),
            "risk": risk,
            "authority_decision": decision,
            "changed_decision": changed,
            "note": note if changed else "",
        },
    }


def _days_between(start: datetime | None, now: datetime) -> float:
    if not start:
        return 0.0
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    return max(0.0, (now - start).total_seconds() / 86400)


def evaluate_movement(state: dict[str, Any], metrics: dict[str, Any],
                      now: datetime | None = None) -> dict[str, Any]:
    """Decide whether an agent should move up, down, or stay.

    state:   {level, max_level, auto_promote_max, level_since, policy}
    metrics: {runs, successes, errors, violations, drifting}, all counted
             since `level_since`.

    Returns {action: promote|demote|hold, from_level, to_level, automatic,
             needs_human, reasons, progress}.
    """
    now = now or datetime.now(timezone.utc)
    policy = merged_policy(state.get("policy"))
    level = int(state.get("level", 0))
    max_level = int(state.get("max_level", TrustLevel.AUTONOMOUS))
    auto_max = int(state.get("auto_promote_max", TrustLevel.SUPERVISED))

    runs = int(metrics.get("runs", 0))
    successes = int(metrics.get("successes", 0))
    errors = int(metrics.get("errors", 0))
    violations = int(metrics.get("violations", 0))
    drifting = bool(metrics.get("drifting", False))
    success_rate = successes / runs if runs else 0.0
    error_rate = errors / runs if runs else 0.0
    days = _days_between(state.get("level_since"), now)

    base = {"from_level": level, "metrics": {
        "runs": runs, "success_rate": round(success_rate, 4),
        "error_rate": round(error_rate, 4), "violations": violations,
        "drifting": drifting, "days_at_level": round(days, 2),
    }}

    # ── Demotion first: safety beats progress.
    demotion = policy["demotion"]
    down_reasons: list[str] = []
    if violations > int(demotion["max_violations"]):
        down_reasons.append(f"{violations} out-of-bounds action attempt(s) since reaching this level")
    if runs >= int(demotion["min_runs_for_rate"]) and error_rate > float(demotion["max_error_rate"]):
        down_reasons.append(f"Error rate {error_rate:.0%} is above the {float(demotion['max_error_rate']):.0%} limit")
    if drifting and demotion.get("demote_on_drift", True):
        down_reasons.append("Behaviour has drifted from this agent's normal pattern")
    if down_reasons and level > TrustLevel.OBSERVE:
        return {**base, "action": "demote", "to_level": level - 1, "automatic": True,
                "needs_human": False, "reasons": down_reasons, "progress": []}

    # ── Promotion.
    if level >= max_level:
        return {**base, "action": "hold", "to_level": level, "automatic": False,
                "needs_human": False, "reasons": [f"Already at the ceiling a human set ({level_info(max_level)['name']})"],
                "progress": []}

    reqs = policy["promotion"].get(str(level), {})
    checks = [
        ("runs", runs, int(reqs.get("min_runs", 0)), runs >= int(reqs.get("min_runs", 0)),
         f"{runs} of {int(reqs.get('min_runs', 0))} runs"),
        ("success_rate", success_rate, float(reqs.get("min_success_rate", 0)),
         runs > 0 and success_rate >= float(reqs.get("min_success_rate", 0)),
         f"{success_rate:.0%} success (needs {float(reqs.get('min_success_rate', 0)):.0%})"),
        ("error_rate", error_rate, float(reqs.get("max_error_rate", 1)),
         error_rate <= float(reqs.get("max_error_rate", 1)),
         f"{error_rate:.0%} errors (limit {float(reqs.get('max_error_rate', 1)):.0%})"),
        ("days", days, float(reqs.get("min_days", 0)), days >= float(reqs.get("min_days", 0)),
         f"{days:.1f} of {float(reqs.get('min_days', 0)):g} days at this level"),
        ("violations", violations, 0, violations == 0, f"{violations} violations"),
        ("drift", int(drifting), 0, not drifting, "no drift" if not drifting else "drifting"),
    ]
    progress = [{"check": name, "value": round(value, 4) if isinstance(value, float) else value,
                 "required": required, "met": met, "summary": summary}
                for name, value, required, met, summary in checks]
    if all(item["met"] for item in progress):
        to_level = level + 1
        automatic = to_level <= auto_max
        reasons = [f"Met every requirement to leave {level_info(level)['name']}"]
        if not automatic:
            reasons.append(f"Moving to {level_info(to_level)['name']} needs a human's sign-off")
        return {**base, "action": "promote", "to_level": to_level, "automatic": automatic,
                "needs_human": not automatic, "reasons": reasons, "progress": progress}

    missing = [item["summary"] for item in progress if not item["met"]]
    return {**base, "action": "hold", "to_level": level, "automatic": False, "needs_human": False,
            "reasons": ["Not yet eligible: " + "; ".join(missing)], "progress": progress}


def explain(movement: dict[str, Any], agent_name: str = "This agent") -> str:
    """One plain-English sentence for notifications and the weekly brief."""
    frm = level_info(movement["from_level"])["name"]
    to = level_info(movement["to_level"])["name"]
    why = "; ".join(movement.get("reasons", []))
    if movement["action"] == "demote":
        return f"{agent_name} moved down from {frm} to {to}: {why}."
    if movement["action"] == "promote" and movement.get("needs_human"):
        return f"{agent_name} has earned {to} and is waiting for your sign-off."
    if movement["action"] == "promote":
        return f"{agent_name} moved up from {frm} to {to}: {why}."
    return f"{agent_name} stays at {frm}. {why}."
