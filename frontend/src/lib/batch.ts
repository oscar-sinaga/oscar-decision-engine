import Papa from 'papaparse';
import { SIMULATION_DECISIONS } from './simulation';

export type Application = Record<string, unknown> & { application_id: string };
export type ScenarioType = 'NORMAL' | 'BOUNDARY' | 'NEGATIVE';
export type ScenarioInput = { decision: string; scenarioType: ScenarioType };
export type Scenarios = Record<string, ScenarioInput>;
export function validateRows(value: unknown): Application[] {
	if (!Array.isArray(value) || !value.length || value.length > 5000)
		throw Error('Use 1–5,000 applications.');
	const ids = new Set<string>();
	for (const row of value) {
		const id = row?.application_id;
		if (typeof id !== 'string' || !id.trim() || id.trim() !== id || ids.has(id))
			throw Error('Each application needs a unique application_id without surrounding spaces.');
		ids.add(id);
	}
	return value;
}
// Include the case contents so edited cases require a new expectation.
export function caseKey(row: Application) {
	return JSON.stringify(row);
}
export function expectations(rows: Application[], scenarios: Scenarios) {
	return rows.flatMap((row, record_index) => {
		const item = scenarios[caseKey(row)];
		return item?.decision
			? [
					{
						record_index,
						application_id: row.application_id,
						scenario_type: item.scenarioType,
						expected: { decision: item.decision }
					}
				]
			: [];
	});
}
export const parameters = [
	'loan.requested_amount',
	'applicant.monthly_income',
	'vehicle.appraisal_value'
];
export function adjusted(rows: Application[], field: string, percent: number) {
	if (!parameters.includes(field) || !Number.isFinite(percent) || percent < -100 || percent > 1000)
		throw Error('Choose a change between −100% and +1,000%.');
	const [section, key] = field.split('.');
	return rows.map((row, i) => {
		const group = row[section] as Record<string, unknown>;
		const n = group?.[key];
		if (typeof n !== 'number' || !Number.isFinite(n))
			throw Error('Missing numeric ' + field + ' in case ' + (i + 1));
		return { ...row, [section]: { ...group, [key]: Math.round((n * (100 + percent)) / 100) } };
	});
}
export function csvTemplate(rows: Application[]) {
	const flat = rows.map((row) =>
		Object.fromEntries(
			Object.entries(row).flatMap(([k, v]): [string, unknown][] =>
				v && typeof v === 'object'
					? Object.entries(v).map(([sub, item]) => [k + '.' + sub, item])
					: [[k, v]]
			)
		)
	);
	return Papa.unparse(flat, { escapeFormulae: true });
}
export function csvRows(text: string) {
	const data = Papa.parse<string[]>(text, {
		skipEmptyLines: 'greedy',
		delimitersToGuess: [',', ';', '\t']
	});
	if (data.errors.length) throw Error('Check the CSV quoting and column separators.');
	return fromGrid(data.data);
}
export function fromGrid(grid: string[][]) {
	const headers = Array.from(grid[0] ?? [], (x) => x?.trim() ?? '');
	if (
		!headers.includes('application_id') ||
		!headers.includes('product_type') ||
		headers.length > 128 ||
		new Set(headers).size !== headers.length
	)
		throw Error('Use unique column headers including application_id and product_type.');
	for (const h of headers) {
		if (
			!/^(application_id|product_type|channel|segment|expected_decision|scenario_type|(applicant|loan|vehicle|fraud|bureau|model_outputs)\.[a-zA-Z][a-zA-Z0-9_]*)$/.test(
				h
			) ||
			/\.(constructor|prototype)$/.test(h)
		)
			throw Error('Use columns from the CSV template or a section.field header.');
	}
	const scenarios: Scenarios = {};
	const rows = grid.slice(1).map((cells, i) => {
		if (cells.length > headers.length) throw Error('Extra columns on row ' + (i + 2));
		const row: Record<string, unknown> = {};
		let decision = '',
			scenarioType = 'NORMAL';
		headers.forEach((h, j) => {
			const value = cells[j]?.trim();
			if (!value) return;
			if (h === 'expected_decision') {
				decision = value;
				return;
			}
			if (h === 'scenario_type') {
				scenarioType = value;
				return;
			}
			const [section, key] = h.split('.');
			if (!key) {
				row[section] = value;
				return;
			}
			const group = (row[section] ??= {}) as Record<string, unknown>;
			group[key] = /(_id|_code|_version)$/.test(key)
				? value
				: /^(true|false)$/i.test(value)
					? value.toLowerCase() === 'true'
					: /^-?(0|[1-9]\d*)(\.\d+)?$/.test(value)
						? Number(value)
						: value;
		});
		if (
			(decision && !SIMULATION_DECISIONS.includes(decision)) ||
			!['NORMAL', 'BOUNDARY', 'NEGATIVE'].includes(scenarioType)
		)
			throw Error('Invalid expectation on row ' + (i + 2));
		if (decision)
			scenarios[caseKey(row as Application)] = {
				decision,
				scenarioType: scenarioType as ScenarioType
			};
		return row;
	});
	return { rows: validateRows(rows), scenarios };
}
// A library file is encrypted locally. No case data or key is placed in browser storage.
async function libraryKey(pass: string, salt: Uint8Array<ArrayBuffer>) {
	if (pass.length < 12) throw Error('Use a passphrase with at least 12 characters.');
	const material = await crypto.subtle.importKey(
		'raw',
		new TextEncoder().encode(pass),
		'PBKDF2',
		false,
		['deriveKey']
	);
	return crypto.subtle.deriveKey(
		{ name: 'PBKDF2', hash: 'SHA-256', salt, iterations: 600000 },
		material,
		{ name: 'AES-GCM', length: 256 },
		false,
		['encrypt', 'decrypt']
	);
}
export async function saveCases(rows: Application[], scenarios: Scenarios, pass: string) {
	const salt = crypto.getRandomValues(new Uint8Array(16)),
		iv = crypto.getRandomValues(new Uint8Array(12));
	const cases = rows.map((row) => [row, scenarios[caseKey(row)] ?? null]);
	const data = new TextEncoder().encode(JSON.stringify({ version: 1, cases }));
	if (data.length > 12_000_000) throw Error('Split this library into smaller sets.');
	const encrypted = await crypto.subtle.encrypt(
		{ name: 'AES-GCM', iv },
		await libraryKey(pass, salt),
		data
	);
	return new Blob([salt, iv, encrypted]);
}
export async function loadCases(data: ArrayBuffer, pass: string) {
	const salt = new Uint8Array(data.slice(0, 16)),
		iv = new Uint8Array(data.slice(16, 28));
	const raw = await crypto.subtle
		.decrypt({ name: 'AES-GCM', iv }, await libraryKey(pass, salt), data.slice(28))
		.catch(() => {
			throw Error('Check your library file and passphrase.');
		});
	const bundle = JSON.parse(new TextDecoder().decode(raw));
	if (bundle.version !== 1) throw Error('Unknown library version.');
	const scenarios: Scenarios = {};
	const rows = validateRows(
		bundle.cases.map(([row, item]: [Application, ScenarioInput | null]) => {
			if (item) {
				if (
					(item.decision && !SIMULATION_DECISIONS.includes(item.decision)) ||
					!['NORMAL', 'NEGATIVE', 'BOUNDARY'].includes(item.scenarioType)
				)
					throw Error('Invalid expectation.');
				scenarios[caseKey(row)] = item;
			}
			return row;
		})
	);
	return { rows, scenarios };
}
export function download(blob: Blob, name: string) {
	const link = document.createElement('a');
	link.href = URL.createObjectURL(blob);
	link.download = name;
	link.click();
	setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}
