import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileJson, Fingerprint, Repeat, ShieldCheck, Wand2 } from "lucide-react";
import { api, errorText } from "@/lib/api";
import { money, shortHash, since } from "@/lib/format";
import type { Report } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/form";
import { Alert } from "@/components/ui/misc";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { RewardTrace } from "@/components/charts";
import { JsonView, Mono, PageHeader, Q, RequireRole, VerdictBadge } from "@/components/common";

function ReportView({ r }: { r: Report }) {
  const d = r.details ?? {};
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <VerdictBadge verdict={r.verdict} />
        <span className="text-muted-foreground">{r.kind} · by {r.requested_by} · {since(r.created_at)}</span>
        {r.score !== null && <span>Oracle score <b>{money(r.score, 2)}</b></span>}
        {d.reason && <span>end: {d.reason}</span>}
      </div>
      {r.issues.length > 0 ? (
        <div className="space-y-1">
          {r.issues.map((i, k) => (
            <Alert key={k} kind={i.code === "claim_mismatch" ? "warning" : "error"} title={i.code}>
              <Mono>{typeof i.detail === "string" ? i.detail : JSON.stringify(i.detail)}</Mono>
            </Alert>
          ))}
        </div>
      ) : <Alert title="No issues">The independent oracle re-derived every state, reward and hash from the seed and action log and found no discrepancy or invariant violation.</Alert>}
      {d.checks && (
        <Table>
          <THead><TR><TH>Determinism check</TH><TH>Result</TH></TR></THead>
          <TBody>{Object.entries(d.checks).map(([k, v]) => <TR key={k}><TD>{k}</TD><TD className={v === true || v === 0 ? "text-success" : "text-destructive"}>{String(v)}</TD></TR>)}</TBody>
        </Table>
      )}
      {d.metrics && (
        <div className="grid grid-cols-2 gap-2 text-xs md:grid-cols-4">
          {Object.entries(d.metrics).map(([k, v]) => <div key={k} className="rounded border p-2"><div className="text-muted-foreground">{k}</div><div className="font-semibold tabular-nums">{v}</div></div>)}
        </div>
      )}
      {d.rewards && d.rewards.length > 0 && <div><div className="mb-1 text-xs text-muted-foreground">Oracle-recomputed step cost</div><RewardTrace rewards={d.rewards} /></div>}
      {d.chains && d.chains.length > 0 && (
        <div>
          <div className="mb-1 text-xs text-muted-foreground">Hash chain (h_t = SHA-256(h_t−1 | canonical step record)) · final <Mono>{shortHash(d.final_chain, 16)}</Mono> · scenario commitment <Mono>{shortHash(d.commitment, 16)}</Mono></div>
          <div className="max-h-56 overflow-auto rounded border">
            <Table>
              <THead><TR><TH>t</TH><TH>Oracle reward</TH><TH>Unserved</TH><TH>Cascade</TH><TH>Valid</TH><TH>Chain</TH></TR></THead>
              <TBody>
                {d.chains.map((h, t) => (
                  <TR key={t}>
                    <TD>{t}</TD><TD>{money(d.rewards?.[t], 2)}</TD><TD>{d.steps?.[t]?.unserved ?? ""}</TD>
                    <TD>{d.steps?.[t]?.rounds ?? ""}</TD><TD>{d.steps?.[t]?.valid === false ? <span className="text-warning">no</span> : "yes"}</TD>
                    <TD><Mono>{h.slice(0, 24)}</Mono></TD>
                  </TR>
                ))}
              </TBody>
            </Table>
          </div>
        </div>
      )}
    </div>
  );
}

