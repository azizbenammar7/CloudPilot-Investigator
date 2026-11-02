# Phase 7A.2 neural retrieval proposal

> **Update, 2026-11-01:** BGE was installed and tuned on development rows. The cosine gate failed to separate paraphrases from near-domain questions, so the holdout stays sealed. See the [development results](PHASE_7A2_DEVELOPMENT_RESULTS.md). Sections below describe the plan as proposed.
>
> **Earlier update, 2026-11-01:** the provisional evaluation set is frozen, and adoption rules are pinned. The [evaluation set report](PHASE_7A2_EVALUATION_SET.md) replaces the dataset sizes in section 8 and the rules in section 9. The 0.15 near-domain margin was rejected.

**Status: proposal for your review.** Nothing was installed, no model file was downloaded, and no retrieval code changed.

**Recommendation:** evaluate `BAAI/bge-small-en-v1.5` at a pinned revision, through ONNX Runtime and the `tokenizers` library, in a separate virtual environment. That needs 170,411,537 bytes of downloads and six Python packages. The existing `backend/.venv` stays unchanged.

Three findings shape this plan:

1. **The gate is the main problem, more than the ranker.** On the 10 held-out paraphrases, BM25 with the gate off reaches recall@5 of 1.0, compared with 0.1 with the gate on. On this 20-document corpus, embeddings are unlikely to help mainly by ranking better. Their likely value is a better relevance signal for deciding when to answer.
2. **No fresh evaluation set exists.** The regression set is public, and the pilot is AI-labelled. External sources have no labels for CloudPilot's runbooks. A provisional holdout must be frozen before a model is installed, or no result can claim to be unbiased.
3. **The existing `VectorEncoder` seam is not sufficient.** It cannot tell a query from a document, which BGE needs. It also re-encodes every chunk at startup, with no cache.

**FACT** means observed directly in a file, API response or command output. **ESTIMATE** means my reasoning, not yet measured. **NOT VERIFIED** could not be confirmed without downloading the model.

## 1. Skills used

| Skill | Status | Purpose |
| --- | --- | --- |
| `repository-audit` | Loaded and followed | State below. No fetch was run |
| `engineering:architecture` | Loaded and used | ADR format in section 6 |
| `engineering:testing-strategy` | Loaded and used | Coverage areas and gaps in section 8. It is a short generic framework, so the experiment design is mainly my own |
| `doc-coauthoring` | Loaded, partly applied | Your brief replaced the context and section-by-section stages. **Reader testing was skipped** because it needs a subagent, which you did not request. This document has not had an independent read |

No RAG-specific skill is installed, and none was added. Earlier in this conversation, `superpowers-verification-before-completion` also applied, and its rule of evidence before claims was followed here.

## 2. Verified repository and Stage 1 state

Collected 2026-11-01 from fresh commands.

| Item | Result |
| --- | --- |
| Branch and HEAD | `claude/phase-7a1-semantic-retrieval` at `2e6b2e58f66eeead46d2441374f9eea9a07d5703` |
| Checkpoint commit | `5d8c8791a8a104964029db0a63298116c898e5d8` is an ancestor, and tag `rag-pilot-v0.2.0-frozen` points to it |
| Working tree | Clean before this document |
| Remote | `main` is `d89bad7`, matching local `origin/main`. Branch and tag are not on the remote, checked by `ls-remote` |
| Issue #18 | Open. Still blocks Phase 7B |
| Open PRs | None |
| **Backend tests** | **512 passed, re-run now** on Python 3.13.11 |
| Benchmark | `evaluate_rag.py --check` exits 0. R@5 0.7179, MRR 0.7179, abstention 1.0 |
| BM25 latency (this Mac) | p50 0.14 ms, p95 0.30 ms. Index build 58 ms |
| Pilot | 30 of 30 labelled. Labels `a577803c…`, questions `27279db5…`, unchanged |
| External sample | 259 files, 30,276,098 bytes, 0 verification problems. Manifest `c8673fc3…`. Only the manifest is tracked |
| Neural libraries | None in `backend/.venv`. No candidate model in the local Hugging Face cache |
| Machine | Apple M4, 10 cores, 16 GB RAM, macOS 26.5.2, about 15 GiB free disk |

Relevant code facts:

