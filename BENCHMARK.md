# Benchmark

The manifest at `fixtures/manifest.json` enumerates 20 original Python repositories with explicit expected behavior across parsing, boundary conditions, pagination, state handling, and retry logic. Each fixture has a visible failure and a separate two-case contract that independently checks the bug and preserves related behavior.

## Compare model runs

Start the API and an idle worker with a pinned `PATCHPILOT_MODEL`, `PATCHPILOT_MODEL_URL`, and the configured sandbox. Export the same model settings for the harness. Set the price variables to the provider's input and output rates per million tokens, and explicitly set a maximum USD spend for this batch.

~~~bash
python -m scripts.experiment --trials 3 --seed 2026 \
  --input-per-million "$INPUT_PRICE" --output-per-million "$OUTPUT_PRICE" \
  --cost-cap-usd "$COST_CAP_USD" \
  --output benchmark-results/model-comparison.json
~~~

Before submitting anything, the harness multiplies planned runs by their per-run token allowance and the higher of the two token prices. It rejects a missing cap or a plan above the cap. Token reservations include unresolved requests. If the provider reports usage above a run's token allowance, the harness records that run and stops submitting more. The estimate covers accounted token charges at the configured rates. Set an enforced provider-side spending limit if your provider offers one, since billing adjustments and requests from other processes are outside this estimate.

Each fixture receives all three modes in randomized order within each trial. Submissions run individually to isolate within-run parallelism. All modes share the model, repository tools, test suites, run and task limits, token allowance, two allowed repairs, and advisory judging rubric. The single agent sees source, symbols, tests, and executed baseline evidence in one author context. The specialist modes divide those inputs among planner, reproduction, code, test, and author roles. The sequential and parallel modes schedule the same investigator nodes differently.

Three trials produce 180 runs. The report includes the runs and paired contrasts for parallel versus sequential and parallel versus single. Intervals use 2,000 bootstrap resamples clustered by fixture, retaining all repetitions and modes for each sampled fixture. The evaluation is limited to small Python repositories and the chosen provider configuration.

| Metric | Measurement |
| --- | --- |
| Verified repair rate | Runs reaching pass divided by submitted runs. |
| Regression rates | Any candidate and final candidate, separately, divided by submitted runs. A regression is a new failing test identifier or a previously passing check that fails. |
| Wall time | Seconds from submission through the last observed event. |
| Model cost | Provider-reported tokens at the supplied rates. The report also includes unreconciled reservations. |
| False-success rate | Candidate approvals rejected by deterministic checks divided by advisory approvals. Hidden-suite failures are also measured separately. |
| Work repeated | Task attempts repeated across a checkpoint-resume event. Reuse of persisted task results incurs no new attempt. |
| Recovery success | Injected scenarios reaching their expected outcome divided by scenarios run. A budget stop is expected to finish inconclusive. |

The harness labels parallel latency or repair rate inconclusive when its paired interval includes zero. Compare the cost and regression estimates as well.

## Fault injection

Launch the API with `PATCHPILOT_DEMO=1`, `PATCHPILOT_FAULTS=1`, and no model configured. Use the same environment in the harness terminal.

~~~bash
python -m scripts.experiment --faults all --output benchmark-results/recovery.json
~~~

| Scenario | Expected observation |
| --- | --- |
| investigator_timeout | The reproduction branch exceeds an attempt deadline, then succeeds. |
| rate_limit | The planner reports a simulated HTTP 429, then succeeds. |
| invalid_output | The code investigator rejects invalid structured output, then succeeds. |
| hanging_test | The sandbox kills a sleeping subprocess, records the timeout, and retries. |
| after_checkpoint | The worker exits with 71 after the plan checkpoint. The new worker resumes that run. |
| after_artifact | The worker exits with 72 after storing a diff. Recovery preserves its artifact name and hash. |
| visible_only | The first candidate passes visible tests and fails the independent contract. The next candidate passes both. |
| conflict | The investigator hypotheses differ and the result preserves the disagreement. |
| budget | The run reports an explicit inconclusive outcome. |

## Recorded results

No real-provider smoke report, model comparison, or end-to-end recovery measurements are available. The earlier aggregation smoke check used synthetic inputs to exercise the report calculation. The cost-plan tests use synthetic inputs to cover acceptance and rejection before a model run. Neither supplies repair rates, timings, cost, or recovery evidence. See [verification and blockers](VERIFICATION.md) for the local commands and observed outcomes.

The version-specific LangGraph tests assert simultaneous branch entry, native retry classification, persisted successful writes while a sibling fails, thread-only resume, and explicit historical replay. The tagged implementation distinguishes resume and replay when loading pending writes. [LangGraph 0.6.7 execution loop](https://github.com/langchain-ai/langgraph/blob/0.6.7/libs/langgraph/langgraph/pregel/_loop.py)
