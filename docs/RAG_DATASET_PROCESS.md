# Automated RAG dataset process (proposed)

This is a proposal for building a larger evaluation dataset with little manual work. **The first run is recorded in the [evaluation set report](PHASE_7A2_EVALUATION_SET.md).** It replaces the human-written holdout proposed in [Milestone 1](PHASE_7A1_MILESTONE_1.md), following the owner's decision of 2026-11-01.

**True isolation cannot be enforced in this Claude Code environment.** Any dataset from this process is a **provisional AI-labelled evaluation set**. It can show that one strategy looks better than another on synthetic questions. It cannot be reported as independent validation.

## What can and cannot be isolated

| Requirement | Enforceable here? | Why |
| --- | --- | --- |
| Labeller starts without this conversation | Yes | A fresh-context agent does not inherit the chat |
| Labeller is given only runbooks, guide and questions | Partly | The prompt can scope this, but the agent can still reach other files |
| Labeller cannot read scores, reports or author answers | **No, not by default** | Agents share one filesystem. A staged folder lowers the risk, and restricting tools may help, but that is **not verified** here |
| Tuning session never sees holdout rows | **No** | It is a rule. A local agent with file access could read a plaintext file |
| Holdout unreadable without you | Yes, if encrypted | Only with a passphrase you never give an agent. Not yet tried |
| Independent judgement | **No** | Every pass comes from related models with correlated habits. A second pass measures consistency, not truth |
| Questions resemble real incidents | **No** | Claude-written paraphrases reflect how Claude paraphrases, so tuning may fit that style |

## Process

Each step records its inputs and outputs in the dataset manifest.

```text
1 Pin inputs -> 2 Generate -> 3 Screen -> 4 Split -> 5 Label twice -> 6 Resolve -> 7 Freeze -> 8 Evaluate once
```

### 1. Pin inputs

Record the corpus fingerprint, guide version (2 or later), class quotas, generation prompt hash, model ID, and split salt. You create the salt, and it is not shown to tuning work.

### 2. Generate questions

A fresh-context generator writes questions and a target class. It writes no labels.

| Class | Generator sees | Constraint |
| --- | --- | --- |
| Paraphrase | One runbook's symptoms | Must avoid the runbook's distinctive terms |
| Technical symptom | One runbook's symptoms and procedures | Invented identifiers and values only |
| Near-domain negative | Runbook titles only | Must fall outside what the corpus covers |
| Off-topic negative | Runbook titles only | Include shared-word traps such as `memory` |
| Ambiguous | Category names only | Must leave several causes open |
| Multi-document | Two runbooks | Must truly need both |

### 3. Screen deterministically

A script removes near-duplicates of regression, pilot and earlier questions, and over-long questions. It logs every rejection with a reason. **No retriever or gate runs here**, because filtering on engine behaviour would bias the set.

### 4. Split before labelling

Assign rows to development or holdout by a salted hash within each class, before any label exists. Holdout rows go straight to the sealed location. The generator reports counts only, so no question text returns to the tuning session.

### 5. Label in two separate passes

Two fresh-context passes label the shuffled questions on their own. Use different model tiers to add some variety.

| Labeller may see | Labeller must not see |
| --- | --- |
| Guide, all runbooks, unlabelled questions | Retrieval scores or outputs |
| | Model or strategy outputs |
| | Tuning history and benchmark reports |
| | Target class, author intent, the other pass |

Give each pass a staged folder holding only the allowed files, and record a checksum of what it received. The guide's worked examples must come from outside the set being labelled, because a passing example can hand a labeller the answer. A test enforces this for pilot questions by exact text, so a close rewording still needs a human eye.

### 6. Resolve disagreements by rule

| Case | Result |
| --- | --- |
| Passes agree | Accepted |
| Differ only on primary versus supporting | Accepted, using the narrower primary set, and marked `role_disputed` |
| Same primary set, different supporting documents | Accepted with the shared supporting set, and marked `supporting_disputed`. Added before the first run |
| Both passes contradict the intended class | Dropped as `target_mismatch`, for example a near-domain negative both call answerable. Added before the first run |
| Differ on answerability or documents | Marked `contested`. Left out of headline metrics and reported separately |

No model decides a contested row. Report pass-to-pass consistency, and do not call it inter-annotator agreement.

### 7. Freeze

Run the validator, record checksums, and mark every row:

| Field | Value |
| --- | --- |
| `query_source` | `ai-generated` |
| `label_source` | `ai-generated` |
| `independent_human_labels` | `false` |
| `evaluation_status` | `provisional` |

Commit only development rows and the holdout manifest. Keep the holdout outside the repository, encrypted, and freeze it before any optimization begins.

### 8. Evaluate once

1. Name at most three candidates before opening the holdout.
2. You run a one-shot evaluator that prints aggregate metrics only.
3. Record each opening. After one, new tuning needs a new holdout.

## Proposed size

| Set | Rows | Notes |
| --- | --- | --- |
| Development | About 130, plus the 30 pilot rows | Visible to tuning |
| Provisional holdout | 130 | At least 35 confirmed negatives after labelling |

Contested rows reduce the usable count, so generate about 20% more than needed.

## Optional upgrade: a small human audit

You do not need to label everything to get real outside evidence. Reviewing a random sample of 20 to 30 accepted labels would estimate the AI label error rate. It is the only step here that adds judgement from outside the model. I recommend it even at small scale, and it would be reported as a sample audit, not as full human labelling.

## What this process can claim

| Allowed | Not allowed |
| --- | --- |
| "On a provisional AI-labelled set, strategy A scored X with interval Y" | "Independently validated" |
| "Two AI passes agreed on N% of rows" | "Human-verified labels" |
| "Paraphrase recall improved on synthetic questions" | "Will improve on real incidents" |
| | "Statistically significant" without a suitable paired test |

## Boundaries

This process uses no Cominty calls, live agents, MCP changes, model downloads, or corpus changes. Agent passes do use your Claude Code plan.
