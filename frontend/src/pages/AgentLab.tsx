import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, FlaskConical } from "lucide-react";
import { api, errorText } from "@/lib/api";
import { money, pct, since } from "@/lib/format";
import type { Aggregate, Experiment } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, NativeSelect } from "@/components/ui/form";
import { Alert, Progress } from "@/components/ui/misc";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { PageHeader, Q, RequireRole, StatusBadge } from "@/components/common";

export function parseSeeds(s: string): number[] | null {
  const out: number[] = [];
  for (const part of s.split(",").map((x) => x.trim()).filter(Boolean)) {
    const m = part.match(/^(\d+)(?:-(\d+))?$/);
    if (!m) return null;
    const a = Number(m[1]);
    const b = m[2] ? Number(m[2]) : a;
    if (b < a || b - a > 500) return null;
    for (let i = a; i <= b; i++) out.push(i);
  }
  return out.length ? out : null;
}

export function SummaryTable({ rows }: { rows: Aggregate[] }) {
  return (
    <Table>
      <THead><TR><TH>Agent</TH><TH>Family</TH><TH>n</TH><TH>IQM score [95% CI]</TH><TH>Mean cost</TH><TH>Collapse [95% CI]</TH><TH>Unserved</TH><TH>Cascade steps</TH><TH>Rejected</TH></TR></THead>
      <TBody>
        {rows.map((r) => (
          <TR key={`${r.agent}-${r.family}`}>
            <TD className="font-medium">{r.agent}</TD><TD>{r.family}</TD><TD>{r.n}</TD>
            <TD>{money(r.iqm_score)} <span className="text-muted-foreground">[{money(r.iqm_ci[0])}, {money(r.iqm_ci[1])}]</span></TD>
            <TD>{money(r.mean_cost)}</TD>
            <TD>{pct(r.collapse_rate)} <span className="text-muted-foreground">[{pct(r.collapse_ci[0], 0)}, {pct(r.collapse_ci[1], 0)}]</span></TD>
            <TD>{r.unserved_pct === null ? "—" : `${r.unserved_pct.toFixed(2)}%`}</TD>
            <TD>{r.cascade_steps?.toFixed(1) ?? "—"}</TD>
            <TD className={r.rejected ? "text-destructive" : ""}>{r.rejected}</TD>
          </TR>
        ))}
      </TBody>
    </Table>
  );
}

export function ExperimentList({ onSelect, selected, filter }: { onSelect: (id: string) => void; selected: string | null; filter?: (e: Experiment) => boolean }) {
  const qc = useQueryClient();
  const exps = useQuery({
    queryKey: ["experiments"], queryFn: api.experiments,
    refetchInterval: (q) => (q.state.data?.some((e) => e.status === "running") ? 1500 : 8000),
  });
  const cancel = useMutation({ mutationFn: api.cancelExperiment, onSettled: () => qc.invalidateQueries({ queryKey: ["experiments"] }) });
  return (
    <Q q={exps} empty={(d) => d.filter(filter ?? (() => true)).length === 0}>
      {(d) => (
        <div className="space-y-2">
          {d.filter(filter ?? (() => true)).map((e) => (
            <div key={e.id} className={`cursor-pointer rounded-md border p-2 text-xs hover:bg-accent ${selected === e.id ? "border-primary" : ""}`} onClick={() => onSelect(e.id)}>
              <div className="flex items-center justify-between">
                <span className="font-medium">{e.name}</span>
                <span className="flex items-center gap-2"><StatusBadge status={e.status} />
                  {e.status === "running" && <Button size="sm" variant="ghost" onClick={(ev) => { ev.stopPropagation(); cancel.mutate(e.id); }}><Ban />Cancel</Button>}
                </span>
              </div>
              <div className="mt-1 text-muted-foreground">
                {(e.config.agents as string[]).join(", ")} · {(e.config.families as string[]).length} families · {e.done}/{e.total} done{e.failed ? ` · ${e.failed} failed` : ""} · {since(e.created_at)}
              </div>
              {e.status === "running" && <Progress className="mt-1" value={(100 * (e.done + e.failed)) / Math.max(1, e.total)} />}
            </div>
          ))}
        </div>
      )}
    </Q>
  );
}

