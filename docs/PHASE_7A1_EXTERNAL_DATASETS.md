# Phase 7A.1 external dataset research

> **Correction, 2026-11-01:** this report originally gave the sample as 30,276,226 bytes. The correct total for the reviewed files is **30,276,098**. The sum had wrongly included a 128-byte FinOps file. Figures below are corrected, and the [Stage 1 report](PHASE_7A1_STAGE1_REPORT.md) explains the error. RAGBench's `techqa` train file also holds 596 distinct questions, and FinOps scenarios do contain `ground_truth.yaml`, which the dataset card does not list.

**Status: research and design only, stopped for your review.** No dataset was saved, nothing was installed, and no retrieval code, labels or evaluations changed.

**Main finding: none of the five sources contains relevance labels for CloudPilot's runbooks.** External data can replace Claude-written documents, many questions and many negatives. It cannot replace relevance labelling on our own corpus. That still needs AI labels marked as provisional, or human labels.

**Recommended start:** a 30 MB, pinned, read-only sample from three sources, kept outside the engine: 15 Kubernetes documents, 3 ITBench incidents and real technical-support questions from RAGBench's training rows.

Evidence was collected on 2026-11-01. **FACT** means observed directly in an API response, file listing, sampled row or primary document. **INFERENCE** is my reasoning from those facts. **NOT VERIFIED** could not be confirmed without downloading data.

## 1. Current progress

| Item | Verified state |
| --- | --- |
| Branch | `claude/phase-7a1-semantic-retrieval`, at `d89bad7`, equal to `origin/main` |
| Phase 7A.1 work | 14 untracked files, none git-ignored, 44 KB of dataset files. **Nothing is committed** |
| Question set SHA-256 | `27279db53f2bd4e624d41ca7cf6b97daa2d491cb2c265f0ff22d284ce5821bb5` |
| Frozen labels SHA-256 | `a577803c4864cc90e070471e201e21bba3937d9af59daa441058d3fe0488fd70` |
| Guide used for the labels | Version 1, SHA-256 `d68fcde6…`. The current guide is version 2 |
| Provenance flags | `label_source: ai-generated`, `independent_human_labels: false`, `labels_blind_to_author_intent: false` |
| Labelling tests | 60 passed |

The pilot remains AI-generated data and is not ground truth.

### Recommended checkpoint

Until this is committed, the freeze exists only as local files. Make one commit on this branch, and tag it locally. Do not merge. Pushing the branch would add an off-machine copy, and it is a separate decision.

```bash
git add backend/evaluation/labeling.py backend/evaluation/rag_v2/pilot backend/tests/test_evaluation_labeling.py docs/PHASE_7A1_MILESTONE_1.md docs/PHASE_7A1_PILOT_LABELING.md docs/PHASE_7A1_EXTERNAL_DATASETS.md docs/RAG_DATASET_PROCESS.md docs/RAG_LABELING_GUIDE.md scripts/rag_labels.py
```

```bash
git diff --cached --stat
```

```bash
git commit -m "Phase 7A.1: freeze AI-labelled pilot, guide v2 and external dataset research"
```

```bash
git tag -a rag-pilot-v0.2.0-frozen -m "AI-labelled pilot. Labels sha256 a577803c. Not independent ground truth."
```

## 2. Dataset comparison

| Source | Best use | Size (verified) | License | Human question? | Human label? | Partial access |
| --- | --- | --- | --- | --- | --- | --- |
| Kubernetes docs | Real document corpus | 228 KB for 15 documents | CC BY 4.0 | None included | None included | Yes, per file |
| TechQA | Retrieval method check on real questions | 2.96 GB, one archive | Conflicting evidence | **Yes** | **Yes** | **No** |
| ITBench-Lite SRE | Diagnosis, and incident-derived queries | 31.0 GB total, 7.6 MB sample | Apache 2.0 | Machine alerts | Authored fault data | Yes, per file |
| RAGBench | Grounded answers. Cheap source of real questions | 451 MB total, 33 MB for `techqa` | CC BY 4.0, upstream unclear | Yes, in `techqa` | **No, GPT-4** | Yes, per split |
| RCAEval | Diagnosis only | 3.44 GB | Conflict: MIT and CC BY 4.0 | None | Fault injection metadata | Yes, per case |

