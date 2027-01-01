import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { AlertTriangle, Info, Loader2, ShieldAlert, X, XCircle } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";

export type ModalSize = "sm" | "md" | "lg" | "xl";

const SIZE_CLASSES: Record<ModalSize, string> = {
  sm: "max-w-md",
  md: "max-w-lg",
  lg: "max-w-2xl",
  xl: "max-w-4xl",
};

export interface ModalProps {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  size?: ModalSize;
  /** Block Esc/overlay/close-button while an important action is running. */
  busy?: boolean;
  closeOnOverlay?: boolean;
  hideClose?: boolean;
  icon?: ReactNode;
  labelledBy?: string;
}

const FOCUSABLE =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function Modal({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  size = "md",
  busy = false,
  closeOnOverlay = true,
  hideClose = false,
  icon,
}: ModalProps) {
  const panelRef = useRef<HTMLDivElement | null>(null);
  const previousFocus = useRef<HTMLElement | null>(null);
  const titleId = useId();
  const descId = useId();

  // Focus management + scroll lock + Escape.
  useEffect(() => {
    if (!open) return;
    previousFocus.current = document.activeElement as HTMLElement | null;
    const { overflow } = document.body.style;
    document.body.style.overflow = "hidden";

    const focusTimer = window.setTimeout(() => {
      const panel = panelRef.current;
      if (!panel) return;
      const target = panel.querySelector<HTMLElement>("[data-autofocus]") ?? panel.querySelector<HTMLElement>(FOCUSABLE);
      target?.focus();
    }, 20);

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) {
        event.stopPropagation();
        onClose();
        return;
      }
      if (event.key !== "Tab") return;
      const panel = panelRef.current;
      if (!panel) return;
      const nodes = Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
        (el) => el.offsetParent !== null || el === document.activeElement,
      );
      if (nodes.length === 0) {
        event.preventDefault();
        return;
      }
      const first = nodes[0];
      const last = nodes[nodes.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => {
      window.clearTimeout(focusTimer);
      document.removeEventListener("keydown", onKeyDown, true);
      document.body.style.overflow = overflow;
      previousFocus.current?.focus?.();
    };
  }, [open, busy, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-[90] flex items-end justify-center p-0 sm:items-center sm:p-6"
      role="presentation"
    >
      <div
        className="absolute inset-0 bg-black/70 backdrop-blur-[2px] animate-fade-in"
        onClick={() => {
          if (!busy && closeOnOverlay) onClose();
        }}
        aria-hidden
      />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descId : undefined}
        className={cn(
          "relative flex max-h-[92vh] w-full flex-col overflow-hidden rounded-t-2xl border border-line bg-panel shadow-panel animate-fade-in sm:rounded-2xl",
          SIZE_CLASSES[size],
        )}
      >
        <div className="flex items-start gap-3 border-b border-line/70 px-5 py-4 sm:px-6">
          {icon && <div className="mt-0.5 shrink-0">{icon}</div>}
          <div className="min-w-0 flex-1">
            <h2 id={titleId} className="text-base font-semibold leading-6 text-ink sm:text-lg">
              {title}
            </h2>
            {description && (
              <p id={descId} className="mt-1 text-sm leading-5 text-muted">
                {description}
              </p>
            )}
          </div>
          {!hideClose && (
            <button
              type="button"
              onClick={onClose}
              disabled={busy}
              aria-label="Close dialog"
              className="rounded-lg p-1.5 text-muted transition-colors hover:bg-white/5 hover:text-ink focus-ring disabled:opacity-40"
            >
              <X className="h-5 w-5" />
            </button>
          )}
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4 sm:px-6 sm:py-5">{children}</div>
        {footer && (
          <div className="flex flex-col-reverse gap-2 border-t border-line/70 bg-panel2/40 px-5 py-3.5 sm:flex-row sm:items-center sm:justify-end sm:gap-3 sm:px-6">
            {footer}
          </div>
        )}
      </div>
    </div>
  );
}

// ---------------- Confirmation / alert dialogs ----------------

export type ConfirmTone = "danger" | "primary" | "warning" | "info";