export function AgentLab() {
  const qc = useQueryClient();
  const agents = useQuery({ queryKey: ["agents"], queryFn: api.agents });
  const [chosen, setChosen] = useState<string[]>(["greedy", "heuristic", "model_based"]);
  const [family, setFamily] = useState("train");
  const [seeds, setSeeds] = useState("100-103");
  const [name, setName] = useState("baseline comparison");
  const [sel, setSel] = useState<string | null>(null);
  const [pa, setPa] = useState("heuristic");
  const [pb, setPb] = useState("greedy");
  const parsed = parseSeeds(seeds);
  const create = useMutation({
    mutationFn: () => api.createExperiment({ name, agents: chosen, families: family === "both" ? ["train", "test"] : [family], seeds: parsed }),
    onSuccess: (e) => { setSel(e.id); qc.invalidateQueries({ queryKey: ["experiments"] }); },
  });
  const exp = useQuery({
    queryKey: ["experiment", sel], queryFn: () => api.experiment(sel!), enabled: !!sel,
    refetchInterval: (q) => (q.state.data?.status === "running" ? 2000 : false),
  });
  const paired = useQuery({ queryKey: ["paired", pa, pb, sel], queryFn: () => api.paired(pa, pb, sel ?? undefined), enabled: !!sel && pa !== pb });
  const total = (parsed?.length ?? 0) * chosen.length * (family === "both" ? 2 : 1);
  return (
    <div>
      <PageHeader title="Agent Laboratory" description="All baselines implement one interface: reset(observation, public static) → act(observation) → action. Batch evaluations run in worker processes and every episode is oracle-verified." />
      <div className="grid gap-4 lg:grid-cols-2 2xl:grid-cols-3">
        <Q q={agents}>
          {(list) => (
            <>
              {list.map((a) => (
                <Card key={a.name}>
                  <CardHeader>
                    <CardTitle className="flex items-center justify-between">{a.name}
                      <input type="checkbox" aria-label={`select ${a.name}`} checked={chosen.includes(a.name)}
                        onChange={(e) => setChosen((c) => (e.target.checked ? [...c, a.name] : c.filter((x) => x !== a.name)))} />
                    </CardTitle>
                    <CardDescription>{a.description}</CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-2 text-xs">
                    <div><span className="font-medium text-warning">Exposes: </span><span className="text-muted-foreground">{a.exposes}</span></div>
                    {Object.keys(a.params).length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {Object.entries(a.params).map(([k, v]) => <span key={k} className="rounded bg-muted px-1.5 py-0.5 font-mono text-[10px]">{k}={String(v)}</span>)}
                      </div>
                    )}
                  </CardContent>
                </Card>
              ))}
            </>
          )}
        </Q>
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-[360px_1fr]">
        <div className="space-y-4">
          <Card>
            <CardHeader><CardTitle>Run evaluation</CardTitle><CardDescription>Selected agents × family × seeds (paired: every agent sees the same seeds).</CardDescription></CardHeader>
            <CardContent className="space-y-3">
              <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
              <Field label="Family">
                <NativeSelect value={family} onChange={(e) => setFamily(e.target.value)}>
                  <option value="train">train</option><option value="test">test (shifted)</option><option value="both">train + test</option>
                </NativeSelect>
              </Field>
              <Field label="Seeds" hint="e.g. 100-109 or 1,5,9"><Input value={seeds} onChange={(e) => setSeeds(e.target.value)} /></Field>
              <div className="text-xs text-muted-foreground">Agents: {chosen.join(", ") || "none"} · {total} episodes</div>
              {!parsed && <Alert kind="warning">Invalid seed list.</Alert>}
              {create.isError && <Alert kind="error">{errorText(create.error)}</Alert>}
              <RequireRole action="research">
                <Button className="w-full" disabled={!parsed || !chosen.length || create.isPending} onClick={() => create.mutate()}><FlaskConical />Launch experiment</Button>
              </RequireRole>
            </CardContent>
          </Card>
          <Card><CardHeader><CardTitle>Experiments</CardTitle></CardHeader><CardContent><ExperimentList onSelect={setSel} selected={sel} /></CardContent></Card>
        </div>
        <Card>
          <CardHeader><CardTitle>Results{exp.data ? ` · ${exp.data.name}` : ""}</CardTitle><CardDescription>Verified scores only. Score = −(total cost incl. reliability penalties).</CardDescription></CardHeader>
          <CardContent className="space-y-4">
            {!sel && <div className="text-sm text-muted-foreground">Select an experiment.</div>}
            {sel && (
              <Q q={exp}>
                {(e) => (
                  <>
                    <div className="flex items-center gap-2 text-xs"><StatusBadge status={e.status} />{e.done}/{e.total} episodes{e.error && <span className="text-destructive">{e.error}</span>}</div>
                    {e.status === "running" && <Progress value={(100 * (e.done + e.failed)) / Math.max(1, e.total)} />}
                    {e.summary && e.summary.length > 0 ? <SummaryTable rows={e.summary} /> : <div className="text-xs text-muted-foreground">No finished episodes yet.</div>}
                    <div className="rounded-md border p-3">
                      <div className="mb-2 text-xs font-medium">Seed-paired comparison</div>
                      <div className="flex items-center gap-2">
                        <NativeSelect className="w-40" value={pa} onChange={(x) => setPa(x.target.value)}>{(e.config.agents as string[]).map((a) => <option key={a}>{a}</option>)}</NativeSelect>
                        <span className="text-xs">vs</span>
                        <NativeSelect className="w-40" value={pb} onChange={(x) => setPb(x.target.value)}>{(e.config.agents as string[]).map((a) => <option key={a}>{a}</option>)}</NativeSelect>
                      </div>
                      {paired.data && (
                        <div className="mt-2 text-xs">
                          {paired.data.n === 0 ? "No common seeds yet." : (
                            <>P({pa} beats {pb}) = <b>{pct(paired.data.win_rate)}</b> over {paired.data.n} paired episodes · mean score difference {money(paired.data.mean_diff)} [{money(paired.data.diff_ci?.[0])}, {money(paired.data.diff_ci?.[1])}]</>
                          )}
                        </div>
                      )}
                    </div>
                  </>
                )}
              </Q>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
