import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Swords } from "lucide-react";
import { api, errorText } from "@/lib/api";
import { money, pct } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, NativeSelect } from "@/components/ui/form";
import { Alert } from "@/components/ui/misc";
import { PageHeader, Q, RequireRole } from "@/components/common";
import { ExperimentList, parseSeeds } from "./AgentLab";

function heat(v: number | null, max: number) {
  if (v === null) return "transparent";
  const x = Math.max(0, Math.min(1, v / Math.max(max, 1e-9)));
  return `hsla(${120 - 120 * x}, 70%, 45%, ${0.25 + 0.6 * x})`;
}

export function ScenarioLab() {
  const qc = useQueryClient();
  const scen = useQuery({ queryKey: ["scenarios"], queryFn: api.scenarios });
  const agents = useQuery({ queryKey: ["agents"], queryFn: api.agents });
  const [cat, setCat] = useState("all");
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [chosenAgents, setChosenAgents] = useState<string[]>(["heuristic", "model_based"]);
  const [seeds, setSeeds] = useState("1-2");
  const [metric, setMetric] = useState<"unserved_pct" | "collapse_rate" | "mean_cost">("unserved_pct");
  const [expFilter, setExpFilter] = useState<string | null>(null);
  const matrix = useQuery({ queryKey: ["matrix", expFilter], queryFn: () => api.scenarioMatrix(expFilter ?? undefined), refetchInterval: 5000 });
  const cats = useMemo(() => ["all", ...new Set(scen.data?.adversarial.map((s) => s.category) ?? [])], [scen.data]);
  const list = (scen.data?.adversarial ?? []).filter((s) => (cat === "all" || s.category === cat)
    && (s.name.includes(search) || s.description.toLowerCase().includes(search.toLowerCase())));
  const parsed = parseSeeds(seeds);
  const launch = useMutation({
    mutationFn: () => api.createExperiment({ name: `adversarial: ${picked.length} scenarios`, agents: chosenAgents,
      families: picked.map((p) => `adv:${p}`), seeds: parsed }),
    onSuccess: (e) => { setExpFilter(e.id); qc.invalidateQueries({ queryKey: ["experiments"] }); },
  });
  const cells = matrix.data ?? [];
  const scenarios = [...new Set(cells.map((c) => c.scenario))].sort();
  const agentCols = [...new Set(cells.map((c) => c.agent))].sort();
  const max = Math.max(0, ...cells.map((c) => (metric === "mean_cost" ? (c.mean_cost ?? 0) : metric === "collapse_rate" ? (c.collapse_rate ?? 0) : (c.unserved_pct ?? 0))));
  return (
    <div>
      <PageHeader title="Adversarial Scenario Lab"
        description={`${scen.data?.adversarial.length ?? "…"} seeded adversarial scenarios: state-adaptive attacks on the most loaded lines, N-2 contingencies, telemetry spoofing and freezes, fuel embargoes, extreme weather and more. Parameters stay hidden; only these public descriptions are exposed.`} />
      <div className="grid gap-4 xl:grid-cols-[1fr_360px]">
        <Card>
          <CardHeader>
            <CardTitle>Scenario catalog</CardTitle>
            <div className="flex flex-wrap gap-2 pt-1">
              <Input className="w-56" placeholder="search…" value={search} onChange={(e) => setSearch(e.target.value)} />
              {cats.map((c) => <Button key={c} size="sm" variant={c === cat ? "default" : "outline"} onClick={() => setCat(c)}>{c}</Button>)}
              <Button size="sm" variant="ghost" onClick={() => setPicked(list.map((s) => s.name))}>select shown</Button>
              <Button size="sm" variant="ghost" onClick={() => setPicked([])}>clear</Button>
            </div>
          </CardHeader>
          <CardContent>
            <Q q={scen}>
              {() => (
                <div className="grid gap-2 md:grid-cols-2 2xl:grid-cols-3">
                  {list.map((s) => {
                    const on = picked.includes(s.name);
                    return (
                      <button key={s.name} onClick={() => setPicked((p) => (on ? p.filter((x) => x !== s.name) : [...p, s.name]))}
                        className={`rounded-md border p-2 text-left text-xs transition-colors hover:bg-accent ${on ? "border-primary bg-primary/5" : ""}`}>
                        <div className="flex items-center justify-between"><span className="font-mono font-medium">{s.name}</span><Badge variant="secondary">{s.category}</Badge></div>
                        <div className="mt-1 text-muted-foreground">{s.description}</div>
                      </button>
                    );
                  })}
                </div>
              )}
            </Q>
          </CardContent>
        </Card>
        <div className="space-y-4">
          <Card>
            <CardHeader><CardTitle>Launch adversarial evaluation</CardTitle><CardDescription>{picked.length} scenarios selected</CardDescription></CardHeader>
            <CardContent className="space-y-3">
              <div className="flex flex-wrap gap-2 text-xs">
                {agents.data?.map((a) => (
                  <label key={a.name} className="flex items-center gap-1">
                    <input type="checkbox" checked={chosenAgents.includes(a.name)} onChange={(e) => setChosenAgents((c) => (e.target.checked ? [...c, a.name] : c.filter((x) => x !== a.name)))} />{a.name}
                  </label>
                ))}
              </div>
              <Field label="Seeds" hint="Same topology per seed across scenarios (paired)."><Input value={seeds} onChange={(e) => setSeeds(e.target.value)} /></Field>
              <div className="text-xs text-muted-foreground">{picked.length * chosenAgents.length * (parsed?.length ?? 0)} episodes</div>
              {launch.isError && <Alert kind="error">{errorText(launch.error)}</Alert>}
              <RequireRole action="research">
                <Button className="w-full" disabled={!picked.length || !chosenAgents.length || !parsed || launch.isPending} onClick={() => launch.mutate()}><Swords />Run scenarios</Button>
              </RequireRole>
            </CardContent>
          </Card>
          <Card>
            <CardHeader><CardTitle>Adversarial experiments</CardTitle></CardHeader>
            <CardContent><ExperimentList selected={expFilter} onSelect={(id) => setExpFilter(id === expFilter ? null : id)}
              filter={(e) => (e.config.families as string[]).some((f) => f.startsWith("adv:"))} /></CardContent>
          </Card>
        </div>
      </div>
      <Card className="mt-4">
        <CardHeader>
          <CardTitle>Robustness matrix {expFilter ? "(selected experiment)" : "(all verified adversarial episodes)"}</CardTitle>
          <div className="flex items-center gap-2 pt-1">
            <NativeSelect className="w-56" value={metric} onChange={(e) => setMetric(e.target.value as typeof metric)}>
              <option value="unserved_pct">Unserved energy %</option><option value="collapse_rate">Collapse rate</option><option value="mean_cost">Mean cost</option>
            </NativeSelect>
            {expFilter && <Button size="sm" variant="ghost" onClick={() => setExpFilter(null)}>show all</Button>}
          </div>
        </CardHeader>
        <CardContent>
          <Q q={matrix} empty={(d) => d.length === 0}>
            {() => (
              <div className="overflow-auto">
                <table className="text-xs">
                  <thead><tr><th className="p-1 text-left">scenario</th>{agentCols.map((a) => <th key={a} className="p-1">{a}</th>)}</tr></thead>
                  <tbody>
                    {scenarios.map((s) => (
                      <tr key={s}>
                        <td className="p-1 pr-3 font-mono">{s}</td>
                        {agentCols.map((a) => {
                          const c = cells.find((x) => x.scenario === s && x.agent === a);
                          const v = !c ? null : metric === "mean_cost" ? c.mean_cost : metric === "collapse_rate" ? c.collapse_rate : c.unserved_pct;
                          return (
                            <td key={a} className="p-0.5">
                              <div className="min-w-[96px] rounded px-2 py-1 text-center tabular-nums" style={{ background: heat(v, max) }} title={c ? `n=${c.n}` : "no data"}>
                                {v === null ? "—" : metric === "mean_cost" ? money(v) : metric === "collapse_rate" ? pct(v, 0) : `${v.toFixed(2)}%`}
                              </div>
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Q>
        </CardContent>
      </Card>
    </div>
  );
}
