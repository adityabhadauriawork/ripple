import React from "react";
import type { ViewGraph } from "./types";

export function OperatorGraph({ graph }: { graph: ViewGraph | null }) {
  if (!graph || graph.nodes.length === 0) {
    return <p className="muted">Select a live view to inspect its operator graph.</p>;
  }

  // Compute topological depth layer per node so multi-join graphs never overlap.
  const parents = new Map<string, string[]>();
  for (const n of graph.nodes) parents.set(n.id, []);
  for (const e of graph.edges) {
    parents.get(e.to)?.push(e.from);
  }
  const depth = new Map<string, number>();
  const computeDepth = (id: string): number => {
    if (depth.has(id)) return depth.get(id)!;
    const ps = parents.get(id) || [];
    const d = ps.length === 0 ? 0 : 1 + Math.max(...ps.map(computeDepth));
    depth.set(id, d);
    return d;
  };
  for (const n of graph.nodes) computeDepth(n.id);

  const layers = new Map<number, typeof graph.nodes>();
  for (const n of graph.nodes) {
    const d = depth.get(n.id) || 0;
    const arr = layers.get(d) || [];
    arr.push(n);
    layers.set(d, arr);
  }

  const nodeW = 190;
  const nodeH = 52;
  const gapX = 24;
  const gapY = 38;
  const maxCols = Math.max(1, ...[...layers.values()].map((l) => l.length));
  const width = Math.max(460, maxCols * (nodeW + gapX) + 40);
  const numLayers = Math.max(1, ...layers.keys()) + 1;
  const height = Math.max(180, numLayers * (nodeH + gapY) + 32);

  const positions = new Map<string, { x: number; y: number }>();
  for (const [d, nodes] of layers.entries()) {
    const rowW = nodes.length * nodeW + (nodes.length - 1) * gapX;
    const startX = (width - rowW) / 2;
    nodes.forEach((n, idx) => {
      positions.set(n.id, {
        x: startX + idx * (nodeW + gapX),
        y: 16 + d * (nodeH + gapY),
      });
    });
  }

  return (
    <svg width="100%" viewBox={`0 0 ${width} ${height}`} className="graph-svg">
      <defs>
        <marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="3.5" orient="auto">
          <polygon points="0 0, 8 3.5, 0 7" fill="#38bdf8" />
        </marker>
      </defs>
      {graph.edges.map((e, i) => {
        const a = positions.get(e.from);
        const b = positions.get(e.to);
        if (!a || !b) return null;
        return (
          <line
            key={i}
            x1={a.x + nodeW / 2}
            y1={a.y + nodeH}
            x2={b.x + nodeW / 2}
            y2={b.y}
            stroke="#38bdf8"
            strokeWidth="2"
            markerEnd="url(#arrow)"
          />
        );
      })}
      {graph.nodes.map((n) => {
        const pos = positions.get(n.id)!;
        return (
          <g key={n.id} transform={`translate(${pos.x}, ${pos.y})`}>
            <rect width={nodeW} height={nodeH} rx="8" fill="#1e293b" stroke="#475569" />
            <text x="10" y="20" fill="#38bdf8" fontSize="11" fontWeight="700">
              {n.kind}
            </text>
            <text x="10" y="38" fill="#e2e8f0" fontSize="12">
              {n.label.slice(0, 26)}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
