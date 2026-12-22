# Rhapsode with n8n

`new-book-digest.json` is an example workflow: when a book appears in a folder, n8n
imports it into Rhapsode, waits until it is searchable, asks the Librarian for a short
summary with its sources, and emails it to you.

**Status:** written against n8n's documented node formats (Local File Trigger, Read/Write
Files from Disk, HTTP Request 4.2, Send Email 2.1) and Rhapsode's API, which is covered by
tests. The workflow file itself has not been imported into a running n8n yet: check each
node after importing, as node versions change between n8n releases.

## Setup

1. In Rhapsode: **Settings > Librarian**, turn the Librarian on, then under **Automations**
   click **Create token**. Copy the token (it is shown once). Tick "It may use the cloud
   model" only if you want automations to spend on your cloud key; otherwise they use the
   model on this computer.
2. In n8n, create a **Header Auth** credential named `Rhapsode automation token`:
   name `Authorization`, value `Bearer <the token>`.
3. Import `new-book-digest.json` (Workflows > Import from file). Set the folder in the
   first node, the addresses in the last, and your SMTP credential.
4. n8n must run on the same computer as Rhapsode: the API answers only local callers.
   If Rhapsode uses another port, change `8765` in the two HTTP nodes.

## What the Librarian endpoint does and does not do

`POST /api/librarian/run` with `{"question": "...", "waitForIndexSeconds": 0-300}` and
`Authorization: Bearer <token>` returns `{answer, grounded, citations, stillIndexing,
seconds, costUsd, provider}`.

- It never saves anything: no notes, flashcards or exports (nobody is there to approve).
- It uses the cloud model only if the token allows it, and one paid question runs at a time.
- Revoke the token in Settings at any time; a revoked or wrong token gets `401`.
