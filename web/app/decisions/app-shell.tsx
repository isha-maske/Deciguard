"use client";

/**
 * The bar across every governed screen.
 *
 * It exists to answer one question at all times: *whose eyes am I reading
 * through?* A system whose whole claim is that two people see different
 * things is dangerous without that. Someone comparing two screenshots, or
 * returning to a tab after lunch, must not have to guess which role produced
 * what is in front of them — a partial view mistaken for the whole view is
 * exactly the wrong conclusion this system exists to prevent.
 *
 * So the role and the tier ceiling are always visible, and the ceiling is
 * worded as a limit ("reads up to internal") rather than a badge, because the
 * useful fact is what you are *not* seeing.
 */

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { apiPost } from "@/lib/post";
import { ROLE_CEILING } from "./types";

interface Who {
  signed_in: boolean;
  email?: string;
  name?: string;
  tenant_id?: string;
  teams?: { team_id: string; name: string | null; role: string }[];
}

const CEILING_STYLE: Record<string, string> = {
  restricted: "border-tier-restricted-line bg-tier-restricted-muted text-tier-restricted",
  internal: "border-tier-internal-line bg-tier-internal-muted text-tier-internal",
  client: "border-tier-client-line bg-tier-client-muted text-tier-client",
};

const TABS = [
  { href: "/decisions", label: "Dashboard", match: /^\/decisions(\?|$)/ },
  { href: "/decisions/all", label: "Decisions", match: /^\/decisions\/all/ },
  { href: "/decisions/graph", label: "Graph", match: /^\/decisions\/graph/ },
  { href: "/decisions/tasks", label: "Tasks", match: /^\/decisions\/tasks/ },
  { href: "/decisions/review", label: "Review", match: /^\/decisions\/review/ },
  { href: "/decisions/memories", label: "Memories", match: /^\/decisions\/memories/ },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const teamId = params.get("team_id");
  const [who, setWho] = useState<Who | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetch("/api/web/demo/whoami", { credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : { signed_in: false }))
      .then((d) => !cancelled && setWho(d))
      .catch(() => !cancelled && setWho({ signed_in: false }));
    return () => {
      cancelled = true;
    };
  }, [pathname]);

  const team = who?.teams?.find((t) => t.team_id === teamId) ?? who?.teams?.[0];
  const role = team?.role;
  const ceiling = role ? ROLE_CEILING[role] : undefined;
  const qs = teamId ? `?team_id=${teamId}` : team ? `?team_id=${team.team_id}` : "";
  const current = `${pathname}${params.toString() ? `?${params.toString()}` : ""}`;

  const signOut = async () => {
    await apiPost("/api/web/demo/logout");
    router.push("/login");
    router.refresh();
  };

  return (
    <div className="min-h-screen bg-surface-muted">
      <header className="sticky top-0 z-20 border-b border-border bg-surface/90 backdrop-blur">
        <div className="mx-auto flex max-w-[1280px] flex-wrap items-center gap-x-5 gap-y-2 px-5 py-2.5">
          <Link href={`/decisions${qs}`} className="flex items-center gap-2.5">
            <span
              aria-hidden
              className="flex h-7 w-7 items-center justify-center rounded-lg bg-ink text-xs font-bold text-ink-inverse"
            >
              DG
            </span>
            <span className="flex flex-col leading-tight">
              <span className="text-sm font-semibold tracking-tight text-ink">DeciGuard</span>
              {team && (
                <span className="hidden text-2xs text-ink-muted sm:inline">
                  {team.name ?? "Project"}
                </span>
              )}
            </span>
          </Link>

          <nav className="order-last flex w-full flex-wrap items-center gap-0.5 text-sm md:order-none md:w-auto">
            {TABS.map((t) => {
              const active = t.match.test(current);
              return (
                <Link
                  key={t.href}
                  href={`${t.href}${qs}`}
                  aria-current={active ? "page" : undefined}
                  className={`rounded-lg px-2.5 py-1.5 transition ${
                    active
                      ? "bg-ink font-medium text-ink-inverse"
                      : "text-ink-muted hover:bg-surface-subtle hover:text-ink"
                  }`}
                >
                  {t.label}
                </Link>
              );
            })}
          </nav>

          <div className="ml-auto flex items-center gap-2.5 text-sm">
            {who?.signed_in ? (
              <>
                <span className="hidden text-xs text-ink-muted lg:inline">{who.email}</span>
                {role && (
                  <span className="rounded border border-border bg-surface-subtle px-1.5 py-0.5 font-mono text-2xs text-ink-soft">
                    {role}
                  </span>
                )}
                {ceiling && (
                  <span
                    className={`rounded-full border px-2 py-0.5 text-2xs font-medium ${CEILING_STYLE[ceiling]}`}
                    title="Rows and fields above this tier are removed in SQL before this page is built"
                  >
                    reads up to {ceiling}
                  </span>
                )}
                <button
                  type="button"
                  onClick={signOut}
                  className="rounded-lg border border-border px-2.5 py-1 text-xs text-ink-muted transition hover:bg-surface-subtle hover:text-ink"
                >
                  Sign out
                </button>
              </>
            ) : (
              <Link
                href="/login"
                className="rounded-lg bg-primary px-3 py-1.5 text-xs font-medium text-ink-inverse transition hover:bg-primary-hover"
              >
                Sign in
              </Link>
            )}
          </div>
        </div>

        {/* More than one project: say which, and let them switch. A role is
            per project, so the same person can be an admin here and a viewer
            next door — silently picking one would be a trap. */}
        {who?.teams && who.teams.length > 1 && (
          <div className="mx-auto flex max-w-[1280px] flex-wrap items-center gap-1.5 border-t border-border px-5 py-1.5 text-2xs">
            <span className="text-ink-faint">Project</span>
            {who.teams.map((t) => (
              <Link
                key={t.team_id}
                href={`${pathname}?team_id=${t.team_id}`}
                className={`rounded-full border px-2 py-0.5 transition ${
                  t.team_id === team?.team_id
                    ? "border-primary bg-primary-muted text-primary"
                    : "border-border text-ink-muted hover:bg-surface-subtle"
                }`}
              >
                {t.name ?? "Project"} <span className="font-mono opacity-60">{t.role}</span>
              </Link>
            ))}
          </div>
        )}
      </header>

      {children}
    </div>
  );
}
