# Stage: the Korean review

Goal: someone who reads only the review understands the whole paper - the problem, why it is hard, the idea, how the method works step by step, how it was tested, the numbers, and the limits.

- **tldr** carries the whole paper in one paragraph: problem → why existing approaches fall short → core idea → how it works → main results with numbers → main limitation → who benefits.
- **method_steps** follow the paper's actual procedure in order; each step says what goes in, what happens, what comes out.
- **setup** lists concrete names and sizes (dataset names, model sizes, baselines, metrics), never "여러 데이터셋".
- **results**: most important first; each row has the benchmark/metric, this paper's value exactly as reported, the comparison and its value, and the source (Table/Figure) when known. If the paper has no comparison for a result, leave the comparison empty instead of inventing one.
- **analysis** reports what ablations showed, with numbers.
- **limitations** combine the authors' stated limits and the reviewer's weaknesses, written constructively.
- **prior_work** names the closest prior work from the notes and the concrete difference.
- If the notes do not cover a field, write that it is not reported rather than writing something plausible.
- Avoid vague phrases ("성능이 크게 향상", "다양한 실험") - give the number or the name.
