import { usePageTitle } from "@/lib/usePageTitle";

/** Stand-in for screens later Phase 7 tasks build (P7-03 onboarding, P7-04 dashboard). */
export function Placeholder({ title }: { title: string }) {
  usePageTitle(title);
  return <h1 className="text-h1">{title}</h1>;
}
