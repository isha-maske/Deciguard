import { serverApiFetch } from "@/lib/server-api";
import type { DecisionView, WorkPayload } from "../types";
import { NeedProject } from "../ui";
import { TaskBoard } from "./board";

export const dynamic = "force-dynamic";

export default async function TasksPage({
  searchParams,
}: {
  searchParams: Promise<{ team_id?: string }>;
}) {
  const sp = await searchParams;
  const teamId = sp.team_id;
  if (!teamId) return <NeedProject what="Tasks" />;

  const q = `team_id=${encodeURIComponent(teamId)}`;
  const [work, decisions] = await Promise.all([
    serverApiFetch<WorkPayload>(`/api/web/work?${q}`, { redirectTo: `/decisions/tasks?${q}` }),
    // For the "caused by" selector, and to name the decision each card hangs
    // off. `include_superseded` matters: work outlives the decision that
    // caused it, and a task whose decision has since been reversed would
    // otherwise render as "a decision" — which is exactly the provenance the
    // card exists to show. Decisions the gate withheld are simply not here,
    // which is also why a task cannot be attached to one.
    serverApiFetch<{ decisions: DecisionView[] }>(
      `/api/web/decisions?${q}&limit=100&include_superseded=true`,
    ),
  ]);

  return (
    <TaskBoard
      teamId={teamId}
      initial={work}
      decisions={decisions?.decisions ?? []}
    />
  );
}
