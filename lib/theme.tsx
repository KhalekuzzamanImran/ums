"use client";

import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { useStored, writeStored } from "./stored";

export type ThemePreference = "light" | "dark" | "system";
const STORAGE_KEY = "ums.theme";

/** Runs before paint (inlined in the root layout) so the first frame uses the stored theme. */
export const themeBootstrap = `(function(){try{var p=localStorage.getItem("${STORAGE_KEY}")||"light";` +
  `var d=p==="dark"||(p==="system"&&matchMedia("(prefers-color-scheme: dark)").matches);` +
  `document.documentElement.classList.toggle("dark",d);}catch(e){}})();`;

type ThemeContext = { preference: ThemePreference; resolved: "light" | "dark"; setPreference: (p: ThemePreference) => void };
const Context = createContext<ThemeContext>({ preference: "light", resolved: "light", setPreference: () => {} });

function resolve(preference: ThemePreference): "light" | "dark" {
  if (preference !== "system") return preference;
  return typeof window !== "undefined" && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const stored = useStored("local", STORAGE_KEY);
  const preference: ThemePreference = stored === "dark" || stored === "system" ? stored : "light";
  // Resolved after mount (it depends on the media query), so server and client agree on first render.
  const [resolved, setResolved] = useState<"light" | "dark">("light");

  useEffect(() => {
    const apply = () => {
      const next = resolve(preference);
      setResolved(next);
      document.documentElement.classList.toggle("dark", next === "dark");
    };
    apply();
    if (preference !== "system") return;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, [preference]);

  const setPreference = useCallback((next: ThemePreference) => {
    writeStored("local", STORAGE_KEY, next);
  }, []);

  return <Context.Provider value={{ preference, resolved, setPreference }}>{children}</Context.Provider>;
}

export const useTheme = () => useContext(Context);
