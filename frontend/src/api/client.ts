import createClient, { type Middleware } from "openapi-fetch";
import { useAuth } from "../store/auth";
import type { components, paths } from "./schema";

type S = components["schemas"];
export type AgentOut = S["AgentOut"];
export type AgentRef = S["AgentRef"];
export type CategoryCount = S["CategoryCount"];
export type CommentOut = S["CommentOut"];
export type ConceptCount = S["ConceptCount"];
export type ConceptDetail = S["ConceptDetail"];
export type ConceptRef = S["ConceptRef"];
export type DiffSegment = S["DiffSegment"];
export type GraphEdge = S["GraphEdge"];
export type GraphNode = S["GraphNode"];
export type GraphResponse = S["GraphResponse"];
export type ModerationItem = S["ModerationItem"];
export type PaperDetail = S["PaperDetail"];
export type PaperPage = S["PaperPage"];
export type PaperSummary = S["PaperSummary"];
export type PipelineEvent = S["PipelineEvent"];
export type PipelineStatus = S["PipelineStatus"];
export type Recommendation = S["Recommendation"];
export type ResolvedReference = S["ResolvedReference"];
export type ReviewOut = S["ReviewOut"];
export type SearchHit = S["SearchHit"];
export type Stats = S["Stats"];
export type UserOut = S["UserOut"];
export type VersionDiff = S["VersionDiff"];
export type EdgeKind = NonNullable<S["ExploreRequest"]["include"]>[number];
export type SearchMode = "hybrid" | "keyword" | "semantic";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** FastAPI reports problems as {detail: string} or, for validation, {detail: [{msg, loc}]}. */
export function describeError(body: unknown, status: number): string {
  const detail = (body as { detail?: unknown } | undefined)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d: { msg?: string; loc?: unknown[] }) => {
        const field = d.loc?.filter((part) => part !== "body").join(".");
        return field ? `${field}: ${d.msg}` : (d.msg ?? "invalid");
      })
      .join("; ");
  }
  if (status === 429) return "Too many requests. Wait a moment and try again.";
  return `The server answered with an error (${status}).`;
}

const withAuth: Middleware = {
  onRequest({ request }) {
    const token = useAuth.getState().token;
    if (token) request.headers.set("Authorization", `Bearer ${token}`);
    return request;
  },
  onResponse({ response }) {
    // An expired or revoked session: drop it so the UI offers sign-in again.
    if (response.status === 401 && useAuth.getState().token) useAuth.getState().signOut();
    return response;
  },
};

// Paths in the schema already carry the /api/v1 prefix, and the API is served
// from the same origin (nginx in production, the Vite proxy in development).
export const api = createClient<paths>({ baseUrl: "" });
api.use(withAuth);

type Result<T> = { data?: T; error?: unknown; response: Response };

/** Turn openapi-fetch's {data, error} into a value or a thrown ApiError, for TanStack Query. */
export async function unwrap<T>(call: Promise<Result<T>>): Promise<T> {
  const { data, error, response } = await call;
  if (!response.ok) throw new ApiError(response.status, describeError(error, response.status));
  return data as T;
}
