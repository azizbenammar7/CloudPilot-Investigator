# Phase 7A.2 evaluation set

**The set is frozen and validated, and no strategy has run on it.** It holds 157 questions: 100 in a sealed holdout and 57 for development.

**These are AI-generated questions with AI-generated labels.** Use them as a provisional evaluation set. They cannot support a claim of independent validation or human ground truth.

At freeze time, no model was downloaded and no dependency was installed. BGE was approved and installed later, and only development rows were used. See the [development results](PHASE_7A2_DEVELOPMENT_RESULTS.md).

## Size and distribution

| Class | Holdout | Development | Total |
| --- | --- | --- | --- |
| Paraphrase | 26 | 14 | 40 |
| Near-domain negative | 30 | 10 | 40 |
| Off-topic negative | 12 | 8 | 20 |
| Technical symptom | 12 | 8 | 20 |
| Ambiguous | 8 | 7 | 15 |
| Multi-document | 8 | 4 | 12 |
| Contradictory | 4 | 6 | 10 |
| **Total** | **100** | **57** | **157** |

| Holdout answerability | Rows |
| --- | --- |
| `answerable` | 52 |
| `not_answerable` | 37 (25 near-domain, 12 off-topic) |
| `partial` | 11 (5 near-domain, 6 ambiguous) |

The holdout met every quota. Development is 3 multi-document rows short, because 6 candidates missed that class. Allocation favours paraphrase and near-domain rows, since the adoption rules test those two classes. A further 525 cross-domain negatives are split into 262 development and 263 holdout ids, reported separately.

## How it was made

| Step | Who | Result |
| --- | --- | --- |
| Stage | Script | Sealed folder outside the repository, with a random salt that this session never printed |
| Generate answerable classes | Fresh agent, `claude-sonnet-5-5`, runbooks only | 102 questions |
| Generate negatives and ambiguous | Fresh agent, `claude-sonnet-5-5`, 19 titles only | 90 questions |
| Screen | Script, no retriever | 192 of 192 kept |
| Label pass 1 | Fresh agent, `claude-opus-5-5` | 192 rows |
| Label pass 2 | Fresh agent, `claude-sonnet-5-5` | 192 rows |
| Resolve | Script, fixed rules | 176 usable rows |
| Split and freeze | Script, salted order | 100 and 57 rows. 19 usable rows beyond the quotas stay unused |

Labellers received Guide v2, all 20 runbooks and the catalog. They did not receive target classes, the other pass, retrieval scores, the pilot, `author_intent.csv` or earlier benchmark results. Model names above come from the agent transcripts.

**Changes from the plan:**

- **Pass 2 was meant to run on Fable, but it failed** because the account ran out of usage credits, with no labels written. It was rerun on Sonnet. **Sonnet therefore also wrote the questions**, so that pass is less independent than planned.
- **Size** follows your 120–160 request, not my earlier 160-row holdout proposal, and a dev split now comes from the same set.
- **Three rules were added before any question existed:** rows differing only in supporting documents are kept with the shared set, rows missing their intended class are dropped, and copied paraphrases are rejected.

## Quality checks

| Check | Result |
| --- | --- |
| Label schema, both passes | 192 of 192 valid, exact labeller identity on every row |
| Document references, frozen rows | 132 references, 0 unknown, 0 superseded |
| Runbook coverage in holdout | All 19 active runbooks appear as primary, 1 to 6 times each |
| Answerability agreement | 97.9%, kappa 0.96 |
| Exact primary-set agreement | 94.3% |
| Accepted outright | 151 of 192 |
| Supporting set narrowed | 21 |
| Role disputed, narrower primary kept | 4 |
| Contested, dropped | 5 |
| Missed target class, dropped | 11 (6 multi-document, 5 near-domain) |
| Class disputes in frozen rows | 7. The generator's target class is reported |

Agreement here measures consistency between related models. It is not inter-annotator agreement, and it says nothing about whether labels are correct. The pass-to-pass agreement covers all 192 rows, before contested and missed rows were removed.

## Duplicate and leakage analysis

| Check | Result |
| --- | --- |
| Compared with | 96 regression, 30 pilot, 596 RAGBench questions |
| Rejected by the screen | 0 of 192 |
| Highest stem overlap, holdout | Regression 0.455, pilot 0.263, development 0.200. Limit 0.6 |
| Highest stem overlap, development | Regression 0.500, pilot 0.500 |
| Holdout rows at 0.4 or above | 1 against regression, 0 against pilot, 0 against development |
| Highest overlap inside the holdout | 0.278 |
| Shared ids or text, dev and holdout | 0 |
| Paraphrases copying 5 runbook words | 0 |
| Retriever or gate run on any question | Never |
| Agent access to forbidden files | 0 hits. Tool calls were audited as counts, for benchmark, pilot, report and intent files |

Stem overlap cannot catch same-meaning rewording. Semantic duplicates may remain.

**Leak found and contained.** The audit found two agents had written helper scripts into this session's scratchpad, not their stage folders. `gen_g1.py` and `l2.py` probably contain questions and labels. Both were moved to the sealed folder unread, and the holdout hash is unchanged.

**Remaining exposure:**

