import { NavLink, Outlet } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Activity, BarChart3, FlaskConical, Gauge, LogOut, PlayCircle, Settings, ShieldCheck, Swords, Zap,
} from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/store";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

const NAV = [
  { to: "/", label: "Overview", icon: Gauge, end: true },
  { to: "/live", label: "Live Simulation", icon: PlayCircle },
  { to: "/agents", label: "Agent Laboratory", icon: FlaskConical },
  { to: "/verification", label: "Verification Center", icon: ShieldCheck },
  { to: "/scenarios", label: "Adversarial Lab", icon: Swords },
  { to: "/analytics", label: "Benchmark Analytics", icon: BarChart3 },
  { to: "/replay", label: "Replay Studio", icon: Activity },
  { to: "/system", label: "System Configuration", icon: Settings },
];

export function Layout() {
  const { name, role, logout } = useAuth();
  const health = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 10000, retry: 0 });
  const ok = health.data?.status === "ok";
  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 hidden h-screen w-56 shrink-0 flex-col border-r bg-card/60 p-3 md:flex">
        <div className="mb-5 flex items-center gap-2 px-2">
          <div className="flex h-8 w-8 items-center justify-center rounded-md bg-primary/15 text-primary"><Zap className="h-4 w-4" /></div>
          <div>
            <div className="text-sm font-semibold leading-tight">AEGIS</div>
            <div className="text-[10px] text-muted-foreground">Grid RL research platform</div>
          </div>
        </div>
        <nav className="flex flex-1 flex-col gap-0.5">
          {NAV.map(({ to, label, icon: Icon, end }) => (
            <NavLink key={to} to={to} end={end}
              className={({ isActive }) => cn("flex items-center gap-2 rounded-md px-2 py-1.5 text-sm text-muted-foreground hover:bg-accent hover:text-foreground",
                isActive && "bg-accent text-foreground")}>
              <Icon className="h-4 w-4" />{label}
            </NavLink>
          ))}
        </nav>
        <div className="mt-3 space-y-2 border-t pt-3 text-xs">
          <div className="flex items-center gap-2">
            <span className={cn("h-2 w-2 rounded-full", health.isPending ? "bg-muted-foreground" : ok ? "bg-success" : "bg-destructive")} />
            <span className="text-muted-foreground">
              {health.isPending ? "checking backend…" : ok ? `API ${health.data?.version} · ${health.data?.env_version}` : "backend unreachable"}
            </span>
          </div>
          <div className="flex items-center justify-between">
            <div><div className="font-medium">{name}</div><Badge variant="outline" className="mt-0.5">{role}</Badge></div>
            <Button size="icon" variant="ghost" onClick={logout} aria-label="Sign out"><LogOut /></Button>
          </div>
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-2 overflow-x-auto border-b px-3 py-2 md:hidden">
          {NAV.map(({ to, label, end }) => (
            <NavLink key={to} to={to} end={end} className={({ isActive }) => cn("whitespace-nowrap rounded px-2 py-1 text-xs", isActive ? "bg-accent" : "text-muted-foreground")}>{label}</NavLink>
          ))}
        </header>
        <main className="mx-auto w-full max-w-[1500px] flex-1 p-4 md:p-6"><Outlet /></main>
      </div>
    </div>
  );
}
