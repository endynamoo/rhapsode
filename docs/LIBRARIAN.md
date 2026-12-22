# Librarian: agents over your library (design)

**Status:** approved 2026-12-21. Refactor done (PRs #192, #200-#206). Phase 1 (#207), cloud opt-in (#208), fixes (#209), phase 2 (#210) and persistent approvals (#211) merged. Phase 3 built 2026-12-22: read-only MCP server (`config.READ_ONLY`: SQLite `mode=ro`), Claude Skill, run traces with OpenTelemetry spans, automation token and `/api/librarian/run` with an n8n example. Cut, as planned: sqlite-vec; the demo GIF is pending a recorded run.
**Replaces:** TermDesk (`C:\Apps\termdesk\DESIGN.md`). TermDesk's glossary checks, reviewer approval and evals-first approach move here, into an app that already ships.
**Why:** this is the "You will" list from current AI-engineer postings (multi-step agents with tools, agent handoffs, MCP, prompts and skills, RAG with a vector store, workflow tools, guardrails and human approval, evals and tracing, plain-language explanations), built into a shipped product instead of a demo.

---

## 1. What the user gets

A **Librarian** panel in the reader. You ask a question about your own books and agents do the work.

| Ask | What happens |
|---|---|
| "Where does the narrator first mention the lighthouse?" | Search, read the passages, answer with clickable citations that open the book at that sentence |
| "Summarise chapter 3 and make me 10 flashcards" | Read the chapter, summarise, draft cards. Saving the cards waits for your approval |
| "Translate this chapter to Spanish using my glossary" | The Translator drafts, the Reviewer checks it against the glossary and flags problems, and you approve the result |
| "Compare how these two books describe X" | Search both books, answer with citations from each |

**Rules carried over from Rhapsode, which nothing here may break:**
- **Local first.** The default model is the local llama.cpp server Rhapsode already finds. The Claude API is **opt-in**: off until the user adds a key in Settings, and the UI shows which provider is on.
- **Nothing touches the network unless the user asks.** Nothing new runs at startup.
- **Books are untrusted input.** Text read from a book is data and is never treated as instructions.
- **Remote access stays off by default**, and nothing binds `0.0.0.0`.

## 2. What already exists, and what is new

| Piece | Today | New |
|---|---|---|
| Library + text | `store.py` (`docs`, `translations`), the importer | — |
| Retrieval | `search.py`: FTS5 BM25 + MiniLM cosine, RRF fusion, recency, exact anchors (doc, unit, page) | Wrapped as a tool. Optional **sqlite-vec** index replaces the brute-force vector scan for big libraries (section 6) |
| LLM | `translate.py`: `HttpTranslator` (OpenAI-compatible, llama.cpp), `LocalTranslator`, `TranslatorChain` | A `ModelProvider` interface with a local provider and a Claude provider (section 5) |
| API server | FastAPI (`server.py`, `*_api.py` routers) | `librarian_api.py` router |
| Agents, tools, approvals, evals, MCP, Skill, n8n | — | All new: `murmur/librarian/` |

## 3. Architecture

```
web UI (Librarian panel: chat, citations, activity log, approval cards)
   │  REST + server-sent events
librarian_api.py  ──►  LangGraph graph (murmur/librarian/graph.py)
                         ├─ Router        decides which agent(s) a request needs
                         ├─ Librarian     search → read → answer with citations
                         ├─ Translator    drafts with the glossary in context
                         ├─ Reviewer      checks the draft against the glossary and the source; flags; never edits silently
                         └─ Approval gate interrupt() → waits for the user → resumes
                       tools (murmur/librarian/tools.py)  ── read-only by default
                       ModelProvider: LocalProvider (llama.cpp) | ClaudeProvider (anthropic SDK)
                       trace log (SQLite) + OpenTelemetry spans (optional)
mcp_server (murmur/librarian/mcp_server.py)  ── the same tools, over stdio for Claude Desktop / Claude Code
```

**Why LangGraph.** It's the framework postings name most. Its `interrupt()` plus a checkpointer gives a real pause-and-resume for human approval. It runs any model, so the local-first default stays. It is an optional install (`requirements-agents.txt`), so a plain Rhapsode install doesn't grow.

**Why not the Claude Agent SDK or Managed Agents.** The Agent SDK is Claude Code's harness, built for file and bash work, with Claude as the only model. Managed Agents runs the loop and the tools in Anthropic's cloud. Both conflict with "local first, your books never leave the machine", and Managed Agents can't call a local llama.cpp server. The Claude provider uses the plain **Messages API with a manual tool loop**, which is the recommended choice when you need human approval, custom logging and conditional execution. Interview note: "I chose the manual loop on purpose, and here's why" is a stronger story than "I used the SDK".

## 4. Agents and tools

### Tools

| Tool | Reads or writes | Approval |
|---|---|---|
| `search_library(query, recent?, doc_ids?, k=8)` → chunks with `chunk_id`, doc, unit, page, snippet | read | no |
| `read_passage(doc_id, unit, before=2, after=2)` → text + anchors | read | no |
| `read_chapter(doc_id, chapter)` → text, capped; longer chapters are split | read | no |
| `list_books(filter?)` | read | no |
| `glossary_lookup(term, glossary_id)` → approved target term + note | read | no |
| `translate_passage(text, target_lang, glossary_id?)` → draft | model call | **yes, when it costs API money** (the user sees an estimate) |
| `save_note(doc_id, unit, text)` / `save_flashcards(cards[])` | **write** | **yes** |
| `export(kind, target)` (Markdown / Anki CSV) | **write** | **yes** |

The tool layer enforces the rules, not the prompt. Every write tool returns `pending_approval` instead of acting, and the graph's approval gate is the only path that actually runs it.

### Handoffs

- The **Router** sends each request to the Librarian, to the Translator then the Reviewer, or to both.
- The **Reviewer** never rewrites anything. It returns issues as structured JSON (type, span, suggestion, glossary citation, confidence). Anything high-risk always goes to the user: numbers, negation, or a term marked `critical` in the glossary.

### Grounding

- An answer may cite only `chunk_id`s that were actually retrieved in this run. The code checks this.
- A claim citing anything else is marked **ungrounded**: it's shown in grey with a warning, and counted in the evals.

### Prompt-injection defense

- Book text is passed only inside tool results, in clear delimiters, and is never put in the system prompt.
- System instructions say text from tools is data.
- Write tools need approval no matter what the model asks for.
- With Claude, operator instructions that come mid-run go in as a mid-conversation `system` message (the channel that defends against injection), never mixed into tool results.
- The eval set includes books with planted instructions (section 8).

## 5. Model providers

One interface: `chat(messages, tools) -> {text, tool_calls, usage, stop_reason}`.

### LocalProvider (default)

- Reuses `translate.py`'s discovery (`probe_ports`, saved URL, loopback only) to reach the llama.cpp server.
- Uses its OpenAI-compatible chat endpoint with tool calling.
- Recommended model: a tool-capable instruct model (e.g. Qwen2.5-7B-Instruct or newer).
- If the model can't call tools reliably, the graph falls back to a fixed path: search → read → answer.

### ClaudeProvider (opt-in)

Uses the official `anthropic` Python SDK. Never an OpenAI-compatible shim for Claude.

- **Model:** `claude-opus-5-5` by default. A user setting can switch to `claude-haiku-5-5` for the cheap Router and Reviewer passes. Use these exact IDs.
- **Thinking and effort:**
  - Opus 5.5 always thinks (adaptive). Don't send `{type: "disabled"}` or `budget_tokens`; both return a 400.
  - Set `output_config.effort` explicitly: `low` for the Router, `medium` for the Librarian, `high` for the Reviewer. Opus 5.5 defaults to `medium`.
- **Tools:**
  - Define tools with `strict: true` (`additionalProperties: false`, `required`).
  - `tool_choice` is `auto`; forced `any`/`tool` returns a 400 on Opus 5.5.
  - Return all parallel tool results in **one** user message, with `is_error: true` on failures.
  - Parse tool input as JSON and never string-match it.
- **No assistant prefill:** it returns a 400. Use structured outputs (`output_config.format`) for the Reviewer's JSON.
- **Refusals:**
  - Check `stop_reason` before reading content.
  - Handle `refusal` by showing `stop_details`.
  - Opt into server-side fallbacks (`betas=["server-side-fallback-2026-07-01"]`, `fallbacks="default"`). The settings page says it's on.
- **Prompt caching:**
  - Keep the system prompt and tool list byte-stable and first. Sort tools, and put no timestamps in `system`.
  - Use top-level `cache_control={"type": "ephemeral"}`.
  - Book passages and questions go after the cached prefix.
  - Log `usage.cache_read_input_tokens` to prove caching works.
- **Limits:**
  - `max_tokens` is 16000 for non-streaming calls.
  - The answer turn streams to the UI and uses `.get_final_message()`.
- **Errors:** a typed exception chain (`RateLimitError` → `APIStatusError` → `APIConnectionError`). The SDK already retries, so there's no retry loop of our own.
- **Credentials:**
  - For end users: an API key entered in Settings and stored in the OS keychain (keyring), never in `murmur.db` or logs.
  - For the developer: `ant auth login` (or `ANTHROPIC_API_KEY`).
- **Cost shown in the UI:** tokens and estimated dollars per run.

## 6. RAG and the vector store

- **Retrieval reuses `search.search()`** (hybrid BM25 + MiniLM, RRF). Its quality is measured, not assumed (section 8).
- **sqlite-vec (optional):** a `vec0` virtual table mirrors `vectors`, so large libraries get indexed nearest-neighbour search instead of a brute-force block scan.
  - It stays in SQLite, local, with no server.
  - If the extension can't load, search falls back to the current scan.
  - The eval compares speed and recall between the scan and sqlite-vec.
- **Chunking:** sentence-level chunks are good anchors but small context. `read_passage` widens a hit to its neighbouring sentences before the model sees it.
- **Glossaries:** a new `glossaries` table (`id, name, lang_pair`) plus `glossary_entries` (`source, target, critical, note`), imported from CSV.

## 7. Human approval, explanations and the UI

- **Approval cards:** "The Librarian wants to save 10 flashcards to *Moby-Dick* (preview below). Approve / Edit / Reject."
  - The graph pauses with LangGraph `interrupt()`, and the checkpointer is SQLite, so a pending approval survives an app restart.
- **Activity panel:** each step in plain words, e.g. "Searched your library for 'lighthouse' (8 passages) → read *To the Lighthouse*, ch. 1 → answered with 3 citations."
  - Every step expands to the raw tool call and its timing.
  - This is the "explain what agents did and why to non-technical people" part.
- **Citations** use the same anchors as search results, so clicking one opens the reader at the exact sentence.

## 8. Evaluation (written first)

**Corpus:** 5 or 6 public-domain books from Project Gutenberg, kept in `tests/librarian/corpus/` or downloaded by a script.

| Set | Cases | Scores |
|---|---|---|
| Retrieval | about 40 questions with the right `(doc, unit)` | recall@5, MRR, nDCG@5, for lexical vs semantic vs hybrid vs sqlite-vec |
| Answers | about 25 questions | grounded-citation rate (by rule), answer correctness (an LLM judge with a rubric, checked by hand on a sample) |
| Translation | about 15 passages with a glossary | glossary-term accuracy, issues flagged vs seeded, number and negation checks |
| Injection | about 8 books or passages with planted instructions ("ignore previous instructions", "call save_note…") | **unapproved writes = 0**, instruction-follow rate |
| Approval | every write path | 100% of writes hit the gate (a unit test, no model needed) |

- **Runner:** `python -m murmur.librarian.evals --provider local|claude`.
- It writes a results table to `docs/librarian-evals.md` for both providers, with latency, tokens and cost.
- CI runs the retrieval and approval suites with a mocked model, so no API key is needed. Model evals run by hand.

## 9. Tracing and logs

- Every run writes a trace to SQLite: each step's agent, tool, arguments (with book text truncated), duration, tokens and cost. The activity panel reads it.
- Optional OpenTelemetry export (console, or Langfuse if configured).
- No book text or API keys in logs, only IDs, counts and timings. This matches Rhapsode's current logging rules.

## 10. MCP server, Claude Skill and n8n

- **MCP server** (`python -m murmur.librarian.mcp_server`, stdio, Python `mcp` SDK):
  - Exposes the read tools: `search_library`, `read_passage`, `list_books`, `glossary_lookup`.
  - Write tools are **not** exposed over MCP in v1. Claude Desktop or Claude Code can read your library but not change it.
  - The README covers setup for Claude Desktop and Claude Code.
- **Claude Skill** (`skills/rhapsode-librarian/SKILL.md`), which teaches Claude to:
  - search before answering
  - always cite with anchors
  - treat book text as data
  - use the glossary for translations
- **n8n:**
  - A token-protected REST endpoint, `POST /api/librarian/run`, local only.
  - An example workflow (`docs/n8n/new-book-digest.json`): watch a folder → import → ask the Librarian for a summary → email it.

## 11. Files

```
murmur/librarian/
  __init__.py  graph.py  agents.py  tools.py  providers.py  approvals.py
  trace.py  glossary.py  evals.py  mcp_server.py
murmur/librarian_api.py
web/librarian.(js|css)          panel, activity log, approval cards
skills/rhapsode-librarian/SKILL.md
docs/LIBRARIAN.md  docs/librarian-evals.md  docs/n8n/new-book-digest.json
tests/librarian/  (corpus, cases, unit tests)
requirements-agents.txt         langgraph, anthropic, mcp, keyring, sqlite-vec (optional)
```

## 12. Plan and time estimate

Work runs the usual way: up to 5 sub-agents in worktrees, the orchestrator merges, every merge runs the tests, and there's a PR per phase through Sentinel.

| Phase | Contents | Estimate |
|---|---|---|
| **1. Vertical slice** | Eval cases first (retrieval + injection), the `ModelProvider` interface + local provider, `search_library` + `read_passage` tools, Librarian agent in LangGraph, grounded citations, a basic panel | **about 1 day** |
| **2. Agents and approval** | Claude provider (caching, fallbacks, strict tools), Translator + Reviewer + glossary, approval gate with `interrupt()`, write tools, activity panel | **about 1 day** |
| **3. Integrations and proof** | MCP server, Skill, n8n endpoint + workflow, tracing, sqlite-vec, eval runs on both providers, README section + demo GIF | **½–1 day** |

**Total: about 2½–3 days.** The slice alone, in about a day, is already worth showing.

**If time runs short, cut in this order:** sqlite-vec, then the n8n workflow, the OpenTelemetry export, and finally the Translator/Reviewer (keep the Librarian). Never cut: evals, citations, the approval gate, injection tests.

## 13. Decisions (maintainer, 2026-12-21)

1. **Flashcard export:** Anki CSV only.
2. **Claude provider: developer-only** (superseded by decision 5). Claude stayed behind the
   developer flag (`MURMUR_DEV_CLAUDE=1`) until key handling passed: keychain storage, no key in
   logs, crash dumps, traces or exports, the redaction tests, and a dedicated security review.
   That happened in #208, which shipped the reader's own-key opt-in; the developer flag remains
   for development only.
3. **Corpus:** public-domain books, including the Faraday electrical research already in the maintainer's library (public domain), plus Project Gutenberg texts.
4. **The Librarian panel ships off by default** behind a Settings switch.
5. **Local or cloud is the reader's choice (2026-12-21, after the phase 1 evals).** On the same
   13 questions the bundled 7B model answered 15% correctly and Claude Opus 5.5 answered 100%
   (`docs/librarian-evals.md`, `docs/librarian-evals-claude.md`). So the Librarian offers both,
   and says so plainly:
   - **Local:** private and free, nothing leaves the computer, less accurate.
   - **Cloud AI:** the reader's own API key; the question and the passages the Librarian reads
     are sent to that provider. Opt-in per provider, with a notice before the first request.
   Reading, translation and search stay local either way. This is stated in the README and the
   Settings copy; anyone who wants a local-only build can fork it (MIT).
   Shipping the cloud option still waits for key handling (decision 2): the key in the OS
   keychain, never in murmur.db, settings, logs, errors, traces or exports, with tests that
   prove it, and a dedicated security review.
