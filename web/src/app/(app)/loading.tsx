import { Spinner } from "@/components/ui";

// Suspense boundary for every page in the signed-in area, so client navigations between them show this instantly.
export default function Loading() {
  return <Spinner label="Loading…" />;
}
