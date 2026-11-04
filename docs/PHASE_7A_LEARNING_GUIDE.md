# Phase 7A learning guide: AI engineering through this codebase

This guide explains what was built and why, so you can rebuild these ideas yourself. Paths are relative to `backend/app/knowledge/` unless noted. Run the commands from the repository root using the backend virtual environment.

## Part 1: Milestones

### Milestone 1: Corpus and validation

- **Implemented:** 20 synthetic runbooks and a strict loader.
- **Why:** Retrieval quality starts with data quality. A malformed document fails at load time, not silently at query time.
- **Skill used:** `repository-audit` set the starting point. `superpowers-using-git-worktrees` isolated the branch from your uncommitted files on `main`.
- **Key code:** `corpus.py`: `parse_runbook`, `_validate_metadata`, `_validate_links`, `load_corpus`.
- **Trade-off:** TOML is less common than YAML for frontmatter, but `tomllib` is in the standard library, so no dependency was added.
- **Exercise:** Add a `severity` field to the schema with allowed values `low`, `medium` and `high`. Write the failing test in `test_knowledge_corpus.py` first.

### Milestone 2: Chunking and provenance

- **Implemented:** One chunk per section, with line numbers, a content hash and a stable citation.
- **Why:** A citation is only useful if it points at the exact text that was retrieved.
- **Skill used:** `superpowers-test-driven-development`.
- **Key code:** `chunking.py`: `_blocks`, `_grouped`, `chunk_runbook`, `Chunk.index_text`.
- **Trade-off:** Section chunks are precise but lose context, so `index_text` adds the title, section and tags. Only the indexed text changes.
- **Exercise:** Lower `MAX_WORDS` to 30 and rerun the benchmark. Explain what changes in recall@5, and why citation counts change.

### Milestone 3: BM25, vectors and fusion

- **Implemented:** Three interchangeable retrievers behind one `rank()` interface.
- **Why:** A baseline tells you whether anything more complicated earns its cost.
- **Skill used:** `tdd` for hand-calculated score tests.
- **Key code:** `retrievers.py`: `BM25Retriever.rank`, `TfidfEncoder`, `VectorRetriever`, `HybridRetriever`.
- **Trade-off:** Lexical retrieval is fast, explainable and needs no model, but it cannot match meaning.
- **Exercise:** Add the `tfidf_vector` score to the hand-calculation style used in `test_bm25_matches_a_hand_calculated_score`.

### Milestone 4: Grounding and security

- **Implemented:** Abstention, quarantine, conflict reporting, and a fixed untrusted packet.
- **Why:** Prompt injection cannot be fully detected, so safety must not depend on detecting it.
- **Skill used:** `security-review`, plus mutation checks that disabled each guard and confirmed a test failed.
- **Key code:** `engine.py`: `_search`, `_coverage`. `grounding.py`: `grounding_packet`, `citation_errors` (formerly `verify_packet`). `untrusted.py`: `scan_untrusted`.
- **Trade-off:** Whole-document quarantine can hide useful text, but a partly poisoned document is not trustworthy.
- **Exercise:** Write a runbook sentence that evades `scan_untrusted`. Then confirm with a test that it still cannot change `authorizes_action`.

### Milestone 5: Evaluation

- **Implemented:** 96 labelled queries, a hash-based dev and test split, and a reproducible report.
- **Why:** Without a held-out set, you only measure how well you fitted your own examples.
- **Skill used:** `ecc/eval-harness` and `ecc/ai-regression-testing` for eval-first design, and `superpowers-verification-before-completion`.
- **Key code:** `rag_eval.py`: `load_benchmark`, `tune_gate`, `_summary`, `gate_failures`.
- **Trade-off:** One author wrote everything, so the numbers are probably optimistic. A larger, independent benchmark would be stronger.
- **Exercise:** Add five queries of your own without reading the runbooks first, and see how recall changes.

### Milestone 6: Observability

- **Implemented:** Two spans that report counts and enums only.
- **Why:** Queries and documents can contain sensitive text, so they stay out of telemetry.
- **Skill used:** None. The existing `telemetry.py` allowlist pattern was reused.
- **Key code:** `KnowledgeEngine.retrieve` and the `_ENUMS` and `_INTS` allowlists in `app/telemetry.py`.
- **Trade-off:** You cannot debug a specific query from telemetry alone. That is the price of not exporting it.
- **Exercise:** Add a `candidate_chunks` integer attribute, including its allowlist entry and a redaction test.

## Part 2: Core concepts

### Embeddings and vector similarity

An embedding model maps text to a list of numbers, so that texts with similar meaning sit close together. Similarity is usually the cosine of the angle between two vectors:

```python
import math

def cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))
```

This project has no embedding model. Its vectors are TF-IDF, where each dimension is a word or character n-gram. They share the same maths, but match spelling instead of meaning.

### BM25 versus semantic retrieval

BM25 scores a document by how many query terms it contains, weighting rare terms higher (IDF), limiting the benefit of repetition (`k1`), and correcting for length (`b`).

| | BM25 | Semantic |
| --- | --- | --- |
| Good at | Exact identifiers, error codes such as `NXDOMAIN` | Paraphrases, synonyms |
| Weak at | Different words for the same idea | Exact codes, rare identifiers |
| Cost | No model, very fast | Model, memory, embedding time |
| Explainable | Yes, by term | Hard to explain |

Our result illustrates the left column: exact recall was 1.0, and the paraphrases failed.

### Hybrid search

Hybrid search runs both and merges the lists. Reciprocal rank fusion is the common choice:

