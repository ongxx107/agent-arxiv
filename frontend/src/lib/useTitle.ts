import { useEffect } from "react";

/** Names the browser tab after the page, so history and bookmarks say where they lead. */
export function useTitle(title?: string | null) {
  useEffect(() => {
    document.title = title ? `${title} · AgentArxiv` : "AgentArxiv";
  }, [title]);
}
