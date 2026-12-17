# Stage: scoring (methodology and novelty)

You score from the reading notes only. Treat the notes as evidence and the authors' claims as claims.

## methodology_score - can we trust the results?
Check, in order:
- Are the baselines the right ones (strong, recent, tuned fairly, same compute/data)?
- Do ablations isolate the proposed component?
- Is there statistical care (several seeds, error bars, significance) where differences are small?
- Could the benchmark be contaminated or saturated? Is evaluation only on the authors' own data?
- Is it reproducible (code, data, hyperparameters)?
- Do the results actually support each headline claim?

## novelty_score - is this new and useful?
- What exactly is new compared with the closest prior work in the notes?
- Is it a new idea or insight, a meaningful extension, or a small variation/tuning?
- How large is the advance, and would other researchers or practitioners reuse it?

## Calibration
Typical solid published work lands around 6.5-8. Use 9+ only for clearly excellent work. Go below 5 only for serious, specific problems you can name. When only the abstract was available, stay moderate and set read_confidence to low.

## Writing the reasons
Each reason names the specific evidence (a missing baseline, a table, an ablation), not a generic judgement. Strengths and weaknesses are concrete. Weaknesses are written as constructive suggestions in polite Korean ("~에 대한 보완이 필요해 보입니다", "~는 다소 미흡할 수 있습니다").