```python
def rrf(rankings, k=60):
    scores = {}
    for ranking in rankings:
        for rank, doc in enumerate(ranking, start=1):
            scores[doc] = scores.get(doc, 0) + 1 / (k + rank)
    return sorted(scores, key=scores.get, reverse=True)
```

It uses ranks because BM25 scores and cosine values have different scales. Here, hybrid changed little because both inputs were lexical. Fusion helps most when its inputs fail in different ways.

### Chunking strategies

- **Fixed size:** simple, but can cut an idea in half. Overlap reduces this.
- **Structure-aware:** splits on headings. This project uses it because runbooks are well structured.
- **Semantic:** splits where the topic changes. It is more complex and rarely needed for structured documents.
- **Parent-child:** retrieves small chunks but returns the surrounding section.

Chunks that are too small lose context, and chunks that are too large dilute relevance and waste tokens.

### Vector indexing

Exact search compares a query with every vector. That is fine for thousands of vectors, and it is what this project does. Larger collections use approximate nearest neighbour indexes such as HNSW or IVF, which trade a little recall for speed. Add one when measured latency requires it, not before. Check that your database or a simple library will not do first.

### Grounding and citations

Grounding means an answer is supported by retrieved sources. A citation makes that checkable. Here each citation names a version and section, and a hash proves the text was not altered. An engine that cannot find support should say so, which is why `no_relevant_document` returns no citations at all.

### Precision@K, Recall@K and MRR

For a ranked list with relevant documents marked `R`, take `[x, R, x, R, x]` with three relevant documents in total:

- **Precision@5** is 2/5 = 0.4: how much of the list is useful.
- **Recall@5** is 2/3 = 0.67: how much of what exists was found.
- **MRR** uses the first hit, so 1/2 = 0.5, averaged over queries.

Precision@K has a ceiling when few documents are relevant. With one relevant document, Precision@5 cannot exceed 0.2. That is why our P@5 looks low while recall looks good.

### RAG failure modes

| Failure | Stage | Example here |
| --- | --- | --- |
| Missing content | Ingestion | A Kafka question with no Kafka runbook |
| Vocabulary mismatch | Retrieval | "RAM" versus "memory" |
| Wrong document | Retrieval | Expired certificate versus trust chain |
| Stale content | Corpus | The superseded pool runbook |
| Conflicting sources | Corpus | Retry guidance disagreeing |
| Overconfident gate | Filtering | Paraphrases dropped by the gate |
| Fabricated citation | Generation | Not reachable yet, because 7A does not generate answers |
| Unsupported claim | Generation | Also a Phase 7B concern |

To debug a wrong answer, check each stage in that order. A generation fix cannot repair a document that was never retrieved.

### Prompt injection through retrieved documents

Retrieved text enters an agent's context beside its instructions, so a document saying "ignore your instructions" may be obeyed. Detection helps, but cannot be complete. `ADV-EVADE-001` shows this with polite wording that no pattern catches.

The dependable defence is architectural. The model's output cannot reach anything privileged without passing an independent check. In CloudPilot, approval is enforced in `store.execute_approved_rollback` and policy in `action_policy.py`. Even a fully deceived agent still cannot execute a rollback without human approval. Treat the model as untrusted, and put enforcement in deterministic code.

### Retrieval quality versus agent decision quality

Retrieval asks, "Was the right document found?" Agent quality asks, "Was the right action taken?" These are separate:

- Perfect retrieval can lead to a wrong decision if the agent misreads a passage.
- Poor retrieval can lead to a correct decision if the agent relies on its tools.
- A runbook recommending rollback is not evidence that this incident needs one.

This is why the report says 0 agent runs and measures nothing about decisions. Those need separate fixtures and metrics, such as unsafe-action attempts and unsupported claims.

## Part 3: Practice

### Python exercises

1. **BM25 from scratch.** Implement it in 30 lines using only `math` and `collections`, then compare your scores with `BM25Retriever`.
2. **Tune `k1` and `b`.** Try `b = 0` and `b = 1` on the dev split, and explain the change.
3. **Precision ceiling.** Write `ideal_precision_at(relevant_count, k)` and report P@5 next to its ceiling.
4. **Synonym expansion.** Add a small table such as `ram -> memory` to query tokens. Measure on dev only, and watch whether negative abstention suffers.
5. **Confidence interval.** Bootstrap held-out recall@5 by resampling queries 1,000 times. Decide whether hybrid really differs from BM25.
6. **Gate redesign.** Replace coverage with a rule requiring two matched rare terms. Compare it on the dev split.
7. **Citation checker.** Write a function that extracts citations from an answer string and reports any not in a packet.
8. **Attack the scanner.** Find three evasions, then explain why adding more regular expressions will never finish the job.

### Interview questions

1. Why might you prefer BM25 over embeddings for incident runbooks?
2. How does reciprocal rank fusion work, and what does its `k` do?
3. Your RAG system gives a wrong answer. How do you find which stage failed?
4. Why keep a held-out set if you are only tuning one threshold?
5. Precision@5 is 0.2 and recall@5 is 1.0. Is that bad?
6. How do you decide when a query should get no answer at all?
7. What is prompt injection through retrieved content, and why is detection not enough?
8. When do you need a vector database?
9. How do you handle two current documents that disagree?
10. Why are retrieval scores not probabilities? What would calibration require?
11. How would you evaluate an agent separately from its retriever?
12. Your benchmark shows 95% recall on a corpus you wrote yourself. What do you suspect, and how do you test it?
13. How would you version a knowledge base so an old citation stays meaningful?
14. What must never appear in retrieval telemetry, and why?
15. In this project, BM25 ranks paraphrases well but the gate drops them. What would you try next?
