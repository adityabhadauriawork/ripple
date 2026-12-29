import React from "react";
import type { ViewGraph } from "./types";

export function OperatorGraph({ graph }: { graph: ViewGraph | null }) {
  if (!graph || graph.nodes.length === 0) {
    return <p className="muted">Select a live view to inspect its operator graph.</p>;
  }

  const nodeW = 190;
  const nodeH = 52;
  const gapY = 34;
  const width = 460;
  const height = Math.max(180, graph.nodes.length * (nodeH + gapY) + 20);

  const positions = new Map<string, { x: number; y: number }>();
  graph.nodes.forEach((n, idx) => {
    const x = n.kind === "TableScan" ? (idx % 2 === 0 ? 24 : 240) : 132;
    const y = 16 + idx * (nodeH + gapY);
    positions.set(n.id, { x, y });
  });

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
