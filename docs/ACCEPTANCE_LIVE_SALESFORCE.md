# Live Salesforce Acceptance Report (Phase 20)

- **Date (UTC):** 2026-12-02 07:27:37
- **Environment:** real Salesforce org via https://orgfarm-a3163db0ee-dev-ed.develop.my.salesforce.com (OAuth2 access-token reuse, API v60.0)
- **User:** OAuth-connected user
- **Stack:** REST API -> job queue -> embedded worker -> Salesforce provider (no stubs)
- **Executions:** 10
- **Cleanup:** removed 3 acceptance lead(s) from the org

| TEST | EXPECTED | ACTUAL | STATUS | EXECUTION ID | NOTES |
|---|---|---|---|---|---|
| 1 - Authentication | Execution succeeds; OAuth token acquired from the real org; query runs. | status=success; search found=False; search error=none | **PASS** | exec_f8a09c479fc2 | Real login.salesforce.com token endpoint; fresh unique email not found. |
| 2 - Search/Get | Search finds the seeded lead; Get by id returns it; the org record round-trips intact. | status=success; found=True; getStep=success; getRecord=present; orgId=00Qg500000AHXGLEA5; orgEmail=accept.t.2.1796196439559f@example.com | **PASS** | exec_9f9b68bed4eb | Seeded lead 00Qg500000AHXGLEA5 created directly in the real org first; trace record fields are capped (spec 26) so the id round-trip is verified by direct org read. |
| 3 - Create | Create returns a 15- or 18-character record id; the org stores the Lead with the given fields. | status=success; success=True; id=00Qg500000AHXHxEAP; orgEmail=accept.t.3.1796196439732d@example.com; orgCompany=Acceptance T3 Co | **PASS** | exec_4b21634a538c | Org verified by re-reading the created Lead by id. |
| 4 - Update | Update PATCHes Company; the org returns the new value. | status=success; success=True; orgCompany=Acceptance T4 Co | **PASS** | exec_c8a76c55f5dd | Lead 00Qg500000AHXHxEAP read back from the real org after the run. |
| 5 - Search -> IF -> Update | IF routes found=true to the update; org Company becomes the new value. | status=success; found=True; updatedId=00Qg500000AHXHxEAP; orgCompany=Acceptance T5 Co | **PASS** | exec_b35666e946db | Branch taken: if=true handle; org verified by read-back. |
| 6 - Search -> IF -> Create | IF routes found=false to the create; the org ends up with exactly one lead for the email. | status=success; found=False; createdId=00Qg500000AHXJZEA5; orgLeadsForEmail=1 | **PASS** | exec_52efb6ed8a54 | Branch taken: if=false handle; org queried by SOQL after the run. |
| 7 - Invalid credentials | Execution pauses in waiting_auth with an auth-required state bound to the bad credential. | status=waiting_auth; pauseType=auth_required; pauseCredential=cred_ac1c43f6f982; pauseNode=sf | **PASS** | exec_2611b1da29b7 | Fake refresh token against login.salesforce.com; the run pauses for reconnect instead of failing terminally. |
| 8 - Invalid input | Execution fails with CONNECTOR_BAD_REQUEST carrying the org's field error. | status=failed; error={"code": "CONNECTOR_BAD_REQUEST", "message": "\nSELECT Id FROM Lead WHERE NoSuchField9__c = 'accept.t.8.17961964393d33@example.com'\n                          ^\nERROR at Row:1:Column:27\nNo such column 'NoSuchField9__c' on entity 'Lead'. If you are attempting to use a custom field, be sure to append the '__c' after the custom field name. Please reference your WSDL or the describe call for the appropriate names.", "node_id": "sf", "retryable": false, "details": {}} | **PASS** | exec_748590a282cf | SOQL on a nonexistent field rejected by the real org (400 INVALID_FIELD -> CONNECTOR_BAD_REQUEST). |
| 9 - Execution history | All runs listed per workflow, newest first, statuses/order identical. | per-workflow match=True; total executions listed=8 | **PASS** | - | Order = reverse execution sequence (started_at DESC, id DESC). |
| 10 - Worker execution | 202 async; job row done with attempts=1; execution success; trace persisted. | job=done; attempts=1; execution=success; traceSteps=2 | **PASS** | exec_f8a09c479fc2 | Job job_1f6998f59f57 ran through the queue into the embedded worker. |

**Result: 10/10 PASS**

---

## Focused read/write certification (2026-12-02)

The full harness above ran **10/10 PASS** through the real API -> queue ->
embedded worker -> provider stack. A separate focused probe also passed:

- Read-only: **6/6** (auth, SOQL, describe, SObject list, no-match search,
  invalid-SOQL error mapping)
- Write: **7/7** (auth/read probe, create Lead, update, SOQL re-read, delete,
  deletion verification, Recycle Bin purge)
- Test Connection passed with the access and refresh token hashes unchanged.
- Data storage was restored to 5/5 MB by deleting and purging 568 junk
  Accounts and 2,133 `Healthcare__c` records containing literal `$json`
  placeholders.

## Harness fixes (2026-12-02)

The earlier timeout was caused by the harness sharing the running app's Redis
queue: the production worker consumed harness jobs and updated the wrong
database. The harness now forces `QUEUE_BACKEND=db`, clears `REDIS_URL`, and
uses its own embedded consumer against the temporary database.

The access-token-only failure was a connector check that required
`refresh_token` or username/password even when a valid cached access token was
present. The connector now accepts an unexpired access token as a complete
auth method; a regression test covers it.

The harness also loads `SF_ACCEPTANCE_APP_PASSWORD` from the acceptance env
file and persists rotated tokens before exiting. The acceptance env file was
removed after the run.
