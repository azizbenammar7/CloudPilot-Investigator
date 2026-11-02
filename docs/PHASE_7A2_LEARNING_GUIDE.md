# Phase 7A.2 learning guide: neural retrieval

This guide is written for someone with Cloud and DevOps experience who is learning AI Engineering. It explains the ideas behind the [Phase 7A.2 proposal](PHASE_7A2_NEURAL_RETRIEVAL_PROPOSAL.md).

**The goal in one sentence:** CloudPilot should find the right runbook when an engineer describes an incident in their own words, and refuse when no runbook applies.

## The problem, with real numbers

Here is a real benchmark question and the symptoms from its correct runbook:

| Text | Words |
| --- | --- |
| Question | `my container keeps dying right after it boots and Kubernetes waits longer each time` |
| Runbook | `A pod reports CrashLoopBackOff and the restart count climbs on every check. The kubelet waits longer between attempts, up to the five minute back-off ceiling.` |

Our tokenizer finds only two shared stems: `wait` and `longer`. The overlap is 0.07 (shared stems divided by all distinct stems).

A second pair shares nothing at all, an overlap of 0.00:

| Text | Words |
| --- | --- |
| Question | `a machine in the cluster is short on RAM and workloads are being kicked off it` |
| Runbook | `The node condition MemoryPressure turns true and pods show the status Evicted.` |

An engineer sees that these mean the same thing: machine is node, RAM is memory, and kicked off is evicted. Keyword search cannot. Embeddings try to capture that meaning as numbers.

We expect a neural model to score these pairs well above their word overlap, but **we have not measured it**, because no model is installed. Exercise 1 lets you find out.

## 1. Text tokenization

A model cannot read text, so text must first become a list of integer IDs. Think of it as a parser turning a log line into fields.

BM25 and neural models tokenize differently:

| | CloudPilot BM25 | BERT-style WordPiece |
| --- | --- | --- |
| Goal | Words to count | Pieces in a fixed vocabulary |
| Example | `restarting` becomes `restart` | `crashloopbackoff` may split into several pieces such as `crash`, `##loop`, and so on |
| Vocabulary | Whatever is in the corpus | Fixed at about 30,522 entries |
| Unknown words | Weighted heavily by our gate | Split into smaller known pieces |

A model also adds special tokens. `[CLS]` marks the start and `[SEP]` marks the end. Text longer than the model's limit is cut off, which is called truncation. That is one reason chunk size matters.

## 2. Transformer attention

Earlier word-vector methods gave `pool` one meaning everywhere. A transformer works out meaning from context, so `pool` near `connection` differs from `pool` near `thread`.

Attention lets each token look at every other token and decide which ones matter for its meaning. For each token, the model computes three things:

- A **query**: what am I looking for?
- A **key**: what do I offer?
- A **value**: what is my content?

A token compares its query with other tokens' keys, then blends their values, weighted by how well they matched. Stacking layers lets meaning build up. BGE small has 12 layers, and MiniLM has 6.

A rough DevOps analogy is a service mesh in which every service asks all the others for relevant context, and each one's contribution is weighted by relevance. Each layer is another round of that exchange.

## 3. Sentence embedding pooling

The transformer outputs one vector per token, but search needs one vector per text. Pooling reduces many vectors to one.

| Method | How | Used by |
| --- | --- | --- |
| CLS pooling | Take the vector of the `[CLS]` token | BGE small |
| Mean pooling | Average token vectors, ignoring padding | MiniLM |

This is not interchangeable. Each model was trained with one method, and using the other will quietly reduce quality. No error appears, which makes it a classic silent bug.

## 4. Dense versus sparse vectors

| | Sparse (BM25, TF-IDF) | Dense (embeddings) |
| --- | --- | --- |
| Length | One slot per vocabulary term | Fixed, 384 here |
| Values | Mostly zero | Almost all non-zero |
| Each dimension means | A specific word | Nothing a person can name |
| Good at | Exact identifiers such as `pg_stat_activity` | Meaning and paraphrase |
| Weak at | Different wording | Rare exact terms, versions, error codes |

