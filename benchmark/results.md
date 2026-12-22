# Benchmark results

## Note extraction

Evaluation pending a real Ollama run. The ten notes and their expected facts are fixed in `tests/data/notes.json` before the model run. Billing and Auth are alias mentions whose expected labels preserve their spelling in the source. The evaluator compares normalized triples and counts duplicate extractions as additional proposals.

Run with the installed local model:

```sh
CG_MODEL=qwen3.5:9b .venv/bin/python extract.py --evaluate
```

The report will include the model, number of expected facts, proposals, true positives, precision, recall, elapsed extraction time, and individual incorrect or missed triples.
