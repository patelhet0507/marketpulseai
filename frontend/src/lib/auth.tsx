import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { ApiError, api, setBearerTokenProvider, setStoredApiKey, setUnauthorizedHandler } from "@/lib/api";
import type { AuthConfig, AuthSession, AuthState, DisclaimerStatus, UserProfile } from "@/lib/types";

interface AuthContextValue extends AuthState {
  config: AuthConfig | null;
  loading: boolean;
  sessionExpired: boolean;
  /** True while the signed-in user still owes this login's SEBI disclaimer acknowledgement. */
  disclaimerPending: boolean;
  hasPermission: (permission: string) => boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, displayName: string, password: string) => Promise<string | undefined>;
  logout: () => Promise<void>;
  refreshSession: () => Promise<boolean>;
  acknowledgeDisclaimer: () => Promise<void>;
  updateProfile: (displayName: string) => Promise<UserProfile>;
}

const EMPTY_STATE: AuthState = {
  user: null,
  permissions: [],
  role: null,
  session_id: null,
  auth_method: null,
  // Anonymous / no-auth sessions have nothing to acknowledge; the backend
  // reports acknowledged=true for them (and for a real user only once the
  // current login family has acknowledged).
  disclaimer_acknowledged: true,
};

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [config, setConfig] = useState<AuthConfig | null>(null);
  const [state, setState] = useState<AuthState>(EMPTY_STATE);
  const [loading, setLoading] = useState(true);
  const [sessionExpired, setSessionExpired] = useState(false);
  // Short-lived access token is held in memory only; refresh stays in an HttpOnly cookie.
  const accessToken = useRef<string | null>(null);

  const previousUserId = useRef<string | null>(null);

  const applyMe = useCallback(async () => {
    const me = await api.get<AuthState>("/auth/me");
    // Account switching must not leak the previous account's browser-held
    // legacy API key into the new account's session.
    if (previousUserId.current && me.user && previousUserId.current !== me.user.id) {
      setStoredApiKey("");
    }
    previousUserId.current = me.user?.id ?? null;
    setState({
      user: me.user,
      permissions: me.permissions ?? [],
      role: me.role,
      session_id: me.session_id,
      auth_method: me.auth_method,
      disclaimer_acknowledged: me.disclaimer_acknowledged ?? true,
      disclaimer_version: me.disclaimer_version,
    });
    setSessionExpired(false);
  }, []);

  const refreshSession = useCallback(async (): Promise<boolean> => {
    try {
      const refreshed = await api.post<AuthSession>("/auth/refresh");
      accessToken.current = refreshed.access_token;
      await applyMe();
      return true;
    } catch {
      accessToken.current = null;
      setState(EMPTY_STATE);
      setSessionExpired(true);
      return false;
    }
  }, [applyMe]);

  useEffect(() => {
    setBearerTokenProvider(() => accessToken.current);
    setUnauthorizedHandler(refreshSession);
    let active = true;
    (async () => {
      try {
        const cfg = await api.get<AuthConfig>("/auth/config");
        if (!active) return;
        setConfig(cfg);
        try {
          await applyMe();
        } catch (err) {
          if (err instanceof ApiError && err.status === 401) {
            await refreshSession();
          } else if (!active) return;
        }
      } catch {
        if (active) setState(EMPTY_STATE);
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
      setBearerTokenProvider(null);
      setUnauthorizedHandler(null);
    };
  }, [applyMe, refreshSession]);

  const login = useCallback(async (email: string, password: string) => {
    const session = await api.post<AuthSession>("/auth/login", { email, password });
    accessToken.current = session.access_token;
    await applyMe();
    setSessionExpired(false);
  }, [applyMe]);

  const register = useCallback(async (email: string, displayName: string, password: string) => {
    const result = await api.post<AuthSession>("/auth/register", {
      email,
      display_name: displayName,
      password,
    });
    if (result.access_token) {
      accessToken.current = result.access_token;
      await applyMe();
      setSessionExpired(false);
    }
    return result.message;
  }, [applyMe]);

  const logout = useCallback(async () => {
    try {
      await api.post("/auth/logout");
    } finally {
      accessToken.current = null;
      previousUserId.current = null;
      // Private browser state never survives logout into the next account.
      setStoredApiKey("");
      setState(EMPTY_STATE);
      setSessionExpired(false);
    }
  }, []);

  const acknowledgeDisclaimer = useCallback(async () => {
    const status = await api.post<DisclaimerStatus>("/auth/disclaimer/acknowledge", { acknowledged: true });
    setState((prev) => ({
      ...prev,
      disclaimer_acknowledged: status.acknowledged,
      disclaimer_version: status.disclaimer_version,
    }));
  }, []);

  const updateProfile = useCallback(async (displayName: string) => {
    const updated = await api.patch<UserProfile>("/auth/me", { display_name: displayName });
    setState((prev) => ({ ...prev, user: updated }));
    return updated;
  }, []);

  const hasPermission = useCallback(
    (permission: string) => {
      if (state.user) return state.permissions.includes(permission);
      // Backend remains the authority; when auth is disabled in development the
      // UI does not block access to local dashboard routes.
      return !config?.auth_required;
    },
    [config?.auth_required, state.permissions, state.user],
  );

  const disclaimerPending = Boolean(state.user) && state.disclaimer_acknowledged === false;

  const value = useMemo<AuthContextValue>(
    () => ({ ...state, config, loading, sessionExpired, disclaimerPending, hasPermission, login, register, logout, refreshSession, acknowledgeDisclaimer, updateProfile }),
    [state, config, loading, sessionExpired, disclaimerPending, hasPermission, login, register, logout, refreshSession, acknowledgeDisclaimer, updateProfile],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
