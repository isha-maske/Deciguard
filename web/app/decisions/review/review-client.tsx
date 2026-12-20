"use client";

/**
 * The review queue: where a draft becomes a record, or doesn't.
 *
 * Two things this screen is careful about.
 *
 * It shows the **evidence** beside every extracted claim, not behind a
 * disclosure triangle. The reviewer's job is not to decide whether the summary
 * reads well — it is to check the summary against what was actually said, and
 * a reviewer who has to click to see the quote will stop clicking by the
 * fourth decision. The server has already verified each quote is really in the
 * retained turn; what no server can check is whether the quote *means* what
 * the extraction says it means, and that is precisely the judgement being
 * asked for here.
 *
 * It makes **lowering the tier** visibly deliberate. Raising a tier is safe
 * and silent. Lowering one — making a decision more widely visible than it was
 * proposed to be — is the move that leaks, so it is flagged on the record when
 * signed, and the control says so before the click rather than after.
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { apiPost } from "@/lib/post";
import { useState, useTransition } from "react";
import type { CandidateView, Tier } from "../types";
import { TIER_LABEL } from "../types";
import { Pill } from "../ui";

const TIERS: Tier[] = ["client", "internal", "restricted"];
const RANK: Record<Tier, number> = { client: 0, internal: 1, restricted: 2 };

const post = (path: string, body: unknown) =>
  apiPost(path, body).then((r) => ({ ok: r.ok, message: r.message }));

function CandidateCard({
  c,
  teamId,
  canSign,
}: {
  c: CandidateView;
  teamId: string;
  canSign: boolean;
}) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const [tier, setTier] = useState<Tier>(c.chosen_tier ?? c.proposed_tier);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const lowering = RANK[tier] < RANK[c.proposed_tier];
  // Memories the proposal says already STATE this decision. `memories` has no
  // visibility tier — a team-visible one is readable by every role in the
  // project — so marking the decision internal or restricted does not make
  // the copy go away. Shown live against the tier dropdown, because the
  // moment the reviewer is choosing the tier is the only moment this is
  // still actionable. The authoritative verdict is recomputed server-side
  // at signing and written onto the record.
  const restating = (c.memory_ids ?? []).filter((m) => m.kind === "records");
  const exposed = restating.length > 0 && RANK[tier] > RANK.client;
  const underReview = c.state === "under_review";

  const run = async (fn: () => Promise<{ ok: boolean; message: string }>) => {
    setBusy(true);
    setError(null);
    const res = await fn();
    setBusy(false);
    if (!res.ok) {
      setError(res.message);
      return;
    }
    startTransition(() => router.refresh());
  };

  const open = () =>
    run(() =>
      post("/api/web/decisions/review", {
        candidate_id: c.id,
        action: "open",
        chosen_tier: tier,
      }),
    );

  const reject = () =>
    run(() =>
      post("/api/web/decisions/review", {
        candidate_id: c.id,
        action: "reject",
        reason: reason || "No reason given",
      }),
    );

  const sign = () =>
    run(() => post("/api/web/decisions/sign", { candidate_id: c.id }));

  const working = busy || pending;

  return (
    <li className="rounded-lg border border-border bg-surface p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h2 className="text-base font-medium text-ink">{c.title}</h2>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <Pill tone={c.proposer_kind === "agent" ? "warn" : "neutral"}>
            {c.proposer_kind === "agent" ? "Proposed by an agent" : "Proposed by a person"}
          </Pill>
          <Pill tone="muted">{c.state.replace("_", " ")}</Pill>
          {c.expired && <Pill tone="warn">Expired</Pill>}
        </div>
      </div>

      <p className="mt-2 text-sm text-ink-soft">{c.choice}</p>

      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <div>
          <div className="text-xs font-medium uppercase tracking-wide text-ink-muted">
            Alternatives
          </div>
          {c.alternatives.length ? (
            <ul className="mt-1 list-disc pl-5 text-sm text-ink-soft">
              {c.alternatives.map((a, i) => (
                <li key={i}>{a}</li>
              ))}
            </ul>
          ) : (
            <p className="mt-1 text-sm italic text-ink-muted">None recorded.</p>
          )}
        </div>
        <div>
          <div className="text-xs font-medium uppercase tracking-wide text-ink-muted">
            Constraints
          </div>
          {c.constraints.length ? (
            <ul className="mt-1 flex flex-wrap gap-1.5">
              {c.constraints.map((x, i) => (
                <li key={i}>
                  <Pill>{x}</Pill>
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-1 text-sm italic text-ink-muted">None recorded.</p>
          )}
        </div>
      </div>

      {c.reasoning && (
        <div className="mt-3">
          <div className="text-xs font-medium uppercase tracking-wide text-ink-muted">
            Reasoning
          </div>
          <p className="mt-1 whitespace-pre-wrap text-sm text-ink-soft">{c.reasoning}</p>
        </div>
      )}

      <div className="mt-3">
        <div className="text-xs font-medium uppercase tracking-wide text-ink-muted">
          Evidence — check the claims above against these
        </div>
        <ul className="mt-1 space-y-2">
          {c.evidence.map((e, i) => (
            <li key={i} className="rounded-lg border border-border bg-surface-muted p-2.5">
              <blockquote className="border-l-2 border-border-strong pl-3 text-sm text-ink-soft">
                “{e.quote}”
              </blockquote>
              <div className="mt-1 font-mono text-[11px] text-ink-muted">
                {e.conversation_id} · turn {e.turn_index} · verified against the retained
                transcript
              </div>
            </li>
          ))}
        </ul>
      </div>

      {c.supersedes_decision_id && (
        <p className="mt-3 rounded-lg border border-border bg-surface-muted px-3 py-2 text-xs text-ink-soft">
          This replaces an existing decision.{" "}
          <Link
            href={`/decisions/${c.supersedes_decision_id}?team_id=${teamId}`}
            className="font-medium underline"
            target="_blank"
          >
            Read the one it replaces
          </Link>{" "}
          before signing — a reversal is only as good as the understanding of what is being
          reversed.
        </p>
      )}

      {c.links.length > 0 && (
        <p className="mt-3 text-xs text-ink-soft">
          <span className="font-medium">Proposed links:</span>{" "}
          {c.links.map((l) => `${l.kind} → ${l.decision_id.slice(0, 8)}`).join(", ")}. These
          are created by your signature, not by the proposal.
        </p>
      )}

      {canSign && !c.expired && (
        <div className="mt-4 border-t border-border pt-4">
          <div className="flex flex-wrap items-end gap-3">
            <label className="text-sm">
              <span className="mb-1 block text-xs font-medium uppercase tracking-wide text-ink-muted">
                Visibility
              </span>
              <select
                value={tier}
                onChange={(e) => setTier(e.target.value as Tier)}
                disabled={working}
                className="rounded-lg border border-border-strong px-2 py-1.5 text-sm"
              >
                {TIERS.map((t) => (
                  <option key={t} value={t}>
                    {TIER_LABEL[t]}
                  </option>
                ))}
              </select>
            </label>

            {!underReview ? (
              <button
                type="button"
                onClick={open}
                disabled={working}
                className="rounded bg-ink px-3 py-2 text-sm font-medium text-ink-inverse disabled:opacity-50"
              >
                Open for review
              </button>
            ) : (
              <button
                type="button"
                onClick={sign}
                disabled={working}
                className="rounded bg-emerald-700 px-3 py-2 text-sm font-medium text-ink-inverse disabled:opacity-50"
              >
                Sign and commit
              </button>
            )}

            <button
              type="button"
              onClick={reject}
              disabled={working}
              className="rounded-lg border border-border-strong px-3 py-2 text-sm disabled:opacity-50"
            >
              Reject
            </button>
            <input
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Reason, if rejecting"
              disabled={working}
              className="min-w-[14rem] flex-1 rounded-lg border border-border-strong px-2 py-2 text-sm"
            />
          </div>

          {exposed && (
            <p className="mt-2 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900">
              <strong>
                {restating.length} memory/memories already state this decision.
              </strong>{" "}
              Memories carry no visibility tier: a team-visible one is readable by
              every member of the project, including roles that may not read a{" "}
              {tier} decision. Signing is not blocked — the memory exists either way,
              and refusing would remove the governed record while leaving the loose
              one — but the mismatch is recorded on the signed decision. Narrow or
              delete the memory if this matters.
            </p>
          )}
          {lowering && (
            <p className="mt-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
              You are making this <strong>more</strong> widely visible than proposed (
              {c.proposed_tier} → {tier}). That is allowed, and it is recorded as a tier flag
              on the signed decision.
            </p>
          )}
          {!underReview && (
            <p className="mt-2 text-xs text-ink-muted">
              Opening for review sets the tier. Signing is a separate click, on purpose:
              reviewing and committing should not be the same gesture.
            </p>
          )}
          {error && (
            <p className="mt-2 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
              {error}
            </p>
          )}
        </div>
      )}

      {!canSign && (
        <p className="mt-4 border-t border-border pt-3 text-xs text-ink-muted">
          You can see this because you proposed it. Signing needs owner or admin rights in
          this project.
        </p>
      )}
    </li>
  );
}

export function ReviewQueue({
  candidates,
  teamId,
  canSign,
}: {
  candidates: CandidateView[];
  teamId: string;
  canSign: boolean;
}) {
  if (candidates.length === 0) {
    return (
      <div className="rounded-lg border border-border bg-surface py-14 text-center text-sm text-ink-muted">
        Nothing waiting. Drafts arrive here when an agent or a teammate proposes a decision.
      </div>
    );
  }
  return (
    <ul className="space-y-4">
      {candidates.map((c) => (
        <CandidateCard key={c.id} c={c} teamId={teamId} canSign={canSign} />
      ))}
    </ul>
  );
}