Storage is simple arithmetic: 384 dimensions at 4 bytes each is 1,536 bytes per chunk. Our 100 chunks need 153,600 bytes.

## 5. Cosine similarity

Cosine similarity measures the angle between two vectors, ignoring their length:

```text
cosine(a, b) = (a · b) / (|a| × |b|)
```

A value of 1 means the same direction, 0 means unrelated, and negative means opposed.

If vectors are normalized to length 1, cosine is just the dot product. That is why we normalize everything first: one fast multiplication gives the answer.

**Scores are not probabilities.** A cosine of 0.7 does not mean a 70% chance of being right. The range also differs by model, so a threshold must be chosen from data for each model.

## 6. BM25 versus neural embeddings

BM25 scores a document by how often it contains the query's words, weighted by how rare they are, and adjusted for document length.

| Question type | BM25 | Neural |
| --- | --- | --- |
| `pg_stat_activity idle in transaction` | Strong | May blur the exact term |
| `the app cannot get a free database handle` | Weak | Expected to be stronger |
| `exit code 137` | Strong, exact | May confuse similar codes |
| Explainability | High: you can see which words matched | Low |
| Cost | Under 1 ms here | Estimated 5–30 ms per query, not measured |

Neither replaces the other. They fail in different ways, and that is why hybrid retrieval exists.

## 7. Semantic relevance gating

Ranking always produces a top result, even for `how do I bake bread`. A gate decides whether that top result is good enough to return.

| | Coverage gate (now) | Semantic gate (proposed) |
| --- | --- | --- |
| Signal | Share of query terms found in a chunk | Cosine between query and chunk |
| Strength | Refuses off-topic questions well | Can accept paraphrases |
| Weakness | Rejects valid paraphrases | May accept similar-sounding questions |

Here is the key lesson from our audit. With the gate off, BM25 reached paraphrase recall@5 of 1.0 on 10 held-out questions. With the gate on, it reached 0.1. The ranker found the documents, and the gate threw them away. On our small corpus, the most valuable use of embeddings may be a better gate.

## 8. Hybrid retrieval and reciprocal rank fusion

BM25 scores and cosine scores use different scales, so adding them is meaningless. Reciprocal rank fusion (RRF) uses only positions:

```text
score(doc) = sum over rankers of 1 / (k + rank)
```

With `k = 60`, a document ranked 1st by BM25 and 3rd by the neural model scores:

```text
1/(60+1) + 1/(60+3) = 0.016393 + 0.015873 = 0.032266
```

A document ranked 1st by only one ranker scores 0.016393. So agreement between rankers beats a strong result from one. `k` limits how much a single top position can dominate.

The DevOps parallel is alert correlation: two independent monitors agreeing is stronger evidence than one loud signal.

## 9. Negative-query abstention

Abstention means returning nothing on purpose. For an incident tool, a wrong confident answer can be worse than no answer.

Negatives vary in difficulty:

| Type | Example | Difficulty |
| --- | --- | --- |
| Off-topic | `quarterly sales forecast for EMEA` | Easy |
| Near-domain | `kafka consumer group rebalance lag` | Hard: sounds like SRE work, but no runbook covers it |
| Cross-domain | A real IBM product question | Usually easy |

Near-domain is where neural models may fail, because embeddings capture topic similarity. Kafka lag may land close to our latency runbook. High similarity is not the same as an answer.

Pooling all negatives hides this. If 100 easy negatives pass and 10 hard ones fail, overall abstention still looks like 91%. Always report by class.

## 10. Benchmark design and data leakage

Leakage means information about the answer reaches the system or the experimenter before the test. The result then looks better than reality, just as a staging test that shares production's cached answers proves little.

Real leaks from this project:

