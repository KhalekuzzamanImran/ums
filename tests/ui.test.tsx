// @vitest-environment jsdom
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { LoginForm } from "@/components/auth/login-form";
import { DataTable, type Column } from "@/components/data/data-table";
import { ThemeProvider, useTheme } from "@/lib/theme";

const action = vi.hoisted(() => vi.fn());
vi.mock("@/app/actions", () => ({ authenticate: action }));

describe("login form", () => {
  beforeEach(() => action.mockReset());

  it("validates input before calling the server and labels every field", async () => {
    const user = userEvent.setup();
    render(<LoginForm />);
    await user.click(screen.getByRole("button", { name: /Sign in/ }));
    expect(await screen.findByText("Enter a valid email address.")).toBeInTheDocument();
    expect(screen.getByText("Enter your password.")).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toHaveAttribute("aria-invalid", "true");
    expect(action).not.toHaveBeenCalled();
  });

  it("toggles password visibility accessibly", async () => {
    const user = userEvent.setup();
    render(<LoginForm />);
    const password = screen.getByLabelText("Password");
    expect(password).toHaveAttribute("type", "password");
    await user.click(screen.getByRole("button", { name: "Show password" }));
    expect(password).toHaveAttribute("type", "text");
    expect(screen.getByRole("button", { name: "Hide password" })).toHaveAttribute("aria-pressed", "true");
  });

  it("submits credentials and shows the server's error state without persisting them", async () => {
    action.mockResolvedValue({ error: "failed" });
    const user = userEvent.setup();
    render(<LoginForm />);
    await user.type(screen.getByLabelText("Email"), "operator@example.test");
    await user.type(screen.getByLabelText("Password"), "secret");
    await user.click(screen.getByRole("button", { name: /Sign in/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("incorrect");
    const form = action.mock.calls[0][1] as FormData;
    expect(form.get("email")).toBe("operator@example.test");
    expect(window.localStorage.length + window.sessionStorage.length).toBe(0);
  });

  it("shows the session-expired notice", () => {
    render(<LoginForm notice="Your session has ended. Sign in again to continue." />);
    expect(screen.getByRole("alert")).toHaveTextContent("session has ended");
  });
});

type Row = { id: string; name: string; status: string };
const columns: Column<Row>[] = [
  { id: "name", header: "Name", cell: (r) => r.name, sortField: "name", hideable: false },
  { id: "status", header: "Status", cell: (r) => r.status },
];

describe("data table", () => {
  it("drives server-side sorting and pagination and hides columns", async () => {
    const onSort = vi.fn(), onPage = vi.fn();
    const user = userEvent.setup();
    render(<DataTable caption="Things" columns={columns} rows={[{ id: "1", name: "A", status: "OK" }]} rowKey={(r) => r.id}
      sort={null} onSort={onSort} page={1} pageSize={25} total={60} onPage={onPage} />);
    await user.click(screen.getByRole("button", { name: "Name" }));
    expect(onSort).toHaveBeenCalledWith({ field: "name", direction: "asc" });
    expect(screen.getByText("Page 1 of 3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous page" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Next page" }));
    expect(onPage).toHaveBeenCalledWith(2);
    await user.click(screen.getByRole("button", { name: /Columns/ }));
    await user.click(await screen.findByRole("menuitemcheckbox", { name: /Status/ }));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("columnheader", { name: "Status" })).toBeNull());
  });

  it("opens row details from the keyboard", async () => {
    const onRowClick = vi.fn();
    const user = userEvent.setup();
    render(<DataTable caption="Things" columns={columns} rows={[{ id: "1", name: "A", status: "OK" }]} rowKey={(r) => r.id} onRowClick={onRowClick} />);
    await user.tab();
    await user.tab();
    await user.keyboard("{Enter}");
    expect(onRowClick).toHaveBeenCalledWith({ id: "1", name: "A", status: "OK" });
  });
});

function ThemeProbe() {
  const { resolved, setPreference } = useTheme();
  return <><span data-testid="theme">{resolved}</span><button onClick={() => setPreference("dark")}>dark</button>
    <button onClick={() => setPreference("light")}>light</button></>;
}

describe("light and dark themes", () => {
  it("defaults to light and applies the dark class on request, persisting the preference", async () => {
    window.localStorage.clear();
    const user = userEvent.setup();
    render(<ThemeProvider><ThemeProbe /></ThemeProvider>);
    expect(screen.getByTestId("theme")).toHaveTextContent("light");
    expect(document.documentElement).not.toHaveClass("dark");
    await user.click(screen.getByText("dark"));
    expect(document.documentElement).toHaveClass("dark");
    expect(window.localStorage.getItem("ums.theme")).toBe("dark");
    await user.click(screen.getByText("light"));
    expect(document.documentElement).not.toHaveClass("dark");
  });
});
