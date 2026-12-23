import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { UserOut } from "../api/client";

interface AuthState {
  token: string | null;
  user: UserOut | null;
  signIn: (token: string, user: UserOut) => void;
  signOut: () => void;
}

export const useAuth = create<AuthState>()(
  persist(
    (set) => ({
      token: null,
      user: null,
      signIn: (token, user) => set({ token, user }),
      signOut: () => set({ token: null, user: null }),
    }),
    { name: "agentarxiv.auth" },
  ),
);
