import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import "./index.css";
import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/store";
import { TooltipProvider } from "@/components/ui/misc";
import { Layout } from "@/components/Layout";
import { Login } from "@/pages/Login";
import { Overview } from "@/pages/Overview";
import { LiveSimulation } from "@/pages/LiveSimulation";
import { AgentLab } from "@/pages/AgentLab";
import { VerificationCenter } from "@/pages/VerificationCenter";
import { ScenarioLab } from "@/pages/ScenarioLab";
import { Analytics } from "@/pages/Analytics";
import { ReplayStudio } from "@/pages/ReplayStudio";
import { SystemConfig } from "@/pages/SystemConfig";

const qc = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5000,
      retry: (n, e) => !(e instanceof ApiError && [401, 403, 404, 422].includes(e.status)) && n < 2,
    },
  },
});

function App() {
  const token = useAuth((s) => s.token);
  if (!token) return <Login />;
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Overview />} />
        <Route path="live" element={<LiveSimulation />} />
        <Route path="agents" element={<AgentLab />} />
        <Route path="verification" element={<VerificationCenter />} />
        <Route path="scenarios" element={<ScenarioLab />} />
        <Route path="analytics" element={<Analytics />} />
        <Route path="replay" element={<ReplayStudio />} />
        <Route path="system" element={<SystemConfig />} />
        <Route path="*" element={<div className="text-sm text-muted-foreground">Page not found.</div>} />
      </Route>
    </Routes>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        <BrowserRouter>
          <App />
        </BrowserRouter>
      </TooltipProvider>
    </QueryClientProvider>
  </React.StrictMode>,
);
