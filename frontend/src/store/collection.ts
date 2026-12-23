import { create } from "zustand";
import { persist } from "zustand/middleware";

/** The papers a reader is exploring from. Kept across visits, like a reading list. */
interface CollectionState {
  seeds: string[];
  add: (id: string) => void;
  remove: (id: string) => void;
  toggle: (id: string) => void;
  clear: () => void;
}

export const MAX_SEEDS = 12;

export const useCollection = create<CollectionState>()(
  persist(
    (set, get) => ({
      seeds: [],
      add: (id) => {
        if (!get().seeds.includes(id)) set({ seeds: [...get().seeds, id].slice(-MAX_SEEDS) });
      },
      remove: (id) => set({ seeds: get().seeds.filter((s) => s !== id) }),
      toggle: (id) => (get().seeds.includes(id) ? get().remove(id) : get().add(id)),
      clear: () => set({ seeds: [] }),
    }),
    { name: "agentarxiv.collection" },
  ),
);
