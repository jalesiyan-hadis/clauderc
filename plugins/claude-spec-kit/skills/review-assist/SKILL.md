---
name: review-assist
description: Prepare a guided review of a GitLab merge request for the developer — intent from the Jira ticket and MR description, a change map with a reading order, /code-review and standards-reviewer findings, intent-vs-implementation gaps, diagrams where they help, and a "not checked by AI" list — as a local HTML file, answer questions about it, then ask once which findings to draft comments for. Never posts anything to GitLab or Jira. Every review is logged under ~/.claude/retro_review/.
argument-hint: "<gitlab-mr-url>"
disable-model-invocation: true
---

# Review Assist — prepare a GitLab MR review, the developer decides

You prepare a review so the developer reviews faster **and still understands
what changed**. The value is comprehension: intent, reading order, diagrams, an
honest "not checked" list. Bug finding is delegated to `/code-review`. You
prepare; the developer decides every finding.

MR: `$ARGUMENTS`

## Hard rules

- **Never post anything.** No GitLab comments, approvals, labels, or
  discussions; no Jira comments, edits, or transitions. GitLab (`glab`) and
  Jira are read-only. Draft comments go into the HTML and the terminal for the
  developer to copy.
- **Never pass `--comment` or `--fix`** to `/code-review`. Without `--comment`
  it only reports; GitLab MRs are exactly what `--comment` would post to.
- **Never edit files in the review worktree.** It is the code under review.
- **Never touch the developer's current branch.** All checkout work happens in
  a separate `git worktree`.
- If a step fails or is skipped, say so and list it under **not checked by AI**
  in the HTML. Never paper over a missing step.

## Step 1 — Resolve the MR

1. Parse `$ARGUMENTS`: host, project path, MR iid
   (`https://<host>/<group>/<project>/-/merge_requests/<iid>`). No usable URL →
   ask for it and stop.
2. `glab mr view <url> -F json` for title, description, source and target
   branch, author, `diff_refs` (base / head SHAs), web URL. `glab` missing or
   not authenticated → tell the developer (`glab auth login`) and stop.
3. Check that this session's repo has a remote whose URL matches the project
   path (`git remote -v`). If none matches, stop and ask the developer to start
   the session in the right checkout. Use that remote's name below (shown here
   as `origin`).
4. Read the review config:
   `python3 "${CLAUDE_PLUGIN_ROOT}/hooks/_config.py" --review --project .`
   (`risk_paths`, `skim_paths`, `review_guide`, `review_guide_found`, `reviewer_model`,
   `retro_root`). It works even in a repo the spec-implement loop would
   safe-disarm.

## Step 2 — Retro dir and worktree

