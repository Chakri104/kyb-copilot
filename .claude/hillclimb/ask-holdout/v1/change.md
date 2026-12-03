Retrieval v1: latest filing first, faster reranker, more candidates and sources

- Keyword and vector ORDER BY now break ties by chunk id: the same question always gets the same sources (baseline showed run-to-run differences).
- Recency: unless the question names a period or asks for a comparison, search only the latest filing (it still carries prior-year comparatives). Older reports repeat the same sections and were crowding out the latest year.
- Reranker bge-reranker-base -> jina-reranker-v1-turbo-en, 30 -> 60 candidates, 6 -> 8 sources for the LLM.
- Chosen from a free retrieval-only sweep on the dev set: answer-in-sources 69.0% -> 72.5% (financials 36% -> 64%), reranking 16.5s -> 4.9s per question. Prompt, model, cases and grader unchanged.
