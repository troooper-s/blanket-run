# Blanket Run

**Turn a pile of donated blankets into deliveries, and never let two volunteers claim the same bundle.**

Blanket Run helps a volunteer group move donated blankets and jackets to the shelters that asked for them. It shows what each collection point has, what each shelter still needs, and which pickups volunteers have claimed. Built solo for the Amazon Winter Hacks.

- **Live app:** https://zy3don5230.execute-api.ap-south-1.amazonaws.com
- **Built with:** AWS Lambda, Amazon API Gateway, Amazon DynamoDB, Amazon EventBridge, Python 3.12
- **Live Demo:**https://drive.google.com/file/d/1PsqBMAwclnxsEewdJkRhdguz98eZsBIL/view?usp=drive_link,
https://drive.google.com/file/d/1L1y9n3D9BGMr0QvFKFQFyzrglnlWUKss/view?usp=drive_link

---

## The problem

Winter donation drives fail in a boring way: the stock numbers are wrong. Two volunteers both see a bundle as available, both drive to the collection point, and only one bundle exists. Or a shelter's need is already covered, but three more volunteers deliver to it anyway.

The hard part of this project is **keeping stock accurate when two volunteers claim the same bundle at the same moment**. Most apps check "is it available?" and then write "claimed by me" as two separate steps. Between those two steps, someone else can slip in.

## Proof that it works

Run against real DynamoDB (`scripts/load_test.py`), 50 volunteers claim the same bundle at the same time:

```
Volunteers: 50
Won: 1  Rejected: 49  Conflict (gave up): 0
Need remaining: 90 (expected 90)
RESULT: PASS
```

Exactly one claim wins, 49 are cleanly rejected, and the shelter's remaining need drops by exactly one bundle (100 to 90). A failed claim never touches stock.

## How it works

```mermaid
flowchart LR
    V[Volunteer browser] -->|HTTPS| G[API Gateway<br/>HTTP API]
    G --> L[Lambda: blanket-run-api]
    L -->|TransactWriteItems| D[(DynamoDB<br/>Bundles / Needs / Claims)]
    E[EventBridge<br/>every 5 min] --> X[Lambda: blanket-run-expire]
    X -->|release expired claims| D
    L -->|serves dashboard| V
```

### The claim: one atomic transaction

Claiming a bundle sends a single `TransactWriteItems` request that does three things. All three succeed together, or none of them happen:

1. **Bundle:** `AVAILABLE` to `CLAIMED`, only if its status is still `AVAILABLE`
2. **Need:** `remaining = remaining - qty`, only if `remaining >= qty`
3. **Claim record:** insert it, only if that `claim_id` does not exist yet

Because the condition and the write happen in one step inside DynamoDB, a second volunteer cannot slip in between.

### Design decisions

| Decision | Why |
|---|---|
| Store `remaining`, not `reserved` | DynamoDB conditions cannot do arithmetic (`reserved + qty <= requested` is not allowed). Storing what is left lets us check `remaining >= qty` directly and enforce "never over-reserve" atomically. |
| Client-generated `claim_id` as an idempotency key | If a request is retried after a network failure, the second attempt hits the "claim already exists" condition and returns the original claim. Stock is never reserved twice. |
| 15-minute claim lease | A volunteer who claims and disappears must not block a bundle forever. Claims that are not confirmed in time are released automatically. |
| Release is also a transaction | Releasing a claim puts the bundle back, returns stock to the need, and marks the claim released, all together. A second release attempt is a safe no-op. |
| Retry with jittered backoff on `TransactionConflict` | Under heavy contention, DynamoDB can cancel a transaction because another one is touching the same item right now. We back off and retry instead of failing. |

### Claim lifecycle

```
AVAILABLE --claim--> CLAIMED (ACTIVE, 15 min lease)
                       |-- confirm pickup --> CONFIRMED (lease no longer expires)
                       |-- release ---------> RELEASED  (bundle AVAILABLE again, stock returned)
                       '-- lease runs out --> RELEASED  (done by the scheduled Lambda)
```

## API

| Method | Path | What it does |
|---|---|---|
| GET | `/` | Serves the dashboard |
| GET | `/bundles` | List bundles |
| POST | `/bundles` | Add a bundle (`collection_point`, `qty`, optional `description`) |
| GET | `/needs` | List shelter requests |
| POST | `/needs` | Add a request (`shelter_name`, `requested`) |
| POST | `/claims` | Claim a bundle (`claim_id`, `bundle_id`, `need_id`, `volunteer_id`) |
| POST | `/claims/{claim_id}/confirm` | Confirm pickup before the lease runs out |
| POST | `/claims/{claim_id}/release` | Give a claim back |

Claim responses: `201` claimed, `409 ALREADY_CLAIMED`, `409 NEED_EXCEEDED`, `404` bundle or need not found, `400` bad input, `503 TRY_AGAIN` under extreme contention.

## Project structure

```
blanket/
  tables.py      DynamoDB table definitions
  claims.py      Atomic claim, idempotent retry, release
  leases.py      Confirm pickup, expire stale leases
  handlers.py    Lambda entry points and routing
frontend/
  index.html     Dashboard (plain HTML, CSS, JS; no build step)
scripts/
  create_tables.py   Create the tables in AWS
  load_test.py       Concurrency test against real DynamoDB
  build_zip.py       Package the Lambda deployment zip
tests/
  test_claims.py     Claim logic tests
  test_handlers.py   HTTP handler and lease expiry tests
```

## Run it yourself

Requires Python 3.11 or newer.

