---
name: daily-brief
description: Build today's brief from the notes in the workspace and any connected sources.
tools: [list_files, read_file, search_files, read_scratch, save_note, ask_reader, present, recall, write_file, "gmail_*", "calendar_*", "drive_*"]
---
1. Use today's date from your instructions. List the workspace recursively, then search for
   dates, deadlines and names that matter today before reading whole files.
2. Read the notes that are relevant: recent ones, anything mentioning today or this week,
   and any file the user names. Check connected sources (calendar, tasks, mail) if tools for
   them are available.
3. Identify commitments, deadlines, meetings and blockers. Note the file each one came from.
4. If a source is unavailable or empty, say so. Never invent meetings, tasks or dates.
5. Write the brief:
   - Today: date, and anything with a time attached.
   - Top three priorities, each with the reason and the source file.
   - Waiting on others, and blockers.
   - Suggested next action for each priority.
6. Save it as briefs/YYYY-MM-DD.md with write_file, then show it in your reply.
7. Do not send messages or change external systems unless the user asked for that.