| Area | Finding | Effect on this design |
| --- | --- | --- |
| `retrievers.py`, `VectorEncoder` | One `encode(text)` method, returning a mapping | Needs separate query and document encoding |
| `VectorRetriever` | Encodes all chunks in its constructor. Drops scores at or below 0 | Needs cached vectors. Negative cosine drops are acceptable |
| `HybridRetriever` | Fuses any retrievers by rank, `RRF_K = 60` | Reusable without change |
| `engine.py`, `_search` | The coverage gate is inline, and the strategy list is fixed in the constructor | Needs a small injection point |
| `min_coverage=0.0` | Still drops chunks with a zero score | This is the "gate disabled" strategy, and it still refuses queries with no shared terms |
| Import boundary test | `app/knowledge` may import only a listed set of standard-library modules | Neural code must live outside that package |
| `telemetry.py` | Closed allowlists of span names and attributes. Raw text is never exported | New spans must be added there explicitly |
| `load_corpus` | Rejects non-synthetic documents | External documents need a separate evaluation path |

`CLAUDE.md` is still stale (42 tests). It is out of scope and unchanged.

## 3. External dataset readiness

### Readiness matrix

| Source | Status for this experiment | Allowed use | Not allowed |
| --- | --- | --- | --- |
| CloudPilot regression, dev rows | **Usable, seen** | Tuning and regression | Claims of unbiased performance |
| CloudPilot regression, test rows | **Restricted** | Regression reporting only | Tuning or a fresh claim |
| Frozen pilot | **Development-only** | Tuning. Strict primary labels under guide version 1 | Holdout use, or describing it as human ground truth |
| Kubernetes documents | **Restricted** | Scale, latency and memory tests. Qualitative ranking review | Recall or precision figures, because no relevance labels exist |
| ITBench alerts | **Development-only** | Robustness checks and qualitative review | Scored retrieval, because no relevance labels exist |
| ITBench events | **Unsuitable** | None in this experiment | Any retrieval input |
| ITBench ground truth | **Restricted** | Later diagnosis work | Any retrieval input, or use as relevance labels |
| RAGBench questions, clean pool of 525 | **Usable with limits** | Cross-domain negatives, reported separately | Answerable queries. Holdout claims about near-domain refusal |
| RAGBench topical questions, 57 | **Unsuitable until reviewed** | None | Assuming they are negatives |
| RAGBench held questions, 14 | **Excluded** | None | Any use until reviewed |
| RAGBench annotations and responses | **Unsuitable** | None | Any label use. They are GPT-4 annotations of model outputs |
| TechQA archive, RCAEval | **Not acquired** | None | Out of scope for this milestone |

### Kubernetes: incomplete passages

26 locations pull in content that is not stored: 20 `code_sample` and 6 `include`.

| Document | Missing | Where |
| --- | --- | --- |
| `configure-liveness-readiness-startup-probes.md` | 6 samples, 1 include | Lines 17, 30, 115, 180, 199, 239, 275 |
| `network-policies.md` | 7 samples | Lines 90, 219, 229, 239, 255, 265, 295 |
| `monitor-node-health.md` | 2 samples, 1 include | Lines 23, 45, 83 |
| `determine-reason-pod-failure.md` | 1 sample, 1 include | Lines 21, 30 |
| `dns-debugging-resolution.md` | 1 sample, 1 include | Lines 16, 26 |
| `managing-tls-in-a-cluster.md` | 1 sample, 1 include | Lines 32, 240 |
| `debug-running-pod.md` | 1 sample | Line 28 |
| `debug-init-containers.md` | 1 include | Line 25 |
| `manage-resources-containers.md` | 1 sample | Line 246 |

The 6 includes are all the same prerequisites snippet, which has little retrieval value. The YAML samples matter more: `network-policies.md` shows policy examples mainly through omitted files, so its example-level detail is missing.

**Preprocessing, in order:**

1. Run `scan_untrusted` on the raw file and keep the result as metadata.
2. Parse front matter and keep only the title.
3. Remove only known Hugo layout markers such as `<!-- overview -->`.
4. Unwrap `note` and `caution`. Reduce `glossary_tooltip` to its display text. Resolve `heading`.
5. Replace `code_sample` with `[code sample omitted: <path>]`, and mark that chunk `incomplete`. Do not fetch missing files, because they were not reviewed.
6. Remove `include`, `skew`, `param` and `version-check` shortcodes, with a count kept.
7. Chunk by section with the existing 120-word limit.

Each chunk records the source URL, commit, blob hash, license, `The Kubernetes Authors` attribution and `modified: true`. Citations use a separate `K8S-` form, so `resolve_citation` for runbooks cannot accept them.

