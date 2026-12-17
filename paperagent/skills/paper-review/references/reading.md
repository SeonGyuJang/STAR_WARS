# Stage: reading the full paper (notes)

Goal: notes so complete that a reviewer can score the paper and a writer can explain it without opening the PDF.

Read in this order and fill the notes as you go:
1. **Abstract and introduction** - the problem, why it matters, what the authors claim to contribute (list the claims; you will check them later).
2. **Method** - write it as ordered steps someone could re-implement: inputs, outputs, the objective or loss, the key components and hyperparameters. Note what is new compared with the closest prior work the paper cites.
3. **Experimental setup** - every dataset (with size/split if given), every model or backbone, every baseline, every metric, the compute or training budget.
4. **Results** - for each main table and figure: the metric, the dataset, this paper's number, the strongest baseline's number, and the table/figure id. Copy values exactly, including ± if reported.
5. **Ablations and analysis** - what each removal or variation changed, with numbers.
6. **Limitations and appendix** - the authors' own limitations, plus details that only appear in the appendix (extra results, failure cases, hyperparameters).
7. **Check the claims** - for each claim from step 1, note whether a table or figure supports it, partly supports it, or does not.

Record plainly what is missing: no error bars or seeds, no code release, a missing standard baseline, evaluation only on the authors' own benchmark, possible test-set contamination, unequal compute between methods.

Do not evaluate or praise in the notes. Never guess a number that is not in the paper. Write the notes in English.
