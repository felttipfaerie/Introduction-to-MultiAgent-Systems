# Research assistant project instructions

Read [DESIGN_DECISIONS.txt](DESIGN_DECISIONS.txt) before planning or changing this prototype. It is the ongoing decision record for chatgptsol. The Group A draft is the baseline. Rose asked for a fresh implementation, so keep the archived chatgpt-astra code out of the work.

## Keep the record current

- Track potential improvements and unresolved risks in [POTENTIAL_IMPROVEMENTS.txt](POTENTIAL_IMPROVEMENTS.txt). Update the item's status and cross-reference the design log when a decision is made. An open item is a proposal for review.

- Update DESIGN_DECISIONS.txt as part of the same task as any design decision, including one made in discussion without a code change. Do this before reporting completion. If committing a change, include the log update in the same commit.
- Cover architecture, models, data sources, search and screening rules, defaults, user controls, privacy, output formats, testing methods and changes to the report's planned visuals. Include fixes that change behaviour and reversals of earlier choices.
- Add a dated entry using the template at the end of the log. Preserve the earlier history. Reference the previous entry when a decision changes. Record the original proposal's requirement, what changed, the stated reason if one was given, and any remaining limits or checks. Never invent a reason or infer a motive from the outcome.
- Use [Rose] for Rose's decision, [ChatGPT] for an assistant's decision and [Combined] when both contributed. Name the actual assistant if different. Use [Proposal] when the draft gives no individual author. Describe who raised the problem, who offered alternatives and who selected the outcome. Distinguish an idea, an approved decision and an implemented change. Never infer approval from a suggestion.
- Ask Rose before resolving uncertain design choices or changing the agreed scope. If approval is pending, record the question as open. Do not silently add sources or services.
- Verify entries against the conversation and the implementation. Record relevant test outcomes and distinguish live runs, replays and simulated responses. Keep keys, private research content and personal data out of the log.
- Before finishing, compare the changed files with the log and check that all decisions, deviations and unresolved issues are accounted for. Routine edits with no design effect need no entry. If a change affects normal use, also update README.md.
