"use client";

import dynamic from "next/dynamic";
import { useMemo } from "react";

import type { NeighborhoodGraph } from "../lib/types";

const ForceGraph2D = dynamic(() => import("react-force-graph-2d"), { ssr: false });

type Props = {
  graph: NeighborhoodGraph;
};

const palette: Record<string, string> = {
  Person: "#fa8c16",
  Message: "#40a9ff",
  Claim: "#52c41a",
  Topic: "#f5222d",
  default: "#9ca3af",
};

export function ForceGraphPanel({ graph }: Props) {
  const graphData = useMemo(
    () => ({
      nodes: graph.nodes.map((node) => ({
        id: node.id,
        label: node.label,
        color: palette[node.label] ?? palette.default,
      })),
      links: graph.edges.map((edge) => ({
        id: edge.id,
        source: edge.source,
        target: edge.target,
        label: edge.type,
      })),
    }),
    [graph]
  );

  if (graphData.nodes.length === 0) {
    return <div className="panel-empty">No graph data loaded yet.</div>;
  }

  return (
    <div className="graph-frame">
      <ForceGraph2D
        graphData={graphData}
        nodeLabel={(node: { id: string; label: string }) => `${node.label}: ${node.id}`}
        linkLabel={(link: { label: string }) => link.label}
        nodeRelSize={6}
        cooldownTicks={120}
        linkDirectionalArrowLength={4}
        linkDirectionalArrowRelPos={1}
      />
    </div>
  );
}

