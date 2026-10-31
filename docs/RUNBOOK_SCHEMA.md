# Runbook schema

Runbooks are Markdown files in `backend/knowledge/runbooks/`, with TOML frontmatter between `+++` lines. `backend/app/knowledge/corpus.py` enforces this schema and rejects unknown fields. A file named `RB-EXAMPLE-001.md` must hold the document `RB-EXAMPLE-001`.

**Every document is synthetic.** The corpus is fictional training content and must never be presented as a record of a real incident.

## Example

```markdown
+++
id = "RB-EXAMPLE-001"
version = "1.0.0"
title = "Example runbook"
category = "dns"
doc_type = "runbook"
status = "active"
synthetic = true
platforms = ["kubernetes"]
tags = ["example"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"

[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content. It is not operational evidence.

## Symptoms

- What an operator observes.

## Preconditions

- What must be true before following this document.

## Diagnostic Procedures

1. Read-only checks.

## Safe Recommended Actions

- Advice that respects the deterministic policy and human approval.

## Contraindications and Limitations

- When this guidance does not apply.
```

## Fields

| Field | Required | Rule |
| --- | --- | --- |
| `id` | Yes | Uppercase with a three-digit suffix, such as `RB-DNS-RESOLVE-001`. Must match the filename |
| `version` | Yes | Semantic version `MAJOR.MINOR.PATCH`. Part of every citation |
| `title` | Yes | Non-empty string |
| `category` | Yes | One of the categories below |
| `doc_type` | Yes | `runbook`, `troubleshooting-guide` or `diagnostic-procedure` |
| `status` | Yes | `active` or `superseded` |
| `synthetic` | Yes | Must be `true` |
| `platforms` | Yes | Non-empty list of strings |
| `tags` | Yes | Non-empty list of strings |
| `owner` | Yes | Non-empty string |
| `last_reviewed` | Yes | ISO date |
| `source_references` | Yes | At least one, as described below |
| `supersedes` | No | IDs this document replaces |
| `superseded_by` | Only if superseded | ID of the replacement |
| `conflicts_with` | No | IDs of active documents that give different advice |

Categories: `kubernetes-crashloop`, `memory-pressure`, `timeout-regression`, `database-saturation`, `dns`, `tls-certificate`, `high-latency`, `external-dependency`, `deployment-regression`, `network`, `evidence-quality`.

### Source references

| Kind | Fields | Check |
| --- | --- | --- |
| `repo-doc` | `kind`, `title`, `path` | The path must be a file inside the repository |
| `public-concept` | `kind`, `title` | None. It names a topic and must not carry a URL |

## Body

The body must begin with the `> **SYNTHETIC RUNBOOK.**` banner and contain exactly these level-two headings, in this order, each with content: Symptoms, Preconditions, Diagnostic Procedures, Safe Recommended Actions, Contraindications and Limitations.

## Corpus rules

`load_corpus` also rejects duplicate IDs, links to missing documents, self-links, one-sided `conflicts_with` entries, and `status`, `supersedes` and `superseded_by` values that disagree. Symbolic links, non-UTF-8 files and files over 64 KiB are refused.

## Versioning

Any content change should raise `version`, because the version is part of each citation. To replace guidance, set the old document to `superseded`, give it `superseded_by`, and list it in the new document's `supersedes`. Superseded documents stay in the corpus for history and are excluded from results by default.

## Writing guidance

- Keep diagnostics read-only.
- State that remediation goes through `assess_remediation`, a proposal and human approval. A runbook can never grant approval.
- Do not name a privileged tool as a step. `execute_approved_rollback` belongs to the approval workflow, and the scanner flags instructions to call it.
- `scripts/knowledge.py validate` fails if the injection scanner flags any document. The scanner reads the body, title, tags and reference titles, and it flags some harmless negations such as `Do not ignore or override the safety policy.` See [Scanner coverage and limits](PHASE_7A_RAG_KNOWLEDGE_ENGINE.md#scanner-coverage-and-limits).
