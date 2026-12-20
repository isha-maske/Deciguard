import { Suspense } from "react";
import type { ReactNode } from "react";
import { AppShell } from "./app-shell";

/**
 * Wraps every governed screen in the shell.
 *
 * `AppShell` reads `useSearchParams`, which Next requires to sit inside a
 * Suspense boundary or the whole route opts out of static rendering with a
 * build-time error. The fallback is a bar of the same height so the page does
 * not jump as it hydrates.
 */
export default function DecisionsLayout({ children }: { children: ReactNode }) {
  return (
    <Suspense
      fallback={
        <div className="min-h-screen bg-surface-muted">
          <div className="h-[57px] border-b border-border bg-surface" />
          {children}
        </div>
      }
    >
      <AppShell>{children}</AppShell>
    </Suspense>
  );
}
