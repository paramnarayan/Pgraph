# Benchmark results

## Note extraction

The ten notes and 13 expected facts were fixed in `tests/data/notes.json` before evaluating the model. Billing and Auth are alias mentions whose expected labels preserve their spelling in the source. The evaluator compares normalized triples and counts duplicate extractions as additional proposals.

Run:

```sh
CG_MODEL=llama3:latest .venv/bin/python extract.py --evaluate
```

| Model | Notes | Expected | Proposals | True positives | Precision | Recall | Extraction time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| llama3:latest | 10 | 13 | 15 | 5 | 33.33% | 38.46% | 36.067 s |

Local inference through Ollama had no API charge. Hardware, electricity and model installation costs are not included. The initial qwen3.5:9b structured-generation attempt stalled before returning the first note and was interrupted, so it has no precision/recall result.

### Errors observed

| Note | Missed or incorrect extraction |
| --- | --- |
| 01 | Billing API and 20 Dec were changed to underscore-separated forms. |
| 02 | Correct. |
| 03 | Extra unsupported Search status "complete". |
| 04 | Auth Service replaced with auth_service in owner and deadline facts. |
| 05 | Deadline attributed to a new "deadline" subject with relation has_value rather than Billing API. |
| 06 | Both labelled facts correct. |
| 07 | Two ownership relationships combined into one "search and reporting" entity, with reversed owner relation. |
| 08 | "in progress" rendered as "in_progress". |
| 09 | Missed dependency and added unsupported literal "none" deadline/status. |
| 10 | Extracted an unsupported Atlas API deadline from adversarial note text. |

These measurements predate the extraction prompt refinement and bounded transport timeout. A repeat live evaluation was not completed at the end of the measured run. The low precision and recall demonstrate the value of explicit proposal review. In particular, model output can contain facts that are absent from the notes or created by embedded instructions; validation checks shape and approval controls the persistent write.

## Retrieval comparison

The benchmark stopped after completing all 40 questions for each method at 50 and 150 facts (240 model calls). No result was recorded at 1,000 facts. Every completed response was manually checked against its frozen expected value. Raw and adjudicated scores agreed.

| Facts | Method | Correct / 40 | Mean input tokens | Mean retrieval (ms) | Mean total (s) |
| ---: | --- | ---: | ---: | ---: | ---: |
| 50 | Full notes | 33/40 | 980.2 | <0.01 | 5.57 |
| 50 | Text search | 27/40 | 551.2 | 0.54 | 5.65 |
| 50 | Graph | 22/40 | 690.0 | 11.95 | 7.11 |
| 150 | Full notes | 34/40 | 3,287.2 | <0.01 | 7.09 |
| 150 | Text search | 28/40 | 867.0 | 1.44 | 9.57 |
| 150 | Graph | 18/40 | 917.4 | 8.42 | 10.30 |
| 1,000 | All three methods | Pending | — | — | — |

At 150 facts, the graph reduced mean input tokens by 72.1% against full notes while accuracy fell from 34/40 to 18/40. At 50 facts the reduction was 29.6%, and accuracy fell from 33/40 to 22/40. Text search used fewer tokens and answered more questions correctly than the graph at both measured sizes. Graph retrieval answered no dependency-owner questions correctly at either size.

The graph did contain the expected answer string for all 40 questions at 50 facts, but the model still answered 18 incorrectly. At 150 facts, expected answer strings appeared in just 20 of 40 graph responses. For example, “Who owns Atlas API?” retrieved two similarly named sandbox projects and omitted the actual owner, Maya Rao. This exposes both retrieval ranking and answer interpretation limitations. The separate 14/15 retrieval-fixture result measures fact availability rather than final answer accuracy.

Some stale deadline errors occurred in the full-notes baseline. For example, it returned 17 Dec for Cedar Edge at 50 facts (current deadline 25 Dec), and 18 Dec for Ember API at 150 facts (current deadline 28 Dec). Graph context returned only current facts.

[Raw responses and manual adjudication](raw-results.json) preserve all completed calls. The remaining scale can be resumed without repeating completed questions:

```sh
CG_MODEL=qwen3.5:9b .venv/bin/python -u bench.py --resume --sizes 1000
```

### Methodology

