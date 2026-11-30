<script lang="ts">
	import { untrack } from 'svelte';
	import { appPath } from '$lib/app-path';
	import { api } from '$lib/api/client';
	import type {
		SimulationResponse,
		Strategy,
		StrategyVersion,
		TraceResponse,
		TraceStep
	} from '$lib/api/types';
	import { auth } from '$lib/auth.svelte';
	import ErrorNote from '$lib/components/ErrorNote.svelte';
	import JsonBlock from '$lib/components/JsonBlock.svelte';
	import { Button } from '$lib/components/ui/button';
	import { canonical, firstDifferentStep, graphChanges, knownInputs } from './evidence';

	type Mode = 'simulation' | 'compare' | 'dependencies';
	type Evidence = {
		eligible: boolean;
		issues: string[];
		expectations_checked: number;
		expectations_passed: number;
	};
	type Run = Omit<
		SimulationResponse,
		'draft_trace' | 'active_trace' | 'evidence' | 'comparison_status'
	> & {
		draft_trace?: {
			steps: TraceStep[];
			input_snapshot?: Record<string, unknown>;
			strategy?: { plan_fingerprint?: string };
		};
		active_trace?: { steps: TraceStep[] } | null;
		evidence?: Evidence;
		comparison_status?: string;
		expected?: { decision?: string; reason_codes?: string[] } | null;
		stale?: boolean;
	};
	type Scenario = {
		name: string;
		text: string;
		expected: string;
		reasons: string;
		kind: 'NORMAL' | 'BOUNDARY' | 'NEGATIVE';
	};
	type Dependencies = {
		policy_fingerprint: string;
		policy_source: string;
		nodes: Record<
			string,
			{
				reference_version: number | null;
				input_paths: string[];
				output_paths: string[];
				rules: { rule_code: string; version: number }[];
			}
		>;
	};

	let {
		strategy,
		selected,
		dirty,
		traceId,
		simulationId,
		onFocusNode,
		onEvidence,
		onOverlay
	}: {
		strategy: Strategy;
		selected: StrategyVersion;
		dirty: boolean;
		traceId?: string | null;
		simulationId?: string | null;
		onFocusNode: (key: string) => void;
		onEvidence: (id: string) => void;
		onOverlay: (statuses: Record<string, string>, takenEdges: Record<string, string>) => void;
	} = $props();

	let mode = $state<Mode>('simulation');
	let expanded = $state(false);
	let results = $state<Run[]>([]);
	let result = $state<Run | null>(null);
	let batchId = $state('');
	let trace = $state<TraceResponse | null>(null);
	let step = $state<TraceStep | null>(null);
	let scenarioName = $state('Synthetic application');
	let expected = $state('');
	let reasons = $state('');
	let kind = $state<Scenario['kind']>('NORMAL');
	let dependencies = $state<Dependencies | null>(null);
	let activeDependencies = $state<Dependencies | null>(null);
	let dependencyError = $state<unknown>(null);
	let payload = $state('');
	let scenarios = $state<Scenario[]>([]);
	let running = $state(false);
	let error = $state<unknown>(null);
	let epoch = 0;
	let previousVersion = '';
	let previousRevision: string | undefined;
	let previousEvidenceKey = '';

	const active = $derived(strategy.versions?.find((item) => item.status === 'ACTIVE'));
	const changes = $derived(active ? graphChanges(active.graph, selected.graph) : []);
	const steps = $derived(trace?.steps ?? result?.draft_trace?.steps ?? []);
	const different = $derived(
		result?.active_trace && result.draft_trace
			? firstDifferentStep(result.active_trace.steps, result.draft_trace.steps)
			: undefined
	);
	const coverage = $derived.by(() => {
		const visited = new Set(
			results.flatMap((run) =>
				(run.draft_trace?.steps ?? []).map((item) => `${item.node_key}/${item.taken_edge}`)
			)
		);
		return selected.graph.edges.filter(
			(edge) => edge.label && !visited.has(`${edge.from}/${edge.label}`)
		);
	});

	function sample() {
		return JSON.stringify(
			{
				application_id: 'SYNTHETIC-CANVAS',
				product_type: strategy.product_type,
				segment: strategy.segment,
				channel: 'BRANCH',
				applicant: { age: 34, monthly_income: 8500000, existing_monthly_obligation: 2500000 },
				loan: { requested_amount: 15000000, requested_tenor_months: 24 },
				vehicle: { type: 'MOTOR', year: 2022, appraisal_value: 18000000 },
				fraud: { identity_match: true, document_match: true, blacklist_hit: false },
				model_outputs: { credit_score: 684, model_version: 'MOTOR_SCORE_V1' }
			},
			null,
			2
		);
	}

	function showSteps(values: TraceStep[]) {
		const valid = values.filter((item) => item.node_key);
		onOverlay(
			Object.fromEntries(valid.map((item) => [item.node_key!, item.status])),
			Object.fromEntries(valid.map((item) => [item.node_key!, item.taken_edge ?? '']))
		);
	}

	$effect(() => {
		const version = selected.id;
		const revision = selected.revision;
		const id = traceId;
		const sim = simulationId;
		const evidenceKey = id ?? sim ?? '';
		if (
			version === previousVersion &&
			revision === previousRevision &&
			evidenceKey === previousEvidenceKey
		)
			return;
		const changedVersion = version !== previousVersion;
		const changedRevision = !changedVersion && revision !== previousRevision;
		previousVersion = version;
		previousRevision = revision;
		previousEvidenceKey = evidenceKey;
		const request = ++epoch;
		untrack(() => {
			if (changedVersion) {
				payload = sample();
				scenarios = [];
			}
			results = [];
			result = null;
			step = null;
			batchId = '';
			trace = null;
			error = null;
			running = false;
			onOverlay({}, {});
			onEvidence('');
			if (changedRevision) return;
			if (!id && sim) {
				expanded = true;
				api<{
					strategy_version_id: string;
					result: Pick<
						Run,
						'draft_result' | 'active_result' | 'evidence' | 'expected' | 'comparison_status'
					>;
					trace: Pick<Run, 'draft_trace' | 'active_trace'>;
					differences: Run['differences'] | null;
				}>(`/v1/simulations/${encodeURIComponent(sim)}`)
					.then(async (value) => {
						if (request !== epoch) return;
						if (value.strategy_version_id !== version)
							throw new Error('This simulation belongs to a different strategy revision.');
						if (!value.result.draft_result) {
							batchId = sim;
							return;
						}
						const current = await api<Dependencies>(
							`/v1/strategies/${strategy.id}/versions/${version}/dependencies`
						).catch(() => null);
						if (request !== epoch) return;
						show({
							...value.result,
							...value.trace,
							stale:
								!current ||
								value.trace.draft_trace?.strategy?.plan_fingerprint !== current.policy_fingerprint,
							simulation_id: sim,
							mode: 'SIMULATION',
							differences: value.differences ?? []
						});
					})
					.catch((err) => {
						if (request === epoch) error = err;
					});
				return;
			}
			if (!id) return;
			expanded = true;
			api<TraceResponse>(`/v1/decisions/${encodeURIComponent(id)}/trace`)
				.then((value) => {
					if (request !== epoch) return;
					if (value.strategy.version_id !== version) {
						throw new Error('This trace belongs to a different strategy revision.');
					}
					trace = value;
					showSteps(value.steps);
				})
				.catch((err) => {
					if (request === epoch) error = err;
				});
		});
	});

	$effect(() => {
		if (dirty)
			untrack(() => {
				onOverlay({}, {});
				onEvidence('');
				result = null;
				results = [];
				batchId = '';
				step = null;
			});
	});

	function show(run: Run) {
		result = run;
		trace = null;
		step = null;
		showSteps(run.stale ? [] : (run.draft_trace?.steps ?? []));
	}

	const componentChanges = $derived.by(() => {
		if (!dependencies || !activeDependencies) return [];
		return selected.graph.nodes.flatMap((node) => {
			const prior = activeDependencies?.nodes[node.node_key];
			const next = dependencies?.nodes[node.node_key];
			if (!prior || !next || canonical(prior) === canonical(next)) return [];
			return [
				{
					key: node.node_key,
					label: node.name || node.node_key,
					before: [
						prior.reference_version ? `v${prior.reference_version}` : '',
						...prior.rules.map((rule) => `${rule.rule_code} v${rule.version}`)
					]
						.filter(Boolean)
						.join(', '),
					after: [
						next.reference_version ? `v${next.reference_version}` : '',
						...next.rules.map((rule) => `${rule.rule_code} v${rule.version}`)
					]
						.filter(Boolean)
						.join(', ')
				}
			];
		});
	});

	$effect(() => {
		const id = selected.id;
		const strategyId = strategy.id;
		const baseline = active?.id;
		if (!expanded || dirty || mode === 'simulation') return;
		const cancel = new AbortController();
		dependencies = null;
		activeDependencies = null;
		dependencyError = null;
		const resolved = (version: string) =>
			api<Dependencies>(`/v1/strategies/${strategyId}/versions/${version}/dependencies`, {
				signal: cancel.signal
			});
		Promise.all([
			resolved(id),
			mode === 'compare' && baseline && baseline !== id ? resolved(baseline) : null
		])
			.then(([target, prior]) => {
				if (cancel.signal.aborted) return;
				dependencies = target;
				activeDependencies = prior;
			})
			.catch((err) => {
				if (!cancel.signal.aborted) dependencyError = err;
			});
		return () => cancel.abort();
	});

	function expectation(item: Scenario) {
		return item.expected
			? {
					decision: item.expected,
					reason_codes: item.reasons
						? item.reasons
								.split(',')
								.map((code) => code.trim())
								.filter(Boolean)
						: undefined
				}
			: undefined;
	}

	function addScenario() {
		if (!expected) return;
		scenarios = [...scenarios, { name: scenarioName, text: payload, expected, reasons, kind }];
	}

	async function run(suite: boolean) {
		if (dirty || running) return;
		running = true;
		error = null;
		batchId = '';
		onEvidence('');
		const request = ++epoch;
		const revision = selected.id;
		try {
			const cases = suite
				? scenarios
				: [{ name: scenarioName, text: payload, expected, reasons, kind }];
			const inputs = cases.map((item) => JSON.parse(item.text) as Record<string, unknown>);
			const asOf = new Date().toISOString();
			const simulations: Run[] = [];
			for (const [index, item] of cases.entries()) {
				simulations.push(
					await api<Run>('/v1/simulations/single', {
						body: {
							simulation_name: item.name,
							application_payload: inputs[index],
							strategy_version_id: revision,
							compare_with_active: true,
							expected: expectation(item),
							as_of: asOf
						}
					})
				);
			}
			if (request !== epoch || dirty) return;
			results = simulations;
			if (simulations[0]) show(simulations[0]);
			if (suite) {
				const batch = await api<{ simulation_id: string; evidence?: Evidence }>(
					'/v1/simulations/batch',
					{
						body: {
							simulation_name: 'Canvas scenario suite',
							strategy_version_id: revision,
							application_payloads: inputs,
							compare_with_active: true,
							expectations: cases.map((item, record_index) => ({
								record_index,
								expected: expectation(item),
								scenario_type: item.expected === 'ERROR' ? 'NEGATIVE' : item.kind
							})),
							as_of: asOf
						}
					}
				);
				if (request !== epoch || dirty) return;
				batchId = batch.simulation_id;
				if (batch.evidence?.eligible) onEvidence(batchId);
			}
		} catch (err) {
			if (request === epoch) error = err;
		} finally {
			if (request === epoch) running = false;
		}
	}

	function focus(value: TraceStep) {
		step = value;
		if (!result?.stale && value.node_key) onFocusNode(value.node_key);
	}
