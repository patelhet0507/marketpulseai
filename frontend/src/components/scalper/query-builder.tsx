import { Plus, Trash2, Braces } from "lucide-react";
import { cn } from "@/lib/utils";
import type { QueryCondition, QueryNode, ScalperConfig } from "@/lib/market-tools";

const NUMERIC_OPS = [
  { value: "gt", label: ">" },
  { value: "gte", label: "≥" },
  { value: "lt", label: "<" },
  { value: "lte", label: "≤" },
  { value: "eq", label: "=" },
  { value: "between", label: "between" },
  { value: "pct_change", label: "% change over" },
];

const OP_LABEL: Record<string, string> = {
  gt: "greater than",
  gte: "at least",
  lt: "less than",
  lte: "at most",
  eq: "equals",
  between: "between",
  pct_change: "% change over",
};

/** Remove empty conditions/groups so the payload always satisfies the backend. */
export function cleanQuery(node: QueryNode | null | undefined): QueryNode | null {
  if (!node) return null;
  const conditions = (node.conditions ?? []).filter(
    (c) => c.field && c.op && c.value !== "" && c.value !== null && c.value !== undefined,
  );
  const groups = (node.groups ?? [])
    .map((g) => cleanQuery(g))
    .filter((g): g is QueryNode => g !== null);
  if (conditions.length === 0 && groups.length === 0) return null;
  return { op: node.op ?? "AND", conditions, groups };
}

export function countQueryConditions(node: QueryNode): number {
  return (
    (node.conditions?.length ?? 0) +
    (node.groups ?? []).reduce((sum, g) => sum + countQueryConditions(g), 0)
  );
}

function newCondition(fields: string[]): QueryCondition {
  return { field: fields[0] ?? "rsi", op: "gt", value: 50 };
}

export function QueryBuilder({
  value,
  onChange,
  config,
}: {
  value: QueryNode;
  onChange: (node: QueryNode) => void;
  config: ScalperConfig;
}) {
  const flagSet = new Set(config.flag_fields ?? []);
  const fundamentalSet = new Set(config.fundamental_fields ?? []);
  const technicalSet = new Set(config.technical_fields ?? []);
  const labels = config.fields ?? {};

  const fieldOptions = [
    {
      group: "Fundamentals (operator dataset)",
      fields: (config.fundamental_fields ?? []).filter((f) => labels[f]),
    },
    {
      group: "Technical & price",
      fields: (config.technical_fields ?? []).filter((f) => labels[f]),
    },
    {
      group: "Signals & flags",
      fields: (config.flag_fields ?? []).filter((f) => labels[f]),
    },
  ];

  const patch = (next: QueryNode) => onChange(next);

  const updateCondition = (index: number, cond: QueryCondition) => {
    const conditions = [...(value.conditions ?? [])];
    conditions[index] = cond;
    patch({ ...value, conditions });
  };
  const removeCondition = (index: number) => {
    patch({ ...value, conditions: (value.conditions ?? []).filter((_, i) => i !== index) });
  };
  const addCondition = () => {
    const firstNumeric = (config.technical_fields ?? [])[0] ?? "rsi";
    patch({ ...value, conditions: [...(value.conditions ?? []), newCondition([firstNumeric])] });
  };
  const updateGroup = (index: number, group: QueryNode) => {
    const groups = [...(value.groups ?? [])];
    groups[index] = group;
    patch({ ...value, groups });
  };
  const removeGroup = (index: number) => {
    patch({ ...value, groups: (value.groups ?? []).filter((_, i) => i !== index) });
  };
  const addGroup = () => {
    const firstNumeric = (config.technical_fields ?? [])[0] ?? "rsi";
    patch({
      ...value,
      groups: [
        ...(value.groups ?? []),
        { op: "OR", conditions: [newCondition([firstNumeric])], groups: [] },
      ],
    });
  };

  return (
    <GroupEditor
      node={value}
      depth={0}
      fieldOptions={fieldOptions}
      labels={config.fields}
      flagSet={flagSet}
      fundamentalSet={fundamentalSet}
      technicalSet={technicalSet}
      onToggleOp={() => patch({ ...value, op: value.op === "AND" ? "OR" : "AND" })}
      onAddCondition={addCondition}
      onAddGroup={addGroup}
      onUpdateCondition={updateCondition}
      onRemoveCondition={removeCondition}
      onUpdateGroup={updateGroup}
      onRemoveGroup={removeGroup}
    />
  );
}

interface GroupEditorProps {
  node: QueryNode;
  depth: number;
  fieldOptions: { group: string; fields: string[] }[];
  labels: Record<string, string>;
  flagSet: Set<string>;
  fundamentalSet: Set<string>;
  technicalSet: Set<string>;
  onToggleOp: () => void;
  onAddCondition: () => void;
  onAddGroup: () => void;
  onUpdateCondition: (index: number, cond: QueryCondition) => void;
  onRemoveCondition: (index: number) => void;
  onUpdateGroup: (index: number, group: QueryNode) => void;
  onRemoveGroup: (index: number) => void;
}

