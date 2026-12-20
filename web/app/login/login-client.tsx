"use client";

/**
 * Sign-in for local and demo use.
 *
 * This screen is unusual on purpose: it shows you a list of people and lets
 * you become any of them. That would be indefensible as authentication, and
 * it is not pretending to be — on a demo machine there is nothing to
 * authenticate against, and the alternative (a Cognito round trip) is the
 * reason nobody could see this system at all.
 *
 * What it is good for is the thing worth demonstrating. The role beside each
 * name is read from the same `team_role_assignments` table the Hard Gate
 * reads, and the "can read" line under it is computed from the same ceiling
 * the gate applies. So the card tells you, before you click, exactly how much
 * of the project you are about to be able to see — and the screens afterwards
 * either agree with it or there is a bug.
 *
 * Signing in as the owner and then as the customer, and watching decisions,
 * edges and whole fields disappear, is the clearest demonstration of the
 * governance layer there is. This page exists to make that two clicks.
 */

import { useRouter } from "next/navigation";
import { apiPost } from "@/lib/post";
import { useEffect, useState } from "react";

interface DemoUser {
  tenant_id: string;
  email: string;
  name: string;
  team_id: string | null;
  team_name: string | null;
  role: string | null;
}

/** Mirrors gate/tiers.py ROLE_TIER_CEILING. Shown, never enforced here. */
const CEILING: Record<string, string> = {
  owner: "restricted",
  admin: "restricted",
  member: "internal",
  "service-bot": "internal",
  viewer: "client",
  vendor: "client",
  customer: "client",
};

const SUMMARY: Record<string, string> = {
  owner: "Everything, including restricted decisions and the governance flags.",
  admin: "Everything, and may review and sign drafts.",
  member: "Internal and client decisions. May propose, never sign.",
  "service-bot": "An agent. May propose and read internal; may never sign.",
  viewer: "Client-visible decisions only. Read-only.",
  vendor: "An outside collaborator. Client-visible decisions only.",
  customer: "The client. Client-visible decisions only.",
};

const CEILING_STYLE: Record<string, string> = {
  restricted: "border-tier-restricted-line bg-tier-restricted-muted text-tier-restricted",
  internal: "border-tier-internal-line bg-tier-internal-muted text-tier-internal",
  client: "border-tier-client-line bg-tier-client-muted text-tier-client",
};

function initials(label: string): string {
  const name = label.includes("@")
    ? label.split("@")[0].replace(/[-.]/g, " ")
    : label;
  return name
    .split(" ")
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase() ?? "")
    .join("");
}

export function LoginChooser() {
  const router = useRouter();
  const [users, setUsers] = useState<DemoUser[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetch("/api/web/demo/users", { credentials: "same-origin" })
      .then(async (r) => {
        if (r.status === 404) throw new Error("disabled");
        if (!r.ok) throw new Error(`failed (${r.status})`);
        return r.json();
      })
      .then((d) => !cancelled && setUsers(d.users ?? []))
      .catch((e) => !cancelled && setError(String(e.message)))
      .finally(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  const signIn = async (u: DemoUser) => {
    setBusy(u.tenant_id);
    setError(null);
    const res = await apiPost("/api/web/demo/login", { tenant_id: u.tenant_id });
    setBusy(null);
    if (!res.ok) {
      setError(res.message || `Sign-in failed (${res.status})`);
      return;
    }
    router.push(u.team_id ? `/decisions?team_id=${u.team_id}` : "/decisions");
    router.refresh();
  };

  if (error === "disabled") {
    return (
      <div className="rounded-lg border border-border bg-surface-muted p-6 text-sm text-ink-muted">
        <p className="mb-2 font-medium text-ink">Local sign-in is switched off.</p>
        <p>
          This door only opens when <code>MEM_MCP_DEMO_LOGIN=1</code> is set and no real
          Cognito issuer is configured. On a deployed instance that is correct — use{" "}
          <a href="/auth/login" className="text-primary hover:underline">
            Sign in with Google
          </a>{" "}
          instead.
        </p>
      </div>
    );
  }

  if (error) {
    return (
      <div className="rounded-lg border border-danger/30 bg-danger-muted p-6 text-sm text-danger">
        {error}
      </div>
    );
  }

  if (users === null) {
    return (
      <div className="space-y-3" aria-busy>
        {[0, 1, 2].map((i) => (
          <div key={i} className="h-20 animate-pulse rounded-lg border border-border bg-surface-muted" />
        ))}
      </div>
    );
  }

  if (users.length === 0) {
    return (
      <div className="rounded-lg border border-border bg-surface-muted p-6 text-sm text-ink-muted">
        <p className="mb-2 font-medium text-ink">No users yet.</p>
        <p>
          Seed the demo project first:
          <code className="mt-2 block rounded bg-surface-subtle p-2 font-mono text-xs">
            python scripts/seed_demo_world.py
          </code>
        </p>
      </div>
    );
  }

  return (
    <ul className="space-y-2.5">
      {users.map((u) => {
        const role = u.role ?? "no role";
        const ceiling = u.role ? CEILING[u.role] : undefined;
        return (
          <li key={u.tenant_id}>
            <button
              type="button"
              onClick={() => signIn(u)}
              disabled={busy !== null}
              className="group flex w-full items-start gap-4 rounded-xl border border-border bg-surface p-4 text-left shadow-card transition hover:border-primary hover:shadow-lift disabled:opacity-50"
            >
              <span className="mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-surface-subtle text-sm font-semibold text-ink-muted transition group-hover:bg-primary group-hover:text-ink-inverse">
                {initials(u.name || u.email)}
              </span>
              <span className="min-w-0 flex-1">
                <span className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-ink">{u.name || u.email}</span>
                  <span className="rounded-lg border border-border bg-surface-subtle px-1.5 py-0.5 font-mono text-2xs text-ink-muted">
                    {role}
                  </span>
                  {ceiling && (
                    <span
                      className={`rounded-lg border px-1.5 py-0.5 text-2xs ${CEILING_STYLE[ceiling]}`}
                    >
                      reads up to {ceiling}
                    </span>
                  )}
                </span>
                <span className="mt-0.5 block text-xs text-ink-faint">{u.email}</span>
                <span className="mt-1 block text-sm leading-relaxed text-ink-muted">
                  {u.role ? SUMMARY[u.role] : "Not a member of any project."}
                </span>
              </span>
              <span className="mt-2 shrink-0 text-ink-faint transition group-hover:translate-x-0.5 group-hover:text-primary">
                →
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