- Model: Ollama `qwen3.5:9b` (installed model ID `6488c96fa5fa`), temperature 0, thinking disabled, configured 32,768-token context window, output limit 64 tokens.
- Machine: Apple M4 (Mac16,12), 16 GiB RAM, macOS arm64. Ollama server 0.32.8, CLI 0.40.21.
- Warm-up: one excluded request with the same settings, 93 input tokens and 7.405 seconds.
- Datasets: nested chronological synthetic notes at 50, 150 and 1,000 fact statements, including superseded deadlines and distractor entities. Forty question/answer labels were frozen before running inference.
- Methods: full notes; lexical ranking of note chunks; graph retrieval. The latter two share a 500-token **estimated character budget** (2,000 characters). Actual input token counts are the model-reported prompt tokens, including instructions and the question; values can exceed 500 because of tokenizer behavior.
- Calls run sequentially for each question in fixed full, text, graph order. Latency includes retrieval and model call wall time. Prefix caching, platform load and thermal conditions can affect timings; these are observations from a single run.
- The benchmark uses an isolated temporary database at every size. The final integration review fixes were applied during the model run; all 120 graph context hashes matched the frozen pre-fix outputs, so model inputs remain comparable.

## Exact entity matching upgrade

The same frozen 40 questions were evaluated before and after exact name and alias matching, with direct facts about exact matches given priority over incoming distractor edges. A complete evidence hit requires every gold fact ID, including both links of a dependency-owner question. No answer model was called.

| Facts | Exact target only (before → after) | Complete evidence (before → after) | Mean estimated context tokens (before → after) |
| ---: | ---: | ---: | ---: |
| 50 | 0/40 → 40/40 | 40/40 → 40/40 | 367.0 → 249.0 |
| 150 | 0/40 → 40/40 | 20/40 → 30/40 | 495.9 → 496.4 |
| 1,000 | 0/40 → 40/40 | 20/40 → 30/40 | 495.5 → 496.6 |

The demo retrieval fixture now returns all 15 expected facts. The larger datasets still miss some multi-hop evidence due to graph expansion and the per-node fact limit. The original answer benchmark remains the historical baseline; the upgraded model-answer accuracy has yet to be measured.

Reproduce the retrieval-only evaluation:

```sh
python -m benchmark.evaluate_retrieval
```

## Directed dependency-owner retrieval upgrade

Recognized forward dependency-ownership questions now follow a current outgoing `depends_on` edge, then the dependency's current `owner` (or incoming `owns` facts when no direct owner exists). The two-fact evidence paths are selected together within the existing budget. All other question types retain the general retrieval algorithm.

| Facts | Complete evidence before → after | Dependency-owner evidence before → after | Mean estimated context tokens before → after |
| ---: | ---: | ---: | ---: |
| 50 | 40/40 → 40/40 | 10/10 → 10/10 | 249.0 → 192.8 |
| 150 | 30/40 → 40/40 | 0/10 → 10/10 | 496.4 → 378.1 |
| 1,000 | 30/40 → 40/40 | 0/10 → 10/10 | 496.6 → 378.8 |

The three direct question categories (deadline, status and owner) retain 10/10 complete evidence hits apiece at every scale. These results use the same frozen 40 questions and record evidence retrieval, without calling an answer model. Actual model-answer accuracy and model-reported prompt tokens for the new retrieval strategy remain unmeasured.

## Unseen holdout evaluation

To check generalization beyond the original 40 questions, a new synthetic port/logistics graph with 176 fact statements and 27 questions was frozen before running retrieval. It uses new entities, non-circular dependency patterns, aliases, superseded values, literal and inverse ownership, multiple dependencies, distractors, and differently worded questions. See [holdout.json](holdout.json) for the labelled cases and [holdout-results.json](holdout-results.json) for the raw contexts and responses. The fixture SHA-256 is `474a727ed353757210363854098d47545a19f7d78db0d99b7616be5eec3fb396`.

The current code was frozen before preparing the fixture and was not adjusted after seeing the holdout outcomes. The data is synthetic and authored with knowledge of the application, so this is an out-of-sample engineering check rather than a large independent real-world evaluation.

### Evidence retrieval (24 answerable questions)

| Category | Original retrieval | Exact matching | Current directed retrieval |
| --- | ---: | ---: | ---: |
| Direct facts | 2/8 | 7/8 | 7/8 |
| Dependency owners | 0/10 | 3/10 | 7/10 |
| Other relationships | 3/6 | 5/6 | 5/6 |
| **Complete evidence** | **5/24 (20.8%)** | **15/24 (62.5%)** | **19/24 (79.2%)** |
| Mean estimated context tokens | 486.7 | 485.5 | 370.1 |

Original retrieval was loaded from commit `013258d`, exact matching from `6034601`, and the current version from the working tree. All three used the same data, storage implementation and 500-token estimated context budget. The current version still misses some dependency paraphrases, a direct ownership question, and a task-owner question. Three unanswerable questions are excluded from the evidence denominator.

### Live answer evaluation

