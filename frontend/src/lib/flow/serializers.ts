import { MarkerType, type Connection } from '@xyflow/svelte';
import type { StrategyGraph } from '$lib/api/types';
import { reachableNodes } from './layout';
import type { StrategyFlowEdge, StrategyFlowNode } from './types';

export interface FlowGraph {
	nodes: StrategyFlowNode[];
	edges: StrategyFlowEdge[];
}

function edgeId(source: string, target: string, label: string | null): string {
	return `edge:${source}:${label ?? 'NEXT'}:${target}`;
}

// Version graphs arrive as Svelte 5 reactive proxies, which structuredClone
// rejects with DataCloneError; configs are plain JSON so a JSON round-trip is safe.
function cloneConfig(config: Record<string, unknown> | null | undefined): Record<string, unknown> {
	return config ? (JSON.parse(JSON.stringify(config)) as Record<string, unknown>) : {};
}

function defaultNodeName(nodeType: string): string {
	if (nodeType === 'START') return 'Start';
	if (nodeType === 'END') return 'End';
	return nodeType.replaceAll('_', ' ');
}

export function graphToFlow(graph: StrategyGraph | null | undefined, readOnly = false): FlowGraph {
	if (!graph?.nodes) return { nodes: [], edges: [] };
	return {
		nodes: graph.nodes.map((node) => ({
			id: node.node_key,
			type: 'strategy',
			position: { ...node.position },
			data: {
				nodeType: node.node_type,
				name: node.name || defaultNodeName(node.node_type),
				referenceCode: node.reference_code,
				onError: node.on_error,
				config: cloneConfig(node.config),
				readOnly
			},
			draggable: readOnly ? false : undefined,
			connectable: readOnly ? false : undefined,
			deletable: !readOnly && node.node_type !== 'START'
		})),
		edges: (graph.edges ?? []).map((edge) => ({
			id: edgeId(edge.from, edge.to, edge.label),
			type: 'smoothstep',
			source: edge.from,
			target: edge.to,
			sourceHandle: edge.label ?? undefined,
			label: edge.label ?? undefined,
			markerEnd: { type: MarkerType.ArrowClosed },
			animated: false,
			class:
				edge.label === 'TRUE' ? 'edge-true' : edge.label === 'FALSE' ? 'edge-false' : undefined,
			deletable: !readOnly
		}))
	};
}

export function flowToGraph(nodes: StrategyFlowNode[], edges: StrategyFlowEdge[]): StrategyGraph {
	return {
		nodes: nodes.map((node) => ({
			node_key: node.id,
			node_type: node.data.nodeType,
			name: node.data.name,
			reference_code: node.data.referenceCode,
			on_error: node.data.onError,
			config: cloneConfig(node.data.config),
			position: {
				x: Math.round(node.position.x),
				y: Math.round(node.position.y)
			}
		})),
		edges: edges.map((edge) => ({
			from: edge.source,
			to: edge.target,
			label: typeof edge.label === 'string' ? edge.label.toUpperCase() : null
		}))
	};
}

export function connectionToEdge(connection: Connection): StrategyFlowEdge {
	const label = connection.sourceHandle?.toUpperCase() ?? null;
	return {
		id: edgeId(connection.source, connection.target, label),
		type: 'smoothstep',
		source: connection.source,
		target: connection.target,
		sourceHandle: connection.sourceHandle ?? undefined,
		targetHandle: connection.targetHandle ?? undefined,
		label: label ?? undefined,
		markerEnd: { type: MarkerType.ArrowClosed },
		class: label === 'TRUE' ? 'edge-true' : label === 'FALSE' ? 'edge-false' : undefined
	};
}

export function graphSignature(graph: StrategyGraph, includeLayout = true): string {
	const nodes = [...graph.nodes].sort((a, b) => a.node_key.localeCompare(b.node_key));
	const edges = [...graph.edges].sort((a, b) =>
		edgeId(a.from, a.to, a.label).localeCompare(edgeId(b.from, b.to, b.label))
	);
	const normalized = includeLayout
		? nodes
		: nodes.map((node) => ({ ...node, position: undefined }));
	return JSON.stringify({ nodes: normalized, edges }, (_, value: unknown) =>
		value !== null && typeof value === 'object' && !Array.isArray(value)
			? Object.fromEntries(Object.entries(value).sort(([a], [b]) => a.localeCompare(b)))
			: value
	);
}

