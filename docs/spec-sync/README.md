# spec-sync: alignment notes between Shared-Specification and the code

`Shared-Specification.md` (v1) is the single source of truth for cross-service rules. While
building, we find things the spec does not cover, places where the spec and the repo disagree,
and things worth improving. This folder collects them in one place so that A and B both see
them before merging, instead of each side quietly changing things and ending up in conflict.

Rules (following spec section 6: "cross-service changes are confirmed by both sides"):

- **Record every inconsistency**: spec vs code, spec vs docs, doc vs doc, including small
  slips on the other side. Write it down so the other person knows. Never edit the other
  person's files without asking.
- Each item states: what the spec says, what the repo does today, who is affected, and the
  decision or proposal.
- **If it only affects your own service**, the owner of that service decides and records it
  here so the other person knows.
- **If it affects the other side or a shared file** (API, key file, docker-compose, CDK, the
  other person's tests), it can only be a "proposal". The status changes, and code changes,
  only after both sides agree.
- Once agreed, update `Shared-Specification.md` with the outcome and mark the item here as
  "merged into spec".

## Status labels

| Label | Meaning |
|---|---|
| 🟢 Decided | Affects only the author's own service; already decided |
| 🟡 Proposal | Affects the other side or a shared file; waiting for the other side to agree |
| 🟡 Suggestion | A small slip or doc inconsistency on the other side; a fix is attached, the other side applies it |
| ⚪ Open | Neither side has an answer yet |
| ✅ Done | A decided item that its owner has already finished in their own code |
| ✅ Merged into spec | Already written into Shared-Specification.md |

## Records

| File | Author | Date |
|---|---|---|
| [person-a-findings-2026-12-15.md](person-a-findings-2026-12-15.md) | Person A (conversation) | 2026-12-15 |
| [person-b-response-2026-12-16.md](person-b-response-2026-12-16.md) | Person B (gateway) | 2026-12-16 |
| [person-a-reply-2026-12-16.md](person-a-reply-2026-12-16.md) | Person A (conversation) | 2026-12-16 |