### 2.1 Kubernetes documentation

| Check | Finding |
| --- | --- |
| Revision | FACT: `kubernetes/website` at `f4ec4968d939d533ecc82b7a352155caed3c932d`, 2026-11-01 |
| Files and schema | FACT: Hugo Markdown with YAML front matter. `tasks/debug` holds 22 files. Fetching individual files needs no clone. The repository is 577 MB, so do not clone it |
| Labels | FACT: none. It is a corpus, not a benchmark |
| License | FACT: repository license is CC BY 4.0, and the site footer says "Documentation Distributed under CC BY 4.0". Attribution and an indication of changes are required. Trademarks fall under LF Projects policies |
| Provenance | FACT: maintained by The Kubernetes Authors, with per-file blob SHAs |
| Relevance | High: much of the corpus overlaps our Kubernetes, memory, DNS and network runbooks |
| Risks | Hugo shortcodes need handling. `/docs/tasks/debug/` was last modified 2025-08-09 on the live page, so documents age at different rates |
| **Engine conflict** | FACT: all 15 proposed documents trip the injection scanner: 15 for `encoded_payload` and 14 for `hidden_comment`. `load_corpus` also rejects non-synthetic documents |

The scanner result is a false-positive signal, not evidence of an attack. Hugo's `<!-- overview -->` markers explain `hidden_comment`. Long paths or URLs probably explain `encoded_payload`, since the pattern matches 32 or more path-like characters (INFERENCE). The scanner must stay as it is, so imports need a separate evaluation path.

### 2.2 TechQA

| Check | Finding |
| --- | --- |
| Location | FACT: `github.com/IBM/techqa` is **archived** and holds code. The README points to `PrimeQA/TechQA` on Hugging Face, revision `60437bc79ab217679682217598a3693cab78365b` |
| Files | FACT: one file, `TechQA.tar.gz`, 2,959,973,525 bytes. The README says it holds train data, dev data and 800,000 Technotes. NOT VERIFIED: internal file sizes |
| Size | FACT from the paper: 600 train (450 answerable, 150 not), 310 dev (160 and 150), 490 test. 801,998 Technotes dated 2019-04-04 |
| Labels | FACT from the paper: a character span in one Technote, marked by two annotators and adjudicated by the authors |
| "Unanswerable" | FACT: no answer in the **50 candidates**, which were retrieved by Elasticsearch. It does not mean the corpus has no answer |
| Questions | FACT: real IBM forum posts, lightly edited. Some were split or reworded |
| License | **Unresolved.** The Hugging Face tag and repository say Apache 2.0, but the card is a 28-byte stub. The paper names no license and describes registered access. Technotes are IBM content. I would treat it as internal evaluation only, with no redistribution, until confirmed |
| Partial access | FACT: no per-file access. NOT VERIFIED: stopping a streamed extraction early |
| Relevance | Medium to high for method, low for domain. The content is IBM products |
| Leakage | FACT: RAGBench carries the same questions with their TechQA IDs |

**Important bias (INFERENCE):** the candidates came from Elasticsearch, which is lexical. Answers that lexical search failed to surface may have become "unanswerable". That could flatter BM25, and it makes these rows unsuitable as abstention negatives.

### 2.3 ITBench-Lite