**Scanner handling:** the scanner does not change. Removing comment markers clears `hidden_comment`, but **all 15 documents still flag `encoded_payload`**. So these documents stay in an evaluation-only index. They never produce a grounding packet and never reach an LLM. Any future production use would need its own reviewed path.

### ITBench

- **Events are excluded entirely, not just for Scenario-35.** `Scenario-35` has 836 of 1,712 rows naming Chaos Mesh. A term filter would need knowledge of each fault, which means using ground truth to clean the inputs. That is its own leak.
- **Alerts:** a loader must accept a list and the `{status, timestamp, data.alerts}` form used by the last file in each scenario.
- **Alerts are noisy.** `Watchdog`, `InfoInhibitor` and Prometheus connectivity alerts dominate. Only some describe the incident. Their `runbook_url` annotations are upstream links, not relevance labels for our corpus.
- **Ground truth:** a future loader must read top-level keys, or `spec` for `Scenario-105`, and fail on an unknown shape rather than returning nothing. It stays in its own tree and is not used in this experiment.
- **All three scenarios stay development-only.** An independent split would need scenarios that no session has seen.

### RAGBench TechQA

| Layer | Who produced it | Use |
| --- | --- | --- |
| `question` | Forum users, lightly edited by TechQA's authors | Usable as text, within license limits |
| `response` | GPT-3.5 and Claude 3 Haiku | Not used |
| Scores and sentence keys | GPT-4 | Not used |
| Answerability for CloudPilot | **Nobody has assessed this** | Assumed "not answerable" for the clean pool only, and labelled as an assumption |

External QA labels describe 5 IBM documents per question. They say nothing about CloudPilot's 20 runbooks, and no mapping between them exists. TechQA's upstream terms are unresolved, so question text stays out of git and reports show counts only.

These negatives are easy. Most mention IBM products that share little with our corpus, so they must be reported separately, or they would inflate abstention.

## 4. Model comparison

Facts come from the model repositories at the listed revisions.

| Check | BGE small v1.5 | MiniLM L6 v2 |
| --- | --- | --- |
| Repository | `BAAI/bge-small-en-v1.5` | `sentence-transformers/all-MiniLM-L6-v2` |
| Pinned revision | `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a` | `1110a243fdf4706b3f48f1d95db1a4f5529b4d41` |
| Last modified | 2024-02-22 | 2026-06-01 |
| License | MIT (card metadata. No separate license file) | Apache 2.0 |
| ONNX file | `onnx/model.onnx`, 133,093,490 bytes | `onnx/model.onnx`, 90,405,214 bytes |
| Smaller option | None published | `onnx/model_qint8_arm64.onnx`, 23,026,053 bytes. Accuracy on our data unknown |
| Other weights | `model.safetensors`, `pytorch_model.bin` | Also TF, Rust and OpenVINO. 977 MB in the full repository |
| Layers | 12 | 6 |
| Dimensions | 384 | 384 |
| Maximum input | 512 tokens | 256 tokens per `sentence_bert_config.json`. The tokenizer config says 512, so truncation must be set explicitly |
| Query formatting | Add `Represent this sentence for searching relevant passages: ` to queries, not documents. The card says v1.5 is only slightly worse without it | None |
| Tokenizer | BERT WordPiece, lowercased | BERT WordPiece, lowercased |
| Pooling | CLS token | Mean over the attention mask |
| Normalization | L2, then cosine equals dot product | L2, then cosine equals dot product |
| Thresholds | Card says to choose from your own data | Nothing stated |
| Published retrieval figures | MTEB retrieval average 51.68 on its card | None on its card |
| Training data | "Large-scale pairs data", not itemised | Over 1 billion pairs, itemised |
| Runtime support | ONNX, PyTorch | ONNX, PyTorch, OpenVINO, Rust |
| macOS ARM64 | ONNX Runtime has a Python 3.13 arm64 wheel for macOS 14+ | Same |
| Offline after download | Yes by design: local files only | Same |

**NOT VERIFIED for both:** ONNX input and output names, whether ONNX output includes `token_type_ids`, and exact numeric parity with reference embeddings. Checking would mean downloading the model, so these are first-step acceptance tests.

**Estimates for this Mac, not measured.** I found no published M4 figures for either model.

| Measure | BGE | MiniLM |
| --- | --- | --- |
| Model load | Under 2 s | Under 1 s |
| One short query | 5–30 ms | 2–15 ms |
| 100 runbook chunks | 2–10 s | 1–5 s |
| Process memory | 250–450 MB | 200–350 MB |

