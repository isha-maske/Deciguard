"""Tool descriptions for the DeciGuard governance tools (shown to AI clients)."""

from __future__ import annotations

from typing import Final

DECIGUARD_TOOL_DESCRIPTIONS: Final[dict[str, str]] = {
    "conversation_ingest": (
        "Retain conversation turns verbatim and get back the sha-256 hash of each. Call "
        "this BEFORE decision_propose: you cannot compute a turn hash yourself, and every "
        "evidence span is checked against the retained turn, so a proposal whose turns were "
        "never ingested is rejected. Send the turn text exactly as it appeared, unedited "
        "and untruncated — a paraphrase will not match the quote you cite. Turns are "
        "append-only: re-sending identical text is a no-op, re-sending different text at an "
        "index already used is an error."
    ),
    "decision_propose": (
        "Propose a decision for a project (team) as an unsigned draft. Capture proposes; "
        "it never commits. Requires at least one evidence span (verbatim quote, conversation "
        "id, turn index, sha-256 hash of the turn from conversation_ingest). Every span is "
        "verified against the retained transcript: the quote must appear in that turn, "
        "character for character, or the proposal is refused with unverified_evidence. "
        "Quote what was said; do not tidy it up. Optionally propose links to other "
        "decisions, and memory_ids for memories this decision was built on or that "
        "restate it — both are created only when a human signs this one. A human with "
        "signing rights must review and sign before any of it becomes a permanent record. "
        "Agents may propose, never sign."
    ),
    "decision_memories": (
        "Cross-reference decisions with the memory store. Give decision_id for the memories "
        "a decision was built on, memory_id for the decisions that govern a memory, or "
        "scan_text (signers only) for team-visible memories that look like they restate a "
        "decision under review. Memories have no visibility tier -- any member of the "
        "project can read a team-visible memory whatever their role -- so a memory that "
        "states an internal or restricted decision is an ungoverned copy of it. That is "
        "what this tool is for finding."
    ),
    "decision_queue": (
        "List the drafts in a project that are waiting for a human: your own proposals, "
        "and — if you have signing rights — everyone's. Use it to check whether something "
        "you proposed has been signed, rather than proposing it again."
    ),
    "decision_link": (
        "Record that one committed decision depends on, refines, implements, conflicts "
        "with, or was informed by another. Requires signing rights: an edge is an assertion "
        "about two signed records and carries their weight. Agents propose links inside "
        "decision_propose instead. DEPENDS_ON, REFINES and IMPLEMENTS must stay acyclic."
    ),
    "decision_graph": (
        "Read the decision graph through the Hard Gate: the whole project, the "
        "neighbourhood of one decision (decision_id + depth), or every decision a "
        "constraint shaped (constraint_id). An edge is returned only when both of its "
        "decisions are visible to you, so the graph never reveals the existence of a "
        "decision above your tier ceiling. The reply states how many rows and edges were "
        "withheld, so you know the graph you have is partial."
    ),
    "decision_review": (
        "Open a proposed draft for review, or reject it. Requires signing rights in the "
        "project. While opening, the reviewer may adjust the visibility tier "
        "(client / internal / restricted) and per-field tiers."
    ),
    "decision_sign": (
        "Sign a draft that is under review. The signature, the permanent decision record, "
        "the SUPERSEDE edge (if any) and the ledger entry are written in one transaction: "
        "all or nothing. Authority and tier mismatches raise advisory flags; they never "
        "block the signature. Requires signing rights; agents cannot sign."
    ),
    "decision_get": (
        "Read one committed decision through the Hard Gate. Rows and fields above your "
        "role's tier ceiling are removed before you see them. A decision that does not "
        "exist and one you may not see look identical."
    ),
    "decision_list": (
        "List committed decisions in a project through the Hard Gate, newest first. "
        "Superseded decisions are hidden unless include_superseded is true."
    ),
    "authority_set": (
        "Set the maximum blast radius a role may sign in a project, effective from a given "
        "time. Grants are never edited: the open grant is closed and a new one opened, so "
        "authority at any past signing time can be recovered. Requires owner or admin."
    ),
    "work_list": (
        "Tasks in a project, with progress, through the Hard Gate. A task attached to a "
        "decision is only visible when that decision is, so the task board cannot reveal "
        "a decision the graph withheld. Progress is calculated over the tasks you can see "
        "and items_withheld says how many you cannot — do not present the percentage as "
        "the project's true completion without saying which set it covers. per_person_visible "
        "is false for client-tier roles (viewer, customer, vendor); they get project totals "
        "and no named breakdown."
    ),
    "work_upsert": (
        "Create a task, or move an existing one (pass item_id). Use this after a decision "
        "is signed to record what it actually requires doing, linking it with decision_id. "
        "A task linked to a decision is raised to at least that decision's tier — "
        "tier_raised_from in the response says when that happened, and it is not an error. "
        "Requires a role that may propose decisions (owner, admin, member, service-bot); "
        "viewers, customers and vendors cannot create work."
    ),
    "decision_comments": (
        "Read the discussion on a decision, and optionally add to it by passing body. "
        "Each comment carries its own tier, so a client's question and the team's internal "
        "reply live in one thread and reach different people. A comment is raised to at "
        "least the decision's tier, and a reply to at least its parent's — you cannot answer "
        "an internal question in public. Comments are append-only: there is no edit and no "
        "delete. Anyone who can read the decision can comment on it, customers included."
    ),
    "project_status_set": (
        "Set a project's completion status, summary and open items. Requires owner or admin."
    ),
    "project_status_get": (
        "Ask whether a project is completed. Viewers, customers and vendors receive only "
        "Yes or No. Members also see open items. Owners and admins see the full status."
    ),
}