function GroupEditor(props: GroupEditorProps) {
  const { node, depth } = props;
  const isRoot = depth === 0;
  return (
    <div
      className={cn(
        "space-y-2.5 rounded-xl border p-3",
        isRoot ? "border-line bg-bg/30" : "border-accent/25 bg-accent/[0.04]",
      )}
    >
      <div className="flex flex-wrap items-center gap-2">
        <div className="inline-flex overflow-hidden rounded-md border border-line text-[11px] font-bold">
          {(["AND", "OR"] as const).map((op) => (
            <button
              key={op}
              type="button"
              onClick={() => {
                if (node.op !== op) props.onToggleOp();
              }}
              className={cn(
                "px-2.5 py-1 transition-colors focus-ring",
                (node.op ?? "AND") === op ? "bg-accent text-white" : "bg-panel2 text-muted hover:text-ink",
              )}
            >
              {op}
            </button>
          ))}
        </div>
        <span className="text-[10px] text-muted">
          {(node.op ?? "AND") === "AND" ? "All conditions must match" : "Any condition can match"}
        </span>
        {!isRoot && (
          <button
            type="button"
            onClick={() => props.onRemoveGroup(depth)}
            className="ml-auto inline-flex items-center gap-1 rounded-md px-2 py-1 text-[10px] font-semibold text-bear hover:bg-bear/10 focus-ring"
          >
            <Trash2 className="h-3 w-3" /> Remove group
          </button>
        )}
      </div>

      {(node.conditions ?? []).map((cond, index) => (
        <ConditionRow
          key={index}
          cond={cond}
          fieldOptions={props.fieldOptions}
          labels={props.labels}
          isFlag={props.flagSet.has(cond.field)}
          isFundamental={props.fundamentalSet.has(cond.field)}
          onChange={(next) => props.onUpdateCondition(index, next)}
          onRemove={() => props.onRemoveCondition(index)}
        />
      ))}

      {(node.groups ?? []).map((group, index) => (
        <GroupEditor
          key={index}
          node={group}
          depth={depth + 1}
          fieldOptions={props.fieldOptions}
          labels={props.labels}
          flagSet={props.flagSet}
          fundamentalSet={props.fundamentalSet}
          technicalSet={props.technicalSet}
          onToggleOp={() =>
            props.onUpdateGroup(index, { ...group, op: group.op === "AND" ? "OR" : "AND" })
          }
          onAddCondition={() => {
            const first = props.technicalSet.values().next().value ?? "rsi";
            props.onUpdateGroup(index, {
              ...group,
              conditions: [...(group.conditions ?? []), newCondition([first])],
            });
          }}
          onAddGroup={() => {
            const first = props.technicalSet.values().next().value ?? "rsi";
            props.onUpdateGroup(index, {
              ...group,
              groups: [
                ...(group.groups ?? []),
                { op: "OR", conditions: [newCondition([first])], groups: [] },
              ],
            });
          }}
          onUpdateCondition={(ci, cond) => {
            const conditions = [...(group.conditions ?? [])];
            conditions[ci] = cond;
            props.onUpdateGroup(index, { ...group, conditions });
          }}
          onRemoveCondition={(ci) => {
            props.onUpdateGroup(index, {
              ...group,
              conditions: (group.conditions ?? []).filter((_, i) => i !== ci),
            });
          }}
          onUpdateGroup={(gi, sub) => {
            const groups = [...(group.groups ?? [])];
            groups[gi] = sub;
            props.onUpdateGroup(index, { ...group, groups });
          }}
          onRemoveGroup={(gi) => {
            props.onUpdateGroup(index, {
              ...group,
              groups: (group.groups ?? []).filter((_, i) => i !== gi),
            });
          }}
        />
      ))}

      <div className="flex flex-wrap gap-2 pt-0.5">
        <button
          type="button"
          onClick={props.onAddCondition}
          className="inline-flex items-center gap-1 rounded-md border border-dashed border-line px-2.5 py-1.5 text-[11px] font-semibold text-muted transition-colors hover:border-accent/50 hover:text-accent focus-ring"
        >
          <Plus className="h-3.5 w-3.5" /> Condition
        </button>
        {depth < 2 && (
          <button
            type="button"
            onClick={props.onAddGroup}
            className="inline-flex items-center gap-1 rounded-md border border-dashed border-line px-2.5 py-1.5 text-[11px] font-semibold text-muted transition-colors hover:border-accent/50 hover:text-accent focus-ring"
          >
            <Braces className="h-3.5 w-3.5" /> Nested {node.op === "AND" ? "OR" : "AND"} group
          </button>
        )}
      </div>
    </div>
  );
}

