"use client";

/**
 * The decision graph.
 *
 * Hand-rolled SVG rather than a graph library, for the same reason the mind-map
 * view is: the payload is already exactly the shape it needs to be, the graphs
 * are small (the gate caps at 500 nodes and a real project has tens), and a
 * layout engine would add a dependency whose behaviour we would then have to
 * fight to get deterministic. A deterministic layout matters here — two people
 * looking at the same governed graph should be looking at the same picture.
 *
 * Layout is a longest-path layering on the directed edges. `from → to` reads
 * "from depends on to", so `to` is the more fundamental decision and belongs
 * further left: the graph reads left-to-right from foundations to consequences.
 * Cycles cannot occur on DEPENDS_ON / REFINES / IMPLEMENTS (the write path
 * refuses them), and the two kinds that may cycle — CONFLICTS_WITH and
 * INFORMED_BY — are laid out but excluded from the layering pass, so a cycle
 * among them cannot hang the renderer.
 *
 * **The node is a card, not a label.** A graph of titles answers "what was
 * decided" and nothing else, and the questions people actually bring to a
 * decision record are *what else was on the table*, *who chose*, and *when*.
 * Those are on the node itself — the rejected count, the signing role, the
 * date — so the shape of the project is legible without clicking, and the
 * panel underneath carries the full comparison for whichever node is selected.
 *
 * What is NOT here is any filtering. Every node and edge in `data` is one the
 * Hard Gate already decided this reader may see; an edge whose other end was
 * withheld never arrived. If this component filtered anything it would be a
 * second access-control implementation, and the one in the browser is the one
 * an attacker gets to edit.
 */

import Link from "next/link";
import { useMemo, useState } from "react";
import type { DecisionView, GraphEdge, GraphView, LinkKind } from "../types";
import { EDGE_LABEL } from "../types";
import { Card, CardHead, Field, Pill, TierBadge } from "../ui";

const NODE_W = 268;
const NODE_H = 112;
const COL_GAP = 104;
const ROW_GAP = 28;
const PAD = 40;

const EDGE_STYLE: Record<LinkKind, { stroke: string; dash?: string }> = {
  SUPERSEDE: { stroke: "#94a3b8", dash: "6 4" },
  DEPENDS_ON: { stroke: "#4f46e5" },
  REFINES: { stroke: "#7c3aed" },
  IMPLEMENTS: { stroke: "#047857" },
  CONFLICTS_WITH: { stroke: "#e11d48", dash: "3 3" },
  INFORMED_BY: { stroke: "#b45309", dash: "2 4" },
};

// Mirrors the tier tokens in tailwind.config.ts. SVG cannot read Tailwind
// classes for fills, so the values are repeated here and nowhere else.
const TIER_FILL: Record<string, string> = {
  client: "#ecfdf5",
  internal: "#f8fafc",
  restricted: "#fffbeb",
};
const TIER_STROKE: Record<string, string> = {
  client: "#6ee7b7",
  internal: "#cbd5e1",
  restricted: "#fcd34d",
};
const TIER_TEXT: Record<string, string> = {
  client: "#047857",
  internal: "#475569",
  restricted: "#b45309",
};

const LAYERING_KINDS: ReadonlySet<LinkKind> = new Set([
  "DEPENDS_ON",
  "REFINES",
  "IMPLEMENTS",
  "SUPERSEDE",
]);

interface Placed {
  node: DecisionView;
  x: number;
  y: number;
}

/** Longest-path layering. Returns a column index per node id. */
function layer(nodes: DecisionView[], edges: GraphEdge[]): Map<string, number> {
  const ids = new Set(nodes.map((n) => n.id));
  const structural = edges.filter(
    (e) => LAYERING_KINDS.has(e.kind) && ids.has(e.from) && ids.has(e.to),
  );
  const depth = new Map<string, number>(nodes.map((n) => [n.id, 0]));

  // Relax |V| times: with a DAG this settles, and the bound makes it safe
  // even if a cycle somehow reached us — it stops rather than spinning.
  for (let pass = 0; pass < nodes.length; pass++) {
    let moved = false;
    for (const e of structural) {
      const want = (depth.get(e.to) ?? 0) + 1;
      if (want > (depth.get(e.from) ?? 0)) {
        depth.set(e.from, want);
        moved = true;
      }
    }
    if (!moved) break;
  }
  return depth;
}

