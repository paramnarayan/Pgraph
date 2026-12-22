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

The low precision and recall demonstrate the value of explicit proposal review. In particular, model output can contain facts that are absent from the notes or created by embedded instructions; validation checks shape and approval controls the persistent write.

## Retrieval comparison

Pending the three-method benchmark.
