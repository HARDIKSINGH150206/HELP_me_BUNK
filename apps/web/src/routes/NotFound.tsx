import { Link } from "react-router";

import { usePageTitle } from "@/lib/usePageTitle";

export function NotFound() {
  usePageTitle("Page not found");
  return (
    <section>
      <h1 className="text-h1">Page not found</h1>
      <p className="mt-2">
        <Link to="/" className="text-primary underline">
          Go to the home page
        </Link>
      </p>
    </section>
  );
}
