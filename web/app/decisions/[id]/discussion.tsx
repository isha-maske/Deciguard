"use client";

/**
 * The thread on one decision.
 *
 * The composer's visibility selector is the part worth reading. A client-tier
 * reader is offered one option — "Everyone who can see this decision" — not
 * because the others are hidden from them as a UI nicety, but because the
 * server would raise anything they chose to their own ceiling anyway, and an
 * interface that offers a choice the server will quietly overrule is worse
 * than one that offers none. An internal reader gets the real choice, with
 * the consequence spelled out next to each option: this is where someone
 * decides whether the customer reads their answer, and that decision deserves
 * a sentence rather than a dropdown label.
 *
 * Replies inherit their parent's tier and the selector disappears, because
 * an answer quotes its question. The server enforces that too; this just
 * stops the user making a choice that will be taken away from them.
 */

import { useState } from "react";
import { apiPost } from "@/lib/post";
import {
  COMMENT_KIND_LABEL,
  type Comment,
  type Tier,
  TIER_LABEL,
} from "../types";
import { Avatar, Card, CardHead, Empty, Pill, TierBadge } from "../ui";

const TIER_EXPLAIN: Record<Tier, string> = {
  client: "Everyone who can see this decision, clients included",
  internal: "The team only — clients and vendors will not see this",
  restricted: "Owners and admins only",
};

