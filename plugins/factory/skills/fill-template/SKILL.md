---
name: fill-template
description: Writes a document from a template and the sources a flow step gives it — release notes, a changelog entry, an architecture doc, a README, a design doc, a review — answering every section in the reader's words, then keeps it for the next step or writes it into the repo. Use when a factory flow's "Fill a template" step runs, or when asked to fill one of the factory's document templates (`factory sdlc templates`).
argument-hint: "[task]"
metadata:
  department: engineering
---

# Fill a template

A flow step gives you a template and sources, and you write the document. The prompt lists your inputs, each with
its file:
- `template` (always): the template;
- the sources (for example `merged-prs-since-release`, `repo-map`, `diff`, `task`);
- files earlier steps kept;
- `write_to` (optional): a repo path.

It also names the output folder and the file this step must make.

## 1. Read

- **The template:**
  - the paragraph before its first section says who the document is for and what it does for them;
  - each `##` heading is a section to answer, with guidance under it;
  - `(optional)` marks a section you may leave out, or answer "Not applicable: why".
- **Every source in full.** Only what the sources and the repo show goes in: never invent a change, a number or a
  name. When a source is thin, say so in the section rather than filling it.
- **Where `write_to` already exists** (a README, an architecture doc): read it, and keep what is still true.

## 2. Write

- Use the template's sections, in its order, with its headings, so `factory doc check` can find each one.
- Write for the reader the purpose names. Use their words, not the code's; one idea per line; numbers with units.
- Answer each section, or for an optional one write "Not applicable: " and the reason.
- Leave the template's `- [ ]` boxes out: they are for the person who decides on the document.

## 3. Put it where it goes

- **With `write_to`:** write the document at that repo path. The factory commits it after the step. When the
  prompt also names a file this step must make, save the same document there too: a check or a decision reads it.
- **Without it:** save it in the output folder under the name the prompt says this step must make (else
  `document.md`). A later step uses it, for example a check, a decision, or "Add to a file".

End with one line: the file you wrote, and any section you could not answer from the sources.