function place(
  nodes: DecisionView[],
  edges: GraphEdge[],
): { placed: Placed[]; w: number; h: number } {
  const depth = layer(nodes, edges);
  const cols = new Map<number, DecisionView[]>();
  for (const n of nodes) {
    const d = depth.get(n.id) ?? 0;
    const col = cols.get(d) ?? [];
    col.push(n);
    cols.set(d, col);
  }
  const maxCol = Math.max(0, ...cols.keys());
  const tallest = Math.max(1, ...Array.from(cols.values(), (c) => c.length));

  const placed: Placed[] = [];
  for (const [d, group] of Array.from(cols.entries()).sort((a, b) => a[0] - b[0])) {
    // Stable order inside a column: newest first, matching the list screen.
    group.sort((a, b) => (a.signed_at < b.signed_at ? 1 : -1));
    const colH = group.length * NODE_H + (group.length - 1) * ROW_GAP;
    const fullH = tallest * NODE_H + (tallest - 1) * ROW_GAP;
    const top = PAD + (fullH - colH) / 2;
    group.forEach((n, i) => {
      placed.push({
        node: n,
        x: PAD + d * (NODE_W + COL_GAP),
        y: top + i * (NODE_H + ROW_GAP),
      });
    });
  }
  return {
    placed,
    w: PAD * 2 + (maxCol + 1) * NODE_W + maxCol * COL_GAP,
    h: PAD * 2 + tallest * NODE_H + (tallest - 1) * ROW_GAP,
  };
}

function truncate(s: string, n: number): string {
  return s.length <= n ? s : `${s.slice(0, n - 1)}…`;
}

function shortDate(iso: string): string {
  return new Date(iso).toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
    year: "2-digit",
  });
}

/** Two lines of wrapped SVG text, since <text> does not wrap. */
function wrap(s: string, per: number, lines: number): string[] {
  const words = s.split(/\s+/);
  const out: string[] = [];
  let cur = "";
  for (const w of words) {
    if ((cur + " " + w).trim().length > per) {
      out.push(cur.trim());
      cur = w;
      if (out.length === lines) break;
    } else {
      cur = `${cur} ${w}`;
    }
  }
  if (out.length < lines && cur.trim()) out.push(cur.trim());
  if (out.length === lines) {
    const joined = out.join(" ");
    if (joined.length < s.length) out[lines - 1] = truncate(out[lines - 1], per);
  }
  return out.slice(0, lines);
}

