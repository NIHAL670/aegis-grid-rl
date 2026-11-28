import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pause, Play, Plus, Send, SkipForward, Square, Trash2, Wifi, WifiOff } from "lucide-react";
import { api, errorText } from "@/lib/api";
import { useSimulationStream } from "@/lib/ws";
import { GEN_STATUS, money, num } from "@/lib/format";
import type { Frame, SimSummary, StaticInfo } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, NativeSelect, Textarea } from "@/components/ui/form";
import { Alert, Progress, Slider, Stat, Switch } from "@/components/ui/misc";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { GridView } from "@/components/GridView";
import { CostChart, SystemChart } from "@/components/charts";
import { PageHeader, RequireRole, StatusBadge, VerdictBadge } from "@/components/common";

function CreateForm({ onCreated }: { onCreated: (s: SimSummary) => void }) {
  const agents = useQuery({ queryKey: ["agents"], queryFn: api.agents });
  const scen = useQuery({ queryKey: ["scenarios"], queryFn: api.scenarios });
  const info = useQuery({ queryKey: ["sysinfo"], queryFn: api.systemInfo });
  const [agent, setAgent] = useState("planner");
  const [family, setFamily] = useState("train");
  const [seed, setSeed] = useState("7");
  const [hidden, setHidden] = useState(false);
  const [hiddenIndex, setHiddenIndex] = useState("0");
  const [speed, setSpeed] = useState(10);
  const m = useMutation({
    mutationFn: () => api.createSim({
      agent, family, speed,
      ...(hidden ? { hidden_index: Number(hiddenIndex) } : { seed: Number(seed) }),
    }),
    onSuccess: onCreated,
  });
  const seedOk = hidden ? /^\d+$/.test(hiddenIndex) : /^\d+$/.test(seed);
  return (
    <Card>
      <CardHeader><CardTitle>New simulation</CardTitle><CardDescription>Server-side session with its own environment and agent instance.</CardDescription></CardHeader>
      <CardContent className="space-y-3">
        <Field label="Agent">
          <NativeSelect value={agent} onChange={(e) => setAgent(e.target.value)}>
            {agents.data?.map((a) => <option key={a.name} value={a.name}>{a.name}</option>)}
            <option value="external">external (you / your agent submit actions)</option>
          </NativeSelect>
        </Field>
        <Field label="Scenario family">
          <NativeSelect value={family} onChange={(e) => setFamily(e.target.value)}>
            <optgroup label="Distributions">
              {scen.data?.families.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
            </optgroup>
            <optgroup label="Adversarial scenarios">
              {scen.data?.adversarial.map((s) => <option key={s.name} value={`adv:${s.name}`}>{s.name}</option>)}
            </optgroup>
          </NativeSelect>
        </Field>
        <div className="flex items-center justify-between">
          <span className="text-xs text-muted-foreground">Hidden evaluation seed</span>
          <Switch checked={hidden} onCheckedChange={setHidden} disabled={!info.data?.hidden_eval_enabled} />
        </div>
        {!info.data?.hidden_eval_enabled && <p className="text-[11px] text-muted-foreground">Hidden seeds need AEGIS_EVAL_KEY on the server.</p>}
        {hidden ? (
          <Field label="Hidden index" hint="The derived seed never leaves the server.">
            <Input value={hiddenIndex} onChange={(e) => setHiddenIndex(e.target.value)} inputMode="numeric" />
          </Field>
        ) : (
          <Field label="Public seed"><Input value={seed} onChange={(e) => setSeed(e.target.value)} inputMode="numeric" /></Field>
        )}
        <Field label={`Autoplay speed: ${speed} steps/s`}>
          <Slider min={1} max={60} step={1} value={[speed]} onValueChange={(v) => setSpeed(v[0])} />
        </Field>
        {m.isError && <Alert kind="error">{errorText(m.error)}</Alert>}
        <RequireRole action="research">
          <Button className="w-full" disabled={!seedOk || m.isPending} onClick={() => m.mutate()}><Plus />{m.isPending ? "Creating…" : "Create simulation"}</Button>
        </RequireRole>
      </CardContent>
    </Card>
  );
}

function ManualControl({ sim }: { sim: SimSummary }) {
  const qc = useQueryClient();
  const obs = useQuery({ queryKey: ["obs", sim.id], queryFn: () => api.observation(sim.id) });
  const [text, setText] = useState("");
  const [strict, setStrict] = useState(true);
  useEffect(() => {
    const o = obs.data?.observation as Record<string, number[]> | undefined;
    if (o && !text) {
      const dispatch = o.gen_output.map((p, g) => Math.min(Math.max(p, o.gen_lo[g]), o.gen_hi[g]));
      setText(JSON.stringify({ dispatch }, null, 0));
    }
  }, [obs.data, text]);
  const m = useMutation({
    mutationFn: () => api.action(sim.id, JSON.parse(text), strict),
    onSuccess: () => {
      setText("");
      qc.invalidateQueries({ queryKey: ["obs", sim.id] });
      qc.invalidateQueries({ queryKey: ["sims"] });
    },
  });
  let parseErr: string | null = null;
  try { if (text) JSON.parse(text); } catch (e) { parseErr = (e as Error).message; }
  return (
    <Card>
      <CardHeader>
        <CardTitle>External action</CardTitle>
        <CardDescription>Submit an action as JSON. The server validates it against the current constraints; with strict mode an invalid action is rejected (422) without stepping.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-2">
        <Textarea rows={5} value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} />
        <div className="flex items-center justify-between">
          <label className="flex items-center gap-2 text-xs text-muted-foreground"><Switch checked={strict} onCheckedChange={setStrict} />strict validation</label>
          <Button size="sm" disabled={!!parseErr || !text || m.isPending || sim.status === "finished"} onClick={() => m.mutate()}><Send />Submit action</Button>
        </div>
        {parseErr && <Alert kind="warning">JSON: {parseErr}</Alert>}
        {m.isError && <Alert kind="error" title="Rejected by server">{errorText(m.error)}</Alert>}
        {m.data && <Alert kind={m.data.valid ? "info" : "warning"}>Stepped to t={m.data.t} · {m.data.valid ? "valid" : `invalid (${m.data.errors?.join(", ")}) → hold + penalty`}</Alert>}
      </CardContent>
    </Card>
  );
}

