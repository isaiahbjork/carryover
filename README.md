# carryover

Move customer records between systems without losing or doubling any. Python, DuckDB or Postgres, matching you can read, and a reconciliation report that fails CI when the numbers don't tie out.

<p align="center"><img src="docs/flow.gif" width="900" alt="The site built from the sample run. The day-2 plan shows each change field by field. In the review queue, Rebecca and 'Beky' Smith are marked as one person and Patricia Hernandez and Patricia Gray as two. The run transcript shows apply, then the same plan applied again doing nothing, then the report: every check passes."></p>

**[Open the report](https://isaiahbjork.github.io/carryover/)** (sample data, no sign-in) · [The plan](https://isaiahbjork.github.io/carryover/plan.html) · [Review queue](https://isaiahbjork.github.io/carryover/review.html) · [Accuracy](https://isaiahbjork.github.io/carryover/accuracy.html)

- **Matching you can read.** Two records are the same person when their evidence adds up: a shared email, a shared mobile, the same name or a nickname of it, the same company. Every pair carries its points and its reasons. Pairs in the middle go to a review queue, and nothing in it is merged until a person decides.
- **Plan, then apply.** `carryover plan` writes what will be created, updated or merged, field by field, before anything is written. `carryover apply` runs that exact plan in one transaction and refuses if the target changed since. Running it again does nothing.
- **A report that proves it.** After the move, the target is read back and checked: every source row is in it or was rejected with a reason, no person is in it twice, no merged record lost a value, deal totals tie out to the cent, and a second run would change nothing.

The sample is a supplier, Larkspur Supply Co. (invented), moving to one database from three places: marketing's HubSpot, sales' Pipedrive and the trade-show team's spreadsheet. That's 12,414 contact rows for 8,240 people, with 2,933 deals and 5,413 notes. The same customer is often in two or three of them, typed differently each time: nicknames, typos, names in all caps or last name first, accents dropped or garbled (`JosÃ©`), plus-addresses, Gmail dots, a personal address in one system and a work address in another, phone numbers in eight formats or shortened by Excel, a shared `purchasing@` mailbox, the switchboard number typed for everyone at a company, people who changed jobs or surnames, a webhook that fired twice, and deals whose person was deleted. Every row is labeled with the person it really is, so the matching is scored, not eyeballed.

## Quickstart

Python 3.12 and [uv](https://docs.astral.sh/uv/). No accounts or keys.

```sh
git clone https://github.com/isaiahbjork/carryover && cd carryover && uv sync
uv run carryover plan && uv run carryover apply    # the full load into .carryover/target.duckdb
uv run carryover report --check                    # read it back; exits 1 if any check fails
```

Then the rest of the story:

```sh
uv run carryover review                            # the review queue on localhost; decisions go to decisions.yml
uv run carryover plan --delta data/sample/day2     # day 2: only rows changed since the last run
uv run carryover apply
uv run carryover eval                              # precision and recall against data/sample/truth.csv
```

Point it at Postgres with `--target postgresql://...` or `target:` in [`mapping.yml`](mapping.yml). [`scripts/sample-run.sh`](scripts/sample-run.sh) runs the whole sample the way CI does for the site.

## How it works

```mermaid
flowchart LR
  X["exports<br/>CSV, XLSX"] --> S["stage<br/>mapping.yml transforms"]
  S -->|"rejected, with a reason"| R[("rejects")]
  S --> W[("workspace<br/>DuckDB, watermarks")]
  W --> M["match<br/>blocking + points"]
  M --> C["cluster<br/>no two first names joined"]
  C <-->|doubtful pairs| Q["review queue<br/>decisions.yml"]
  C --> V["survivorship<br/>with provenance"]
  V --> P["plan<br/>diff against the target"]
  P --> A["apply<br/>one transaction, run ledger"]
  A --> T[("target<br/>DuckDB, Postgres, HubSpot")]
  T --> K["report<br/>read back, 7 checks"]
```

`src/carryover/` is about 3,900 lines, not counting the sample generator and the site.

| File | What it does |
|---|---|
| [`config.py`](src/carryover/config.py) | `mapping.yml` as pydantic models. A typo fails at load with its path and a suggestion: `sources.hubspot.contacts.fields.emial: 'emial' is not a contacts field. Did you mean 'email'?` |
| [`transforms.py`](src/carryover/transforms.py) | `trim`, `name_case`, `fix_encoding`, `email`, `phone` (to E.164, in the row's country), `datetime`, `money` (separators read strictly: `1.234,56` is refused unless the source sets `decimal: ","`, and `12.400`, which could be either, is always refused), `country`, `html_text`, `map`. A value a transform can't use is dropped from its field and listed, never guessed. Unknown transforms and options fail at load. |
| [`stage.py`](src/carryover/stage.py), [`readers.py`](src/carryover/readers.py) | Every row becomes a record in the target's terms, keeping its raw cells, or a reject with a reason. |
| [`match/`](src/carryover/match) | Blocking keys, the points for each kind of evidence, nicknames and typos, and clustering that holds back any join that would put two different first names in one record. |
| [`survive.py`](src/carryover/survive.py) | One record per person, field by field (`newest`, `oldest`, `priority`, `furthest`), with the source row of every value. |
| [`plan.py`](src/carryover/plan.py) | The diff against the target, with stable ids and merges of records already in it. |
| [`targets/`](src/carryover/targets) | DuckDB and Postgres (same SQL), and a HubSpot adapter. |
| [`report.py`](src/carryover/report.py), [`evaluate.py`](src/carryover/evaluate.py) | The reconciliation checks, and scoring against labeled truth. |

## Why it's built this way

**Points, not a model.** A client who was burned by a migration wants to know why two records became one. Each kind of evidence has a weight in `mapping.yml`, and a pair's score is the sum, one reason per line: `same email once normalized (+6)`, `same name, nickname (Robert / Bob) (+4)`, `shared line +13035550100 (4 people use it) (+1)`, `different first names (Mary / Mark) (-4)`. A switchboard number or a `purchasing@` mailbox counts for almost nothing, because many people share it.

**Doubt goes to a person, and the answer sticks.** Pairs between `review_at` and `merge_at` wait in the review queue, and so does any pair whose first names differ but that scores past `merge_at` or shares a personal email. Chains are checked too: if Mary matches M. Stone by email and M. Stone matches Mark by phone, the second join is held back, because it would put Mary and Mark in one record. Decisions are saved by source key in `decisions.yml`, so "same" and "different" hold on every later run, and changing your mind merges or splits records already in the target.

**The plan is a diff, so a re-run is a no-op.** Target ids are stable: a person's id comes from the crosswalk table (source row to target record) when any of their rows has moved before, and from their first source key otherwise. The plan compares what the target should hold with what it holds, so a second run, a retried job or the same export delivered twice produces an empty plan. The run ledger records every applied operation, so re-applying a plan skips what's done instead of doing it twice.

**Nothing is dropped silently.** Rejected rows keep their reason, dropped values keep theirs, columns that `mapping.yml` leaves out are listed in the report, and a merged record keeps the emails and phone numbers that lost (`additional_emails`, `additional_phones`). The report fails if a merged record has an empty field that one of its rows had.

**Incremental by watermark.** `plan --delta DIR` reads the rows updated after the last run's watermark for that source, plus any row it has never seen (one stamped in the watermark's own minute, or late), adds them to the workspace, and matches them against everything. A date more than a day in the future is listed as a problem and dropped, so one typo can't freeze later syncs or outrank the row that corrects it. On the sample's day 2, 143 rows came in: 80 contacts updated, 30 created (40 sign-ups, of which 10 were already in Pipedrive and 3 arrived twice from a webhook), and 30 deals moved on. Running the same delta again reads 0 rows.

## Accuracy

Pairwise precision and recall against [`truth.csv`](data/sample/truth.csv), on the committed sample. `carryover eval` scores the matcher alone, leaving `decisions.yml` out. The weights were set on a second sample (`carryover sample --seed 7`) and not changed for this one.

| | Precision | Recall |
|---|---:|---:|
| Merged automatically | **100.00%** | **97.64%** |
| After the review queue, answered correctly | 100.00% | 99.05% |

The review queue holds 71 pairs: 56 are one person and 15 are two people who look alike, like Robert Hernández at Xu Coffee Roasters and Robert Hernandez at Maple Coffee Roasters, or two colleagues who share a switchboard. What it misses, by what was planted between a person's rows:

| Planted | Rows joined to all of their person's other rows |
|---|---:|
| `job_change`: new employer, new work email, no shared phone | 8 / 36 (22%) |
| `name_typo` | 124 / 161 (77%; most of the rest wait in the review queue) |
| `swapped`: last name typed first | 75 / 91 (82%) |
| `other_email`: personal address in one system, work in another | 698 / 747 (93%) |
| everything else | 94% to 100% |

A job changer whose only link is their name stays a separate record on purpose: a name alone isn't enough to merge two contacts at different companies. The sample is generated, so these numbers say the matcher handles these kinds of mess; on real data, label a few hundred pairs from your own CRM and run `carryover eval` on them before trusting the thresholds. The generator and the matcher both use common English nicknames, so the nickname numbers are optimistic.

## The report

Seven checks, read back from the target after the day-2 sync ([live](https://isaiahbjork.github.io/carryover/)):

```
PASS  Every source row is accounted for: 20,768 rows: 20,748 in the target, 20 rejected with a reason
PASS  Record counts match: contacts: 8,336 in the target, 8,336 expected, deals: 2,921 ..., notes: 5,413 ...
PASS  No unexplained doubles: 3 email addresses are on two contacts; each pair is in the review queue ...
PASS  No value lost in a merge: 3,381 merged contacts keep every field, email and phone their rows had
PASS  Deal totals tie out: CAD 255,661.92 in = 255,661.92 moved; GBP 46,228.21 in = 46,228.21 moved;
      USD 17,882,350.19 in = 17,700,640.32 moved + 181,709.87 rejected
PASS  Links survive the move: 30 deals and notes point at a person or deal that isn't in any export ...
PASS  A second run changes nothing: a fresh plan against the target has no operations
```

The $181,709.87 is twelve open deals in a pipeline stage retired in 2022, which `mapping.yml` leaves unmapped on purpose so the report shows exactly which money didn't move and why. An amount that couldn't be read fails the tie-out, because it would be missing from both sides and the sums would still agree. [`tests/test_report.py`](tests/test_report.py) tampers with the target nine ways after a clean apply and checks that the right check fails each time. The report also lists empty-field rates per source before and after, rejected rows by reason, values dropped by transforms, the largest merged records and the run ledger.

## mapping.yml

```yaml
sources:
  pipedrive:
    contacts:
      file: pipedrive/persons.csv
      id: Person - ID
      updated: updated_at
      fields:
        email:  {from: [Person - Email - Work, Person - Email - Other], transforms: [email]}
        mobile: {from: Person - Phone - Mobile, transforms: [{phone: {default: US, fallback: [GB]}}]}
        lifecycle_stage: {from: Person - Label, transforms: [trim, {map: pipedrive_labels}]}
  tradeshow:
    contacts:
      file: tradeshow/leads.xlsx
      sheet: All shows
      header_row: 3          # rows 1-2 are a title and a blank line
      id: row
exclude:
  - {field: email, domain: larkspursupply.com, reason: Larkspur staff and test records}
survivorship:
  source_priority: [pipedrive, hubspot, tradeshow]
  default: newest
  fields:
    lifecycle_stage:
      furthest: [Other, Subscriber, Lead, Marketing Qualified Lead, Sales Qualified Lead, Opportunity, Customer]
matching:
  merge_at: 7
  review_at: 5
```

The [full file](mapping.yml) maps three sources and seven exports. A new source is a mapping change, not a code change.

## Targets

- **DuckDB** (default): a file, no server. The quickstart and the site use it.
- **Postgres**: the same tables and SQL, applied in one transaction under an advisory lock, so two applies can't interleave. CI runs the tests against Postgres 16.
- **HubSpot**: contacts and deals through the CRM v3 API. Every record carries a unique `carryover_id` property, so each write is a batch upsert by it and a retried batch can't create a second record. Deals are associated through the v4 associations API, merges use HubSpot's merge endpoint, 429s are retried, and a local ledger lets an interrupted apply resume. HubSpot allows one contact per email, so apply stops before writing anything if two records share one, or if an email already belongs to a contact carryover didn't create (checked with a batch read). When HubSpot answers a batch with 207 because some inputs failed, only the records it wrote go in the ledger, and the next apply retries the rest. `carryover hubspot-setup` creates the properties; set `HUBSPOT_TOKEN` (a private app token) and `target: hubspot://`. **It has not been run against a live portal**: it's tested against a test double that follows the request and response shapes in HubSpot's API reference ([`tests/hubspot_double.py`](tests/hubspot_double.py), [fixtures](tests/fixtures/hubspot)).

## Limits

- The sample is generated, and the thresholds were tuned on generated data. Real CRMs have cases it doesn't plant, like a father and son with one name at a family business. Label pairs from your own data and run `carryover eval` before trusting `merge_at`.
- The exports are the source of truth. A field someone edits in the target after the move shows up in the next plan as an update back to the export's value, so freeze edits in the target until the last sync, or leave that field out of `mapping.yml`.
- `newest` means the newest row, not the newest edit to that field: exports carry one modified time per row. Fields that only move one way can use `furthest`; others can use `priority`.
- Sources are CSV and XLSX exports. Reading straight from a source database or API isn't built.
- Matching re-runs over every staged record on each plan: about 4 seconds for the sample's 12,000 contacts. For millions of rows, blocking would move into SQL.
- Nothing is deleted. A row missing from a later export stays in the target, since incremental exports leave rows out on purpose.
- Companies are a field on the contact, not records of their own.
- The HubSpot adapter writes contacts and deals, not notes, owners, created dates or lead sources, and HubSpot merges can't be undone through the API.
- The review page has no accounts: decisions are signed with the local user name, or the name the reviewer types on the static copy. `carryover review` listens on 127.0.0.1 and takes decisions only from its own page.

## Layout

```
src/carryover/        staging, matching, survivorship, plan, targets, report, CLI, the static site
mapping.yml           the sample's mapping: three sources into one target
data/sample/          the exports, day-2 deltas, truth.csv and PLANTED.md (generated: carryover sample)
tests/                unit tests, plan/apply/review/sync on a small fixture, every report check made to fail,
                      the review server, the full sample run, Postgres, HubSpot
scripts/sample-run.sh the sample migration as CI runs it for the site
```

The code is MIT licensed. The Bjork Grotesk font files in `src/carryover/site/assets/fonts/` are under their own license: [LICENSE-BJORK-GROTESK.md](src/carryover/site/assets/fonts/LICENSE-BJORK-GROTESK.md). Built by [Isaiah Bjorklund](https://isaiahbjork.com).
