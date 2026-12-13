# Token usage and cost

Final full run that produced the submitted output.csv (500 requests).

| provider | model | calls | input tokens | output tokens |
| --- | --- | --- | --- | --- |
| none | none | 0 | 0 | 0 |

Total tokens: 0. Average tokens per request: 0. Estimated total cost: $0. Cost per request: $0.

The agent is plain Python (standard library only). It calls no model at run time, so reruns are
deterministic. One model-made input is used: `agent/creative_index.json` describes the 60 images and 28 videos (six sampled
frames per video). Claude produced it once during development, inside the coding session. Its token count was
not metered, so it is not included in the zeros above, which cover the run itself only. Claude also wrote the code.
