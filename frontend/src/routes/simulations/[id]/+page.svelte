<script lang="ts">
	import { page } from '$app/state';
	import { appPath } from '$lib/app-path';
	import { api } from '$lib/api/client';
	import type { TraceStep } from '$lib/api/types';
	import ErrorNote from '$lib/components/ErrorNote.svelte';
	import JsonBlock from '$lib/components/JsonBlock.svelte';
	import PageHeader from '$lib/ui/PageHeader.svelte';
	import TraceTimeline from '$lib/ui/TraceTimeline.svelte';

	type Detail = {
		simulation_id: string;
		name: string;
		type: string;
		status: string;
		strategy_id: string;
		strategy_version_id: string;
		created_at: string;
		result: {
			expected?: Record<string, unknown>;
			draft_result?: Record<string, unknown>;
			active_result?: Record<string, unknown>;
			evidence?: { eligible: boolean; issues: string[] };
			scenario_results?: {
				record_index: number;
				scenario_type: string;
				expected: Record<string, unknown>;
				actual: Record<string, unknown>;
				issues: string[];
			}[];
			[key: string]: unknown;
		};
		trace: { draft_trace?: { steps: TraceStep[] }; active_trace?: { steps: TraceStep[] } };
		differences: Record<string, unknown>[] | null;
	};
	let detail = $state<Detail | null>(null);
	let strategyLink = $state('');
	let error = $state<unknown>(null);

	$effect(() => {
		const id = page.params.id;
		const cleanup = new AbortController();
		detail = null;
		strategyLink = '';
		error = null;
		api<Detail>(`/v1/simulations/${encodeURIComponent(id ?? '')}`, { signal: cleanup.signal })
			.then((value) => {
				if (cleanup.signal.aborted) return;
				detail = value;
				strategyLink = appPath(
					`/strategies/${value.strategy_id}?version=${value.strategy_version_id}&simulation=${encodeURIComponent(value.simulation_id)}`
				);
			})
			.catch((err) => {
				if (!cleanup.signal.aborted) error = err;
			});
		return () => cleanup.abort();
	});
</script>

<PageHeader
	title={detail?.simulation_id ?? 'Simulation evidence'}
	description={detail?.name || 'Saved result and execution evidence'}
/>
{#if error}<ErrorNote {error} />
{:else if detail}
	<div class="mb-4 flex flex-wrap items-center gap-4 text-sm">
		<span>{detail.type} · {detail.status} · {new Date(detail.created_at).toLocaleString()}</span>
		{#if strategyLink}<a class="text-primary-700 underline" href={strategyLink}
				>Open strategy and evidence</a
			>{/if}
		<a class="text-primary-700 underline" href={appPath('/admin')}>Approval inbox</a>
	</div>
	<section class="space-y-3 rounded-card border border-border bg-surface p-4">
		{#if detail.result.evidence}
			<p class="text-sm font-medium" role="status">
				{detail.result.evidence.eligible ? 'Eligible for approval' : 'Exploratory evidence'}
			</p>
			{#if detail.result.evidence.issues.length}<p class="text-sm text-warning">
					{detail.result.evidence.issues.join(', ')}
				</p>{/if}
		{/if}
		{#if detail.result.draft_result}
			<div class="grid gap-3 md:grid-cols-3">
				{#if detail.result.expected}
					<div>
						<h2 class="mb-2 font-semibold">Expected</h2>
						<JsonBlock value={detail.result.expected} />
					</div>
				{/if}
				<div>
					<h2 class="mb-2 font-semibold">Actual</h2>
					<JsonBlock value={detail.result.draft_result} />
				</div>
				{#if detail.result.active_result}
					<div>
						<h2 class="mb-2 font-semibold">Active</h2>
						<JsonBlock value={detail.result.active_result} />
					</div>
				{/if}
			</div>
		{:else if detail.result.scenario_results?.length}
			<h2 class="font-semibold">Scenario results</h2>
			{#each detail.result.scenario_results as item (item.record_index)}
				<details class="rounded-control border border-border p-2">
					<summary class="cursor-pointer text-sm"
						>Case {item.record_index + 1} · {item.scenario_type} · {item.issues.length
							? 'Needs attention'
							: 'Passed'}</summary
					>
					<div class="mt-2 grid gap-2 md:grid-cols-2">
						<div>
							<h3 class="text-sm font-medium">Expected</h3>
							<JsonBlock value={item.expected} />
						</div>
						<div>
							<h3 class="text-sm font-medium">Actual</h3>
							<JsonBlock value={item.actual} />
						</div>
					</div>
				</details>
			{/each}
		{/if}
		<details>
			<summary class="cursor-pointer text-sm font-semibold">Full saved result</summary><JsonBlock
				value={detail.result}
			/>
		</details>
		{#if detail.differences?.length}
			<h2 class="font-semibold">Differences</h2>
			<JsonBlock value={detail.differences} />
		{/if}
		{#if detail.trace.draft_trace?.steps?.length}
			<h2 class="font-semibold">Target execution</h2>
			<TraceTimeline steps={detail.trace.draft_trace.steps} />
		{/if}
		{#if detail.trace.active_trace?.steps?.length}
			<h2 class="font-semibold">Active execution</h2>
			<TraceTimeline steps={detail.trace.active_trace.steps} />
		{/if}
	</section>
{:else}<p role="status">Loading saved evidence…</p>{/if}
