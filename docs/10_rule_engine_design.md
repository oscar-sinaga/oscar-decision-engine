# 10 — Rule Engine Design

## 1. Goal

MVP rule engine should allow credit policy rules to be configured, versioned, tested, executed, and audited without hardcoding in backend code.

## 2. IDX iDecision Inspiration

IDX iDecision screenshot shows a rule editor with `Formatted SQL`, `Free SQL`, `CASE WHEN`, grouped conditions, and generated SQL preview. This is powerful but risky if copied directly.

OSCAR MVP should take the safer principle:

- business-friendly condition builder,
- controlled feature/operator registry,
- generated JSON/DSL,
- no raw SQL for normal business user,
- simulation before activation,
- versioning and audit.

## 3. MVP Rule DSL

```json
{
  "condition": {
    "all": [
      {"field": "vehicle.age_years", "operator": ">", "value": 8},
      {"field": "vehicle.type", "operator": "=", "value": "MOTOR"}
    ]
  },
  "action": {
    "decision": "MANUAL_REVIEW",
    "reason_code": "VEHICLE_AGE_ABOVE_POLICY"
  }
}
```

## 4. Supported Logical Operators

| Operator | Meaning |
|---|---|
| `all` | AND group |
| `any` | OR group |
| `not` | Negation, optional for MVP |

## 5. Supported Comparison Operators

| Operator | Example |
|---|---|
| `=` | employment_type = EMPLOYEE |
| `!=` | collectability != CURRENT |
| `>` | dti > 0.4 |
| `>=` | age >= 21 |
| `<` | ltv < 0.85 |
| `<=` | vehicle_age <= 8 |
| `in` | product_type in [MOTOR_LEASEBACK, CAR_LEASEBACK] |
| `not_in` | area not_in [BLACKLISTED_AREA] |
| `exists` | bureau.max_dpd_12m exists |
| `is_null` | income_verified is_null |

## 6. Action Types

| Action Type | Purpose |
|---|---|
| `SET_DECISION` | Set final/recommended decision |
| `ADD_REASON_CODE` | Add reason code |
| `SET_ATTRIBUTE` | Assign derived value |
| `ROUTE_MANUAL_REVIEW` | Create review case |
| `STOP_EXECUTION` | Stop strategy execution |
| `CONTINUE` | Continue after flagging |

## 7. Rule Examples for Multifinance

### Vehicle age rule

```json
{
  "rule_code": "VEHICLE_AGE_MAX_MOTOR",
  "condition": {
    "all": [
      {"field": "vehicle.type", "operator": "=", "value": "MOTOR"},
      {"field": "vehicle.age_years", "operator": ">", "value": 8}
    ]
  },
  "action": {
    "decision": "MANUAL_REVIEW",
    "reason_code": "VEHICLE_AGE_ABOVE_POLICY"
  }
}
```

### LTV rule

```json
{
  "rule_code": "LTV_MAX_MOTOR",
  "condition": {
    "all": [
      {"field": "loan.ltv", "operator": ">", "value": 0.85}
    ]
  },
  "action": {
    "decision": "MANUAL_REVIEW",
    "reason_code": "LTV_ABOVE_THRESHOLD"
  }
}
```

### Affordability rule

```json
{
  "rule_code": "DTI_MAX_STANDARD",
  "condition": {
    "all": [
      {"field": "affordability.dti", "operator": ">", "value": 0.45}
    ]
  },
  "action": {
    "decision": "REJECT",
    "reason_code": "HIGH_DTI"
  }
}
```

### Fraud mismatch rule

```json
{
  "rule_code": "DOCUMENT_IDENTITY_MISMATCH",
  "condition": {
    "any": [
      {"field": "fraud.identity_match", "operator": "=", "value": false},
      {"field": "fraud.document_match", "operator": "=", "value": false}
    ]
  },
  "action": {
    "decision": "FRAUD_INVESTIGATION",
    "reason_code": "APPLICATION_DATA_MISMATCH"
  }
}
```

## 8. Rule Evaluation Output

