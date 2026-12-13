# Trap Factory results

Each trap is planted in an in-memory copy of the data, against the first funded ad of every rollout request that books money. Block and fixed-option requests are not covered.

| trap | passed | cases |
| --- | --- | --- |
| Report published after the cutoff | 432 | 432 |
| Secondary metric still pending | 431 | 432 |
| Winner breaks the protected limit | 432 | 432 |
| Zero-size review cohort | 432 | 432 |
| Placement becomes ineligible | 432 | 432 |
| Ad capped at $0 | 432 | 432 |

Note on the pending-metric trap: case_642 keeps its funding by design. That request states the audit bounds itself, so a pending report is resolved to the stated worst case, which still meets the limit. The trap's expectation does not apply to it.
