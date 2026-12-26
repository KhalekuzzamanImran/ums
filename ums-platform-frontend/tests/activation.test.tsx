// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it } from "vitest";
import { ActivationForm } from "@/components/auth/activation-form";
import { mockApi, route } from "@/test/harness";

const token = "a".repeat(43);
const accepted = { email: "invitee@example.test", organization: "Example Works" };

afterEach(() => {
  cleanup();
  window.history.replaceState(null, "", "/");
});

it("takes the token from the fragment and sends the password only after confirmation", async () => {
  window.history.replaceState(null, "", `/activate#token=${token}`);
  const api = mockApi(
    route("POST", "auth/invitations/preview/", () => ({
      body: { ...accepted, account: "new", expires_at: "2026-12-20T10:00:00Z" },
    })),
    route("POST", "auth/invitations/accept/", () => ({ body: accepted })),
  );
  const user = userEvent.setup();
  render(<ActivationForm />);
  await screen.findByText("Join Example Works as invitee@example.test.");
  expect(window.location.hash).toBe("");
  expect(api.calls[0].body).toEqual({ token });
  const password = "Synthetic user password 4";
  await user.type(screen.getByLabelText("New password"), password);
  await user.type(screen.getByLabelText("Confirm password"), "Synthetic mismatched input");
  await user.click(screen.getByRole("button", { name: "Accept invitation" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("The passwords must match.");
  expect(api.calls).toHaveLength(1);
  await user.clear(screen.getByLabelText("Confirm password"));
  await user.type(screen.getByLabelText("Confirm password"), password);
  await user.click(screen.getByRole("button", { name: "Accept invitation" }));
  expect(await screen.findByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/login");
  expect(api.calls[1].body).toEqual({ token, password, first_name: "", last_name: "" });
});

it("shows an unavailable invitation without presenting a password field", async () => {
  window.history.replaceState(null, "", `/activate#token=${token}`);
  mockApi(route("POST", "auth/invitations/preview/", () => ({ status: 404, body: {} })));
  render(<ActivationForm />);
  expect(await screen.findByRole("alert")).toHaveTextContent("expired or is no longer available");
  expect(screen.queryByLabelText(/password/i)).not.toBeInTheDocument();
});