export interface ConfirmOptions {
  title: string;
  description?: ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: ConfirmTone;
  /** Hide the cancel button (single-button alert). */
  alert?: boolean;
  /** Optional async action; the dialog shows a spinner and blocks dismissal. */
  onConfirm?: () => Promise<void> | void;
}

interface ConfirmState extends ConfirmOptions {
  open: boolean;
  resolve?: (value: boolean) => void;
}

interface ConfirmContextValue {
  confirm: (options: ConfirmOptions) => Promise<boolean>;
  alert: (options: Omit<ConfirmOptions, "alert" | "tone"> & { tone?: ConfirmTone }) => Promise<void>;
}

const ConfirmContext = createContext<ConfirmContextValue | null>(null);

const TONE_ICON: Record<ConfirmTone, typeof AlertTriangle> = {
  danger: ShieldAlert,
  warning: AlertTriangle,
  primary: Info,
  info: Info,
};

const TONE_ICON_CLASS: Record<ConfirmTone, string> = {
  danger: "text-bear bg-bear/10 border-bear/30",
  warning: "text-warn bg-warn/10 border-warn/30",
  primary: "text-accent bg-accent/10 border-accent/30",
  info: "text-info bg-info/10 border-info/30",
};

export function ConfirmProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<ConfirmState>({ open: false, title: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const lastOptions = useRef<ConfirmOptions | null>(null);

  const close = useCallback((result: boolean) => {
    setState((prev) => {
      prev.resolve?.(result);
      return { open: false, title: "" };
    });
    setBusy(false);
    setError(null);
  }, []);

  const confirm = useCallback((options: ConfirmOptions) => {
    lastOptions.current = options;
    setError(null);
    setBusy(false);
    return new Promise<boolean>((resolve) => {
      setState({ ...options, open: true, resolve });
    });
  }, []);

  const alert = useCallback(
    async (options: Omit<ConfirmOptions, "alert" | "tone"> & { tone?: ConfirmTone }) => {
      await confirm({ ...options, alert: true, tone: options.tone ?? "info" });
    },
    [confirm],
  );

  const handleConfirm = useCallback(async () => {
    const options = lastOptions.current;
    if (!options?.onConfirm) {
      close(true);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await options.onConfirm();
      close(true);
    } catch (err) {
      setBusy(false);
      setError(err instanceof Error ? err.message : "The action could not be completed. Please try again.");
    }
  }, [close]);

  const tone = state.tone ?? (state.alert ? "info" : "primary");
  const Icon = TONE_ICON[tone];

  const value = useMemo(() => ({ confirm, alert }), [confirm, alert]);

  return (
    <ConfirmContext.Provider value={value}>
      {children}
      <Modal
        open={state.open}
        onClose={() => !busy && close(false)}
        busy={busy}
        size="sm"
        hideClose={busy}
        title={state.title}
        icon={
          <span className={cn("flex h-10 w-10 items-center justify-center rounded-full border", TONE_ICON_CLASS[tone])}>
            <Icon className="h-5 w-5" aria-hidden />
          </span>
        }
        description={state.description}
        footer={
          <>
            {!state.alert && (
              <Button variant="secondary" onClick={() => close(false)} disabled={busy} data-autofocus>
                {state.cancelLabel ?? "Cancel"}
              </Button>
            )}
            <Button
              variant={tone === "danger" ? "danger" : tone === "warning" ? "default" : "default"}
              onClick={handleConfirm}
              disabled={busy}
              className={cn(tone === "warning" && "bg-warn text-black hover:bg-warn/90")}
            >
              {busy && <Loader2 className="h-4 w-4 animate-spin" />}
              {state.confirmLabel ?? (state.alert ? "Got it" : "Confirm")}
            </Button>
          </>
        }
      >
        {error && (
          <div
            role="alert"
            className="mt-1 flex items-start gap-2 rounded-lg border border-bear/30 bg-bear/10 px-3 py-2.5 text-xs leading-5 text-bear"
          >
            <XCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}
      </Modal>
    </ConfirmContext.Provider>
  );
}

export function useConfirm(): ConfirmContextValue {
  const ctx = useContext(ConfirmContext);
  if (!ctx) throw new Error("useConfirm must be used within <ConfirmProvider>");
  return ctx;
}