Runbook chunks average 51 words with a maximum of 100, and the Kubernetes sample is estimated at about 286 chunks. Neither model should truncate normal chunks (ESTIMATE). The harness will count any that do.

## 5. Recommendation

**Model: BGE small v1.5, ONNX, full precision.**

- It targets short queries against longer passages, which matches our use.
- It is the only candidate with published retrieval figures on its card.
- Its 512-token limit gives more room for long Kubernetes chunks.
- CLS pooling is simpler to implement correctly than mean pooling.
- MiniLM's speed advantage does not matter at this corpus size. Both comfortably fit a 16 GB laptop.

Published benchmarks do not show which model suits SRE text, so this is a reasoned starting choice, not a proven winner. If BGE fails adoption, MiniLM is the next candidate, and it can be added as an optional development-only control.

**Runtime: ONNX Runtime plus `tokenizers`, on CPU.**

| Option | Size | Packages | Verdict |
| --- | --- | --- | --- |
| **ONNX Runtime and `tokenizers`, no dependency install** | 36.6 MB wheels | 6 | **Recommended** |
| ONNX Runtime and `tokenizers`, full dependencies | Not totalled | About 20 (ESTIMATE, from a 24-package resolve against an older ONNX Runtime), including `huggingface-hub`, `hf-xet` and HTTP clients | Rejected: brings a network client into an offline runtime |
| `fastembed` | Not totalled | Pulls its own runtime and model fetcher | Rejected: less control of files |
| `sentence-transformers` and PyTorch | 138.6 MB wheel for `torch` alone | Many, including `transformers`, `scikit-learn`, `scipy` | Rejected: heavy, and not needed for inference |

**No vector database.** Brute-force cosine over a few hundred vectors is enough, as the Phase 7A decision on 100 chunks already concluded.

## 6. Architecture

### ADR-0001: Local neural retrieval behind runtime-independent interfaces

**Status:** Proposed
**Date:** 2026-11-01
**Deciders:** Repository owner

**Context.** BM25 cannot match paraphrases, and the lexical gate rejects them. CloudPilot needs a semantic option, but production dependencies are minimal, the knowledge package has a closed import list, and retrieved text must never gain authority.

**Decision.** Add small interfaces inside `app/knowledge` using only the standard library. Put the ONNX implementation outside that package, under `backend/evaluation/`, used only by offline evaluation. `app` never imports it.

| Option | Complexity | Dependencies | Boundary risk | Verdict |
| --- | --- | --- | --- | --- |
| A. Evaluation-only provider behind interfaces | Low | Separate environment | Low | **Chosen** |
| B. Add ONNX Runtime to production requirements | Medium | Production and CI change | Medium: widens the import list | Rejected for now |
| C. Fork a separate retrieval stack | High | Separate environment | Low, but duplicates policy logic | Rejected |
| D. Local embedding service | High | New process | Medium | Rejected: no need at this size |

**Consequences.**

- BM25 and TF-IDF keep working with no neural libraries, and CI stays unchanged.
- Quarantine and superseded handling apply to neural results through the same engine path.
- Default behaviour stays byte-identical, and the checked-in report must still match.
- Production use would need a separate decision, including a change to the import allowlist.

**Revisit if** the corpus grows past several thousand chunks, or the experiment meets its adoption rules.

### Diagram

```text
                      CHECKED-IN, NO NEURAL DEPENDENCIES
 ┌───────────────────────────────────────────────────────────────────┐
 │ app/knowledge                                                     │
 │                                                                   │
 │  Runbooks ─▶ load_corpus ─▶ chunking + scanner ─▶ KnowledgeIndex  │
 │                                                        │          │
 │              ┌─────────────── Retriever ───────────────┤          │
 │              ▼            ▼             ▼              │          │
 │            BM25        TF-IDF       Semantic*  ◀───────┼── vectors│
 │              └────────────┴──────┬──────┘              │          │
 │                       Hybrid (RRF, ranks only)         │          │
 │                                  ▼                     │          │
 │                     RelevanceGate (coverage|semantic*) │          │
 │                                  ▼                     │          │
 │             Quarantine and superseded policy           │          │
 │                                  ▼                     │          │
 │          Grounding packet: untrusted, authorizes_action=false     │
 └───────────────────────────▲───────────────────────────────────────┘
                             │ EmbeddingProvider protocol (* injected)
 ┌───────────────────────────┴───────────────────────────────────────┐
 │ backend/evaluation, separate .venv-embed, offline                 │
 │                                                                   │
 │  Pinned model files ─▶ OnnxProvider ─▶ Vector cache ─▶ Experiment │
 │  (verified by SHA-256)  tokenize, infer,  (keyed,      adapter     │
 │                         pool, normalize    verified)   and report  │
 └───────────────────────────────────────────────────────────────────┘

 No path:  retrieval ─╳─▶ MCP tools, rollback policy, OAuth, human approval
```

