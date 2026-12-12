<script lang="ts">
	import type { BatchSimulationResponse as Result } from '$lib/api/types';
	import { api } from '$lib/api/client';
	import { Button } from '$lib/components/ui/button';
	import { download } from '$lib/batch';
	import { toast } from 'svelte-sonner';
	import { formatPercent } from '$lib/format';
	let { result, original, change }: { result: Result; original: Result | null; change: string } =
		$props();
	let busy = $state(false),
		onlyMissed = $state(false);
	const missed = $derived(result.rule_coverage.filter((c) => !c.evaluated));
	async function report(format: 'xlsx' | 'pdf') {
		busy = true;
		const current = result;
		try {
			const tools = await import('$lib/batch-report');
			await api('/v1/simulations/' + current.simulation_id + '/exports', {
				method: 'POST',
				query: { format }
			});
			if (current !== result) return;
			const rows = tools.reportRows(current, change, original);
			if (format === 'pdf') tools.printReport(rows);
			else download(tools.workbook(rows), 'simulation-' + current.simulation_id + '.xlsx');
		} catch {
			toast.error('Report unavailable. Check your session and try again.');
		} finally {
			busy = false;
		}
	}
</script>

<div class="my-4 space-y-3 text-xs">
	<div class="flex flex-wrap gap-2">
		<Button variant="outline" size="sm" disabled={busy} onclick={() => report('xlsx')}
			>Export Excel</Button
		>
		<Button variant="outline" size="sm" disabled={busy} onclick={() => report('pdf')}
			>Print / Save PDF</Button
		>
	</div>
	{#if original}
		<div class="rounded-control bg-surface-sunken p-3">
			<strong>What-if · {change}</strong>
			<p>
				Candidate approval across all cases · {formatPercent(original.target.approval_rate)} → {formatPercent(
					result.target.approval_rate
				)}
			</p>
			{#each Array.from(new Set( [...Object.keys(original.target.decision_counts), ...Object.keys(result.target.decision_counts)] )) as decision (decision)}
				<p>
					{decision} · {original.target.decision_counts[decision] ?? 0} → {result.target
						.decision_counts[decision] ?? 0}
				</p>
			{/each}
		</div>
	{/if}
	{#if result.decision_shifts.length}
		<h3 class="font-semibold">Decision movement · share of paired cases</h3>
		{#each result.decision_shifts as shift (shift.from_decision + '-' + shift.to_decision)}
			<div>
				<p>{shift.from_decision} → {shift.to_decision} · {shift.count}</p>
				<div class="mt-1 h-2 rounded-full bg-surface-sunken">
					<div
						class="h-full rounded-full"
						class:bg-primary-600={shift.from_decision !== shift.to_decision}
						class:bg-slate-400={shift.from_decision === shift.to_decision}
						style:width={(100 * shift.count) / result.comparison.paired_count + '%'}
					></div>
				</div>
			</div>
		{/each}
	{/if}
	<h3 class="font-semibold">
		Rule coverage · {missed.length} of {result.rule_coverage.length} untested
	</h3>
	{#if result.rule_coverage.length}
		<label><input type="checkbox" bind:checked={onlyMissed} /> Show only untested rules</label>
		<div class="max-h-64 overflow-auto">
			<table class="w-full text-left">
				<thead><tr><th>Rule / step</th><th>Evaluated</th><th>Matched</th></tr></thead><tbody>
					{#each onlyMissed ? missed : result.rule_coverage as c ([c.node, c.code, c.version].join('/'))}
						<tr class="border-t border-border"
							><td class="py-2">{c.code} v{c.version} · {c.node}</td><td
								>{c.evaluated || 'Untested'}</td
							><td>{c.matched}</td></tr
						>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
</div>
