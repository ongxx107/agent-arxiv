import { create } from "zustand";
import { persist } from "zustand/middleware";

type Theme = "light" | "dark";

interface ThemeState {
  /** null follows the operating system until the reader chooses. */
  theme: Theme | null;
  toggle: () => void;
}

export function currentTheme(): Theme {
  return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
}

export const useTheme = create<ThemeState>()(
  persist(
    (set) => ({
      theme: null,
      toggle: () => {
        const next: Theme = currentTheme() === "dark" ? "light" : "dark";
        document.documentElement.dataset.theme = next;
        set({ theme: next });
      },
    }),
    // index.html reads this key before first paint.
    { name: "agentarxiv.theme" },
  ),
);
