import { describe, expect, it } from "vitest";
import { email, hasErrors, maxLength, minLength, numericRange, required, url, validateForm } from "@/lib/validation";

describe("validation helpers", () => {
  it("required / length", () => {
    expect(required("  ", "Name")).toMatch(/required/);
    expect(required("x", "Name")).toBeNull();
    expect(minLength("ab", 3, "Code")).toMatch(/at least 3/);
    expect(maxLength("abcd", 3, "Code")).toMatch(/at most 3/);
  });

  it("email", () => {
    expect(email("bad")).toMatch(/valid email/);
    expect(email("a@b")).toMatch(/valid email/);
    expect(email("ops@marketpulse.ai")).toBeNull();
  });

  it("url and https requirement", () => {
    expect(url("not a url")).toMatch(/valid URL/);
    expect(url("ftp://x.com")).toMatch(/http/);
    expect(url("http://x.com")).toBeNull();
    expect(url("http://x.com", "URL", { requireHttps: true })).toMatch(/https/);
    expect(url("https://x.com")).toBeNull();
  });

  it("numeric range, integer and NaN handling", () => {
    expect(numericRange("", { label: "RSI" })).toMatch(/required/);
    expect(numericRange("abc", {})).toMatch(/number/);
    expect(numericRange(150, { min: 0, max: 100 })).toMatch(/at most 100/);
    expect(numericRange(-1, { min: 0 })).toMatch(/at least 0/);
    expect(numericRange(1.5, { integer: true })).toMatch(/whole number/);
    expect(numericRange(50, { min: 0, max: 100 })).toBeNull();
  });

  it("validateForm aggregates field errors and hasErrors", () => {
    const errors = validateForm(
      { email: "bad", age: "200" },
      {
        email: (v) => email(v),
        age: (v) => numericRange(v, { min: 0, max: 120, label: "Age" }),
      },
    );
    expect(errors.email).toBeTruthy();
    expect(errors.age).toBeTruthy();
    expect(hasErrors(errors)).toBe(true);
    expect(hasErrors({ email: null })).toBe(false);
  });
});
