import type { ReportDefinition } from "@/lib/api/schemas";
import { humanize } from "@/lib/format";

type Parameter = ReportDefinition["parameters"][number];

/** Onboarding stores the key as the label when none is declared; show it readably. */
export function parameterLabel(parameter: Parameter) {
  return parameter.label && parameter.label !== parameter.key ? parameter.label : humanize(parameter.key);
}

/** Parameters the top-bar period supplies for definitions that declare `start` and `end`. */
export const PERIOD_KEYS = new Set(["start", "end"]);
export const ACTIVE_RUN_STATES = new Set(["PENDING", "QUEUED", "RUNNING"]);

/** Parameters the user fills in (the period ones come from the workspace period). */
export function editableParameters(definition: ReportDefinition) {
  return definition.parameters.filter((parameter) => !(definition.requires_period && PERIOD_KEYS.has(parameter.key)));
}

/** True when the definition takes a device and a measurement, which a measurement picker fills. */
export function takesMeasurement(definition: ReportDefinition) {
  const keys = new Set(definition.parameters.map((parameter) => parameter.key));
  return keys.has("device") && keys.has("metric");
}

/**
 * Validate the entered values against the definition and build the request parameters.
 * Returns the problems instead of sending incomplete requests; the service re-validates.
 */
export function buildReportParameters(
  definition: ReportDefinition, values: Record<string, string>, period: { start: string; end: string },
): { parameters: Record<string, string>; problems: Record<string, string> } {
  const parameters: Record<string, string> = {};
  const problems: Record<string, string> = {};
  for (const parameter of editableParameters(definition)) {
    const value = (values[parameter.key] ?? "").trim();
    if (!value) {
      if (parameter.required && parameter.default === undefined) problems[parameter.key] = `${parameterLabel(parameter)} is required.`;
      continue;
    }
    if (value.length > 200) { problems[parameter.key] = "Use at most 200 characters."; continue; }
    parameters[parameter.key] = value;
  }
  if (definition.requires_period) Object.assign(parameters, { start: period.start, end: period.end });
  return { parameters, problems };
}
