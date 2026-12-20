import Link from "next/link";
import { notFound } from "next/navigation";
import { serverApiFetch } from "@/lib/server-api";
import type {
  Comment,
  DecisionView,
  GraphView,
  MemoryLink,
  WorkPayload,
} from "../types";
import { EDGE_LABEL, ROLE_CEILING } from "../types";
import {
  Avatar,
  Card,
  CardHead,
  Field,
  Pill,
  ProgressBar,
  StatusChip,
  TierBadge,
  WithheldNotice,
} from "../ui";
import { Discussion } from "./discussion";

export const dynamic = "force-dynamic";

interface GetPayload {
  decision: DecisionView;
}
interface GraphPayload {
  graph: GraphView;
}
interface MemoriesPayload {
  memories: MemoryLink[];
}
interface CommentsPayload {
  comments: Comment[];
}

function withheldSet(d: DecisionView): Set<string> {
  return new Set(d.fields_withheld ?? []);
}

export default async function DecisionDetailPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ team_id?: string }>;
}) {
  const { id } = await params;
  const { team_id: teamId } = await searchParams;
  if (!teamId) notFound();

  const q = `team_id=${encodeURIComponent(teamId)}`;
  const eid = encodeURIComponent(id);
  const back = `/decisions/${id}?${q}`;
  const [got, neighbourhood, linkedMemories, thread, work] = await Promise.all([
    serverApiFetch<GetPayload>(`/api/web/decisions/${eid}?${q}`, { redirectTo: back }),
    serverApiFetch<GraphPayload>(
      `/api/web/decisions/graph?${q}&decision_id=${eid}&depth=1`,
      { redirectTo: back },
    ),
    serverApiFetch<MemoriesPayload>(`/api/web/decisions/memories?${q}&decision_id=${eid}`, {
      redirectTo: back,
    }),
    serverApiFetch<CommentsPayload>(`/api/web/comments?${q}&decision_id=${eid}`, {
      redirectTo: back,
    }),
    serverApiFetch<WorkPayload>(`/api/web/work?${q}&decision_id=${eid}`, { redirectTo: back }),
  ]);

  if (!got) notFound();
  const d = got.decision;
  const hidden = withheldSet(d);
  const graph = neighbourhood?.graph;
  const role = work?.role ?? graph?.role ?? "";
  const ceiling = work?.tier_ceiling ?? graph?.tier_ceiling ?? ROLE_CEILING[role] ?? "client";
  const byId = new Map((graph?.nodes ?? []).map((n) => [n.id, n]));
  const related = (graph?.edges ?? []).filter((e) => e.from === id || e.to === id);
  const tasks = work?.items ?? [];
  const taskDone = tasks.filter((t) => t.status === "done").reduce((a, t) => a + t.effort, 0);
  const taskTotal = tasks.reduce((a, t) => a + t.effort, 0);

  return (
    <main className="mx-auto max-w-5xl px-5 py-7">
      <nav className="mb-4 flex items-center justify-between text-sm">
        <Link href={`/decisions/all?${q}`} className="text-ink-muted hover:text-ink">
          ← All decisions
        </Link>
        <Link
          href={`/decisions/graph?${q}&focus=${id}`}
          className="text-ink-muted hover:text-ink"
        >
          See in graph →
        </Link>
      </nav>

      <header className="mb-6">
        <div className="mb-2.5 flex flex-wrap items-center gap-2">
          <TierBadge tier={d.tier} />
          {d.state === "superseded" && <Pill tone="muted">Superseded</Pill>}
          {d.authority_flag && <Pill tone="warn">Signed beyond authority</Pill>}
          {d.tier_flag && <Pill tone="warn">Tier lowered at review</Pill>}
          {d.exposure_flag && <Pill tone="danger">Ungoverned copy exists</Pill>}
        </div>
        <h1
          className={`balance text-[28px] font-semibold leading-tight tracking-tight ${
            d.title ? "text-ink" : "italic text-ink-faint"
          }`}
        >
          {d.title ?? "Title withheld — above your visibility tier"}
        </h1>
      </header>

      {hidden.size > 0 && (
        <div className="mb-5">
          <WithheldNotice fields={Array.from(hidden)} />
        </div>
      )}

      {d.superseded_by && (
        <div className="mb-5 rounded-xl border border-border-strong bg-surface-subtle px-4 py-3 text-sm text-ink-soft">
          This decision has been replaced.{" "}
          <Link
            href={`/decisions/${d.superseded_by}?${q}`}
            className="font-medium text-primary underline"
          >
            Read the one that replaced it
          </Link>
          . It is kept because the reasoning behind a reversed decision is usually the reason
          the reversal was right.
        </div>
      )}

      <div className="grid gap-5 lg:grid-cols-3">
        <div className="space-y-5 lg:col-span-2">
          {/* ------------------------------------------- chosen vs rejected */}
          <Card>
            <CardHead
              title="The decision"
              hint="What was committed to, and what was turned down to get there. The rejected options are the part that stops a future reader re-opening a settled question."
            />
            <div className="space-y-5 p-5">
              <Field label="Chosen" withheld={hidden.has("choice")}>
                <p className="whitespace-pre-wrap rounded-lg border border-ok/30 bg-ok-muted/50 px-4 py-3 text-[15px] leading-relaxed text-ink">
                  {d.choice}
                </p>
              </Field>

              <Field label="Alternatives rejected" withheld={hidden.has("alternatives")}>
                {d.alternatives?.length ? (
                  <ul className="space-y-2">
                    {d.alternatives.map((a, i) => (
                      <li
                        key={i}
                        className="flex gap-2.5 rounded-lg border border-border bg-surface-muted px-4 py-2.5"
                      >
                        <span aria-hidden className="select-none text-ink-faint">
                          ✕
                        </span>
                        <span className="text-ink-muted">{a}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <span className="italic text-ink-faint">
                    None recorded — the choice was made without a stated alternative.
                  </span>
                )}
              </Field>

              <Field label="Reasoning" withheld={hidden.has("reasoning")}>
                <p className="whitespace-pre-wrap">
                  {d.reasoning || <span className="italic text-ink-faint">None recorded.</span>}
                </p>
              </Field>

              <Field label="Constraints that narrowed it" withheld={hidden.has("constraints")}>
                {d.constraints?.length ? (
                  <ul className="flex flex-wrap gap-2">
                    {d.constraints.map((c, i) => (
                      <li key={i}>
                        <Pill>{c}</Pill>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <span className="italic text-ink-faint">None recorded.</span>
                )}
              </Field>
            </div>
          </Card>

          {/* ------------------------------------------------------ evidence */}
          {/*
            Evidence is deliberately verbose. It is the part that makes every
            claim above checkable: each span names the conversation, the turn
            and the hash of that turn, so anyone holding the retained
            transcript can confirm the quote rather than trusting the summary.
          */}
          <Card>
            <CardHead
              title="Evidence"
              hint="Verbatim from the conversation this was extracted from, checked against the retained turn at the moment it was proposed."
            />
            <div className="p-5">
              {hidden.has("evidence") ? (
                <Field label="Evidence" withheld />
              ) : d.evidence?.length ? (
                <ul className="space-y-3">
                  {d.evidence.map((e, i) => (
                    <li key={i} className="rounded-lg border border-border bg-surface-muted p-4">
                      <blockquote className="border-l-2 border-border-strong pl-3 text-sm italic leading-relaxed text-ink-soft">
                        “{e.quote}”
                      </blockquote>
                      <div className="mt-2.5 font-mono text-2xs text-ink-faint">
                        {e.conversation_id} · turn {e.turn_index} · {e.turn_hash.slice(0, 12)}…
                      </div>
                    </li>
                  ))}
                </ul>
              ) : (
                <span className="text-sm italic text-ink-faint">None.</span>
              )}
            </div>
          </Card>

          {/* ---------------------------------------------------- discussion */}
          <div id="discussion">
            <Discussion
              teamId={teamId}
              decisionId={id}
              initial={thread?.comments ?? []}
              ceiling={ceiling}
              decisionTier={d.tier}
            />
          </div>
        </div>

        {/* ------------------------------------------------------- sidebar */}
        <aside className="space-y-5">
          <Card>
            <CardHead title="Provenance" />
            <dl className="space-y-3 p-5 text-sm">
              <div>
                <dt className="text-2xs font-semibold uppercase tracking-wider text-ink-muted">
                  Decided
                </dt>
                <dd className="nums mt-0.5 text-ink">
                  {new Date(d.signed_at).toLocaleString(undefined, {
                    day: "numeric",
                    month: "long",
                    year: "numeric",
                    hour: "2-digit",
                    minute: "2-digit",
                  })}
                </dd>
              </div>
              <div>
                <dt className="text-2xs font-semibold uppercase tracking-wider text-ink-muted">
                  Authority
                </dt>
                <dd className="mt-0.5">
                  <span className="rounded border border-border bg-surface-subtle px-1.5 py-0.5 font-mono text-xs text-ink-soft">
                    {d.signer_role ?? "—"}
                  </span>
                </dd>
              </div>
              {d.signed_by && (
                <div>
                  <dt className="text-2xs font-semibold uppercase tracking-wider text-ink-muted">
                    Reviewed &amp; signed by
                  </dt>
                  <dd className="mt-1 flex items-center gap-2">
                    <Avatar name={d.signed_by_name} id={d.signed_by} />
                    <span className="truncate text-ink">
                      {d.signed_by_name ?? `${d.signed_by.slice(0, 8)}…`}
                    </span>
                  </dd>
                </div>
              )}
              {d.proposed_by && (
                <div>
                  <dt className="text-2xs font-semibold uppercase tracking-wider text-ink-muted">
                    Proposed by
                  </dt>
                  <dd className="mt-1 flex items-center gap-2">
                    <Avatar name={d.proposed_by_name} id={d.proposed_by} />
                    <span className="truncate text-ink-soft">
                      {d.proposed_by_name ?? `${d.proposed_by.slice(0, 8)}…`}
                    </span>
                  </dd>
                </div>
              )}
              {d.blast_radius !== undefined && (
                <div>
                  <dt className="text-2xs font-semibold uppercase tracking-wider text-ink-muted">
                    Blast radius
                  </dt>
                  <dd className="nums mt-0.5 text-ink">{d.blast_radius}</dd>
                </div>
              )}
              {!d.signed_by && (
                <p className="rounded-lg border border-dashed border-border-strong bg-surface-muted px-3 py-2 text-2xs leading-relaxed text-ink-muted">
                  Your role sees the authority that signed this, not the individual. Which
                  named person argued for what is the team&rsquo;s own business.
                </p>
              )}
            </dl>
          </Card>

          {tasks.length > 0 && (
            <Card>
              <CardHead
                title="What it required"
                hint="Work created because of this decision."
                right={
                  <Link
                    href={`/decisions/tasks?${q}`}
                    className="text-xs font-medium text-primary hover:underline"
                  >
                    Board →
                  </Link>
                }
              />
              <div className="space-y-3 p-5">
                <ProgressBar
                  done={taskDone}
                  total={taskTotal}
                  scope={`${tasks.length} task${tasks.length === 1 ? "" : "s"}`}
                  size="sm"
                />
                <ul className="space-y-2 pt-1">
                  {tasks.map((t) => (
                    <li key={t.id} className="flex items-start gap-2 text-sm">
                      <StatusChip status={t.status} />
                      <span className="min-w-0 flex-1 leading-snug text-ink-soft">
                        {t.title}
                      </span>
                      <Avatar name={t.assignee_name} id={t.assignee} />
                    </li>
                  ))}
                </ul>
              </div>
            </Card>
          )}

          {related.length > 0 && (
            <Card>
              <CardHead title="Related decisions" />
              <ul className="space-y-2.5 p-5 text-sm">
                {related.map((e) => {
                  const otherId = e.from === id ? e.to : e.from;
                  const other = byId.get(otherId);
                  const phrase =
                    e.from === id ? EDGE_LABEL[e.kind] : `is ${EDGE_LABEL[e.kind]} by`;
                  return (
                    <li key={e.id} className="leading-snug">
                      <span className="text-ink-muted">This decision {phrase} </span>
                      <Link
                        href={`/decisions/${otherId}?${q}`}
                        className="font-medium text-primary hover:underline"
                      >
                        {other?.title ?? "a decision you may not read"}
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </Card>
          )}

          {(linkedMemories?.memories?.length ?? 0) > 0 && (
            <Card>
              <CardHead
                title="Memories"
                hint="The ungoverned store this decision touches."
              />
              <ul className="space-y-3 p-5">
                {linkedMemories!.memories.map((m) => (
                  <li
                    key={m.memory_id}
                    className="rounded-lg border border-border bg-surface-muted p-3 text-sm"
                  >
                    <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
                      <Pill tone={m.kind === "records" ? "warn" : "neutral"}>
                        {m.kind === "records" ? "states this decision" : "informed it"}
                      </Pill>
                      <Pill tone="muted">visible to: {m.visibility_at_link}</Pill>
                      {m.unavailable && <Pill tone="muted">no longer available</Pill>}
                    </div>
                    <p className="leading-relaxed text-ink-soft">
                      {m.excerpt ?? (
                        <span className="italic text-ink-faint">
                          The memory is gone, or is not one you can read. The link is kept
                          either way — provenance has to outlive what it points at, or a
                          decision quietly becomes better-evidenced than it was when signed.
                        </span>
                      )}
                    </p>
                  </li>
                ))}
              </ul>
            </Card>
          )}

          {d.exposure_flag && (
            <Card className="border-danger/30">
              <CardHead title="Exposure" />
              <div className="p-5 text-sm text-danger">
                <p className="leading-relaxed">
                  {(d.exposure_detail?.reason as string) ??
                    "A team-visible memory states this decision."}
                </p>
                <p className="mt-2 text-xs leading-relaxed text-danger/80">
                  Recorded at signing, not enforced. The memory store has no visibility tier,
                  so this decision has an ungoverned copy the gate cannot filter. Narrowing or
                  deleting that memory is the only fix; the flag exists so the gap is on the
                  record rather than discovered later.
                </p>
              </div>
            </Card>
          )}

          {d.authority_flag && d.authority_detail && (
            <Card className="border-warn/30">
              <CardHead title="Authority" />
              <div className="p-5">
                <pre className="overflow-x-auto rounded-lg border border-warn/30 bg-warn-muted p-3 text-2xs text-warn">
                  {JSON.stringify(d.authority_detail, null, 2)}
                </pre>
                <p className="mt-2 text-2xs leading-relaxed text-ink-muted">
                  Advisory. The flag records that the signer&rsquo;s authority did not cover
                  this blast radius; it never blocked the signature, because a system that
                  refuses a signature at the moment it is needed gets routed around.
                </p>
              </div>
            </Card>
          )}
        </aside>
      </div>
    </main>
  );
}
