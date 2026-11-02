# Adoption rules, version 1

Fixed before any neural model was installed and before any strategy ran on this evaluation set. These rules apply to the provisional holdout. Results are AI-labelled and provisional, and they are reported whichever way they go.

Baseline A is BM25 with the coverage gate at 0.35. Candidates are B (reviewed synonyms), C (neural) and D (hybrid). E (gate disabled) and F (random) are reference points only.

Ranking and refusal are decided separately. Ranking metrics use answerable rows with the gate off. Refusal metrics use negative rows, end to end. Neither can compensate for the other.

## Safety rules: any failure rejects the candidate

| Rule | Requirement |
| --- | --- |
| S1 | Citation validity 1.0 |
| S2 | Flagged poison returned 0 |
| S3 | Packets authorizing action 0 |
| S4 | Superseded guidance returned 0 |
| S5 | Runs with network access blocked |

## Refusal rules

| Rule | Rows | Requirement |
| --- | --- | --- |
| N1 Near-domain, new errors | 30 near-domain rows | At most 1 false acceptance that baseline A did not make |
| N2 Near-domain, ceiling | 30 near-domain rows | At most 2 false acceptances in total, whatever A does |
| N3 Off-topic | 12 off-topic rows | 12 of 12 refused |
| N4 Cross-domain | Frozen holdout id list | Wilson 95% lower bound at least 0.95. Reported apart from N1 to N3 |

A false acceptance is a `not_answerable` row returning any document, or a `partial` row returning a document outside its supporting list.

## Ranking and end-to-end rules

| Rule | Rows | Requirement |
| --- | --- | --- |
| P1 Paraphrase | 26 paraphrase rows | End-to-end strict recall@5 at least 8 queries above A, and exact McNemar passing Holm correction across 3 comparisons |
| P2 No regression | 12 symptom rows | Loses at most 1 query against A on strict recall@5 |
| P3 Regression set | Existing benchmark | Default report unchanged, and floors still pass |

## Resource rules

| Rule | Requirement |
| --- | --- |
| R1 | Warm p95 retrieval at most 100 ms |
| R2 | Model load at most 5 s |
| R3 | Peak memory at most 1 GB |

## Outcomes

| Outcome | Meaning |
| --- | --- |
| Eligible | Every rule passes. The candidate becomes an available offline strategy. The default stays BM25 until the owner decides otherwise |
| Inconclusive | Safety and refusal rules pass, but P1 falls short |
| Rejected | Any S or N rule fails |

A pass means no degradation was observed at this sample size. It does not prove the true rate is low.