### Interfaces

These are conceptual, and they stay as small as the code allows.

| Concept | Responsibility | Location | Change |
| --- | --- | --- | --- |
| EmbeddingProvider | `identity`, `dimension`, `encode_documents`, `encode_query` | Protocol in `retrievers.py` | New. Replaces the unused `VectorEncoder` seam |
| SemanticRetriever | Cosine ranking over cached vectors | `retrievers.py` | Standard-library maths. No NumPy needed in `app` |
| RelevanceGate | `accepts(query, position, score)` | `engine.py` | Extract existing coverage logic unchanged |
| HybridRetriever | Rank fusion | `retrievers.py` | Reuse as is |
| EvaluationAdapter | Runs each strategy on identical frozen queries | `backend/evaluation/` | New. Reuses `rag_eval` metric functions |

`KnowledgeEngine` gains optional `retrievers=` and `gate=` arguments. Defaults reproduce today's behaviour exactly.

### Vector cache

- **Format:** raw little-endian `float32` plus a JSON header. Never pickle.
- **Key:** SHA-256 of model revision, ONNX hash, tokenizer hash, query prefix, pooling method, and the ordered chunk citations with `content_sha256`.
- **Load rule:** any mismatch in key, dimension, count or body hash means rebuild or fail. Stale vectors are never used.
- **Location:** a git-ignored evaluation directory.

### Failure handling

| Failure | Behaviour |
| --- | --- |
| Model or tokenizer missing, or hash mismatch | Semantic strategies are unavailable, with a named reason. BM25 unaffected |
| Runtime error during a query | The existing `failed` status, with no results |
| Silent fallback to BM25 | **Not allowed.** It would corrupt results. A fallback must be explicit and labelled |
| Wrong dimension or non-finite vector | Refuse, never rank |
| Over-long input | Truncate at the model limit, and count it in the report |

### Instrumentation

Add spans `knowledge.embedding.load` and `knowledge.embedding.encode` to the allowlist, with integer counts such as batch size and truncated chunks. No query text, document text, vector values or file paths are exported. Peak memory comes from `ru_maxrss` in a fresh process for each strategy, because Python's `tracemalloc` cannot see native allocations.

### Why embeddings gain no authority

A vector can only change which documents appear and in what order. It cannot add a field to a packet or call anything:

- The packet still fixes `trust: "untrusted_reference_data"` and `authorizes_action: false`.
- Quarantine still runs after ranking, so a poisoned document with a high cosine score stays withheld. Tests must prove this.
- `action_policy`, `store`, `mcp_server`, `mcp_auth` and `api` do not import the knowledge package, and tests enforce that.

Semantic search can raise exposure in one way: a poisoned document could rank for queries that share no words with it. The adversarial fixtures must therefore run against every neural strategy.

## 7. Dependency and supply-chain assessment

All six wheels were checked against OSV by exact version on 2026-11-01, with no known vulnerabilities reported. That means none were found, not that none exist. Each was published at least 14 days ago.

| Package | Version | Published | License | Role |
| --- | --- | --- | --- | --- |
| `onnxruntime` | 1.31.0 | 2026-10-09 | MIT | Inference |
| `numpy` | 2.5.4 | 2026-10-10 | BSD and others | Arrays |
| `tokenizers` | 0.23.3 | 2026-10-09 | Apache 2.0 | Tokenization |
| `protobuf` | 7.36.2 | 2026-09-17 | BSD-3-Clause | ONNX Runtime dependency |
| `flatbuffers` | 25.12.19 | 2025-12-19 | Apache 2.0 | ONNX Runtime dependency |
| `packaging` | 26.3 | 2026-08-04 | Apache 2.0 or BSD | ONNX Runtime dependency |

`onnxruntime` 1.31.1 is six days old, so this proposal uses 1.31.0.

