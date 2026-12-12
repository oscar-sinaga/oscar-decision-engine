import { describe, it, expect } from 'vitest';
import {
	validateRows,
	caseKey,
	adjusted,
	expectations,
	csvRows,
	loadCases,
	saveCases,
	type Scenarios
} from './batch';
const rows = validateRows([
	{ application_id: 'A', loan: { requested_amount: 200 } },
	{ application_id: 'B', loan: { requested_amount: 300 } }
]);
const scenario: Scenarios = {
	[caseKey(rows[0])]: { decision: 'REJECT', scenarioType: 'NEGATIVE' }
};
describe('batch populations', () => {
	it('keeps the correct case across reorder and drops stale expectations', () => {
		expect(expectations([...rows].reverse(), scenario)).toMatchObject([
			{ application_id: 'A', record_index: 1 }
		]);
		expect(expectations(adjusted(rows, 'loan.requested_amount', 10), scenario)).toEqual([]);
		expect(rows[0].loan).toEqual({ requested_amount: 200 });
		expect(() => validateRows([rows[0], rows[0]])).toThrow();
	});
	it('imports delimited typed rows and optional expectations', () => {
		const data = csvRows(
			'application_id;product_type;loan.requested_amount;fraud.identity_match;expected_decision\n001;MOTOR_LEASEBACK;23000;true;APPROVE'
		);
		expect(data.rows[0]).toMatchObject({
			application_id: '001',
			loan: { requested_amount: 23000 },
			fraud: { identity_match: true }
		});
		expect(expectations(data.rows, data.scenarios)).toHaveLength(1);
		expect(() => csvRows('application_id,product_type,applicant.__proto__\nA,X,wrong')).toThrow();
	});
	it('round trips encrypted sets and rejects incorrect passphrases', async () => {
		const bytes = await (await saveCases(rows, scenario, 'sample cases for testing')).arrayBuffer();
		expect(await loadCases(bytes, 'sample cases for testing')).toEqual({
			rows,
			scenarios: scenario
		});
		await expect(loadCases(bytes, 'a different phrase')).rejects.toThrow();
	});
});
