---
name: "cli-anything-anyror"
description: "Look up Gujarat land records on AnyRoR (anyror.gujarat.gov.in) with the `anyror` CLI: 7/12 (VF-7), 8A khata, VF-6 mutation entries, 135-D notices, monthly entry lists, integrated survey details, owner-name search, old-to-new survey numbers, revenue cases, scanned old records, urban property cards. Use when someone asks about land, a survey number, khata, 7/12 utara, satbara, mutation/nondh or a property in Gujarat."
---

# AnyRoR land records (Gujarat) — `anyror` CLI

## Prerequisites

* `pip install anyror-cli` (or `pip install -e .` in the repo). Command: `anyror`
  (alias `cli-anything-anyror`).
* The portal only answers **Indian IPs**. Outside India set
  `ANYROR_PROXY=http://user:pass@host:port` (Indian residential proxy).
  `anyror --json doctor` tells you whether the portal is reachable.

## Rules for agents

1. Always pass `--json` (it goes **before** the subcommand: `anyror --json fetch ...`).
2. Branch on `status`, never on message text:
   `success` | `no_record` | `captcha_required` | `input_required` | `error`.
3. On `error`, read `error.code`. **Never loop-retry** `waf_blocked`, `geo_blocked`
   or `maintenance_window`; tell the user instead.
4. Every lookup ends with a captcha. On `captcha_required`, open the PNG at
   `captcha_image` and read its characters (or show it to the user and ask), then
   run `anyror --json submit <session_id> --captcha <TEXT>`. A wrong answer gives
   `captcha_required` again with `captcha_rejected: true` and a new image in the
   **same** session. Sessions expire after ~15 minutes.
   No file access? Add `--inline-captcha` to get `captcha_base64`.
5. On `input_required`, `controls[]` lists each missing control with valid
   `options[]`; call again with the right flag or `--field <id>=<value>`.
6. Don't crawl. Do one lookup per user question; the CLI already spaces requests.
   Owner names are personal data: only share them with someone who asked about
   that land.

## Location inputs

`--district/-d`, `--taluka/-t` and `--village/-v` accept English, Gujarati, or
portal codes, and tolerate spelling variants. If a name is `ambiguous` or
`not_found`, the error lists candidates with codes; retry with the code.

```bash
anyror --json districts                               # 34 districts, offline
anyror --json talukas  -d Bhavnagar                   # cached 30 days
anyror --json villages -d Bhavnagar -t Sihor --search akri
```

## Services (`anyror --json services` for the full list)

| id | gives | needs |
|---|---|---|
| `vf7` | 7/12 (VF-7): owners, area, tenure, rights for a survey number | `--survey` |
| `integrated` | everything about a survey number on one page | `--survey` |
| `vf8a` | all land under a khata | `--khata` |
| `vf6` | one mutation (hakk patrak) entry | `--entry` |
| `notice-135d` | 135-D notice for an entry | `--entry` |
| `entry-list` | all entries in a village for a month | `--year --month` |
| `khata-by-owner` | khata numbers by owner name (type Gujarati) | `--owner` |
| `old-to-new-survey` | new survey numbers after re-survey | `--old-survey` |
| `old-vf712-scanned`, `old-vf6-scanned` | scanned old records (links) | `--survey` / `--entry` |
| `revenue-case`, `closed-survey`, `owner-other-language`, `e-chavdi` | as named | discovered: run once, follow `input_required` |
| `property-card` (urban), `ror-verify` | use `anyror form` | step-by-step `--set` |

Survey numbers: `221`, `221/1`, `221/p1`, `221 paiki 1`, Gujarati digits — all fine.
To see the valid numbers of a village without a captcha:
`anyror --json options vf7 -d .. -t .. -v .. --search 221`.

## Typical session

```bash
anyror --json fetch vf7 -d Bhavnagar -t Sihor -v Sihor --survey "221 paiki 1"
# {"status":"captcha_required","session_id":"4b07bd74","captcha_image":"/.../4b07bd74.captcha....png", ...}
anyror --json submit 4b07bd74 --captcha 7KX2P
# {"status":"success","data":{"fields":{...},"tables":[...],"links":[...],"text":"...","html_path":"..."}}
```

## Reading results

* `data.text`: the visible record text, line by line, with `|` between cells.
  Most robust; quote from it when answering.
* `data.fields`: labelled values (e.g. `survey_no`, `total_area`).
* `data.tables[]`: `headers` and `rows` (dicts keyed by Gujarati headers).
* `data.links[]`: scanned documents / PDFs.
* Records are in Gujarati. Translate for the user when helpful, and keep
  names, numbers and dates exact. Areas are usually in hectare-are-sq.m
  (`હે.આરે.ચોમી`), e.g. `2-12-34` = 2 ha 12 are 34 m².
* This is not a certified copy. For legal use, point the user to the portal's
  digitally signed 7/12 / 8A service.

## Other pages

```bash
anyror --json form inspect --page urban                      # list controls
anyror --json form inspect --page urban --set <control>=<value> ...
anyror --json form fetch   --page urban --set ... --set ...  # then submit
```

## Error codes

`invalid_input`, `not_found`, `ambiguous`, `network_error` (retry once later),
`geo_blocked` (needs an Indian IP / `ANYROR_PROXY`), `waf_blocked` (stop; IP
blocked), `maintenance_window` (14:00–14:30 IST), `captcha_rejected`,
`session_expired` (run `fetch` again), `layout_changed` (portal changed; try
`form inspect`), `portal_error` (portal's own message in `error.message`).
