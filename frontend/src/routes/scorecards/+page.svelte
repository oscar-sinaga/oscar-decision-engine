<script lang="ts">
	import { page } from '$app/state';
	import { api } from '$lib/api/client';
	import type { ConfigEntity, ConfigVersion, Meta, Strategy } from '$lib/api/types';
	import { appPath } from '$lib/app-path';
	import { auth } from '$lib/auth.svelte';
	import ErrorNote from '$lib/components/ErrorNote.svelte';
	import { Button } from '$lib/components/ui/button';
	import PageHeader from '$lib/ui/PageHeader.svelte';
	import { confirmAction } from '$lib/ui/confirm';
	import { toast } from 'svelte-sonner';
	import { canonical } from '$lib/flow/evidence';

	type Band = { min_score: number | undefined; risk_grade: string };
	let items = $state<ConfigEntity[]>([]);
	let selected = $state<ConfigEntity | null>(null);
	let version = $state<ConfigVersion | null>(null);
	let features = $state<Meta['features']>([]);
	let usedBy = $state<Strategy[]>([]);
	let config = $state<Record<string, unknown>>({});
	let bands = $state<Band[]>([]);
	let code = $state('');
	let name = $state('');
	let tested = $state<number | undefined>();
	let busy = $state(false);
	let error = $state<unknown>(null);
	const canEdit = $derived(auth.hasPermission('rule.create'));
	const canApprove = $derived(auth.hasPermission('rule.approve'));
	const editable = $derived(canEdit && (!selected || version?.status === 'DRAFT'));
	const changed = $derived(canonical({ ...config, bands }) !== canonical(version?.config ?? {}));
	const result = $derived(
		tested === undefined
			? null
			: ([...bands]
					.sort((a, b) => (b.min_score ?? Infinity) - (a.min_score ?? Infinity))
					.find((band) => band.min_score !== undefined && tested! >= band.min_score)?.risk_grade ??
					String(config.below_bands_risk_grade ?? 'E'))
	);
	const invalid = $derived(
		!bands.length ||
			bands.some(
				(band) =>
					band.min_score === undefined ||
					!Number.isFinite(band.min_score) ||
					!band.risk_grade.trim()
			) ||
			new Set(bands.map((band) => band.min_score)).size !== bands.length
	);

	function choose(next: ConfigEntity | null, id?: string) {
		selected = next;
		version =
			next?.versions.find((item) => item.id === id) ??
			next?.versions.find((item) => item.status === 'DRAFT') ??
			next?.versions.find((item) => item.status === 'PENDING_APPROVAL') ??
			next?.versions.find((item) => item.status === 'ACTIVE') ??
			next?.versions[0] ??
			null;
		const stored = version
			? structuredClone($state.snapshot(version.config))
			: {
					score_field: 'model_outputs.credit_score',
					model_version_field: 'model_outputs.model_version',
					below_bands_risk_grade: 'E',
					missing_score_decision: 'MANUAL_REVIEW'
				};
		const { bands: storedBands, ...fields } = stored as Record<string, unknown>;
		config = fields;
		bands = Array.isArray(storedBands)
			? (storedBands as Band[])
			: [{ min_score: 650, risk_grade: 'B' }];
	}
	async function load(id: string | null, revision?: string) {
		try {
			const [list, meta] = await Promise.all([
				api<ConfigEntity[]>('/v1/scorecards'),
				api<Meta>('/v1/meta')
			]);
			items = list;
			features = meta.features;
			choose(list.find((item) => item.id === id) ?? list[0] ?? null, revision);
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
								(node) => node.node_type === 'SCORECARD' && node.reference_code === selectedCode
							)
						)
					);
			})
			.catch(() => {});
		return () => cancel.abort();
	});

	async function act(action: 'new' | 'copy' | 'save' | 'submit-approval' | 'activate' | 'reject') {
		if (busy) return;
		let reason = '';
		if (action === 'activate' || action === 'reject') {
			const answer = await confirmAction({
				title: `${action === 'activate' ? 'Activate' : 'Reject'} scorecard version?`,
				body: selected?.name ?? '',
				confirmLabel: action === 'activate' ? 'Activate' : 'Reject',
				requireReason: true
			});
			if (!answer.ok) return;
			reason = answer.reason ?? '';
		}
		error = null;
		busy = true;
		const values = { ...config, bands };
		try {
			if (action === 'new') {
				const created = await api<ConfigEntity>('/v1/scorecards', {
					body: { code, name, config: values }
				});
				await load(created.id);
			} else if (selected && version) {
				const root = `/v1/scorecards/${selected.id}/versions`;
				const current = `${root}/${version.id}`;
				const updated = await api<ConfigVersion>(
					action === 'copy' ? root : action === 'save' ? current : `${current}/${action}`,
					{
						method: action === 'save' ? 'PUT' : 'POST',
						body:
							action === 'copy' || action === 'save'
								? { config: values }
								: action === 'submit-approval'
									? undefined
									: { reason }
					}
				);
				await load(selected.id, updated.id);
			}
			toast.success('Scorecard updated');
		} catch (err) {
			error = err;
		} finally {
			busy = false;
		}
	}
</script>

<PageHeader
	title="Scorecards"
	description="Map a model score to a grade and check the edges of each band."
