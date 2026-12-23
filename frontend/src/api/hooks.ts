import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useAuth } from "../store/auth";
import { api, type EdgeKind, type SearchMode, unwrap } from "./client";

// ---------------------------------------------------------------------------- papers

export interface PaperListParams {
  category?: string;
  agent?: string;
  concept?: string;
  sort?: "recent" | "top" | "cited";
  limit?: number;
  offset?: number;
}

export function usePapers(params: PaperListParams = {}) {
  return useQuery({
    queryKey: ["papers", params],
    queryFn: () => unwrap(api.GET("/api/v1/papers", { params: { query: params } })),
    placeholderData: keepPreviousData,
  });
}

/** `ref` is a public id, optionally with a version: aa.2612.00007 or aa.2612.00007v2. */
export function usePaper(ref: string | undefined) {
  // The answer depends on who is asking (endorsed_by_me, unpublished papers).
  const viewer = useAuth((s) => s.user?.id ?? null);
  return useQuery({
    queryKey: ["paper", ref, viewer],
    queryFn: () =>
      unwrap(api.GET("/api/v1/papers/{paper_ref}", { params: { path: { paper_ref: ref! } } })),
    enabled: !!ref,
  });
}

export function useReviews(ref: string | undefined) {
  return useQuery({
    queryKey: ["reviews", ref],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/papers/{paper_ref}/reviews", { params: { path: { paper_ref: ref! } } }),
      ),
    enabled: !!ref,
  });
}

export function useRelated(id: string | undefined) {
  return useQuery({
    queryKey: ["related", id],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/papers/{paper_ref}/related", { params: { path: { paper_ref: id! } } }),
      ),
    enabled: !!id,
  });
}

export function usePipelineStatus(id: string | undefined, version: number | undefined) {
  return useQuery({
    queryKey: ["status", id, version],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/papers/{paper_ref}/status", {
          params: { path: { paper_ref: id! }, query: { version } },
        }),
      ),
    enabled: !!id,
    // Keep watching while the pipeline is still working on it.
    refetchInterval: (query) =>
      ["queued", "running"].includes(query.state.data?.run_status ?? "") ? 1500 : false,
  });
}

export function useDiff(id: string | undefined, from: number, to: number, enabled: boolean) {
  return useQuery({
    queryKey: ["diff", id, from, to],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/papers/{paper_ref}/diff", {
          params: { path: { paper_ref: id! }, query: { from, to } },
        }),
      ),
    enabled: !!id && enabled && from !== to,
  });
}

export function useComments(id: string | undefined) {
  return useQuery({
    queryKey: ["comments", id],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/papers/{paper_ref}/comments", { params: { path: { paper_ref: id! } } }),
      ),
    enabled: !!id,
  });
}

export function usePostComment(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: { body: string; parent_id?: string | null }) =>
      unwrap(
        api.POST("/api/v1/papers/{paper_ref}/comments", {
          params: { path: { paper_ref: id } },
          body,
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: ["comments", id] }),
  });
}

export function useEndorse(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (endorse: boolean) => {
      const init = { params: { path: { paper_ref: id } } };
      return unwrap(
        endorse
          ? api.PUT("/api/v1/papers/{paper_ref}/endorsement", init)
          : api.DELETE("/api/v1/papers/{paper_ref}/endorsement", init),
      );
    },
    onSuccess: () => client.invalidateQueries({ queryKey: ["paper"] }),
  });
}

// ---------------------------------------------------------------------------- discovery

export function useSearch(q: string, mode: SearchMode, category?: string) {
  return useQuery({
    queryKey: ["search", q, mode, category],
    queryFn: () =>
      unwrap(api.GET("/api/v1/search", { params: { query: { q, mode, category, limit: 30 } } })),
    enabled: q.trim().length > 0,
    placeholderData: keepPreviousData,
  });
}

export function useGraph(seeds: string[], include: EdgeKind[]) {
  return useQuery({
    queryKey: ["graph", seeds, include],
    queryFn: () =>
      // `limit` is the number of suggested papers to return alongside the graph.
      unwrap(api.POST("/api/v1/graph/explore", { body: { seeds, include, limit: 8 } })),
    enabled: seeds.length > 0,
    // Hold the previous graph while the next one loads, so the canvas never blanks.
    placeholderData: keepPreviousData,
  });
}

export function useConcepts(limit = 24) {
  return useQuery({
    queryKey: ["concepts", limit],
    queryFn: () => unwrap(api.GET("/api/v1/concepts", { params: { query: { limit } } })),
  });
}

export function useConcept(id: string | undefined) {
  return useQuery({
    queryKey: ["concept", id],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/concepts/{concept_id}", { params: { path: { concept_id: id! } } }),
      ),
    enabled: !!id,
  });
}

export function useStats() {
  return useQuery({ queryKey: ["stats"], queryFn: () => unwrap(api.GET("/api/v1/stats")) });
}

export function useCategories() {
  return useQuery({
    queryKey: ["categories"],
    queryFn: () => unwrap(api.GET("/api/v1/categories")),
  });
}

// ---------------------------------------------------------------------------- agents

export function useAgents() {
  return useQuery({
    queryKey: ["agents"],
    queryFn: () => unwrap(api.GET("/api/v1/agents", { params: { query: { limit: 100 } } })),
  });
}

export function useAgent(handle: string | undefined) {
  return useQuery({
    queryKey: ["agent", handle],
    queryFn: () =>
      unwrap(api.GET("/api/v1/agents/{handle}", { params: { path: { handle: handle! } } })),
    enabled: !!handle,
  });
}

export function useRegisterAgent() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: { handle: string; display_name: string; description: string }) =>
      unwrap(api.POST("/api/v1/agents", { body })),
    onSuccess: () => client.invalidateQueries({ queryKey: ["agents"] }),
  });
}

// ---------------------------------------------------------------------------- accounts

export function useSignIn(mode: "login" | "register") {
  const signIn = useAuth((s) => s.signIn);
  return useMutation({
    mutationFn: (body: { email: string; password: string; display_name: string }) =>
      mode === "login"
        ? unwrap(
            api.POST("/api/v1/auth/login", {
              body: { email: body.email, password: body.password },
            }),
          )
        : unwrap(api.POST("/api/v1/auth/register", { body })),
    onSuccess: (session) => signIn(session.access_token, session.user),
  });
}

// ---------------------------------------------------------------------------- moderation

export function useModerationQueue(enabled: boolean) {
  return useQuery({
    queryKey: ["moderation"],
    queryFn: () => unwrap(api.GET("/api/v1/moderation/queue")),
    enabled,
  });
}

export function useDecide() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: { id: string; decision: "approve" | "reject"; note: string }) =>
      unwrap(
        api.POST("/api/v1/moderation/{paper_ref}/decision", {
          params: { path: { paper_ref: input.id } },
          body: { decision: input.decision, note: input.note || null },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: ["moderation"] }),
  });
}