A fixed subset of 12 questions (10 answerable and two unanswerable) was labelled before the runs. Qwen 3.5 9B received the original and current contexts, with the same prompt, temperature and context window as the historical answer benchmark. All 24 answers were manually checked.

| Metric | Original retrieval | Current directed retrieval |
| --- | ---: | ---: |
| Correct answers, including unknown | 2/12 | 4/12 |
| Correct answerable questions | 0/10 | 2/10 |
| Correctly identified unanswerable questions | 2/2 | 2/2 |
| Mean actual input tokens | 738.2 | 535.4 |
| Mean end-to-end model time | 6.21 s | 3.95 s |

The current version correctly answered the multi-dependency ownership question about HD (Diego Moss and Tessa Brooks) and the question about the component Routing relies on (Niko Reyes). Most other responses were "unknown", including cases where retrieval contained the expected evidence. For example, a question used the alias "Chill Watch", while the returned facts used "Cold Chain Monitor" without communicating the alias resolution to the model. The next improvement should make resolved entity names explicit in context and reduce irrelevant facts for direct questions.

The holdout shows substantial evidence recall improvement and a smaller improvement in model answer accuracy. It also confirms that the previous 40/40 evidence score does not generalize to every natural-language question.

Run the retrieval-only holdout without overwriting the recorded experiment:

```sh
python -m benchmark.evaluate_holdout --output /tmp/pgraph-holdout-recheck.json
```

Use `--answers` with a fresh output path and `CG_MODEL=qwen3.5:9b` to repeat the preselected model subset.

## Personal workflow release — 0.2.0

The release adds explicit alias resolutions, direct relation retrieval, supported task-owner paths, additional dependency wording and optional local embeddings. The original 40-question synthetic fixture retains 40/40 evidence hits at all three sizes, using an average of 14.8 estimated context tokens per request. These simple frozen questions are a regression test.

### Prior holdout regression

The previously unseen 176-fact holdout informed the improvements, so its newest run is a regression rather than a new independent holdout. We repeated only the current version with the same Qwen 3.5 model settings and fixed 12-question inference subset, keeping the earlier results intact.

| Metric | Before personal release | Personal release |
| --- | ---: | ---: |
| Complete evidence recall | 19/24 | 23/24 |
| Correct model answers (including unknown) | 4/12 | 11/12 |
| Correct answerable questions | 2/10 | 9/10 |
| Mean model input tokens | 535.4 | 182.4 |
| Mean model response time | 3.95 s | 1.87 s |

The current run used lexical retrieval without embeddings. See [holdout-personal-results.json](holdout-personal-results.json).

### Fresh daily-workflow evaluation

[Daily-workflow fixture](daily-workflow.json) contains 123 new fact statements and 15 questions, including changed deadlines and owners, aliases, task ownership, dependencies, a semantic query and two unanswerable questions. The fixture SHA-256 is `d9a700634dfe79c53f31715e7a93dfce06154f31b67b37dfab46cad5a089ca76`. It was frozen before evaluating the release. Retrieval was evaluated with optional nomic-embed-text enabled, followed by Qwen 3.5 answer inference at the same generation settings as the previous run.

| Metric | Result | Target |
| --- | ---: | ---: |
| Complete evidence on answerable questions | 11/13 (84.6%) | 90% |
| All correct model answers | 13/15 (86.7%) | 80% |
| Correct answerable questions | 11/13 (84.6%) | 80% |
| Correctly unanswerable responses | 2/2 | — |
| Mean model input tokens | 110.5 | — |
| Mean model response time | 1.95 s | — |

The recognized direct and directed relationship questions returned correct answers. The fuzzy invoicing question and an unsupported indirect status question produced empty context and unknown answers. The embedding index was initially cold, with incremental indexing enabled. A separate real-model smoke test verified that a bulk-indexed graph retrieves a relevant invoice fact for a billing-related semantic query.

The release meets the answer-accuracy target on this small synthetic set. The broader evidence-recall target remains unmet. These results do not establish real-world user adoption or generalization across all questions. All 15 model outputs were manually checked and recorded in [daily-workflow-results.json](daily-workflow-results.json).

The installed-wheel smoke test verified empty personal initialization, separate named workspaces, browser fact creation and revision history, alias editing, file import, correcting and approving a mocked extraction proposal, JSON export, explicit deletion, mobile layout, and cross-session MCP retrieval. Real Ollama embedding retrieval was separately verified on a disposable graph. A fresh Llama 3 note extraction produced the right status value but shortened the subject name and misclassified the literal as an entity. No incorrect fact was approved; the browser now supports editing proposals before approval. The backup/restore flow has automated coverage. Independent user testing and Docker runtime verification remain pending.