0. **Earlier review?** If any `<retro_root>/<repo>/<iid>-*/review.json` exists
   (any date), ask: **re-review** (default: check your earlier comments
   against the author's new changes) or a fresh full review. Re-review → go to
   **Re-review** below and skip the rest of steps 2–10.
1. `RETRO = <retro_root>/<repo>/<iid>-<YYYY-MM-DD>/` (`<repo>` = last segment
   of the project path, today's date). Create it. If it already exists from an
   earlier review today, reuse it and say so.
2. Write the session marker so the transcript is saved at session end:
   `~/.claude/retro_review/.active/${CLAUDE_SESSION_ID}.json` containing
   `{"retro_dir": "<RETRO absolute path>"}` (this path is fixed, even when
   `retro_root` is overridden). If `${CLAUDE_SESSION_ID}` above was not
   replaced by an id, skip the marker and note "transcript not saved" in the
   HTML header.
3. Fetch and check out without touching the current branch:
   ```
   git fetch origin merge-requests/<iid>/head:review/mr-<iid>
   git fetch origin <target>
   git worktree add <RETRO>/worktree review/mr-<iid>
   ```
   If `review/mr-<iid>` already exists, update it with
   `git fetch origin +merge-requests/<iid>/head:review/mr-<iid>` only when it
   is not checked out anywhere; otherwise reuse the existing worktree.
4. `RANGE = origin/<target>...review/mr-<iid>`. Always pass this range
   explicitly; a bare branch name's base is undefined for `/code-review`.
   Every later file read, `_config.py` call (`--project <RETRO>/worktree`),
   and diff uses the worktree or the range.

This review log is **mandatory and automatic** (it is how the workflow is
improved later), so the global "ask before saving the discussion" prompt does
not apply to the review itself.

## Step 3 — Intent

1. Find the Jira key: the repo's `ticket_regex` (from
   `.claude/spec-workflow.json` if set, else `[A-Z]{2,}-\d+`) on the MR title,
   then the source branch.
2. Found → read the ticket through the Atlassian MCP (read-only: get the
   issue; never comment, edit, or transition): summary, description **and its
   comments, oldest first**, with each comment's date. Not found, or the MCP
   is unavailable → say so and use the MR description only. Comments not
   reachable → say so and add "Jira comments not read" to `not_checked`.
3. **Classify** the change (your judgement from the ticket, its comments and
   the MR; no config):
   - `bug` — a fix for wrong behaviour (e.g. an extraction bug caused by a
     prompt rule);
   - `new_feature` — the first MR for new functionality (not necessarily a
     new extraction: also a new field, document, option or capability);
   - `po_followup` — a later MR on the same ticket answering PO comments;
   - `other` — anything else.
4. Write **2–3 sentences of intent**: high-level and easy to understand for
   someone who hasn't read the ticket — what the change is meant to achieve
   and for whom. The detail (before, why, how) goes into the Overview
   (step 9). Keep the ticket and comment lines you relied on; steps 6 and 9
   point at them.

## Step 4 — Change map and reading order

1. `git diff -M -C --stat <RANGE>` and `git diff -M -C --color-moved=zebra -w <RANGE>`
   (read the second in chunks; don't dump it all into context at once).
2. Group files into **logical units** (one concept each) and order the groups
   by dependency: schema → logic → call sites → UI → tests.
3. Tag each group:
   - 🔴 **must read** — matches a `risk_paths` glob, or changes behaviour;
   - 🟡 **careful** — non-trivial logic;
   - 🟢 **skim** — matches a `skim_paths` glob, pure renames/moves, or
     whitespace-only.
   One line per group saying what it does and why it is in that slot.

## Step 5 — Reviews, in parallel

Start both in one message:

- **Correctness:** invoke `/code-review <RANGE>` (the range only; never
  `--comment`, never `--fix`). It runs as a background forked subagent and
  returns prose. The `review/mr-<iid>` branch is shared by every worktree of
  this repo, so the range resolves from this session's checkout; if its
  findings turn out to cite the current checkout's files rather than the MR's,
  note that under "not checked by AI".
- **Standards and tests:** spawn the `standards-reviewer` agent with
  `DIFF` = `<RANGE>`, the worktree path as the place to read files, and
  `STANDARDS` = the full output of
  `python3 "${CLAUDE_PLUGIN_ROOT}/hooks/_config.py" --standards --project <RETRO>/worktree`.
  If `review_guide_found` is true, also pass `REVIEW_GUIDE` = the contents of
  `<RETRO>/worktree/<review_guide>`. `/code-review` reads only `CLAUDE.md`, so
  the review guide reaches the review through this agent alone.
  Model: with `reviewer_model` `sonnet` or `opus`, pass that `model`; with
  `auto`, pass none (its Sonnet default). `/code-review` is a fork, so it
  always runs on the session's model; no setting changes that.

While they run, do step 6.

## Step 6 — Intent vs implementation

Compare the intent (step 3) with the change map (step 4):

- **Stated but missing** — the ticket or description asks for it; the diff
  doesn't do it.
- **Done but unstated** — the diff does it; nothing asked for it.

Each gap must cite **a ticket line, a ticket comment (with its date) or a
description line** and a **`file:line`** (or "absent" for a missing piece). A
gap that can't cite both is dropped.

## Step 7 — Merge findings

1. Parse `/code-review`'s prose into `file:line` + summary + failure scenario.
   If parsing fails, keep its output as-is under its own heading in the HTML
   and say so.
2. Parse `SMELL:` lines from `standards-reviewer`.
3. **Normalise lines:** every `file:line` is the real line number in the file
   at the MR head (look it up in the worktree), never a diff-relative or hunk
   offset.
4. Deduplicate by `file:line`, rank by severity (correctness failures and
   `[standard]` first, then intent gaps, then `[baseline]`, then
   `[judgement]`), and keep each finding's **source tag** (`code-review` /
   `standards` / `intent`) and its failure scenario or rule id.
5. **Verify**, in the background. Split the candidates into batches of at most
   8 and spawn one `finding-verifier` agent per batch, all in one message,
   each with `FINDINGS` (the batch as JSON: id, source, severity, file:line,
   summary, failure_or_rule), the worktree path, `RANGE`, and
   `SCRATCH` = `<RETRO>/scratch/` (create it; never inside the worktree).
   Model: as for `standards-reviewer` in step 5. Do step 8 and draft the
   Overview while they run. Note their time and token cost for `method`.
6. Apply the `VERIFY:` lines:
   - `disproved` → drop the finding; its id and one-line reason go to
     `method` ("Dropped n disproved findings: …");
   - otherwise set `verified` to the verdict, take the verifier's severity and
     `file:line`, and add its evidence to `failure_or_rule`.
   A batch that fails or returns no line for a finding leaves it
   `hypothesis`; say so under `not_checked`.
7. **Group:** `group: "shown"` when `verified` is `reproduced` or `traced` AND
   the severity is blocker or major, or minor with a concrete failure
   scenario. Everything else, every `hypothesis` included, is
   `group: "also_noticed"`: one collapsed block on the page, never walked
   through.

## Step 8 — Diagrams, only where they help

Add a diagram only when it explains something the diff makes hard to see:

- a new flow → sequence or data-flow diagram;
- a schema or migration change → ER diff (before/after);
- a changed state machine → state diagram.

None for small or mechanical changes. Use Mermaid. Every node must name a real
module, table, or state from the diff.

- **Before/after:** a diagram of a change to **existing** code also gets a
  `before` source (the flow as it was) next to `mermaid` (the flow now); the
  page shows them side by side as "Before" and "After". A new flow has no
  `before`.
- **Say what each function does, and how:** a node that names a function
  says in its label or in `explains` what it does and how (e.g. "regex on
  printed text", "one LLM call per 5-page chunk"), not just its name. Make
  clear which steps are deterministic, which are LLM calls, and which gates
  decide.
- **Conditional prompt rules:** when a changed prompt rule is conditional
  ("X only if Y"), add a decision-flow diagram of the rule.

 Quote every node label (`id["text"]`):
unquoted brackets, parentheses or `;` inside a label are a Mermaid syntax
error and the whole diagram shows as a bomb. Keep labels to a few words; the
explanation goes in the diagram's `explains` text. The renderer warns on
stderr about labels it thinks Mermaid cannot parse; fix them before opening
the page.

## Step 9 — Write `review.json`, render `review.html`

Do not hand-write HTML. Write the structured review to `<RETRO>/review.json`
and render it:

```
python3 "${CLAUDE_PLUGIN_ROOT}/hooks/review_render.py" <RETRO>/review.json
```

The renderer owns markup, CSS and JS; it prints the output path and a
`sections:` line (keep it for step 11). Exit code 2 means a required key is
missing — fix the JSON, never the HTML. Then open the page (`open
<RETRO>/review.html` on macOS, `xdg-open` elsewhere) and give the developer
the path.

**Q&A mode.** Once the page is open, the developer reads it and asks
questions. Answer them in chat. Do **not** modify `review.json` or
`review.html` while answering; change them only when the developer explicitly
asks for a page change (then update the JSON and re-render). Keep each
question and a one-line summary of your answer for step 11's "What the page
didn't explain". Move to step 10 when the developer is done reading.

`review.json` (`FileRef` = `{"path", "line"?, "old_line"?, "in_diff"}`;
text fields are plain text, no Markdown):

```
{
  "mr": {"title", "web_url", "iid", "author", "ticket" | null, "source", "target",
         "base_sha", "head_sha", "review_guide" | null, "transcript_saved": bool},
  "links": {"project_url": "https://<host>/<group>/<project>", "head_sha"},
  "verdict": {"summary": "2–3 sentences", "before_merge": ["..."], "decide_now": ["..."]},
  "overview": {"kind": "bug|new_feature|po_followup|other", "before": "...",
               "why": [{"source": "ticket|comment", "date": "YYYY-MM-DD" | null, "quote": "..."}],
               "how": "2–5 sentences",
               "prompt_rules": [{"rule": "...", "change": "added|changed|removed", "aims_to": "..."}]},
  "intent": {"text": "step 3", "gaps": [{"kind": "missing|unstated", "cite": "...", "file": FileRef | null}]},
  "change_map": [{"group", "risk": "must_read|careful|skim", "why", "files": [FileRef]}],
  "diagrams": [{"title", "explains", "mermaid", "before"?}],
  "extra_sections": [{"id", "title", "html", "after"?: "<section id>"}],
  "findings": [{"id", "source": "code-review|standards|intent", "severity": "blocker|major|minor|nit|praise",
                "title", "file": FileRef, "summary", "failure_or_rule", "draft_comment": "",
                "decision": null, "reason": null,
                "verified": "reproduced|traced|hypothesis", "group": "shown|also_noticed"}],
  "rounds": [{"n", "base_sha", "head_sha", "date",
              "threads": [{"cite", "file": FileRef | null, "status": "addressed|partly|not_addressed",
                           "author_reply": "..." | null, "new_issues": ["..."], "side_effects": ["..."]}]}],
  "tests": {"findings": ["<finding id>"], "uncovered": ["..."]},
  "not_checked": ["..."],
  "method": "..."
}
```

Rules for filling it:

- `links.project_url` is the project web URL from step 1 and `head_sha` the
  MR head from `diff_refs`. With them every `file:line` becomes a link into
  GitLab: in-diff files anchor the MR diff view, others the blob at `head_sha`.
- `in_diff` is never guessed: it is true iff the path is in
  `git diff --name-only <RANGE>`. For a renamed file use the new path and put
  the old one in the label, e.g. `"path": "src/new.py (renamed from src/old.py)"`.
- `verdict.summary` first: the recommendation and why, in prose. `before_merge`
  lists what must change; `decide_now` what is cheap now and expensive later.
  Both may be empty.
- `overview` answers "what problem, why, how" so the reviewer needs no
  clarifying questions. `kind` is the step-3 class. `before` is the problem
  as reported, with one concrete wrong output when the ticket gives one (e.g.
  "seven persons merged into one"). `why` quotes the ticket, or for
  `po_followup` the PO comments this MR answers, each with its date (`null`
  for the ticket text). With no ticket, `why` is `[]` and `not_checked` says
  so. `how` is the approach in 2–5 sentences. `prompt_rules` only when a
  prompt file changed: one entry per added, changed or removed rule, with
  what it aims to achieve. Older `review.json` files without `overview` still
  render.
- `change_map` is step 4, in reading order. `findings` is the ranked list of
  step 7, with `draft_comment` empty, `decision` and `reason` `null` until step
  10. `tests.findings` are the ids of the test-rule findings; `tests.uncovered`
  the behaviours no test covers (from the intent and the change map).
- `not_checked` always contains security, runtime performance, UX and
  business correctness, plus everything a step skipped or could not do.
- `diagrams` holds step 8 (`before` only for a change to existing code); leave it empty when there is none (the page then
  loads nothing from the network).
- `extra_sections` is for MR-specific tables rendered as HTML, e.g. an "ADR
  decisions" table when the diff touches `docs/adr/`. Omit otherwise.
- `rounds` is written only by a re-review (see **Re-review**); a first review
  has none. Rounds are appended in order; the page shows the latest first.
- `verified` and `group` come from step 7; findings without them render as
  shown, unbadged (older files).
- `method` is one paragraph on what ran and what it cost, including the
  verifier's time and tokens and the disproved findings dropped in step 7.

The page the renderer produces has, in order: header · Verdict · Re-review
(latest round open, earlier ones collapsed; only after a re-review) · Overview
(kind, before, why, how, prompt rules) · Intent & reading order (intent, gaps, one collapsed group per change-map entry) ·
Diagrams · extra sections · Findings (filter by severity, source and text;
verified badge, copyable draft comment and decision per finding; also-noticed
findings in one collapsed block) · Draft comments (once a
finding is accepted or edited) · Tests · Not checked by AI · Method. Sections
without content are left out, together with their link in the sticky nav.

## Step 10 — Pick the findings to comment on

Ask **one** question, not one per finding:

> Which findings will you comment on? I'll draft those.

- Each finding the developer names → `decision: "accept"` and a **draft
  comment** in `draft_comment`, written for a human reviewer to post (the page
  prefixes it with `file:line`). When the developer gives their own wording →
  `decision: "edit"` with that wording.
- Every other **shown** finding → `decision: "reject"` with
  `reason: "acceptable as is"`, unless the developer gives another reason for
  it. "All acceptable" (or "none") rejects every shown finding that way.
- Also-noticed findings get no decision.

Write the decisions into `review.json` and re-run the renderer once; the page
then shows the decision on each finding and collects accepted and edited
comments under **Draft comments**, each with a Copy button. Never edit
`review.html` by hand. Also print the draft comments in the terminal for
copying. **Never post them.**

## Step 11 — Close

Do all of this without asking.

1. **Always write `<RETRO>/retro.md`**, even when every finding was acceptable,
   in exactly this format:
   ```markdown
   ---
   repo: <project path>
   mr: <iid>
   ticket: <key or none>
   date: <YYYY-MM-DD>
   findings_total: <n>
   accepted: <n>
   rejected: <n>
   edited: <n>
   sections: [<the renderer's sections line, e.g. verdict, overview, intent, findings, tests, not_checked>]
   by_source:
     code-review: {total: <n>, accepted: <n>, rejected: <n>, edited: <n>}
     standards: {total: <n>, accepted: <n>, rejected: <n>, edited: <n>}
     intent: {total: <n>, accepted: <n>, rejected: <n>, edited: <n>}
   ---

   ## Intent
   <the intent text>

   ## Findings
   | id | source | severity | title | decision | reason |
   |---|---|---|---|---|---|
   | <id> | <source> | <severity> | <title> | <accept/reject/edit, or "none (also noticed)"> | <reason or empty> |

   ## Intent gaps
   <one line per gap: kind, cite, file:line — or "none">

   ## What the page didn't explain
   - <each question the developer asked during Q&A, one line, with a short answer summary — or "none">
   ```
   `by_source` keys are plain YAML (`code-review:`), never JSON-quoted
   (`"code-review":`). No other body sections, except one `## Round <n>`
   section per re-review (see **Re-review**).
2. **Remove the worktree** and say so:
   `git worktree remove <RETRO>/worktree`, then
   `git branch -D review/mr-<iid>`. Never pass `--force`. If the remove fails
   (e.g. local changes), report the error and the worktree path, keep the
   branch, and go on. `review.json`, `review.html` and `retro.md` stay.
3. Tell the developer the session transcript is copied to
   `<RETRO>/transcript.jsonl` when the session ends (or that it won't be, if
   the marker was skipped).

## Re-review

Runs instead of steps 2–10 when step 2 found an earlier review and the
developer chose re-review. It checks only the reviewer's comments against what
changed since the last reviewed head. It doesn't run `/code-review` on the
whole MR again.

1. **Retro dir and worktree.** `RETRO` = the latest existing
   `<retro_root>/<repo>/<iid>-*/` dir (keep its name; the round's date goes
   into `rounds`). Write the session marker as in step 2. Recreate the
   worktree at the new MR head:
   `git fetch origin +merge-requests/<iid>/head:review/mr-<iid>`, `git fetch
   origin <target>`, `git worktree add <RETRO>/worktree review/mr-<iid>`.
   `OLD` = `mr.head_sha` in `<RETRO>/review.json` (the last reviewed head).
2. **Threads.** Read the MR's discussions, read-only (GET only, never a
   write):
   `glab api projects/:id/merge_requests/<iid>/discussions --paginate`.
   Keep the non-system threads whose first note is not by the MR author: the
   note text, its position (`new_path`/`new_line`), whether it is resolved,
   and the author's replies. If threads can't be read, use the accepted and
   edited findings in `review.json` as the list (their draft comment is the
   cite), and add that to `not_checked`.
3. **Diff only the new changes:** `git diff -M -C OLD...review/mr-<iid>`. If
   `OLD` is gone (`git cat-file -e OLD` fails, e.g. after a force-push), diff
   the full `RANGE` instead and say so in `not_checked`.
4. **Per thread**, decide:
   - `status`: `addressed` | `partly` | `not_addressed`, judged from the new
     diff and the author's reply;
   - `new_issues`: problems the fix itself introduced;
   - `side_effects`: effects of the fix on other code (callers, other fields
     or lanes, consumers).
   Each issue and side effect names a `file:line` at the new head. Verify
   them with `finding-verifier` exactly as in step 7: drop disproved ones and
   mark unconfirmed ones "(hypothesis)".
5. **Append a round** to `review.json` `rounds`: `n` = 2 for the first
   re-review, then +1; `base_sha` = `OLD`, `head_sha` = the new head, today's
   date, and the threads. Update `mr.head_sha`, `links.head_sha` and
   `verdict.summary` (the recommendation for this round). Re-render as in
   step 9 and open the page.
6. **Close.** Use Q&A mode as in step 9. Then ask once: "Which of these will
   you comment on? I'll draft those." Print the drafts in the terminal and
   never post them. Then run step 11. `retro.md` keeps its frontmatter and
   sections, updates "What the page didn't explain", and appends
   `## Round <n>` with one table: cite · status · new issues · side effects.
   The worktree is removed.
