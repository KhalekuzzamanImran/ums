"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input, Label } from "@/components/ui/input";
import { apiPost } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { formatDateTime } from "@/lib/format";
import { acceptedInvitation, invitationPreview, type InvitationPreview } from "@/lib/invitations";

function explain(error: unknown, accepting = false) {
  if (error instanceof ApiError) {
    if (error.notFound) return "This invitation has expired or is no longer available. Ask your administrator for a new link.";
    if (accepting && error.forbidden) return "The password did not match the existing account.";
    return error.message;
  }
  return "The invitation could not be checked.";
}

export function ActivationForm() {
  const token = useRef<string | null>(null);
  const [preview, setPreview] = useState<InvitationPreview>();
  const [error, setError] = useState("");
  const [pending, setPending] = useState(true);
  const [complete, setComplete] = useState(false);

  useEffect(() => {
    const source = new URLSearchParams(window.location.hash.slice(1));
    token.current ??= source.get("token") ?? "";
    if (window.location.hash) window.history.replaceState(window.history.state, "", window.location.pathname);
    const controller = new AbortController();
    void (async () => {
      try {
        if (!/^[A-Za-z0-9_-]{43}$/.test(token.current ?? "")) {
          throw new ApiError(404, "");
        }
        const invitation = await apiPost("auth/invitations/preview/", { token: token.current },
          invitationPreview, { signal: controller.signal });
        if (!controller.signal.aborted) setPreview(invitation);
      } catch (failure) {
        if (!controller.signal.aborted) setError(explain(failure));
      } finally {
        if (!controller.signal.aborted) setPending(false);
      }
    })();
    return () => controller.abort();
  }, []);

  async function activate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending || !preview) return;
    const data = new FormData(event.currentTarget);
    const password = data.get("password");
    if (preview.account === "new" && password !== data.get("confirmation")) {
      setError("The passwords must match.");
      return;
    }
    setPending(true);
    setError("");
    try {
      await apiPost("auth/invitations/accept/", {
        token: token.current, password,
        ...(preview.account === "new" && { first_name: data.get("first_name"), last_name: data.get("last_name") }),
      }, acceptedInvitation);
      token.current = null;
      setComplete(true);
    } catch (failure) {
      setError(explain(failure, true));
      if (failure instanceof ApiError && failure.notFound) {
        token.current = null;
        setPreview(undefined);
      }
    } finally {
      setPending(false);
    }
  }

  if (complete) return <div className="space-y-3">
    <p role="status">Invitation accepted. You can sign in to access your workspace.</p>
    <Link className="font-medium text-primary underline" href="/login">Sign in</Link>
  </div>;

  return <>
    {error && <p role="alert" className="text-sm text-critical">{error}</p>}
    {pending && !preview && <p role="status">Checking invitation…</p>}
    {preview && <form className="space-y-4" onSubmit={(event) => void activate(event)}>
      <p>Join {preview.organization} as {preview.email}.</p>
      <p className="text-sm text-muted-foreground">Expires {formatDateTime(preview.expires_at)}</p>
      {preview.account === "new" && <>
        <div><Label htmlFor="activate-first">First name (optional)</Label><Input id="activate-first" name="first_name" autoComplete="given-name" maxLength={150} /></div>
        <div><Label htmlFor="activate-last">Last name (optional)</Label><Input id="activate-last" name="last_name" autoComplete="family-name" maxLength={150} /></div>
      </>}
      <div><Label htmlFor="activate-password">{preview.account === "new" ? "New password" : "Current password"}</Label>
        <Input id="activate-password" name="password" type="password" maxLength={128}
          minLength={preview.account === "new" ? 12 : undefined}
          aria-describedby={preview.account === "new" ? "activate-password-help" : undefined}
          autoComplete={preview.account === "new" ? "new-password" : "current-password"} required /></div>
      {preview.account === "new" && <p id="activate-password-help" className="text-sm text-muted-foreground">Use at least 12 characters.</p>}
      {preview.account === "new" && <div><Label htmlFor="activate-confirmation">Confirm password</Label>
        <Input id="activate-confirmation" name="confirmation" type="password" autoComplete="new-password" maxLength={128} required /></div>}
      <Button type="submit" disabled={pending}>{pending ? "Accepting…" : "Accept invitation"}</Button>
    </form>}
  </>;
}
