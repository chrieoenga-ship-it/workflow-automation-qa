# Test strategy

## Objective
Show, with reproducible automated tests, that the workflow:
1. accepts every valid order exactly once;
2. rejects every invalid or duplicate record with the right reason, without sending it;
3. survives an unreliable API: it retries what is worth retrying, stops at the limit, and never retries permanent errors;
4. never creates a duplicate order, even after a crash or a re-run;
5. records and reports exactly what happened.

## Risks that drive the tests
| Risk | Impact | How it is tested |
|---|---|---|
| Invalid order sent to fulfilment | wrong shipment, refund | unit tests for every field and rule, plus boundary values; e2e check of all 45 planted problems |
| Valid order wrongly rejected | lost sale | boundary tests (quantity 1 and 100, price 0.01 and 5000.00, total exactly 25,000, today's date) |
| Duplicate order created | double charge | duplicate detection tests, idempotency tests against the real mock, re-run and crash-resume tests that count orders created on the API side |
| Transient error treated as final | order lost | retry tests (503 → 503 → ok, timeout → ok, 429 → ok, dropped connection → ok) |
| Permanent error retried | wasted calls, rate limits | tests asserting exactly one attempt for 400/422, plus the `RETRIED_PERMANENT_ERRORS` SQL check |
| Retry storm | load on the API | maximum-attempt tests, back-off delay tests, `ATTEMPTS_ABOVE_LIMIT` check |
| Crash mid-run | orders stuck or duplicated | interrupt and resume tests at integration and CLI level |
| Reports disagree with what happened | wrong decisions | report contents compared with the database; e2e per-row comparison |
| Bad input file crashes the tool | no processing, no explanation | malformed, empty, wrong-encoding and wrong-structure files |

## Test levels
| Level | Scope | Doubles | Speed |
|---|---|---|---|
| Unit (`tests/unit`) | one function or class: validators, ingestion parsers, retry loop, HTTP classification, settings | `requests` mocked with `unittest.mock`; sleep replaced by a recorder | under 1 s |
| Integration (`tests/integration`) | real components together: HTTP client ↔ mock API over localhost; workflow ↔ SQLite ↔ mock API; reports from the database | none, except the injected no-op sleep | about 5 s |
| End-to-end (`tests/e2e`) | the CLI as a user runs it on the full 195-row data set; the Streamlit dashboard through `streamlit.testing` | none: real timeouts (shortened to 0.3 s) | about 30 s |

## Techniques
- **Equivalence partitioning and boundary values** for quantity, price, order total and dates.
- **Error guessing** from real CSV problems: decimal comma, `2.5` as a quantity, 30 February, `NaN`, booleans in JSON, ragged rows, a BOM.
- **State-transition testing** for the order lifecycle (absent → processing → succeeded/failed) and the execution lifecycle (running → completed/interrupted/failed → resumed).
- **Fault injection** through the scripted mock API: 429, 5xx, 4xx, slow responses after storing the order, dropped connections, an unreachable host.
- **Oracle files**: `data/expected/expected_outcomes.csv` gives the expected status, codes and attempt count for every input row. It is produced by the same generator that plants the problems, so the oracle is written before the code runs, not copied from its output.
- **Database invariants**: 13 SQL checks that must return zero rows, run after every integration scenario that writes data.

## Test data
Synthetic and deterministic (seed 20261129): fictional names, reserved `example.com/.org/.net` email domains. See `data/README.md` for the planted problems. Unit tests build their own small records with `make_order()`.

## Entry and exit criteria
- **Entry:** the code imports; ruff passes.
- **Exit:** 100% of tests pass on Ubuntu and Windows, Python 3.10 and 3.12 (GitHub Actions); the sample run matches the oracle on every row; 13/13 integrity checks pass; no open defect of high severity.

## Out of scope
Load and performance testing beyond the sample size, security penetration testing, real third-party APIs, browser compatibility of the Streamlit UI (Streamlit's responsibility; the dashboard logic is tested headless).
