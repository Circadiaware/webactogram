# WebActogram
[![PyPI-Status][1]][2] [![PyPI-Versions][3]][2] [![PyPi-License][4]][2] [![PyPI-Downloads][5]][2]

🌐🏃Use your browser's history as a novel instantaneous mass screening tool for 🌙🛌sleep patterns & maybe disorders!

<img src="actograms/example_actogram_horizontal_2024-01-20.png" alt="image" width="50%" height="auto" />

## Install & Quickstart

### Install with a precompiled binary

This is the easiest way to install if you don't use Python.

Precompiled binaries are available for Windows 64-bits (MacOS and Linux in the future too).

To download, just get the .exe file of the [latest release](https://github.com/Circadiaware/webactogram/releases/latest).

Note: if you cannot find the .exe download on your computer, make sure that you explicitly accepted the download in your browser (eg, Chrome), as it may block it for safety and require you to go to the browser's downloads tab and accept manually the download (there is absolutely no risk, but if you are paranoid you can use the Python module instead, it's the exact same software).

Then just double-click on `webactogram_vX.Y.Z.exe`, it will autogenerate the actogram and then show it in a pop-up window.

On Windows, you may need to manually pass the Windows Defender SmartScreen like this:

![](res/windows_defender_smartscreen.png)

### Install using Python