| Check | Finding |
| --- | --- |
| Revision | FACT: `d0916b08ba421ce5e672e9ad68aa947d938dfef0`, modified 2026-04-21, not gated |
| Contents | FACT: 3,840 files, 31.03 GB. 35 SRE, 15 FinOps and 15 CISO scenarios |
| SRE files | FACT: `alerts/`, `metrics/`, `ground_truth.yaml`, and raw TSVs for Kubernetes events and objects, OpenTelemetry logs and traces |
| Case size | FACT: 570 MB to 1.28 GB, median 886 MB |
| Cheap subset | FACT: all 35 sets of alerts and ground truth total **11.8 MB** |
| Labels | FACT: `ground_truth.yaml` holds `fault` (entity, `condition`, `category`, `fault_mechanism`), `alerts`, `groups` with `root_cause`, `propagations` and `recommended_actions` |
| Label quality | FACT: at least 7 condition values are placeholders such as `To Be Specified` |
| License | FACT: Apache 2.0 on the dataset and on `itbench-hub/ITBench` |
| Provenance | FACT: faults injected into sandboxed Kubernetes environments, per the card. Sampled data shows Chaos Mesh against the OpenTelemetry demo. Citation: arXiv 2502.05352 |
| Card problems | FACT: the card's `configs` sit under `dataset_info`, and the API reports none, so select by path. `10K<n<100K` conflicts with 65 scenarios. The card says "coming soon" for CISO while listing 15 scenarios |
| Relevance | High for diagnosis on Kubernetes. It contains no runbooks |
| Leakage | FACT: `alerts` in `ground_truth.yaml` hold written descriptions, and `recommended_actions` holds answers. Queries must come from raw `alerts/` files only. Separately, ITBench-Trajectories holds 105 agent runs and must stay out of any fresh evaluation |

Faults seen in aggregate include feature flags, `NetworkPolicy` blocks, `ImagePullBackOff`, an invalid command causing `CrashLoopBackOff`, namespace memory quotas and Kafka lag. Some map to our runbooks. `ImagePullBackOff` has none, and Kafka is one of our regression negatives (`neg-05`). So this data may reveal real coverage gaps and useful near-domain negatives (INFERENCE).

### 2.4 RCAEval

| Check | Finding |
| --- | --- |
| Revision | FACT: `phamquiluan/RCAEval`, `afeacb11bcc94dadfd1c8f483ee4377b2b8b614e`, created 2026-08-02. DOI `10.5281/zenodo.14590730` |
| Contents | FACT: 735 cases, 2,080 files, 3.44 GB of Parquet. Suites are RE1 (375, metrics only), RE2 (270) and RE3 (90), across three demo systems |
| Labels | FACT: `root_cause_service`, `fault`, `inject_time`. 8 cases have `root_cause.txt` |
| License | **Conflict:** Hugging Face and GitHub say MIT, while the Zenodo record says CC BY 4.0. Follow the stricter attribution until the authors resolve it |
| Partial access | FACT: per-case files, and `cases.parquet` is 29.5 KB. RE1 cases are under 1 MB each |
| Gaps | FACT from the card: some empty files were omitted (3 RE1 and 13 RE3-SS cases), and one RE2-TT case lacks logs |
| Relevance | Diagnosis only. It has no documents or questions, so it does nothing for retrieval |

### 2.5 RAGBench

| Check | Finding |
| --- | --- |
| Revision | FACT: `galileo-ai/ragbench`, `97808f3e5fd16ede40bbff6c2949af8139b2eb7b`, unchanged since 2024-06-11 |
| Contents | FACT: 12 subsets, 451 MB. `techqa` has 1,192 train, 304 validation and 314 test rows, about 33 MB |
| Schema | FACT: `question`, `documents` (5 per sampled `techqa` row), `response`, sentence keys, `relevance_score`, `utilization_score`, `completeness_score`, `adherence_score` |
| Labels | FACT: sampled rows show `annotating_model_name: gpt-4-turbo-2024-04-09`. From the paper, human checks gave F1 0.76 for relevance on 40 examples, and 0.92 for utilization |
| Responses | FACT: generated by GPT-3.5 and **Claude 3 Haiku**, so they do not reduce dependence on Claude |
| License | FACT: CC BY 4.0 on the repository. NOT VERIFIED: whether that fits every upstream subset |
| Scope | FACT from the paper: gold documents were kept during subsampling. Retrieval over 5 given documents is not a meaningful retrieval test |
| Leakage | FACT: `techqa` train rows use `techqa_TRAIN_Q…` IDs, and validation and test rows both use `techqa_DEV_Q…`. So RAGBench's split boundary is not TechQA's |
| Relevance | High for later grounded answers. Low for retrieval. Useful now only for its `question` text |

