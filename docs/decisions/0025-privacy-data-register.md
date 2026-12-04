# 0025. Code-maintained privacy data register

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
The data inventory on the privacy page (`catalog.Page`, slug `privacy`) was
hand-written and patched by data migrations (0019, 0028, 0046, 0074). It
lagged behind the code: each feature that stored personal data (desksharing,
LTI, door signs) needed someone to remember the page, and the only safeguard
was a line in CLAUDE.md. It also listed areas an installation does not use.

## Decision
- **The register lives in code.** `common.data_register` defines the entry
  model; each app declares its own entries in `<app>/data_register.py`
  (category, data, purpose, legal basis, retention — the last may be computed
  from live settings — plus the model fields it covers and an activation
  check). Recipients and transmissions are an entry of their own
  (`common.recipients`). `GET /api/data-register/`
  is public and rendered as cards below the text of `/pages/privacy`.
- **Activation.** Entries of optional areas (desksharing, LTI, displays, ...)
  are only returned while that area is in use, so the page shows what the
  installation actually processes. "In use" means this installation stores
  (or transmits) such data: an area that stores data stays listed while its
  rows still exist, even after it was switched off; areas that only transmit
  (AI, translation, GitLab) follow their configuration.
- **Acknowledgement.** `catalog.DataRegisterAck` stores which register
  version an admin confirmed (a hash per shown entry). When the shown entries
  change — because the code changed or because live settings changed which
  entries are active or what their texts say (e.g. a retention setting) —
  `/admin` and `/admin/pages` show a notice until an admin reviews and
  confirms it (admin status/acknowledge endpoints). Texts depend on settings
  only, never on the stored data itself, so new bookings alone don't raise
  the notice; switching an area on (or its last data disappearing) does.
- **Coverage guard.** A test in `common` walks the models for personal-data
  fields and fails when a field is neither covered by a register entry nor
  explicitly exempted. A new personal field therefore breaks the build until
  the register is updated.
- **The hand-written text shrinks to an intro.** Data migration
  `catalog 0076` works on an unpublished page only. There it replaces the
  draft banner's second sentence wherever it is still found as seeded, and —
  only while both seeded headings are still present in order — the inventory
  section between them (edited or not) with a short intro, renaming the
  placeholder heading to "Rechte der Betroffenen". Published pages, and text
  outside these parts, are left alone; the step is reversible while the
  replacements are unchanged (restoring the seeded inventory). The
  retention/erasure section stays hand-written.

## Consequences
- The register cannot silently drift from the models; reviewing it is part of
  every change that stores personal data (CLAUDE.md, workflow expectations).
- Legal basis and retention text now sit in code and must still be agreed with
  the data protection officer; the page marks them as a draft.
- Installations that already published their page, or removed the seeded
  headings, keep their old inventory text next to the register and must
  remove it themselves.
- The guard only sees model fields, and only some of them: relations to the
  user, e-mail/IP fields, and free text/JSON on user-linked models or one hop
  away from them. Models two or more hops from a user, personal data in other
  field types (dates, numbers, flags), inside free-form JSON, in files or in
  caches need a deliberate entry.

## Alternatives considered
- **Keep the hand-written page and add more migrations:** each change needs
  manual wording and nothing fails when it is forgotten.
- **Generate the whole privacy page:** the page also holds operator-specific
  legal text (controller, rights, contact) that cannot come from code.
- **A list in the repository docs only:** not visible to the people affected
  and no acknowledgement flow for admins.
