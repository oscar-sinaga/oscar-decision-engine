<script lang="ts">
	import { appPath } from '$lib/app-path';
	import { page } from '$app/state';

	import { api } from '$lib/api/client';
	import type { BatchSimulationResponse, Strategy, StrategyVersion } from '$lib/api/types';
	import ErrorNote from '$lib/components/ErrorNote.svelte';
	import { formatPercent } from '$lib/format';
	import { explainEvidenceIssue, SIMULATION_DECISIONS } from '$lib/simulation';
	import PageHeader from '$lib/ui/PageHeader.svelte';
	import EmptyState from '$lib/ui/EmptyState.svelte';
	import { toast } from 'svelte-sonner';
	import { Button } from '$lib/components/ui/button';

	const SAMPLE_POPULATION = [
		{
			application_id: 'APP-BATCH-1',
			product_type: 'MOTOR_LEASEBACK',
			channel: 'BRANCH',
			applicant: {
				customer_id: 'C1',
				age: 34,
				monthly_income: 8500000,
				existing_monthly_obligation: 2500000
			},
			loan: { requested_amount: 15000000, requested_tenor_months: 24 },
			vehicle: { type: 'MOTOR', year: 2020, appraisal_value: 18000000 },
			fraud: { identity_match: true, document_match: true, blacklist_hit: false },
			model_outputs: { credit_score: 684, model_version: 'MOTOR_SCORE_V1' }
		},
		{
			application_id: 'APP-BATCH-2',
			product_type: 'MOTOR_LEASEBACK',
			channel: 'DEALER',
			applicant: {
				customer_id: 'C2',
				age: 41,
				monthly_income: 4000000,
				existing_monthly_obligation: 1500000
			},
			loan: { requested_amount: 20000000, requested_tenor_months: 24 },
			vehicle: { type: 'MOTOR', year: 2015, appraisal_value: 16000000 },
			fraud: { identity_match: true, document_match: true, blacklist_hit: false },
			model_outputs: { credit_score: 520, model_version: 'MOTOR_SCORE_V1' }
		}
	];

	import BatchFiles from '$lib/components/BatchFiles.svelte';
	import BatchImpact from '$lib/components/BatchImpact.svelte';
	import {
		type ScenarioType,
		type ScenarioInput,
		type Scenarios,
		type Application,
		validateRows,
		caseKey,
		adjusted,
		parameters,
		expectations
	} from '$lib/batch';
	type VersionOption = { label: string; id: string; strategyId: string };
	const PAGE_SIZE = 20;
	let versions = $state<VersionOption[]>([]);
	let simulationName = $state('');
	let strategyVersionId = $state('');
	let compare = $state(true);
	let payloadText = $state(JSON.stringify(SAMPLE_POPULATION, null, 2));
	let scenarios = $state<Scenarios>({});
	let completed = $state.raw<BatchSimulationResponse | null>(null);
	let original = $state.raw<BatchSimulationResponse | null>(null);
	let stamp = $state('');
	let field = $state(parameters[0]);
	let percent = $state(0);
	const fingerprint = $derived(
		JSON.stringify([
			payloadText,
			strategyVersionId,
			simulationName,
			compare,
			field,
			percent,
			scenarios
		])
	);
	const result = $derived(stamp === fingerprint ? completed : null);
	const change = $derived(
		percent ? field + ' ' + (percent > 0 ? '+' : '') + percent + '%' : 'None'
	);
	let error = $state<unknown>(null);
	let running = $state(false);
	let scenarioPage = $state(0);
	let shownChanges = $state(PAGE_SIZE);
	let resultVersion = $state<VersionOption | null>(null);
	const source = $derived.by(() => {
		try {
			return { rows: validateRows(JSON.parse(payloadText)), issue: '' };
		} catch (e) {
			return {
				rows: [],
				issue: e instanceof SyntaxError ? 'Enter a valid JSON array.' : (e as Error).message
			};
		}
	});
	const population = $derived(source.rows);
	function replace(rows: Application[], items: Scenarios) {
		payloadText = JSON.stringify(rows, null, 2);
		scenarios = items;
		scenarioPage = 0;
		percent = 0;
		error = null;
	}
	const scenarioStart = $derived(
		Math.min(
			scenarioPage * PAGE_SIZE,
			Math.max(0, Math.floor((population.length - 1) / PAGE_SIZE) * PAGE_SIZE)
		)
	);

	function patchScenario(index: number, patch: Partial<ScenarioInput>) {
		const current = scenarios[caseKey(population[index])] ?? {
			decision: '',
			scenarioType: 'NORMAL'
		};
		scenarios[caseKey(population[index])] = { ...current, ...patch };
	}

	function explainExclusion(reason: string) {
		return reason === 'NO_ACTIVE_STRATEGY'
			? 'No active strategy'
			: reason === 'NOT_REQUESTED'
				? 'Comparison disabled'
				: reason;
	}

	function applicationLabel(payload: unknown): string {
		if (payload && typeof payload === 'object' && 'application_id' in payload) {
			return typeof payload.application_id === 'string' ? payload.application_id : '';
		}
		return '';
	}

	$effect(() => {
		api<Strategy[]>('/v1/strategies')
			.then(async (list) => {
				const all: VersionOption[] = [];
				for (const strategy of list) {
					const detail = await api<Strategy>(`/v1/strategies/${strategy.id}`);
					for (const version of (detail.versions ?? []) as StrategyVersion[]) {
						all.push({
							label: `${strategy.strategy_code} v${version.version} (${version.status})`,
							id: version.id,
							strategyId: strategy.id
						});
					}
				}
				versions = all;
				const requested = page.url.searchParams.get('version');
				if (requested && all.some((version) => version.id === requested)) {
					strategyVersionId = requested;
				}
			})
			.catch(() => {});
	});

	async function run() {
		error = null;
		completed = null;
		original = null;
		const requestStamp = fingerprint;
		shownChanges = PAGE_SIZE;
		running = true;
		const selected = versions.find((version) => version.id === strategyVersionId) ?? null;
		try {
			const experiment = percent !== 0;
			const targetRows = experiment ? adjusted(population, field, percent) : population;
			const common = {
				simulation_name: simulationName,
				strategy_version_id: strategyVersionId,
				compare_with_active: compare,
				as_of: new Date().toISOString()
			};
			const request = (rows: Application[], baseline = false) =>
				api<BatchSimulationResponse>('/v1/simulations/batch', {
					body: {
						...common,
						application_payloads: rows,
						compare_with_active: baseline ? false : common.compare_with_active,
						expectations: experiment ? [] : expectations(rows, scenarios)
					}
				});
			const before = experiment ? await request(population, true) : null;
			const after = await request(targetRows);
			if (requestStamp !== fingerprint) {
				toast.error('Inputs changed. Run again to see current results.');
				return;
			}
			stamp = requestStamp;
			original = before;
			completed = after;
			resultVersion = selected;
			toast.success('Policy impact analysis completed');
		} catch (err) {
			error = err instanceof Error ? err : new Error('Invalid JSON population');
			toast.error(err instanceof Error ? err.message : 'Policy impact analysis failed');
		} finally {
			running = false;
		}
	}

	function changedNodeUrl(nodeKey: string) {
		if (!resultVersion) return null;
		const query = new URLSearchParams({ version: resultVersion.id, node: nodeKey });
		return appPath(`/strategies/${resultVersion.strategyId}?${query}`);
	}
