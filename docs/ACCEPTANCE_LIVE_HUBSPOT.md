# Live HubSpot Acceptance Report (Phase 33)

- **Date (UTC):** 2026-11-24 13:20:26
- **Environment:** HubSpot portal 248020517 via CRM v3 API
- **Stack:** REST API -> database job queue -> embedded worker -> HubSpot connector (no stubs)
- **Executions:** 10
- **Cleanup:** deleted 1 test contact(s) and 2 custom record(s)

| TEST | EXPECTED | ACTUAL | STATUS | EXECUTION ID | NOTES |
|---|---|---|---|---|---|
| 1 - Authentication + contacts read | Execution succeeds; contacts list returns at least one record from the real portal. | status=success; count=1; direct=1 | **PASS** | exec_bbe1284e0578 | Real HubSpot CRM v3 list through the worker. |
| 2 - Object discovery | Standard + custom schema discovery returns contacts and the test custom object. | status=success; objects=7; custom=1; contacts=True | **PASS** | exec_462827c10c91 | Live /crm/v3/schemas through the connector. |
| 3 - Custom object read | The custom object returns at least one real record. | status=success; object=2-272399312; count=1 | **PASS** | exec_9dbaa20066aa | Live custom-object list through the connector. |
| 4 - Contact create | Create returns a real contact id; the portal stores the unique email. | status=success; id=607048196812; email_ok=True | **PASS** | exec_0ae5434acc45 | Real contact created and re-read; deleted in cleanup. |
| 5 - Contact update | Update changes lastname/company and the portal returns the new values. | status=success; lastname=Acceptance Updated; company=Flowsmith QA | **PASS** | exec_ad40d5d45e38 | Real contact PATCH; verified by direct get. |
| 6 - Contact search | Search by the unique email finds the created contact. | status=success; found=True; id=607048196812 | **PASS** | exec_4d5239ade3d5 | Live CRM search through the connector. |
| 7 - Custom record create | Create returns a real custom-record id; the portal stores the name. | status=success; id=362750187224; name_ok=True | **PASS** | exec_ea9614d805d0 | Real custom-object record created and re-read. |
| 8 - Custom record update + search | Update changes the name; a follow-up search finds the same record. | status=success; found=True; id=362750187224 | **PASS** | exec_f6eb72d88faa | Update -> 10s indexing wait -> search. |
| 9 - Invalid credentials | Execution pauses in waiting_auth bound to the bad credential. | status=waiting_auth; pauseType=auth_required; credential=cred_113ed5377f13; error=None | **PASS** | exec_6d90a18962a7 | Real 401 from HubSpot; the run pauses for reconnect. |
| 10 - Worker execution | 202 async; job done with attempts=1; execution success; trace persisted. | job=done; attempts=1; execution=success; traceSteps=2 | **PASS** | exec_bbe1284e0578 | Job ran through the DB queue into the embedded worker. |

**Result: 10/10 PASS**

**Fixture:** the disposable `Flowsmith Acceptance Test` schema was removed after the run.

---

## 2026-12-02 read-only recheck

Run against the live HubSpot portal through `scripts/live_hubspot_acceptance.py`
after the tenant OAuth refresh fix.

| CHECK | STATUS | DETAIL |
|---|---|---|
| Credential + contacts read | **PASS** | 1 record returned |
| Object discovery | **PASS** | 6 objects discovered |
| Custom object read | **SKIPPED** | No `HUBSPOT_ACCEPTANCE_OBJECT` configured; custom schema scope remains optional |
