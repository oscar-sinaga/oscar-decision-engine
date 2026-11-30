<script lang="ts">
	import { appPath } from '$lib/app-path';

	import { untrack } from 'svelte';
	import { beforeNavigate } from '$app/navigation';
	import { page } from '$app/state';
	import {
		Background,
		BackgroundVariant,
		Controls,
		MiniMap,
		SvelteFlow,
		type Connection,
		type Viewport
	} from '@xyflow/svelte';
	import '@xyflow/svelte/dist/style.css';
	import { api, ApiError } from '$lib/api/client';
	import type {
		ConfigEntity,
		Meta,
		Rule,
		RuleSet,
		Strategy,
		StrategyGraph,
		StrategyVersion
	} from '$lib/api/types';
	import { auth } from '$lib/auth.svelte';
	import ConditionBuilder from '$lib/components/ConditionBuilder.svelte';
	import ErrorNote from '$lib/components/ErrorNote.svelte';
	import PageHeader from '$lib/ui/PageHeader.svelte';
	import StatusBadge from '$lib/ui/StatusBadge.svelte';
	import { confirmAction } from '$lib/ui/confirm';
	import { toast } from 'svelte-sonner';
	import { autoLayout, reachableNodes } from '$lib/flow/layout';
	import {
		connectionToEdge,
		flowToGraph,
		graphToFlow,
		graphSignature,
		validateFlowGraph,
		type GraphIssue
	} from '$lib/flow/serializers';
	import StrategyEvidence from '$lib/flow/StrategyEvidence.svelte';
	import StrategyNodeComponent from '$lib/flow/StrategyNode.svelte';
	import {
		defaultGraphNode,
		EDITABLE_NODE_TYPES,
		type StrategyFlowEdge,
		type StrategyFlowNode
	} from '$lib/flow/types';
	import { builderConditionToJson, jsonToBuilder, type BuilderCondition } from '$lib/rule-format';

	const nodeTypes = { strategy: StrategyNodeComponent };
	let strategy = $state<Strategy | null>(null);
	let meta = $state<Meta | null>(null);
	let ruleSets = $state<RuleSet[]>([]);
	let rules = $state<Rule[]>([]);
	let scorecards = $state<ConfigEntity[]>([]);
	let decisionTables = $state<ConfigEntity[]>([]);
	let error = $state<unknown>(null);
	let actionError = $state<unknown>(null);
	let selected = $state<StrategyVersion | null>(null);
	let nodes = $state.raw<StrategyFlowNode[]>([]);
	let edges = $state.raw<StrategyFlowEdge[]>([]);
	let selectedNodeId = $state<string | null>(null);
	let selectedEdgeId = $state<string | null>(null);
	let issues = $state<GraphIssue[]>([]);
	let editorNote = $state('');
	let submitSimId = $state('');
	let paletteOpen = $state(false);
	let showOutline = $state(false);
	let search = $state('');
	let canvas = $state<HTMLElement>();
	let viewport = $state<Viewport>({ x: 26, y: 90, zoom: 1 });
	let savedGraph = $state.raw<StrategyGraph>({ nodes: [], edges: [] });
	let saving = $state(false);
	let traceStatuses = $state.raw<Record<string, string>>({});
	let takenEdges = $state.raw<Record<string, string>>({});
	type Edit = { graph: StrategyGraph; note: string };
	let undoStack = $state.raw<Edit[]>([]);
	let redoStack = $state.raw<Edit[]>([]);
	let beforeDrag: Edit | null = null;
	let requestSerial = 0;
	let insertType = $state<string>('VALIDATION');
	let inspectorOpen = $state(false);
	let conditionState = $state<BuilderCondition>({
		kind: 'group',
		logic: 'all',
		children: [{ kind: 'condition', field: '', operator: '=', value: '', negated: false }],
		negated: false
	});

	const canCreate = $derived(auth.hasPermission('strategy.create'));
	const canActivate = $derived(auth.hasPermission('strategy.activate'));
	const editable = $derived(Boolean(canCreate && selected?.status === 'DRAFT' && !saving));
	const workingGraph = $derived(flowToGraph(nodes, edges));
	const logicChanged = $derived(
		graphSignature(workingGraph, false) !== graphSignature(savedGraph, false)
	);
	const dirty = $derived(
		editable &&
			(logicChanged ||
				graphSignature(workingGraph) !== graphSignature(savedGraph) ||
				editorNote !== (selected?.version_note ?? ''))
	);
	const sortedNodes = $derived(
		[...nodes].sort((a, b) => a.position.x - b.position.x || a.position.y - b.position.y)
	);
	const outline = $derived(
		sortedNodes.filter((node) =>
			[node.data.name, node.id, node.data.nodeType, node.data.referenceCode].some((part) =>
				part?.toLowerCase().includes(search.trim().toLowerCase())
			)
		)
	);
	beforeNavigate(({ cancel }) => {
		if (dirty && !window.confirm('Leave this draft and discard unsaved changes?')) cancel();
	});
	const hasLegacyCalculations = $derived(
		nodes.some(
			(node) => node.data.nodeType === 'CALCULATION' && 'derived_features' in node.data.config
		)
	);
	const selectedNode = $derived(nodes.find((node) => node.id === selectedNodeId) ?? null);
	const selectedEdge = $derived(edges.find((edge) => edge.id === selectedEdgeId) ?? null);
	const legacyCalculations = $derived(selectedNode?.data.config.derived_features);
	const ruleIdsByCode = $derived(new Map(rules.map((rule) => [rule.rule_code, rule.id])));
	const selectedRuleSet = $derived(
		selectedNode?.data.nodeType === 'RULE_SET'
			? (ruleSets.find((item) => item.code === selectedNode.data.referenceCode) ?? null)
			: null
	);
	const selectedTableId = $derived(
		selectedNode?.data.nodeType === 'DECISION_TABLE'
			? (decisionTables.find((item) => item.code === selectedNode.data.referenceCode)?.id ?? null)
			: null
	);
	const referenceOptions = $derived.by(() => {
		if (!selectedNode) return [] as { code: string; label: string }[];
		if (selectedNode.data.nodeType === 'RULE_SET') {
			return ruleSets.map((item) => ({ code: item.code, label: `${item.code} — ${item.name}` }));
		}
		if (selectedNode.data.nodeType === 'SCORECARD') {
			return scorecards.map((item) => ({ code: item.code, label: `${item.code} — ${item.name}` }));
		}
		if (selectedNode.data.nodeType === 'DECISION_TABLE') {
			return decisionTables.map((item) => ({
				code: item.code,
				label: `${item.code} — ${item.name}`
			}));
		}
		return [];
	});

	function applyVersion(version: StrategyVersion | null) {
		const switching = selected?.id !== version?.id;
		selected = version;
		const flow = graphToFlow(version?.graph, version?.status !== 'DRAFT');
		nodes = flow.nodes;
		edges = flow.edges;
		selectedNodeId = null;
		selectedEdgeId = null;
		issues = [];
		editorNote = version?.version_note ?? '';
		savedGraph = flowToGraph(flow.nodes, flow.edges);
		undoStack = [];
		redoStack = [];
		if (switching) {
			submitSimId = '';
			traceStatuses = {};
			takenEdges = {};
			const start = nodes.find((node) => node.data.nodeType === 'START');
			viewport = { x: 26 - (start?.position.x ?? 0), y: 90 - (start?.position.y ?? 0), zoom: 1 };
		}
	}

	async function load(inPage = false) {
		const strategyId = page.params.id;
		const requestedVersionId = inPage ? selected?.id : page.url.searchParams.get('version');
		const serial = ++requestSerial;
		error = null;
		try {
			const [strategyResult, metaResult, ruleSetResult, ruleResult, scorecardResult, tableResult] =
				await Promise.all([
					api<Strategy>(`/v1/strategies/${strategyId}`),
					api<Meta>('/v1/meta'),
					api<RuleSet[]>('/v1/rule-sets'),
					api<Rule[]>('/v1/rules'),
					api<ConfigEntity[]>('/v1/scorecards'),
					api<ConfigEntity[]>('/v1/decision-tables')
				]);
			if (serial !== requestSerial) return;
			strategy = strategyResult;
			meta = metaResult;
			ruleSets = ruleSetResult;
			rules = ruleResult;
			scorecards = scorecardResult;
			decisionTables = tableResult;
			const versions = strategy.versions ?? [];
			applyVersion(
				versions.find((version) => version.id === requestedVersionId) ??
					versions.find((version) => version.id === selected?.id) ??
					versions[versions.length - 1] ??
					null
			);
		} catch (err) {
			if (serial === requestSerial) error = err;
		}
	}

	$effect(() => {
		load();
	});

	function chooseVersion(version: StrategyVersion, control: HTMLSelectElement) {
		if (dirty && !window.confirm('Switch versions and discard unsaved changes?')) {
			control.value = selected?.id ?? '';
			return;
		}
		applyVersion(version);
	}

	function setSelectedNode(node: StrategyFlowNode | null) {
		selectedNodeId = node?.id ?? null;
		selectedEdgeId = null;
		if (node) inspectorOpen = true;
		if (node?.data.nodeType === 'CONDITION') {
			const parsed = jsonToBuilder({
				rule_kind: 'STATEMENT',
				condition: node.data.config.condition,
				action: { type: 'SET_OUTPUT', target: 'outputs._preview', value: true }
			});
			conditionState = parsed.state?.branches[0]?.when ?? {
				kind: 'group',
				logic: 'all',
				children: [{ kind: 'condition', field: '', operator: '=', value: '', negated: false }],
				negated: false
			};
		}
	}

	function snapshot(): Edit {
		return { graph: flowToGraph(nodes, edges), note: editorNote };
	}

	function remember(before = snapshot()) {
		undoStack = [...undoStack.slice(-49), before];
		redoStack = [];
	}

	function applyEdit(edit: Edit) {
		const flow = graphToFlow(edit.graph);
		nodes = flow.nodes;
		edges = flow.edges;
		editorNote = edit.note;
		setSelectedNode(nodes.find((node) => node.id === selectedNodeId) ?? null);
		issues = [];
	}

	function stepHistory(direction: 'undo' | 'redo') {
		if (!editable) return;
		const stack = direction === 'undo' ? undoStack : redoStack;
		const entry = stack.at(-1);
		if (!entry) return;
		if (direction === 'undo') {
			redoStack = [...redoStack, snapshot()];
			undoStack = undoStack.slice(0, -1);
		} else {
			undoStack = [...undoStack, snapshot()];
			redoStack = redoStack.slice(0, -1);
		}
		applyEdit(entry);
	}

	function focusNode(key: string) {
		const node = nodes.find((item) => item.id === key);
		if (!node) return;
		nodes = nodes.map((item) => ({ ...item, selected: item.id === key }));
		setSelectedNode(node);
		requestAnimationFrame(() => {
			if (selectedNodeId !== key && !selectedEdgeId) return;
			const width = canvas?.clientWidth ?? 328;
			const height = canvas?.clientHeight ?? 360;
			viewport = {
				x: Math.max(18, (width - 192) / 2) - node.position.x,
				y: (width < 480 ? 68 : Math.max(32, (height - 90) / 2)) - node.position.y,
				zoom: 1
			};
		});
	}

	function selectEdge(edge: StrategyFlowEdge) {
		selectedEdgeId = edge.id;
		selectedNodeId = null;
		inspectorOpen = true;
	}

	function focusIssue(issue: GraphIssue) {
		if (issue.nodeKey) focusNode(issue.nodeKey);
		const edge = edges.find((item) => item.id === issue.edgeId);
		if (edge) {
			focusNode(edge.source);
			selectEdge(edge);
		}
	}

	function applyOverlay(statuses: Record<string, string>, branches: Record<string, string>) {
		traceStatuses = statuses;
		takenEdges = branches;
	}

	$effect(() => {
		const statuses = traceStatuses;
		const branches = takenEdges;
		const active = !logicChanged && Object.keys(statuses).length > 0;
		// Do not read local edits as a dependency of the presentation update.
		untrack(() => {
			nodes = nodes.map((node) => ({
				...node,
				data: {
					...node.data,
					traceStatus: active
						? (statuses[node.id] ??
							(['START', 'END'].includes(node.data.nodeType) ? undefined : 'Not visited'))
						: undefined
				}
			}));
			edges = edges.map((edge) => ({
				...edge,
				animated: active && branches[edge.source] === (edge.label ?? '')
			}));
		});
	});

	function patchSelectedNode(patch: Partial<StrategyFlowNode['data']>) {
		if (!selectedNodeId || !editable) return;
		remember();
		nodes = nodes.map((node) =>
			node.id === selectedNodeId ? { ...node, data: { ...node.data, ...patch } } : node
		);
	}

	function patchConfig(key: string, value: unknown) {
		if (!selectedNode) return;
		patchSelectedNode({ config: { ...selectedNode.data.config, [key]: value } });
	}

	function selectedConfigList(key: string): string[] {
		const value = selectedNode?.data.config[key];
		return Array.isArray(value) ? value.map(String) : [];
	}

	function toggleConfigList(key: string, value: string, checked: boolean) {
		const current = selectedConfigList(key).filter((item) => item !== value);
		const next = checked ? [...current, value] : current;
		if (key === 'calculations') {
			patchSelectedNode({
				config: {
					...selectedNode?.data.config,
					calculations: next,
					required_results: selectedConfigList('required_results').filter((path) =>
						next.includes(path)
					)
				}
			});
		} else {
			patchConfig(key, next);
		}
	}

	function resolveLegacyCalculations(useLegacy: boolean) {
		if (!selectedNode) return;
		const config = { ...selectedNode.data.config };
		delete config.derived_features;
		if (useLegacy && Array.isArray(legacyCalculations)) {
			config.calculations = legacyCalculations;
			config.required_results = selectedConfigList('required_results').filter((path) =>
				legacyCalculations.includes(path)
			);
		}
		patchSelectedNode({ config });
		issues = [];
	}

	function addNode(
		nodeType: string,
		position?: { x: number; y: number },
		insert?: StrategyFlowEdge
	) {
		if (!editable || nodes.length >= 100) return;
		remember();
		const base = nodeType.toLowerCase().replaceAll('_', '-');
		let index = 1;
		let id = `${base}-${index}`;
		while (nodes.some((node) => node.id === id)) id = `${base}-${++index}`;
		const source = nodes.find((node) => node.id === insert?.source);
		const left = (12 - viewport.x) / viewport.zoom;
		const top = (24 - viewport.y) / viewport.zoom;
		const location =
			position ??
			(source ? { x: source.position.x + 230, y: source.position.y + 130 } : { x: left, y: top });
		if (!position && !insert) {
			while (
				nodes.some(
					(node) =>
						Math.abs(node.position.x - location.x) < 205 &&
						Math.abs(node.position.y - location.y) < 120
				)
			)
				location.y += 128;
		}
		const graphNode = defaultGraphNode(nodeType, id, location);
		const flow = graphToFlow({ nodes: [graphNode], edges: [] });
		nodes = [...nodes, flow.nodes[0]];
		if (insert) {
			edges = [
				...edges.filter((edge) => edge.id !== insert.id),
				connectionToEdge({
					source: insert.source,
					target: id,
					sourceHandle: insert.sourceHandle ?? null,
					targetHandle: null
				}),
				...(nodeType === 'CONDITION' ? ['TRUE', 'FALSE'] : [null]).map((label) =>
					connectionToEdge({
						source: id,
						target: insert.target,
						sourceHandle: label,
						targetHandle: null
					})
				)
			];
			nodes = autoLayout(nodes, edges);
			focusNode(id);
		} else if (position) {
			setSelectedNode(flow.nodes[0]);
		} else {
			focusNode(id);
		}
		paletteOpen = false;
	}

	function dropNode(event: DragEvent) {
		event.preventDefault();
		const nodeType = event.dataTransfer?.getData('application/oscar-node');
		if (!EDITABLE_NODE_TYPES.some((type) => type === nodeType)) return;
		const rect = (event.currentTarget as HTMLElement).getBoundingClientRect();
		addNode(nodeType!, {
			x: (event.clientX - rect.left - viewport.x) / viewport.zoom - 96,
			y: (event.clientY - rect.top - viewport.y) / viewport.zoom - 28
		});
	}

	function connectionIssue(connection: Connection): string | null {
		const source = nodes.find((node) => node.id === connection.source);
		const target = nodes.find((node) => node.id === connection.target);
		if (!source || !target || source.data.nodeType === 'END' || target.data.nodeType === 'START') {
			return 'Choose a target other than Start. End has no outgoing connection.';
		}
		const label = connection.sourceHandle;
		if (source.data.nodeType === 'CONDITION' ? !['TRUE', 'FALSE'].includes(label ?? '') : label) {
			return 'Choose a valid branch for this step.';
		}
		if (reachableNodes(target.id, edges).has(source.id))
			return 'This connection would form a cycle.';
		return null;
	}

	async function connect(connection: Connection) {
		if (!editable) return;
		const issue = connectionIssue(connection);
		if (issue) {
			issues = [{ field: 'graph.edges', issue, nodeKey: connection.source }];
			return;
		}
		const edge = connectionToEdge(connection);
		const occupied = edges.find((item) => item.source === edge.source && item.label === edge.label);
		if (occupied?.id === edge.id) return;
		if (occupied) {
			const confirmation = await confirmAction({
				title: 'Replace existing connection?',
				body: `The current ${edge.label ?? 'outgoing'} connection will be replaced.`,
				confirmLabel: 'Replace'
			});
			if (!confirmation.ok || !editable) return;
		}
		remember();
		edges = [...edges.filter((item) => item.id !== occupied?.id), edge];
		issues = [];
	}

	async function deleteSelectedNode() {
		if (!selectedNode || !editable || selectedNode.data.nodeType === 'START') return;
		const confirmation = await confirmAction({
			title: 'Delete flow node?',
			body: `${selectedNode.data.name || selectedNode.id} and its connected edges will be removed from this draft.`,
			confirmLabel: 'Delete node',
			tone: 'danger'
		});
		if (!confirmation.ok) return;
		// Capture the id first: the $derived selectedNode turns null as soon as nodes is filtered.
		const nodeId = selectedNode.id;
		remember();
		nodes = nodes.filter((node) => node.id !== nodeId);
		edges = edges.filter((edge) => edge.source !== nodeId && edge.target !== nodeId);
		selectedNodeId = null;
	}

	async function deleteSelectedEdge() {
		if (!selectedEdge || !editable) return;
		const confirmation = await confirmAction({
			title: 'Delete flow edge?',
			body: `${selectedEdge.source} → ${selectedEdge.target}`,
			confirmLabel: 'Delete edge',
			tone: 'danger'
		});
		if (!confirmation.ok) return;
		const edgeId = selectedEdge.id;
		remember();
		edges = edges.filter((edge) => edge.id !== edgeId);
		selectedEdgeId = null;
	}

	function moveSelectedNode(x: number, y: number) {
		if (!editable || !selectedNode) return;
		remember();
		nodes = nodes.map((node) =>
			node.id === selectedNodeId
				? { ...node, position: { x: node.position.x + x, y: node.position.y + y } }
				: node
		);
	}

	function layout() {
		const arranged = autoLayout(nodes, edges);
		if (arranged === nodes) {
			validate();
			return;
		}
		remember();
		nodes = arranged;
	}

	function validate(): boolean {
		issues = validateFlowGraph(nodes, edges);
		const invalid = new Set(
			issues.flatMap((issue) => (issue.nodeKey && !issue.warning ? [issue.nodeKey] : []))
		);
		nodes = nodes.map((node) => ({
			...node,
			data: { ...node.data, invalid: invalid.has(node.id) }
		}));
		return issues.every((issue) => issue.warning);
	}

	async function saveGraph(asNewVersion: boolean) {
		if (!strategy || !selected || saving || !validate()) return;
		actionError = null;
		let graph = workingGraph;
		if (hasLegacyCalculations) {
			if (!asNewVersion) return;
			const confirmation = await confirmAction({
				title: 'Copy the calculations this version runs?',
				body: 'The draft will copy the effective calculations and clear legacy selections. You can review and add calculations in the draft.',
				confirmLabel: 'Copy effective calculations'
			});
			if (!confirmation.ok) return;
			graph = {
				...graph,
				nodes: graph.nodes.map((node) => {
					if (node.node_type !== 'CALCULATION') return node;
					const config = { ...node.config };
					delete config.derived_features;
					return { ...node, config };
				})
			};
		}
		const body = { graph, version_note: editorNote };
		const base = `/v1/strategies/${strategy.id}/versions`;
		const changedLogic = logicChanged;
		saving = true;
		try {
			const changed = await api<StrategyVersion>(asNewVersion ? base : `${base}/${selected.id}`, {
				method: asNewVersion ? 'POST' : 'PUT',
				body: asNewVersion ? body : { ...body, expected_revision: selected.revision }
			});
			const versions = (strategy.versions ?? []).filter((version) => version.id !== changed.id);
			strategy = {
				...strategy,
				versions: [...versions, changed].sort((a, b) => a.version - b.version)
			};
			if (asNewVersion) {
				applyVersion(changed);
			} else {
				selected = changed;
				const saved = graphToFlow(changed.graph);
				savedGraph = flowToGraph(saved.nodes, saved.edges);
				editorNote = changed.version_note;
				if (changedLogic) {
					submitSimId = '';
					applyOverlay({}, {});
				}
			}
			toast.success(asNewVersion ? 'Strategy draft created' : 'Strategy flow saved');
		} catch (err) {
			actionError = err instanceof ApiError ? err : new Error('Could not save the flow');
			if (err instanceof ApiError) {
				issues = err.details.map((detail) => {
					const field = detail.field ?? 'graph';
					const key = field.match(/graph\.nodes\[([^\]]+)\]/)?.[1];
					const edgeIndex = field.match(/graph\.edges\[(\d+)\]/)?.[1];
					return {
						field,
						issue: detail.issue ?? err.message,
						nodeKey: nodes.find((node) => node.id === key)?.id,
						edgeId: edgeIndex === undefined ? undefined : edges[Number(edgeIndex)]?.id
					};
				});
			}
		} finally {
			saving = false;
		}
	}

	async function lifecycle(actionPath: string, reason = '') {
		if (!strategy || !selected || saving) return;
		actionError = null;
		saving = true;
		try {
			await api(`/v1/strategies/${strategy.id}/versions/${selected.id}/${actionPath}`, {
				body: { reason }
			});
			await load(true);
			toast.success('Strategy lifecycle updated');
		} catch (err) {
			actionError = err;
			toast.error('Could not update strategy lifecycle');
		} finally {
			saving = false;
		}
	}

	async function submitForApproval() {
		if (
			!strategy ||
			!selected ||
			dirty ||
			saving ||
			hasLegacyCalculations ||
			!submitSimId.trim() ||
			!validate()
		)
			return;
		actionError = null;
		saving = true;
		try {
			await api(`/v1/strategies/${strategy.id}/versions/${selected.id}/submit-approval`, {
				body: { simulation_id: submitSimId.trim(), expected_revision: selected.revision }
			});
			submitSimId = '';
			await load(true);
			toast.success('Strategy submitted for approval');
		} catch (err) {
			actionError = err instanceof ApiError ? err : new Error('Could not submit for approval');
		} finally {
			saving = false;
		}
	}

	async function confirmLifecycle(
		actionPath: string,
		title: string,
		confirmLabel: string,
		tone: 'default' | 'danger' = 'default'
	) {
		const confirmation = await confirmAction({
			title,
			confirmLabel,
			tone,
			requireReason: true
		});
		if (!confirmation.ok) return;
		await lifecycle(actionPath, confirmation.reason ?? '');
	}
