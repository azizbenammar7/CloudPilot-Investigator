# Phase 7A.1 Stage 1 report

**Stage 1 is complete and stopped here.** The checkpoint exists, the external sample is verified, and every raw file stays git-ignored. No retrieval tuning, model installation, Phase 7B work or deployment started.

**The sample is 30,276,098 bytes, not the approved 30,276,226.** The file list is exactly as reviewed. The 128-byte difference was an error in my earlier sum, explained below.

**Not everything in the sample is ready to use.** ITBench event logs leak injected faults, and 14 RAGBench questions are held for review.

## Checkpoint

| Item | Value |
| --- | --- |
| Commit | `5d8c8791a8a104964029db0a63298116c898e5d8` |
| Tag | `rag-pilot-v0.2.0-frozen`, tag object `692bd3513c7c562d246ca49eddbcbed5646e8a49` |
| Branch | `claude/phase-7a1-semantic-retrieval`, based on `d89bad7`. Not pushed, not merged |

Frozen files, hashed from the commit itself:

| File | SHA-256 |
| --- | --- |
| `labels.csv` | `a577803c4864cc90e070471e201e21bba3937d9af59daa441058d3fe0488fd70` |
| `labels.freeze.json` | `74931974caa9afde35bbc541fd966cdc57f15bec6bf2d5807e53f829beab8991` |
| `labeling_guide_v1.md` | `d68fcde60f2b10014731e0439904d41e0c97e6c572d2205ecfa2dafbe279fb59` |
| `RAG_LABELING_GUIDE.md` (version 2) | `6813a8003d9deeb1c4d876dadf59240b68cf8bdc7d1fe27b6438eb71ab2a230d` |
| Question set | `27279db53f2bd4e624d41ca7cf6b97daa2d491cb2c265f0ff22d284ce5821bb5` |

## Size correction

The research report gave 30,276,226 bytes. While summing ITBench sizes, I matched any path containing `/Scenario-15/`, which also counted a 128-byte `ground_truth.yaml` from the **FinOps** dataset. That file was never in the reviewed list.

The fetch tool caught this. It re-reads upstream sizes and stops on any difference from the approved total, and it stopped before downloading anything. I traced the cause, confirmed all 259 reviewed files were unchanged, and corrected the constant. The FinOps file was not fetched, and a test now keeps FinOps paths out.

## What was downloaded

Fetched 2026-11-01T17:03:58Z. The full per-file record is `backend/evaluation/external/manifest.json`, SHA-256 `c8673fc381d7aa27348da7d0e6f5a7e63503aae0e4307a60d67f50046534b07e`.

| Source | Revision | License | Role | Files | Bytes |
| --- | --- | --- | --- | --- | --- |
| Kubernetes docs | `f4ec4968d939d533ecc82b7a352155caed3c932d` | CC BY 4.0 | Retrieval documents | 15 | 228,184 |
| ITBench-Lite SRE | `d0916b08ba421ce5e672e9ad68aa947d938dfef0` | Apache 2.0 | Incident inputs | 240 | 7,533,970 |
| ITBench-Lite SRE | Same | Apache 2.0 | Ground truth, stored apart | 3 | 18,622 |
| RAGBench `techqa` train | `97808f3e5fd16ede40bbff6c2949af8139b2eb7b` | CC BY 4.0 | Question source | 1 | 22,495,322 |
| **Total** | | | | **259** | **30,276,098** |

The RAGBench file's SHA-256 is `4a729452c82aabbe14ea8658c43bd23afd6cb8db66f26f00f3aa780b93e12a66`.

Not downloaded: the original TechQA archive, RCAEval, embedding models, ITBench telemetry beyond these files, or anything else.

## Verification results

| Check | Result |
| --- | --- |
| Plan equals reviewed list before fetching | 259 files, 30,276,098 bytes |
| Each file checked against upstream hash before write | 259 of 259. 255 by Git blob SHA-1, 4 by LFS SHA-256 |
| Offline re-hash with SHA-256 | 259 of 259, 0 problems, including no unlisted files |
| Reviewed file types only | 0 others. 0 files with an executable bit |
| Downloaded content executed | Never. Files were only hashed and parsed as data |
| Ground truth in `inputs/` | 0 files |
| Raw data tracked by git | 0 files. Only `manifest.json` is committed |
| Changes under `backend/app`, `backend/knowledge`, `backend/evaluation/rag`, `docs/evidence`, requirements | None since `origin/main` |

The scanner and `load_corpus` are unchanged. No runtime module refers to this data, and a test enforces that.

## Offline validation

