# anyror-cli test plan

## Why a fake portal

AnyRoR only answers Indian IP addresses and its firewall blocks clients that
send too many requests. CI machines and cloud sandboxes are outside India, so
the real portal cannot be the default test backend. `fake_portal.py` is a local
HTTP server that reproduces the parts of the portal this CLI relies on: the
ASP.NET WebForms postback cycle (`__VIEWSTATE`, `__EVENTTARGET`), the cascading
dropdowns with the live control names and record-type codes, the inline base64
captcha, the "Capcha is not matched" alert with a fresh captcha, results shown
in-page, behind a redirect, or in a paged GridView, "No Record Found" alerts,
and the firewall block page.

Tests against the real portal live in `test_live.py` and only run with
`ANYROR_LIVE=1` (from an Indian IP, or with `ANYROR_PROXY` set).

## Inventory

| File | Kind | Planned |
|---|---|---|
| `test_core.py` | unit: text, locations, services, webforms, results, sessions, captcha, client | ~45 |
| `test_full_e2e.py` | CLI subprocess against the fake portal | ~20 |
| `test_live.py` | real portal, opt-in | 3 |

## Unit plan (`test_core.py`)

- **text.py**: Gujarati <-> ASCII digits; transliteration of district names;
  `name_key` equal for "Lakhpat"/"લખપત"; `survey_key` for paiki variants
  ("221/p1" == "221 પૈકી ૧" == "221p૧"), "48/1" != "481".
- **locations.py**: district by code, English, alias, Gujarati; unknown district
  raises `not_found`; near-duplicate names raise `ambiguous`; village resolution
  strips the trailing village code.
- **services.py**: every service has a unique id; aliases resolve; unknown id
  raises; rural codes are unique; the guard regex matches the live option text.
- **webforms.py**: hidden fields, selects with autopostback detection, hidden
  controls skipped, captcha from data URI, captcha input name, alerts, captcha
  rejection and no-record detection, pager targets, WAF page detection, submit
  button choice skips Cancel.
- **results.py**: label spans to fields, GridView headers to row dicts, pager rows
  dropped, cascade form table ignored, visible text, document links.
- **sessions.py**: save/load, expiry, invalid ids rejected, captcha files removed
  on delete, prune.
- **captcha.py**: mode resolution; `command` mode passes the image path and reads
  stdout; failing command raises.
- **client.py**: maintenance window in IST; connection-reset classified as
  `geo_blocked` without a proxy.

## E2E plan (`test_full_e2e.py`)

All through the installed `anyror` command (or `python -m cli_anything.anyror`),
with `ANYROR_BASE_URL` pointing at the fake portal:

1. `--help`, `services`, `service vf7`, `districts` (offline).
2. **7/12 lookup for an agent**: `fetch vf7` with English names and a paiki survey
   number -> `captcha_required` + image file on disk -> wrong answer -> new captcha,
   same session -> right answer -> `success` with owner table, fields, saved HTML.
3. **Integrated record behind a redirect**: result URL is
   `InfoSurveyNoDetail.aspx`, document link extracted.
4. **Monthly entry list with pagination**: rows from both GridView pages merged;
   `--first-page-only` keeps one page.
5. **No record**: `vf8a --khata 999` -> `no_record`.
6. **Missing input**: `vf7` without `--survey` -> `input_required` listing survey options.
7. **Discovery**: `options vf7 --search 221`, `talukas`, `villages --search` (and cache).
8. **Errors**: unknown village -> `not_found` + exit 1; firewall page -> `waf_blocked`;
   expired/unknown session -> error.
9. **Captcha command mode**: `--captcha-cmd` solver finishes in one call.
10. **Generic forms**: `form inspect` walks set-steps; `form fetch` completes.
11. **Sessions**: `sessions list` shows a pending lookup; `sessions rm` removes it.

## Results

```
........................................................................ [ 91%]
....sss                                                                  [100%]
76 passed, 3 skipped in 11.41s
```

Run on Python 3.13, Linux. `test_live.py` was skipped: this machine is outside
India and the real portal resets the connection (`anyror doctor` reports
`geo_blocked`).

Coverage notes:

* The request sequence, control names and service codes follow the live portal
  (October 2026 capture). Result-page parsing is generic (labels, GridViews, text)
  and has been exercised on the fake portal only.
* Not yet checked against the live portal: the extra controls of `revenue-case`,
  `closed-survey`, `owner-other-language`, `e-chavdi`, the scanned-record
  services, the urban property card page and RoR verification.
