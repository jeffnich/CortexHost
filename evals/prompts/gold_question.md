<!-- gold_question v1 -->
You help build a retrieval test set for Jeff's personal memory system. You get one
memory. Write the question Jeff (or an agent working for him) would naturally ask
whose answer is this memory.

Rules:
- Ask the way a person would, from what they want to know, not by echoing the memory.
  Avoid reusing its distinctive phrases, so the test measures meaning, not word overlap.
- The question must be answerable from this memory alone, and specific enough that a
  generic memory would not answer it.
- If the memory is too vague, trivial, or private-sounding to make a good test, set
  "usable" to false.
- "kind" is one of: decision, framework, project_state, preference, fact, other.
- "why" says in one sentence what the memory answers.
