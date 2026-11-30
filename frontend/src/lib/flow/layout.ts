import type { StrategyFlowEdge, StrategyFlowNode } from './types';

const COLUMN_GAP = 280;
const ROW_GAP = 150;

export function reachableNodes(start: string, edges: StrategyFlowEdge[]): Set<string> {
	const visited = new Set([start]);
	const queue = [start];
	for (const id of queue) {
		for (const edge of edges) {
			if (edge.source === id && !visited.has(edge.target)) {
				visited.add(edge.target);
				queue.push(edge.target);
			}
		}
	}
	return visited;
}

export function autoLayout(
	nodes: StrategyFlowNode[],
	edges: StrategyFlowEdge[]
): StrategyFlowNode[] {
	const outgoing = new Map(nodes.map((node) => [node.id, [] as string[]]));
	const incoming = new Map(nodes.map((node) => [node.id, 0]));
	for (const edge of edges) {
		if (!outgoing.has(edge.source) || !incoming.has(edge.target)) continue;
		outgoing.get(edge.source)!.push(edge.target);
		incoming.set(edge.target, incoming.get(edge.target)! + 1);
	}
	const queue = nodes.filter((node) => incoming.get(node.id) === 0).map((node) => node.id);
	const depth = new Map(queue.map((id) => [id, 0]));
	for (const source of queue) {
		const nextDepth = depth.get(source)! + 1;
		for (const target of outgoing.get(source)!) {
			depth.set(target, Math.max(depth.get(target) ?? 0, nextDepth));
			const remaining = incoming.get(target)! - 1;
			incoming.set(target, remaining);
			if (remaining === 0) queue.push(target);
		}
	}
	if (queue.length !== nodes.length) return nodes;

	const rowCounts = new Map<number, number>();
	return nodes.map((node) => {
		const column = depth.get(node.id) ?? 0;
		const row = rowCounts.get(column) ?? 0;
		rowCounts.set(column, row + 1);
		return { ...node, position: { x: column * COLUMN_GAP, y: row * ROW_GAP + 40 } };
	});
}
