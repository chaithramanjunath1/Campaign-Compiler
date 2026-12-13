# Decision rules and their support

| rule | support |
| --- | --- |
| Only reports with `reported_on <= as_of`; the latest version wins | problem statement; case_01, case_13 |
| Only eligible scopes with a spend cap above zero receive money | case_02, case_15 |
| Ad limit: newest row that is both published and effective by `as_of` | case_01, case_26 |
| Pending or missing outcome or secondary value: not funded | case_01, case_19, case_22 |
| Funded ad must pass the limit; a value exactly on the limit passes | case_11, case_25 |
| Rank by cost per outcome, outcome count, or net value per historical dollar | case_03, case_12 |
| Fill greedily to the smaller of budget, placement room and ad limit | case_16, case_26 |

Not covered by any sample (assumptions taken from the request wording):
- Fixed blocks: at most one, at the signed price, outcomes projected from history and rounded down.
- Contribution per order for a block is read from its signed limit record.
- A shared cap limits two ads together; the newest version published by `as_of` applies.
- "At least N confirmed outcomes" is applied to every option.
- Fixed booking options: any combination that fits, except that the bundle cannot be stacked.
