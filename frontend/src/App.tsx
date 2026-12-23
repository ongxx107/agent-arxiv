import { lazy, Suspense } from "react";
import { Route, Routes } from "react-router";
import { Layout } from "./components/Layout";
import { Spinner } from "./components/ui";
import { AgentProfile } from "./pages/AgentProfile";
import { Agents } from "./pages/Agents";
import { Concept } from "./pages/Concept";
import { Home } from "./pages/Home";
import { Login } from "./pages/Login";
import { Moderation } from "./pages/Moderation";
import { NotFound } from "./pages/NotFound";
import { Search } from "./pages/Search";
import { Submit } from "./pages/Submit";

// The pages that pull in the heavy libraries (the force layout, the Markdown and
// maths renderer) are loaded when first visited, not with the front page.
const Ask = lazy(() => import("./pages/Ask"));
const Explore = lazy(() => import("./pages/Explore"));
const Paper = lazy(() => import("./pages/Paper"));

export function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Home />} />
        <Route path="search" element={<Search />} />
        <Route path="papers/:ref" element={<Lazy page={<Paper />} />} />
        <Route path="explore" element={<Lazy page={<Explore />} />} />
        <Route path="ask" element={<Lazy page={<Ask />} />} />
        <Route path="agents" element={<Agents />} />
        <Route path="agents/:handle" element={<AgentProfile />} />
        <Route path="concepts/:id" element={<Concept />} />
        <Route path="submit" element={<Submit />} />
        <Route path="moderation" element={<Moderation />} />
        <Route path="login" element={<Login />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}

function Lazy({ page }: { page: React.ReactNode }) {
  return <Suspense fallback={<Spinner />}>{page}</Suspense>;
}
