import { strFromU8, strToU8, unzipSync, zipSync } from 'fflate';
import { fromGrid } from './batch';
import type { BatchSimulationResponse as Result } from './api/types';
const main = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main';
const rel = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
const links = 'http://schemas.openxmlformats.org/package/2006/relationships';
export function excelRows(input: ArrayBuffer) {
	let size = 0;
	const files = unzipSync(new Uint8Array(input), {
		filter: (f) => {
			if (
				!/^xl\/(workbook\.xml|_rels\/workbook\.xml\.rels|sharedStrings\.xml|worksheets\/sheet\d+\.xml)$/.test(
					f.name
				)
			)
				return false;
			if ((size += f.originalSize) > 24000000)
				throw Error('Workbook too large. Use a smaller file.');
			return true;
		}
	});
	function xml(path: string) {
		if (!files[path]) throw Error('Missing Excel worksheet.');
		const text = strFromU8(files[path]);
		if (text.includes('<!DOCTYPE')) throw Error('Unsupported Excel XML.');
		const doc = new DOMParser().parseFromString(text, 'application/xml');
		if (doc.querySelector('parsererror')) throw Error('Invalid workbook.');
		return doc;
	}
	function tags(doc: Document | Element, tag: string) {
		return Array.from(doc.getElementsByTagNameNS('*', tag));
	}
	const sheet = tags(xml('xl/workbook.xml'), 'sheet')[0];
	const id = sheet?.getAttributeNS(rel, 'id');
	const target = tags(xml('xl/_rels/workbook.xml.rels'), 'Relationship')
		.find((e) => e.getAttribute('Id') === id)
		?.getAttribute('Target');
	if (!target) throw Error('No worksheet found.');
	const shared = files['xl/sharedStrings.xml']
		? tags(xml('xl/sharedStrings.xml'), 'si').map((e) => e.textContent ?? '')
		: [];
	const doc = xml(target.startsWith('/') ? target.slice(1) : 'xl/' + target);
	const rows = tags(doc, 'row')
		.map((r) => {
			const cells: string[] = [];
			for (const cell of tags(r, 'c')) {
				const column = cell.getAttribute('r')?.match(/^[A-Z]+/)?.[0] ?? '';
				const index = Array.from(column).reduce((i, c) => i * 26 + c.charCodeAt(0) - 64, 0) - 1;
				if (index < 0 || index >= 128 || tags(cell, 'f').length)
					throw Error('Use at most 128 columns and paste formulas as values.');
				const type = cell.getAttribute('t');
				const value = tags(cell, 'v')[0]?.textContent ?? '';
				if (type === 'e') throw Error('Resolve spreadsheet errors first.');
				cells[index] =
					type === 's'
						? shared[Number(value)]
						: type === 'b'
							? String(value === '1')
							: type === 'inlineStr'
								? (tags(cell, 'is')[0]?.textContent ?? '')
								: value;
			}
			return cells;
		})
		.filter((row) => row.some((v) => v?.trim()));
	return fromGrid(rows);
}
type Grid = (string | number)[][];
export function reportRows(r: Result, change: string, original?: Result | null): Grid {
	const rows: Grid = [
		['Policy impact', r.simulation_id],
		['Candidate', r.target.strategy_version],
		['Applications', r.total_records],
		['Compared', r.comparison.paired_count],
		['Unpaired', r.comparison.unpaired_count],
		['Approval rate (all)', r.target.approval_rate],
		['Change to inputs', change],
		[
			'Expectations passed',
			r.evidence.expectations_passed,
			'Checked',
			r.evidence.expectations_checked
		]
	];
	if (original)
		rows.push(
			['Original simulation', original.simulation_id],
			['Original approval rate', original.target.approval_rate]
		);
	for (const b of r.baselines) rows.push(['Active policy', b.strategy_version, b.paired_count]);
	rows.push(
		[],
		['Decision', 'Active paired', 'Candidate paired', 'Candidate all', 'Before what-if']
	);
	const decisions = new Set([
		...Object.keys(r.active?.decision_counts ?? {}),
		...Object.keys(r.target.decision_counts),
		...Object.keys(original?.target.decision_counts ?? {})
	]);
	for (const d of decisions)
		rows.push([
			d,
			r.active ? (r.active.decision_counts[d] ?? 0) : '',
			r.paired_target ? (r.paired_target.decision_counts[d] ?? 0) : '',
			r.target.decision_counts[d] ?? 0,
			original ? (original.target.decision_counts[d] ?? 0) : ''
		]);
	rows.push([], ['Active', 'Candidate', 'Cases']);
	for (const s of r.decision_shifts) rows.push([s.from_decision, s.to_decision, s.count]);
	rows.push([], ['Step', 'Rule', 'Version', 'Evaluated', 'Matched']);
	for (const c of r.rule_coverage) rows.push([c.node, c.code, c.version, c.evaluated, c.matched]);
	rows.push(
		[],
		[
			'Row',
			'Active',
			'Candidate',
			'Changed fields',
			'First step',
			'Active reasons',
			'Candidate reasons'
		]
	);
	for (const c of r.changed_cases)
		rows.push([
			c.record_index + 1,
			c.active_decision,
			c.target_decision,
			c.changed_fields.join(', '),
			c.first_changed_node ?? c.baseline_node ?? '',
			c.active_reasons.join(', '),
			c.target_reasons.join(', ')
		]);
	return rows;
}
function escape(value: string) {
	return value
		.replace(/\p{Cc}/gu, ' ')
		.replaceAll('&', '&amp;')
		.replaceAll('<', '&lt;')
		.replaceAll('>', '&gt;');
}
export function workbook(rows: Grid) {
	const files: Record<string, Uint8Array> = {};
	const add = (path: string, xml: string) =>
		(files[path] = strToU8('<?xml version="1.0" encoding="UTF-8"?>' + xml));
	add(
		'[Content_Types].xml',
		'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>'
	);
	add(
		'_rels/.rels',
		'<Relationships xmlns="' +
			links +
			'"><Relationship Id="rId1" Type="' +
			rel +
			'/officeDocument" Target="xl/workbook.xml"/></Relationships>'
	);
	add(
		'xl/workbook.xml',
		'<workbook xmlns="' +
			main +
			'" xmlns:r="' +
			rel +
			'"><sheets><sheet name="Simulation" sheetId="1" r:id="rId1"/></sheets></workbook>'
	);
	add(
		'xl/_rels/workbook.xml.rels',
		'<Relationships xmlns="' +
			links +
			'"><Relationship Id="rId1" Type="' +
			rel +
			'/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
	);
	const content = rows
		.map(
			(row, i) =>
				'<row r="' +
				(i + 1) +
				'">' +
				row
					.map(
						(v, j) =>
							'<c r="' +
							String.fromCharCode(65 + j) +
							(i + 1) +
							'" ' +
							(typeof v === 'number'
								? 't="n"><v>' + v + '</v>'
								: 't="inlineStr"><is><t>' + escape(v) + '</t></is>') +
							'</c>'
					)
					.join('') +
				'</row>'
		)
		.join('');
	add(
		'xl/worksheets/sheet1.xml',
		'<worksheet xmlns="' +
			main +
			'"><cols><col min="1" max="7" width="30" customWidth="1"/></cols><sheetData>' +
			content +
			'</sheetData></worksheet>'
	);
	return new Blob([new Uint8Array(zipSync(files))], {
		type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
	});
}
export function printReport(rows: Grid) {
	const frame = document.createElement('iframe');
	frame.title = 'Policy impact report';
	frame.style.cssText = 'width:0;height:0;position:absolute;border:none';
	document.body.append(frame);
	const doc = frame.contentDocument!;
	doc.title = 'Policy impact';
	const css = doc.createElement('style');
	css.textContent =
		'@page{size:landscape;margin:12mm}table{width:100%;table-layout:fixed;font:10pt system-ui;border-collapse:collapse}tr{break-inside:avoid}td{padding:5px;border-bottom:1px solid #ddd;overflow-wrap:anywhere}tr:first-child,tr:empty+tr{font-weight:bold}';
	doc.head.append(css);
	const table = doc.createElement('table');
	for (const values of rows) {
		const row = table.insertRow();
		for (const v of values) row.insertCell().textContent = String(v);
	}
	doc.body.append(table);
	frame.contentWindow!.addEventListener('afterprint', () => frame.remove(), { once: true });
	frame.contentWindow!.print();
	setTimeout(() => frame.remove(), 300000);
}
