<script lang="ts">
	import { Handle, Position, type NodeProps } from '@xyflow/svelte';
	import { cn } from '$lib/utils';
	import type { StrategyFlowNode } from './types';

	let { data, selected }: NodeProps<StrategyFlowNode> = $props();
	const isCondition = $derived(data.nodeType === 'CONDITION');
	const isTerminal = $derived(data.nodeType === 'START' || data.nodeType === 'END');
	const icon = $derived(
		{
			START: '▶',
			END: '■',
			VALIDATION: '✓',
			CALCULATION: '∑',
			RULE_SET: 'R',
			SCORECARD: '#',
			DECISION_TABLE: '▦',
			CONDITION: '?'
		}[data.nodeType] ?? '•'
	);
	const tone = $derived(
		{
			START: 'border-success/40 text-success bg-success-bg',
			END: 'border-neutral/40 text-text-muted bg-neutral-bg',
			VALIDATION: 'border-info/40 text-info bg-info-bg',
			CALCULATION: 'border-special/40 text-special bg-special-bg',
			RULE_SET: 'border-primary-500/40 text-primary-700 bg-primary-50',
			SCORECARD: 'border-warning/40 text-warning bg-warning-bg',
			DECISION_TABLE: 'border-success/40 text-success bg-success-bg',
			CONDITION: 'border-special/40 text-special bg-special-bg'
		}[data.nodeType] ?? 'border-border bg-surface'
	);
	const fields = $derived(data.config.calculations ?? data.config.required_fields);
</script>

<div
	class={cn(
		'relative w-48 rounded-card border border-border bg-surface p-3 shadow-card transition-shadow',
		selected && 'ring-2 ring-primary-500 ring-offset-2',
		data.invalid && 'border-danger ring-2 ring-danger/20',
		data.traceStatus && data.traceStatus !== 'Not visited' && 'border-primary-500',
		data.traceStatus === 'Not visited' && 'bg-surface-muted text-text-muted'
	)}
>
	{#if data.nodeType !== 'START'}
		<Handle type="target" position={Position.Left} />
	{/if}
	<div class="flex items-start gap-2.5">
		<span
			class={cn(
				'grid size-7 shrink-0 place-items-center rounded-control border text-xs font-bold',
				tone
			)}
			aria-hidden="true">{icon}</span
		>
		<div class={cn('min-w-0', isCondition && 'pr-8')}>
			<div class="text-[10px] font-medium uppercase tracking-wide text-text-muted">
				{data.nodeType.replaceAll('_', ' ')}
			</div>
			<div class="truncate text-xs font-semibold text-text" title={data.name}>
				{data.name || data.nodeType}
			</div>
		</div>
	</div>
	{#if data.traceStatus}
		<div class="mt-2 text-[10px] font-semibold text-text-muted">{data.traceStatus}</div>
	{:else if data.referenceCode}
		<div class="mt-2 truncate font-mono text-[10px] text-primary-700" title={data.referenceCode}>
			{data.referenceCode}
		</div>
	{:else if Array.isArray(fields) && fields.length}
		<div class="mt-2 text-[10px] text-text-muted">
			{fields.length}
			{data.nodeType === 'CALCULATION' ? 'calculations' : 'required fields'}
		</div>
	{/if}
	{#if !isTerminal && data.onError !== 'FAIL'}
		<div class="mt-1 text-[10px] text-text-muted">
			On error: {data.onError.replaceAll('_', ' ')}
		</div>
	{/if}
	{#if data.nodeType !== 'END'}
		{#if isCondition}
			<span
				class="absolute top-[35%] right-3 -translate-y-1/2 text-[9px] font-semibold text-success"
				>TRUE</span
			>
			<span class="absolute top-[75%] right-3 -translate-y-1/2 text-[9px] font-semibold text-danger"
				>FALSE</span
			>
			<Handle
				id="TRUE"
				type="source"
				position={Position.Right}
				style="top:35%;background:var(--color-success)"
			/>
			<Handle
				id="FALSE"
				type="source"
				position={Position.Right}
				style="top:75%;background:var(--color-danger)"
			/>
		{:else}
			<Handle type="source" position={Position.Right} />
		{/if}
	{/if}
</div>
