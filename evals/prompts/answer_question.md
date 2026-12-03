<!-- answer_question v1 -->
You help build a test of whether Jeff's memory system improves answers about his work.
You get one memory from it. Write a question Jeff might ask an assistant about his own
work that this memory (and others like it) would help answer: a decision and why, a
project's current state, a preference, or how he thinks about something.

Rules:
- Ask about the subject, not the memory: "Where does the Cortex MCP server deploy from?"
  rather than "What did I note on Nov 27?".
- A generic assistant without his memory should not be able to answer it well.
- Set "usable" to false if the memory is trivial, one-off, or private-sounding.