**About `tokenizers` without `huggingface-hub`:** the package declares that dependency. I checked all 16 Python files in v0.23.3, and none import it. The only use is a lazy import inside `from_pretrained`, which we never call. If something did call it, it would fail with an import error, which is the safe outcome. This setup is unsupported upstream, and `pip check` will report the missing package, which is why it lives in a separate environment. A first-step test confirms it works.

**Controls:**

| Risk | Control |
| --- | --- |
| Tampered wheel | Install with hashes required, wheels only, no dependency resolution |
| Pickle code execution | Never fetch `pytorch_model.bin`. Use ONNX |
| Remote code | No `trust_remote_code`, and no library that supports it is installed |
| Tampered model | Check LFS SHA-256 before writing, then re-verify on each load |
| Network use | No hub client. A test blocks sockets during inference |
| Malicious ONNX graph | Verified official file, CPU provider only. Confirm it has no external-data references |
| Moved revision | Fetch by full commit SHA, never `main` |
| Production drift | Separate `backend/.venv-embed` and requirements file. No production requirement changes |

## 8. Experiment specification

### Strategies

Every strategy runs on the same frozen queries and labels.

| Id | Strategy | Ranking | Relevance decision |
| --- | --- | --- | --- |
| A | Baseline | BM25 | Coverage 0.35 |
| B | Reviewed synonyms | BM25 with context-aware expansion | Coverage on original query terms |
| C | Neural | BGE cosine | Cosine threshold |
| D | Hybrid | RRF of BM25 and BGE, `k=60` | Best of two fixed rules on dev: cosine only, or cosine or coverage |
| E | Gate disabled | BM25 | `min_coverage=0`. Zero-score chunks still drop |
| F | Random | Seeded uniform choice of permitted chunks | None. Average over 1,000 seeds |

E and F are reference points only. Confirmatory tests compare B, C and D with A, so there are 3 comparisons.

Synonyms for B come only from development data. You review the list before it is frozen, and each entry names its context, so `RAM` can map to memory without becoming universal.

### Datasets

| Set | Rows | Labels | Purpose |
| --- | --- | --- | --- |
| Regression dev | 49 | Existing, same-author | Tuning |
| Regression test | 47 | Existing, seen | Regression report only |
| Pilot | 30 | AI, frozen, guide v1 | Tuning |
| New development set | 57 | AI, guide v2, two passes | Tuning |
| **Provisional holdout** | **100, frozen** | **AI, guide v2, two passes** | **One final comparison** |
| Cross-domain negatives | 262 dev, 263 holdout ids | Assumed not answerable | Reported separately |
| Kubernetes documents | 15 | None | Scale and latency only |
| ITBench alerts | 237 files | None | Robustness and qualitative review only |

Frozen holdout mix: 26 paraphrase, 30 near-domain, 12 off-topic, 12 symptom, 8 ambiguous, 8 multi-document, 4 contradictory.

**The holdout was frozen before any model was installed**, outside the repository, following [the dataset process](RAG_DATASET_PROCESS.md). True isolation is not achievable here, so results are **provisional and AI-labelled**, and they are not independent validation. Claude-written paraphrases may also favour a neural model, which is a bias to report.

Labels differ by set: regression `relevant` is treated as primary. Pilot rows follow guide version 1, so `p-001` and `p-028` are reported as they stand and never edited.

### Measurement separation

