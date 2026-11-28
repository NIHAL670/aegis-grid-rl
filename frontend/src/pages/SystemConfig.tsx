import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Save } from "lucide-react";
import { api, errorText } from "@/lib/api";
import { useAuth } from "@/lib/store";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/form";
import { Alert } from "@/components/ui/misc";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { Mono, PageHeader, Q } from "@/components/common";

export function SystemConfig() {
  const qc = useQueryClient();
  const { name, role, expiresAt } = useAuth();
  const info = useQuery({ queryKey: ["sysinfo"], queryFn: api.systemInfo });
  const health = useQuery({ queryKey: ["health"], queryFn: api.health });
  const cfg = useQuery({ queryKey: ["config"], queryFn: api.config });
  const spaces = useQuery({ queryKey: ["spaces"], queryFn: api.spaces });
  const [draft, setDraft] = useState<Record<string, string>>({});
  useEffect(() => {
    if (cfg.data) setDraft(Object.fromEntries(cfg.data.settings.map((s) => [s.key, String(s.value)])));
  }, [cfg.data]);
  const save = useMutation({
    mutationFn: () => {
      const changes: Record<string, number> = {};
      for (const s of cfg.data?.settings ?? []) {
        const v = Number(draft[s.key]);
        if (String(s.value) !== draft[s.key]) changes[s.key] = s.type === "int" ? Math.trunc(v) : v;
      }
      return api.updateConfig(changes);
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ["config"] }),
  });
  return (
    <div>
      <PageHeader title="System Configuration" description="Deployment status, runtime settings (admin only, validated and bounded server-side), and the strict Gymnasium observation/action spaces." />
      <div className="grid gap-4 xl:grid-cols-3">
        <Card>
          <CardHeader><CardTitle>Deployment</CardTitle></CardHeader>
          <CardContent>
            <Q q={info}>
              {(d) => (
                <Table>
                  <TBody>
                    {[
                      ["API version", d.version], ["Environment", `${d.env_id} (${d.env_version})`],
                      ["Database", `${d.database_backend} · ${health.data?.database ?? "…"}`],
                      ["Event bus", `${d.event_bus_backend} · ${health.data?.event_bus ?? "…"}`],
                      ["Experiment workers", d.experiment_workers], ["Hidden evaluation", d.hidden_eval_enabled ? "enabled (key configured)" : "disabled"],
                      ["Uptime", `${Math.round(d.uptime_s)} s`], ["Active simulations", d.active_simulations],
                      ["Stored episodes", d.counts.episodes], ["Experiments", d.counts.experiments],
                      ["Topology", `${d.env.n_bus} buses · ${d.env.n_line} lines · ${d.env.n_gen} units · ${d.env.n_bat} batteries · ${d.env.n_crew} crews`],
                      ["Scenario library", `${d.env.families.join(", ")} + ${d.env.adversarial} adversarial`],
                      ["VOLL / shed cost", `$${d.env.voll} / $${d.env.shed_cost} per MWh`],
                    ].map(([k, v]) => <TR key={String(k)}><TD className="text-muted-foreground">{k}</TD><TD>{String(v)}</TD></TR>)}
                  </TBody>
                </Table>
              )}
            </Q>
            {info.data?.insecure_defaults && <div className="mt-3"><Alert kind="warning" title="Insecure defaults">Default API keys or JWT secret detected.</Alert></div>}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Runtime settings</CardTitle><CardDescription>{cfg.data?.editable ? "You can edit these (admin)." : "Read-only for your role."}</CardDescription></CardHeader>
          <CardContent className="space-y-3">
            <Q q={cfg}>
              {(d) => (
                <>
                  {d.settings.map((s) => (
                    <div key={s.key} className="grid grid-cols-[1fr_120px] items-center gap-2">
                      <div><div className="font-mono text-xs">{s.key}</div><div className="text-[11px] text-muted-foreground">{s.help} · [{s.min}, {s.max}] · default {s.default}</div></div>
                      <Input value={draft[s.key] ?? ""} disabled={!d.editable} onChange={(e) => setDraft((x) => ({ ...x, [s.key]: e.target.value }))} />
                    </div>
                  ))}
                  {save.isError && <Alert kind="error" title="Rejected">{errorText(save.error)}</Alert>}
                  {save.isSuccess && <Alert>Saved.</Alert>}
                  {d.editable && <Button size="sm" onClick={() => save.mutate()} disabled={save.isPending}><Save />Save settings</Button>}
                </>
              )}
            </Q>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Session & security</CardTitle></CardHeader>
          <CardContent className="space-y-2 text-xs">
            <div>Signed in as <b>{name}</b> <Badge variant="outline">{role}</Badge></div>
            <div className="text-muted-foreground">Token expires {expiresAt ? new Date(expiresAt).toLocaleString() : "—"}</div>
            <ul className="list-disc space-y-1 pl-4 text-muted-foreground">
              <li>Roles are enforced server-side on every endpoint and WebSocket.</li>
              <li>Agent tokens are scoped to a single simulation (observation + action only).</li>
              <li>Hidden-seed episodes never expose their seed; only the verifier derives it.</li>
              <li>Observations are built from agent-visible data only; hidden state is never serialized.</li>
            </ul>
            <a className="text-primary underline" href="/docs" target="_blank" rel="noreferrer">OpenAPI docs (/docs)</a>
          </CardContent>
        </Card>
      </div>
      <Card className="mt-4">
        <CardHeader><CardTitle>Gymnasium spaces</CardTitle><CardDescription>Strictly typed integer spaces exposed by <Mono>GridEnv.observation_space</Mono> / <Mono>action_space</Mono>.</CardDescription></CardHeader>
        <CardContent>
          <Q q={spaces}>
            {(d) => (
              <div className="grid gap-4 lg:grid-cols-2">
                {(["action", "observation"] as const).map((kind) => (
                  <div key={kind}>
                    <div className="mb-1 text-xs font-medium">{kind}</div>
                    <Table>
                      <THead><TR><TH>key</TH><TH>type</TH><TH>shape</TH><TH>range</TH></TR></THead>
                      <TBody>
                        {Object.entries(d[kind]).map(([k, v]) => (
                          <TR key={k}><TD className="font-mono">{k}</TD><TD>{v.type}</TD><TD>{v.shape.length ? `(${v.shape.join(", ")})` : "()"}</TD>
                            <TD className="font-mono">{v.nvec ? `nvec ${[...new Set(v.nvec)].join("/")}` : `[${v.low}, ${v.high}]`}</TD></TR>
                        ))}
                      </TBody>
                    </Table>
                  </div>
                ))}
              </div>
            )}
          </Q>
        </CardContent>
      </Card>
    </div>
  );
}
