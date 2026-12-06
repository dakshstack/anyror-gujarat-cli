# AnyRoR harness notes

How the portal works and how `anyror-cli` maps it to commands, following the
CLI-Anything harness phases.

## 1. The "software": what AnyRoR is

`anyror.gujarat.gov.in` is an ASP.NET WebForms site run by Gujarat's Revenue
Department. There is no API. Each page is a single `<form>` that posts back to
itself:

* hidden state: `__VIEWSTATE`, `__VIEWSTATEGENERATOR`, `__EVENTVALIDATION`
  (all must be echoed back on every POST, or the server rejects it);
* dropdowns with `onchange="__doPostBack('ctl00$ContentPlaceHolder1$ddlX','')"`,
  each change is a full POST with `__EVENTTARGET` set to the control and
  returns the page with the next dropdown filled;
* a captcha image embedded as `data:image/png;base64,...`
  (`ContentPlaceHolder1_i_captcha_1`), typed into `txt_captcha_1`;
* the final "Get Record Detail" button `btnGo`.

### Rural page (`LandRecordRural.aspx`)

```
drpLandRecord (service) -> ddlDistrict -> ddlTaluka -> ddlVillage
                        -> service-specific controls (ddlSurveyNo, khata, entry, year/month, owner ...)
                        -> captcha -> btnGo
```

`drpLandRecord` option values (October 2026):

| value | service |
|---|---|
| 1 | VF-7 survey no details |
| 2 | VF-8A khata details |
| 3 | VF-6 entry details |
| 4 | 135-D notice |
| 5 | new survey no from old (promulgated village) |
| 6 | old scanned VF-6 |
| 7 | entry list by month-year |
| 8 | integrated survey no details |
| 9 | revenue case details |
| 10 | khata by owner name |
| 11 | old scanned VF-7/12 |
| 13 | e-Chavdi |
| 15 | closed survey no (NA order) |
| 16 | owner details in other language |

Results come back in three shapes, all handled: rendered into the same page
(labels and GridViews), behind a redirect (for example
`Information_pages/InfoSurveyNoDetail.aspx` for the integrated view), or as a
paged GridView whose pages are more postbacks (`__EVENTARGUMENT=Page$N`).

Survey numbers in `ddlSurveyNo` mix Latin and Gujarati digits and spell paiki
(sub-division) inconsistently: `221/p૧`, `24p૧`, `48/p૪`, `1300/p૧/p૧`. The CLI
normalises both sides before comparing.

### Operational constraints

* **Indian IPs only.** Other IPs are reset during the TLS handshake
  (`geo_blocked`).
* **Firewall.** Too many requests, or browser automation, get a "Web Page
  Blocked / Attack ID" page and then an IP block. The CLI uses plain HTTP, paces
  requests machine-wide, and never retries a block (`waf_blocked`).
* **Maintenance.** Daily around 14:00–14:30 IST (`maintenance_window`).
* **Captcha** on every lookup.

## 2. Architecture

```
cli_anything/anyror/
├── anyror_cli.py      Click CLI + REPL, JSON envelope, exit codes
├── core/
│   ├── config.py      env/flags -> Config
│   ├── client.py      requests session: proxy, pacing (flock), WAF/geo-block detection
│   ├── webforms.py    Page: hidden fields, controls, captcha, alerts, pager, redirects
│   ├── engine.py      FormWalker (generic postback driver), rural walk, submit/pagination
│   ├── services.py    service catalogue + guards against option renumbering
│   ├── locations.py   districts (static) + fuzzy taluka/village resolution
│   ├── directory.py   live taluka/village lists with a 30-day cache
│   ├── text.py        Gujarati digits, transliteration, name/survey normalisation
│   ├── results.py     result page -> fields / tables / links / text
│   ├── sessions.py    pending captcha sessions (locked JSON files)
│   └── captcha.py     agent / prompt / command strategies
├── skills/SKILL.md    packaged copy of the agent skill
└── tests/             TEST.md, unit, E2E against fake_portal.py, opt-in live tests
```

### Key decisions

* **Discover, don't hard-code.** After the location cascade, the engine lists the
  visible controls the service added and fills them from the user's
  `--survey/--khata/...` flags by matching control ids and labels
  (`PARAM_HINTS`), or from explicit `--field ID=VALUE`. A control nobody filled
  yields `input_required` with its options, which gives the agent the
  information it needs for the next call.
* **Guards over trust.** A service is selected by its option value only if the
  option text still matches the service; otherwise it is located by text, or the
  command fails with `layout_changed`.
* **Two-step captcha.** The cookies, the last page and the chosen values are
  saved, so `submit` can finish in another process. A wrong answer keeps the
  session (the portal keeps selections in ViewState and serves a new captcha).
* **Plain text for models.** Besides `fields` and `tables`, every result carries
  `text`, the visible result text line by line, which survives layout changes
  better than any parser.

## 3. Extending

* New rural service on the portal: add a `Service` with its option `code` and a
  `match` regex in `core/services.py`; if it needs a new kind of input, add a
  hint to `PARAM_HINTS` and a flag in `param_options`.
* A new page: try `anyror form inspect --page <path>` first. If it is a
  cascade + captcha + button form, `form fetch` already works.
