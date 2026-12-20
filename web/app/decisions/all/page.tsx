import Link from "next/link";
import { serverApiFetch } from "@/lib/server-api";
import type { DecisionView } from "../types";
import {
  Card,
  Empty,
  NeedProject,
  PageHead,
  Pill,
  TierBadge,
  WithheldNotice,
} from "../ui";

export const dynamic = "force-dynamic";

interface ListPayload {
  decisions: DecisionView[];
}

function Row({ d, q }: { d: DecisionView; q: string }) {
  const withheld = d.fields_withheld ?? [];
  // The title itself can be withheld. A list row with no title is not an
  // error state — it is the gate working, and the row still tells you a
  // decision exists and when it was signed.
  const title = d.title ?? "Withheld — above your visibility tier";
  return (
    <li>
      <Link
        href={`/decisions/${d.id}?${q}`}
        className="block px-5 py-4 transition hover:bg-surface-muted"
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <h2
            className={`balance text-[15px] font-medium leading-snug ${
              d.title ? "text-ink" : "italic text-ink-faint"
            }`}
          >
            {title}
          </h2>
          <div className="flex shrink-0 items-center gap-1.5">
            {d.state === "superseded" && <Pill tone="muted">Superseded</Pill>}
            {d.authority_flag && <Pill tone="warn">Authority flag</Pill>}
            {d.tier_flag && <Pill tone="warn">Tier lowered</Pill>}
            {d.exposure_flag && <Pill tone="danger">Ungoverned copy</Pill>}
            <TierBadge tier={d.tier} small />
          </div>
        </div>

        {d.choice && (
          <p className="mt-1.5 line-clamp-2 text-sm leading-relaxed text-ink-muted">
            {d.choice}
          </p>
        )}

        <div className="nums mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-2xs text-ink-muted">
          <span>
            {new Date(d.signed_at).toLocaleDateString(undefined, {
              day: "numeric",
              month: "short",
              year: "numeric",
            })}
          </span>
          {d.signer_role && <span>signed by the {d.signer_role}</span>}
          {d.alternatives?.length ? (
            <span>
              {d.alternatives.length} alternative{d.alternatives.length === 1 ? "" : "s"}{" "}
              rejected
            </span>
          ) : null}
          {d.constraints?.length ? (
            <span>
              {d.constraints.length} constraint{d.constraints.length === 1 ? "" : "s"}
            </span>
          ) : null}
          {withheld.length > 0 && (
            <span className="font-medium text-warn">{withheld.length} field(s) withheld</span>
          )}
        </div>
      </Link>
    </li>
  );
}

export default async function DecisionsListPage({
  searchParams,
}: {
  searchParams: Promise<{ team_id?: string; superseded?: string }>;
}) {
  const sp = await searchParams;
  const teamId = sp.team_id;
  const includeSuperseded = sp.superseded === "1";
  if (!teamId) return <NeedProject what="Decisions" />;

  const q = `team_id=${encodeURIComponent(teamId)}`;
  const data = await serverApiFetch<ListPayload>(
    `/api/web/decisions?${q}&include_superseded=${includeSuperseded}&limit=100`,
    { redirectTo: `/decisions/all?${q}` },
  );

  const decisions = data?.decisions ?? [];
  const withheldFields = Array.from(new Set(decisions.flatMap((d) => d.fields_withheld ?? [])));

  return (
    <main className="mx-auto max-w-4xl px-5 py-7">
      <PageHead
        title="Decisions"
        lede="Every signed decision in this project, newest first, filtered to what your role may read."
        right={
          <Link
            href={`/decisions/all?${q}&superseded=${includeSuperseded ? "0" : "1"}`}
            className="rounded-lg border border-border bg-surface px-3 py-1.5 text-sm text-ink-soft transition hover:bg-surface-subtle"
          >
            {includeSuperseded ? "Hide superseded" : "Show superseded"}
          </Link>
        }
      />

      {withheldFields.length > 0 && (
        <div className="mb-4">
          <WithheldNotice fields={withheldFields} />
        </div>
      )}

      {data === null ? (
        <Empty icon="◻">
          This project has no decisions you can read — or no project with that id exists for
          you. The system does not distinguish the two on purpose.
        </Empty>
      ) : decisions.length === 0 ? (
        <Empty icon="☐">
          Nothing signed yet. Decisions arrive here once a proposal from the review queue has
          been signed by someone with the authority to sign it.
        </Empty>
      ) : (
        <Card className="overflow-hidden">
          <ul className="divide-y divide-border">
            {decisions.map((d) => (
              <Row key={d.id} d={d} q={q} />
            ))}
          </ul>
        </Card>
      )}
    </main>
  );
}