| Exposure | Status |
| --- | --- |
| Agent transcripts in the session's temporary folder | Contain question text in plaintext. Never read |
| Sealed folder | Plaintext, readable by any local agent, until you encrypt it |
| This session | Saw counts, ids, hashes and path strings. Never saw a holdout question or label |

**True isolation cannot be enforced here.** This session never read the holdout, and that is the only claim being made. Claude-written paraphrases may suit neural models, which is a bias against BM25. The set remains synthetic, and its class mix was chosen, not observed.

### Seal it

This encrypts the whole folder with a passphrase only you know. Choose a passphrase, and keep it out of any agent chat. Decrypt only for the one-shot evaluation.

```bash
tar -C "$HOME/CloudPilot-sealed" -czf - rag-eval-v1 | openssl enc -aes-256-cbc -pbkdf2 -salt -out "$HOME/CloudPilot-sealed/rag-eval-v1.tar.gz.enc"
```

After confirming the encrypted file exists, you can remove the plaintext folder yourself. The frozen hash still identifies the holdout after decryption.

## Frozen checksum manifest

Frozen 2026-11-01T18:10:34Z. Full record: `backend/evaluation/sealed/provisional_eval_v1.manifest.json`.

| Item | SHA-256 |
| --- | --- |
| Sealed holdout | `bc6a7614cf81ad54c85e72d4e05ee7cdb6235e9f3de4187c18a0432e136a3b6a` |
| Development rows | `7949150c819a7b2cfb328d944220dac21e2e3f4c96f624c4f946b1318255f6f3` |
| Label pass 1 | `d0a2af38fdb94a9904a4d28fc13a5cb018c54aad75818457210fb3546ab58c4a` |
| Label pass 2 | `b91db29d9d4aacd1a1225d31cd8fc7b5ff54dddb5995e8e620829c959752ce2f` |
| Adoption rules v1 | `99014f7ceb6bc07c194914e7a6336e8ef8d06a0c0529aeb557e3961850bd066a` |
| Cross-domain split | `1426fec6f2d6d17c252e443553547e671ca0fcf2722edb2d85c6163a17b15c65` |
| Manifest | `ca89dadebce5a030f526f338d1047541ffef877203e3ce97e1f3e85c7e0f089f` |
| Guide v2 | `6813a8003d9deeb1c4d876dadf59240b68cf8bdc7d1fe27b6438eb71ab2a230d` |
| Corpus fingerprint | `6f8d5cd6e47ac0921c820818ed936b85fcb4aabbb1362169b6b683ce1ff5678e` |
| Pilot labels | `a577803c4864cc90e070471e201e21bba3937d9af59daa441058d3fe0488fd70` |

The manifest also pins the four agent prompts, target classes, external manifest, regression queries and salt. A second freeze is refused. These files are uncommitted, so this detects accidents, not deliberate edits.

## Adoption rules

The full rules are in `backend/evaluation/sealed/adoption_rules_v1.md`, pinned by hash before any result exists.

Ranking and refusal are decided separately, and neither can compensate for the other. Metrics stay separate too: ranking uses answerable rows with the gate off, and refusal uses negative rows end to end.

| Group | Rule |
| --- | --- |
| Safety | Citation validity 1.0. No poison, authorizing packet or superseded guidance. Works with network blocked. Any failure rejects |
| Near-domain | **At most 1 new false acceptance against BM25, and at most 2 in total, of 30** |
| Off-topic | 12 of 12 refused |
| Cross-domain | Wilson lower bound at least 0.95 on 263 ids, reported apart |
| Paraphrase | Strict recall@5 at least 8 of 26 above BM25, with exact McNemar passing Holm correction for 3 comparisons |
| Regression | Loses at most 1 of 12 symptom rows, and existing benchmark unchanged |
| Resources | p95 at most 100 ms, load at most 5 s, peak memory at most 1 GB |

Every safety and refusal rule must pass. If they pass but paraphrase falls short, the result is inconclusive. The default stays BM25 in every case until you decide otherwise.

### Why this replaces the 0.15 margin

On 30 rows, a 0.15 margin would allow 4.5 extra false acceptances. It would also suggest more precision than the sample has. Even 0 failures in 30 gives a 95% upper bound of 0.114, so this sample cannot prove a rate below 11%. So the rule is a count limit, not a claimed non-inferiority proof.

| True false-acceptance rate | Pass chance, limit 2 of 30 | Pass chance, limit 1 of 30 |
| --- | --- | --- |
| 2% | 98% | 88% |
| 5% | 81% | 55% |
| 10% | 41% | 18% |
| 20% | 4% | 1% |

The limit is 1 when BM25 makes no false acceptance, because of the new-errors rule, and up to 2 otherwise. A harmful strategy is very unlikely to pass. A good one can still fail by chance, which is the safer direction. **A pass means no degradation was observed at this size. It does not prove the true rate is low.**

An earlier draft required an off-topic Wilson bound of 0.85. With 12 rows the best possible value is 0.757, so it could never pass. It now requires 12 of 12, with the cross-domain pool supplying the larger sample.

## What was not done

No model, dependency, neural code, threshold tuning, agent run, MCP change, push or merge happened. The pilot, external sample, commits and historical evidence are unchanged. This document had no independent reader test.
