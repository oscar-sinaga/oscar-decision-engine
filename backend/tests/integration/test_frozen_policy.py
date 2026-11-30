import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import AsyncClient

from app.engine.executor import ExecutablePlan, NodePlan, run_strategy
from app.shared.domain.enums import NodeType
from tests.conftest import login
from tests.integration.test_decision_runtime import lease_back_motor_payload, submit


@pytest.mark.parametrize(
    "change",
    [
        {"applicant": {"monthly_income": 0}},
        {"loan": {"requested_tenor_months": 0}},
        {"loan": {"requested_tenor_months": 0.5}},
    ],
)
async def test_motor_without_dti_goes_to_review(
    db_client: AsyncClient, change: dict[str, Any]
) -> None:
    response = await submit(db_client, lease_back_motor_payload(**change))
    assert response.status_code == 201, response.text
    decision = response.json()
    assert decision["decision"] == "MANUAL_REVIEW"
    assert decision["approved_limit"] is None
    assert decision["manual_review_case_id"]
    headers = await login(db_client, "riskmanager")
    trace = await db_client.get(f"/v1/decisions/{decision['decision_id']}/trace", headers=headers)
    assert trace.status_code == 200
    assert trace.json()["errors"][0]["feature"] == "affordability.dti"


async def test_activation_freezes_table_and_replay_survives_rollback(
    db_client: AsyncClient,
) -> None:
    analyst = await login(db_client, "riskanalyst")
    manager = await login(db_client, "riskmanager")
    los = await login(db_client, "los-client")
    segment = "FROZEN_" + uuid.uuid4().hex[:12].upper()
    table_path = "/v1/decision-tables"

    def table_config(decision: str) -> dict[str, Any]:
        return {"rows": [{"conditions": [], "output": {"decision": decision}}]}

    async def publish_table(path: str) -> None:
        response = await db_client.post(path + "/submit-approval", headers=analyst)
        assert response.status_code == 200, response.text
        response = await db_client.post(
            path + "/activate", headers=manager, json={"reason": "Test"}
        )
        assert response.status_code == 200, response.text

    created = await db_client.post(
        table_path,
        headers=analyst,
        json={"code": segment, "name": "Frozen policy test", "config": table_config("APPROVE")},
    )
    assert created.status_code == 201, created.text
    table = created.json()
    table_path += f"/{table['id']}/versions"
    await publish_table(table_path + f"/{table['versions'][0]['id']}")

    created = await db_client.post(
        "/v1/strategies",
        headers=analyst,
        json={
            "strategy_code": segment,
            "name": "Frozen test",
            "product_type": "TOP_UP",
            "segment": segment,
        },
    )
    assert created.status_code == 201, created.text
    strategy_path = f"/v1/strategies/{created.json()['id']}/versions"
    payload = {"application_id": segment, "product_type": "TOP_UP", "segment": segment}

    async def activate(expected: str) -> dict[str, Any]:
        response = await db_client.post(
            strategy_path,
            headers=analyst,
            json={"steps": [{"order": 1, "type": "DECISION_TABLE", "reference_code": segment}]},
        )
        assert response.status_code == 201, response.text
        version_id = response.json()["id"]
        path = strategy_path + "/" + version_id
        simulation = await db_client.post(
            "/v1/simulations/single",
            headers=analyst,
            json={
                "application_payload": payload,
                "strategy_version_id": version_id,
                "expected": {"decision": expected},
            },
        )
        assert simulation.status_code == 201, simulation.text
        response = await db_client.post(
            path + "/submit-approval",
            headers=analyst,
            json={"simulation_id": simulation.json()["simulation_id"]},
        )
        assert response.status_code == 200, response.text
        response = await db_client.post(
            path + "/activate", headers=manager, json={"reason": "Test"}
        )
        assert response.status_code == 200, response.text
        result: dict[str, Any] = response.json()
        return result

    first = await activate("APPROVE")
    original = (await db_client.post("/v1/decisions", headers=los, json=payload)).json()
    assert original["decision"] == "APPROVE"

    second_table = await db_client.post(
        table_path, headers=analyst, json={"config": table_config("REJECT")}
    )
    assert second_table.status_code == 201, second_table.text
    await publish_table(table_path + f"/{second_table.json()['id']}")

    response = await db_client.post("/v1/decisions", headers=los, json=payload)
    assert response.status_code == 201, response.text
    assert response.json()["decision"] == "APPROVE"
    dependency_response = await db_client.get(
        f"{strategy_path}/{first['id']}/dependencies", headers=analyst
    )
    assert dependency_response.status_code == 200, dependency_response.text
    dependencies = dependency_response.json()
    assert dependencies["policy_fingerprint"] == first["policy_fingerprint"]
    assert dependencies["nodes"]["n1"]["reference_version"] == 1

    await activate("REJECT")
    assert (await db_client.post("/v1/decisions", headers=los, json=payload)).json()[
        "decision"
    ] == "REJECT"
    replay = await db_client.post(
        f"/v1/decisions/{original['decision_id']}/replay", headers=manager
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["matches"] is True
    assert replay.json()["policy_fingerprint"] == first["policy_fingerprint"]

    rollback = await db_client.post(
        f"{strategy_path}/{first['id']}/rollback", headers=manager, json={"reason": "Test"}
    )
    assert rollback.status_code == 200, rollback.text
    assert (await db_client.post("/v1/decisions", headers=los, json=payload)).json()[
        "decision"
    ] == "APPROVE"


async def test_replay_requires_original_if_governed_inputs_were_masked(
    db_client: AsyncClient,
) -> None:
    payload = lease_back_motor_payload()
    original = await submit(db_client, payload)
    assert original.status_code == 201, original.text
    path = f"/v1/decisions/{original.json()['decision_id']}/replay"
    headers = await login(db_client, "riskmanager")
    masked = await db_client.post(path, headers=headers)
    assert masked.status_code == 422
    replay = await db_client.post(path, headers=headers, json=payload)
    assert replay.status_code == 200, replay.text
    assert replay.json()["matches"] is True


@pytest.mark.parametrize("field", ["vehicle.appraisal_typo", "vehicle.brand"])
async def test_limit_formula_requires_known_numeric_feature(
    db_client: AsyncClient, field: str
) -> None:
    analyst = await login(db_client, "riskanalyst")
    response = await db_client.post(
        "/v1/decision-tables",
        headers=analyst,
        json={
            "code": "FORMULA_" + uuid.uuid4().hex[:12].upper(),
            "name": "Invalid limit formula",
            "config": {
                "rows": [
                    {
                        "conditions": [],
                        "output": {
                            "decision": "APPROVE",
                            "approved_limit_pct_of": {"field": field, "pct": 0.8},
                        },
                    }
                ],
            },
        },
    )
    assert response.status_code == 422, response.text
    errors = response.json()["error"]["details"]
    assert errors[0]["field"] == "rows.0.output.approved_limit_pct_of.field"


def test_age_uses_explicit_reference_time() -> None:
    plan = ExecutablePlan(
        strategy_code="AGE",
        strategy_version=1,
        strategy_version_id="AGE1",
        product_type="TOP_UP",
        segment="DEFAULT",
        nodes={
            "start": NodePlan(node_key="start", node_type=NodeType.START, name="Start"),
            "age": NodePlan(
                node_key="age",
                node_type=NodeType.CALCULATION,
                name="Age",
                config={"calculations": ["vehicle.age_years"]},
            ),
        },
        edges={"start": {None: "age"}},
    )
    payload = {"vehicle": {"year": 2018}}
    original_time = datetime(2026, 12, 31, 23, 59, tzinfo=UTC)
    forward_time = datetime(2027, 1, 1, tzinfo=UTC)
    assert run_strategy(plan, payload, as_of=original_time).feature_values["vehicle.age_years"] == 8
    assert run_strategy(plan, payload, as_of=forward_time).feature_values["vehicle.age_years"] == 9
