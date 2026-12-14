# Trust Ladder

Agents earn autonomy by proving reliability. Every enrolled agent sits on one of five rungs, and the rung caps what its authority profile may allow.

| Rung | Name | What the agent may do |
|---|---|---|
| 0 | **Observe** | Nothing executes. Proposed actions are recorded so you can see what it *would* have done. |
| 1 | **Suggest** | Every action waits for a human to approve it. |
| 2 | **Supervised** | Low-risk actions run on their own; medium- and high-risk actions wait for a human. |
| 3 | **Bounded** | Actions run within the authority profile's limits and are flagged for post-action review. |
| 4 | **Autonomous** | The authority profile alone decides. |

## The one rule that matters

**Trust can only make a decision stricter, never looser.** If the authority profile blocks an action, no rung unblocks it. The final decision is always the more restrictive of the two.

## How agents move

Agents are evaluated after every run, and on demand with `POST /api/agents/{id}/trust/evaluate`.

**Up, one rung at a time.** An agent must meet every requirement for its current rung, counted since it arrived there:

| Leaving | Runs | Success rate | Error rate | Days at rung |
|---|---|---|---|---|
| Observe | 20 | 90% | ≤ 5% | 1 |
| Suggest | 50 | 93% | ≤ 4% | 3 |
| Supervised | 100 | 95% | ≤ 3% | 7 |
| Bounded | 200 | 97% | ≤ 2% | 14 |

…plus zero policy violations and no behavioural drift reported by the Adaptive Runtime. Escalations count as success: handing work to a human is the agent doing its job.

**Automatic promotion stops at Supervised** (`auto_promote_max`, default 2). Beyond that, the agent's owner is notified that it has *earned* the next rung, and an admin signs off. Nothing ever climbs past `max_level`, the ceiling a human sets.

**Down, immediately.** One rung drops on any of:
- a policy violation (an attempt to act outside its privileges, scopes, or limits),
- an error rate above 15% (once there are at least 10 runs to judge),
- behavioural drift.

Demotions never need approval. Anyone who can operate an agent may also move it down by hand; only admins can move it up, raise its ceiling, or change its rules.

## Risk

Set `"risk": "low" | "medium" | "high"` on any privilege in the authority profile. If you don't, Cortex infers it: anything with a financial impact is **high**, everything else is **medium**. Only low-risk actions run unattended at Supervised.

## API

```
GET  /api/trust/ladder                 # the rungs and default rules
GET  /api/trust                        # fleet view, incl. promotions awaiting sign-off
GET  /api/agents/{id}/trust            # rung, progress toward the next one, history
PUT  /api/agents/{id}/trust            # enroll, or set level / max_level / auto_promote_max / policy
POST /api/agents/{id}/trust/evaluate   # check the evidence now and apply automatic moves
```

Enroll an agent at Observe:

```bash
curl -X PUT $CORTEX/api/agents/$AGENT/trust -H "Authorization: Bearer $KEY" -d '{}'
```

Every authorization response for an enrolled agent includes a `trust` block showing the rung, the action's risk, what the authority profile decided, and whether the ladder changed it. Every move is written to an immutable history with the evidence behind it.

## Tuning

Override any requirement per agent with `policy`:

```json
{"policy": {"promotion": {"2": {"min_runs": 300, "min_days": 21}},
            "demotion": {"max_error_rate": 0.10}}}
```

Agents that are not enrolled behave exactly as they did before the ladder existed.
