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
import { CheckCircle2, AlertTriangle, Info, XCircle, X, Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";

export type ToastVariant = "success" | "error" | "warning" | "info" | "loading";

export interface ToastAction {
  label: string;
  onClick: () => void;
}

export interface ToastOptions {
  id?: string;
  title?: string;
  description?: string;
  variant?: ToastVariant;
  /** ms before auto-dismiss; 0 keeps it until dismissed/replaced. */
  duration?: number;
  /** Critical errors stay until the user dismisses them. */
  persistent?: boolean;
  action?: ToastAction;
  /** Dedupe key; repeated identical keys update the existing toast. */
  dedupeKey?: string;
}

export interface ToastRecord extends Required<Pick<ToastOptions, "id" | "variant" | "duration">> {
  title: string;
  description?: string;
  persistent: boolean;
  action?: ToastAction;
  dedupeKey?: string;
  createdAt: number;
}

interface ToastContextValue {
  toasts: ToastRecord[];
  show: (options: ToastOptions) => string;
  success: (title: string, description?: string, options?: Partial<ToastOptions>) => string;
  error: (title: string, description?: string, options?: Partial<ToastOptions>) => string;
  warning: (title: string, description?: string, options?: Partial<ToastOptions>) => string;
  info: (title: string, description?: string, options?: Partial<ToastOptions>) => string;
  loading: (title: string, description?: string) => string;
  dismiss: (id: string) => void;
  /** Replace a loading toast with a final result. */
  update: (id: string, options: ToastOptions) => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

const MAX_VISIBLE = 5;
const DEFAULT_DURATION: Record<ToastVariant, number> = {
  success: 4200,
  info: 5000,
  warning: 7000,
  error: 9000,
  loading: 0,
};

let counter = 0;
const nextId = () => `toast-${Date.now()}-${counter++}`;

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastRecord[]>([]);
  const timers = useRef<Map<string, number>>(new Map());

  const clearTimer = useCallback((id: string) => {
    const handle = timers.current.get(id);
    if (handle !== undefined) {
      window.clearTimeout(handle);
      timers.current.delete(id);
    }
  }, []);

  const dismiss = useCallback(
    (id: string) => {
      clearTimer(id);
      setToasts((prev) => prev.filter((t) => t.id !== id));
    },
    [clearTimer],
  );

  const scheduleDismiss = useCallback(
    (toast: ToastRecord) => {
      clearTimer(toast.id);
      if (toast.duration > 0) {
        const handle = window.setTimeout(() => dismiss(toast.id), toast.duration);
        timers.current.set(toast.id, handle);
      }
    },
    [clearTimer, dismiss],
  );

  const show = useCallback(
    (options: ToastOptions): string => {
      const variant = options.variant ?? "info";
      const id = options.id ?? nextId();
      const dedupeKey = options.dedupeKey ?? (options.title ? `${variant}:${options.title}` : undefined);
      const duration = options.persistent ? 0 : (options.duration ?? DEFAULT_DURATION[variant]);
      const record: ToastRecord = {
        id,
        variant,
        title: options.title ?? "",
        description: options.description,
        duration,
        persistent: options.persistent ?? false,
        action: options.action,
        dedupeKey,
        createdAt: Date.now(),
      };

      setToasts((prev) => {
        // Deduplicate: same explicit key, or same variant+title within 4s.
        const existingIndex = prev.findIndex((t) =>
          options.dedupeKey
            ? t.dedupeKey === options.dedupeKey
            : t.variant === variant && t.title === record.title && Date.now() - t.createdAt < 4000,
        );
        let next: ToastRecord[];
        if (existingIndex >= 0) {
          const existing = prev[existingIndex];
          clearTimer(existing.id);
          const merged: ToastRecord = { ...record, id: existing.id, createdAt: existing.createdAt };
          next = [...prev];
          next[existingIndex] = merged;
          scheduleDismiss(merged);
          return next;
        }
        next = [...prev, record];
        if (next.length > MAX_VISIBLE) {
          const removed = next.slice(0, next.length - MAX_VISIBLE);
          removed.forEach((t) => clearTimer(t.id));
          next = next.slice(-MAX_VISIBLE);
        }
        scheduleDismiss(record);
        return next;
      });
      return id;
    },
    [clearTimer, scheduleDismiss],
  );

  const update = useCallback(
    (id: string, options: ToastOptions) => {
      setToasts((prev) => {
        const index = prev.findIndex((t) => t.id === id);
        if (index < 0) {
          // Loading toast may already be gone; show the result instead.
          show({ ...options, id: undefined });
          return prev;
        }
        const variant = options.variant ?? prev[index].variant;
        const merged: ToastRecord = {
          ...prev[index],
          ...options,
          id,
          variant,
          title: options.title ?? prev[index].title,
          duration: options.persistent ? 0 : (options.duration ?? DEFAULT_DURATION[variant]),
          persistent: options.persistent ?? false,
        };
        const next = [...prev];
        next[index] = merged;
        scheduleDismiss(merged);
        return next;
      });
    },
    [scheduleDismiss, show],
  );

  const value = useMemo<ToastContextValue>(
    () => ({
      toasts,
      show,
      dismiss,
      update,
      success: (title, description, options) => show({ ...options, variant: "success", title, description }),
      error: (title, description, options) =>
        show({ ...options, variant: "error", title, description, persistent: options?.persistent ?? true }),
      warning: (title, description, options) => show({ ...options, variant: "warning", title, description }),
      info: (title, description, options) => show({ ...options, variant: "info", title, description }),
      loading: (title, description) => show({ variant: "loading", title, description, duration: 0 }),
    }),
    [toasts, show, dismiss, update],
  );

  // Global safety net for unhandled promise rejections (deduplicated by message).
  useEffect(() => {
    const onRejection = (event: PromiseRejectionEvent) => {
      const reason = event.reason;
      // ApiError rejections are normally handled by callers; only surface truly
      // unexpected failures here to avoid duplicate, noisy toasts.
      if (reason && typeof reason === "object" && "status" in reason) return;
      const message = reason instanceof Error ? reason.message : String(reason ?? "Unknown error");
      show({
        variant: "error",
        title: "Unexpected problem",
        description: message.length > 180 ? `${message.slice(0, 177)}…` : message,
        dedupeKey: `unhandled:${message}`,
      });
    };
    window.addEventListener("unhandledrejection", onRejection);
    return () => window.removeEventListener("unhandledrejection", onRejection);
  }, [show]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      <ToastViewport toasts={toasts} onDismiss={dismiss} />
    </ToastContext.Provider>
  );
}

export function useToast(): ToastContextValue {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error("useToast must be used within <ToastProvider>");
  return ctx;
}

const VARIANT_STYLES: Record<ToastVariant, { icon: typeof Info; ring: string; iconClass: string }> = {
  success: { icon: CheckCircle2, ring: "border-bull/30", iconClass: "text-bull" },
  error: { icon: XCircle, ring: "border-bear/40", iconClass: "text-bear" },
  warning: { icon: AlertTriangle, ring: "border-warn/40", iconClass: "text-warn" },
  info: { icon: Info, ring: "border-info/30", iconClass: "text-info" },
  loading: { icon: Loader2, ring: "border-accent/40", iconClass: "text-accent" },
};

function ToastViewport({ toasts, onDismiss }: { toasts: ToastRecord[]; onDismiss: (id: string) => void }) {
  return (
    <div
      aria-live="polite"
      aria-atomic="false"
      className="pointer-events-none fixed inset-x-3 top-3 z-[100] flex flex-col items-stretch gap-2 sm:inset-x-auto sm:right-4 sm:top-4 sm:w-[380px]"
    >
      {toasts.map((toast) => {
        const style = VARIANT_STYLES[toast.variant];
        const Icon = style.icon;
        return (
          <div
            key={toast.id}
            role={toast.variant === "error" ? "alert" : "status"}
            className={cn(
              "pointer-events-auto flex items-start gap-3 rounded-xl border bg-panel/95 p-3.5 shadow-panel backdrop-blur animate-fade-in",
              style.ring,
            )}
          >
            <Icon
              className={cn("mt-0.5 h-5 w-5 shrink-0", style.iconClass, toast.variant === "loading" && "animate-spin")}
              aria-hidden
            />
            <div className="min-w-0 flex-1">
              <p className="text-sm font-semibold leading-5 text-ink">{toast.title}</p>
              {toast.description && (
                <p className="mt-0.5 break-words text-xs leading-5 text-muted">{toast.description}</p>
              )}
              {toast.action && (
                <button
                  type="button"
                  onClick={() => {
                    toast.action?.onClick();
                    onDismiss(toast.id);
                  }}
                  className="mt-2 rounded-md border border-line bg-panel2 px-2.5 py-1 text-xs font-medium text-accent transition-colors hover:bg-line/50 focus-ring"
                >
                  {toast.action.label}
                </button>
              )}
            </div>
            <button
              type="button"
              onClick={() => onDismiss(toast.id)}
              aria-label="Dismiss notification"
              className="rounded-md p-1 text-muted transition-colors hover:bg-white/5 hover:text-ink focus-ring"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        );
      })}
    </div>
  );
}
