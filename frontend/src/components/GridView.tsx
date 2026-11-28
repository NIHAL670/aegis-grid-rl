import { createContext, memo, useContext, useEffect, useMemo, useState } from "react";
import {
  Background, BaseEdge, Controls, EdgeLabelRenderer, Handle, MiniMap, Position, ReactFlow, getStraightPath,
  useNodesState, type Edge, type EdgeProps, type Node, type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import type { Frame, StaticInfo } from "@/lib/types";
import { GEN_STATUS, TYPE_COLOR } from "@/lib/format";

const AREA_COLOR = ["#0ea5e9", "#a855f7", "#f59e0b", "#10b981"];

type BusData = { id: number; area: number };

/**
 * Per-frame data flows through context so node objects keep a stable
 * identity: React Flow v12 hides nodes until it has measured them and keeps
 * those measurements on the node objects (via onNodesChange). Rebuilding the
 * node array every frame dropped the measurements and left nodes hidden.
 */
const FrameCtx = createContext<{ frame?: Frame | null; info?: StaticInfo }>({});

function loadingColor(ratio: number) {
  if (ratio >= 1.0) return "#ef4444";
  if (ratio >= 0.9) return "#f97316";
  if (ratio >= 0.7) return "#eab308";
  return "#22c55e";
}

const BusNode = memo(({ data: base }: NodeProps<Node<BusData>>) => {
  const { frame, info } = useContext(FrameCtx);
  const data = {
    ...base,
    load: frame?.bus_load?.[base.id] ?? 0,
    gens: (info?.gens ?? []).filter((g) => g.bus === base.id).map((g) => ({
      id: g.id, type: g.type_name, out: frame?.gen_output?.[g.id] ?? 0, cap: g.cap, status: frame?.gen_status?.[g.id] ?? 0,
    })),
    bats: (info?.bats ?? []).filter((x) => x.bus === base.id).map((x) => ({ id: x.id, soc: frame?.bat_soc?.[x.id] ?? 0, emax: x.emax })),
  };
  const center = { left: "50%", top: "50%", transform: "translate(-50%,-50%)", opacity: 0, width: 1, height: 1, minWidth: 0, minHeight: 0, border: 0 };
  return (
    <div className="relative" style={{ width: 30, height: 30 }}>
      <Handle type="source" position={Position.Top} style={center} isConnectable={false} />
      <Handle type="target" position={Position.Top} style={center} isConnectable={false} />
      <div
        className="flex h-[30px] w-[30px] items-center justify-center rounded-full border-2 text-[10px] font-semibold text-white shadow"
        style={{ borderColor: AREA_COLOR[data.area], background: "hsl(222 30% 12%)" }}
        title={`Bus ${data.id} · area ${data.area} · load ${data.load} MW`}
      >
        {data.id}
      </div>
      {data.gens.length > 0 && (
        <div className="absolute left-1/2 top-[32px] flex -translate-x-1/2 gap-0.5">
          {data.gens.map((g) => (
            <div key={g.id}
              title={`G${g.id} ${g.type} · ${GEN_STATUS[g.status]} · ${g.out}/${g.cap} MW`}
              className="h-3 w-3 rounded-sm border border-black/40"
              style={{ background: g.status === 2 ? TYPE_COLOR[g.type] : "transparent", borderColor: TYPE_COLOR[g.type],
                       opacity: g.status === 2 ? 0.35 + 0.65 * Math.min(1, g.out / Math.max(1, g.cap)) : 0.6 }} />
          ))}
          {data.bats.map((b) => (
            <div key={`b${b.id}`} title={`Battery ${b.id} · SoC ${b.soc}/${b.emax} MWh`}
              className="h-3 w-2 rounded-[2px] border border-pink-400"
              style={{ background: `linear-gradient(to top, #f472b6 ${(100 * b.soc) / Math.max(1, b.emax)}%, transparent 0)` }} />
          ))}
        </div>
      )}
    </div>
  );
});
BusNode.displayName = "BusNode";

type LineData = { ratio: number | null; status: number; flow: number | null; cap: number; kind: string; id: number; over: number; repair: number };

function LineEdge({ sourceX, sourceY, targetX, targetY, data, selected }: EdgeProps<Edge<LineData>>) {
  const [path, lx, ly] = getStraightPath({ sourceX, sourceY, targetX, targetY });
  const d = data!;
  let stroke = "#64748b";
  let dash: string | undefined = "4 4";
  if (d.status === 2) { stroke = "#ef4444"; dash = "2 5"; }
  else if (d.status === 1) { stroke = "#334155"; dash = "6 6"; }
  else if (d.ratio !== null) { stroke = loadingColor(d.ratio); dash = undefined; }
  const width = d.kind === "tie" ? 3 : 2;
  const showLabel = selected || d.status === 2 || (d.ratio !== null && d.ratio >= 0.9);
  return (
    <>
      <BaseEdge path={path} style={{ stroke, strokeWidth: selected ? width + 2 : width, strokeDasharray: dash }} />
      {showLabel && (
        <EdgeLabelRenderer>
          <div className="pointer-events-none absolute rounded bg-black/70 px-1 text-[9px] text-white"
            style={{ transform: `translate(-50%,-50%) translate(${lx}px,${ly}px)` }}>
            L{d.id} {d.status === 2 ? `damaged${d.repair ? ` · ${d.repair}h` : ""}` : d.ratio !== null ? `${Math.round(d.ratio * 100)}%` : "n/a"}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

const nodeTypes = { bus: BusNode };
const edgeTypes = { line: LineEdge };

export function GridView({ info, frame, height = 520 }: { info: StaticInfo; frame?: Frame | null; height?: number }) {
  const [sel, setSel] = useState<number | null>(null);
  const initialNodes = useMemo<Node<BusData>[]>(() => info.buses.map((b) => ({
    id: `b${b.id}`, type: "bus", position: { x: b.x, y: b.y }, draggable: false,
    data: { id: b.id, area: b.area },
  })), [info]);
  const [nodes, setNodes, onNodesChange] = useNodesState<Node<BusData>>(initialNodes);
  useEffect(() => setNodes(initialNodes), [initialNodes, setNodes]);
  const ctx = useMemo(() => ({ frame, info }), [frame, info]);

  const edges = useMemo<Edge<LineData>[]>(() => info.lines.map((l) => {
    const status = frame?.line_status?.[l.id] ?? 0;
    const valid = frame ? frame.line_flow_valid[l.id] === 1 && status === 0 : false;
    const flow = valid ? frame!.line_flow[l.id] : null;
    return {
      id: `l${l.id}`, source: `b${l.fr}`, target: `b${l.to}`, type: "line", selected: sel === l.id,
      data: { id: l.id, kind: l.kind, cap: l.cap, status, flow, ratio: flow === null ? null : Math.abs(flow) / l.cap,
              over: frame?.line_overload?.[l.id] ?? 0, repair: frame?.line_repair?.[l.id] ?? 0 },
    };
  }), [info, frame, sel]);

  const selLine = sel !== null ? edges[sel]?.data : null;
  return (
    <div className="relative overflow-hidden rounded-lg border bg-[hsl(222_32%_6%)]" style={{ height }}>
      <FrameCtx.Provider value={ctx}>
      <ReactFlow nodes={nodes} onNodesChange={onNodesChange} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} fitView
        nodesConnectable={false} elementsSelectable onEdgeClick={(_, e) => setSel(Number(e.id.slice(1)))}
        onPaneClick={() => setSel(null)} proOptions={{ hideAttribution: true }} minZoom={0.3} maxZoom={2.5}>
        <Background color="#1e293b" gap={24} />
        <Controls showInteractive={false} />
        <MiniMap pannable zoomable style={{ width: 150, height: 100 }} maskColor="rgba(2,6,23,0.6)"
          nodeColor={(n) => AREA_COLOR[(n.data as BusData).area]} />
      </ReactFlow>
      </FrameCtx.Provider>
      <div className="pointer-events-none absolute left-3 top-3 flex flex-col gap-1 rounded-md bg-black/60 p-2 text-[10px] text-slate-200">
        <div className="font-semibold">Line loading (metered)</div>
        {[["<70%", "#22c55e"], ["70–90%", "#eab308"], ["90–100%", "#f97316"], [">100%", "#ef4444"]].map(([k, c]) => (
          <div key={k} className="flex items-center gap-2"><span className="h-0.5 w-5" style={{ background: c }} />{k}</div>
        ))}
        <div className="flex items-center gap-2"><span className="h-0.5 w-5 border-t border-dashed border-slate-400" />no telemetry</div>
        <div className="flex items-center gap-2"><span className="h-0.5 w-5 border-t-2 border-dotted border-red-500" />damaged</div>
      </div>
      {selLine && (
        <div className="absolute bottom-3 left-3 rounded-md border bg-card/95 p-2 text-xs shadow">
          <div className="font-semibold">Line {selLine.id} · {selLine.kind}</div>
          <div>Rating {selLine.cap} MW · {["in service", "open", "damaged"][selLine.status]}</div>
          <div>Metered flow: {selLine.flow === null ? "no telemetry" : `${selLine.flow} MW (${Math.round((selLine.ratio ?? 0) * 100)}%)`}</div>
          <div>Overload counter: {selLine.over} · repair left: {selLine.repair}h</div>
        </div>
      )}
    </div>
  );
}