</script>

{#snippet actions()}<Button href={appPath(`/simulations`)} variant="outline" size="sm"
		>Single simulation</Button
	>{/snippet}
<PageHeader
	title="Simulations"
	description="Compare a candidate strategy against the active policy across a population."
	{actions}
/>
<nav
	class="mb-4 inline-flex rounded-control border border-border bg-surface p-1"
	aria-label="Simulation type"
>
	<a
		class="rounded-control px-3 py-1.5 text-xs font-medium text-text-muted hover:bg-surface-sunken"
		href={appPath(`/simulations`)}>Single</a
	><a
		class="rounded-control bg-primary-50 px-3 py-1.5 text-xs font-semibold text-primary-700"
		href={appPath(`/simulations/batch`)}>Batch</a
	>
</nav>
<div class="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,0.85fr)_minmax(0,1.15fr)]">
	<div class="min-w-0 space-y-4 overflow-x-auto [overflow-wrap:anywhere]">
		<section class="rounded-card border border-border bg-surface p-4 shadow-card">
			<div class="mb-2 flex items-center justify-between">
				<h2 class="text-sm font-semibold text-text">Population</h2>
				<span class="font-mono text-[10px] text-text-faint">JSON array</span>
			</div>
			<BatchFiles sample={SAMPLE_POPULATION} rows={population} {scenarios} {replace} />
			{#if source.issue}<p role="alert" class="mb-2 text-xs text-red-600">{source.issue}</p>{/if}
			<textarea
				class="h-56 w-full rounded-control border border-border bg-surface-sunken p-3 font-mono text-xs text-text"
				bind:value={payloadText}
				aria-label="Synthetic application population"
				data-testid="batch-payload"></textarea>
			{#if population.length}
				<details class="mt-3 rounded-control border border-border p-3">
					<summary class="cursor-pointer text-sm font-semibold">Expected decisions</summary>
					<p class="my-2 text-xs text-text-muted">
						Expectations follow the application ID on reorder. After editing a case, confirm its
						expectation again.
					</p>
					{#each population.slice(scenarioStart, scenarioStart + PAGE_SIZE) as application, offset (scenarioStart + offset)}
						{@const index = scenarioStart + offset}
						<div class="flex flex-wrap items-center gap-2 border-t border-border py-2">
							<span class="min-w-16 text-xs font-semibold">Row {index + 1}</span>
							{#if applicationLabel(application)}
								<span class="max-w-40 truncate font-mono text-xs text-text-muted"
									>{applicationLabel(application)}</span
								>
							{/if}
							<select
								aria-label={`Scenario type for row ${index + 1}`}
								class="rounded-control border-border text-xs"
								value={scenarios[caseKey(population[index])]?.scenarioType ?? 'NORMAL'}
								onchange={(event) =>
									patchScenario(index, {
										scenarioType: event.currentTarget.value as ScenarioType
									})}
							>
								<option value="NORMAL">Normal</option>
								<option value="BOUNDARY">Boundary</option>
								<option value="NEGATIVE">Negative</option>
							</select>
							<select
								aria-label={`Expected decision for row ${index + 1}`}
								class="rounded-control border-border text-xs"
								value={scenarios[caseKey(population[index])]?.decision ?? ''}
								onchange={(event) => patchScenario(index, { decision: event.currentTarget.value })}
							>
								<option value="">Choose decision</option>
								{#each SIMULATION_DECISIONS as decision (decision)}
									<option value={decision}>{decision.replaceAll('_', ' ')}</option>
								{/each}
							</select>
						</div>
					{/each}
					{#if population.length > PAGE_SIZE}
						<div class="flex items-center gap-2">
							<Button
								variant="outline"
								size="sm"
								disabled={scenarioStart === 0}
								onclick={() => (scenarioPage = scenarioStart / PAGE_SIZE - 1)}>Previous rows</Button
							>
							<Button
								variant="outline"
								size="sm"
								disabled={scenarioStart + PAGE_SIZE >= population.length}
								onclick={() => (scenarioPage = scenarioStart / PAGE_SIZE + 1)}>Next rows</Button
							>
						</div>
					{/if}
				</details>
			{/if}
		</section>
		<section class="rounded-card border border-border bg-surface p-4 shadow-card">
			<h2 class="mb-2 text-sm font-semibold">What-if analysis</h2>
			<div class="mb-4 flex flex-wrap items-end gap-2 text-xs">
				<label
					>Input<select
						class="mt-1 block w-full rounded-control bg-surface-sunken p-2"
						bind:value={field}
						>{#each parameters as key (key)}<option value={key}>{key}</option>{/each}</select
					></label
				>
				<label
					>Change (%)<input
						class="mt-1 block w-24 rounded-control bg-surface-sunken p-2"
						type="number"
						min="-100"
						max="1000"
						bind:value={percent}
					/></label
				>
				<Button size="sm" variant="outline" onclick={() => (percent = 0)}>Reset</Button>
				{#if percent !== 0}<p>
						Runs the candidate twice, before and after changing this input across all cases.
						Original inputs are preserved. Expectations are skipped for this experiment.
					</p>{/if}
			</div>
			<h2 class="mb-3 text-sm font-semibold text-text">Run configuration</h2>
			<div class="space-y-3">
				<label class="block text-xs font-medium text-text-muted"
					>Simulation name<input
						class="mt-1 h-9 w-full rounded-control border border-border bg-surface px-3 text-sm text-text"
						bind:value={simulationName}
					/></label
				><label class="block text-xs font-medium text-text-muted"
					>Candidate strategy version<select
						class="mt-1 h-9 w-full rounded-control border border-border bg-surface px-3 text-sm text-text"
						bind:value={strategyVersionId}
						><option value="">— select a version —</option
						>{#each versions as version (version.id)}<option value={version.id}
								>{version.label}</option
							>{/each}</select
					></label
				><label class="flex items-center gap-2 text-xs font-medium text-text-muted"
					><input type="checkbox" bind:checked={compare} />Compare with active strategy</label
				><button
					class="rounded-control bg-primary-600 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50"
					onclick={run}
					disabled={running ||
						!strategyVersionId ||
						!population.length ||
						!Number.isFinite(percent)}
					data-testid="run-batch">{running ? 'Running…' : 'Run policy impact analysis'}</button
				>
			</div>
			{#if error}<div class="mt-3"><ErrorNote {error} /></div>{/if}
		</section>
	</div>
	<div class="min-w-0 space-y-4 overflow-x-auto [overflow-wrap:anywhere]">
		{#if result}<section
				class="rounded-card border border-border bg-surface p-5 shadow-card"
				data-testid="batch-result"
			>
				<div class="flex items-center justify-between">
					<div>
						<a
							class="font-mono text-xs text-primary-700 hover:underline"
							href={appPath(`/simulations/${result.simulation_id}`)}>{result.simulation_id}</a
						>
						<h2 class="text-sm font-semibold text-text">Impact · {result.total_records} records</h2>
					</div>
				</div>
				<p class="mt-3 text-sm text-text-muted">
					{result.comparison.paired_count} compared · {result.comparison.unpaired_count} without comparison
				</p>
				{#each Object.entries(result.comparison.excluded_reasons) as [reason, count] (reason)}
					<p class="text-xs text-text-muted">{count} · {explainExclusion(reason)}</p>
				{/each}
				{#if result.comparison.approval_delta != null}
					<p class="mt-2 text-sm font-semibold">
						Approval change
						{result.comparison.approval_delta > 0 ? '+' : ''}{(
							result.comparison.approval_delta * 100
						).toFixed(2)}
						percentage points
					</p>
				{/if}
				<div class="mt-4 grid gap-3 md:grid-cols-2">
					{#snippet aggregate(title: string, agg: BatchSimulationResponse['target'])}<article
							class="rounded-card border border-border bg-surface-muted p-4"
						>
							<p class="text-xs font-semibold uppercase tracking-wide text-text-muted">{title}</p>
							<p class="mt-1 font-mono text-[11px] text-text-faint">{agg.strategy_version}</p>
							<dl class="mt-3 space-y-2 text-sm">
								<div class="flex justify-between">
									<dt class="text-text-muted">Approval</dt>
									<dd class="font-semibold text-success">{formatPercent(agg.approval_rate)}</dd>
								</div>
								<div class="flex justify-between">
									<dt class="text-text-muted">Reject</dt>
									<dd class="font-semibold text-danger">{formatPercent(agg.reject_rate)}</dd>
								</div>
								<div class="flex justify-between">
									<dt class="text-text-muted">Manual review</dt>
									<dd class="font-semibold text-warning">
										{formatPercent(agg.manual_review_rate)}
									</dd>
								</div>
							</dl>
						</article>{/snippet}
					{#if result.active && result.paired_target}
						{@render aggregate('Candidate · compared cases', result.paired_target)}
						{@render aggregate('Active · compared cases', result.active)}
					{:else}
						{@render aggregate('Candidate · all cases', result.target)}
					{/if}
				</div>
				{#if result.active && result.comparison.unpaired_count}
					<p class="mt-3 text-xs text-text-muted">
						Candidate approval across all {result.total_records} cases · {formatPercent(
							result.target.approval_rate
						)}
					</p>
				{/if}
				<BatchImpact {result} {original} {change} />{#if result.decision_shifts.length}<div
						class="mt-5 overflow-hidden rounded-card border border-border"
					>
						<table class="w-full text-xs">
							<thead class="bg-surface-sunken text-left text-text-muted"
								><tr
									><th scope="col" class="px-3 py-2">From</th><th scope="col" class="px-3 py-2"
										>To</th
									><th scope="col" class="px-3 py-2 text-right">Count</th></tr
								></thead
							><tbody
								>{#each result.decision_shifts as shift (shift.from_decision + shift.to_decision)}<tr
										class="border-t border-border"
										><td class="px-3 py-2">{shift.from_decision.replaceAll('_', ' ')}</td><td
											class="px-3 py-2">→ {shift.to_decision.replaceAll('_', ' ')}</td
										><td class="px-3 py-2 text-right font-semibold">{shift.count}</td></tr
									>{/each}</tbody
							>
						</table>
					</div>{/if}
				{#if result.baselines.length}
					<details class="mt-3 text-sm">
						<summary class="cursor-pointer py-2 font-medium">Active versions used</summary>
						<ul class="space-y-1 text-xs text-text-muted">
							{#each result.baselines as baseline (baseline.strategy_version_id)}
								<li>
									{baseline.strategy_version} · {baseline.product_type}/{baseline.segment} · {baseline.paired_count}
									cases
								</li>
							{/each}
						</ul>
					</details>
				{/if}
				{#if result.changed_cases.length}
					<h3 class="mt-4 text-sm font-semibold">Cases with different results</h3>
					{#each result.changed_cases.slice(0, shownChanges) as item (item.record_index)}
						{@const nodeUrl = item.first_changed_node
							? changedNodeUrl(item.first_changed_node)
							: null}
						<details class="mt-2 rounded-control border border-border p-2 text-xs">
							<summary class="cursor-pointer font-medium"
								>Row {item.record_index + 1} · {item.active_decision} → {item.target_decision}</summary
							>
							<dl class="my-2 break-words">
								{#each item.differences as difference (difference.field)}
									<dt class="font-semibold">{difference.field.replaceAll('_', ' ')}</dt>
									<dd class="mb-1">
										{JSON.stringify(difference.active)} → {JSON.stringify(difference.draft)}
									</dd>
								{/each}
							</dl>
							{#if nodeUrl}
								<a class="text-primary-700 hover:underline" href={nodeUrl}
									>Open {item.first_changed_node} in strategy</a
								>
							{:else if item.baseline_node}
								<p>First affected active node {item.baseline_node}</p>
							{/if}
						</details>
					{/each}
					{#if shownChanges < result.changed_cases.length}
						<Button
							variant="outline"
							size="sm"
							class="mt-2"
							onclick={() => (shownChanges += PAGE_SIZE)}>Show more cases</Button
						>
					{/if}
				{/if}
			</section>
			<section class="rounded-card border border-border bg-surface p-4 shadow-card">
				<h2 class="text-sm font-semibold text-text">Approval evidence</h2>
				<p class="mt-2 text-sm">
					{result.evidence.eligible ? 'Eligible' : 'Needs review'} ·
					{result.evidence.expectations_passed}/{result.evidence.expectations_checked} expectations passed
				</p>
				{#each result.evidence.issues as issue (issue)}
					<p class="text-xs text-text-muted">{explainEvidenceIssue(issue)}</p>
				{/each}
				{#if Object.keys(result.branch_coverage).length}
					<h3 class="mt-3 text-xs font-semibold">Branch coverage</h3>
					{#each Object.entries(result.branch_coverage) as [node, counts] (node)}
						<p class="text-xs text-text-muted">
							{node} · TRUE {counts.TRUE} · FALSE {counts.FALSE}
						</p>
					{/each}
				{/if}
			</section>
			<section class="rounded-card border border-border bg-surface p-4 shadow-card">
				<h2 class="mb-3 text-sm font-semibold text-text">Top reason codes</h2>
				{#if Object.keys(result.target.reason_code_distribution).length}<ul class="space-y-2">
						{#each Object.entries(result.target.reason_code_distribution) as [code, count] (code)}<li
								class="flex justify-between rounded-control bg-surface-muted px-3 py-2"
							>
								<span class="font-mono text-xs text-text">{code}</span><span
									class="font-semibold text-text">{count}</span
								>
							</li>{/each}
					</ul>{:else}<p class="text-sm text-text-muted">No reason codes.</p>{/if}
			</section>
			<section class="rounded-card border border-border bg-surface p-4 shadow-card">
				<h2 class="mb-3 text-sm font-semibold text-text">Segment impact</h2>
				<div class="overflow-auto">
					<table class="w-full text-xs" data-testid="segment-impact">
						<thead class="bg-surface-sunken text-left text-text-muted"
							><tr
								><th scope="col" class="px-3 py-2">Segment</th><th scope="col" class="px-3 py-2"
									>Records</th
								><th scope="col" class="px-3 py-2">Paired</th><th scope="col" class="px-3 py-2"
									>Candidate decisions</th
								></tr
							></thead
						><tbody
							>{#each result.segment_impact as seg (seg.segment)}<tr class="border-t border-border"
									><td class="px-3 py-2 font-mono">{seg.segment}</td><td class="px-3 py-2"
										>{seg.total}</td
									><td class="px-3 py-2">{seg.paired_count}</td><td
										class="px-3 py-2 font-mono text-[11px]"
										>{Object.entries(seg.target_decision_counts)
											.map(([d, c]) => `${d}:${c}`)
											.join('  ')}</td
									></tr
								>{/each}</tbody
						>
					</table>
				</div>
			</section>{:else}<section
				class="rounded-card border border-border bg-surface p-8 shadow-card"
			>
				<EmptyState
					title="No policy impact result"
					hint="Select a candidate version and run the population comparison."
				/>
			</section>{/if}
	</div>
</div>
