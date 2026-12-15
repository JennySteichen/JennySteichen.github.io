---
agent: agent
description: 'Draft a git commit message with a title and bullet points, in a casual style.'
---
Look at all changes since the last commit — staged and unstaged (`git diff HEAD`), plus any new untracked files (`git status`) — and write a single commit message covering everything, not just what happens to be staged.

Format:
- First line: a short, punchy title (under ~60 chars), imperative mood, no trailing period.
- Blank line.
- Then 5-7 bullet points (`-`), each covering one notable change. Fewer is fine if there's genuinely less going on; don't pad.

Style:
- Keep it casual and conversational, like explaining the change to a teammate over Slack — not stiff or corporate.
- Focus on *why* a change was made where it's not obvious, not just a restatement of the diff.
- No emojis, no fluff, no "this commit" phrasing.

Output only the commit message itself, ready to paste into `git commit -m`.