export interface GraphIssue {
	field: string;
	issue: string;
	nodeKey?: string;
	edgeId?: string;
	warning?: boolean;
}

export function validateFlowGraph(
	nodes: StrategyFlowNode[],
	edges: StrategyFlowEdge[]
): GraphIssue[] {
	const issues: GraphIssue[] = [];
	const starts = nodes.filter((node) => node.data.nodeType === 'START');
	if (starts.length !== 1)
		issues.push({ field: 'graph.nodes', issue: 'Flow must contain exactly one START node.' });
	if (!nodes.some((node) => node.data.nodeType === 'END')) {
		issues.push({ field: 'graph.nodes', issue: 'Flow must contain at least one END node.' });
	}
	const keys = new Set(nodes.map((node) => node.id));
	for (const node of nodes) {
		if (!node.data.name.trim())
			issues.push({ field: 'name', issue: 'Node name is required.', nodeKey: node.id });
		if (
			['RULE_SET', 'SCORECARD', 'DECISION_TABLE'].includes(node.data.nodeType) &&
			!node.data.referenceCode
		) {
			issues.push({
				field: 'reference_code',
				issue: `${node.data.nodeType} requires a reference.`,
				nodeKey: node.id
			});
		}
		if (node.data.nodeType === 'CONDITION' && !node.data.config.condition) {
			issues.push({
				field: 'config.condition',
				issue: 'CONDITION requires a condition.',
				nodeKey: node.id
			});
		}
	}
	const reachable = starts.length === 1 ? reachableNodes(starts[0].id, edges) : null;
	for (const node of nodes) {
		const outgoing = edges.filter((edge) => edge.source === node.id);
		if (reachable && !reachable.has(node.id)) {
			issues.push({
				field: 'graph.nodes',
				issue: 'Node is unreachable from Start.',
				nodeKey: node.id
			});
		}
		if (node.data.nodeType === 'START' && outgoing.length !== 1) {
			issues.push({
				field: 'graph.edges',
				issue: 'Start requires one outgoing connection.',
				nodeKey: node.id
			});
		} else if (
			node.data.nodeType !== 'CONDITION' &&
			outgoing.length > (node.data.nodeType === 'END' ? 0 : 1)
		) {
			issues.push({
				field: 'graph.edges',
				issue: 'This step has too many outgoing connections.',
				nodeKey: node.id
			});
		}
		if (node.data.nodeType === 'CALCULATION' && 'derived_features' in node.data.config) {
			issues.push({
				field: 'calculations',
				issue: 'Review and resolve legacy calculation settings.',
				nodeKey: node.id,
				warning: true
			});
		}
	}
	for (const edge of edges) {
		if (!keys.has(edge.source) || !keys.has(edge.target)) {
			issues.push({
				field: 'graph.edges',
				issue: 'Edge references an unknown node.',
				edgeId: edge.id
			});
		}
		if (edge.source === edge.target) {
			issues.push({ field: 'graph.edges', issue: 'Self-loop is not allowed.', edgeId: edge.id });
		} else if (reachableNodes(edge.target, edges).has(edge.source)) {
			issues.push({ field: 'graph.edges', issue: 'Connection forms a cycle.', edgeId: edge.id });
		}
	}
	for (const condition of nodes.filter((node) => node.data.nodeType === 'CONDITION')) {
		for (const label of ['TRUE', 'FALSE']) {
			const matches = edges.filter(
				(edge) => edge.source === condition.id && String(edge.label ?? '').toUpperCase() === label
			);
			if (matches.length !== 1) {
				issues.push({
					field: 'graph.edges',
					issue: `CONDITION must have exactly one ${label} edge.`,
					nodeKey: condition.id
				});
			}
		}
	}
	return issues;
}