| Layer | How it is measured | Why |
| --- | --- | --- |
| Ranking | Gate off, answerable rows | Shows ranker quality alone |
| Acceptance | Query-level accept or refuse, including AUC on dev | Shows the relevance signal alone |
| End-to-end | Ranker, gate and document policy together | What a caller gets |
| Citations | Every citation resolves and its hash matches | Uses `verify_packet`, which covers citations only (Issue #18) |
| Latency | `retrieve()` p50 and p95, warm, 5 passes, single thread | Machine-specific and labelled so |
| Memory | Peak RSS, model load time, in a fresh process per strategy | Native memory is invisible to Python tools |

This measures retrieval only. It says nothing about agent decisions, and no agent runs.

### Tuning on development data only

- Threshold grid: 0.30 to 0.90 in steps of 0.01.
- Objective: highest paraphrase recall@5, subject to near-domain false acceptance of at most 0.10 and off-topic at most 0.05. If none qualifies, report that plainly.
- Ties prefer the stricter threshold.
- BGE query prefix stays on, as documented. It is not tuned.
- RRF `k` stays at 60.

The configuration, code commit and model hash are then hashed and committed before the holdout is opened.

### Statistics

| Question | Method |
| --- | --- |
| Single rates | Wilson 95% interval |
| Paired recall hit, B, C or D against A | Exact McNemar test, Holm-corrected for 3 comparisons |
| Paired MRR | Sign test, with paired bootstrap interval, 10,000 resamples, fixed seed |
| Rate differences | Paired bootstrap 95% interval |

With 26 paired paraphrases, significance after correction needs at least 7 favourable discordant queries and none against. Near-domain refusal uses a count limit, because 30 rows cannot prove a low rate. Other per-class figures are descriptive only.

### Test plan

| Area | Type | Examples |
| --- | --- | --- |
| Pooling and normalization | Unit | Unit length, hand-checked CLS selection |
| Runtime integrity | Golden | Vectors match stored reference within tolerance |
| Cache | Unit | Mismatch of any key field refuses load |
| Gate | Unit | Coverage output identical after extraction |
| Isolation | Static | `app` never imports the provider or ONNX Runtime |
| Offline | Integration | Inference works with sockets blocked |
| Safety | Regression | Quarantine, superseded and authority checks across every strategy |
| No regression | Contract | Default report byte-identical. Neural tests skip when the runtime is absent |

CI stays neural-free. Tests needing the model run only in the separate environment and are skipped elsewhere.

## 9. Metrics and adoption rules

**Metrics reported for every strategy:** recall@1, 3 and 5 (strict and lenient), Precision@K, MRR, paraphrase recall@K, negative abstention, false acceptance by class, citation correctness, p50 and p95 latency, model load time and peak memory.

A **false acceptance** is a `not_answerable` query that returns any document, or a `partial` query that returns a document outside its supporting list.

**The rules are pinned in `backend/evaluation/sealed/adoption_rules_v1.md`, and explained in the [evaluation set report](PHASE_7A2_EVALUATION_SET.md).** The outcomes are Eligible, Inconclusive or Rejected, and the default stays BM25 until you decide otherwise.

Results are reported whichever way they go, including if neural retrieval does worse than BM25. Failure of the neural gate on near-domain questions is a real possibility, because similar-sounding SRE topics may score high.

## 10. Storage and memory budget

| Item | Size | Basis |
| --- | --- | --- |
| Model files | 133.8 MB | FACT |
| Wheels | 36.6 MB | FACT |
| Separate environment | 100–200 MB | ESTIMATE |
| Vectors, 100 chunks | 154 KB | FACT: 384 × 4 bytes each |
| Vectors, about 286 Kubernetes chunks | About 440 KB | ESTIMATE |
| Reports and logs | Under 10 MB | ESTIMATE |
| **Disk total** | **About 0.3–0.4 GB** | 15 GiB free |
| **Peak memory** | **Budget 1 GB, expected 250–450 MB** | ESTIMATE. About 6% of 16 GB at the budget |

## 11. Safety and privacy review

| Risk | Assessment | Control |
| --- | --- | --- |
| Model supply chain | Medium | Section 7 |
| Untrusted downloads | Medium | Hash before write, allowlisted types, no execution |
| Prompt injection in documentation | Low now, higher if ever connected | External text never reaches an LLM here. Scanner unchanged |
| Semantic retrieval of poisoned text | Medium | Quarantine after ranking. Adversarial tests on every strategy |
| ITBench ground-truth leakage | High if mishandled | Events excluded. Ground truth in a separate tree, never loaded by the retrieval adapter |
| Sensitive data in questions | Low to medium | 14 records excluded. Question text stays out of git and reports. Pattern checks do not prove absence |
| Licensing | Medium for TechQA text | Internal evaluation only. Attribution kept for CC BY material |
| Unsafe telemetry | Low | Closed allowlists, no text or vectors exported |
| Index tampering | Low | Verified cache key and body hash, no pickle |
| Corpus or version mismatch | Medium | Key includes content hashes, so mismatch refuses load |
| Cache poisoning | Low | Local, git-ignored, verified on load |
| Failure to abstain | **High, the core risk** | Near-domain rules P2 and P3, reported by class |

All retrieved output remains reference data. The deterministic remediation policy and human approval remain the only authority for action. Nothing here connects RAG to Cominty Managed Agents.

## 12. Implementation milestones

Each stops for review. Nothing here has started.

| Step | Work | Needs your approval |
| --- | --- | --- |
| 1 | Confirm adoption rules and freeze the provisional holdout | Frozen. Rules await your confirmation |
| 2 | Create the separate environment, install the pinned files, verify hashes | **Yes** |
| 3 | Provider, golden checks, sockets-blocked test | Review |
| 4 | Add interfaces and gate extraction, with default output unchanged | Review |
| 5 | Vector cache and evaluation adapter | Review |
| 6 | Harness metrics: true baselines, false acceptance, intervals, strict and lenient recall | Review |
| 7 | Development runs and threshold tuning | Review |
| 8 | Reviewed synonym list | **Yes, the list** |
| 9 | Freeze configuration, then evaluate once on the holdout | **Yes** |
| 10 | Report, and your adoption decision | **Yes** |

Phase 7B stays out of scope, and Issue #18 stays open.

## 13. Approval request

**No approval is being acted on yet.** If you approve, these exact items would be downloaded and installed, and nothing else.

### Model files: `BAAI/bge-small-en-v1.5`

Revision `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`. Stored in a git-ignored directory.

| File | Bytes | Upstream hash |
| --- | --- | --- |
| `onnx/model.onnx` | 133,093,490 | SHA-256 `828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35` |
| `tokenizer.json` | 711,396 | Git blob `688882a79f44442ddc1f60d70334a7ff5df0fb47` |
| `config.json` | 743 | Git blob `3992bf890728a92476c700e6e657fd696eb94160` |
| `1_Pooling/config.json` | 190 | Git blob `1da070f0993788c8851a652170ff013aa54dd519` |
| `sentence_bert_config.json` | 52 | Git blob `ea85692bff64b0d1917833c31ddbca8ab10f5455` |
| **Total** | **133,805,871** | SHA-256 recorded for all files at fetch |

### Python wheels: Python 3.13, macOS arm64

Installed only into `backend/.venv-embed`, with hashes required and no dependency resolution.

| Wheel | Bytes | SHA-256 |
| --- | --- | --- |
| `onnxruntime-1.31.0-cp313-cp313-macosx_14_0_arm64.whl` | 20,881,803 | `0ba02a44acb6203040354d9a1f160e3f37a43feac7bb05caa3e0ea545efed505` |
| `numpy-2.5.4-cp313-cp313-macosx_11_0_arm64.whl` | 12,009,826 | `7415db95818b39ec475a5eea54d9e3b6bc83e3912158e46da3438cdce399804d` |
| `tokenizers-0.23.3-cp310-abi3-macosx_11_0_arm64.whl` | 3,101,381 | `68649e97d5b43c44c031d8d848874a6eecae8f8fe40ea989aa777a5a83aca716` |
| `protobuf-7.36.2-cp310-abi3-macosx_10_9_universal2.whl` | 456,039 | `cbc70b17ee27e28894c7fee8bb04be1abead49e936bc70eb60052531eee2079e` |
| `packaging-26.3-py3-none-any.whl` | 129,956 | `d7193f7c8e4e93f444fde0262bf90af30e16fa0ad0ad44cb553c87339b23cd1c` |
| `flatbuffers-25.12.19-py2.py3-none-any.whl` | 26,661 | `7634f50c427838bb021c2d66a3d1168e9d199b0607e6329399f04846d42e20b4` |
| **Total** | **36,605,666** | |

**Combined download: 170,411,537 bytes.**

### Optional addition: MiniLM control

Not recommended for the first step. If you want a development-only comparison, it adds revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`, 90,872,316 bytes:

| File | Bytes | Upstream hash |
| --- | --- | --- |
| `onnx/model.onnx` | 90,405,214 | SHA-256 `6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452` |
| `tokenizer.json` | 466,247 | Git blob `cb202bfe2e3c98645018a6d12f182a434c9d3e02` |
| `config.json` | 612 | Git blob `72b987fd805cfa2b58c4c8c952b274a11bfd5a00` |
| `1_Pooling/config.json` | 190 | Git blob `d1514c3162bbe87b343f565fadc62e6c06f04f03` |
| `sentence_bert_config.json` | 53 | Git blob `59d594003bf59880a884c574bf88ef7555bb0202` |

### Decisions needed

1. Approve the model files and wheels above.
2. Confirm or change adoption rules version 1 before any strategy runs.

### Limits of this proposal

- All runtime figures are estimates until measured.
- ONNX interface details are unverified until the file is downloaded.
- Small config JSON files from both model repositories were read into memory for this comparison. No weights or tokenizer files were fetched, and nothing was saved.
- Wheel availability, OSV results and upstream files can change after 2026-11-01. Hashes will catch file changes, and OSV will be re-checked at install.
- This document has not had the independent reader test.
