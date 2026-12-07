"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Eye, EyeOff, Loader2, LogIn } from "lucide-react";
import { useActionState, useState, useTransition } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { authenticate, type AuthState } from "@/app/actions";
import { Button } from "@/components/ui/button";
import { FieldError, Input, Label } from "@/components/ui/input";

export const loginSchema = z.object({
  email: z.email("Enter a valid email address."),
  password: z.string().min(1, "Enter your password.").max(512, "The password is too long."),
});
type LoginValues = z.infer<typeof loginSchema>;

const MESSAGES: Record<NonNullable<AuthState>["error"], string> = {
  invalid: "Enter a valid email address and password.",
  failed: "The email address or password is incorrect, or the account is inactive.",
  throttled: "Too many sign-in attempts. Wait a minute and try again.",
  unavailable: "The Common UMS service is unavailable. Try again shortly.",
};

export function LoginForm({ notice }: { notice?: string }) {
  const [state, action] = useActionState(authenticate, null);
  const [pending, startTransition] = useTransition();
  const [visible, setVisible] = useState(false);
  const form = useForm<LoginValues>({ resolver: zodResolver(loginSchema), defaultValues: { email: "", password: "" } });
  const { errors } = form.formState;

  const submit = form.handleSubmit((values) => {
    const data = new FormData();
    data.set("email", values.email);
    data.set("password", values.password);
    startTransition(() => action(data));
  });
  const message = state ? MESSAGES[state.error] : notice;

  return <form onSubmit={submit} noValidate className="mt-6 space-y-4" aria-describedby={message ? "login-message" : undefined}>
    {message && <div id="login-message" role="alert" className={state ? "rounded-md border border-critical/30 bg-critical-soft px-3 py-2 text-sm text-critical"
      : "rounded-md border border-warning/30 bg-warning-soft px-3 py-2 text-sm text-warning"}>{message}</div>}
    <div className="space-y-1.5">
      <Label htmlFor="email">Email</Label>
      <Input id="email" type="email" autoComplete="username" autoFocus aria-invalid={!!errors.email}
        aria-describedby={errors.email ? "email-error" : undefined} {...form.register("email")} />
      <FieldError id="email-error">{errors.email?.message}</FieldError>
    </div>
    <div className="space-y-1.5">
      <Label htmlFor="password">Password</Label>
      <div className="relative">
        <Input id="password" type={visible ? "text" : "password"} autoComplete="current-password" className="pr-10"
          aria-invalid={!!errors.password} aria-describedby={errors.password ? "password-error" : undefined} {...form.register("password")} />
        <button type="button" onClick={() => setVisible(!visible)} aria-label={visible ? "Hide password" : "Show password"} aria-pressed={visible}
          className="absolute inset-y-0 right-0 flex w-10 items-center justify-center rounded-r-md text-muted-foreground hover:text-foreground">
          {visible ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
        </button>
      </div>
      <FieldError id="password-error">{errors.password?.message}</FieldError>
    </div>
    <Button type="submit" className="w-full" size="lg" disabled={pending}>
      {pending ? <><Loader2 className="animate-spin" />Signing in…</> : <><LogIn />Sign in</>}
    </Button>
  </form>;
}
