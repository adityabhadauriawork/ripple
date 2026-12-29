export type CellValue = number | string;
export type ZSetEntry = [CellValue[], number];

export interface GraphNode {
  id: string;
  kind: string;
  label: string;
}

export interface GraphEdge {
  from: string;
  to: string;
}

export interface ViewGraph {
  view: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface ViewInfo {
  columns: string[];
  sql: string;
  graph: ViewGraph;
  row_count: number;
  full_recompute_ms: number;
}

export interface StatusResponse {
  seq: number;
  last_delta_ms: number;
  demoRunning: boolean;
  tables: Record<string, { columns: { name: string; type: string }[]; row_count: number }>;
  views: Record<string, ViewInfo>;
}

export interface SavedDashboard {
  id: string;
  name: string;
  views: string[];
  sqlSnippets: string[];
}
