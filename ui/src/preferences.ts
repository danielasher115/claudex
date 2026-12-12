import { useCallback, useSyncExternalStore } from "react";

const changeEvent = "claudex:preference";
const sessionValues = new Map<string, string>();

export function usePreference<T extends string>(key: string, fallback: T, choices?: readonly T[]) {
  const subscribe = useCallback((notify: () => void) => {
    const saved = (event: StorageEvent) => {
      if (event.storageArea !== localStorage || (event.key !== key && event.key !== null)) return;
      sessionValues.delete(key);
      notify();
    };
    const updated = (event: Event) => { if ((event as CustomEvent<string>).detail === key) notify(); };
    window.addEventListener("storage", saved);
    window.addEventListener(changeEvent, updated);
    return () => {
      window.removeEventListener("storage", saved);
      window.removeEventListener(changeEvent, updated);
    };
  }, [key]);

  const raw = useSyncExternalStore(subscribe, () => {
    if (sessionValues.has(key)) return sessionValues.get(key);
    try { return localStorage.getItem(key); } catch { return null; }
  });
  const valid = (value: string): value is T => !choices || choices.some(choice => choice === value);
  const set = (value: string) => {
    if (!valid(value)) return;
    try {
      localStorage.setItem(key, value);
      sessionValues.delete(key);
    } catch {
      sessionValues.set(key, value);
    }
    window.dispatchEvent(new CustomEvent(changeEvent, { detail: key }));
  };

  return [raw != null && valid(raw) ? raw : fallback, set] as const;
}
