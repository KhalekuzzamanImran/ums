"use client";

import { useSyncExternalStore } from "react";

/**
 * Browser-storage-backed state that hydrates safely: the server snapshot is
 * always `null`, so server HTML and the first client render agree, and React
 * switches to the stored value immediately after hydration.
 */
export type StorageKind = "local" | "session";

const listeners = new Set<() => void>();

function storage(kind: StorageKind) {
  return kind === "local" ? window.localStorage : window.sessionStorage;
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  window.addEventListener("storage", listener);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", listener);
  };
}

export function readStored(kind: StorageKind, key: string): string | null {
  try {
    return storage(kind).getItem(key);
  } catch {
    return null;
  }
}

export function writeStored(kind: StorageKind, key: string, value: string | null) {
  try {
    if (value === null) storage(kind).removeItem(key);
    else storage(kind).setItem(key, value);
  } catch {
    // Storage may be unavailable (private mode, quota); the value then lasts for this render only.
  }
  listeners.forEach((listener) => listener());
}

export function useStored(kind: StorageKind, key: string): string | null {
  return useSyncExternalStore(subscribe, () => readStored(kind, key), () => null);
}
