import { describe, expect, it } from 'vitest';
import type { StrategyGraph, TraceStep } from '$lib/api/types';
import { firstDifferentStep, graphChanges, knownInputs } from './evidence';

const graph: StrategyGraph = {
	nodes: [
		{
			node_key: 'limit',
			node_type: 'CALCULATION',
			name: 'Loan ratios',
			reference_code: null,
			on_error: 'MANUAL_REVIEW',
			config: { calculations: ['loan.ltv', 'affordability.dti'] },
			position: { x: 0, y: 0 }
		}
	],
	edges: []
};

describe('strategy evidence', () => {
	it('classifies a position change separately from execution logic', () => {
		const change = structuredClone(graph);
		change.nodes[0].position.x = 10;
		expect(graphChanges(graph, change)).toEqual([
			{ key: 'limit', label: 'Loan ratios', kind: 'Position' }
		]);
		change.nodes[0].config.calculations = ['loan.ltv'];
		expect(graphChanges(graph, change)[0].kind).toBe('Logic · Position');
	});

	it('resolves the built-in dependencies required for calculating affordability', () => {
		expect(knownInputs(graph.nodes[0])).toEqual([
			'loan.requested_amount',
			'vehicle.appraisal_value',
			'applicant.monthly_income',
			'applicant.existing_monthly_obligation',
			'affordability.estimated_installment'
		]);
	});

	it('ignores duration when finding the first changed result', () => {
		const original: TraceStep = {
			order: 1,
			node_key: 'limit',
			name: 'Loan ratios',
			type: 'CALCULATION',
			reference_code: null,
			reference_version: null,
			status: 'PASSED',
			duration_ms: 1
		};
		const same = { ...original, duration_ms: 8 };
		const different = { ...same, status: 'FAILED' };
		expect(firstDifferentStep([original], [same])).toBeUndefined();
		expect(firstDifferentStep([original], [different])).toEqual(different);
	});
});
