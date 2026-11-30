Prepare exactly ten held-back regulatory question records in JSONL. Each line
must include `id`, `query`, `response`, `context`, `expected_paragraph_id`, and
`retrieved_paragraph_ids`. Use real generated answers and actual retrieved
paragraph text with IDs and URLs as context. Example format:

```json
{"id":"q01","query":"How long to investigate an account error?","response":"Actual generated answer","context":"Actual retrieved paragraph text, ID and URL","expected_paragraph_id":"1005.11(c)(1)","retrieved_paragraph_ids":["1005.11(c)(1)"]}
```

Install `python -m pip install -r requirements-eval.txt` and run
`python -m evaluation.evaluate_rules evaluation/rule_questions.jsonl`.
The runner writes `runtime/rule_eval_results.json`. The Azure judge makes two
model calls per question. Review the scores before including them in your
assignment results. Prepared `data/D1.csv` narratives are derived from labels,
so they do not constitute an independent held-back triage evaluation set.

To run a preliminary 70/30 triage check with the supplied `data/D1.csv`, run:

```bash
python -m evaluation.triage_70_30 prepare data/D1.csv --seed 42
python -m evaluation.triage_70_30 score evaluation/data/held_back_30.jsonl
```

The split creates 70 development and 30 held-back records, balancing the three
products at 34/33/33 and taking 10 held-back narratives per product. The scorer
calls only the Triage Agent, compares product and issue with CFPB labels, and
writes `runtime/triage_eval_results.json`. Keep `evaluation/data/held_back_30.jsonl`
unseen during prompt changes. The source archive may include issue labels outside
the current agent taxonomy; those count as mismatches and should be reported.
`D1.csv` descriptions are derived from CFPB product and issue fields. Its score
is a proxy classification check and cannot establish performance on independent
consumer narratives. For the assignment's real-narrative evaluation, rerun
`prepare` with an official CSV or ZIP containing `Consumer complaint narrative`.
The existing `complaints.csv.zip` in Downloads has no narrative column.
The score command works only after prepare creates the held-back JSONL file.