export function GraphCanvas({ data, teamId }: { data: GraphView; teamId: string }) {
  const [selected, setSelected] = useState<string | null>(null);
  const [activeConstraint, setActiveConstraint] = useState<string | null>(null);

  const { placed, w, h } = useMemo(() => place(data.nodes, data.edges), [data.nodes, data.edges]);
  const pos = useMemo(() => new Map(placed.map((p) => [p.node.id, p])), [placed]);

  const constraintHighlight = useMemo(() => {
    if (!activeConstraint) return null;
    const c = data.constraints.find((x) => x.id === activeConstraint);
    return c ? new Set(c.decision_ids) : null;
  }, [activeConstraint, data.constraints]);

  const neighbours = useMemo(() => {
    if (!selected) return null;
    const s = new Set<string>([selected]);
    for (const e of data.edges) {
      if (e.from === selected) s.add(e.to);
      if (e.to === selected) s.add(e.from);
    }
    return s;
  }, [selected, data.edges]);

  const focus = constraintHighlight ?? neighbours;
  const chosen = selected ? data.nodes.find((n) => n.id === selected) : null;
  const related = useMemo(
    () =>
      selected
        ? data.edges
            .filter((e) => e.from === selected || e.to === selected)
            .map((e) => ({
              kind: e.kind,
              other: e.from === selected ? e.to : e.from,
              outgoing: e.from === selected,
            }))
        : [],
    [selected, data.edges],
  );
  const titleOf = (id: string) =>
    data.nodes.find((n) => n.id === id)?.title ?? "Withheld decision";

  if (data.nodes.length === 0) {
    return (
      <Card className="py-16 text-center text-sm text-ink-muted">
        No decisions you can read in this project yet.
        {data.withheld.rows > 0 && (
          <div className="mt-2 font-medium text-warn">
            {data.withheld.rows} decision(s) exist above your visibility tier.
          </div>
        )}
      </Card>
    );
  }

  return (
    <div className="space-y-5">
      <Card className="overflow-auto">
        <svg
          width={Math.max(w, 640)}
          height={Math.max(h, 260)}
          role="img"
          aria-label="Decision graph"
        >
          <defs>
            {Object.entries(EDGE_STYLE).map(([kind, s]) => (
              <marker
                key={kind}
                id={`arrow-${kind}`}
                viewBox="0 0 10 10"
                refX="9"
                refY="5"
                markerWidth="6"
                markerHeight="6"
                orient="auto-start-reverse"
              >
                <path d="M 0 0 L 10 5 L 0 10 z" fill={s.stroke} />
              </marker>
            ))}
          </defs>

          {data.edges.map((e) => {
            const a = pos.get(e.from);
            const b = pos.get(e.to);
            if (!a || !b) return null;
            // from → to reads "from depends on to", and `to` sits to the LEFT,
            // so the line leaves from's left edge and arrives at to's right.
            const x1 = a.x;
            const y1 = a.y + NODE_H / 2;
            const x2 = b.x + NODE_W;
            const y2 = b.y + NODE_H / 2;
            const mid = (x1 + x2) / 2;
            const style = EDGE_STYLE[e.kind];
            const dim = focus ? !(focus.has(e.from) && focus.has(e.to)) : false;
            return (
              <g key={e.id} opacity={dim ? 0.1 : 1}>
                <path
                  d={`M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}`}
                  fill="none"
                  stroke={style.stroke}
                  strokeWidth={1.6}
                  strokeDasharray={style.dash}
                  markerEnd={`url(#arrow-${e.kind})`}
                />
                <title>{EDGE_LABEL[e.kind]}</title>
              </g>
            );
          })}

          {placed.map(({ node, x, y }) => {
            const dim = focus ? !focus.has(node.id) : false;
            const isSelected = node.id === selected;
            const superseded = node.state === "superseded";
            const titleLines = wrap(node.title ?? "Withheld — above your tier", 34, 2);
            const alts = node.alternatives?.length ?? 0;
            return (
              <g
                key={node.id}
                transform={`translate(${x},${y})`}
                opacity={dim ? 0.18 : 1}
                onClick={() => {
                  setActiveConstraint(null);
                  setSelected(isSelected ? null : node.id);
                }}
                style={{ cursor: "pointer" }}
                tabIndex={0}
                role="button"
                aria-label={node.title ?? "Withheld decision"}
                onKeyDown={(ev) => {
                  if (ev.key === "Enter" || ev.key === " ") {
                    ev.preventDefault();
                    setSelected(isSelected ? null : node.id);
                  }
                }}
              >
                <rect
                  width={NODE_W}
                  height={NODE_H}
                  rx={10}
                  fill={TIER_FILL[node.tier] ?? "#f8fafc"}
                  stroke={isSelected ? "#0f172a" : (TIER_STROKE[node.tier] ?? "#cbd5e1")}
                  strokeWidth={isSelected ? 2 : 1.2}
                  strokeDasharray={superseded ? "5 3" : undefined}
                />
                {/* Tier stripe: the one piece of the card readable at a glance
                    from across a room, which is how a screenshot gets read. */}
                <rect
                  width={4}
                  height={NODE_H}
                  rx={2}
                  fill={TIER_TEXT[node.tier] ?? "#94a3b8"}
                  opacity={0.9}
                />

                {titleLines.map((line, i) => (
                  <text
                    key={i}
                    x={16}
                    y={22 + i * 15}
                    fontSize={12.5}
                    fontWeight={600}
                    fill="#0f172a"
                  >
                    {line}
                  </text>
                ))}

                <text x={16} y={titleLines.length === 2 ? 55 : 42} fontSize={10.5} fill="#475569">
                  {truncate(node.choice ?? "— withheld —", 40)}
                </text>

                <line
                  x1={16}
                  y1={NODE_H - 32}
                  x2={NODE_W - 14}
                  y2={NODE_H - 32}
                  stroke="#e2e8f0"
                />

                <text x={16} y={NODE_H - 17} fontSize={9.5} fill={TIER_TEXT[node.tier]}>
                  {node.tier}
                </text>
                <text x={16} y={NODE_H - 6} fontSize={9} fill="#94a3b8">
                  {alts > 0 ? `${alts} rejected · ` : ""}
                  {node.signer_role ? `${node.signer_role} · ` : ""}
                  {shortDate(node.signed_at)}
                </text>
                {superseded && (
                  <text
                    x={NODE_W - 14}
                    y={NODE_H - 6}
                    fontSize={9}
                    fill="#94a3b8"
                    textAnchor="end"
                  >
                    superseded
                  </text>
                )}
                {node.fields_withheld?.length ? (
                  <text
                    x={NODE_W - 14}
                    y={NODE_H - 17}
                    fontSize={9}
                    fill="#b45309"
                    textAnchor="end"
                  >
                    {node.fields_withheld.length} withheld
                  </text>
                ) : null}
                <title>{node.title ?? "Withheld — above your visibility tier"}</title>
              </g>
            );
          })}
        </svg>
      </Card>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-1 text-2xs text-ink-muted">
        {(Object.keys(EDGE_STYLE) as LinkKind[]).map((k) => (
          <span key={k} className="flex items-center gap-1.5">
            <svg width="24" height="8" aria-hidden>
              <line
                x1="0"
                y1="4"
                x2="24"
                y2="4"
                stroke={EDGE_STYLE[k].stroke}
                strokeWidth="2"
                strokeDasharray={EDGE_STYLE[k].dash}
              />
            </svg>
            {EDGE_LABEL[k]}
          </span>
        ))}
        <span className="ml-auto italic">Click a decision to see what it rejected.</span>
      </div>

      {chosen && (
        <Card>
          <CardHead
            title={chosen.title ?? "Withheld — above your visibility tier"}
            hint="The whole decision: what was chosen, what was not, who committed to it and when."
            right={
              <div className="flex items-center gap-2">
                <TierBadge tier={chosen.tier} small />
                <Link
                  href={`/decisions/${chosen.id}?team_id=${teamId}`}
                  className="text-xs font-medium text-primary hover:underline"
                >
                  Full record →
                </Link>
              </div>
            }
          />
          <div className="grid gap-5 p-5 md:grid-cols-3">
            <div className="space-y-4 md:col-span-2">
              <Field label="Chosen" withheld={chosen.fields_withheld?.includes("choice")}>
                <p className="rounded-lg border border-ok/30 bg-ok-muted/50 px-3 py-2">
                  {chosen.choice}
                </p>
              </Field>
              <Field
                label="Alternatives rejected"
                withheld={chosen.fields_withheld?.includes("alternatives")}
              >
                {chosen.alternatives?.length ? (
                  <ul className="space-y-1.5">
                    {chosen.alternatives.map((a, i) => (
                      <li
                        key={i}
                        className="rounded-lg border border-border bg-surface-muted px-3 py-2 text-ink-muted line-through decoration-ink-faint/60"
                      >
                        {a}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <span className="italic text-ink-faint">
                    None recorded — the proposal named no other option.
                  </span>
                )}
              </Field>
            </div>

            <div className="space-y-4">
              <Field label="Decided">
                <dl className="space-y-1.5 text-sm">
                  <div className="flex justify-between gap-3">
                    <dt className="text-ink-muted">When</dt>
                    <dd className="nums text-right">
                      {new Date(chosen.signed_at).toLocaleDateString(undefined, {
                        day: "numeric",
                        month: "long",
                        year: "numeric",
                      })}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-3">
                    <dt className="text-ink-muted">Authority</dt>
                    <dd className="text-right font-mono text-xs">
                      {chosen.signer_role ?? "—"}
                    </dd>
                  </div>
                  {chosen.signed_by && (
                    <div className="flex justify-between gap-3">
                      <dt className="text-ink-muted">Reviewed &amp; signed by</dt>
                      <dd className="truncate text-right text-xs font-medium">
                        {chosen.signed_by_name ?? chosen.signed_by}
                      </dd>
                    </div>
                  )}
                </dl>
              </Field>

              {related.length > 0 && (
                <Field label="Connected to">
                  <ul className="space-y-1">
                    {related.map((r, i) => (
                      <li key={i} className="text-xs">
                        <span className="text-ink-muted">
                          {r.outgoing ? EDGE_LABEL[r.kind] : `is ${EDGE_LABEL[r.kind]} by`}
                        </span>{" "}
                        <button
                          type="button"
                          onClick={() => setSelected(r.other)}
                          className="font-medium text-primary hover:underline"
                        >
                          {truncate(titleOf(r.other), 38)}
                        </button>
                      </li>
                    ))}
                  </ul>
                </Field>
              )}

              {chosen.state === "superseded" && (
                <Pill tone="muted">Superseded by a later decision</Pill>
              )}
            </div>
          </div>
        </Card>
      )}

      {data.constraints.length > 0 && (
        <Card>
          <CardHead
            title="Constraints"
            hint="Click one to light up every decision it shaped. This is the question that gets asked when a constraint changes — and the reason constraints are nodes rather than a list of strings on each decision."
          />
          <ul className="flex flex-wrap gap-2 p-5">
            {data.constraints.map((c) => (
              <li key={c.id}>
                <button
                  type="button"
                  onClick={() => {
                    setSelected(null);
                    setActiveConstraint(activeConstraint === c.id ? null : c.id);
                  }}
                  className={`rounded-full border px-3 py-1 text-xs transition ${
                    activeConstraint === c.id
                      ? "border-ink bg-ink text-ink-inverse"
                      : "border-border bg-surface-muted text-ink-soft hover:border-border-strong"
                  }`}
                >
                  {c.label}
                  <span className="nums ml-1.5 opacity-60">{c.degree}</span>
                </button>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
