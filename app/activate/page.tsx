import type { Metadata } from "next";
import { ActivationForm } from "@/components/auth/activation-form";

export const metadata: Metadata = { title: "Accept invitation", referrer: "no-referrer" };

export default function ActivatePage() {
  return <main className="mx-auto flex min-h-dvh w-full max-w-md flex-col justify-center gap-5 px-5 py-10">
    <h1 className="text-2xl font-semibold">Accept invitation</h1>
    <ActivationForm />
  </main>;
}