function TamperLab({ episodeId }: { episodeId: string | null }) {
  const qc = useQueryClient();
  const [text, setText] = useState("");
  const exp = useQuery({ queryKey: ["export", episodeId], queryFn: () => api.exportEpisode(episodeId!), enabled: !!episodeId });
  const submit = useMutation({
    mutationFn: () => api.verifySubmission(JSON.parse(text)),
    onSettled: () => qc.invalidateQueries({ queryKey: ["reports"] }),
  });
  const load = () => {
    if (!exp.data) return;
    const e = exp.data.episode as Record<string, unknown>;
    setText(JSON.stringify({ env_version: e.env_version, seed: e.seed, family: e.family, commitment: e.commitment,
      actions: e.actions, trace: e.trace }, null, 1));
  };
  const mutate = (kind: "action" | "claim" | "truncate") => {
    try {
      const s = JSON.parse(text);
      if (kind === "action") {
        const k = Math.min(10, s.actions.length - 1);
        const a = JSON.parse(s.actions[k]);
        a.dispatch[0] = a.dispatch[0] > 0 ? a.dispatch[0] - 1 : a.dispatch[0] + 1;
        s.actions[k] = canonical(a);
      } else if (kind === "claim") {
        s.claims = { score: 0, cost: 0 };
      } else {
        s.actions = s.actions.slice(0, Math.floor(s.actions.length / 2));
      }
      setText(JSON.stringify(s, null, 1));
    } catch { /* ignore */ }
  };
  let parseErr: string | null = null;
  try { if (text) JSON.parse(text); } catch (e) { parseErr = (e as Error).message; }
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        Export an episode in canonical form, optionally tamper with it, and submit it to the verifier. The verifier ignores claimed results and re-derives everything from the seed and the action log.
      </p>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="outline" disabled={!exp.data} onClick={load}><FileJson />Load selected episode export</Button>
        <Button size="sm" variant="outline" disabled={!text} onClick={() => mutate("action")}><Wand2 />Tamper: alter action #10</Button>
        <Button size="sm" variant="outline" disabled={!text} onClick={() => mutate("claim")}><Wand2 />Tamper: forge score claim</Button>
        <Button size="sm" variant="outline" disabled={!text} onClick={() => mutate("truncate")}><Wand2 />Tamper: truncate log</Button>
      </div>
      {exp.data && <div className="text-xs text-muted-foreground">Export sha256 <Mono>{shortHash(exp.data.sha256, 24)}</Mono> · {exp.data.bytes.toLocaleString()} bytes{exp.data.episode.hidden_seed ? " · hidden seed: verify by episode id only" : ""}</div>}
      <Textarea rows={10} value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} placeholder='{"env_version": ..., "seed": ..., "family": ..., "actions": [...]}' />
      {parseErr && <Alert kind="warning">JSON: {parseErr}</Alert>}
      <RequireRole action="verify">
        <Button size="sm" disabled={!text || !!parseErr || submit.isPending} onClick={() => submit.mutate()}><ShieldCheck />{submit.isPending ? "Verifying…" : "Verify submission"}</Button>
      </RequireRole>
      {submit.isError && <Alert kind="error">{errorText(submit.error)}</Alert>}
      {submit.data && <ReportView r={submit.data} />}
    </div>
  );
}

function canonical(v: unknown): string {
  if (Array.isArray(v)) return `[${v.map(canonical).join(",")}]`;
  if (v && typeof v === "object") {
    const o = v as Record<string, unknown>;
    return `{${Object.keys(o).sort().map((k) => `${JSON.stringify(k)}:${canonical(o[k])}`).join(",")}}`;
  }
  return JSON.stringify(v);
}