| Leak | Why it matters | Control |
| --- | --- | --- |
| Held-out misses printed in a report | Anyone tuning has seen the test | Treat that set as regression only |
| ITBench events naming Chaos Mesh | A query would contain the answer | Exclude events |
| Guide example resembling a pilot answer | The labeller gets a hint | Fixed in guide version 2 |
| RAGBench validation and test rows | They hold TechQA dev questions | Exclude them |
| Same author for questions and labels | Shared blind spots | Report as a limit |

The discipline has four rules:

1. Split the data first.
2. Tune only on development rows.
3. Write adoption rules before seeing results.
4. Open the holdout once, and report the result whatever it shows.

## Exercises for after installation is approved

These need the approved runtime. Do not run them yet.

### Exercise 1: measure the gap

Using the two question and runbook pairs above, compare word overlap with cosine similarity.

```python
import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

MODEL_DIR = "path/to/approved/model"
PREFIX = "Represent this sentence for searching relevant passages: "

tokenizer = Tokenizer.from_file(f"{MODEL_DIR}/tokenizer.json")
tokenizer.enable_truncation(max_length=512)
session = ort.InferenceSession(f"{MODEL_DIR}/onnx/model.onnx", providers=["CPUExecutionProvider"])


def embed(text: str) -> np.ndarray:
    encoding = tokenizer.encode(text)
    feed = {"input_ids": np.array([encoding.ids], dtype=np.int64),
            "attention_mask": np.array([encoding.attention_mask], dtype=np.int64),
            "token_type_ids": np.array([encoding.type_ids], dtype=np.int64)}
    tokens = session.run(None, feed)[0]
    vector = tokens[0, 0]  # CLS pooling
    return vector / np.linalg.norm(vector)


# TODO: embed the question with PREFIX and the runbook text without it.
# TODO: print the dot product, then compare it with the word overlap above.
```

The input names are the usual ones for this kind of model, but they are unverified for this file. Inspect `session.get_inputs()` first.

**Questions to answer:**

1. Is cosine clearly higher than word overlap?
2. What happens if you remove `PREFIX`?
3. What does cosine give for a near-domain question such as `kafka consumer group rebalance lag`? Is it close to the paraphrase scores? If it is, what does that tell you about a single threshold?

### Exercise 2: compute metrics by hand

This one needs no model, only the standard library. The ranked lists are invented for practice. Implement the three functions, and check your answers before looking at any library.

```python
import math

results = {
    "q1": {"ranked": ["A", "B", "C"], "relevant": {"B"}},
    "q2": {"ranked": ["D", "E", "F"], "relevant": {"D", "F"}},
    "q3": {"ranked": ["G", "H", "I"], "relevant": {"Z"}},
}


def recall_at(ranked, relevant, k):
    ...  # share of relevant documents in the top k


def reciprocal_rank(ranked, relevant):
    ...  # 1 / position of the first relevant document, or 0


def wilson_interval(successes, total, z=1.96):
    ...  # return (low, high) for a proportion


# Expected mean recall@3 is 0.6667. Expected MRR is 0.5.
# Then: what is the 95% interval for 2 hits out of 3?
# What does its width tell you about claims made from 3 questions?
```

## Interview questions

| # | Question | A strong answer covers |
| --- | --- | --- |
| 1 | Your RAG system returns irrelevant documents for out-of-scope questions. How do you fix it without hurting recall? | Separate ranking from relevance, measure negatives by class, tune a threshold on dev data, and accept that thresholds are model-specific |
| 2 | When would BM25 beat a neural retriever in production? | Exact identifiers, error codes and rare terms, plus explainability and cost, and why hybrid retrieval is often the answer |
| 3 | How can a retrieval evaluation mislead you, and how do you prevent that? | Leakage, reused test sets, same-author labels, pooled metrics, small samples, intervals and paired tests |
| 4 | How do you keep prompt injection in retrieved documents from reaching agent actions? | Retrieved text as untrusted data, fixed packet fields, and an authority boundary in code rather than in prompts. Scanners help but can be evaded |
| 5 | You want to run an embedding model offline in a regulated environment. What do you verify? | Pinned revision, hashes, no pickle or remote code, minimal runtime, network blocked, license, reproducibility, and a versioned vector cache |
