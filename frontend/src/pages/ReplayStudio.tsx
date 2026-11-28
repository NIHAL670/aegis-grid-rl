import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Pause, Play } from "lucide-react";
import { api } from "@/lib/api";
import { money, num, shortHash } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { NativeSelect } from "@/components/ui/form";
import { Alert, Slider, Stat } from "@/components/ui/misc";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { GridView } from "@/components/GridView";
import { CostChart, SystemChart } from "@/components/charts";
import { JsonView, Mono, PageHeader, Q, VerdictBadge } from "@/components/common";

export function ReplayStudio() {
  const [params, setParams] = useSearchParams();
  const id = params.get("episode");
  const list = useQuery({ queryKey: ["episodes", "replay"], queryFn: () => api.episodes("?limit=200") });
  const ep = useQuery({ queryKey: ["episode", id], queryFn: () => api.episode(id!), enabled: !!id });
  const frames = useQuery({ queryKey: ["episode-frames", id], queryFn: () => api.episodeFrames(id!), enabled: !!id });
  const [k, setK] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [fps, setFps] = useState(8);
  const n = frames.data?.frames.length ?? 0;
  useEffect(() => { setK(0); setPlaying(false); }, [id]);
  useEffect(() => {
    if (!playing) return;
    const h = window.setInterval(() => setK((x) => {
      if (x >= n - 1) { setPlaying(false); return x; }
      return x + 1;
    }), 1000 / fps);
    return () => window.clearInterval(h);
  }, [playing, fps, n]);
  const f = frames.data?.frames[k];
  let action: unknown = null;
  try { action = f?.action ? JSON.parse(f.action) : f?.action ?? null; } catch { action = f?.action; }
  return (
    <div>
      <PageHeader title="Episode Replay Studio"
        description="Step through any stored episode: the agent-visible telemetry, the exact canonical action submitted at each step, and the reward decomposition."
        actions={
          <NativeSelect className="w-96" value={id ?? ""} onChange={(e) => setParams(e.target.value ? { episode: e.target.value } : {})}>
            <option value="">Select an episode…</option>
            {list.data?.items.map((e) => (
              <option key={e.id} value={e.id}>{e.agent} · {e.family}{e.hidden_seed ? " · hidden" : ` · s${e.seed}`} · {money(e.verified_cost)} · {e.id.slice(0, 6)}</option>
            ))}
          </NativeSelect>
        } />
      {!id && <Alert>Choose an episode to replay (episodes are created by live simulations and experiments).</Alert>}
      {id && (
        <Q q={ep}>
          {(e) => (
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
                <Stat label="Agent" value={e.agent} hint={e.family} />
                <Stat label="Verified cost" value={money(e.verified_cost)} hint={<VerdictBadge verdict={e.verdict} />} />
                <Stat label="Unserved" value={`${num(e.unserved_mwh)} MWh`} tone={e.unserved_mwh ? "bad" : "good"} hint={`${((100 * e.unserved_mwh) / Math.max(1, e.demand_mwh)).toFixed(2)}% of demand`} />
                <Stat label="Cascade steps" value={e.cascade_steps} hint={`${e.lines_tripped} line trips`} />
                <Stat label="End" value={e.reason ?? "—"} tone={e.collapsed ? "bad" : undefined} hint={`${e.steps} steps`} />
                <Stat label="Final hash" value={<Mono>{shortHash(e.final_chain, 12)}</Mono>} hint={<Link className="text-primary underline" to={`/verification?episode=${e.id}`}>verify</Link>} />
              </div>
              <Card>
                <CardContent className="flex flex-wrap items-center gap-3 pt-4">
                  <Button size="icon" variant="outline" onClick={() => setK((x) => Math.max(0, x - 1))} aria-label="previous step"><ChevronLeft /></Button>
                  <Button size="sm" onClick={() => setPlaying((p) => !p)} disabled={!n}>{playing ? <><Pause />Pause</> : <><Play />Play</>}</Button>
                  <Button size="icon" variant="outline" onClick={() => setK((x) => Math.min(n - 1, x + 1))} aria-label="next step"><ChevronRight /></Button>
                  <div className="min-w-[240px] flex-1"><Slider min={0} max={Math.max(0, n - 1)} value={[k]} onValueChange={(v) => setK(v[0])} /></div>
                  <span className="w-36 text-xs tabular-nums">t = {f?.t ?? 0} {f ? `· day ${f.day + 1} ${String(f.hour).padStart(2, "0")}:00` : ""}</span>
                  <NativeSelect className="w-24" value={fps} onChange={(x) => setFps(Number(x.target.value))}>
                    {[2, 4, 8, 16, 32].map((v) => <option key={v} value={v}>{v} fps</option>)}
                  </NativeSelect>
                </CardContent>
              </Card>
              <Q q={frames}>
                {(fr) => (
                  <>
                    {e.static && <GridView info={e.static} frame={f} height={480} />}
                    <div className="grid gap-4 2xl:grid-cols-2">
                      <Card><CardHeader><CardTitle>Load & reliability</CardTitle></CardHeader><CardContent><SystemChart frames={fr.frames} cursor={f?.t} /></CardContent></Card>
                      <Card><CardHeader><CardTitle>Cost</CardTitle></CardHeader><CardContent><CostChart frames={fr.frames} cursor={f?.t} /></CardContent></Card>
                    </div>
                    <div className="grid gap-4 xl:grid-cols-2">
                      <Card>
                        <CardHeader><CardTitle>Action at step {f?.step ?? "—"}</CardTitle><CardDescription>Canonical JSON exactly as logged and hashed.</CardDescription></CardHeader>
                        <CardContent>{f?.step === null ? <div className="text-xs text-muted-foreground">Initial observation (no action yet).</div> : <JsonView value={action} />}</CardContent>
                      </Card>
                      <Card>
                        <CardHeader><CardTitle>Reward decomposition</CardTitle><CardDescription>Reward = −Σ costs − termination penalty + terminal value</CardDescription></CardHeader>
                        <CardContent>
                          {f?.components ? (
                            <Table>
                              <THead><TR><TH>Component</TH><TH>$</TH></TR></THead>
                              <TBody>
                                {Object.entries(f.components).map(([kk, v]) => <TR key={kk}><TD>{kk}</TD><TD className={v ? "" : "text-muted-foreground"}>{money(v, 2)}</TD></TR>)}
                                <TR><TD className="font-semibold">reward</TD><TD className="font-semibold">{money(f.reward, 2)}</TD></TR>
                              </TBody>
                            </Table>
                          ) : <div className="text-xs text-muted-foreground">—</div>}
                          {f?.valid === false && <div className="mt-2"><Alert kind="warning">Invalid action ({f.errors?.join(", ")}): hold executed with penalty.</Alert></div>}
                        </CardContent>
                      </Card>
                    </div>
                  </>
                )}
              </Q>
            </div>
          )}
        </Q>
      )}
    </div>
  );
}
