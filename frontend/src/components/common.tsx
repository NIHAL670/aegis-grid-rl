import type { ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import { CheckCircle2, ShieldAlert, XCircle } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Alert, Skeleton } from "@/components/ui/misc";
import { errorText } from "@/lib/api";
import { can, useAuth } from "@/lib/store";

export function PageHeader({ title, description, actions }: { title: string; description?: string; actions?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        {description && <p className="mt-0.5 max-w-3xl text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

/** Renders loading skeleton / error / empty states uniformly. */
export function Q<T>({ q, children, empty, rows = 3 }: {
  q: UseQueryResult<T>; children: (d: T) => ReactNode; empty?: (d: T) => boolean; rows?: number;
}) {
  if (q.isPending) return <div className="space-y-2">{Array.from({ length: rows }).map((_, i) => <Skeleton key={i} className="h-6 w-full" />)}</div>;
  if (q.isError) return <Alert kind="error" title="Request failed">{errorText(q.error)}</Alert>;
  if (empty && empty(q.data)) return <div className="py-6 text-center text-sm text-muted-foreground">Nothing here yet.</div>;
  return <>{children(q.data)}</>;
}

export function VerdictBadge({ verdict }: { verdict: string | null | undefined }) {
  if (verdict === "accepted") return <Badge variant="success"><CheckCircle2 className="h-3 w-3" />verified</Badge>;
  if (verdict === "rejected") return <Badge variant="destructive"><XCircle className="h-3 w-3" />rejected</Badge>;
  return <Badge variant="secondary">unverified</Badge>;
}

export function StatusBadge({ status }: { status: string }) {
  const v = status === "running" ? "default" : status === "finished" ? "success" : status === "error" || status === "failed" ? "destructive"
    : status === "verifying" ? "warning" : "secondary";
  return <Badge variant={v as "default"}>{status}</Badge>;
}

export function RequireRole({ action, children }: { action: "research" | "verify" | "admin"; children: ReactNode }) {
  const role = useAuth((s) => s.role);
  if (can(role, action)) return <>{children}</>;
  const need = action === "research" ? "researcher or admin" : action === "verify" ? "verifier or admin" : "admin";
  return (
    <div className="flex items-center gap-2 rounded-md border border-dashed px-3 py-2 text-xs text-muted-foreground">
      <ShieldAlert className="h-4 w-4" />Requires the {need} role (you are signed in as {role}). The server enforces this too.
    </div>
  );
}

export function JsonView({ value, className }: { value: unknown; className?: string }) {
  return (
    <pre className={`max-h-80 overflow-auto rounded-md border bg-muted/40 p-2 font-mono text-[11px] leading-relaxed ${className ?? ""}`}>
      {typeof value === "string" ? value : JSON.stringify(value, null, 2)}
    </pre>
  );
}

export function Mono({ children }: { children: ReactNode }) {
  return <span className="font-mono text-[11px]">{children}</span>;
}
