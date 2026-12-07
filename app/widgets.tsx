import { z } from "zod";

// Response shapes of the frozen v1 widget data endpoints. Values are decimals as
// strings or null; null always means "not available", never zero.
const decimal = z.string().nullable();
export const telemetryData = z.object({
  results: z.array(z.object({
    observed_at: z.string(), value: z.union([z.number(), z.string()]), unit: z.string().nullable(), quality: z.string(),
  })),
  truncated: z.boolean(),
});
export const quantityData = z.object({ quantity: decimal, unit: z.string(), completeness: z.string() });
export const valueData = z.object({ value: decimal, unit: z.string().nullable().optional(), completeness: z.string() });

type Renderer = { schema: z.ZodType; render: (data: never) => React.ReactNode };

function Completeness({ status }: { status: string }) {
  return status === "COMPLETE" ? null : <small className="quality">Data completeness: {status.toLowerCase()}</small>;
}

function Missing() {
  return <p className="missing">No data available</p>;
}

const telemetry: Renderer = {
  schema: telemetryData,
  render: (data: z.infer<typeof telemetryData>) => data.results.length ? <>
    <ul>{data.results.map((reading, index) => <li key={index}>{String(reading.value)} {reading.unit ?? ""}
      {reading.quality !== "GOOD" && <small className="quality"> · {reading.quality}</small>} · <time>{reading.observed_at}</time></li>)}</ul>
    {data.truncated && <p>Additional readings are available.</p>}</> : <Missing />,
};
const quantity: Renderer = {
  schema: quantityData,
  render: (data: z.infer<typeof quantityData>) => <>
    {data.quantity === null ? <Missing /> : <p className="value">{data.quantity} <em>{data.unit}</em></p>}
    <Completeness status={data.completeness} /></>,
};
const value: Renderer = {
  schema: valueData,
  render: (data: z.infer<typeof valueData>) => <>
    {data.value === null ? <Missing /> : <p className="value">{data.value} <em>{data.unit ?? ""}</em></p>}
    <Completeness status={data.completeness} /></>,
};

/** Widget kinds this frontend can render, by backend kind code. */
export const renderers: Record<string, Renderer> = {
  latest: telemetry, history: telemetry,
  consumption: quantity, production: quantity,
  runtime: value, availability: value, energy_efficiency: value, intensity: value,
  energy_intensity: value, specific_fuel_consumption: value, readiness: value, indicator: value,
};

/** Render a widget's payload; unknown kinds and unexpected shapes fail safely. */
export function renderWidget(kind: string, payload: unknown): React.ReactNode {
  const renderer = Object.hasOwn(renderers, kind) ? renderers[kind] : undefined;
  if (!renderer) return <p className="unsupported">This widget type is not supported by this version of the application.</p>;
  const parsed = renderer.schema.safeParse(payload);
  if (!parsed.success) return <p className="unsupported">This widget returned data in an unexpected format.</p>;
  return renderer.render(parsed.data as never);
}