</script>

<section
	class="mt-4 min-w-0 rounded-card border border-border bg-surface"
	aria-label="Strategy evidence"
>
	<button
		type="button"
		class="w-full px-4 py-3 text-left text-sm font-semibold"
		aria-expanded={expanded}
		onclick={() => (expanded = !expanded)}
	>
		{trace ? 'Executed path' : 'Test and inspect strategy'}
		{expanded ? '−' : '+'}
	</button>
	{#if expanded}
		<div class="space-y-3 border-t border-border p-4">
			<div class="flex flex-wrap gap-2">
				<Button
					size="sm"
					variant={mode === 'simulation' ? 'default' : 'outline'}
					onclick={() => (mode = 'simulation')}>Simulation and trace</Button
				>
				<Button
					size="sm"
					variant={mode === 'compare' ? 'default' : 'outline'}
					onclick={() => (mode = 'compare')}>Compare versions</Button
				>
				<Button
					size="sm"
					variant={mode === 'dependencies' ? 'default' : 'outline'}
					onclick={() => (mode = 'dependencies')}>Dependencies</Button
				>
			</div>
			{#if error}<ErrorNote {error} />{/if}
			{#if dirty}<p class="text-sm text-warning" role="status">
					Save the current draft before testing it. Earlier results refer to a saved revision.
				</p>{/if}
			{#if mode === 'simulation'}
				{#if !trace && auth.hasPermission('simulation.run')}
					<div class="grid gap-3 lg:grid-cols-2">
						<label class="block text-xs font-medium"
							>Case name
							<input
								class="mt-1 w-full rounded-control border border-border p-2 text-sm"
								bind:value={scenarioName}
							/>
						</label>
						<label class="block text-xs font-medium"
							>Expected decision
							<select
								class="mt-1 w-full rounded-control border border-border p-2 text-sm"
								bind:value={expected}
							>
								<option value="">Exploratory test</option>
								{#each ['APPROVE', 'APPROVE_WITH_CONDITION', 'REJECT', 'MANUAL_REVIEW', 'FRAUD_INVESTIGATION', 'ERROR'] as decision (decision)}
									<option value={decision}>{decision}</option>
								{/each}
							</select>
						</label>
						<label class="block text-xs font-medium"
							>Scenario type
							<select
								class="mt-1 w-full rounded-control border border-border p-2 text-sm"
								bind:value={kind}
							>
								<option value="NORMAL">Normal</option><option value="BOUNDARY">Boundary</option
								><option value="NEGATIVE">Negative</option>
							</select>
						</label>
						<label class="block text-xs font-medium"
							>Expected reason codes (optional, comma separated)
							<input
								class="mt-1 w-full rounded-control border border-border p-2 text-sm"
								bind:value={reasons}
							/>
						</label>
					</div>
					<label class="block text-xs font-medium"
						>Synthetic application JSON
						<textarea
							class="mt-1 block h-40 w-full rounded-control border border-border p-2 font-mono text-xs"
							bind:value={payload}></textarea>
					</label>
					<div class="flex flex-wrap items-center gap-2">
						<Button size="sm" onclick={() => run(false)} disabled={dirty || running}
							>{running ? 'Running…' : 'Run saved revision'}</Button
						>
						<Button
							size="sm"
							variant="outline"
							disabled={!expected || running}
							onclick={addScenario}>Add to scenario suite</Button
						>
						<Button
							size="sm"
							variant="outline"
							disabled={!scenarios.length || dirty || running}
							onclick={() => run(true)}>Run suite ({scenarios.length})</Button
						>
					</div>
					{#each scenarios as item, index (index)}
						<div class="flex items-center gap-2 text-xs">
							<Button
								size="sm"
								variant="ghost"
								onclick={() => {
									scenarioName = item.name;
									payload = item.text;
									expected = item.expected;
									reasons = item.reasons;
									kind = item.kind;
								}}>{item.name} · {item.expected}</Button
							>
							<Button
								size="sm"
								variant="ghost"
								onclick={() => (scenarios = scenarios.filter((_, i) => i !== index))}>Remove</Button
							>
						</div>
					{/each}
				{/if}
				{#if batchId}<a
						class="text-sm text-primary-700 underline"
						href={appPath(`/simulations/${batchId}`)}>Open suite evidence {batchId}</a
					>{/if}
				{#if results.length}
					<div class="flex flex-wrap gap-2">
						{#each results as item (item.simulation_id)}
							<Button
								size="sm"
								variant={item === result ? 'default' : 'outline'}
								onclick={() => show(item)}
							>
								{item.simulation_id} · {item.draft_result.decision}
							</Button>
						{/each}
					</div>
				{/if}
				{#if result}
					{#if result.stale}<p class="text-sm text-warning" role="status">
							This result belongs to an earlier policy. Run the saved revision to refresh the
							evidence.
						</p>{/if}
					<div class="flex flex-wrap items-center gap-3 text-sm">
						<p>
							<strong>{result.draft_result.decision}</strong> · {result.draft_result.reason_codes.join(
								', '
							) || 'No reason codes'}
						</p>
						<Button
							size="sm"
							variant="outline"
							href={appPath(`/simulations/${result.simulation_id}`)}>Open evidence</Button
						>
						{#if auth.hasPermission('simulation.run') && result.draft_trace?.input_snapshot}
							<Button
								size="sm"
								variant="outline"
								onclick={() => {
									const input = result?.draft_trace?.input_snapshot;
									if (!input) return;
									payload = JSON.stringify(input, null, 2);
									expected = result?.expected?.decision ?? '';
									reasons = result?.expected?.reason_codes?.join(', ') ?? '';
									scenarioName = `Rerun ${result?.simulation_id}`;
								}}>Load saved input</Button
							>
						{/if}
						{#if result.evidence?.eligible && !result.stale && selected.status === 'DRAFT'}
							<Button
								size="sm"
								disabled={dirty}
								onclick={() => onEvidence(result?.simulation_id ?? '')}>Attach to approval</Button
							>
						{/if}
					</div>
					{#if result.evidence}<p class="text-sm">
							{result.evidence.expectations_passed}/{result.evidence.expectations_checked} expectations
							passed. {result.evidence.issues.join(' ')}
						</p>{/if}
				{/if}
				{#if coverage.length && results.length}
					<div class="flex flex-wrap items-center gap-2 text-xs">
						<span>Branches without a test</span>
						{#each coverage as edge (`${edge.from}/${edge.label}`)}
							<Button
								size="sm"
								variant="outline"
								onclick={() => {
									onFocusNode(edge.from);
									scenarioName = `${edge.from} · ${edge.label}`;
								}}>{edge.from} · {edge.label}</Button
							>
						{/each}
					</div>
				{/if}
				{#if steps.length}
					<div class="flex flex-wrap gap-2" aria-label="Executed steps">
						{#each steps as item (item.order)}
							<Button
								size="sm"
								variant={item === step ? 'default' : 'outline'}
								onclick={() => focus(item)}
								>{item.order}. {item.name} · {item.status}{item.taken_edge
									? ` · ${item.taken_edge}`
									: ''}</Button
							>
						{/each}
					</div>
					{#if step}<JsonBlock value={step} maxHeight="16rem" />{/if}
				{:else if trace || result}<p class="text-sm">This trace contains no executed steps.</p>{/if}
			{:else if mode === 'compare'}
				{#if dependencyError}<ErrorNote error={dependencyError} />{/if}
				{#if active && active.id !== selected.id}
					<h3 class="text-sm font-semibold">Saved v{active.version} → v{selected.version}</h3>
					{#each changes as change (change.key)}
						<div class="flex items-center gap-2 text-sm">
							{#if change.kind !== 'Removed'}<Button
									size="sm"
									variant="outline"
									onclick={() => onFocusNode(change.key)}>{change.label}</Button
								>
							{:else}<span>{change.label}</span>{/if}
							<span>{change.kind}</span>
						</div>
					{:else}<p class="text-sm">No graph changes.</p>{/each}
				{:else}<p class="text-sm">
						Select a saved revision with a distinct active version to compare its graph.
					</p>{/if}
				{#if componentChanges.length}
					<h3 class="text-sm font-semibold">Changed component dependencies</h3>
					{#each componentChanges as item (item.key)}
						<div class="flex flex-wrap items-center gap-2 text-xs">
							<Button size="sm" variant="outline" onclick={() => onFocusNode(item.key)}
								>{item.label}</Button
							>
							<span>{item.before || 'Changed paths'} → {item.after || 'Changed paths'}</span>
						</div>
					{/each}
				{/if}
				{#if result?.active_result}
					<h3 class="text-sm font-semibold">Same application</h3>
					{#each result.differences as difference (difference.field)}
						<p class="break-words text-sm">
							<strong>{difference.field}</strong> · {JSON.stringify(difference.active)} → {JSON.stringify(
								difference.draft
							)}
						</p>
					{:else}<p class="text-sm">The reported outputs are equal.</p>{/each}
					{#if different}<Button
							size="sm"
							variant="outline"
							onclick={() => {
								mode = 'simulation';
								focus(different!);
							}}>Inspect first differing step · {different.name}</Button
						>{/if}
				{:else if result?.comparison_status}<p class="text-sm">
						Comparison status · {result.comparison_status}
					</p>{/if}
			{:else}
				<h3 class="text-sm font-semibold">Inputs → strategy step → outputs</h3>
				{#if dependencies}<p class="break-all font-mono text-xs">
						{dependencies.policy_source} · {dependencies.policy_fingerprint}
					</p>{/if}
				{#if dependencyError}<ErrorNote error={dependencyError} />{/if}
				{#each selected.graph.nodes.filter((node) => !['START', 'END'].includes(node.node_type)) as node (node.node_key)}
					{@const observed = steps.find((item) => item.node_key === node.node_key)}
					{@const resolved = !trace ? dependencies?.nodes[node.node_key] : undefined}
					{@const inputs = resolved?.input_paths ?? knownInputs(node, observed)}
					{@const revision = observed?.reference_version ?? resolved?.reference_version}
					<div class="flex flex-wrap items-center gap-2 text-xs">
						<span
							>{inputs.length
								? inputs.join(' · ')
								: 'Inputs available in the component or execution trace'}</span
						>
						<span aria-hidden="true">→</span>
						<Button size="sm" variant="outline" onclick={() => onFocusNode(node.node_key)}
							>{node.name || node.node_key}</Button
						>
						{#if resolved?.output_paths.length}<span aria-hidden="true">→</span><span
								>{resolved.output_paths.join(' · ')}</span
							>{/if}
						{#each resolved?.rules ?? [] as rule (rule.rule_code)}<span
								class="rounded-control bg-surface-muted px-2 py-1"
								>{rule.rule_code} v{rule.version}</span
							>{/each}
						{#if node.reference_code}<span
								>{node.reference_code}{revision ? ` v${revision}` : ''}</span
							>{/if}
					</div>
				{/each}
			{/if}
		</div>
	{/if}
</section>
