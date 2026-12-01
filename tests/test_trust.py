from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import trust
from trust import TrustLevel, apply_trust, evaluate_movement, validate_state

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
ALLOW = {"decision": "ALLOW", "reasons": ["All mandatory authorization checks passed"], "obligations": []}


def state(level, days=30, **extra):
    value = {"level": level, "max_level": 4, "auto_promote_max": 2,
             "level_since": NOW - timedelta(days=days), "policy": {}}
    value.update(extra)
    return value


def metrics(runs=500, successes=None, errors=0, violations=0, drifting=False):
    return {"runs": runs, "successes": runs - errors if successes is None else successes,
            "errors": errors, "violations": violations, "drifting": drifting}


class ApplyTrustTests(unittest.TestCase):
    def test_observe_blocks_everything(self):
        result = apply_trust(TrustLevel.OBSERVE, ALLOW, {"action": "x"})
        self.assertEqual(result["decision"], "BLOCK")
        self.assertTrue(result["trust"]["changed_decision"])

    def test_observe_ignores_approval(self):
        result = apply_trust(TrustLevel.OBSERVE, ALLOW, {"action": "x", "approval": {"status": "approved"}})
        self.assertEqual(result["decision"], "BLOCK")

    def test_suggest_requires_review_until_approved(self):
        self.assertEqual(apply_trust(TrustLevel.SUGGEST, ALLOW, {"action": "x"})["decision"], "HUMAN_REVIEW")
        approved = apply_trust(TrustLevel.SUGGEST, ALLOW, {"action": "x", "approval": {"status": "approved"}})
        self.assertEqual(approved["decision"], "ALLOW")

    def test_supervised_lets_low_risk_through(self):
        low = apply_trust(TrustLevel.SUPERVISED, ALLOW, {"action": "x"}, {"risk": "low"})
        self.assertEqual(low["decision"], "ALLOW")
        medium = apply_trust(TrustLevel.SUPERVISED, ALLOW, {"action": "x"}, {"risk": "medium"})
        self.assertEqual(medium["decision"], "HUMAN_REVIEW")

    def test_money_is_high_risk_by_default(self):
        result = apply_trust(TrustLevel.SUPERVISED, ALLOW, {"action": "refund", "financial_impact": 20})
        self.assertEqual(result["trust"]["risk"], "high")
        self.assertEqual(result["decision"], "HUMAN_REVIEW")

    def test_bounded_adds_review_obligation(self):
        result = apply_trust(TrustLevel.BOUNDED, ALLOW, {"action": "x"})
        self.assertEqual(result["decision"], "ALLOW_WITH_LIMITS")
        self.assertIn(trust.DEFAULT_POLICY["bounded_review_obligation"], result["obligations"])

    def test_autonomous_leaves_authority_alone(self):
        result = apply_trust(TrustLevel.AUTONOMOUS, ALLOW, {"action": "x"})
        self.assertEqual(result["decision"], "ALLOW")
        self.assertFalse(result["trust"]["changed_decision"])

    def test_trust_never_loosens_a_block(self):
        blocked = {"decision": "BLOCK", "reasons": ["Action is explicitly prohibited"], "obligations": []}
        for level in TrustLevel:
            self.assertEqual(apply_trust(level, blocked, {"action": "x"})["decision"], "BLOCK")


class MovementTests(unittest.TestCase):
    def test_promotes_automatically_up_to_auto_max(self):
        move = evaluate_movement(state(1), metrics(), NOW)
        self.assertEqual((move["action"], move["to_level"], move["automatic"]), ("promote", 2, True))

    def test_promotion_past_auto_max_needs_a_human(self):
        move = evaluate_movement(state(2), metrics(), NOW)
        self.assertEqual(move["action"], "promote")
        self.assertFalse(move["automatic"])
        self.assertTrue(move["needs_human"])

    def test_holds_without_enough_evidence(self):
        move = evaluate_movement(state(0, days=0.1), metrics(runs=5), NOW)
        self.assertEqual(move["action"], "hold")
        self.assertTrue(any(not item["met"] for item in move["progress"]))

    def test_never_exceeds_ceiling(self):
        move = evaluate_movement(state(2, max_level=2), metrics(), NOW)
        self.assertEqual(move["action"], "hold")

    def test_violation_demotes_one_rung(self):
        move = evaluate_movement(state(3), metrics(violations=1), NOW)
        self.assertEqual((move["action"], move["to_level"], move["automatic"]), ("demote", 2, True))

    def test_error_spike_demotes(self):
        move = evaluate_movement(state(4), metrics(runs=40, errors=10), NOW)
        self.assertEqual(move["action"], "demote")

    def test_drift_demotes(self):
        move = evaluate_movement(state(2), metrics(drifting=True), NOW)
        self.assertEqual(move["action"], "demote")

    def test_observe_cannot_go_lower(self):
        move = evaluate_movement(state(0), metrics(violations=3), NOW)
        self.assertNotEqual(move["action"], "demote")

    def test_policy_overrides_merge(self):
        move = evaluate_movement(state(0, policy={"promotion": {"0": {"min_runs": 1000}}}), metrics(), NOW)
        self.assertEqual(move["action"], "hold")

    def test_explanation_is_plain_english(self):
        move = evaluate_movement(state(3), metrics(violations=1), NOW)
        sentence = trust.explain(move, "Refund agent")
        self.assertTrue(sentence.startswith("Refund agent moved down from Bounded to Supervised"))

    def test_validate_state(self):
        self.assertEqual(validate_state({"level": 2, "max_level": 3}), [])
        self.assertTrue(validate_state({"level": 4, "max_level": 2}))
        self.assertTrue(validate_state({"level": 9}))


if __name__ == "__main__":
    unittest.main()
