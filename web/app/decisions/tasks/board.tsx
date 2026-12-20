"use client";

/**
 * The task board.
 *
 * Four columns, and the only interaction that writes anything is moving a
 * card between them. Clicking a column header on a card posts a status
 * change; everything else is read.
 *
 * Two things this component deliberately does *not* do.
 *
 * It does not filter. Every item in `initial.items` is one the Hard Gate
 * already decided this reader may see, and an item attached to a decision
 * above their ceiling never arrived. A client-side filter here would be a
 * second access-control implementation, and the one in the browser is the
 * one an attacker gets to edit.
 *
 * It does not hide the move controls from roles that may not move things.
 * It disables them and says why. A control that vanishes teaches nothing;
 * a control that is visible and explains itself teaches the reader what the
 * role is for, which is the entire point of the exercise.
 */

import Link from "next/link";
import { useMemo, useState } from "react";
import { apiPost } from "@/lib/post";
import {
  CAN_WRITE_WORK,
  type DecisionView,
  type WorkItem,
  type WorkPayload,
  type WorkStatus,
} from "../types";
import {
  Avatar,
  Card,
  CardHead,
  Empty,
  PageHead,
  ProgressBar,
  StatusSplit,
  TierBadge,
  WithheldNotice,
} from "../ui";

const COLUMNS: { key: WorkStatus; label: string; accent: string }[] = [
  { key: "todo", label: "To do", accent: "bg-surface-sunken" },
  { key: "in_progress", label: "In progress", accent: "bg-primary" },
  { key: "blocked", label: "Blocked", accent: "bg-danger" },
  { key: "done", label: "Done", accent: "bg-ok" },
];

function dueLabel(iso: string | null): { text: string; late: boolean } | null {
  if (!iso) return null;
  const days = Math.ceil((new Date(iso).getTime() - Date.now()) / 86_400_000);
  if (days < 0) return { text: `${-days}d overdue`, late: true };
  if (days === 0) return { text: "due today", late: true };
  return { text: `due in ${days}d`, late: false };
}

