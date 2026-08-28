# Capability Artifact Contract

The capability artifact is the contract between the discovery/replay system and any caller
(human reviewer or calling AI agent) — spec FR-006, FR-015 [R2.1, R2.2, R2.3, R2.4, R2.5, R2.6,
R2.7, R2.8]. This document describes its shape;
the authoritative, machine-checkable version is a JSON Schema generated from the `CapabilitySpec`
Pydantic model (see `data-model.md`) at `src/cua/artifact/schema_export.py` and committed under
`artifact/schema/capability.schema.json`. This markdown file must stay in sync with that schema
by construction (the schema is generated *from* the same model this file describes — there is
only one source of truth, the Pydantic model).

## File layout

```text
capabilities/
├── <name>/
│   ├── v1.yaml
│   ├── v2.yaml            # new draft after re-discovery (FR-049)
│   └── overrides/
│       └── <institution_id>.yaml
```

## Shape (YAML, illustrative — see `data-model.md` for exact field types)

```yaml
name: lookup-member-balance
version: 1
schema_version: "1.0"
content_hash: "sha256:..."
review_state: draft            # draft | approved
source_application: mock-legacy-cu-console
source_application_version: variant-a@1.0
goal_description: >
  Look up a member by ID and read their current savings balance.

input_parameters:
  - name: member_id
    type: string
    required: true
    validation: { pattern: "^[0-9]{4,10}$" }
    secret: false
    description: The credit union member ID to search for.

outputs:
  - name: savings_balance
    type: string
    description: Current savings balance as displayed on the member detail page.

steps:
  - index: 0
    action_template: { kind: navigate, url: "{target_entry_point}" }
    checkpoint:
      description: Search page loaded
      condition: { kind: element_present, signals_ref: search_input }
    human_confirmed_when_recorded: true
  - index: 1
    action_template:
      kind: type
      target:
        label: Member ID search field
        frame_path: []
        signals:
          - { kind: accessible_name, value: "Member ID", robustness_rank: 0 }
          - { kind: dom_id, value: "memberIdInput", robustness_rank: 1 }
      value: "{member_id}"
    checkpoint:
      description: Member ID entered
      condition: { kind: field_value_equals, target_label: "Member ID search field", value: "{member_id}" }
    human_confirmed_when_recorded: true
  # ... remaining steps ...

success_condition:
  description: Savings balance visible on member detail page
  condition: { kind: element_present, signals_ref: savings_balance_field }

known_outcomes:
  - code: MEMBER_NOT_FOUND
    description: "No such member" result page shown after search
    detection: { kind: text_present, value: "No member found" }
  - code: PERMISSION_DENIED
    description: Permission-denial screen shown
    detection: { kind: text_present, value: "not authorized" }

recovery_policies:
  - trigger: { kind: text_present, value: "Session expired" }
    action: { kind: navigate, url: "{target_entry_point}" }
    max_attempts: 1

created_at: "2026-08-22T00:00:00Z"
approved_at: null
approved_by: null
```

## Guarantees this contract makes to a calling agent

1. `input_parameters` and `outputs` are fully typed — a caller can validate its own arguments
   before invoking replay and knows the exact shape of what it gets back (FR-009, FR-010).
   [R2.4, R2.5]
2. `known_outcomes` are enumerable ahead of time — a caller can branch on `ReplayResult.code`
   without having previously seen that outcome occur (FR-012, FR-024). [R2.6, R3.5]
3. `review_state: approved` is the caller's signal that this artifact is safe to invoke
   unattended, including any risky/irreversible step it contains (FR-048, FR-030). A `draft`
   artifact should not be invoked unattended in a production context. [R2.7, R4.3]
4. No field in this document — and no field the generator ever emits — contains a secret value.
   Parameters marked `secret: true` are referenced only by name; their values are supplied at
   replay time and resolved from the environment, never written back into the artifact (FR-031).
   [R4.4, N2]

## Institution override shape [R7.2]

```yaml
applies_to_name: lookup-member-balance
institution_id: variant-b
target_overrides:
  "1":   # StepSpec.index as string key
    - { kind: accessible_name, value: "Acct Holder ID", robustness_rank: 0 }
    - { kind: dom_id, value: "acctHolderId", robustness_rank: 1 }
outcome_overrides:
  MEMBER_NOT_FOUND:
    kind: text_present
    value: "Account holder not on file"
checkpoint_overrides:
  "2":   # StepSpec.index as string key, same convention as target_overrides
    kind: text_present
    value: "Acct Holder: Jordan Rivera"
success_condition_override:
  kind: text_present
  value: "Acct Holder: Jordan Rivera"
```

Loading an artifact for a given `institution_id` merges the override's `target_overrides`,
`outcome_overrides`, `checkpoint_overrides`, and `success_condition_override` over the base
artifact's `steps[*].action_template.target.signals`, `known_outcomes[*].detection`,
`steps[*].checkpoint.condition`, and `success_condition.condition` respectively; step order,
parameters, and outputs are always untouched — this is what "patch, not re-record" means
(FR-018). `checkpoint_overrides`/`success_condition_override` are a deliberate extension
beyond FR-018's literal wording ("control targets or business-outcome definitions"): a
per-step checkpoint or the overall success condition can be exactly as institution-specific
as a business-outcome's `text_present` detection once it's built from real on-screen content
rather than a `url_matches` that happens to be constant on a `<frameset>` app — see
`/REPORT.md` Heterogeneity & multi-tenant for the live-verified example
(`capabilities/lookup-member-balance/overrides/variant_b.yaml`) and the reasoning for treating
this as necessary infrastructure for FR-018/R7.2 rather than unrelated new scope.
