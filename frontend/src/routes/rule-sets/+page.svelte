<script lang="ts">
	import { page } from '$app/state';
	import { api } from '$lib/api/client';
	import type { Rule, RuleSet, Strategy } from '$lib/api/types';
	import { appPath } from '$lib/app-path';
	import { auth } from '$lib/auth.svelte';
	import ErrorNote from '$lib/components/ErrorNote.svelte';
	import { Button } from '$lib/components/ui/button';
	import PageHeader from '$lib/ui/PageHeader.svelte';
	import { toast } from 'svelte-sonner';
	let items = $state<RuleSet[]>([]);
	let rules = $state<Rule[]>([]);
	let usedBy = $state<Strategy[]>([]);
	let selected = $state<RuleSet | null>(null);
	let members = $state<string[]>([]);
	let next = $state('');
	let code = $state('');
	let name = $state('');
	let busy = $state(false);
	let error = $state<unknown>(null);
	const canEdit = $derived(auth.hasPermission('rule.create'));

	function choose(item: RuleSet | null) {
		selected = item;
		members = item ? [...item.rule_codes] : [];
		code = '';
		name = item ? `${item.name} copy` : '';
	}
	async function load(id: string | null) {
		try {
			[items, rules] = await Promise.all([
				api<RuleSet[]>('/v1/rule-sets'),
				api<Rule[]>('/v1/rules')
			]);
			choose(items.find((item) => item.id === id) ?? items[0] ?? null);
		} catch (err) {
			error = err;
		}
	}
	$effect(() => {
		void load(page.url.searchParams.get('id'));
	});
	$effect(() => {
		const selectedCode = selected?.code;
		const cancel = new AbortController();
		usedBy = [];
		if (!selectedCode || !auth.hasPermission('strategy.view')) return;
		api<Strategy[]>('/v1/strategies', { signal: cancel.signal })
			.then((list) =>
				Promise.all(
					list.map((item) => api<Strategy>(`/v1/strategies/${item.id}`, { signal: cancel.signal }))
				)
			)
			.then((list) => {
				if (!cancel.signal.aborted)
					usedBy = list.filter((item) =>
						item.versions?.some((v) =>
							v.graph.nodes.some(
								(node) => node.node_type === 'RULE_SET' && node.reference_code === selectedCode
							)
						)
					);
			})
			.catch(() => {});
		return () => cancel.abort();
	});

	function move(index: number, delta: number) {
		const copy = [...members];
		const target = index + delta;
		[copy[target], copy[index]] = [copy[index], copy[target]];
		members = copy;
	}
	async function save(copy: boolean) {
		if (busy || !members.length || (copy && (!code || !name)) || (!copy && !selected)) return;
		error = null;
		busy = true;
		try {
			const item = await api<RuleSet>(
				copy ? '/v1/rule-sets' : `/v1/rule-sets/${selected?.id}/members`,
				{
					method: copy ? 'POST' : 'PUT',
					body: copy ? { code, name, rule_codes: members } : { rule_codes: members }
				}
			);
			await load(item.id);
			toast.success(copy ? 'Rule set created' : 'Rule order saved');
		} catch (err) {
			error = err;
		} finally {
			busy = false;
		}
	}
</script>

<PageHeader
	title="Rule Sets"
	description="Arrange the rules that execute together in a strategy step."
/>
{#if error}<ErrorNote {error} />{/if}
<section class="max-w-3xl space-y-4 rounded-card border border-border bg-surface p-4">
	<label class="block text-sm"
		>Rule set
		<select
			class="mt-1 block w-full rounded-control border border-border p-2"
			value={selected?.id ?? ''}
			onchange={(event) =>
				choose(items.find((item) => item.id === event.currentTarget.value) ?? null)}
		>
			<option value="">New rule set</option>
			{#each items as item (item.id)}<option value={item.id}>{item.name} · {item.code}</option
				>{/each}
		</select>
	</label>
	{#if usedBy.length}
		<div class="flex flex-wrap items-center gap-2 text-sm">
			<span>Referenced by</span>
			{#each usedBy as item (item.id)}<a
					class="text-primary-700 underline"
					href={appPath(`/strategies/${item.id}`)}>{item.name}</a
				>{/each}
		</div>
	{/if}
	<ol class="space-y-2" aria-label="Rule execution order">
		{#each members as member, index (member)}
			<li
				class="flex flex-wrap items-center gap-2 rounded-control border border-border px-3 py-2 text-sm"
			>
				<div class="min-w-32 flex-1">{index + 1}. {member}</div>
				{#if canEdit}
					<Button size="sm" variant="outline" disabled={index === 0} onclick={() => move(index, -1)}
						>Move up</Button
					>
					<Button
						size="sm"
						variant="outline"
						disabled={index === members.length - 1}
						onclick={() => move(index, 1)}>Move down</Button
					>
					<Button
						size="sm"
						variant="ghost"
						onclick={() => (members = members.filter((code) => member !== code))}>Remove</Button
					>
				{/if}
			</li>
		{/each}
	</ol>
	{#if canEdit}
		<div class="flex flex-wrap items-end gap-2">
			<label class="text-sm"
				>Add rule
				<select class="mt-1 block rounded-control border border-border p-2" bind:value={next}>
					<option value="">Select a rule</option>
					{#each rules.filter((rule) => !members.includes(rule.rule_code)) as rule (rule.id)}<option
							value={rule.rule_code}>{rule.rule_code}</option
						>{/each}
				</select>
			</label>
			<Button
				size="sm"
				disabled={!next || members.includes(next)}
				onclick={() => {
					members = [...members, next];
					next = '';
				}}>Add</Button
			>
			{#if selected}<Button
					size="sm"
					variant="outline"
					disabled={busy || !members.length}
					onclick={() => save(false)}>Save order</Button
				>{/if}
		</div>
		<div class="flex flex-wrap items-end gap-2 border-t border-border pt-4">
			<label class="text-sm"
				>New code<input
					class="mt-1 block rounded-control border border-border p-2"
					bind:value={code}
					placeholder="AFFORDABILITY_V2"
				/></label
			>
			<label class="text-sm"
				>Name<input
					class="mt-1 block rounded-control border border-border p-2"
					bind:value={name}
				/></label
			>
			<Button
				size="sm"
				disabled={busy || !code || !name || !members.length}
				onclick={() => save(true)}>Create rule set</Button
			>
		</div>
	{/if}
</section>
