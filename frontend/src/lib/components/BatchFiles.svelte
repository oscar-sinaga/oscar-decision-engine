<script lang="ts">
	import {
		csvRows,
		csvTemplate,
		loadCases,
		saveCases,
		download,
		type Application,
		type Scenarios
	} from '$lib/batch';
	import { Button } from '$lib/components/ui/button';
	let {
		sample,
		rows,
		scenarios,
		replace
	}: {
		sample: Application[];
		rows: Application[];
		scenarios: Scenarios;
		replace: (rows: Application[], items: Scenarios) => void;
	} = $props();
	let pass = $state(''),
		name = $state('my-scenarios'),
		message = $state(''),
		busy = $state(false);
	async function processFile(file?: File) {
		busy = true;
		message = '';
		try {
			if (!file) {
				const blob = await saveCases(rows, scenarios, pass);
				download(blob, (name.trim() || 'scenarios') + '.cases');
				message = 'Encrypted set saved. Keep your passphrase separately.';
				return;
			}
			if (file.size > 13000000) throw Error('The file limit is 13 MB.');
			const data = file.name.endsWith('.cases')
				? await loadCases(await file.arrayBuffer(), pass)
				: /\.xlsx$/i.test(file.name)
					? (await import('$lib/batch-report')).excelRows(await file.arrayBuffer())
					: /\.csv$/i.test(file.name)
						? csvRows(await file.text())
						: null;
			if (!data) throw Error('Use CSV, XLSX or a .cases file.');
			replace(data.rows, data.scenarios);
			message = 'Loaded ' + data.rows.length + ' cases.';
		} catch (e) {
			message = e instanceof Error ? e.message : 'Could not process this file.';
		} finally {
			busy = false;
			pass = '';
		}
	}
</script>

<div class="mb-3 space-y-2 text-xs">
	<p>
		Use synthetic data only. Import up to 5,000 cases from CSV or the first Excel worksheet. Loading
		a file replaces this population.
	</p>
	<div class="flex flex-wrap items-center gap-2">
		<Button
			size="sm"
			variant="outline"
			onclick={() =>
				download(new Blob([csvTemplate(sample)], { type: 'text/csv' }), 'applications.csv')}
			>CSV template</Button
		>
		<Button size="sm" variant="outline" onclick={() => replace(sample, {})}>Load sample</Button>
	</div>
	<details class="rounded-control border border-border p-3">
		<summary class="cursor-pointer font-semibold">Scenario library</summary>
		<p class="my-2">
			Keep named sets of original cases and expectations as encrypted files. Enter the same
			passphrase before opening a .cases file below. There is no password recovery.
		</p>
		<label
			>Set name<input
				class="mb-2 block w-full rounded-control bg-surface-sunken p-2"
				bind:value={name}
			/></label
		>
		<label
			>Passphrase (12+ characters)<input
				class="mb-2 block w-full rounded-control bg-surface-sunken p-2"
				type="password"
				autocomplete="new-password"
				bind:value={pass}
			/></label
		>
		<Button size="sm" disabled={!rows.length || busy} onclick={() => processFile()}
			>Save encrypted set</Button
		>
	</details>
	<label class="block font-medium"
		>Import CSV, Excel or a saved set<input
			class="mt-1 block w-full cursor-pointer rounded-control border border-border p-2"
			type="file"
			accept=".csv,.xlsx,.cases"
			disabled={busy}
			onchange={(e) => {
				const f = e.currentTarget.files?.[0];
				if (f) void processFile(f);
				e.currentTarget.value = '';
			}}
		/></label
	>
	<p role="status">{busy ? 'Processing…' : message}</p>
</div>
