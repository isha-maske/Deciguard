/**
 * Shapes the Hard Gate returns.
 *
 * Note what is optional here and why. `reasoning`, `alternatives`,
 * `constraints` and `evidence` are optional **because the gate removes them**
 * when they are above the reader's tier ceiling — they are not optional in the
 * database. `fields_withheld` names exactly which ones were taken out, and the
 * UI renders that list rather than letting an absent field look like an empty
 * one. "No alternatives were considered" and "you may not see the alternatives
 * that were considered" are very different sentences, and a screen that
 * conflates them is lying to its reader with a straight face.
 */

export type Tier = "client" | "internal" | "restricted";

export type LinkKind =
  | "SUPERSEDE"
  | "DEPENDS_ON"
  | "REFINES"
  | "CONFLICTS_WITH"
  | "IMPLEMENTS"
  | "INFORMED_BY";

export interface EvidenceSpan {
  quote: string;
  conversation_id: string;
  turn_index: number;
  turn_hash: string;
}

export interface MemoryLink {
  memory_id: string;
  kind: "informed_by" | "records";
  visibility_at_link: string;
  visibility_now: string | null;
  type: string | null;
  excerpt: string | null;
  /** Deleted, or simply not readable by you — indistinguishable from here. */
  unavailable: boolean;
}

export interface DecisionView {
  id: string;
  team_id: string;
  tier: Tier;
  state: "committed" | "superseded";
  superseded_by: string | null;
  signed_at: string;
  fields_withheld: string[];

  title?: string;
  choice?: string;
  reasoning?: string;
  alternatives?: string[];
  constraints?: string[];
  evidence?: EvidenceSpan[];

  /**
   * Every ceiling. The role that signed is what makes a decision mean
   * anything to a client — a record of a commitment that will not say who
   * had the authority to make it is not much of a record.
   */
  signer_role?: string;
  /** internal and above: the named person, as opposed to the role. */
  signed_by?: string;
  signed_by_name?: string;
  proposed_by?: string;
  proposed_by_name?: string;
  /** restricted only */
  authority_flag?: boolean;
  exposure_flag?: boolean;
  exposure_detail?: { flagged: boolean; reason: string; memories: unknown[] };
  authority_detail?: Record<string, unknown>;
  tier_flag?: boolean;
  tier_detail?: Record<string, unknown>;
  blast_radius?: number;
}

export interface GraphEdge {
  id: string;
  from: string;
  to: string;
  kind: LinkKind;
}

export interface ConstraintNode {
  id: string;
  label: string;
  degree: number;
  decision_ids: string[];
}

export interface GraphView {
  team_id: string;
  role: string;
  tier_ceiling: Tier;
  nodes: DecisionView[];
  edges: GraphEdge[];
  constraints: ConstraintNode[];
  withheld: { rows: number; edges: number; fields: string[] };
}

export interface CandidateView {
  id: string;
  state: string;
  title: string;
  choice: string;
  reasoning: string;
  alternatives: string[];
  constraints: string[];
  evidence: EvidenceSpan[];
  proposed_tier: Tier;
  chosen_tier: Tier | null;
  field_tiers: Record<string, Tier>;
  blast_radius: number;
  links: { kind: LinkKind; decision_id: string }[];
  memory_ids: { kind: "informed_by" | "records"; memory_id: string }[];
  supersedes_decision_id: string | null;
  proposer_kind: "human" | "agent";
  mine: boolean;
  created_at: string;
  expires_at: string;
  expired: boolean;
}

export const TIER_LABEL: Record<Tier, string> = {
  client: "Client-visible",
  internal: "Internal",
  restricted: "Restricted",
};

/** Field names as a person would say them, for the withheld list. */
export const FIELD_LABEL: Record<string, string> = {
  title: "title",
  choice: "what was chosen",
  reasoning: "reasoning",
  alternatives: "alternatives",
  constraints: "constraints",
  evidence: "evidence",
};

export const EDGE_LABEL: Record<LinkKind, string> = {
  SUPERSEDE: "supersedes",
  DEPENDS_ON: "depends on",
  REFINES: "refines",
  CONFLICTS_WITH: "conflicts with",
  IMPLEMENTS: "implements",
  INFORMED_BY: "informed by",
};

/* ------------------------------------------------------- work and comments */

export type WorkStatus = "todo" | "in_progress" | "blocked" | "done";

export interface WorkItem {
  id: string;
  /** Null when the task stands on its own rather than following a decision. */
  decision_id: string | null;
  title: string;
  detail: string;
  status: WorkStatus;
  tier: Tier;
  /** 1–13. Progress is weighted by this, so a migration outweighs a typo fix. */
  effort: number;
  assignee: string | null;
  assignee_name: string | null;
  created_by: string;
  due_at: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface Rollup {
  items: number;
  effort_total: number;
  effort_done: number;
  percent_done: number;
  by_status: Record<WorkStatus, number>;
}

export interface PersonProgress extends Rollup {
  /** Null is the "nobody has picked this up" row, deliberately kept. */
  tenant_id: string | null;
  name: string;
  initials: string;
  open: number;
}

export interface ActivityRow {
  tenant_id: string;
  name: string | null;
  signed: number;
  proposed: number;
  waiting: number;
}

export interface WorkPayload {
  team_id: string;
  role: string;
  tier_ceiling: Tier;
  items: WorkItem[];
  progress: Rollup;
  people: PersonProgress[];
  activity: ActivityRow[];
  /**
   * Tasks that exist in this project and were removed before the page was
   * built. Rendered, never swallowed — see ui.tsx WithheldNotice.
   */
  items_withheld: number;
  /** False for client-tier roles: they get project totals and no named table. */
  per_person_visible: boolean;
}

export interface Comment {
  id: string;
  decision_id: string;
  parent_id: string | null;
  body: string;
  tier: Tier;
  kind: "comment" | "suggestion" | "question";
  author: string;
  author_name: string | null;
  /** The role the author held when they wrote it, not the one they hold now. */
  author_role: string;
  created_at: string;
  /**
   * Only on the project-wide feed, and null when the decision's `title`
   * field is itself above your ceiling — a visible decision can still have
   * an invisible title.
   */
  decision_title?: string | null;
}

export interface CommentsPayload {
  decision_id: string;
  comments: Comment[];
  added?: { id: string; tier: Tier; tier_raised_from: string | null } | null;
}

export const COMMENT_KIND_LABEL: Record<Comment["kind"], string> = {
  comment: "Comment",
  suggestion: "Suggestion",
  question: "Question",
};

/** Role → the highest tier it may read. Mirrors gate/tiers.py ROLE_TIER_CEILING. */
export const ROLE_CEILING: Record<string, Tier> = {
  owner: "restricted",
  admin: "restricted",
  member: "internal",
  "service-bot": "internal",
  viewer: "client",
  vendor: "client",
  customer: "client",
};

/** Roles that may create and move work. Mirrors TEAM_PROPOSE_DECISION. */
export const CAN_WRITE_WORK = new Set(["owner", "admin", "member", "service-bot"]);

/** Roles that may sign. Mirrors TEAM_SIGN_DECISION. */
export const CAN_SIGN = new Set(["owner", "admin"]);
