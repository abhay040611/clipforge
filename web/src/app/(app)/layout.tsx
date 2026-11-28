import { Suspense } from "react";
import { AppShell } from "@/components/shell";
import { Spinner } from "@/components/ui";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <Suspense fallback={<div className="grid min-h-screen place-items-center"><Spinner label="Loading…" /></div>}>
      <AppShell>{children}</AppShell>
    </Suspense>
  );
}