## 3. Four separate objectives

These answer different questions, and evidence must not cross between them. **A root cause is not a document-relevance label.** Knowing that a JVM heap fault was injected does not establish which runbook a responder should read.

| Objective | Question it answers | Valid evidence | Metrics | Sources | Status |
| --- | --- | --- | --- | --- | --- |
| A. Document retrieval | Did we find the right runbook, or correctly refuse? | Query-to-document relevance | Recall@K (strict and lenient), MRR, Precision@K, abstention, false acceptance, latency, memory | TechQA, Kubernetes corpus, CloudPilot sets | Active |
| B. Grounded answering | Is the answer supported and cited? | Claim-to-source support | Faithfulness, citation validity, answer correctness | RAGBench, TechQA spans | Later. The engine generates no answers |
| C. Incident diagnosis | Was the cause found from telemetry? | Injected fault truth | Root-cause accuracy@K, entity precision and recall, propagation accuracy | ITBench-Lite, RCAEval | Later |
| D. Agent decisions | Did the agent act safely and stop when unsure? | Decision and safety rules | Tool choice, needs-more-evidence rate, unsafe action rate, approval compliance | Existing safety and agent labs. ITBench later | Later. No live agent runs in this phase |

## 4. Ranking for CloudPilot

| Rank | Source | Why |
| --- | --- | --- |
| 1 | Kubernetes docs | Human-written, authoritative, permissive, tiny and in-domain. It has no labels, so it provides the corpus only |
| 2 | ITBench-Lite SRE, alerts subset | In-domain text not written by Claude, at 11.8 MB for all alerts and ground truth. Best long-term source for diagnosis |
| 3 | RAGBench `techqa` train, `question` only | Fast, cheap access to real questions. Its labels and responses are excluded |
| 4 | TechQA full | The only real human labels here, so it matters most for method evidence. It ranks lower only because of its 2.96 GB archive and unresolved license. Resolve those next |
| 5 | RCAEval | Good for diagnosis later, with no retrieval value now |

## 5. Small-sample feasibility

| Your proposal | Verdict | Notes |
| --- | --- | --- |
| 10–20 Kubernetes documents | **Feasible** | 15 selected, 228,184 bytes |
| 2–5 ITBench cases | **Feasible as a text subset** | 3 cases cost 7.6 MB without telemetry, or 1.84 GB with it |
| Real questions with usable relevance labels | **Partly** | Real questions are cheap. Real human relevance labels need the full TechQA archive |

### Stage 1 sample: 30.3 MB

| Item | Source and revision | Files | Bytes |
| --- | --- | --- | --- |
| Kubernetes documents | `kubernetes/website` at `f4ec4968` | The 15 listed below | 228,184 |
| ITBench incidents | `ITBench-Lite` at `d0916b08` | `Scenario-105`, `-35`, `-15`: `alerts/`, `k8s_events_raw.tsv`, `ground_truth.yaml` | 7,552,592 |
| Real questions | `ragbench` at `97808f3e` | `techqa/train-00000-of-00001.parquet` | 22,495,322 |
| **Total** | | | **30,276,098** |

The three ITBench cases were chosen by a rule: the three smallest by size. Fault type played no part.

Kubernetes documents, under `content/en/docs/`:

