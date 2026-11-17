# Phase 7A.4 private reviewer package

**Preparation only.** The committed JSONL templates in `docs/templates/phase-7a4/` are empty. Copy them to an owner-controlled location outside any Git checkout before collecting material. Never fill the committed copies.

The collection owner keeps the complete private `questions.jsonl` with one JSON object per line:

```text
id, query, origin, origin_detail, author_id, collection_batch, scenario_tags,
poison_fixture_ids, poison_rationale
```

`origin` must be `human_written`; `origin_detail` should state the human source type without personal or customer data. `scenario_tags` is an array using the tags in the protocol. A poisoned case names one or more IDs from `backend/evaluation/rag/adversarial_runbooks/ADV-INJECT-*.md` and gives a factual owner rationale; other cases use an empty fixture list and rationale. The owner checks that the question makes the mapped fixture an evaluable distraction. Question authors cannot perform a first-pass review of their own questions. Do not expose origin metadata, class targets, scenario tags or poison mapping in reviewer copies. Give each reviewer only the question ID and wording, the [blind labeling guide](PHASE_7A4_BLIND_LABELING_GUIDE.md), the catalog at `backend/evaluation/rag_v2/pilot/runbook_catalog.md`, and read-only copies of `backend/knowledge/runbooks/`. Stage only these materials outside the development checkout. The blind guide retains the rules of Guide v2 but omits worked benchmark answers. Their first pass must be private from the other reviewer.

The catalog is the committed output of `scripts/rag_labels.py refresh`, rendered from the authoritative runbooks. Its SHA-256 is in the mandatory evaluator asset inventory; **do not refresh or edit it during collection**. The owner stages separate catalog copies for the first and second reviewer and records each copy's private location, reviewer ID, delivery time and SHA-256 in the owner-controlled package log. Pass those actual paths as `--reviewer-catalog-first` and `--reviewer-catalog-second` to `freeze`, `verify` and `preflight`. The tool requires both copies to match the pinned source bytes and each other, and records both hashes in the manifest. A missing, changed, substituted or symlinked copy fails verification. Check again immediately before delivery and before accepting labels; the CLI cannot prove what a human actually opened.

For the remaining reviewer inputs, the owner logs the staged blind guide hash against its manifest pin, each staged runbook's hash against its authoritative source file, and the ID/query-only question sheet hash against a sheet derived from the private complete question file. The manifest's corpus fingerprint covers the authoritative runbook content and metadata. Record delivery and access separately for each reviewer. Evidence references are checked against the pinned runbook IDs and section names; the owner checks that cited passages support the label and that adjudicators used the same approved package. Keep the package log with the private freeze evidence, outside Git.

Each first-pass JSONL object has these fields:

```text
id, query, query_class, answerability, primary_docs, supporting_docs,
expected_flag, confidence, labeler, notes, evidence_refs, disagreement_notes
```

Use the exact query text and a minimized human `labeler` ID. Document columns are semicolon-separated strings. `evidence_refs` is an array of `DOC-ID#Section` references; for a negative include `corpus-scan` and explain why the corpus cannot help. `disagreement_notes` is an empty string before comparing passes. Do not inspect retrieval outputs, BM25/neural scores, synonym rules, old answers or failure analysis. Mark uncertainty in confidence and notes; do not ask a model to decide.

After both first passes are closed, a separate human adjudicator receives only disputed rows and corpus evidence. Each adjudication JSONL object has:

```text
id, query_class, answerability, primary_docs, supporting_docs,
expected_flag, confidence, adjudicator, notes, evidence_refs,
disagreement_notes, resolution_reason
```

The adjudicator records what the two reviewers disagreed about and why corpus evidence supports the final label. Keep unresolved rows out of the freeze. A `screening-decisions.jsonl` row has `id` (the question ID, format `q-NNN`), `decision` (`retain` or `exclude`), `reviewer` and `reason`, one row per ID. It is required when wording resembles a visible development query. `exclude` means the question cannot appear in the final question file: validation rejects any excluded ID that is still present, whatever its lexical similarity. The excluded record may stay in the private screening file as audit history after the question is removed. `retain` only records the screener's judgment on a lexical overlap. It never overrides the rejection of an exact or near duplicate. Lexical similarity is a screening heuristic, not proof of semantic independence. A decision is bound to the ID, not the wording, so a revised or reserve-pool replacement question needs a new ID and a fresh screen. `visible-development.jsonl` contains `source`, `id` and `query` for the 183 pinned visible questions and excludes the old sealed set. Generate it with `export-visible`. A minified, aggregate CLI report is safe to share; raw JSONL and evidence notes stay private.

The owner documents how the two passes were kept blind, who held access, when files were opened, the complete reference inventory, and the eventual one-shot access log. The CLI validates structure and hashes; it cannot verify these human process facts.
