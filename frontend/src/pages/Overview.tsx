import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { money, num, pct, since } from "@/lib/format";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Alert, Stat } from "@/components/ui/misc";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { IqmBarChart } from "@/components/charts";
import { PageHeader, Q, VerdictBadge } from "@/components/common";

export function Overview() {
  const ov = useQuery({ queryKey: ["overview"], queryFn: api.overview, refetchInterval: 5000 });
  const info = useQuery({ queryKey: ["sysinfo"], queryFn: api.systemInfo });
  return (
    <div>
      <PageHeader title="Overview" description="Live state of the platform. Every score shown is recomputed by the independent oracle verifier; environment-reported rewards are never aggregated." />
      {info.data?.insecure_defaults && (
        <div className="mb-4"><Alert kind="warning" title="Development credentials in use">
          The server is running with default API keys and/or JWT secret. Set AEGIS_API_KEYS and AEGIS_JWT_SECRET before exposing it.
        </Alert></div>
      )}
      <Q q={ov} rows={4}>
        {(d) => (
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
              <Stat label="Active simulations" value={d.active_simulations} />
              <Stat label="Episodes" value={num(d.episodes)} hint={`${num(d.accepted_episodes)} verified`} />
              <Stat label="Verification rate" value={d.episodes ? pct(d.accepted_episodes / d.episodes) : "—"} tone={d.episodes && d.accepted_episodes === d.episodes ? "good" : undefined} />
              <Stat label="Experiments" value={num(d.experiments)} hint={`${d.running_experiments} running`} />
              <Stat label="Verification reports" value={num(d.verification_reports)} />
              <Stat label="Rejected reports" value={num(d.rejected_reports)} tone={d.rejected_reports ? "warn" : undefined} hint="tamper / invariant failures" />
              <Stat label="Environment" value={info.data?.env_id ?? "…"} hint={info.data ? `${info.data.env.n_bus} buses · ${info.data.env.n_line} lines · ${info.data.env.horizon}h` : undefined} />
            </div>
            <div className="grid gap-4 xl:grid-cols-5">
              <Card className="xl:col-span-3">
                <CardHeader>
                  <CardTitle>Leaderboard (all verified episodes)</CardTitle>
                  <CardDescription>Ranked by interquartile-mean episode score (higher = cheaper, more reliable). Bars show IQM cost with 95% bootstrap CI.</CardDescription>
                </CardHeader>
                <CardContent>
                  {d.leaderboard.length === 0 ? <div className="py-8 text-center text-sm text-muted-foreground">Run a simulation or an experiment to populate the leaderboard.</div> : (
                    <>
                      <IqmBarChart rows={d.leaderboard} height={220} />
                      <Table>
                        <THead><TR><TH>#</TH><TH>Agent</TH><TH>n</TH><TH>IQM score</TH><TH>Collapse rate</TH><TH>Unserved</TH><TH>Mean cost</TH></TR></THead>
                        <TBody>
                          {d.leaderboard.map((r) => (
                            <TR key={r.agent}>
                              <TD>{r.rank}</TD><TD className="font-medium">{r.agent}</TD><TD>{r.n}</TD>
                              <TD>{money(r.iqm_score)}</TD><TD>{pct(r.collapse_rate)}</TD>
                              <TD>{r.unserved_pct === null ? "—" : `${r.unserved_pct.toFixed(2)}%`}</TD><TD>{money(r.mean_cost)}</TD>
                            </TR>
                          ))}
                        </TBody>
                      </Table>
                    </>
                  )}
                </CardContent>
              </Card>
              <Card className="xl:col-span-2">
                <CardHeader><CardTitle>Recent episodes</CardTitle><CardDescription>Open any episode in the Replay Studio.</CardDescription></CardHeader>
                <CardContent>
                  {d.recent.length === 0 ? <div className="py-8 text-center text-sm text-muted-foreground">No episodes yet.</div> : (
                    <Table>
                      <THead><TR><TH>Agent</TH><TH>Scenario</TH><TH>Cost</TH><TH>Status</TH><TH>When</TH></TR></THead>
                      <TBody>
                        {d.recent.map((e) => (
                          <TR key={e.id}>
                            <TD><Link className="text-primary hover:underline" to={`/replay?episode=${e.id}`}>{e.agent}</Link></TD>
                            <TD>{e.family}{e.hidden_seed ? " · hidden" : ` · s${e.seed}`}</TD>
                            <TD>{money(e.verified_cost)}</TD>
                            <TD className="space-x-1"><VerdictBadge verdict={e.verdict} />{e.collapsed && <span className="text-destructive">collapse</span>}</TD>
                            <TD className="text-muted-foreground">{since(e.created_at)}</TD>
                          </TR>
                        ))}
                      </TBody>
                    </Table>
                  )}
                </CardContent>
              </Card>
            </div>
          </div>
        )}
      </Q>
    </div>
  );
}
