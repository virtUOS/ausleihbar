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
  (what, purpose, legal basis, retention, recipients). `GET /api/data-register/`
  is public and rendered as cards below the text of `/pages/privacy`.
- **Activation.** Entries of optional areas (desksharing, LTI, displays, ...)
  are only returned while that area is in use, so the page shows what the
  installation actually processes.
- **Acknowledgement.** `catalog.DataRegisterAck` stores which register
  version an admin confirmed. When the code changes the register, `/admin`
  and `/admin/pages` show a notice until an admin reviews and confirms it
  (admin status/acknowledge endpoints).
- **Coverage guard.** A test in `common` walks the models for personal-data
  fields and fails when a field is neither covered by a register entry nor
  explicitly exempted. A new personal field therefore breaks the build until
  the register is updated.
- **The hand-written text shrinks to an intro.** Data migration
  `catalog 0076` replaces the inventory section of an unpublished, unedited
  draft with a short intro and renames the placeholder heading to "Rechte der
  Betroffenen". Published or edited pages are left alone; the step is
  reversible while the replacement is unchanged. The retention/erasure
  section stays hand-written.

## Consequences
- The register cannot silently drift from the models; reviewing it is part of
  every change that stores personal data (CLAUDE.md, workflow expectations).
- Legal basis and retention text now sit in code and must still be agreed with
  the data protection officer; the page marks them as a draft.
- Installations that already edited or published their page keep their old
  inventory text next to the register and must remove it themselves.
- The guard only sees model fields; personal data in free-form JSON or files
  needs a deliberate entry.

## Alternatives considered
- **Keep the hand-written page and add more migrations:** each change needs
  manual wording and nothing fails when it is forgotten.
- **Generate the whole privacy page:** the page also holds operator-specific
  legal text (controller, rights, contact) that cannot come from code.
- **A list in the repository docs only:** not visible to the people affected
  and no acknowledgement flow for admins.
