/** Dashboard time ranges aligned to whole hours so query keys stay stable between renders. */
export type RangePreset = "24h" | "7d" | "30d";
export const RANGE_PRESETS: { value: RangePreset; label: string; hours: number }[] = [
  { value: "24h", label: "Last 24 hours", hours: 24 },
  { value: "7d", label: "Last 7 days", hours: 168 },
  { value: "30d", label: "Last 30 days", hours: 720 },
];

export type Period = { start: string; end: string; hours: number; bucketHours: number };

const BUCKETS = [1, 2, 3, 4, 6, 8, 12, 24, 48, 72, 168, 744];

/** Smallest bucket that divides the period into 1–62 whole buckets (the backend trend limit). */
export function bucketHoursFor(hours: number) {
  return BUCKETS.find((bucket) => hours % bucket === 0 && hours / bucket <= 62) ?? hours;
}

export function periodFor(hours: number, now = Date.now()): Period {
  const end = new Date(Math.floor(now / 3_600_000) * 3_600_000);
  const start = new Date(end.getTime() - hours * 3_600_000);
  return { start: start.toISOString(), end: end.toISOString(), hours, bucketHours: bucketHoursFor(hours) };
}

export function presetHours(preset: RangePreset) {
  return RANGE_PRESETS.find((item) => item.value === preset)?.hours ?? 24;
}