function when(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function Discussion({
  teamId,
  decisionId,
  initial,
  ceiling,
  decisionTier,
}: {
  teamId: string;
  decisionId: string;
  initial: Comment[];
  ceiling: Tier;
  decisionTier: Tier;
}) {
  const [comments, setComments] = useState<Comment[]>(initial);
  const [body, setBody] = useState("");
  const [kind, setKind] = useState<Comment["kind"]>("question");
  const [replyTo, setReplyTo] = useState<Comment | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  // Offer only tiers this reader could actually read back, and never below
  // the decision's own tier — both are server rules, mirrored here so the
  // interface does not promise what the server will overrule.
  const order: Tier[] = ["client", "internal", "restricted"];
  const floor = Math.max(order.indexOf(decisionTier), 0);
  const roof = order.indexOf(ceiling);
  const choices = order.slice(floor, roof + 1);
  const [tier, setTier] = useState<Tier>(choices[0] ?? "client");

  const effectiveTier = replyTo ? replyTo.tier : tier;

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!body.trim()) return;
    setBusy(true);
    setError(null);
    setNote(null);
    const res = await apiPost("/api/web/comments", {
      team_id: teamId,
      decision_id: decisionId,
      body: body.trim(),
      tier: effectiveTier,
      kind,
      parent_id: replyTo?.id ?? null,
    });
    setBusy(false);
    if (!res.ok) {
      setError(res.message);
      return;
    }
    const payload = res.data as { comments: Comment[]; added?: { tier_raised_from?: string | null } };
    setComments(payload.comments ?? []);
    setBody("");
    setReplyTo(null);
    if (payload.added?.tier_raised_from) {
      setNote(
        `Posted at ${effectiveTier}. You asked for ${payload.added.tier_raised_from}, but a comment cannot be less restricted than the decision it is attached to.`,
      );
    }
  }

  const roots = comments.filter((c) => !c.parent_id);
  const childrenOf = (id: string) => comments.filter((c) => c.parent_id === id);

  function Bubble({ c, nested = false }: { c: Comment; nested?: boolean }) {
    return (
      <li className={nested ? "ml-9 border-l-2 border-border pl-4" : ""}>
        <div className="flex gap-3 py-3">
          <Avatar name={c.author_name} id={c.author} />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="text-sm font-medium text-ink">
                {c.author_name ?? "Someone"}
              </span>
              <span className="rounded border border-border bg-surface-subtle px-1.5 font-mono text-2xs text-ink-muted">
                {c.author_role}
              </span>
              <Pill tone={c.kind === "suggestion" ? "accent" : "neutral"}>
                {COMMENT_KIND_LABEL[c.kind]}
              </Pill>
              <TierBadge tier={c.tier} small />
              <span className="nums ml-auto text-2xs text-ink-faint">{when(c.created_at)}</span>
            </div>
            <p className="mt-1.5 whitespace-pre-wrap text-sm leading-relaxed text-ink-soft">
              {c.body}
            </p>
            {!nested && (
              <button
                type="button"
                onClick={() => {
                  setReplyTo(c);
                  document.getElementById("composer")?.scrollIntoView({ behavior: "smooth" });
                }}
                className="mt-1.5 text-2xs font-medium text-primary hover:underline"
              >
                Reply
              </button>
            )}
          </div>
        </div>
        {childrenOf(c.id).length > 0 && (
          <ul className="divide-y divide-border">
            {childrenOf(c.id).map((child) => (
              <Bubble key={child.id} c={child} nested />
            ))}
          </ul>
        )}
      </li>
    );
  }

  return (
    <Card as="section" className="scroll-mt-20" >
      <CardHead
        title="Discussion"
        hint="Each comment carries its own visibility, so a client's question and the team's internal answer can live in one thread without both reaching the client. Comments cannot be edited or deleted."
        right={
          <span className="nums whitespace-nowrap text-2xs text-ink-muted">
            {comments.length} {comments.length === 1 ? "comment" : "comments"}
          </span>
        }
      />

      <div className="px-5">
        {roots.length ? (
          <ul className="divide-y divide-border">
            {roots.map((c) => (
              <Bubble key={c.id} c={c} />
            ))}
          </ul>
        ) : (
          <div className="py-8">
            <Empty>
              Nothing said yet. If something about this decision needs questioning, this is
              the place — it stays attached to the decision rather than disappearing into
              somebody&rsquo;s inbox.
            </Empty>
          </div>
        )}
      </div>

      <form
        id="composer"
        onSubmit={submit}
        className="space-y-3 border-t border-border bg-surface-muted p-5"
      >
        {replyTo && (
          <div className="flex items-center justify-between gap-3 rounded-lg border border-border bg-surface px-3 py-2 text-xs">
            <span className="min-w-0 truncate text-ink-muted">
              Replying to <span className="font-medium text-ink">{replyTo.author_name}</span>{" "}
              — this reply will be <strong>{TIER_LABEL[replyTo.tier].toLowerCase()}</strong>,
              matching what you are answering.
            </span>
            <button
              type="button"
              onClick={() => setReplyTo(null)}
              className="shrink-0 font-medium text-primary hover:underline"
            >
              Cancel
            </button>
          </div>
        )}

        <textarea
          value={body}
          onChange={(e) => setBody(e.target.value)}
          rows={3}
          maxLength={4000}
          placeholder="Ask about this decision, or suggest something the team should consider."
          className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm leading-relaxed outline-none focus:border-primary"
        />

        <div className="flex flex-wrap items-end gap-3">
          <label className="text-xs">
            <span className="mb-1 block text-2xs font-semibold uppercase tracking-wider text-ink-muted">
              Kind
            </span>
            <select
              value={kind}
              onChange={(e) => setKind(e.target.value as Comment["kind"])}
              className="rounded-lg border border-border bg-surface px-2.5 py-1.5 text-sm outline-none focus:border-primary"
            >
              <option value="question">Question</option>
              <option value="suggestion">Suggestion</option>
              <option value="comment">Comment</option>
            </select>
          </label>

          {!replyTo && (
            <label className="min-w-[16rem] flex-1 text-xs">
              <span className="mb-1 block text-2xs font-semibold uppercase tracking-wider text-ink-muted">
                Who can read it
              </span>
              <select
                value={tier}
                onChange={(e) => setTier(e.target.value as Tier)}
                disabled={choices.length <= 1}
                className="w-full rounded-lg border border-border bg-surface px-2.5 py-1.5 text-sm outline-none focus:border-primary disabled:bg-surface-subtle disabled:text-ink-muted"
              >
                {choices.map((t) => (
                  <option key={t} value={t}>
                    {TIER_EXPLAIN[t]}
                  </option>
                ))}
              </select>
            </label>
          )}

          <button
            type="submit"
            disabled={busy || !body.trim()}
            className="ml-auto rounded-lg bg-ink px-4 py-2 text-sm font-medium text-ink-inverse transition hover:opacity-90 disabled:opacity-40"
          >
            {busy ? "Posting…" : replyTo ? "Post reply" : "Post"}
          </button>
        </div>

        {choices.length <= 1 && !replyTo && (
          <p className="text-2xs leading-relaxed text-ink-muted">
            Your role reads up to <strong>{ceiling}</strong>, so anything you write here is
            visible to everyone who can see this decision. You cannot post something you
            would not be able to read back.
          </p>
        )}

        {note && (
          <p className="rounded-lg border border-warn/30 bg-warn-muted px-3 py-2 text-xs text-warn">
            {note}
          </p>
        )}
        {error && (
          <p className="rounded-lg border border-danger/30 bg-danger-muted px-3 py-2 text-xs text-danger">
            {error}
          </p>
        )}
      </form>
    </Card>
  );
}
