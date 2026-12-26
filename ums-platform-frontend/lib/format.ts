/**
 * Consistent number, unit, duration and date formatting. Backend decimals arrive
 * as strings; null always means "not available" and is never rendered as zero.
 */
export type Decimal = string | number | null | undefined;

export function toNumber(value: Decimal): number | null {
  if (value === null || value === undefined || value === "") return null;
  const parsed = typeof value === "number" ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

const formatters = new Map<string, Intl.NumberFormat>();
function numberFormat(decimals: number | undefined, compact = false) {
  const key = `${decimals ?? "auto"}:${compact}`;
  let format = formatters.get(key);
  if (!format) {
    format = new Intl.NumberFormat("en-US", compact
      ? { notation: "compact", maximumFractionDigits: 1 }
      : decimals === undefined
        ? { maximumFractionDigits: 3 }
        : { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
    formatters.set(key, format);
  }
  return format;
}

export function formatNumber(value: Decimal, decimals?: number, compact = false): string | null {
  const number = toNumber(value);
  return number === null ? null : numberFormat(decimals, compact).format(number);
}

export function formatDuration(seconds: Decimal): string | null {
  const total = toNumber(seconds);
  if (total === null) return null;
  const s = Math.round(total);
  const d = Math.floor(s / 86_400);
  const h = Math.floor((s % 86_400) / 3_600);
  const m = Math.floor((s % 3_600) / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  if (m) return `${m}m ${s % 60}s`;
  return `${s}s`;
}

export type DisplayFormat = "number" | "percent" | "duration" | "state";

/** Format a value with its backend-provided unit. Returns null for missing values. */
export function formatValue(value: Decimal | boolean, unit?: string | null,
  options: { decimals?: number; format?: DisplayFormat } = {}) {
  if (typeof value === "boolean") return value ? "On" : "Off";
  if (options.format === "state") return value === null || value === undefined ? null : String(value);
  if (options.format === "duration" || unit === "s") {
    const text = formatDuration(value);
    if (text !== null || options.format === "duration") return text;
  }
  const text = formatNumber(value, options.decimals);
  if (text === null) {
    return typeof value === "string" && value !== "" ? value : null;
  }
  if (options.format === "percent" || unit === "%") return `${text}%`;
  return unit ? `${text} ${unit}` : text;
}

const dateTime = new Intl.DateTimeFormat("en-GB", {
  day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
});
const timeOnly = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" });

export function formatDateTime(value: string | number | Date | null | undefined) {
  if (value === null || value === undefined) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : dateTime.format(date);
}

export function formatTime(value: number | Date) {
  return timeOnly.format(value);
}

export function formatAge(seconds: number | null | undefined) {
  if (seconds === null || seconds === undefined) return "unknown age";
  return `${formatDuration(seconds)} ago`;
}

export function humanize(code: string) {
  const text = code.replace(/[_.-]+/g, " ").trim().toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
}