export function VerificationCenter() {
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const episodeId = params.get("episode");
  const eps = useQuery({ queryKey: ["episodes", "verify"], queryFn: () => api.episodes("?limit=200"), refetchInterval: 10000 });
  const reports = useQuery({ queryKey: ["reports", episodeId], queryFn: () => api.reports(episodeId ?? undefined) });
  const [current, setCurrent] = useState<Report | null>(null);
  const run = useMutation({
    mutationFn: (kind: "verify" | "det") => (kind === "verify" ? api.verifyEpisode(episodeId!) : api.determinism(episodeId!)),
    onSuccess: (r) => { setCurrent(r); qc.invalidateQueries({ queryKey: ["reports"] }); },
  });
  const openReport = useMutation({ mutationFn: api.report, onSuccess: setCurrent });
  useEffect(() => setCurrent(null), [episodeId]);
  return (
    <div>
      <PageHeader title="Deterministic Verification Center"
        description="Independent oracle (rational-arithmetic power flow, different slack bus, union-find islands) replays episodes from seed + actions; per-step SHA-256 hash chains localize any divergence. Agent/env-reported rewards are never trusted." />
      <div className="grid gap-4 xl:grid-cols-[420px_1fr]">
        <Card>
          <CardHeader><CardTitle>Episodes</CardTitle><CardDescription>Select an episode to verify.</CardDescription></CardHeader>
          <CardContent>
            <Q q={eps} empty={(d) => d.items.length === 0}>
              {(d) => (
                <div className="max-h-[560px] overflow-auto">
                  <Table>
                    <THead><TR><TH>Agent</TH><TH>Scenario</TH><TH>Steps</TH><TH>Status</TH></TR></THead>
                    <TBody>
                      {d.items.map((e) => (
                        <TR key={e.id} data-state={e.id === episodeId ? "selected" : undefined} className="cursor-pointer" onClick={() => setParams({ episode: e.id })}>
                          <TD className="font-medium">{e.agent}</TD><TD>{e.family}{e.hidden_seed ? " · hidden" : ` · s${e.seed}`}</TD><TD>{e.steps}</TD><TD><VerdictBadge verdict={e.verdict} /></TD>
                        </TR>
                      ))}
                    </TBody>
                  </Table>
                </div>
              )}
            </Q>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Verification</CardTitle></CardHeader>
          <CardContent>
            <Tabs defaultValue="episode">
              <TabsList><TabsTrigger value="episode">Episode replay</TabsTrigger><TabsTrigger value="tamper">Submission & tamper lab</TabsTrigger><TabsTrigger value="history">Report history</TabsTrigger></TabsList>
              <TabsContent value="episode" className="space-y-3">
                {!episodeId ? <div className="text-sm text-muted-foreground">Select an episode on the left.</div> : (
                  <>
                    <RequireRole action="verify">
                      <div className="flex gap-2">
                        <Button size="sm" disabled={run.isPending} onClick={() => run.mutate("verify")}><Fingerprint />Verify with oracle</Button>
                        <Button size="sm" variant="outline" disabled={run.isPending} onClick={() => run.mutate("det")}><Repeat />Determinism check (env re-run + 2× oracle)</Button>
                      </div>
                    </RequireRole>
                    {run.isPending && <div className="text-xs text-muted-foreground">Replaying with the oracle…</div>}
                    {run.isError && <Alert kind="error">{errorText(run.error)}</Alert>}
                    {current && <ReportView r={current} />}
                  </>
                )}
              </TabsContent>
              <TabsContent value="tamper"><TamperLab episodeId={episodeId} /></TabsContent>
              <TabsContent value="history">
                <Q q={reports} empty={(d) => d.length === 0}>
                  {(d) => (
                    <Table>
                      <THead><TR><TH>When</TH><TH>Kind</TH><TH>Episode</TH><TH>Verdict</TH><TH>Issues</TH><TH>By</TH></TR></THead>
                      <TBody>
                        {d.map((r) => (
                          <TR key={r.id} className="cursor-pointer" onClick={() => openReport.mutate(r.id)}>
                            <TD>{since(r.created_at)}</TD><TD>{r.kind}</TD><TD><Mono>{r.episode_id?.slice(0, 8) ?? "—"}</Mono></TD>
                            <TD><VerdictBadge verdict={r.verdict} /></TD><TD>{r.issues.map((i) => i.code).join(", ") || "none"}</TD><TD>{r.requested_by}</TD>
                          </TR>
                        ))}
                      </TBody>
                    </Table>
                  )}
                </Q>
                {current && <div className="mt-3"><JsonView value={{ id: current.id, verdict: current.verdict, issues: current.issues }} /></div>}
              </TabsContent>
            </Tabs>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