function Alarms({ frames }: { frames: Frame[] }) {
  const events = useMemo(() => {
    const out: { t: number; kind: "error" | "warn" | "info"; text: string }[] = [];
    for (const f of frames) {
      if (f.step === null) continue;
      if (f.valid === false) out.push({ t: f.t, kind: "warn", text: `Invalid action: ${f.errors?.join(", ")}` });
      if (f.tripped?.length) out.push({ t: f.t, kind: "error", text: `Line trip: ${f.tripped.map((l) => `L${l}`).join(", ")}${f.cascade_rounds ? ` (cascade ×${f.cascade_rounds})` : ""}` });
      if ((f.unserved ?? 0) > 0) out.push({ t: f.t, kind: "error", text: `Under-frequency load shedding: ${f.unserved} MW unserved` });
      if ((f.islands ?? 1) > 1) out.push({ t: f.t, kind: "warn", text: `Grid islanded into ${f.islands} parts` });
      if ((f.shed ?? 0) > 0) out.push({ t: f.t, kind: "info", text: `Commanded load shed: ${f.shed} MW` });
      if (f.reason) out.push({ t: f.t, kind: f.reason === "collapse" ? "error" : "info", text: `Episode end: ${f.reason}` });
    }
    return out.reverse().slice(0, 80);
  }, [frames]);
  return (
    <div className="max-h-64 space-y-1 overflow-auto pr-1 text-xs">
      {events.length === 0 && <div className="text-muted-foreground">No alarms.</div>}
      {events.map((e, i) => (
        <div key={i} className="flex gap-2">
          <span className="w-10 shrink-0 text-right font-mono text-muted-foreground">t{e.t}</span>
          <span className={e.kind === "error" ? "text-destructive" : e.kind === "warn" ? "text-warning" : "text-muted-foreground"}>{e.text}</span>
        </div>
      ))}
    </div>
  );
}

