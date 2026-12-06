---
name: weekly-review
description: Review the past week's notes and briefs and propose next week's priorities.
tools: [list_files, read_file, search_files, read_scratch, save_note, ask_reader, present, recall, write_file, "calendar_*"]
---
1. Use today's date to work out the last seven days. List the workspace recursively and pick
   the notes and briefs written or changed in that period, plus anything the user names.
2. Read them. Search for words such as "done", "blocked", "waiting", "follow up", "by Friday"
   to find commitments you might miss.
3. Sort what you find into: completed, still in progress, blocked or waiting on someone,
   and commitments that were made but have no follow-up.
4. Propose three priorities for next week. For each give the reason and the source file.
5. List open questions the user needs to answer. Do not guess the answers.
6. Save the review as reviews/week-of-YYYY-MM-DD.md (the Monday of the week reviewed) with
   write_file, then show it in your reply.
