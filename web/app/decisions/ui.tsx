/**
 * Shared pieces for the governed screens.
 *
 * Most of this is presentation. Three are not, and they are the reason the
 * file exists rather than the classes being inlined:
 *
 * `WithheldNotice` names what the gate removed, so an absent field never
 * reads as an empty one.
 *
 * `TierBadge` always prints the tier's word alongside its colour. A reader
 * who cannot distinguish amber from emerald must not be the one who
 * misjudges whether something is restricted.
 *
 * `ProgressBar` takes `scope` and prints it. A percentage computed over a
 * filtered set is a different number from the same percentage over the whole
 * set, and a bar that does not say which one it is showing is the most
 * confident lie on the page.
 */

import type { ReactNode } from "react";
import { FIELD_LABEL, TIER_LABEL, type Tier } from "./types";

/* ------------------------------------------------------------------ layout */

export function Card({
  children,
  className = "",
  as: Tag = "section",
}: {
  children: ReactNode;
  className?: string;
  as?: "section" | "div" | "article" | "aside";
}) {
  return (
    <Tag
      className={`rounded-xl border border-border bg-surface shadow-card ${className}`}
    >
      {children}
    </Tag>
  );
}

export function CardHead({
  title,
  hint,
  right,
}: {
  title: ReactNode;
  hint?: ReactNode;
  right?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border px-5 py-3.5">
      <div className="min-w-0">
        <h2 className="text-sm font-semibold tracking-tight text-ink">{title}</h2>
        {hint && <p className="mt-0.5 text-xs leading-relaxed text-ink-muted">{hint}</p>}
      </div>
      {right && <div className="shrink-0">{right}</div>}
    </div>
  );
}

export function PageHead({
  title,
  lede,
  right,
}: {
  title: string;
  lede?: ReactNode;
  right?: ReactNode;
}) {
  return (
    <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <h1 className="balance text-2xl font-semibold tracking-tight text-ink">{title}</h1>
        {lede && <p className="mt-1 max-w-2xl text-sm leading-relaxed text-ink-muted">{lede}</p>}
      </div>
      {right && <div className="flex shrink-0 flex-wrap gap-2">{right}</div>}
    </header>
  );
}

/* ------------------------------------------------------------------ badges */

const tierClass: Record<Tier, string> = {
  client: "border-tier-client-line bg-tier-client-muted text-tier-client",
  internal: "border-tier-internal-line bg-tier-internal-muted text-tier-internal",
  restricted: "border-tier-restricted-line bg-tier-restricted-muted text-tier-restricted",
};

export function TierBadge({ tier, small = false }: { tier: Tier; small?: boolean }) {
  return (
    <span
      className={`inline-flex items-center whitespace-nowrap rounded-full border font-medium ${tierClass[tier]} ${
        small ? "px-2 py-0 text-2xs" : "px-2.5 py-0.5 text-xs"
      }`}
      title={`Visibility tier: ${tier}`}
    >
      {TIER_LABEL[tier]}
    </span>
  );
}