export function TaskBoard({
  teamId,
  initial,
  decisions,
}: {
  teamId: string;
  initial: WorkPayload | null;
  decisions: DecisionView[];
}) {
  const [items, setItems] = useState<WorkItem[]>(initial?.items ?? []);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [composing, setComposing] = useState(false);

  const role = initial?.role ?? "";
  const mayWrite = CAN_WRITE_WORK.has(role);
  const q = `team_id=${encodeURIComponent(teamId)}`;

  const byStatus = useMemo(() => {
    const m: Record<WorkStatus, WorkItem[]> = {
      todo: [],
      in_progress: [],
      blocked: [],
      done: [],
    };
    for (const i of items) m[i.status].push(i);
    return m;
  }, [items]);

  const rollup = useMemo(() => {
    const total = items.reduce((a, i) => a + i.effort, 0);
    const done = items.filter((i) => i.status === "done").reduce((a, i) => a + i.effort, 0);
    const by = { todo: 0, in_progress: 0, blocked: 0, done: 0 } as Record<WorkStatus, number>;
    for (const i of items) by[i.status]++;
    return { total, done, by };
  }, [items]);

  const titleOf = (id: string | null) =>
    id ? (decisions.find((d) => d.id === id)?.title ?? "a decision") : null;

  async function move(item: WorkItem, status: WorkStatus) {
    if (!mayWrite || item.status === status) return;
    setBusy(item.id);
    setError(null);
    const before = items;
    // Optimistic, then reconciled against the server's answer — the server
    // owns completed_at and may disagree.
    setItems((xs) => xs.map((x) => (x.id === item.id ? { ...x, status } : x)));
    const res = await apiPost("/api/web/work", {
      team_id: teamId,
      item_id: item.id,
      status,
    });
    setBusy(null);
    if (!res.ok) {
      setItems(before);
      setError(res.message);
    }
  }

  // onSubmit rather than React 19's form `action` prop: this app is on React
  // 18.3, where passing a function to `action` silently serialises it to the
  // DOM attribute and the form navigates away instead of posting.
  async function create(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setError(null);
    const decisionId = String(form.get("decision_id") ?? "");
    const res = await apiPost("/api/web/work", {
      team_id: teamId,
      title: String(form.get("title") ?? "").trim(),
      detail: String(form.get("detail") ?? "").trim(),
      effort: Number(form.get("effort") ?? 1),
      tier: String(form.get("tier") ?? "internal"),
      decision_id: decisionId || null,
    });
    if (!res.ok) {
      setError(res.message);
      return;
    }
    // A created item needs its server-assigned id, tier (which may have been
    // raised) and timestamps, so the page is refetched rather than guessed at.
    window.location.reload();
  }

  return (
    <main className="mx-auto max-w-[1280px] px-5 py-7">
      <PageHead
        title="Tasks"
        lede={
          <>
            What the decisions in this project actually require doing. A task attached to a
            decision is only visible when that decision is — so this board cannot show you
            the shape of something the graph withheld.
          </>
        }
        right={
          mayWrite ? (
            <button
              type="button"
              onClick={() => setComposing((v) => !v)}
              className="rounded-lg bg-primary px-3 py-1.5 text-sm font-medium text-ink-inverse transition hover:bg-primary-hover"
            >
              {composing ? "Cancel" : "New task"}
            </button>
          ) : undefined
        }
      />

      {(initial?.items_withheld ?? 0) > 0 && (
        <div className="mb-4">
          <WithheldNotice items={initial?.items_withheld} />
        </div>
      )}

      {error && (
        <div className="mb-4 rounded-xl border border-danger/30 bg-danger-muted px-4 py-3 text-sm text-danger">
          {error}
        </div>
      )}

      {!mayWrite && (
        <p className="mb-4 rounded-xl border border-dashed border-border-strong bg-surface-muted px-4 py-3 text-xs leading-relaxed text-ink-muted">
          Your role (<span className="font-mono">{role || "unknown"}</span>) can read this
          board but not change it. Creating and moving work needs the same permission as
          proposing a decision — owner, admin, member or an agent — because a task is a
          contribution to the project&rsquo;s record, not a note.
        </p>
      )}

      {composing && mayWrite && (
        <Card className="mb-5">
          <CardHead
            title="New task"
            hint="Linking it to a decision is what turns the graph from a record of intentions into a record of consequences. A linked task is raised to at least that decision's tier."
          />
          <form onSubmit={create} className="grid gap-4 p-5 sm:grid-cols-2">
            <label className="sm:col-span-2">
              <span className="mb-1 block text-2xs font-semibold uppercase tracking-wider text-ink-muted">
                Title
              </span>
              <input
                name="title"
                required
                maxLength={300}
                className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm outline-none focus:border-primary"
                placeholder="Migrate the embeddings table to pgvector"
              />
            </label>
            <label className="sm:col-span-2">
              <span className="mb-1 block text-2xs font-semibold uppercase tracking-wider text-ink-muted">
                Detail <span className="font-normal normal-case">(optional)</span>
              </span>
              <textarea
                name="detail"
                rows={2}
                maxLength={4000}
                className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm outline-none focus:border-primary"
              />
            </label>
            <label>
              <span className="mb-1 block text-2xs font-semibold uppercase tracking-wider text-ink-muted">
                Caused by
              </span>
              <select
                name="decision_id"
                defaultValue=""
                className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm outline-none focus:border-primary"
              >
                <option value="">Nothing — standalone work</option>
                {decisions.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.title ?? "Untitled decision"}
                  </option>
                ))}
              </select>
            </label>
            <div className="grid grid-cols-2 gap-3">
              <label>
                <span className="mb-1 block text-2xs font-semibold uppercase tracking-wider text-ink-muted">
                  Effort
                </span>
                <select
                  name="effort"
                  defaultValue="3"
                  className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm outline-none focus:border-primary"
                >
                  {[1, 2, 3, 5, 8, 13].map((n) => (
                    <option key={n} value={n}>
                      {n}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <span className="mb-1 block text-2xs font-semibold uppercase tracking-wider text-ink-muted">
                  Visibility
                </span>
                <select
                  name="tier"
                  defaultValue="internal"
                  className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm outline-none focus:border-primary"
                >
                  <option value="client">Client-visible</option>
                  <option value="internal">Internal</option>
                  <option value="restricted">Restricted</option>
                </select>
              </label>
            </div>
            <div className="sm:col-span-2">
              <button
                type="submit"
                className="rounded-lg bg-ink px-4 py-2 text-sm font-medium text-ink-inverse transition hover:opacity-90"
              >
                Create task
              </button>
            </div>
          </form>
        </Card>
      )}

      <Card className="mb-5">
        <div className="grid gap-5 p-5 sm:grid-cols-2">
          <div>
            <div className="mb-1.5 text-2xs font-semibold uppercase tracking-wider text-ink-muted">
              Progress
            </div>
            <ProgressBar
              done={rollup.done}
              total={rollup.total}
              scope={`of ${rollup.total} effort you can see`}
            />
          </div>
          <div>
            <div className="mb-1.5 text-2xs font-semibold uppercase tracking-wider text-ink-muted">
              By status
            </div>
            <StatusSplit by={rollup.by} />
          </div>
        </div>
      </Card>

      {items.length === 0 ? (
        <Empty icon="☐">
          No tasks you can see in this project. Sign a decision and then record what it
          requires — or ask Claude to, with <code>work_upsert</code>.
        </Empty>
      ) : (
        <div className="grid gap-4 lg:grid-cols-4">
          {COLUMNS.map((col) => (
            <section key={col.key} className="flex flex-col">
              <div className="mb-2 flex items-center gap-2 px-1">
                <span aria-hidden className={`h-2 w-2 rounded-full ${col.accent}`} />
                <h2 className="text-sm font-semibold text-ink">{col.label}</h2>
                <span className="nums ml-auto text-2xs text-ink-muted">
                  {byStatus[col.key].length}
                </span>
              </div>
              <ul className="flex-1 space-y-2.5 rounded-xl bg-surface-subtle/60 p-2.5">
                {byStatus[col.key].length === 0 && (
                  <li className="py-6 text-center text-2xs text-ink-faint">Nothing here</li>
                )}
                {byStatus[col.key].map((item) => {
                  const due = dueLabel(item.due_at);
                  return (
                    <li
                      key={item.id}
                      className={`rounded-lg border border-border bg-surface p-3 shadow-card transition ${
                        busy === item.id ? "opacity-50" : ""
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <p className="balance text-sm font-medium leading-snug text-ink">
                          {item.title}
                        </p>
                        <TierBadge tier={item.tier} small />
                      </div>

                      {item.detail && (
                        <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-ink-muted">
                          {item.detail}
                        </p>
                      )}

                      {item.decision_id && (
                        <Link
                          href={`/decisions/${item.decision_id}?${q}`}
                          className="mt-2 block truncate text-2xs text-primary hover:underline"
                        >
                          ↳ {titleOf(item.decision_id)}
                        </Link>
                      )}

                      <div className="mt-2.5 flex items-center gap-2">
                        <Avatar name={item.assignee_name} id={item.assignee} />
                        <span className="min-w-0 flex-1 truncate text-2xs text-ink-muted">
                          {item.assignee_name ?? "Unassigned"}
                        </span>
                        <span
                          className="nums rounded bg-surface-subtle px-1.5 py-0.5 text-2xs font-medium text-ink-soft"
                          title="Effort — progress is weighted by this"
                        >
                          {item.effort}
                        </span>
                      </div>

                      {due && (
                        <div
                          className={`mt-1.5 text-2xs ${
                            due.late ? "font-medium text-danger" : "text-ink-muted"
                          }`}
                        >
                          {due.text}
                        </div>
                      )}

                      <div className="mt-2.5 flex flex-wrap gap-1 border-t border-border pt-2">
                        {COLUMNS.filter((c) => c.key !== item.status).map((c) => (
                          <button
                            key={c.key}
                            type="button"
                            disabled={!mayWrite || busy === item.id}
                            onClick={() => move(item, c.key)}
                            title={
                              mayWrite
                                ? `Move to ${c.label}`
                                : "Your role may read this board but not change it"
                            }
                            className="rounded border border-border px-1.5 py-0.5 text-2xs text-ink-muted transition hover:border-border-strong hover:text-ink disabled:cursor-not-allowed disabled:opacity-40"
                          >
                            → {c.label}
                          </button>
                        ))}
                      </div>
                    </li>
                  );
                })}
              </ul>
            </section>
          ))}
        </div>
      )}
    </main>
  );
}