```json
{
  "rule_code": "DTI_MAX_STANDARD",
  "version": 3,
  "matched": true,
  "evaluated_conditions": [
    {
      "field": "affordability.dti",
      "operator": ">",
      "expected": 0.45,
      "actual": 0.51,
      "result": true
    }
  ],
  "action_applied": {
    "decision": "REJECT",
    "reason_code": "HIGH_DTI"
  }
}
```

## 9. Rule Governance

- Active rule is immutable.
- Editing active rule creates new draft version.
- Draft must be simulated before activation.
- Activation should require approval in Phase 2.
- All rule changes produce audit log with before/after diff.
- Rule must have owner and reason code mapping.

## 10. Why Avoid Free SQL in MVP

Risks:

- SQL injection or data leakage.
- Business user writes non-deterministic or slow queries.
- Hard to validate feature usage.
- Hard to audit business meaning.
- Hard to run safely across environments.
- Hard to port to non-SQL runtime later.

Recommended approach:

- Guided condition builder for risk users.
- Advanced expression/SQL only for admin/engineering in later phase.
- Strong validation and sandbox execution if ever allowed.

## 11. Phase 3 Rule and Flow Engine (2026-07-11)

Phase 3 keeps the original guided DSL and adds two safe, deterministic execution layers.

### Rule Model v2

A rule may contain ordered CASE WHEN branches with an optional ELSE. Each branch executes an ordered list of typed actions such as `SET_DECISION`, `ADD_REASON_CODE`, `SET_OUTPUT`, routing, and stop/continue behavior. `SET_OUTPUT` may target only active catalog features marked writable; later rules, conditions, tables, and traces can consume those outputs.

Legacy rules are normalized into the v2 runtime shape, preserving historical outcomes. Rule execution returns the matched branch, ordered actions, and output state for traceability.

### Safe expression language

The advanced authoring option is **not free SQL**. OSCAR uses a hand-written tokenizer and recursive-descent parser that produces a JSON-serializable, whitelisted AST. The interpreter has no access to Python evaluation, SQL execution, filesystem, network, time, or randomness. It enforces feature resolution, type rules, SQL-like NULL behavior, and hard limits on length, depth, nodes, CASE branches, and IN-list size. SQL-style text is generated only as a non-executable preview.

Expression authoring requires `rule.author_expression` (seeded for ADMIN). Runtime execution of an already approved expression follows the same strategy `on_error` behavior as other node failures and stores safe error classes without payload values.

### DAG strategy execution

A strategy version is a validated directed acyclic graph. Execution starts at the single START node and follows one deterministic edge at a time until END. CONDITION nodes choose labeled TRUE/FALSE edges; ordinary nodes have one outgoing edge. Rejoining branches is supported. A visit guard prevents runaway execution even if persisted data is corrupted.

The same plan builder and executor are used by production decisions and simulations. Existing linear strategies were migrated to equivalent graphs, and golden tests lock the four canonical outcomes to prevent behavioral drift.

### Decision-table engine

The table runtime remains server-side and independent from the grid UI.
`FIRST_MATCH` selects the earliest matching row. `PRIORITY` selects the
matching row with the lowest priority number and uses row order for ties.
`UNIQUE` accepts at most one match and follows the node error policy when
multiple rows match. The trace reports matching row indices in that case.
The editor presents overlap, shadowing, and bounded gaps in numeric interval
tables as advisory diagnostics. Formula inputs must reference active numeric
features. If the formula is selected and its base is unavailable or
nonpositive, execution follows the node error policy.

### Published policy packages

Activation saves the resolved executable graph, ordered rule definitions,
table and scorecard versions, and governed payload feature types. The
package fingerprint identifies this exact configuration. Later component
activations take effect in subsequently released strategy packages.
Rollback reactivates the selected package. The migration freezes strategies
that are active at cutover. Older retired strategies can be copied into a
new draft for review.

The runtime receives a time reference for calculations such as vehicle age.
Strategy simulations can supply an explicit time reference. A production
decision records its execution reference for replay. Required calculations
follow the configured node error path when a result is unavailable. The
stock Motor Leaseback policy routes invalid DTI results to manual review.