/>
{#if error}<ErrorNote {error} />{/if}
<section class="max-w-3xl space-y-4 rounded-card border border-border bg-surface p-4">
	<div class="grid gap-3 sm:grid-cols-2">
		<label class="block text-sm"
			>Scorecard
			<select
				class="mt-1 block w-full rounded-control border border-border p-2"
				value={selected?.id ?? ''}
				onchange={(event) =>
					choose(items.find((item) => item.id === event.currentTarget.value) ?? null)}
			>
				<option value="">New scorecard</option>
				{#each items as item (item.id)}<option value={item.id}>{item.name} · {item.code}</option
					>{/each}
			</select>
		</label>
		{#if selected}
			<label class="block text-sm"
				>Version
				<select
					class="mt-1 block w-full rounded-control border border-border p-2"
					value={version?.id}
					onchange={(event) => choose(selected, event.currentTarget.value)}
				>
					{#each selected.versions as item (item.id)}<option value={item.id}
							>v{item.version} · {item.status}</option
						>{/each}
				</select>
			</label>
		{/if}
	</div>
	{#if usedBy.length}
		<div class="flex flex-wrap items-center gap-2 text-sm">
			<span>Referenced by</span>
			{#each usedBy as item (item.id)}<a
					class="text-primary-700 underline"
					href={appPath(`/strategies/${item.id}`)}>{item.name}</a
				>{/each}
		</div>
	{/if}
	{#if !selected && canEdit}
		<div class="grid gap-3 sm:grid-cols-2">
			<label class="text-sm"
				>Code<input
					class="mt-1 block w-full rounded-control border border-border p-2"
					bind:value={code}
				/></label
			>
			<label class="text-sm"
				>Name<input
					class="mt-1 block w-full rounded-control border border-border p-2"
					bind:value={name}
				/></label
			>
		</div>
	{/if}
	<div class="grid gap-3 sm:grid-cols-2">
		<label class="block text-sm"
			>Score feature
			<select
				class="mt-1 block w-full rounded-control border border-border p-2"
				disabled={!editable}
				value={config.score_field}
				onchange={(event) => (config.score_field = event.currentTarget.value)}
			>
				{#if typeof config.score_field === 'string' && !features.some((item) => item.path === config.score_field)}<option
						value={config.score_field}>{config.score_field}</option
					>{/if}
				{#each features.filter((item) => item.data_type === 'NUMBER' || item.path === config.score_field) as feature (feature.path)}<option
						value={feature.path}>{feature.path}</option
					>{/each}
			</select>
		</label>
		<label class="block text-sm"
			>Grade below all bands
			<input
				class="mt-1 block w-full rounded-control border border-border p-2"
				maxlength="5"
				disabled={!editable}
				value={String(config.below_bands_risk_grade ?? 'E')}
				onchange={(event) => (config.below_bands_risk_grade = event.currentTarget.value)}
			/>
		</label>
	</div>
	{#each bands as band, index (index)}
		<div class="flex flex-wrap items-end gap-2 text-sm">
			<label
				>Minimum score (inclusive)
				<input
					class="mt-1 block w-40 rounded-control border border-border p-2"
					type="number"
					step="any"
					disabled={!editable}
					bind:value={band.min_score}
				/>
			</label>
			<label
				>Risk grade
				<input
					class="mt-1 block w-24 rounded-control border border-border p-2"
					maxlength="5"
					disabled={!editable}
					bind:value={band.risk_grade}
				/>
			</label>
			{#if editable}<Button
					size="sm"
					variant="outline"
					disabled={bands.length < 2}
					onclick={() => (bands = bands.filter((_, i) => i !== index))}>Remove</Button
				>{/if}
		</div>
	{/each}
	{#if editable}<Button
			size="sm"
			variant="outline"
			onclick={() => (bands = [...bands, { min_score: undefined, risk_grade: '' }])}
			>Add band</Button
		>{/if}
	{#if invalid && editable}<p class="text-sm text-danger">
			Each band needs a distinct minimum and a grade.
		</p>{/if}
	<div class="flex flex-wrap items-end gap-3 border-t border-border pt-3">
		<label class="text-sm"
			>Preview score
			<input
				class="mt-1 block w-40 rounded-control border border-border p-2"
				type="number"
				step="any"
				bind:value={tested}
			/>
		</label>
		{#if tested !== undefined}<output class="text-sm font-semibold">Grade {result}</output>{/if}
	</div>
	<div class="flex flex-wrap gap-2">
		{#if canEdit && !selected}
			<Button size="sm" disabled={busy || invalid || !code || !name} onclick={() => act('new')}
				>Create scorecard</Button
			>
		{:else if canEdit && version?.status === 'DRAFT'}
			<Button size="sm" disabled={busy || invalid || !changed} onclick={() => act('save')}
				>Save draft</Button
			>
			<Button
				size="sm"
				variant="outline"
				disabled={busy || changed}
				onclick={() => act('submit-approval')}>Submit for approval</Button
			>
		{:else if canEdit && version && version.status !== 'PENDING_APPROVAL'}
			<Button
				size="sm"
				disabled={busy ||
					invalid ||
					selected?.versions.some((v) => ['DRAFT', 'PENDING_APPROVAL'].includes(v.status))}
				onclick={() => act('copy')}>Start new draft</Button
			>
		{/if}
		{#if canApprove && version?.status === 'PENDING_APPROVAL'}
			<Button size="sm" disabled={busy} onclick={() => act('activate')}>Approve & activate</Button>
			<Button size="sm" variant="outline" disabled={busy} onclick={() => act('reject')}
				>Reject</Button
			>
		{/if}
	</div>
</section>
