import { describe, expect, it } from "vitest";
import { navigation, workspace } from "./contracts";

describe("workspace API contracts", () => {
  it("rejects non-UUID context", () => {
    expect(workspace.safeParse({ tenant: "other", organization: "other" }).success).toBe(false);
  });
  it("accepts nullable and nested navigation entries", () => {
    expect(navigation.safeParse({ items: [
      { code: "operations", label: "Operations", route: null, children: [
        { code: "alerts", label: "Alerts", route: "alerts", children: [] },
      ] },
    ] }).success).toBe(true);
  });
});