</script>

{#if error}
	<div class="mb-4"><ErrorNote {error} /></div>
{:else if strategy}
	<PageHeader
		title={strategy.strategy_code}
		description={`${strategy.name} · ${strategy.product_type} / ${strategy.segment}`}
	>
		{#snippet actions()}
			{#if selected}
				<div class="flex items-center gap-2">
					<StatusBadge value={selected.status} />
					<label class="sr-only" for="strategy-version">Version</label>
					<select
						id="strategy-version"
						class="h-9 rounded-control border border-border bg-surface px-3 text-xs text-text"
						value={selected.id}
						disabled={saving}
						onchange={(event) => {
							const version = strategy?.versions?.find(
								(item) => item.id === event.currentTarget.value
							);
							if (version) chooseVersion(version, event.currentTarget);
						}}
					>
						{#each strategy?.versions ?? [] as version (version.id)}<option value={version.id}
								>v{version.version} · {version.status}</option
							>{/each}
					</select>
				</div>
			{/if}
		{/snippet}
	</PageHeader>

	<div
		class="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-card border border-border bg-surface p-2 shadow-card"
	>
		<div class="flex flex-wrap items-center gap-2">
			{#if selected?.status === 'DRAFT' && canCreate}
				<button
					class="rounded-control bg-primary-600 px-3 py-2 text-xs font-semibold text-white disabled:opacity-50"
					disabled={!dirty || saving}
					onclick={() => saveGraph(false)}>{saving ? 'Working…' : 'Save draft'}</button
				>
				<button class="toolbar-button" disabled={!editable} onclick={validate}>Validate</button>
				<button class="toolbar-button" disabled={!editable} onclick={layout}>Auto-layout</button>
				<button
					class="toolbar-button"
					disabled={!editable || undoStack.length === 0}
					onclick={() => stepHistory('undo')}>Undo</button
				>
				<button
					class="toolbar-button"
					disabled={!editable || redoStack.length === 0}
					onclick={() => stepHistory('redo')}>Redo</button
				>
				<span class="text-xs text-text-muted" aria-live="polite" data-testid="draft-state">
					{dirty
						? logicChanged
							? 'Unsaved logic changes'
							: 'Unsaved draft changes'
						: 'Draft saved'}
				</span>
				<details class="relative">
					<summary class="toolbar-button cursor-pointer">Approval</summary>
					<div
						class="approval-content absolute left-0 top-10 z-40 w-60 space-y-2 rounded-card border border-border bg-surface p-3 shadow-overlay"
					>
						<label class="block text-xs text-text-muted">
							Simulation evidence ID
							<input
								class="mt-1 h-9 w-full rounded-control border border-border bg-surface px-2 text-xs text-text"
								placeholder="SIM-…"
								bind:value={submitSimId}
							/>
						</label>
						{#if hasLegacyCalculations}
							<p class="text-xs text-warning">
								Review legacy calculation settings before submitting.
							</p>
						{/if}
						<button
							class="rounded-control bg-warning px-3 py-2 text-xs font-semibold text-white disabled:opacity-50"
							disabled={!editable || dirty || hasLegacyCalculations || !submitSimId.trim()}
							onclick={submitForApproval}>Submit</button
						>
					</div>
				</details>
			{:else if canCreate && selected && ['ACTIVE', 'RETIRED', 'REJECTED'].includes(selected.status)}
				<button
					class="rounded-control bg-primary-600 px-3 py-2 text-xs font-semibold text-white"
					onclick={() => saveGraph(true)}>Start new draft from this flow</button
				>
			{/if}
			{#if canActivate && selected?.status === 'PENDING_APPROVAL'}
				<button
					class="rounded-control bg-success px-3 py-2 text-xs font-semibold text-white"
					onclick={() =>
						confirmLifecycle('activate', 'Approve and activate strategy?', 'Approve & activate')}
					>Approve & activate</button
				>
				<button
					class="rounded-control bg-danger px-3 py-2 text-xs font-semibold text-white"
					onclick={() => confirmLifecycle('reject', 'Reject strategy version?', 'Reject', 'danger')}
					>Reject</button
				>
			{/if}
			{#if canActivate && selected?.status === 'RETIRED'}
				<button
					class="rounded-control bg-special px-3 py-2 text-xs font-semibold text-white"
					onclick={() =>
						confirmLifecycle('rollback', 'Rollback to this strategy version?', 'Rollback')}
					>Rollback</button
				>
			{/if}
		</div>
		<div class="flex flex-wrap items-center gap-1">
			{#if editable}
				<button
					class="toolbar-button"
					aria-expanded={paletteOpen}
					aria-label="Toggle node palette"
					onclick={() => {
						paletteOpen = !paletteOpen;
						if (paletteOpen) showOutline = false;
					}}>Add step</button
				>
			{/if}
			<button
				class="toolbar-button"
				aria-pressed={showOutline}
				onclick={() => {
					showOutline = !showOutline;
					if (showOutline) paletteOpen = false;
				}}>Find steps</button
			>
			<button
				class="toolbar-button"
				aria-label="Toggle inspector"
				aria-expanded={inspectorOpen}
				onclick={() => (inspectorOpen = !inspectorOpen)}>Inspector</button
			>
		</div>
	</div>

	{#if actionError}
		<div class="mb-3"><ErrorNote error={actionError} /></div>
		{#if actionError instanceof ApiError && actionError.status === 409}
			<button
				class="toolbar-button mb-3"
				onclick={() => {
					if (!dirty || window.confirm('Reload and discard unsaved changes?')) {
						actionError = null;
						void load(true);
					}
				}}>Reload saved version</button
			>
		{/if}
	{/if}

	{#if selected && selected.status !== 'DRAFT'}
		<p data-testid="readonly-note" class="mb-2 text-xs text-text-muted">
			{selected.status} strategy version · read-only
		</p>
	{/if}
	<div
		class="workbench relative grid gap-3"
		class:show-inspector={inspectorOpen}
		class:show-left={paletteOpen || showOutline}
	>
		<aside
			class="workbench-tools min-w-0 rounded-card border border-border bg-surface shadow-card"
			hidden={!paletteOpen && !showOutline}
		>
			{#if showOutline}
				<div class="space-y-2 p-3">
					<label class="block text-xs font-medium text-text-muted">
						Search steps
						<input
							type="search"
							bind:value={search}
							class="mt-1 h-9 w-full rounded-control border border-border bg-surface px-2 text-text"
						/>
					</label>
					<ul class="max-h-72 space-y-1 overflow-auto">
						{#each outline as node (node.id)}
							<li>
								<button
									class="toolbar-button w-full text-left"
									onclick={() => {
										showOutline = false;
										focusNode(node.id);
									}}
								>
									{node.data.name}
									<span class="block text-[10px] font-normal text-text-muted"
										>{node.data.nodeType.replaceAll('_', ' ')}</span
									>
								</button>
							</li>
						{:else}
							<li class="text-xs text-text-muted">No matching steps</li>
						{/each}
					</ul>
				</div>
			{:else if paletteOpen}
				<div class="h-full rounded-card border border-border bg-surface p-3 shadow-card">
					<h2 class="text-xs font-semibold uppercase tracking-wide text-text-muted">
						Node palette
					</h2>
					<p class="mt-1 text-[11px] text-text-faint">Drag onto canvas or click to add.</p>
					<div class="mt-3 space-y-1.5">
						{#each EDITABLE_NODE_TYPES as nodeType (nodeType)}<button
								draggable={editable}
								ondragstart={(event) =>
									event.dataTransfer?.setData('application/oscar-node', nodeType)}
								onclick={() => addNode(nodeType)}
								disabled={!editable}
								class="w-full rounded-control border border-border bg-surface px-2 py-2 text-left text-xs font-semibold text-text hover:bg-surface-muted disabled:opacity-50"
								>{nodeType.replaceAll('_', ' ')}</button
							>{/each}
					</div>
				</div>
			{/if}
		</aside>

		<div
			bind:this={canvas}
			class="workbench-canvas relative min-w-0 overflow-hidden rounded-card border border-border bg-surface shadow-card"
			ondragover={(event) => event.preventDefault()}
			ondrop={dropNode}
			data-testid="strategy-flow-canvas"
			role="application"
			aria-label="Strategy flow canvas"
		>
			{#if selected}{#key selected.id}<SvelteFlow
						bind:nodes
						bind:edges
						bind:viewport
						{nodeTypes}
						minZoom={0.1}
						zoomOnScroll={false}
						preventScrolling={false}
						nodesDraggable={editable}
						nodesConnectable={editable}
						elementsSelectable={true}
						deleteKey={null}
						onconnect={connect}
						onnodedragstart={() => (beforeDrag = snapshot())}
						onnodedragstop={() => {
							if (beforeDrag && graphSignature(beforeDrag.graph) !== graphSignature(workingGraph))
								remember(beforeDrag);
							beforeDrag = null;
						}}
						onnodeclick={({ node }) => setSelectedNode(node)}
						onedgeclick={({ edge }) => selectEdge(edge)}
						onpaneclick={() => {
							setSelectedNode(null);
							inspectorOpen = false;
						}}
						defaultEdgeOptions={{ type: 'smoothstep' }}
						><Background variant={BackgroundVariant.Dots} /><Controls showLock={false} /><MiniMap
							class="hidden sm:block"
							pannable
							zoomable
						/></SvelteFlow
					>{/key}{/if}
			{#if issues.length}<div
					class="absolute inset-x-3 bottom-3 z-30 max-h-[40%] overflow-auto rounded-card border border-danger/25 bg-danger-bg p-3 shadow-overlay"
					data-testid="graph-issues"
				>
					<div class="flex items-center justify-between">
						<strong class="text-xs text-danger">Flow issues ({issues.length})</strong><button
							class="text-xs text-danger"
							onclick={() => (issues = [])}>Dismiss</button
						>
					</div>
					<ul class="mt-1 list-disc pl-5 text-xs text-danger">
						{#each issues as issue, index (`${issue.nodeKey ?? issue.field}:${index}`)}<li>
								{#if issue.nodeKey || issue.edgeId}
									<button class="text-left underline" onclick={() => focusIssue(issue)}>
										{issue.warning ? 'Review: ' : ''}{issue.nodeKey
											? `${issue.nodeKey} · `
											: ''}{issue.issue}
									</button>
								{:else}
									{issue.issue}
								{/if}
							</li>{/each}
					</ul>
				</div>{/if}
		</div>

		<aside
			class="workbench-inspector min-w-0 rounded-card border border-border bg-surface shadow-card"
			hidden={!inspectorOpen}
		>
			<div class="inspector-content overflow-auto p-4">
				<div class="mb-3 flex items-center justify-between">
					<h2 class="text-sm font-semibold text-text">Inspector</h2>
					<button class="toolbar-button" onclick={() => (inspectorOpen = false)}>Close</button>
				</div>
				<label class="mb-4 block text-xs font-medium text-text-muted"
					>Version note<input
						class="mt-1 h-9 w-full rounded-control border border-border bg-surface px-2 text-xs text-text"
						value={editorNote}
						onchange={(event) => {
							if (editorNote === event.currentTarget.value) return;
							remember();
							editorNote = event.currentTarget.value;
						}}
						disabled={!editable}
					/></label
				>
				{#if selectedNode}
					<div class="space-y-3 text-xs">
						<div class="flex items-center justify-between">
							<StatusBadge
								value={selectedNode.data.nodeType}
							/>{#if editable && selectedNode.data.nodeType !== 'START'}<button
									class="text-danger"
									onclick={deleteSelectedNode}>Delete node</button
								>{/if}
						</div>
						<label class="block font-medium text-text-muted"
							>Name<input
								class="mt-1 h-9 w-full rounded-control border border-border bg-surface px-2 text-sm text-text"
								value={selectedNode.data.name}
								disabled={!editable}
								onchange={(event) => patchSelectedNode({ name: event.currentTarget.value })}
							/></label
						>
						{#if referenceOptions.length}<label class="block font-medium text-text-muted"
								>Reference<select
									class="mt-1 h-9 w-full rounded-control border border-border bg-surface px-2 text-sm text-text"
									value={selectedNode.data.referenceCode ?? ''}
									disabled={!editable}
									onchange={(event) =>
										patchSelectedNode({ referenceCode: event.currentTarget.value || null })}
									><option value="">Select…</option
									>{#each referenceOptions as option (option.code)}<option value={option.code}
											>{option.label}</option
										>{/each}</select
								></label
							>{/if}
						{#if selectedRuleSet}<div
								class="rounded-card border border-border p-3"
								data-testid="node-rule-links"
							>
								<div class="mb-2 font-semibold text-text">
									<a
										target="_blank"
										rel="noopener"
										class="text-primary-700 hover:underline"
										href={appPath(`/rule-sets?id=${selectedRuleSet.id}`)}
										>Rules in {selectedRuleSet.code} ↗</a
									>
								</div>
								<ul class="space-y-1">
									{#each selectedRuleSet.rule_codes as ruleCode (ruleCode)}<li
											class="flex items-center justify-between gap-2"
										>
											<span class="truncate font-mono text-[11px]">{ruleCode}</span
											>{#if ruleIdsByCode.get(ruleCode)}<a
													class="shrink-0 text-primary-700 hover:underline"
													target="_blank"
													rel="noopener"
													href={appPath(`/rules/${ruleIdsByCode.get(ruleCode)}`)}>Open rule ↗</a
												>{/if}
										</li>{/each}
								</ul>
							</div>
						{:else if selectedNode.data.nodeType === 'DECISION_TABLE' && selectedTableId}<a
								class="block text-primary-700 hover:underline"
								data-testid="node-open-table"
								target="_blank"
								rel="noopener"
								href={appPath(`/decision-tables/${selectedTableId}`)}>Open table editor ↗</a
							>
						{:else if selectedNode.data.nodeType === 'SCORECARD'}<p
								class="text-[11px] text-text-muted"
							>
								Score bands are versioned through scorecards. See <a
									class="text-primary-700 hover:underline"
									target="_blank"
									rel="noopener"
									href={appPath(
										`/scorecards?id=${scorecards.find((item) => item.code === selectedNode?.data.referenceCode)?.id ?? ''}`
									)}>Scorecards ↗</a
								>.
							</p>{/if}
						{#if !['START', 'END'].includes(selectedNode.data.nodeType)}<label
								class="block font-medium text-text-muted"
								>On error<select
									class="mt-1 h-9 w-full rounded-control border border-border bg-surface px-2 text-sm text-text"
									value={selectedNode.data.onError}
									disabled={!editable}
									onchange={(event) => patchSelectedNode({ onError: event.currentTarget.value })}
									>{#each meta?.step_on_error ?? ['FAIL', 'SKIP', 'MANUAL_REVIEW'] as value (value)}<option
											{value}>{value}</option
										>{/each}</select
								></label
							>{/if}
						{#if selectedNode.data.nodeType === 'VALIDATION'}<fieldset
								class="max-h-56 overflow-auto rounded-card border border-border p-2"
							>
								<legend class="font-semibold text-text">Required fields</legend
								>{#each meta?.features ?? [] as feature (feature.path)}<label
										class="flex items-center gap-2 py-1"
										><input
											type="checkbox"
											checked={selectedConfigList('required_fields').includes(feature.path)}
											disabled={!editable}
											onchange={(event) =>
												toggleConfigList(
													'required_fields',
													feature.path,
													event.currentTarget.checked
												)}
										/><span>{feature.path}</span></label
									>{/each}
							</fieldset>
						{:else if selectedNode.data.nodeType === 'CALCULATION'}
							{#if legacyCalculations !== undefined}
								<div
									class="space-y-2 rounded-card border border-warning/30 bg-warning-bg p-2"
									role="status"
								>
									<p>Legacy selections were ignored by the engine.</p>
									<p class="break-words">
										{Array.isArray(legacyCalculations)
											? legacyCalculations.join(', ') || 'No legacy selections'
											: 'Invalid legacy value'}
									</p>
									{#if editable}
										<button class="toolbar-button" onclick={() => resolveLegacyCalculations(false)}
											>Keep current settings</button
										>
										{#if Array.isArray(legacyCalculations)}
											<button class="toolbar-button" onclick={() => resolveLegacyCalculations(true)}
												>Use legacy selections</button
											>
										{/if}
									{/if}
								</div>
							{/if}
							<fieldset class="max-h-56 overflow-auto rounded-card border border-border p-2">
								<legend class="font-semibold text-text">Derived calculations</legend>
								{#each (meta?.features ?? []).filter((feature) => feature.derived) as feature (feature.path)}
									<div class="border-b border-border py-1 last:border-0">
										<label class="flex items-start gap-2">
											<input
												type="checkbox"
												class="mt-0.5"
												checked={selectedConfigList('calculations').includes(feature.path)}
												disabled={!editable}
												onchange={(event) =>
													toggleConfigList(
														'calculations',
														feature.path,
														event.currentTarget.checked
													)}
											/>
											<span class="break-all">{feature.path}</span>
										</label>
										{#if selectedConfigList('calculations').includes(feature.path)}
											<label class="ml-6 mt-1 flex items-start gap-2 text-text-muted">
												<input
													type="checkbox"
													class="mt-0.5"
													checked={selectedConfigList('required_results').includes(feature.path)}
													disabled={!editable}
													onchange={(event) =>
														toggleConfigList(
															'required_results',
															feature.path,
															event.currentTarget.checked
														)}
													aria-label={`Require ${feature.path} result`}
												/>
												Require result
											</label>
										{/if}
									</div>
								{/each}
							</fieldset>
						{:else if selectedNode.data.nodeType === 'CONDITION'}<div
								class="rounded-card border border-border p-2"
							>
								<fieldset disabled={!editable}>
									<ConditionBuilder
										{meta}
										bind:condition={conditionState}
										onchange={(value) => patchConfig('condition', builderConditionToJson(value))}
									/>
								</fieldset>
							</div>
						{:else if Object.keys(selectedNode.data.config).length}<pre
								class="max-h-48 overflow-auto rounded-control bg-surface-sunken p-2 text-[10px] text-text">{JSON.stringify(
									selectedNode.data.config,
									null,
									2
								)}</pre>{/if}
						{#if editable}
							<fieldset class="flex flex-wrap gap-1 p-1">
								<legend class="font-semibold text-text">Move step</legend>
								{#each [{ label: 'Left', x: -24, y: 0 }, { label: 'Right', x: 24, y: 0 }, { label: 'Up', x: 0, y: -24 }, { label: 'Down', x: 0, y: 24 }] as direction (direction.label)}
									<button
										class="toolbar-button"
										onclick={() => moveSelectedNode(direction.x, direction.y)}
									>
										{direction.label}
									</button>
								{/each}
							</fieldset>
						{/if}
						{#if editable && selectedNode.data.nodeType !== 'END'}
							<fieldset class="space-y-2 rounded-card border border-border p-2">
								<legend class="font-semibold text-text">Connections</legend>
								{#each selectedNode.data.nodeType === 'CONDITION' ? ['TRUE', 'FALSE'] : [null] as label (label)}
									{@const connection = edges.find(
										(edge) => edge.source === selectedNode?.id && (edge.label ?? null) === label
									)}
									<label class="block text-text-muted">
										{label ?? 'Next step'}
										<select
											class="mt-1 h-9 w-full rounded-control border border-border bg-surface px-2 text-text"
											value={connection?.target ?? ''}
											onchange={(event) => {
												if (!selectedNode || !event.currentTarget.value) return;
												const target = event.currentTarget.value;
												event.currentTarget.value = connection?.target ?? '';
												void connect({
													source: selectedNode.id,
													target,
													sourceHandle: label,
													targetHandle: null
												});
											}}
										>
											<option value="" disabled>Choose step</option>
											{#each sortedNodes.filter((item) => item.id !== selectedNode?.id && item.data.nodeType !== 'START') as target (target.id)}
												<option value={target.id}>{target.data.name} · {target.id}</option>
											{/each}
										</select>
									</label>
									{#if connection}
										<button class="toolbar-button" onclick={() => selectEdge(connection)}>
											Inspect {label ?? 'next'} connection
										</button>
									{/if}
								{/each}
							</fieldset>
						{/if}
					</div>
				{:else if selectedEdge}
					<div class="space-y-3 text-xs" data-testid="edge-config">
						<div class="flex items-center justify-between">
							<StatusBadge
								value={selectedEdge.label ? `EDGE ${selectedEdge.label}` : 'EDGE'}
							/>{#if editable}<button class="text-danger" onclick={deleteSelectedEdge}
									>Delete edge</button
								>{/if}
						</div>
						<p class="text-text-muted">
							<span class="font-mono">{selectedEdge.source}</span> →
							<span class="font-mono">{selectedEdge.target}</span>
						</p>
						{#if editable}
							<label class="block text-text-muted">
								Step to insert
								<select
									bind:value={insertType}
									class="mt-1 h-9 w-full rounded-control border border-border bg-surface px-2 text-text"
								>
									{#each EDITABLE_NODE_TYPES.filter((type) => type !== 'END') as type (type)}
										<option value={type}>{type.replaceAll('_', ' ')}</option>
									{/each}
								</select>
							</label>
							<button
								class="toolbar-button"
								onclick={() => {
									if (selectedEdge) addNode(insertType, undefined, selectedEdge);
								}}>Insert into connection</button
							>
						{/if}
					</div>
				{:else}
					<p class="text-xs text-text-muted">Select a node or edge to inspect it.</p>
				{/if}
			</div>
		</aside>
	</div>
	{#if selected}
		<StrategyEvidence
			{strategy}
			{selected}
			dirty={dirty || saving}
			traceId={page.url.searchParams.get('trace')}
			simulationId={page.url.searchParams.get('simulation')}
			onFocusNode={focusNode}
			onEvidence={(id) => (submitSimId = id)}
			onOverlay={applyOverlay}
		/>
	{/if}
{:else}
	<p class="mt-3 text-sm text-text-muted">Loading…</p>
{/if}

<style>
	.toolbar-button {
		border: 1px solid var(--color-border);
		border-radius: var(--radius-control);
		background: var(--color-surface);
		color: var(--color-text);
		padding: 0.42rem 0.65rem;
		font-size: 0.75rem;
		font-weight: 600;
	}
	.toolbar-button:hover {
		background: var(--color-surface-muted);
	}
	.toolbar-button:disabled {
		opacity: 0.5;
	}
	.workbench-canvas {
		height: clamp(24rem, 64vh, 48rem);
	}
	.workbench-tools,
	.workbench-inspector {
		grid-row: 1;
	}
	.workbench-tools {
		min-height: 0;
		grid-column: 1;
	}
	.workbench-inspector {
		grid-column: 3;
	}
	.workbench-canvas {
		grid-column: 2;
		grid-row: 1;
	}
	.workbench {
		--left-panel: 0px;
		--right-panel: 0px;
		grid-template-columns: var(--left-panel) minmax(0, 1fr) var(--right-panel);
		column-gap: 0;
	}
	.workbench.show-left {
		--left-panel: 11rem;
	}
	.workbench.show-inspector {
		--right-panel: minmax(16rem, 28%);
	}
	.workbench-tools {
		margin-right: 0.65rem;
	}
	.workbench-inspector {
		margin-left: 0.65rem;
	}
	.inspector-content {
		max-height: clamp(24rem, 64vh, 48rem);
	}
	@media (max-width: 900px) {
		.approval-content {
			position: fixed;
			inset: auto 0.75rem 0.75rem;
			width: auto;
		}
		.workbench {
			display: block;
		}
		.workbench-tools,
		.workbench-inspector {
			position: absolute;
			z-index: 20;
			margin: 0;
			width: min(19rem, 90%);
		}
		.workbench-tools {
			top: 0.5rem;
			left: 0.5rem;
			width: min(12rem, 70%);
		}
		.workbench-inspector {
			right: 0.5rem;
			bottom: 0.5rem;
		}
		.inspector-content {
			max-height: 16rem;
		}
	}

	:global(.edge-true .svelte-flow__edge-path) {
		stroke: var(--color-success);
	}
	:global(.edge-false .svelte-flow__edge-path) {
		stroke: var(--color-danger);
	}
	:global(.svelte-flow__edge-text) {
		font-size: 10px;
		font-weight: 700;
	}
</style>
