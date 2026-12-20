import Link from "next/link";
import { redirect } from "next/navigation";
import { serverApiFetch } from "@/lib/server-api";
import {
  Avatar,
  Card,
  CardHead,
  Empty,
  PageHead,
  Pill,
  ProgressBar,
  StatTile,
  StatusSplit,
  TierBadge,
  WithheldNotice,
} from "./ui";
import {
  CAN_SIGN,
  COMMENT_KIND_LABEL,
  type Comment,
  type DecisionView,
  type GraphView,
  type WorkPayload,
} from "./types";

export const dynamic = "force-dynamic";

/**
 * The landing screen.
 *
 * Everything on it is computed over what the signed-in role may see, and the
 * page says so in three places rather than once — the lede, the scope label
 * under the progress bar, and the withheld banner. That is not redundancy for
 * its own sake. A dashboard is read at a glance by someone who did not open
 * it to think about access control, and a single caveat at the top is read
 * once on the first visit and never again. The number under the progress bar
 * is the one people quote in meetings, so the caveat lives next to it.
 */

interface WhoAmI {
  signed_in: boolean;
  teams?: { team_id: string; name: string | null; role: string }[];
}

function since(iso: string): string {
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 30) return `${days}d ago`;
  if (days < 365) return `${Math.floor(days / 30)}mo ago`;
  return `${Math.floor(days / 365)}y ago`;
}