```bash
python -m venv venv
source venv/Scripts/activate      # Windows Git Bash. On Mac/Linux: source venv/bin/activate
pip install -r requirements.txt
python -m pytest -q               # 10 tests, run against moto (a local fake AWS)
```

To run against real AWS, export credentials and a region first:

```bash
export AWS_ACCESS_KEY_ID="..."
export AWS_SECRET_ACCESS_KEY="..."
export AWS_DEFAULT_REGION="ap-south-1"

python scripts/create_tables.py        # create the three tables
python scripts/load_test.py 50         # 50 concurrent volunteers, one bundle
python scripts/build_zip.py            # builds lambda.zip for deployment
```

To try the dashboard locally, set the API URL in `frontend/index.html` and run `python -m http.server 8000` inside `frontend/`.

### Deployment summary

1. Two Lambda functions (Python 3.12) from `lambda.zip`: `blanket-run-api` (handler `blanket.handlers.api_handler`, 15 s timeout) and `blanket-run-expire` (handler `blanket.handlers.expire_handler`, 60 s timeout)
2. An API Gateway HTTP API with the eight routes above, all pointing at `blanket-run-api`, with CORS enabled
3. An EventBridge schedule, `rate(5 minutes)`, that invokes `blanket-run-expire`
4. Three DynamoDB tables (`BlanketRunBundles`, `BlanketRunNeeds`, `BlanketRunClaims`) in on-demand mode

## Challenges and what I learned

This section is the honest log of what went wrong and how it was solved.

**1. A fake AWS cannot prove concurrency.**
I first tested the claim logic against `moto`, a local fake AWS. A 50-thread test passed, but a later experiment showed it was luck: across 20 runs, `moto` sometimes let 2 or 3 claims through, even with transactions. It does not guarantee atomicity across threads. I removed the concurrency test from the unit tests and moved it to `scripts/load_test.py`, which runs against real DynamoDB. The unit tests now cover only deterministic behavior. Lesson: a test is only as trustworthy as the system under it.

**2. DynamoDB conditions cannot do arithmetic.**
My first design stored `reserved` and wanted the condition `reserved + qty <= requested`. DynamoDB rejects that. Flipping the model to store `remaining` made the condition a plain comparison and kept the guarantee atomic.

**3. Real contention produces a different error.**
Under heavy load, DynamoDB can cancel a transaction with `TransactionConflict` instead of a failed condition. The first version of the claim code did not handle this. I added bounded retries with randomized backoff, and a clean `TRY_AGAIN` response if contention never clears.

**4. Retries must not double-reserve.**
A claim sent twice (for example after a dropped connection) must not take stock twice. The claim record's `claim_id` is written with an "does not exist" condition, and a replay returns the original claim marked `idempotent_replay`.

**5. The hosting plan changed.**
The plan was AWS Amplify for the frontend. The new account hit an app limit in Amplify (`maximum number of apps for your account`) with no apps present, which only AWS Support can lift. Instead, the same Lambda now serves the dashboard through an API Gateway `GET /` route. This turned out better: the page and the API share one HTTPS origin, so there is no cross-origin setup to maintain.

**6. CORS and the `null` origin.**
The dashboard opened from disk (`file://`) was blocked by the browser even after CORS was configured, because it sends the origin `null`. Serving the page over `http://localhost` and, finally, from the same origin as the API fixed it.

**7. Several API Gateway integrations for one Lambda.**
Creating seven routes made API Gateway create seven separate integrations, all named `blanket-run-api`, all pointing to the same function. Any of them works for a new route, but the list is confusing. A route with no integration returned the Lambda's own `NOT_FOUND` response, which looked like a routing bug until I realized the deployed code predated the new route.

**8. Packaging.**
Running the build script from the wrong folder, and a test file landing inside the `blanket/` package, produced confusing errors and a larger zip than needed. The build script now resolves paths from its own location.

**9. Working on Windows.**
The terminal was Git Bash, not PowerShell, so the environment activation command and credential export syntax differ from most tutorials.

## Known limitations and future work

- **No login.** Anyone with the link can add bundles and requests. Next step: Amazon Cognito, with per-shelter access.
- **Shelter needs changing mid-route.** Today the claim is protected at claim time (`NEED_EXCEEDED` if the need shrank). Already-active claims are not re-checked when a shelter edits its request. Planned: DynamoDB Streams triggers a Lambda that flags affected claims and notifies the volunteer through Amazon SNS with an alternative shelter.
- **Replayed `claim_id` from another volunteer.** A replay currently returns the existing claim. It should also verify the volunteer matches.
- **Lease timing.** The expiry job runs every 5 minutes, so a 15-minute lease can last up to about 20 minutes in practice.
- **Expiry uses a table scan.** Fine at this scale. At larger scale it should use an index on `(status, lease_expires)`.
- **Broad IAM permissions.** The Lambda role uses `AmazonDynamoDBFullAccess` for speed. It should be narrowed to the three tables.
- **Plain HTTP-style hosting limits.** There is no custom domain or CDN. CloudFront and a domain would be the next step.
- **At scale:** hot partition risk on a popular shelter's need item, sharded counters, and multi-region failover.

## Tests

```bash
python -m pytest -q
```

10 tests cover: reducing the need on claim, rejecting a second claim on the same bundle, the need never going negative, idempotent retries, release restoring stock, the full HTTP claim flow, input validation, 404 handling, expired lease release, and confirmed claims not expiring.

Concurrency is verified separately with `scripts/load_test.py` against real DynamoDB, because local fakes cannot be trusted for it.

## Safety note

This is a volunteer coordination tool built for a hackathon. It has no authentication yet, so do not store personal data in it.

## Author

Built solo by Shreela Prasad.