function GenTable({ info, frame }: { info: StaticInfo; frame?: Frame }) {
  return (
    <Table>
      <THead><TR><TH>Unit</TH><TH>Type</TH><TH>Status</TH><TH>Output</TH><TH>Cap</TH><TH>Fuel / water</TH><TH>Pending</TH></TR></THead>
      <TBody>
        {info.gens.map((g) => (
          <TR key={g.id}>
            <TD>G{g.id} · bus {g.bus}</TD><TD>{g.type_name}</TD>
            <TD><Badge variant={frame?.gen_status[g.id] === 2 ? "success" : frame?.gen_status[g.id] === 4 ? "destructive" : "secondary"}>{GEN_STATUS[frame?.gen_status[g.id] ?? 0]}</Badge></TD>
            <TD>{frame?.gen_output[g.id] ?? 0} MW</TD><TD>{g.cap}</TD>
            <TD>{(frame?.gen_fuel[g.id] ?? -1) >= 0 ? `${num(frame!.gen_fuel[g.id])} MWh` : "—"}</TD>
            <TD>{frame?.pending_fuel[g.id] ? `${num(frame.pending_fuel[g.id])}` : ""}</TD>
          </TR>
        ))}
      </TBody>
    </Table>
  );
}

export function LiveSimulation() {
  const [params, setParams] = useSearchParams();
  const simId = params.get("sim");
  const qc = useQueryClient();
  const sims = useQuery({ queryKey: ["sims"], queryFn: api.sims, refetchInterval: 3000 });
  const sim = useQuery({ queryKey: ["sim", simId], queryFn: () => api.sim(simId!), enabled: !!simId, refetchInterval: 4000 });
  const stream = useSimulationStream(simId);
  const [speed, setSpeed] = useState<number | null>(null);
  const summary = stream.summary ?? sim.data ?? null;
  const frames = stream.frames;
  const last = frames[frames.length - 1];
  const info = sim.data?.static;

  const act = useMutation({
    mutationFn: async (kind: "step" | "start" | "pause" | "stop" | "delete") => {
      if (!simId) return;
      if (kind === "step") return api.stepSim(simId);
      if (kind === "start") return api.startSim(simId, speed ?? summary?.speed);
      if (kind === "pause") return api.pauseSim(simId);
      if (kind === "stop") return api.stopSim(simId);
      await api.deleteSim(simId);
      setParams({});
    },
    onSettled: () => { qc.invalidateQueries({ queryKey: ["sims"] }); qc.invalidateQueries({ queryKey: ["sim", simId] }); },
  });
  const running = summary?.status === "running";
  const finished = ["finished", "verifying", "stopped", "error"].includes(summary?.status ?? "");

  return (
    <div>
      <PageHeader title="Live RL Simulation" description="Run an agent against the grid and watch metered telemetry stream over a WebSocket. Unmetered lines show no flow, exactly as in the control room." />
      <div className="grid gap-4 xl:grid-cols-[300px_1fr]">
        <div className="space-y-4">
          <CreateForm onCreated={(s) => { setParams({ sim: s.id }); qc.invalidateQueries({ queryKey: ["sims"] }); }} />
          <Card>
            <CardHeader><CardTitle>Your sessions</CardTitle></CardHeader>
            <CardContent className="space-y-1">
              {sims.data?.length === 0 && <div className="text-xs text-muted-foreground">No sessions yet.</div>}
              {sims.data?.slice().reverse().map((s) => (
                <button key={s.id} onClick={() => setParams({ sim: s.id })}
                  className={`flex w-full items-center justify-between rounded-md px-2 py-1.5 text-left text-xs hover:bg-accent ${s.id === simId ? "bg-accent" : ""}`}>
                  <span><span className="font-medium">{s.agent}</span> · {s.family}{s.hidden_seed ? " · hidden" : ` · s${s.seed}`}</span>
                  <span className="flex items-center gap-1">t{s.t}<StatusBadge status={s.status} /></span>
                </button>
              ))}
            </CardContent>
          </Card>
        </div>
        <div className="min-w-0 space-y-4">
          {!simId && <Alert>Create or select a simulation to begin.</Alert>}
          {simId && sim.isError && <Alert kind="error">{errorText(sim.error)}</Alert>}
          {simId && summary && info && (
            <>
              <Card>
                <CardContent className="flex flex-wrap items-center gap-3 pt-4">
                  <div className="mr-2">
                    <div className="text-sm font-semibold">{summary.agent} · {summary.family}</div>
                    <div className="text-xs text-muted-foreground">{summary.hidden_seed ? `hidden index ${summary.hidden_index}` : `seed ${summary.seed}`} · session {summary.id.slice(0, 8)}</div>
                  </div>
                  <StatusBadge status={summary.status} />
                  <Badge variant={stream.state === "open" ? "success" : stream.state === "reconnecting" ? "warning" : "secondary"}>
                    {stream.state === "open" ? <Wifi className="h-3 w-3" /> : <WifiOff className="h-3 w-3" />}{stream.state}
                  </Badge>
                  <div className="ml-auto flex flex-wrap items-center gap-2">
                    {!summary.external && (
                      <>
                        <Button size="sm" variant="outline" disabled={running || finished || act.isPending} onClick={() => act.mutate("step")}><SkipForward />Step</Button>
                        {running
                          ? <Button size="sm" variant="secondary" onClick={() => act.mutate("pause")}><Pause />Pause</Button>
                          : <Button size="sm" disabled={finished} onClick={() => act.mutate("start")}><Play />Run</Button>}
                        <div className="w-32"><Slider min={1} max={60} value={[speed ?? summary.speed]} onValueChange={(v) => setSpeed(v[0])} /></div>
                        <span className="w-16 text-xs text-muted-foreground">{speed ?? summary.speed} st/s</span>
                      </>
                    )}
                    <Button size="sm" variant="outline" disabled={finished} onClick={() => act.mutate("stop")}><Square />Stop</Button>
                    <Button size="sm" variant="ghost" onClick={() => act.mutate("delete")} aria-label="Delete session"><Trash2 /></Button>
                  </div>
                  {act.isError && <div className="w-full"><Alert kind="error">{errorText(act.error)}</Alert></div>}
                  <div className="w-full"><Progress value={(100 * (last?.t ?? 0)) / summary.horizon} /></div>
                </CardContent>
              </Card>
              {summary.status === "finished" && summary.verification && (
                <Alert kind={summary.verification.verdict === "accepted" ? "info" : "error"} title="Episode complete — independently verified">
                  <span className="mr-2"><VerdictBadge verdict={summary.verification.verdict} /></span>
                  Oracle score {money(summary.verification.score, 2)} · env-reported {money(summary.verification.env_score, 2)} (not trusted).{" "}
                  {summary.episode_id && <Link className="underline" to={`/replay?episode=${summary.episode_id}`}>Open replay</Link>}{" · "}
                  {summary.episode_id && <Link className="underline" to={`/verification?episode=${summary.episode_id}`}>Verification details</Link>}
                </Alert>
              )}
              <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
                <Stat label="Hour" value={`${last?.t ?? 0} / ${summary.horizon}`} hint={last ? `day ${last.day + 1}, ${String(last.hour).padStart(2, "0")}:00` : undefined} />
                <Stat label="Cumulative cost" value={money(last?.cost_total ?? 0)} />
                <Stat label="Served load" value={`${num(last?.load_total)} MW`} hint={`forecast next ${num(last?.forecast_next)} MW`} />
                <Stat label="Unserved (last)" value={`${last?.unserved ?? 0} MW`} tone={(last?.unserved ?? 0) > 0 ? "bad" : "good"} />
                <Stat label="Islands / cascade" value={`${last?.islands ?? 1} / ${last?.cascade_rounds ?? 0}`} tone={(last?.islands ?? 1) > 1 ? "warn" : undefined} />
                <Stat label="Collapse counter" value={`${last?.collapse_count ?? 0} / 3`} tone={(last?.collapse_count ?? 0) > 0 ? "bad" : undefined} />
              </div>
              <GridView info={info} frame={last} />
              <div className="grid gap-4 2xl:grid-cols-2">
                <Card><CardHeader><CardTitle>Load, generation & reliability</CardTitle></CardHeader><CardContent><SystemChart frames={frames} /></CardContent></Card>
                <Card><CardHeader><CardTitle>Cost</CardTitle></CardHeader><CardContent><CostChart frames={frames} /></CardContent></Card>
              </div>
              <div className="grid gap-4 2xl:grid-cols-2">
                <Card><CardHeader><CardTitle>Alarms</CardTitle></CardHeader><CardContent><Alarms frames={frames} /></CardContent></Card>
                <Card><CardHeader><CardTitle>Generation fleet</CardTitle></CardHeader><CardContent><GenTable info={info} frame={last} /></CardContent></Card>
              </div>
              {summary.external && !finished && <ManualControl sim={summary} />}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
