# Literature knowledge graph over two papers

Build one evidence-bound knowledge graph from the two supplied papers and answer
questions from it.

Requirements

1. Extract scientific objects (method, dataset, task, metric, result, researcher,
   condition) that really appear in the text. Keep the original wording.
2. Extract only relations the text supports, with a relation type, a direction and
   the conditions that apply. Co-occurrence is not a relation.
3. Bind every node and every edge to its paper (`source_id`), the JATS paragraph id
   (`paragraph_id`) and a short verbatim quote. Paragraph ids are paragraph ids,
   not PDF page numbers.
4. Align the same object across the two papers when the evidence allows it, and
   record when it does not. Do not merge two papers' numbers into one conclusion.
5. Answer at least three real questions, showing the result subgraph, the evidence,
   and the relations you cannot decide.
6. State honestly what the material does not report.
