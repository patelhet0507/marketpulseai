import { AlertTriangle, RotateCw } from "lucide-react";
import { Button } from "@/components/ui/button";

export function ErrorState({
  message,
  onRetry,
  hint,
}: {
  message: string;
  onRetry?: () => void;
  hint?: string;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 rounded-xl border border-bear/20 bg-bear/5 px-6 py-10 text-center">
      <AlertTriangle className="h-5 w-5 text-bear" />
      <div>
        <p className="text-sm font-medium text-ink">Request failed</p>
        <p className="mx-auto mt-1 max-w-xl break-words text-xs leading-5 text-muted">{message}</p>
        {hint ? <p className="mt-2 text-[11px] text-muted/80">{hint}</p> : null}
      </div>
      {onRetry ? (
        <Button variant="secondary" size="sm" onClick={onRetry}>
          <RotateCw className="h-3.5 w-3.5" /> Retry
        </Button>
      ) : null}
    </div>
  );
}
