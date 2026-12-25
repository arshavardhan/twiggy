import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, getToken, setToken } from "../api/client";
import type { Profile } from "../api/types";

interface AuthState {
  user: { id: string; email: string } | null;
  profile: Profile | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  signup: (body: Record<string, unknown>) => Promise<void>;
  demoLogin: (account: "veg" | "jain" | "nonveg") => Promise<void>;
  logout: () => Promise<void>;
  setProfile: (p: Profile) => void;
}

const Ctx = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthState["user"]>(null);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [loading, setLoading] = useState(!!getToken());

  useEffect(() => {
    if (!getToken()) return;
    api.me().then((r) => { setUser(r.user); setProfile(r.profile); })
      .catch(() => setToken(null))
      .finally(() => setLoading(false));
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    const r = await api.login(email, password);
    setToken(r.token); setUser(r.user); setProfile(r.profile);
  }, []);
  const demoLogin = useCallback(async (account: "veg" | "jain" | "nonveg") => {
    const r = await api.demoLogin(account);
    setToken(r.token); setUser(r.user); setProfile(r.profile);
  }, []);
  const signup = useCallback(async (body: Record<string, unknown>) => {
    const r = await api.signup(body);
    setToken(r.token); setUser(r.user); setProfile(r.profile);
  }, []);
  const logout = useCallback(async () => {
    try { await api.logout(); } catch { /* token may already be invalid */ }
    setToken(null); setUser(null); setProfile(null);
  }, []);

  return <Ctx.Provider value={{ user, profile, loading, login, signup, demoLogin, logout, setProfile }}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth outside AuthProvider");
  return v;
}
