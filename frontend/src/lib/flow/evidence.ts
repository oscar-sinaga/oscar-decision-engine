import type { StrategyGraph, StrategyGraphNode, TraceStep } from '$lib/api/types';

export function canonical(value: unknown): string {
	return (
		JSON.stringify(value, (_key, item: unknown) => {
			if (!item || typeof item !== 'object' || Array.isArray(item)) return item;
			return Object.fromEntries(Object.entries(item).sort(([a], [b]) => a.localeCompare(b)));
		}) ?? ''
	);
}

function nodeLogic(node: StrategyGraphNode) {
	return { ...node, position: undefined };
}

export function graphChanges(active: StrategyGraph, draft: StrategyGraph) {
	const before = new Map(active.nodes.map((node) => [node.node_key, node]));
	const after = new Map(draft.nodes.map((node) => [node.node_key, node]));
	const routes = (graph: StrategyGraph, key: string) =>
		graph.edges
			.filter((edge) => edge.from === key)
			.map((edge) => canonical(edge))
			.sort();
	return [...new Set([...before.keys(), ...after.keys()])].flatMap((key) => {
		const a = before.get(key);
		const b = after.get(key);
		if (!a || !b) return [{ key, label: (b ?? a)?.name || key, kind: b ? 'Added' : 'Removed' }];
		const logic = canonical(nodeLogic(a)) !== canonical(nodeLogic(b));
		const wiring = canonical(routes(active, key)) !== canonical(routes(draft, key));
		const moved = canonical(a.position) !== canonical(b.position);
		const kind = [logic && 'Logic', wiring && 'Routing', moved && 'Position'].filter(Boolean);
		return kind.length ? [{ key, label: b.name || key, kind: kind.join(' · ') }] : [];
	});
}

export function firstDifferentStep(active: TraceStep[], draft: TraceStep[]): TraceStep | undefined {
	for (const [index, step] of draft.entries()) {
		const comparable = (item: TraceStep | undefined) => {
			if (!item) return null;
			return { ...item, duration_ms: undefined };
		};
		if (canonical(comparable(active[index])) !== canonical(comparable(step))) return step;
	}
	return active.length > draft.length ? draft.at(-1) : undefined;
}

const calculationInputs: Record<string, string[]> = {
	'loan.ltv': ['loan.requested_amount', 'vehicle.appraisal_value'],
	'vehicle.age_years': ['vehicle.year', 'Decision date'],
	'affordability.estimated_installment': ['loan.requested_amount', 'loan.requested_tenor_months'],
	'affordability.dti': [
		'applicant.monthly_income',
		'applicant.existing_monthly_obligation',
		'affordability.estimated_installment'
	]
};

function conditionFields(value: unknown): string[] {
	if (!value || typeof value !== 'object') return [];
	if (Array.isArray(value)) return value.flatMap(conditionFields);
	return Object.entries(value).flatMap(([key, item]) =>
		key === 'field' && typeof item === 'string' ? [item] : conditionFields(item)
	);
}

export function knownInputs(node: StrategyGraphNode, step?: TraceStep): string[] {
	const fromConfig = Array.isArray(node.config.required_fields) ? node.config.required_fields : [];
	const calculations = Array.isArray(node.config.calculations) ? node.config.calculations : [];
	return [
		...new Set([
			...fromConfig.filter((field): field is string => typeof field === 'string'),
			...calculations.flatMap((code) => calculationInputs[String(code)] ?? []),
			...conditionFields(node.config.condition),
			...conditionFields(step?.evaluated_conditions),
			...(step?.rule_results ?? []).flatMap((rule) => conditionFields(rule.evaluated_conditions))
		])
	];
}