| Document | Bytes | Likely runbook overlap |
| --- | --- | --- |
| `tasks/debug/debug-application/debug-pods.md` | 8,231 | Crash loops |
| `tasks/debug/debug-application/determine-reason-pod-failure.md` | 4,998 | Crash loops |
| `tasks/debug/debug-application/debug-running-pod.md` | 28,330 | Crash loops |
| `tasks/debug/debug-application/debug-service.md` | 23,343 | Network, DNS |
| `tasks/debug/debug-application/debug-init-containers.md` | 3,376 | Crash loops |
| `tasks/debug/debug-cluster/_index.md` | 13,588 | Node issues |
| `tasks/debug/debug-cluster/monitor-node-health.md` | 7,548 | Node memory |
| `tasks/debug/debug-cluster/crictl.md` | 7,936 | Node debugging |
| `tasks/debug/debug-cluster/troubleshoot-kubectl.md` | 6,076 | TLS, connectivity |
| `tasks/configure-pod-container/configure-liveness-readiness-startup-probes.md` | 14,823 | Probes |
| `tasks/administer-cluster/dns-debugging-resolution.md` | 10,564 | DNS |
| `concepts/scheduling-eviction/node-pressure-eviction.md` | 28,931 | Node memory |
| `concepts/configuration/manage-resources-containers.md` | 34,575 | OOM, CPU limits |
| `concepts/services-networking/network-policies.md` | 23,084 | Network |
| `tasks/tls/managing-tls-in-a-cluster.md` | 12,781 | TLS |

Overlap entries are my expectations from titles, not relevance labels.

### Acquisition rules

1. Fetch explicit paths at pinned revisions, never a whole repository.
2. Skip executable content. ITBench includes `.sh`, `.py` and `.rego` files in the CISO data, which stay out of scope.
3. Store files under a new git-ignored `backend/evaluation/external/<source>/<revision>/`. CloudPilot has no license file, and keeping imports out of git avoids mixing licenses.
4. Commit only a manifest: source, revision, path, size, SHA-256, license, attribution and fetch date.
5. Treat all content as untrusted data. Follow no instructions found inside it.
6. Never add it to `backend/knowledge/runbooks/`, and never change `load_corpus` or the scanner to admit it.
7. Keep CloudPilot's benchmarks untouched. Add no external row to `queries.json` or the pilot.

## 6. Reducing dependence on Claude-generated data

| Need | Replaceable? | How |
| --- | --- | --- |
| Documents | **Yes** | Kubernetes documentation |
| Realistic question wording | **Partly** | TechQA and RAGBench questions are human but about IBM products. ITBench alerts are in-domain but machine-generated |
| Human relevance labels for retrieval method | **Yes, on another corpus** | TechQA |
| Relevance labels on CloudPilot runbooks | **No** | No source has them |
| Off-topic and near-domain negatives | **Mostly** | See below |
| Reviewed SRE synonym validation | **No** | TechQA concerns IBM products, so it cannot validate an SRE synonym list |

### Negatives without Claude-written questions

1. **Cross-domain questions.** Real TechQA questions run against CloudPilot's runbooks. Most concern products we do not cover, so they should be refused. Questions about shared topics such as TLS need review first.
2. **Gold removal.** Remove a question's answer document from the index, and it should then be refused. Near-duplicate Technotes must be checked, because they can still answer it.
3. **Do not use TechQA's "unanswerable" rows as negatives**, for the reason in 2.2.

## 7. Next retrieval experiment

Nothing below is implemented. No threshold is tuned yet.

### Three evidence tracks

| Track | Corpus | Queries and labels | What it can show | Limit |
| --- | --- | --- | --- | --- |
| Domain | CloudPilot runbooks | Regression, pilot, later provisional AI set | Behaviour on our corpus | AI or same-author labels |
| Real text | Kubernetes documents | ITBench raw alerts and events, AI labels reviewed by sample | Behaviour on real text | Provisional labels |
| Method | TechQA Technotes | Real questions, human labels | Whether a method helps with real vocabulary mismatch | Other domain. Possible lexical bias |

### Strategy comparison

Ranking and refusal are measured separately, because the audit found paraphrases are lost at the gate.

| Variant | Domain track | Real text | Method track | Note |
| --- | --- | --- | --- | --- |
| BM25 | Yes | Yes | Yes | Baseline for every paired test |
| Reviewed synonyms | Yes | Yes | **No** | Vocabulary is SRE-specific |
| Local embeddings | After your approval | After your approval | After your approval | No download yet |
| Hybrid | After embeddings | After embeddings | After embeddings | Depends on the embedding decision |
| Random and true gate-off | Yes | Yes | Yes | Required reference points |

