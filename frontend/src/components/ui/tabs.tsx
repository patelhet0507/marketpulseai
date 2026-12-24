import { cn } from "@/lib/utils";

export interface TabOption {
  value: string;
  label: string;
  count?: number;
}

export function SegmentedTabs({
  options,
  value,
  onChange,
  className,
}: {
  options: TabOption[];
  value: string;
  onChange: (value: string) => void;
  className?: string;
}) {
  return (
    <div className={cn("inline-flex flex-wrap gap-1 rounded-lg border border-line bg-panel2 p-1", className)}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          onClick={() => onChange(option.value)}
          className={cn(
            "focus-ring rounded-md px-2.5 py-1 text-xs font-medium transition-colors",
            value === option.value ? "bg-accent/15 text-accent" : "text-muted hover:text-ink",
          )}
        >
          {option.label}
          {option.count !== undefined ? <span className="ml-1.5 text-[10px] opacity-70">{option.count}</span> : null}
        </button>
      ))}
    </div>
  );
}
