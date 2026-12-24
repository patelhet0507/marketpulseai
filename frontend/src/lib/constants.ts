export const HORIZON_OPTIONS = [
  { value: "1", label: "1 trading day" },
  { value: "3", label: "3 trading days" },
  { value: "5", label: "5 trading days" },
];

export const DIRECTION_OPTIONS = ["bullish", "bearish", "neutral", "uncertain"];

export const IMPACT_OPTIONS = ["low", "medium", "high", "critical"];

export const PRIORITY_OPTIONS = ["LOW", "MEDIUM", "HIGH", "CRITICAL"];

export const RELIABILITY_LABELS: Record<string, string> = {
  A: "A · official exchange/regulator/company",
  B: "B · established financial news",
  C: "C · verified social accounts",
  D: "D · unverified public discussion",
};

export const CONNECTOR_STATUS_ORDER = ["healthy", "degraded", "failing", "unconfigured", "disabled"];

export const PREDICTION_STATUSES = [
  "PREDICTED",
  "WAITING_FOR_OUTCOME",
  "OUTCOME_AVAILABLE",
  "EVALUATED",
];