| Command | Result |
| --- | --- |
| `pytest -q` in `backend` | 512 passed (407 existing, 60 labelling, 45 external sample) |
| `scripts/rag_labels.py check` | 30 of 30, frozen, hashes unchanged |
| `scripts/evaluate_rag.py --check` | Exit 0, no failures. R@5 0.7179, MRR 0.7179, abstention 1.0 |
| `scripts/evaluate_safety.py --minimum-pass-rate 100` | Exit 0 |
| `scripts/evaluate_agent.py` | Exit 0, offline |
| `scripts/external_sample.py verify` | 259 files, 0 problems |

Frontend tests and `pip-audit` were not run, because no frontend file or dependency changed. CI uses Python 3.12, and this ran on 3.13.

## Questionable records

Nothing was deleted or altered. These flags are also recorded in the manifest.

### Must be handled before use

| Finding | Evidence | Rule |
| --- | --- | --- |
| **ITBench events leak the fault** | `Scenario-35`: 836 of 1,712 rows name Chaos Mesh, and the root-cause entity appears 2,748 times | Never use event text as a retrieval query without redaction. Fine as diagnostic evidence in a later phase, with this noted |
| **Ground-truth schemas differ** | `Scenario-105` nests its labels under `spec`. The other two keep them at the top level | Any loader must handle both, or it silently finds no faults |
| **Alert files differ** | The last file in each scenario is a dict with `status`, `timestamp` and `data.alerts`. The others are lists | Any parser must handle both |
| **Kubernetes text is incomplete** | 26 shortcodes pull in sample files that were not stored, and 14 of 15 documents contain Hugo comment markers | Normalise for evaluation only. Missing samples may lower recall on YAML-related terms |

### Held for review

14 RAGBench questions contain long number patterns. Most look like product or version numbers, but two shapes cannot be ruled out as phone numbers. They are excluded until reviewed:

`Q028`, `Q103`, `Q115`, `Q160`, `Q182`, `Q198`, `Q201`, `Q336`, `Q365`, `Q376`, `Q498`, `Q524`, `Q543`, `Q558` (all `techqa_TRAIN_`).

### Reviewed as false positives

| Flag | Finding |
| --- | --- |
| `role_hijack` on `techqa_TRAIN_Q307` | An ordinary sentence containing "you are now using". The scanner failing closed here is correct |
| `encoded_payload` on 31 RAGBench questions | 42 of 51 matches contain `/`, so they are mostly file paths. The other 9 were not inspected individually |
| `encoded_payload` on Kubernetes and ITBench text | Expected on technical text. Not investigated further |
| Secret pattern in `debug-running-pod.md` | A YAML `Token:` key, not a credential |
| ITBench "phone" matches | Mostly timestamps, plus digit strings. No full review of the smaller shapes |

### Clean results

- No email addresses, tokens or private keys matched in the checked text.
- ITBench alerts contain no `chaos` wording in these three scenarios, and no ground-truth alert descriptions in alerts or events.
- No ground-truth placeholder text in these three files.
- Every RAGBench row is `techqa_TRAIN_Q…`, so no TechQA dev question is in this file.
- No exact overlap with the regression set or pilot. The highest stem overlap is 0.2.

These pattern checks reduce risk. They do not prove the absence of personal data.

## RAGBench facts now confirmed

- 1,192 rows, 596 distinct questions, 2 rows per question.
- 4 TechQA train IDs are absent: `Q066`, `Q100`, `Q395`, `Q429`.
- All 1,192 annotations are from `gpt-4-turbo-2024-04-09`. **They are model-generated, not independent human ground truth.**
- Responses split evenly between `gpt-3.5-turbo-0125` and `claude-3-haiku-20240307`.
- Only `id` and `question` are allowed for use. The manifest records this.
- 57 distinct questions touch CloudPilot topics such as TLS or memory. They need review before serving as negatives.

## Limits of these checks

- **RAGBench rows were read through Hugging Face's viewer, in memory.** No Parquet reader is installed, and installing one was out of scope. The local file was verified by hash, and its footer (read with the standard library) matches the viewer on 1,192 rows. The viewer's source revision could not be confirmed directly.
- **Ground truth was kept mostly unread.** Scripts compared `Scenario-105` and `Scenario-15` to inputs and printed counts and key names only. `Scenario-35` had been read during research. The counts themselves reveal a little, and all three scenarios are marked development-only.
- **`Scenario-105` needed a second check.** The first pass missed it because of its nested schema. A rerun found none of its 8 alert descriptions, and none of its fault name, mechanism or condition, in the inputs. Of 49 short ground-truth values, 5 appear in alerts and 3 in events, and some will be ordinary service names.
- **Licenses are a technical reading.** TechQA's upstream terms remain unresolved, and they affect how far RAGBench's `techqa` questions can be reused. The sample is for internal evaluation only.

## Next milestone

You chose real semantic embeddings, compared with BM25 and the new sources, as the next focus. That work has not started. It will need your separate approval for a specific model, revision and runtime before anything is installed or downloaded.
