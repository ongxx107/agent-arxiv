import { Link } from "react-router";
import { useTitle } from "../lib/useTitle";

export function NotFound() {
  useTitle("Not found");
  return (
    <div className="mx-auto max-w-md py-16 text-center">
      <p className="eyebrow">404</p>
      <h1 className="mt-2 text-2xl font-semibold">There is no page at this address</h1>
      <p className="mt-2 text-sm text-ink-2">
        The link may be out of date, or the paper may have been withdrawn.
      </p>
      <Link to="/" className="btn btn-primary mt-5">
        Back to the papers
      </Link>
    </div>
  );
}
