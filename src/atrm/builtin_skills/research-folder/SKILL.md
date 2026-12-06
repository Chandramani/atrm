---
name: research-folder
description: Answer a question from a folder of documents (text, Markdown or PDF), with sources.
tools: [list_files, read_file, search_files, read_scratch, save_note, ask_reader, present, write_file, delegate, "drive_*"]
---
1. Restate the question in one line. If the user named a folder, work inside it; otherwise
   use the whole workspace.
2. List the folder recursively. Search for the key terms of the question, and for likely
   synonyms, before opening files.
3. Read the passages that matched, and the surrounding lines when a passage is unclear.
   Long files come back in parts: keep reading while the answer may be further on.
4. Answer the question directly first. Then give the evidence: one point per line, each
   with the file name and line or page it came from.
5. Say what the documents do not cover. Do not fill gaps from general knowledge without
   marking it as such.
6. If the user asked for a written result, save it with write_file to the path they gave,
   or to research/<short-topic>.md.
