import Link from "next/link";
import { serverApiFetch } from "@/lib/server-api";
import type { DecisionView } from "../types";
import { Card, Empty, NeedProject, PageHead, Pill } from "../ui";

export const dynamic = "force-dynamic";

interface MemoryRow {
  id: string;
  content: string;
  type: string;
  visibility: string;
  created_at: string;
}
interface MemoriesPayload {
  results: MemoryRow[];
}
interface GovernedPayload {
  decisions: DecisionView[];
}

/**
 * The memory store, shown beside the governed one on purpose.
 *
 * Everything else in this app is behind the Hard Gate. This page is not, and
 * that is the point of putting it here: `memories` has no visibility tier.
 * Its row-level security is team membership, so a team-visible memory is
 * readable by every role in the project — the viewer, the vendor, the
 * customer — while a `restricted` decision saying the same sentence is not.
 *
 * Two stores, one sentence, opposite outcomes. Hiding that behind a tab
 * nobody opens would make the governance story look tidier than it is.
 */
export default async function MemoriesPage({
  searchParams,
}: {
  searchParams: Promise<{ team_id?: string }>;
}) {
  const sp = await searchParams;
  const teamId = sp.team_id;

  if (!teamId) return <NeedProject what="Memories" />;

  const [mem, governed] = await Promise.all([
    // No team filter on this endpoint: `memory.list` is scoped by the
    // caller's tenant and the memories RLS policy, not by a project id. That
    // asymmetry with the decision side is itself part of what this page shows.
    serverApiFetch<MemoriesPayload>("/api/web/memories?limit=50", {
      redirectTo: `/decisions/memories?team_id=${teamId}`,
    }),
    serverApiFetch<GovernedPayload>(
      `/api/web/decisions?team_id=${encodeURIComponent(teamId)}&limit=100`,
      { redirectTo: `/decisions/memories?team_id=${teamId}` },
    ),
  ]);

  const rows = mem?.results ?? [];
  const teamWide = rows.filter((m) => m.visibility === "team").length;
  const governedCount = governed?.decisions?.length ?? 0;

  return (
    <main className="mx-auto max-w-4xl px-5 py-7">
      <PageHead
        title="Memories"
        lede="The ungoverned store, shown next to the governed one so the difference is visible rather than implied."
      />

      <section className="mb-6 rounded-xl border border-warn/30 bg-warn-muted p-4 text-sm text-ink">
        <p className="font-medium">These rows carry no visibility tier.</p>
        <p className="mt-1 text-ink-muted">
          A memory marked <span className="font-mono text-xs">team</span> is readable by{" "}
          <strong>every member of this project</strong> whatever their role — including
          roles that may not read a <span className="font-mono text-xs">restricted</span>{" "}
          decision. Of the {rows.length} memories here, <strong>{teamWide}</strong>{" "}
          {teamWide === 1 ? "is" : "are"} team-visible. The{" "}
          <Link href={`/decisions/all?team_id=${teamId}`} className="text-primary hover:underline">
            {governedCount} decisions
          </Link>{" "}
          next door are each filtered to your role before they reach you.
        </p>
        <p className="mt-2 text-ink-muted">
          That gap is why signing a decision checks whether a memory already states it,
          and records an exposure flag when one does. It is reported, not closed — the
          memory store would need a tier of its own for that.
        </p>
      </section>

      {mem === null ? (
        <Empty icon="◻">
          No memories readable here — or this project does not exist for your account.
        </Empty>
      ) : rows.length === 0 ? (
        <Empty icon="☐">
          Nothing stored yet. Memories arrive when an AI client calls{" "}
          <span className="font-mono text-xs">memory.write</span>, or from the seed script.
        </Empty>
      ) : (
        <Card className="overflow-hidden">
        <ul className="divide-y divide-border">
          {rows.map((m) => (
            <li key={m.id} className="p-4">
              <div className="mb-1.5 flex flex-wrap items-center gap-2">
                <Pill tone="muted">{m.type}</Pill>
                <Pill tone={m.visibility === "team" ? "warn" : "neutral"}>
                  visible to: {m.visibility}
                </Pill>
                {m.created_at && (
                  <span className="text-xs text-ink-faint">
                    {new Date(m.created_at).toLocaleDateString()}
                  </span>
                )}
              </div>
              <p className="text-sm leading-relaxed text-ink">{m.content}</p>
            </li>
          ))}
        </ul>
        </Card>
      )}
    </main>
  );
}
