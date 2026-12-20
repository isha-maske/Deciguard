import Link from "next/link";
import { LoginChooser } from "./login-client";

export const dynamic = "force-dynamic";

export const metadata = {
  title: "Sign in · DeciGuard",
};

export default function LoginPage() {
  return (
    <main className="mx-auto flex min-h-screen max-w-2xl flex-col justify-center px-4 py-12">
      <header className="mb-8">
        <p className="mb-1 font-mono text-xs uppercase tracking-widest text-ink-faint">
          DeciGuard
        </p>
        <h1 className="text-2xl font-semibold text-ink">Sign in as</h1>
        <p className="mt-2 text-sm text-ink-muted">
          Pick a role to read the project through. The role shown beside each name comes
          from the same table the Hard Gate reads, so what you see after signing in is
          governed by exactly the rule named here — not by a demo mode.
        </p>
      </header>

      <LoginChooser />

      <footer className="mt-8 space-y-3 border-t border-border pt-6 text-sm text-ink-muted">
        <p>
          <span className="font-medium text-ink">Try this:</span> sign in as the{" "}
          <span className="font-mono text-xs">owner</span>, look at the decision graph,
          then sign out and come back as the{" "}
          <span className="font-mono text-xs">customer</span>. One decision, one link and
          one constraint disappear — removed in SQL before the page was built, not hidden
          by the screen.
        </p>
        <p className="text-xs text-ink-faint">
          This sign-in exists for local and demo use only. It is mounted solely when{" "}
          <code>MEM_MCP_DEMO_LOGIN=1</code> and refuses outright if a real Cognito issuer
          is configured. Production uses{" "}
          <Link href="/auth/login" className="text-primary hover:underline">
            Google sign-in
          </Link>
          ; authorization is identical either way.
        </p>
      </footer>
    </main>
  );
}