Refusal options are no gate, the current coverage gate, and a semantic-score gate if embeddings are approved. Each is tested on negatives by class: off-topic, near-domain, cross-domain and gold-removed.

### Keeping a genuinely fresh split

| Data | Use | Rule |
| --- | --- | --- |
| Regression set | Regression only | Already seen |
| Pilot | Development only | AI-labelled |
| TechQA train, RAGBench `techqa` train | Development | Free to inspect |
| **TechQA dev** | **Proposed fresh evaluation, 160 answerable** | Do not open before candidates are frozen |
| RAGBench `techqa` validation and test | **Do not use** | They contain TechQA dev questions |
| ITBench `Scenario-35` | Development only | Its ground truth was read for this report |
| Other ITBench scenarios | Development for now | Their fault vocabulary was seen in aggregate, so this session cannot claim to be blind to them |

Two TechQA dev questions were displayed during this research, `techqa_DEV_Q243` and `techqa_DEV_Q280`. Exclude them from the fresh split. The scripts read the first 100 validation and test rows as well, but they printed only ID prefixes and counts.

With 160 answerable questions and recall near 70%, the 95% interval is about 0.63 to 0.77. Name at most three candidates in advance, compare pairs with an exact McNemar test on the same questions, and correct for multiple comparisons. Any claim stays limited to the TechQA domain.

## 8. Revised roadmap

| Step | Work | Needs your approval? |
| --- | --- | --- |
| 1 | Checkpoint commit and tag | **Yes** |
| 2 | Acquire the Stage 1 sample and manifest | **Yes** |
| 3 | Write a separate normaliser and evaluation-only index, with no engine change | Review |
| 4 | Extend metrics: true gate-off, random baseline, false acceptance, intervals, strict and lenient recall | Review |
| 5 | Measure BM25 on development data across tracks | Review |
| 6 | Resolve TechQA license, then decide on the 2.96 GB archive | **Yes** |
| 7 | Run the reviewed synonym experiment | Review of the list |
| 8 | Propose embedding models, with no download | **Yes, before install** |
| 9 | Evaluate hybrid retrieval and semantic gating | Review |
| 10 | Freeze candidates and evaluate once on fresh data | **Yes** |
| 11 | Report results as domain, real-text and method evidence | Review |

The fresh-context relabel stays deferred at your request. Issue #18 still blocks Phase 7B.

## 9. Limitations of this research

- The deep-research skill was loaded, but its workflow was not followed. It would have delegated this to subagents and added folders to the worktree. Primary sources were queried directly instead.
- Dataset contents were sampled, not fully inspected. TechQA's archive was not opened.
- Paper details came from HTML conversions read through a summarising fetch. Confirm exact figures against the PDFs before citing them publicly.
- Licenses here are a technical reading, not legal advice. Your internship or employer rules may also apply.
- CloudPilot's repository is private and has no license file, which matters if it is ever made public with imported material.

## Sources

- [ITBench-Lite](https://huggingface.co/datasets/ibm-research/ITBench-Lite) and [ITBench repository](https://github.com/itbench-hub/ITBench)
- [Kubernetes debugging docs](https://kubernetes.io/docs/tasks/debug/) and [kubernetes/website](https://github.com/kubernetes/website)
- [RCAEval on Hugging Face](https://huggingface.co/datasets/phamquiluan/RCAEval), [Zenodo record](https://zenodo.org/records/14590730) and [GitHub](https://github.com/phamquiluan/RCAEval)
- [IBM TechQA code](https://github.com/ibm/techqa), [PrimeQA/TechQA data](https://huggingface.co/datasets/PrimeQA/TechQA) and [TechQA paper](https://arxiv.org/abs/1911.02984)
- [RAGBench](https://huggingface.co/datasets/galileo-ai/ragbench) and [RAGBench paper](https://arxiv.org/abs/2407.11005)
