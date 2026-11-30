"""Freeze active policies at cutover and record replay evidence."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from alembic import op

revision = "1c0b883992be"
down_revision = "d7a4c192e605"
branch_labels = None
depends_on = None


async def _freeze_active_strategies(connection: AsyncConnection) -> None:
    import app.models  # noqa: F401
    from app.modules.strategies.models import StrategyVersion
    from app.modules.strategies.plan_builder import freeze_strategy_policy
    from app.shared.domain.enums import ConfigStatus

    async with AsyncSession(bind=connection) as session:
        versions = (
            await session.scalars(
                sa.select(StrategyVersion)
                .where(StrategyVersion.status == ConfigStatus.ACTIVE)
                .order_by(StrategyVersion.id)
            )
        ).all()
        for version in versions:
            await freeze_strategy_policy(session, version, source="migration")
        await session.flush()


def upgrade() -> None:
    if op.get_context().as_sql:
        raise RuntimeError("Policy snapshot backfill requires an online Alembic upgrade")
    op.add_column(
        "strategy_versions", sa.Column("policy_snapshot", postgresql.JSONB(), nullable=True)
    )
    op.add_column(
        "decision_traces", sa.Column("replay_evidence", postgresql.JSONB(), nullable=True)
    )

    # Correct the exact stock demo policy. Customized graphs require review by their owner.
    op.execute(
        """
        UPDATE strategy_nodes AS node
        SET on_error = 'MANUAL_REVIEW',
            config_json = node.config_json ||
                '{"required_results":["affordability.dti","loan.ltv","vehicle.age_years"]}'::jsonb
        FROM strategy_versions AS version
        JOIN strategies AS strategy ON strategy.id = version.strategy_id
        WHERE node.strategy_version_id = version.id
          AND strategy.strategy_code = 'LEASEBACK_MOTOR'
          AND strategy.product_type = 'MOTOR_LEASEBACK' AND strategy.segment = 'DEFAULT'
          AND version.version = 1 AND version.status = 'ACTIVE'
          AND version.version_note = 'Initial MVP strategy'
          AND node.node_key = 'n2' AND node.node_type = 'CALCULATION'
          AND node.name = 'Derived Features'
          AND node.on_error = 'FAIL'
          AND node.config_json = '{"calculations":["vehicle.age_years","loan.ltv",
              "affordability.estimated_installment","affordability.dti"]}'::jsonb
        """
    )
    op.run_async(_freeze_active_strategies)
    op.execute(
        """
        CREATE FUNCTION oscar_prevent_policy_snapshot_changes() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.policy_snapshot IS NOT NULL AND
               (TG_OP = 'DELETE' OR OLD.policy_snapshot IS DISTINCT FROM NEW.policy_snapshot)
            THEN
                RAISE EXCEPTION 'Published policy snapshots are immutable';
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER oscar_policy_snapshot_immutable
        BEFORE UPDATE OR DELETE ON strategy_versions
        FOR EACH ROW EXECUTE FUNCTION oscar_prevent_policy_snapshot_changes()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER oscar_policy_snapshot_immutable ON strategy_versions")
    op.execute("DROP FUNCTION oscar_prevent_policy_snapshot_changes()")
    op.drop_column("decision_traces", "replay_evidence")
    op.drop_column("strategy_versions", "policy_snapshot")
