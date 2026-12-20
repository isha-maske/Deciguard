import { serverApiFetch } from "@/lib/server-api";
import type { CandidateView } from "../types";
import { Empty, NeedProject, PageHead } from "../ui";
import { ReviewQueue } from "./review-client";

export const dynamic = "force-dynamic";

interface QueuePayload {
  candidates: CandidateView[];
  viewer_may_sign: boolean;
  role: string;
}

export default async function ReviewPage({
  searchParams,
}: {
  searchParams: Promise<{ team_id?: string }>;
}) {
  const sp = await searchParams;
  const teamId = sp.team_id;
  if (!teamId) return <NeedProject what="Review queue" />;

  const data = await serverApiFetch<QueuePayload>(
    `/api/web/decisions/queue?team_id=${encodeURIComponent(teamId)}&limit=50`,
    { redirectTo: `/decisions/review?team_id=${teamId}` },
  );

  if (!data) {
    return (
      <main className="mx-auto max-w-3xl px-5 py-12">
        <PageHead title="Review queue" />
        <Empty icon="◻">No project with that id exists for your account.</Empty>
      </main>
    );
  }

  return (
    <main className="mx-auto max-w-3xl px-5 py-7">
      <PageHead
        title="Review queue"
        lede={
          data.viewer_may_sign
            ? "Drafts waiting for a signature. Nothing here is a record yet — a proposal becomes a decision at the moment someone with the authority signs it, and not before."
            : `You are a ${data.role} in this project, so you see your own proposals. Signing needs owner or admin rights.`
        }
      />

      <ReviewQueue
        candidates={data.candidates}
        teamId={teamId}
        canSign={data.viewer_may_sign}
      />
    </main>
  );
}
