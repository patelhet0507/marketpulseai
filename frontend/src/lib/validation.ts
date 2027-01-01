// Small, dependency-free validation helpers shared by forms.
// Each returns an error message string, or null when valid.

export function required(value: string | null | undefined, label = "This field"): string | null {
  return value && value.trim().length > 0 ? null : `${label} is required.`;
}

export function minLength(value: string, min: number, label = "This field"): string | null {
  return value.trim().length >= min ? null : `${label} must be at least ${min} characters.`;
}

export function maxLength(value: string, max: number, label = "This field"): string | null {
  return value.trim().length <= max ? null : `${label} must be at most ${max} characters.`;
}

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

export function email(value: string, label = "Email"): string | null {
  if (!value.trim()) return `${label} is required.`;
  return EMAIL_RE.test(value.trim()) ? null : `Enter a valid ${label.toLowerCase()} address.`;
}

export function url(value: string, label = "URL", { requireHttps = false }: { requireHttps?: boolean } = {}): string | null {
  const trimmed = value.trim();
  if (!trimmed) return `${label} is required.`;
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return `Enter a valid ${label} (e.g. https://example.com).`;
  }
  if (!/^https?:$/.test(parsed.protocol)) return `${label} must start with http:// or https://.`;
  if (requireHttps && parsed.protocol !== "https:") return `${label} must use https://.`;
  return null;
}

export function numericRange(
  raw: string | number | null | undefined,
  { min, max, integer = false, label = "Value" }: { min?: number; max?: number; integer?: boolean; label?: string } = {},
): string | null {
  if (raw === "" || raw === null || raw === undefined) return `${label} is required.`;
  const value = typeof raw === "number" ? raw : Number(raw);
  if (!Number.isFinite(value)) return `${label} must be a number.`;
  if (integer && !Number.isInteger(value)) return `${label} must be a whole number.`;
  if (min !== undefined && value < min) return `${label} must be at least ${min}.`;
  if (max !== undefined && value > max) return `${label} must be at most ${max}.`;
  return null;
}

/** Validate a whole form object against a map of field validators. */
export function validateForm<T extends Record<string, unknown>>(
  values: T,
  rules: { [K in keyof T]?: (value: T[K], values: T) => string | null },
): Partial<Record<keyof T, string>> {
  const errors: Partial<Record<keyof T, string>> = {};
  for (const key of Object.keys(rules) as (keyof T)[]) {
    const result = rules[key]?.(values[key], values);
    if (result) errors[key] = result;
  }
  return errors;
}

export function hasErrors(errors: Record<string, string | null | undefined>): boolean {
  return Object.values(errors).some(Boolean);
}
