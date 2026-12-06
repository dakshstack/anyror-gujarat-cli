# anyror-gujarat-cli

**An agent-native command line interface for [AnyRoR](https://anyror.gujarat.gov.in/),
Gujarat's public land record portal.** Built for AI models that answer people's
questions about land: every command returns structured JSON, every failure has a
stable error code, and the portal's captcha is handed to the model (or a person)
through a two-step session instead of being "defeated".

Built with the [CLI-Anything](https://github.com/HKUDS/CLI-Anything) harness
methodology (package `cli_anything.anyror`, `SKILL.md`, REPL, JSON output, test plan).

> Not affiliated with the Government of Gujarat or the Revenue Department. AnyRoR
> data shown here is for information; it is not a certified copy. For certified,
> digitally signed records use the portal's official services.

## What it covers

Every option of the portal's **"View Land Record – Rural"** form, plus the generic
form driver for the other pages:

| Service id | Portal service | Input |
|---|---|---|
| `vf7` | VF-7 Survey No Details (7/12) | `--survey` |
| `vf8a` | VF-8A Khata Details | `--khata` |
| `vf6` | VF-6 Entry Details (mutation / hakk patrak) | `--entry` |
| `notice-135d` | 135-D Notice for Mutation | `--entry` |
| `old-to-new-survey` | New Survey No from Old (promulgated villages) | `--old-survey` |
| `old-vf6-scanned` | Old Scanned VF-6 Entry Details | `--entry` |
| `old-vf712-scanned` | Old Scanned VF-7/12 Details | `--survey` |
| `entry-list` | Entry List by Month-Year | `--year --month` |
| `integrated` | Integrated Survey No Details (everything about a survey number) | `--survey` |
| `revenue-case` | Revenue Case Details | discovered |
| `khata-by-owner` | Know Khata by Owner Name | `--owner` |
| `closed-survey` | Closed Survey No Detail (NA order) | discovered |
| `owner-other-language` | Owner Details in Other Language | discovered |
| `e-chavdi` | e-Chavdi | discovered |
| `property-card` | Urban property card (e-Milkat) | `anyror form --page urban` |
| `ror-verify` | Verify a digitally signed RoR | `anyror form --page verify` |

The extra fields a service asks for are **discovered from the live page** rather
than hard-coded, so services marked "discovered" work as soon as you pass the
right `--field` values (see `anyror options`), and portal-side renames of
controls do not break the CLI.

## Install

```bash
git clone https://github.com/dakshstack/anyror-gujarat-cli && cd anyror-gujarat-cli
pip install -e .
# or without cloning:
pip install git+https://github.com/dakshstack/anyror-gujarat-cli
anyror --help            # or: cli-anything-anyror --help
```

Python 3.10+. Dependencies: `click`, `requests`, `beautifulsoup4`, `prompt-toolkit`.

### On an iPhone (a-Shell)

Mobile data and home Wi-Fi in India are accepted by the portal, so the free
[a-Shell](https://holzschu.github.io/a-Shell_iOS/) app works:

```bash
pip install https://github.com/dakshstack/anyror-gujarat-cli/archive/refs/heads/main.zip
anyror --home ~/Documents/anyror fetch vf7 -d Vadodara -t "Vadodara City (West)" \
    -v Sevasi --survey 404 --captcha-mode prompt
```

Captcha images are saved under Files → On My iPhone → a-Shell → anyror → sessions.

### Network: AnyRoR only serves Indian IPs

The portal resets connections from outside India and from most cloud/datacenter
IPs, and its firewall blocks clients that send requests too fast. Run the CLI
from a machine in India, or point it at an Indian (ideally residential) proxy:

```bash
export ANYROR_PROXY="http://user:pass@in-proxy.example.com:443"
anyror doctor            # reports geo_blocked / waf_blocked / reachable
```

The CLI paces requests (≥ 2 s apart across all processes on the machine),
never retries a firewall block page, and refuses to run during the daily
maintenance window (14:00–14:30 IST) unless `--ignore-maintenance` is given.

## Using it (as an AI agent)

Always pass `--json`. A lookup is two calls because of the captcha:

```bash
$ anyror --json fetch vf7 --district Bhavnagar --taluka Sihor --village Sihor --survey "221 paiki 1"
{
  "ok": false,
  "status": "captcha_required",
  "session_id": "4b07bd74",
  "captcha_image": "/home/me/.anyror-cli/sessions/4b07bd74.captcha.1796532822.png",
  "next": "anyror --json submit 4b07bd74 --captcha <TEXT>",
  ...
}
```

Read the image (multimodal models can open the file; add `--inline-captcha` to
get it as base64 in the JSON), or show it to the user, then:

```bash
$ anyror --json submit 4b07bd74 --captcha 7KX2P
{
  "ok": true,
  "status": "success",
  "service": "vf7",
  "location": {"district": {"code": "14", "name": "ભાવનગર"}, "taluka": {...}, "village": {...}},
  "data": {
    "fields":  {"survey_no": "221/p૧", "total_area": "2-12-34 હે.આરે.ચોમી", ...},
    "tables":  [{"headers": ["ક્રમ", "ખાતેદારનું નામ", "નોંધ નંબર"], "rows": [...]}],
    "links":   [...],
    "text":    "221/p૧\n2-12-34 ...\n1 | પટેલ રમેશભાઈ કાનજીભાઈ | 5123 ...",
    "html_path": "/home/me/.anyror-cli/output/vf7-4b07bd74-....html"
  }
}
```

A wrong captcha returns `captcha_required` again with `"captcha_rejected": true`
and a new image **in the same session**. Just submit again.

### Statuses

| `status` | `ok` | Meaning / what to do next |
|---|---|---|
| `success` | true | `data` holds the record |
| `no_record` | true | The portal says there is no such record (`message`) |
| `captcha_required` | false | Read `captcha_image`, run `next` |
| `input_required` | false | The form needs more input; `controls` lists each control with its valid options |
| `error` | false | `error.code`, `error.message`, `error.hint`, `error.retryable` |

Exit code is `0` for every status except `error` (exit `1`).

Error codes: `invalid_input`, `not_found`, `ambiguous`, `network_error`,
`geo_blocked`, `waf_blocked`, `maintenance_window`, `captcha_rejected`,
`session_expired`, `layout_changed`, `portal_error`.

### Finding the right inputs

Names can be given in English or Gujarati, or as portal codes. Matching
handles spelling variants (`Bhavnagar`, `Bhavnagr`, `ભાવનગર`, `14`). Survey
numbers accept ASCII or Gujarati digits and all paiki spellings (`221/p1`,
`221 paiki 1`, `221પૈકી૧`).

```bash
anyror --json districts                                   # offline
anyror --json talukas  -d Bhavnagar                       # live, cached 30 days
anyror --json villages -d Bhavnagar -t Sihor --search akri
anyror --json options  vf7 -d Bhavnagar -t Sihor -v Sihor --search 221   # valid survey numbers
anyror --json service  entry-list                         # what a service needs
```

### More examples

```bash
anyror --json fetch vf8a        -d 14 -t 03 -v 029 --khata 1043
anyror --json fetch vf6         -d Anand -t Borsad -v Davol --entry 5123
anyror --json fetch entry-list  -d Anand -t Borsad -v Davol --year 2024 --month March
anyror --json fetch integrated  -d Surat -t Olpad -v Sayan --survey 45/p1
anyror --json fetch khata-by-owner -d Rajkot -t Gondal -v Moviya --owner "પટેલ"
anyror --json fetch revenue-case -d Rajkot -t Gondal -v Moviya     # -> input_required lists fields
anyror --json fetch revenue-case -d Rajkot -t Gondal -v Moviya --field <CONTROL_ID>=<VALUE>
```

### Other pages (urban property card, RoR verification)

`anyror form` drives any WebForms page on the portal step by step, posting back
after each dropdown just like a browser:

```bash
anyror --json form inspect --page urban
anyror --json form inspect --page urban                                  # lists controls
anyror --json form inspect --page urban --set <FIRST_CONTROL>=Surat      # next dropdown filled
anyror --json form inspect --page urban --set <FIRST_CONTROL>=Surat --set <NEXT_CONTROL>=...
anyror --json form fetch   --page urban --set ... --set ...   # -> captcha_required -> submit
```

`--page` accepts `rural`, `urban`, `verify`, or any path on the portal. Control
names come from `form inspect` output. The urban and verification pages have not
been checked against the live site yet (see "Status" below). If the urban page
moves, set `ANYROR_URBAN_URL`.

### Captcha modes

| `--captcha-mode` | Behaviour |
|---|---|
| `auto` (default) | `command` if a solver is configured, `prompt` on an interactive terminal, else `agent` |
| `agent` | Return `captcha_required`; finish with `anyror submit` |
| `prompt` | Ask on the terminal |
| `command` | Run `--captcha-cmd "my-solver {image}"` (or `ANYROR_CAPTCHA_CMD`); its last stdout line is the answer |

### People-facing use

Without `--json` the output is a readable summary, and `anyror` with no
arguments starts a REPL.

## Configuration

| Variable | Default | |
|---|---|---|
| `ANYROR_PROXY` | – | HTTP(S) proxy for portal traffic |
| `ANYROR_HOME` | `~/.anyror-cli` | sessions, cache, saved result pages |
| `ANYROR_MIN_INTERVAL` | `2` | seconds between requests (machine-wide) |
| `ANYROR_CONNECT_TIMEOUT` / `ANYROR_READ_TIMEOUT` / `ANYROR_SUBMIT_TIMEOUT` | `30` / `60` / `180` | seconds |
| `ANYROR_SESSION_TTL` | `900` | seconds a captcha session stays usable |
| `ANYROR_CAPTCHA_CMD` | – | external captcha solver command |
| `ANYROR_BASE_URL` | `https://anyror.gujarat.gov.in/` | override (tests use a local fake portal) |
| `ANYROR_URBAN_URL` | `<base>/emilkat/GeneralReport_IDB.aspx` | urban property card page |
| `ANYROR_IGNORE_MAINTENANCE` | – | `1` to skip the 14:00–14:30 IST guard |

## Status

* Rural services: control names, option codes and the request sequence follow
  the live portal as captured in October 2026; the response parsing is generic.
  Exercised end to end against a local fake portal; the read-only live checks
  (`ANYROR_LIVE=1`) need an Indian IP.
* Services marked "discovered", the urban property card and RoR verification:
  form layouts not yet captured from the live site. They run through the
  adaptive engine (`options`, `--field`, `form inspect`) and need a live check.

## Responsible use

* Look up records people actually ask about; do not crawl the portal. The pacing
  and no-retry-on-block rules exist to keep the portal usable for everyone.
* Owner names and holdings are personal data. Share them only with people who
  have a legitimate reason to see them.
* Don't automate captcha solving where you aren't permitted to.

## Development

```bash
pip install -e ".[dev]"
pytest                                   # unit + end-to-end against a local fake portal
ANYROR_LIVE=1 pytest -k live             # read-only checks against the real portal (Indian IP)
python -m cli_anything.anyror.tests.fake_portal 8765   # poke the fake portal by hand
```

See [ANYROR.md](ANYROR.md) for how the portal works and how the CLI is built,
and [cli_anything/anyror/tests/TEST.md](cli_anything/anyror/tests/TEST.md) for the test plan.

## License

Apache-2.0. `utils/repl_skin.py` is copied from CLI-Anything (Apache-2.0).