First you need a modern Python 3 interpreter (Python > 3.7), such as [Miniconda3](https://docs.conda.io/en/latest/miniconda.html#latest-miniconda-installer-links).

Then, install WebActogram with:

```pip install webactogram```

To generate an actogram and display it, type the following command in a terminal (or `cmd` or PowerShell on Windows):

```webactogram```

Note: First, you need to `cd` in a folder with write permission (so that the actogram image can be saved in a subfolder).

This will create a folder `actograms` in the current folder, and add inside a picture with the latest actogram and a csv file with all the browsers activities recorded.

More options, such as the sampling frequency (and hence granularity of the actogram and its patterns) can be shown with:

```webactogram --help```

## Digital actogram (personal edition)

The new offline digital actogram application is launched with `webactogram-gui` after installation (or `python -m webactogram.digital` from a source checkout). It opens a loopback-only graphical interface styled from the reviewed personal R1a design, with deliberate per-source opt-in, pause and stop, retrospective timestamp-only acquisition, an immutable local SQLite store that keeps all eligible history, refresh, bin inspection, 24-hour and 48-hour views, date filters and full-history JSON/CSV exports.

Only timestamps and allowlisted provenance fields are read from personal, sole-user browser history files with narrow read-only queries; titles, URLs, page content, application names, keys and cursor positions are never selected, stored, logged or exported. Shared or family device histories are refused because they cannot be attributed to one person. Source opt-in requires a locally recorded sole-user attestation, so a raw request cannot enable collection without passing onboarding.

Timestamp-only live sampling is also available: each live source has a configurable polling cadence and explicit input-recency window, sampled from the page while it is open or from the foreground `webactogram-collect` command. Windows uses GetLastInputInfo recency without hooks or key content; Linux reports real unavailability when the session exposes no portable input-recency API; the macOS ioreg fallback is capability-qualified and has not been verified on a real Mac. Direct input, monitored quiet, unavailable and indirect history remain distinct visible states and are shown on the sampling tape with explicit gaps. Samples are compressed only as exact consecutive equal runs and old cadence or offset values are preserved. Sampling stops when paused, stopped, closed or OS-suspended; those periods remain gaps and are never treated as quiet. A background launcher is not installed automatically.

Explicit local-first pairing and synchronization are available between two WebActogram instances. Default launch binds only 127.0.0.1 and uses loopback HTTP with a short-lived single-use 16-character invite code shown as a locally generated offline QR and manual URL plus code. For another device on the same trusted local network, the user can explicitly enable session-only local-network sharing on one discovered private interface: the interface shows the active `wa-lan://` LAN URL, a visible active badge, expiry countdown, firewall guidance and a Stop sharing control that immediately closes the listener; no firewall rule is changed and the listener never opens on launch. LAN connections use ephemeral X25519 handshakes authenticated by the stored invite verifier or pair token, then ChaCha20 + HMAC-SHA256 authenticated encryption for all requests and responses; plaintext observation payloads, short codes and pair tokens are never sent over the LAN socket, and no external CA, internet dependency, hard-coded private key or downloaded crypto dependency is used. Unpaired, wrong-code, malformed, stale and replayed requests are rejected; invite codes are stored hashed and pairing credentials stay out of status and observation exports. Offline peers retain all local data and reconcile idempotently on reconnect. Same-bin events from different devices keep per-device provenance and are never labeled simultaneous.

Personal and participant editions are separate generated artifacts built from shared sources, not a runtime toggle. The participant artifact physically omits personal-only interpretation, screening and research text and stale research CSS while keeping the observation graph, pairing/sync, sampling tape and local JSON/CSV/SVG/PNG exports. Current-view graph exports are standalone SVG and PNG files with no scripts or external references; JSON/CSV observation exports always include full stored history regardless of the current range.

A standalone Windows package can be built offline with an installed PyInstaller using `python packaging/build_windows.py`, producing `WebActogramDigital.exe` that launches the real local GUI.

Native mobile progress lives under `mobile/`: a framework-only Android Java/WebView client using persistent on-device SQLite timestamp storage, sole-user attestation, optional Android Usage Access `USER_INTERACTION` sparse indirect history (projected to timestamps only before persistence, no background service, no 28-day cutoff), graph bins, inspection and local JSON/CSV/SVG/PNG exports, built offline into separate signed debug personal and participant APKs with installed JDK/Android build tools and no Gradle downloads. Both APKs were installed and exercised on a fresh isolated Android 14 emulator from the preinstalled system image (offline WebView onboarding/attestation persistence, Usage Access settings intent and query call, synthetic-store graph/inspection/exports, token-free participant UI); actual OS USER_INTERACTION event ingestion from fresh emulator input was not observed. The iOS Swift/WKWebView source project defines separate personal/participant XcodeGen targets, schemes and build-phase asset verification, with foreground-only in-app timestamps, corrupt-store quarantine/fail-closed behavior and honest device-wide capture limits; it remains uncompiled and unverified because no Xcode/Swift toolchain exists on Windows. The mobile builds are standalone offline with explicit session-only encrypted `wa-lan://` LAN pairing/sync; the accepted 26-check synthetic E2E ran on Phase B tip `19260e0` (Android joining a desktop invite) before Phase A copy/docs/build-only changes, and see `mobile/README.md` for architecture, build commands, release-signing path and exact verification limits.

Android and iOS native mobile editions now exist under `mobile/` with separate personal/participant builds and explicit encrypted LAN pairing/sync; the accepted 26-check synthetic E2E covers Android joining a desktop invite. Remaining limits: the iOS Swift target is uncompiled and unverified on this Windows host, no camera QR scanner is implemented, no background/automatic sync or cloud service exists, real Android Usage Access OS event ingestion is unverified, and desktop-joining-Android/reverse pairing or independent two-host physical LAN/firewall traversal are unverified; optional personal-only research/screening layers remain later separate milestones. See `docs/plans/digital-actogram-implementation.md` for the full queue and contracts. The legacy `webactogram` command-line interface described below remains available unchanged as a separate path.

## Description
WebActogram is a tool that generates an activity graph, called an online actogram, from web browsers history files. It supports various browsers including Google Chrome, Mozilla Firefox and Safari history files (full list of supported browsers [here](https://browser-history.readthedocs.io/en/latest/browsers.html)).

To screen sleep-wake patterns and disorders, all sleep screening tools require that the user either manually record a sleep diary or wears an actigraphic device or participate in an even more cumbersome constant routine study with melatonin sampling under always dark conditions.

The main limitations of these approaches are:

1. the upfront cost (in money and/or time), as there needs to be a suspicion of a sleep disorder to request such data from a subject or medical tests (especially melatonin sampling),
2. there is a big latency between the time the user first suspects they may have a sleep disorder and the time they have enough data to get diagnosed, as it takes weeks or even months of rigorously acquired data by a very compliant subject for the sleep clinician to then be able to interpret if there is any potential sleep disorder.

Both of these issues make current sleep disorders diagnostic procedures very poor screening procedures, as the hurdles to get enough data to assess whether there is any sleep disorder at all is just too high for most people and is likely causing a big dropout rate. [Behavioral scales are also unfit for circadian rhythm disorders diagnosis](https://pubmed.ncbi.nlm.nih.gov/18041481/).

The web actogram is the first tool that can provide an instantaneous estimation of the user’s sleep-wake pattern, aka actogram, by being a pseudo-actigraphic tool that infers an actogram from the browser’s history. This could allow for mass screening of sleep-wake patterns and disorders via the simple and fast installation of an app.

Multiple web browsers are supported, and the histories of all supported browsers will be merged automatically, and include all profiles installed in all browsers.

Example plots: horizontal (landscape) mode:
![](actograms/example_actogram_horizontal_2022-03-31.png)

Vertical (portrait) mode:
![](actograms/example_actogram_vertical_2022-01-25.png)

The limitations are however as follows:

* The sleep patterns - the main measure of interest - are only very indirectly estimated, as this tool is estimating the wakefulness pattern, and even that is only partially covered since this tool analyzes internet desktop browsers histories (not whole computer usage history nor mobile nor user's activity the whole day).
* The web actogram reliability depends on whether the user is an avid user of web browsers: they must use their web browsers on an almost daily basis. They do not need to use their browser all the time however, but they need to use it regularly, so that we can estimate their wakefulness period. So regularity is necessary, not quantity. But even if quantity is not necessary, the more avid use of browsers, the more datapoints and the more reliable the estimate will be.
* The user must primarily use a web browser on a computer (not on a smartphone - this will be implemented in the future).
* The more data over a longer period, the more precisely and robust the pattern will appear.
* If there are multiple users on the same desktop computer, the result will be unreliable, as the tool will currently merge all profiles histories data in one and hence merge the usage data from different users.

How the actogram is plotted was inspired by [this UCSD tutorial](https://ccb.ucsd.edu/the-bioclock-studio/education-resources/basics/part2.html) and [this scientific paper](https://doi.org/10.1186/1741-7007-8-93).

## Usage
Plots are generated from the command line by typing the following command:

```bash
webactogram
```

Plots are saved in a new sub-folder called `actograms` in the current working directory, with the date in the PNG filename (`actogram_horizontal_<YYYY-MM-DD>.png`) and a CSV file of the browser visits (`visits.csv`). The actogram is also displayed in a window after generation.

The command line options are listed by `webactogram --help` and documented here:

- `--freq <str>`: frequency (granularity) of the binned online/offline periods; default `'15min'` (15 minutes), and legacy aliases such as `'15T'` are still accepted, for example `--freq '30min'`.
- `--start <str>`: initial date to plot from, as an ISO date string; default `'2021-08-01'`, for example `--start '2022-01-01'`. The special value `'available'` sets the start date to `2000-01-01`.
- `--end <str>`: end date of the actogram, as an ISO date `YYYY-MM-DD`, inclusive through the end of the requested day; default is yesterday at the end of the day, for example `--end '2022-02-01'`.
- `--hourly_blur <int>`: median filtering between binned time periods; default `0` (off), for example `--hourly_blur 5`.
- `--daily_blur <int>`: median filtering between days; default `0` (off), for example `--daily_blur 3`.
- `--normalize <int>`: normalizes search frequency against the maximum, then applies a binary mask (plot shows periods with some search history versus none); default `True` (on), pass `--normalize 0` to disable or `--normalize 1` to enable.
- `--printer_friendly`: shows activity in black on white (printer friendly); default `False`, enable with `--printer_friendly` (this option takes no value).
- `--png`: saves the actogram as a PNG; default `True`.
- `--csv`: saves the browser visits as a CSV; default `True`.
- `--show`: shows the actogram in a window after generation; default `True`.
- `--landscape`: horizontal orientation (otherwise vertical); default `True`.
- `--legacy`: uses the old internal method to import browser histories instead of the external `browser-history` module (which supports more browsers and imports all profiles); default `False`, enable with `--legacy` (this option takes no value).

**Current limitation:** `--png`, `--csv`, `--show` and `--landscape` are `store_true` options with a default of `True` in the current CLI implementation. They are therefore effectively always enabled: passing them changes nothing and there is no command-line way to disable them. In particular, PNG and CSV export, the display window and horizontal orientation are always on.

Examples:

```bash
webactogram --freq '15min' --daily_blur 3 --start '2020-01-01'
webactogram --freq '30min' --printer_friendly
webactogram --start '2022-01-01' --end '2022-02-01' --hourly_blur 5 --legacy
```

## Privacy statement

The only data that is extracted from your browsers usage is the datetime of visited pages from the browsers histories. The URLs are not extracted, nor any other information than datetimes. No data is ever leaving your computer.

## Authors

This tool is a fork from the excellent [online_actogram](https://github.com/barrettfdavis/online_actogram) script by Barrett F. Davis who conceived both the idea and the first implementation initially released in [July 2020](https://web.archive.org/web/20221127100155/https://www.reddit.com/r/N24/comments/hxve2w/dont_delete_your_browser_history/).

Since then, it is maintained by Stephen Karl Larroque and the Circadiaware Collective.

Lots of awesome contributors made awesome contributions to further improve this software, we cannot thank them enough!

[![Contributors][6]][7]

For a list of all contributors, please see [the GitHub Contributors graph](https://github.com/circadiaware/webactogram/graphs/contributors) and the [commits history](https://github.com/circadiaware/webactogram/commits/master).

## License

MIT Public License.

## Similar projects

Another project, inspired by this one, was written in Javascript using D3, but it cannot fetch browser's history, it can only plot from an already extracted browser’s history: [Tylian's D3 Browser's History](https://web.archive.org/web/20221207124930/https://tylian.net/d3/history.html).
How to generate the history.txt file ([source](https://www.reddit.com/r/N24/comments/hxve2w/comment/g30ve2y/?utm_source=share&utm_medium=web2x&context=3)): ```It's a dump of the timestamp column with some manual processing to divide every entry by 1000, since Firefox stores them as a nanosecond epoch for some reason..```

[1]: https://img.shields.io/pypi/v/webactogram.svg
[2]: https://pypi.org/project/webactogram
[3]: https://img.shields.io/pypi/pyversions/webactogram.svg?logo=python&logoColor=white
[4]: https://img.shields.io/pypi/l/webactogram.svg
[5]: https://img.shields.io/pypi/dm/webactogram.svg?label=pypi%20downloads&logo=python&logoColor=white
[6]: https://contrib.rocks/image?repo=circadiaware/webactogram
[7]: https://github.com/circadiaware/webactogram/graphs/contributors
