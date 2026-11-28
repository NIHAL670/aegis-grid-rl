import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";
import type { Role } from "./types";

interface AuthState {
  token: string | null;
  name: string | null;
  role: Role | null;
  expiresAt: number | null;
  setSession: (s: { token: string; name: string; role: Role; expiresIn: number }) => void;
  logout: () => void;
}

/** Session token kept in sessionStorage (cleared when the tab closes). */
export const useAuth = create<AuthState>()(
  persist(
    (set) => ({
      token: null,
      name: null,
      role: null,
      expiresAt: null,
      setSession: ({ token, name, role, expiresIn }) =>
        set({ token, name, role, expiresAt: Date.now() + expiresIn * 1000 }),
      logout: () => set({ token: null, name: null, role: null, expiresAt: null }),
    }),
    { name: "aegis-auth", storage: createJSONStorage(() => sessionStorage) },
  ),
);

export function can(role: Role | null, action: "research" | "verify" | "admin") {
  if (!role) return false;
  if (role === "admin") return true;
  if (action === "research") return role === "researcher";
  if (action === "verify") return role === "verifier";
  return false;
}
