import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { money, pct } from "@/lib/format";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { NativeSelect } from "@/components/ui/form";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { IqmBarChart, TradeoffScatter } from "@/components/charts";
import { PageHeader, Q } from "@/components/common";
import { SummaryTable } from "./AgentLab";

export function Analytics() {
  const [group, setGroup] = useState<"family" | "coarse">("coarse");
  const [exp, setExp] = useState<string>("");
  const exps = useQuery({ queryKey: ["experiments"], queryFn: api.experiments });
  const agents = useQuery({ queryKey: ["agents"], queryFn: api.agents });
  const summary = useQuery({ queryKey: ["summary", group, exp], queryFn: () => api.summary(exp || undefined, group), refetchInterval: 10000 });
  const [a, setA] = useState("planner");
  const [b, setB] = useState("heuristic");
  const paired = useQuery({ queryKey: ["paired-all", a, b, exp], queryFn: () => api.paired(a, b, exp || undefined), enabled: a !== b });
  return (
    <div>
      <PageHeader title="Benchmark Analytics"
        description="Aggregates over oracle-verified episodes only. Robust statistics: interquartile mean with stratified bootstrap 95% CIs; collapse (catastrophic failure) rates with Wilson intervals; seed-paired win rates."
        actions={
          <>
            <NativeSelect className="w-64" value={exp} onChange={(e) => setExp(e.target.value)}>
              <option value="">All episodes</option>
              {exps.data?.map((e) => <option key={e.id} value={e.id}>{e.name} ({e.done}/{e.total})</option>)}
            </NativeSelect>
            <Tabs value={group} onValueChange={(v) => setGroup(v as "family" | "coarse")}>
              <TabsList><TabsTrigger value="coarse">train / test / adversarial</TabsTrigger><TabsTrigger value="family">per scenario</TabsTrigger></TabsList>
            </Tabs>
          </>
        } />
      <Q q={summary} empty={(d) => d.length === 0}>
        {(rows) => (
          <div className="space-y-4">
            <div className="grid gap-4 xl:grid-cols-2">
              <Card><CardHeader><CardTitle>IQM episode cost by agent</CardTitle><CardDescription>Lower is better · whiskers = 95% bootstrap CI</CardDescription></CardHeader>
                <CardContent><IqmBarChart rows={rows} height={300} /></CardContent></Card>
              <Card><CardHeader><CardTitle>Cost vs reliability trade-off</CardTitle><CardDescription>Each point is an agent × family; size = number of episodes</CardDescription></CardHeader>
                <CardContent><TradeoffScatter rows={rows} height={300} /></CardContent></Card>
            </div>
            <Card><CardHeader><CardTitle>Summary</CardTitle></CardHeader><CardContent><SummaryTable rows={rows} /></CardContent></Card>
          </div>
        )}
      </Q>
      <Card className="mt-4">
        <CardHeader><CardTitle>Seed-paired comparison</CardTitle><CardDescription>Only episodes sharing family and seed (or hidden index) are compared.</CardDescription></CardHeader>
        <CardContent className="flex flex-wrap items-center gap-2 text-sm">
          <NativeSelect className="w-44" value={a} onChange={(e) => setA(e.target.value)}>{agents.data?.map((x) => <option key={x.name}>{x.name}</option>)}</NativeSelect>
          <span>vs</span>
          <NativeSelect className="w-44" value={b} onChange={(e) => setB(e.target.value)}>{agents.data?.map((x) => <option key={x.name}>{x.name}</option>)}</NativeSelect>
          {paired.data && (paired.data.n === 0 ? <span className="text-muted-foreground">no paired episodes</span> : (
            <span>P({a} &gt; {b}) = <b>{pct(paired.data.win_rate)}</b> over {paired.data.n} pairs · mean score Δ {money(paired.data.mean_diff)} [{money(paired.data.diff_ci?.[0])}, {money(paired.data.diff_ci?.[1])}]</span>
          ))}
        </CardContent>
      </Card>
    </div>
  );
}
