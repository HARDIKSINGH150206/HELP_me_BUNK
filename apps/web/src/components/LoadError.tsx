import { RefreshCw } from "lucide-react";

import { Banner } from "./Banner";
import { Button } from "./Button";

export const LOAD_ERROR = "Something went wrong. Please try again.";

/** UI-UX §8 `INTERNAL_ERROR` / network error: the banner with a Retry button. */
export function LoadError({ onRetry }: { onRetry: () => unknown }) {
  return (
    <Banner
      tone="error"
      action={
        <Button
          variant="secondary"
          icon={<RefreshCw aria-hidden="true" size={20} />}
          onClick={() => void onRetry()}
        >
          Retry
        </Button>
      }
    >
      {LOAD_ERROR}
    </Banner>
  );
}
