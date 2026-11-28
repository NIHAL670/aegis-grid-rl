import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { KeyRound, Zap } from "lucide-react";
import { api, errorText } from "@/lib/api";
import { useAuth } from "@/lib/store";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/form";
import { Alert } from "@/components/ui/misc";

export function Login() {
  const [key, setKey] = useState("");
  const setSession = useAuth((s) => s.setSession);
  const m = useMutation({
    mutationFn: (k: string) => api.login(k),
    onSuccess: (r) => setSession({ token: r.access_token, name: r.name, role: r.role, expiresIn: r.expires_in }),
  });
  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <Card className="w-full max-w-md">
        <CardHeader>
          <div className="mb-2 flex items-center gap-2 text-primary"><Zap className="h-5 w-5" /><span className="font-semibold">AEGIS</span></div>
          <CardTitle className="text-base">Sign in with an API key</CardTitle>
          <CardDescription>
            Keys are exchanged for a short-lived JWT. Roles: <b>admin</b>, <b>researcher</b> (run simulations &amp; experiments),
            <b> verifier</b> (verification only). Local development keys are documented in the README.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (key) m.mutate(key); }}>
            <Field label="API key">
              <Input type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} placeholder="dev-researcher-key" />
            </Field>
            {m.isError && <Alert kind="error" title="Sign-in failed">{errorText(m.error)}</Alert>}
            <Button type="submit" className="w-full" disabled={!key || m.isPending}><KeyRound />{m.isPending ? "Signing in…" : "Sign in"}</Button>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
