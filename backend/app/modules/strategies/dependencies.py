"""Data inputs and outputs of the resolved policy, independent of traversal order."""

from pydantic import BaseModel

from app.engine.dsl import (
    ActionType,
    ExpressionRuleDefinition,
    RuleDefinition,
    collect_condition_fields,
)
from app.engine.executor import ExecutablePlan
from app.engine.expression import ast_from_json, collect_expression_fields
from app.engine.features import DERIVED_INPUTS
from app.modules.strategies.plan_builder import plan_fingerprint


class RuleReference(BaseModel):
    rule_code: str
    version: int


class NodeDependencies(BaseModel):
    reference_code: str | None
    reference_version: int | None
    input_paths: list[str]
    output_paths: list[str]
    rules: list[RuleReference]


class PolicyDependencies(BaseModel):
    policy_fingerprint: str
    policy_source: str
    nodes: dict[str, NodeDependencies]


def describe_dependencies(plan: ExecutablePlan, *, source: str) -> PolicyDependencies:
    nodes: dict[str, NodeDependencies] = {}
    for key, node in plan.nodes.items():
        reads = set(node.config.get("required_fields", []))
        writes: set[str] = set()
        if node.condition is not None:
            reads.update(collect_condition_fields(node.condition))
        for calculation in node.config.get("calculations", []):
            reads.update(DERIVED_INPUTS.get(calculation, ()))
            writes.add(calculation)
        if node.scorecard:
            reads.update([node.scorecard.score_field, node.scorecard.model_version_field])
            writes.update(["score.value", "score.risk_grade"])
            if node.scorecard.missing_score_decision is not None:
                writes.add("decision.result")
            if node.scorecard.missing_score_reason_code is not None:
                writes.add("decision.reason_codes")
        if node.decision_table:
            writes.update(["decision.result", "decision.reason_codes"])
            for row in node.decision_table.rows:
                reads.update(condition.field for condition in row.conditions)
                if row.output.approved_limit_pct_of is not None:
                    reads.add(row.output.approved_limit_pct_of.field)
                    writes.add("decision.approved_limit")
                if row.output.approved_limit is not None:
                    writes.add("decision.approved_limit")
                for slot in ("risk_grade", "approved_tenor_months", "pricing_rate"):
                    if getattr(row.output, slot) is not None:
                        writes.add(f"decision.{slot}")
        for rule in node.rules:
            definition = rule.definition
            if isinstance(definition, ExpressionRuleDefinition):
                reads.update(collect_expression_fields(ast_from_json(definition.expression_ast)))
                writes.add(definition.output_target)
                continue
            if isinstance(definition, RuleDefinition):
                reads.update(collect_condition_fields(definition.condition))
                actions = [definition.action]
            else:
                for branch in definition.branches:
                    reads.update(collect_condition_fields(branch.when))
                actions = [action for branch in definition.branches for action in branch.then]
                actions.extend(definition.default or [])
            for action in actions:
                if action.expression_ast:
                    reads.update(collect_expression_fields(ast_from_json(action.expression_ast)))
                if action.target:
                    writes.add(action.target)
                if action.decision or action.type is ActionType.ROUTE_MANUAL_REVIEW:
                    writes.add("decision.result")
                if action.reason_code:
                    writes.add("decision.reason_codes")
        nodes[key] = NodeDependencies(
            reference_code=node.reference_code,
            reference_version=node.reference_version,
            input_paths=sorted(reads),
            output_paths=sorted(writes),
            rules=[
                RuleReference(rule_code=rule.rule_code, version=rule.version) for rule in node.rules
            ],
        )
    return PolicyDependencies(
        policy_fingerprint=plan_fingerprint(plan), policy_source=source, nodes=nodes
    )