function ConditionRow({
  cond,
  fieldOptions,
  labels,
  isFlag,
  isFundamental,
  onChange,
  onRemove,
}: {
  cond: QueryCondition;
  fieldOptions: GroupEditorProps["fieldOptions"];
  labels: Record<string, string>;
  isFlag: boolean;
  isFundamental: boolean;
  onChange: (cond: QueryCondition) => void;
  onRemove: () => void;
}) {
  const isBetween = cond.op === "between";
  const isPct = cond.op === "pct_change";
  const value = cond.value;
  const numericValue = typeof value === "number" ? value : 0;
  const betweenValue = Array.isArray(value) ? value : [0, 0];

  return (
    <div className="grid grid-cols-1 gap-1.5 rounded-lg border border-line/60 bg-panel2/50 p-2 sm:grid-cols-[minmax(0,1.6fr)_110px_minmax(0,1fr)_auto] sm:items-center">
      <select
        value={cond.field}
        onChange={(e) => {
          const nextField = e.target.value;
          const flag = fieldOptions.some((g) => g.group === "Signals & flags" && g.fields.includes(nextField));
          onChange({
            ...cond,
            field: nextField,
            op: flag ? "eq" : cond.op === "between" || cond.op === "pct_change" ? cond.op : "gte",
            value: flag ? 1 : cond.value,
          });
        }}
        aria-label="Field"
        className="h-8 min-w-0 rounded-md border border-line bg-bg/60 px-2 text-[11px] text-ink focus-ring"
      >
        {fieldOptions.map((group) => (
          <optgroup key={group.group} label={group.group}>
            {group.fields.map((f) => (
              <option key={f} value={f}>
                {group.group.startsWith("Fund") ? "📊 " : group.group.startsWith("Signal") ? "⚡ " : "📈 "}
                {labels[f] ?? f}
              </option>
            ))}
          </optgroup>
        ))}
      </select>

      {isFlag ? (
        <select
          value={String(numericValue)}
          onChange={(e) => onChange({ ...cond, op: "eq", value: Number(e.target.value) })}
          aria-label="Flag value"
          className="h-8 rounded-md border border-line bg-bg/60 px-2 text-[11px] text-ink focus-ring"
        >
          <option value="1">Is true</option>
          <option value="0">Is false</option>
        </select>
      ) : (
        <select
          value={cond.op}
          onChange={(e) => {
            const op = e.target.value;
            let nextValue: QueryCondition["value"] = cond.value;
            if (op === "between" && !Array.isArray(cond.value)) nextValue = [numericValue, numericValue + 10];
            if (op !== "between" && Array.isArray(cond.value)) nextValue = cond.value[0];
            onChange({ ...cond, op, value: nextValue, lookback: op === "pct_change" ? cond.lookback ?? 5 : null });
          }}
          aria-label="Operator"
          className="h-8 rounded-md border border-line bg-bg/60 px-2 text-[11px] text-ink focus-ring"
        >
          {NUMERIC_OPS.map((op) => (
            <option key={op.value} value={op.value}>{op.label}</option>
          ))}
        </select>
      )}

      <div className="flex items-center gap-1.5">
        {isFlag ? null : isBetween ? (
          <div className="flex min-w-0 flex-1 items-center gap-1">
            <input
              type="number"
              value={betweenValue[0]}
              onChange={(e) => onChange({ ...cond, value: [Number(e.target.value), betweenValue[1]] })}
              className="h-8 w-full min-w-0 rounded-md border border-line bg-bg/60 px-2 text-[11px] text-ink focus-ring"
              aria-label="Minimum"
            />
            <span className="text-muted">–</span>
            <input
              type="number"
              value={betweenValue[1]}
              onChange={(e) => onChange({ ...cond, value: [betweenValue[0], Number(e.target.value)] })}
              className="h-8 w-full min-w-0 rounded-md border border-line bg-bg/60 px-2 text-[11px] text-ink focus-ring"
              aria-label="Maximum"
            />
          </div>
        ) : (
          <input
            type="number"
            step="any"
            value={numericValue}
            onChange={(e) => onChange({ ...cond, value: Number(e.target.value) })}
            className="h-8 w-full min-w-0 rounded-md border border-line bg-bg/60 px-2 text-[11px] text-ink focus-ring"
            aria-label="Value"
          />
        )}
        {isPct && (
          <label className="flex shrink-0 items-center gap-1 text-[10px] text-muted" title="Lookback in bars">
            over
            <input
              type="number"
              min={2}
              max={200}
              value={cond.lookback ?? 5}
              onChange={(e) => onChange({ ...cond, lookback: Number(e.target.value) })}
              className="h-8 w-14 rounded-md border border-line bg-bg/60 px-1.5 text-[11px] text-ink focus-ring"
              aria-label="Lookback bars"
            />
            bars
          </label>
        )}
      </div>

      <button
        type="button"
        onClick={onRemove}
        aria-label="Remove condition"
        className="hidden h-8 w-8 items-center justify-center rounded-md text-muted transition-colors hover:bg-bear/10 hover:text-bear focus-ring sm:inline-flex"
      >
        <Trash2 className="h-3.5 w-3.5" />
      </button>
      <button
        type="button"
        onClick={onRemove}
        aria-label="Remove condition"
        className="inline-flex h-8 items-center justify-center rounded-md text-bear/80 sm:hidden"
      >
        <Trash2 className="h-3.5 w-3.5" />
      </button>
      {isFundamental && (
        <span className="sr-only">Fundamental metrics come from the attributed operator dataset, not Angel One.</span>
      )}
    </div>
  );
}

export { OP_LABEL };