export default async function DashboardPage({
  searchParams,
}: {
  searchParams: Promise<{ team_id?: string }>;
}) {
  const sp = await searchParams;
  let teamId = sp.team_id;

  // No project in the URL: send them to their first one rather than showing
  // a chooser. Somebody arriving from sign-in has exactly one thing they want
  // to see, and an interstitial asking which project when they are in one is
  // a step that teaches nothing.
  if (!teamId) {
    const me = await serverApiFetch<WhoAmI>("/api/web/demo/whoami", {
      redirectTo: "/decisions",
    });
    const first = me?.teams?.[0]?.team_id;
    if (first) redirect(`/decisions?team_id=${first}`);
    return (
      <main className="mx-auto max-w-3xl px-5 py-12">
        <PageHead title="Dashboard" />
        <Empty icon="◻">
          Your account is not a member of any project yet. Ask an owner to add you, or sign
          in as one of the seeded roles.
        </Empty>
      </main>
    );
  }

  const q = `team_id=${encodeURIComponent(teamId)}`;
  const back = `/decisions?${q}`;
  const [work, decisions, graph, feed, queue] = await Promise.all([
    serverApiFetch<WorkPayload>(`/api/web/work?${q}`, { redirectTo: back }),
    serverApiFetch<{ decisions: DecisionView[] }>(`/api/web/decisions?${q}&limit=100`, {
      redirectTo: back,
    }),
    serverApiFetch<{ graph: GraphView }>(`/api/web/decisions/graph?${q}`, { redirectTo: back }),
    serverApiFetch<{ comments: Comment[] }>(`/api/web/comments?${q}&limit=6`, {
      redirectTo: back,
    }),
    serverApiFetch<{ candidates: unknown[] }>(`/api/web/decisions/queue?${q}`, {
      redirectTo: back,
    }),
  ]);

  if (!work && !decisions) {
    return (
      <main className="mx-auto max-w-3xl px-5 py-12">
        <PageHead title="Dashboard" />
        <Empty icon="◻">
          Nothing here for you. Either this project has nothing your role may read, or it
          does not exist for your account — the system answers both the same way, on purpose.
        </Empty>
      </main>
    );
  }

  const role = work?.role ?? graph?.graph.role ?? "—";
  const ceiling = work?.tier_ceiling ?? graph?.graph.tier_ceiling ?? "client";
  const progress = work?.progress;
  const open = progress ? progress.items - (progress.by_status.done ?? 0) : 0;
  const drafts = queue?.candidates?.length ?? 0;
  const g = graph?.graph;
  const withheldRows = g?.withheld.rows ?? 0;
  const recent = decisions?.decisions ?? [];
  const comments = feed?.comments ?? [];

  return (
    <main className="mx-auto max-w-[1280px] px-5 py-7">
      <PageHead
        title="Project dashboard"
        lede={
          <>
            Reading as <span className="font-medium text-ink-soft">{role}</span>, ceiling{" "}
            <span className="font-medium text-ink-soft">{ceiling}</span>. Every number below
            is counted over what that role may see — not over the project.
          </>
        }
        right={
          <>
            <Link
              href={`/decisions/graph?${q}`}
              className="rounded-lg border border-border bg-surface px-3 py-1.5 text-sm text-ink-soft transition hover:bg-surface-subtle"
            >
              Open graph
            </Link>
            {CAN_SIGN.has(role) && drafts > 0 && (
              <Link
                href={`/decisions/review?${q}`}
                className="rounded-lg bg-primary px-3 py-1.5 text-sm font-medium text-ink-inverse transition hover:bg-primary-hover"
              >
                Review {drafts} draft{drafts === 1 ? "" : "s"}
              </Link>
            )}
          </>
        }
      />

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatTile
          label="Decisions"
          value={recent.length}
          foot={
            g
              ? `${g.edges.length} link${g.edges.length === 1 ? "" : "s"} · ${g.constraints.length} constraint${g.constraints.length === 1 ? "" : "s"}`
              : undefined
          }
        />
        <StatTile
          label="Open tasks"
          value={open}
          foot={progress ? `${progress.items} visible in total` : "no tasks visible"}
        />
        <StatTile
          label="Progress"
          value={`${progress?.percent_done ?? 0}%`}
          foot="weighted by effort, over visible work"
          tone="accent"
        />
        <StatTile
          label="Withheld"
          value={withheldRows + (work?.items_withheld ?? 0)}
          foot={
            withheldRows + (work?.items_withheld ?? 0) > 0
              ? `${withheldRows} decisions · ${work?.items_withheld ?? 0} tasks`
              : "nothing above your tier"
          }
          tone={withheldRows + (work?.items_withheld ?? 0) > 0 ? "warn" : "default"}
        />
      </div>

      {(withheldRows > 0 || (work?.items_withheld ?? 0) > 0 || (g?.withheld.edges ?? 0) > 0) && (
        <div className="mt-4">
          <WithheldNotice
            rows={withheldRows}
            edges={g?.withheld.edges}
            items={work?.items_withheld}
            fields={g?.withheld.fields}
          />
        </div>
      )}

      <div className="mt-5 grid items-start gap-5 lg:grid-cols-3">
        {/* ------------------------------------------------------- the team */}
        <Card className="lg:col-span-2">
          <CardHead
            title="Who is carrying what"
            hint={
              work?.per_person_visible
                ? "Progress is weighted by effort, so a migration outweighs a typo fix. Decision activity sits beside it: completing work and deciding what the work should be are different contributions."
                : "Your role sees the project total and not a per-person breakdown. Who is doing what inside the team is internal information, even when each individual task is client-visible."
            }
            right={
              <Link
                href={`/decisions/tasks?${q}`}
                className="text-xs font-medium text-primary hover:underline"
              >
                Task board →
              </Link>
            }
          />
          <div className="p-5">
            {progress && progress.items > 0 ? (
              <>
                <div className="grid gap-5 sm:grid-cols-2">
                  <div>
                    <div className="mb-1.5 text-2xs font-semibold uppercase tracking-wider text-ink-muted">
                      Project
                    </div>
                    <ProgressBar
                      done={progress.effort_done}
                      total={progress.effort_total}
                      scope={`of ${progress.effort_total} effort you can see`}
                    />
                  </div>
                  <div>
                    <div className="mb-1.5 text-2xs font-semibold uppercase tracking-wider text-ink-muted">
                      By status
                    </div>
                    <StatusSplit by={progress.by_status} />
                  </div>
                </div>

                {work?.per_person_visible ? (
                  <ul className="mt-6 divide-y divide-border border-t border-border">
                    {work.people.map((p) => {
                      const act = work.activity.find((a) => a.tenant_id === p.tenant_id);
                      return (
                        <li
                          key={p.tenant_id ?? "unassigned"}
                          className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3"
                        >
                          <Avatar name={p.name} id={p.tenant_id} />
                          <div className="min-w-[9rem] flex-1">
                            <div className="text-sm font-medium text-ink">{p.name}</div>
                            <div className="nums text-2xs text-ink-muted">
                              {p.open} open · {p.items} total
                            </div>
                          </div>
                          <div className="w-40 shrink-0">
                            <ProgressBar
                              done={p.effort_done}
                              total={p.effort_total}
                              size="sm"
                            />
                          </div>
                          <div className="flex w-44 shrink-0 flex-wrap gap-1">
                            {act?.signed ? <Pill tone="ok">{act.signed} signed</Pill> : null}
                            {act?.proposed ? (
                              <Pill tone="accent">{act.proposed} proposed</Pill>
                            ) : null}
                            {act?.waiting ? (
                              <Pill tone="warn">{act.waiting} awaiting review</Pill>
                            ) : null}
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                ) : (
                  <p className="mt-5 rounded-lg border border-dashed border-border-strong bg-surface-muted px-4 py-3 text-xs leading-relaxed text-ink-muted">
                    A named breakdown needs an <strong>internal</strong> ceiling. The same
                    rule that removes restricted decisions removes the per-person table:
                    aggregate facts about a project may be shared outward, facts attached to
                    one identifiable person may not.
                  </p>
                )}
              </>
            ) : (
              <Empty icon="☐">
                No tasks you can see yet. Tasks are created against a decision once it is
                signed, so the record says not just what was decided but what it cost.
              </Empty>
            )}
          </div>
        </Card>

        {/* ------------------------------------------------------- activity */}
        <div className="space-y-5">
          <Card>
            <CardHead
              title="Latest decisions"
              right={
                <Link
                  href={`/decisions/all?${q}`}
                  className="text-xs font-medium text-primary hover:underline"
                >
                  All →
                </Link>
              }
            />
            {recent.length ? (
              <ul className="divide-y divide-border">
                {recent.slice(0, 5).map((d) => (
                  <li key={d.id}>
                    <Link
                      href={`/decisions/${d.id}?${q}`}
                      className="block px-5 py-3 transition hover:bg-surface-muted"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <span
                          className={`balance text-sm font-medium ${
                            d.title ? "text-ink" : "italic text-ink-faint"
                          }`}
                        >
                          {d.title ?? "Withheld — above your tier"}
                        </span>
                        <TierBadge tier={d.tier} small />
                      </div>
                      <div className="nums mt-1 flex flex-wrap gap-x-3 text-2xs text-ink-muted">
                        <span>{since(d.signed_at)}</span>
                        {d.signer_role && <span>signed by the {d.signer_role}</span>}
                        {d.state === "superseded" && (
                          <span className="text-ink-faint">superseded</span>
                        )}
                      </div>
                    </Link>
                  </li>
                ))}
              </ul>
            ) : (
              <div className="p-5">
                <Empty>Nothing signed that you can read.</Empty>
              </div>
            )}
          </Card>

          <Card>
            <CardHead
              title="Discussion"
              hint="Questions and suggestions on decisions, including from clients."
            />
            {comments.length ? (
              <ul className="divide-y divide-border">
                {comments.map((c) => (
                  <li key={c.id} className="px-5 py-3">
                    <Link
                      href={`/decisions/${c.decision_id}?${q}#discussion`}
                      className="block"
                    >
                      <div className="flex flex-wrap items-center gap-1.5 text-2xs text-ink-muted">
                        <Pill tone={c.kind === "suggestion" ? "accent" : "neutral"}>
                          {COMMENT_KIND_LABEL[c.kind]}
                        </Pill>
                        <span className="font-medium text-ink-soft">
                          {c.author_name ?? "Someone"}
                        </span>
                        <span className="font-mono opacity-70">{c.author_role}</span>
                        <span>· {since(c.created_at)}</span>
                      </div>
                      <p className="mt-1 line-clamp-2 text-sm leading-snug text-ink-soft">
                        {c.body}
                      </p>
                      <p className="mt-0.5 truncate text-2xs text-ink-faint">
                        on {c.decision_title ?? "a decision"}
                      </p>
                    </Link>
                  </li>
                ))}
              </ul>
            ) : (
              <div className="p-5">
                <Empty>
                  No discussion yet. Anyone who can read a decision can comment on it — a
                  client included.
                </Empty>
              </div>
            )}
          </Card>
        </div>
      </div>
    </main>
  );
}