export function Pill({
  children,
  tone = "neutral",
}: {
  children: ReactNode;
  tone?: "neutral" | "warn" | "muted" | "danger" | "ok" | "accent";
}) {
  const cls = {
    neutral: "border-border bg-surface-subtle text-ink-soft",
    muted: "border-border bg-surface-muted text-ink-faint",
    warn: "border-warn/30 bg-warn-muted text-warn",
    danger: "border-danger/30 bg-danger-muted text-danger",
    ok: "border-ok/30 bg-ok-muted text-ok",
    accent: "border-primary-ring bg-primary-muted text-primary",
  }[tone];
  return (
    <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-2xs ${cls}`}>
      {children}
    </span>
  );
}

const STATE_LABEL: Record<string, string> = {
  todo: "To do",
  in_progress: "In progress",
  blocked: "Blocked",
  done: "Done",
};
const STATE_CLASS: Record<string, string> = {
  todo: "bg-surface-sunken text-ink-soft",
  in_progress: "bg-primary text-ink-inverse",
  blocked: "bg-danger text-ink-inverse",
  done: "bg-ok text-ink-inverse",
};

export function StatusChip({ status }: { status: string }) {
  return (
    <span
      className={`inline-flex items-center rounded px-2 py-0.5 text-2xs font-medium ${
        STATE_CLASS[status] ?? STATE_CLASS.todo
      }`}
    >
      {STATE_LABEL[status] ?? status}
    </span>
  );
}

export function Avatar({ name, id }: { name?: string | null; id?: string | null }) {
  const label = name?.trim() || "Unassigned";
  const initials = label
    .split(/\s+/)
    .slice(0, 2)
    .map((p) => p[0])
    .join("")
    .toUpperCase();
  // Hue derived from the id so the same person is the same colour on every
  // screen, with no palette to maintain and no lookup table to go stale.
  const hue = id
    ? Array.from(id).reduce((a, c) => (a * 31 + c.charCodeAt(0)) % 360, 7)
    : 220;
  return (
    <span
      className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-2xs font-semibold"
      style={
        id
          ? { background: `hsl(${hue} 70% 94%)`, color: `hsl(${hue} 55% 32%)` }
          : { background: "#f1f5f9", color: "#94a3b8" }
      }
      title={label}
      aria-hidden
    >
      {id ? initials || "?" : "—"}
    </span>
  );
}

/* ---------------------------------------------------------------- numbers */

export function StatTile({
  label,
  value,
  foot,
  tone = "default",
}: {
  label: string;
  value: ReactNode;
  foot?: ReactNode;
  tone?: "default" | "warn" | "accent";
}) {
  const ring =
    tone === "warn"
      ? "border-warn/30 bg-warn-muted/40"
      : tone === "accent"
        ? "border-primary-ring bg-primary-muted/50"
        : "border-border bg-surface";
  return (
    <div className={`rounded-xl border px-4 py-3.5 shadow-card ${ring}`}>
      <div className="text-2xs font-medium uppercase tracking-wider text-ink-muted">{label}</div>
      <div className="nums mt-1 text-2xl font-semibold leading-none tracking-tight text-ink">
        {value}
      </div>
      {foot && <div className="mt-1.5 text-xs leading-snug text-ink-muted">{foot}</div>}
    </div>
  );
}

/**
 * A weighted progress bar that states its own denominator.
 *
 * `scope` is not decoration. Two people looking at the same project see
 * different percentages here, because each is computed over the work their
 * role may see. Printing the number without saying which set it covers would
 * invite exactly the misreading this whole system exists to prevent.
 */
export function ProgressBar({
  done,
  total,
  scope,
  size = "md",
}: {
  done: number;
  total: number;
  scope?: string;
  size?: "sm" | "md";
}) {
  const pct = total > 0 ? Math.round((100 * done) / total) : 0;
  return (
    <div>
      <div className="flex items-baseline justify-between gap-3">
        <span className={`nums font-semibold text-ink ${size === "sm" ? "text-sm" : "text-xl"}`}>
          {pct}%
        </span>
        {scope && <span className="text-2xs text-ink-muted">{scope}</span>}
      </div>
      <div
        className={`mt-1.5 overflow-hidden rounded-full bg-surface-sunken ${
          size === "sm" ? "h-1.5" : "h-2"
        }`}
        role="progressbar"
        aria-valuenow={pct}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div
          className="h-full rounded-full bg-ok transition-[width] duration-500"
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

/** Stacked bar of task counts by status, for the project rollup. */
export function StatusSplit({ by }: { by: Record<string, number> }) {
  const order = ["done", "in_progress", "blocked", "todo"] as const;
  const total = order.reduce((a, k) => a + (by[k] ?? 0), 0);
  if (!total) return null;
  const fill: Record<string, string> = {
    done: "bg-ok",
    in_progress: "bg-primary",
    blocked: "bg-danger",
    todo: "bg-surface-sunken",
  };
  return (
    <div>
      <div className="flex h-2 overflow-hidden rounded-full">
        {order.map((k) =>
          by[k] ? (
            <div
              key={k}
              className={fill[k]}
              style={{ width: `${(100 * by[k]) / total}%` }}
              title={`${STATE_LABEL[k]}: ${by[k]}`}
            />
          ) : null,
        )}
      </div>
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-2xs text-ink-muted">
        {order.map((k) =>
          by[k] ? (
            <span key={k} className="nums inline-flex items-center gap-1.5">
              <span className={`h-2 w-2 rounded-full ${fill[k]}`} />
              {STATE_LABEL[k]} {by[k]}
            </span>
          ) : null,
        )}
      </div>
    </div>
  );
}

/* --------------------------------------------------------------- the gate */

/**
 * Says out loud what the gate removed.
 *
 * A screen that silently omits withheld fields teaches its reader that the
 * decision had no alternatives, or no reasoning, when in fact it had both and
 * they were above the reader's ceiling. That is worse than showing nothing:
 * the reader walks away confidently wrong, and the governance layer has
 * produced a misleading record instead of a partial one. So the withholding
 * is part of the view, named field by field. The reader can then go and ask
 * someone who can see it — which is the correct outcome, and the one a blank
 * space never produces.
 */
export function WithheldNotice({
  fields,
  rows,
  edges,
  items,
  label = "Withheld from your role",
}: {
  fields?: string[];
  rows?: number;
  edges?: number;
  items?: number;
  label?: string;
}) {
  const parts: string[] = [];
  if (fields?.length) parts.push(fields.map((f) => FIELD_LABEL[f] ?? f).join(", "));
  if (rows) parts.push(`${rows} decision${rows === 1 ? "" : "s"}`);
  if (edges) parts.push(`${edges} link${edges === 1 ? "" : "s"}`);
  if (items) parts.push(`${items} task${items === 1 ? "" : "s"}`);
  if (!parts.length) return null;

  return (
    <div className="flex gap-3 rounded-xl border border-warn/30 bg-warn-muted px-4 py-3 text-sm text-warn">
      <span aria-hidden className="mt-0.5 select-none font-semibold">
        ⚠
      </span>
      <p className="leading-relaxed">
        <span className="font-semibold">{label}:</span> {parts.join(" · ")}.{" "}
        <span className="opacity-80">
          This exists and is above your visibility tier — ask someone with wider access rather
          than assuming it is absent.
        </span>
      </p>
    </div>
  );
}

export function Field({
  label,
  withheld,
  children,
}: {
  label: string;
  withheld?: boolean;
  children?: ReactNode;
}) {
  return (
    <div className="space-y-1.5">
      <div className="text-2xs font-semibold uppercase tracking-wider text-ink-muted">
        {label}
      </div>
      {withheld ? (
        <div className="rounded-lg border border-dashed border-border-strong bg-surface-muted px-3 py-2 text-sm italic text-ink-faint">
          Withheld — above your visibility tier
        </div>
      ) : (
        <div className="text-sm leading-relaxed text-ink-soft">{children}</div>
      )}
    </div>
  );
}

export function Empty({ children, icon }: { children: ReactNode; icon?: string }) {
  return (
    <div className="rounded-xl border border-dashed border-border-strong bg-surface-muted px-6 py-14 text-center">
      {icon && (
        <div aria-hidden className="mb-2 text-2xl opacity-40">
          {icon}
        </div>
      )}
      <p className="mx-auto max-w-md text-sm leading-relaxed text-ink-muted">{children}</p>
    </div>
  );
}

export function NeedProject({ what }: { what: string }) {
  return (
    <main className="mx-auto max-w-3xl px-4 py-12">
      <PageHead title={what} />
      <Empty icon="◻">
        Pick a project first. Open one from the project switcher at the top, or add{" "}
        <code className="rounded bg-surface-subtle px-1 py-0.5 text-xs">?team_id=…</code> to
        this URL.
      </Empty>
    </main>
  );
}
