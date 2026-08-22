<!-- SPECKIT START -->
For additional context about technologies to be used, project structure,
shell commands, and other important information, read the current plan:
`specs/001-computer-use-automation/plan.md` (see also `research.md`, `data-model.md`,
`contracts/`, and `quickstart.md` in that same directory).

<!-- SPECKIT END -->

# Ground truth

The authoritative requirements for this repository are in `docs/assignment.pdf`
(verbatim text extraction: `docs/assignment.md`). Every requirement is indexed with
a stable ID in `docs/requirements-traceability.md`.

These files are READ-ONLY inputs. NEVER edit them to match the implementation.

Before writing any spec, plan, task list or implementation:
- Read `docs/requirements-traceability.md`.
- Any work you produce must map to at least one requirement ID (R*, N*, D*).
- Never drop, merge, soften or reinterpret a requirement to make implementation easier.
  If a requirement is being deliberately thinned, keep a real seam, mark the row in the
  traceability table, and record it under `Cuts` in `/REPORT.md`.
- Never add scope that maps to no requirement ID. The brief explicitly does NOT reward
  feature breadth, framework name-dropping, or scaling infrastructure (queues, clusters,
  multi-tenant plumbing). Multi-tenant and desktop support are DESIGNED FOR, NOT BUILT.
- When a decision is under-specified, the brief says: make a decision and say why.
/spe  Record the reasoning in `/REPORT.md` at the time you make it, not retroactively.

Update the Status column in `docs/requirements-traceability.md` as work lands, and cite
the file or module that satisfies each row. A row is not done without evidence.
