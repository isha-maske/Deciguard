import Link from "next/link";
import { serverApiFetch } from "@/lib/server-api";
import type { GraphView } from "../types";
import { Empty, NeedProject, PageHead, WithheldNotice } from "../ui";
import { GraphCanvas } from "./graph-view";

export const dynamic = "force-dynamic";

interface GraphPayload {
  graph: GraphView;
}

export default async function DecisionGraphPage({
  searchParams,
}: {
  searchParams: Promise<{ team_id?: string; focus?: string; depth?: string }>;
}) {
  const sp = await searchParams;
  const teamId = sp.team_id;
  if (!teamId) return <NeedProject what="Decision graph" />;

  const focus = sp.focus;
  const depth = sp.depth ?? "2";
  const qs = new URLSearchParams({ team_id: teamId });
  if (focus) {
    qs.set("decision_id", focus);
    qs.set("depth", depth);
  }

  const data = await serverApiFetch<GraphPayload>(`/api/web/decisions/graph?${qs}`, {
    redirectTo: `/decisions/graph?team_id=${teamId}`,
  });

  if (!data) {
    return (
      <main className="mx-auto max-w-3xl px-5 py-12">
        <PageHead title="Decision graph" />
        <Empty icon="◻">
          Nothing here for you — either the project has no readable decisions, or it does not
          exist for your account.
        </Empty>
      </main>
    );
  }

  const g = data.graph;

  return (
    // Wider than the reading pages: a canvas wants room, same as the mind-map view.
    <main className="mx-auto max-w-[1440px] px-5 py-7">
      <PageHead
        title="Decision graph"
        lede={
          <>
            Foundations on the left, consequences to the right. Each card carries what was
            chosen, how many options were rejected, who had the authority, and when — an
            edge appears only when <em>both</em> of its decisions are visible to you, so the
            graph cannot outline a decision the list hid.
          </>
        }
        right={
          focus ? (
            <Link
              href={`/decisions/graph?team_id=${teamId}`}
              className="rounded-lg border border-border bg-surface px-3 py-1.5 text-sm text-ink-soft transition hover:bg-surface-subtle"
            >
              Whole project
            </Link>
          ) : undefined
        }
      />

      {(g.withheld.rows > 0 || g.withheld.edges > 0 || g.withheld.fields.length > 0) && (
        <div className="mb-4">
          <WithheldNotice
            rows={g.withheld.rows}
            edges={g.withheld.edges}
            fields={g.withheld.fields}
          />
        </div>
      )}

      <GraphCanvas data={g} teamId={teamId} />
    </main>
  );
}
