# Coding standards

The reviewer applies every rule below to each diff. Tooling already enforces formatting, lint and types (ruff, mypy strict, eslint, tsc), so these are the judgement calls it can't make.

## Glossary

- Names in code and every string a person sees use the terms in `CONTEXT.md`.
- A term's _Avoid_ words stay out of identifiers and user-facing strings: "Source", not "board"; "Claim", not "statement"; "Job Posting", not "job". "Job" belongs only to queued work in the `jobs` table.
- A new term gets its `CONTEXT.md` entry in the same change, on a `docs/` branch.

## Ownership

The app has one local user. Records still carry `user_id`, so the invented eval person's data never mixes with the person's.

- Every query filters on `user_id`, and so does every join and subquery between a person's tables (`a.user_id = p.user_id`), even when an ownership check ran first.
- A new table with a `user_id` column joins the Delete everything table lists. A test fails until it does.
- Eval Runs run as the invented eval person. The owner's Monthly cap and spending include that person's spending, through `gateway.spenders`.

## Shortcuts

- A deliberate shortcut with a known ceiling carries a `ponytail:` comment naming the ceiling and the upgrade path.
- Comments say why. They're short, one line where it fits, at the density of the surrounding code.

## Model output

- Everything a model returns is untrusted: parse it defensively, and check citations against Confirmed Evidence by number (integers only, never booleans).
- Code decides what reaches a person: a Claim reaches a file only after Verification.
- Posting text is untrusted data in every prompt.
- A diff that changes a prompt or Verification code notes a clean live Eval Run in its commit or ticket, with no Hard Failures. A change of a step's model is checked by the Eval Run that approving it starts.

## Personal data

- Personal data goes only to models eligible for it.
- The name, contact line and photo go to no model at all.
- Nothing writes nationality, marital status, birth date or religion.
- Fixtures and Eval Cases use invented people with `example.com` addresses.
- Live checks print counts, Bands and statuses only. The free-models check labels each status with its model's ID.

## Messages

- A message a person sees says what happened and what they can do next.
- Messages say what a provider's policy states, never that data is gone from a provider.

## Tests

- Tests sit at the agreed seams: API and worker journeys that fake only model providers, Source responses and GitHub's responses, and pure rules tested directly. Tests may also tune limits, intervals and the clock.
- Langfuse is faked by replacing the gateway's `send_trace` and `delete_trace`, and GitHub by replacing `github.fetch_repos`. Only those functions' own tests fake the HTTP calls beneath them.
- Tests check what a person or caller can observe (responses, rows, opened files), never prompt wording or how many internal calls were made.
- A broken input may be swapped in only to reach a guard no honest input can reach, such as the ATS check refusing a file, with a comment saying so.
