# Future work

## Small local model with a harness (noted 2026-12-01, not built)

The rules layer (`b323_objectid.py` -> `derived/object_refs_<date>.jsonl`) stays the
foundation. This entry records a possible addition for later, so the option is on
the table when we talk to jdcrp — not a decision to use AI now.

### The idea

A small model running locally, wrapped in a harness that controls it: fixed
questions, fixed output format, and a place for the answer that sits next to the
rule result. The harness would not replace the rules. It would look at the pages
the rules cannot resolve and say what it thinks, with the passage it based that
on, so a person can compare the two.

Possible jobs for it:

- pages where a movement word is present but no destination is captured
  (currently about three quarters of the pages that talk about movement),
- pages where OCR damage breaks the formula ("restituted to ..." split across
  a line break or a blacked-out word),
- reading a destination that is written indirectly ("per Belgian Mission",
  "via the Collecting Point"), which a word list handles badly,
- sorting real object movements from money and letter movements, which is the
  main precision risk in the current rule set.

### What has to be true before we use it

1. **Runs on our own machine.** The pages hold claimant names, addresses and
   bank details; nothing leaves the building.
2. **Harness constrains the output.** One question per page or passage, a fixed
   set of fields, no free text, and a "cannot tell" answer that is allowed and
   expected.
3. **Answer stored beside the rule answer**, never overwriting it, so both can
   be compared and either can be reported.
4. **Measured against a hand-checked sample** of pages, not trusted because it
   sounds right. The rules get the same treatment.
5. **Only used on the residue.** Pages the rules already resolve do not need it,
   so the cost and the error surface stay small.

### Why it is a "later" item

The rule set already covers the formulas the clerks actually wrote, it is free to
rerun, and every hit can be checked by hand in seconds. A model only earns its
place once we can show the pages it would fix, and once we can show that the
pages it touches are a small number. Until then it adds a moving part and a data
question without adding evidence.
