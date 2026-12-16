# Séparation Laghouat / Aflou

Local web app that reads the agency database (DBF, Excel or CSV), finds the real commune of every record by
cross-checking the **code commune** against the **address text**, and splits the file into **Wilaya d'Aflou**,
**Wilaya de Laghouat**, **À vérifier** and **Hors wilaya** — with the same DBF structure and encoding as the original.

Everything runs on your computer (`127.0.0.1`). The original file is never modified.

## Start

**Windows:** double-click `run.bat`. First launch creates a private Python environment and installs the
packages (needs internet once, Python 3.10+ from python.org with "Add to PATH" ticked). The browser opens on
http://127.0.0.1:8000.

**Linux / macOS:** `./run.sh`

To try it without real data: `python exemples/make_sample.py` creates `exemples/exemple_pensions.dbf`
(3,000 fake, deliberately messy records in Arabic + French).

## Server deployment (several verifiers)

On a server, the app runs in **server mode**: login required, two roles.

| Role | Sees |
|---|---|
| **Administrateur** | the full app: import, analysis, keywords, AI/Maps, export, référentiel, settings, accounts |
| **Vérificateur** | only `/verifier.html`: one record at a time (ID, typed code, address, suggestions) and a commune to pick. No names, amounts or other columns, no import/export/settings |

How verification is shared:
- The admin opens a file to verification (*Équipe* tab) and creates accounts, optionally limited to some communes.
- Each verifier receives records nobody else is looking at (10-minute claim); a record decided by a colleague is never decided twice.
- One click can apply a decision to every record with the same address.
- "Je ne sais pas" passes a record without blocking it for colleagues; each verifier can undo their own decisions.
- Every decision is logged (who, when, before/after) and exported in column `VERIF_PAR`. The *Équipe* tab shows progress per verifier.

### Correcting the address

Verifiers (and the administrator, in *Vérification*) can correct the address, not only choose the commune. The
verification screen shows the original address and, below it, an editable **"Adresse à enregistrer dans
l'application"**, pre-filled with the cleaned version, with a live counter against the application's limit (50 by
default, in *Paramètres*). Typing a commune name in it moves that commune to the first proposal. A corrected
address applies to every record with the same address when that box is ticked, goes with the decision on undo,
survives re-analysis, and wins over the automatic fitting in `NV_ADRESSE` and in the WinDev files (set
*Rubrique adresse* in *Export*). The statistics count corrected addresses per verifier.

### Statistics and quality control (*Statistiques* tab)

Quality is measured without an answer key, by **blind double-check**: a share of each verifier's decisions
(10 % by default, set per file) is served again to a *different* verifier, who does not see the first answer.

- Same wilaya → both decisions count as confirmed.
- Different wilaya → the record goes to the administrator (*Vérification → Désaccords*); the arbitration
  decides who was right.

Per verifier the page shows: **quality** (confirmed decisions ÷ checked decisions, either role, shown from 5
checks with its sample size), decisions (+ grouped), checks done, median time per record and share under 3 s,
skips, undos, decisions later corrected by an admin, arbitrations won/lost, agreement with the address / AI /
hint, activity per day, and plain-language alerts (low quality, losing arbitrations, too fast, often corrected,
often contradicting the address). Disagreements never return to the verifiers' queue.

### Install with Docker (recommended)

```
git clone https://github.com/infccna-hash/separation.git && cd separation
docker compose up -d --build
docker compose logs app        # shows the initial admin password (also in data/admin_password.txt)
```

Open `http://<server-ip>:8000`, log in as `admin`, change the password (*Équipe*), then create the verifier
accounts. Data lives in `./data` next to `docker-compose.yml`: back it up.

Without Docker (Linux): `./run-server.sh` (same thing, port 8000).

### Security checklist

- Keep the server on the **agency network only** — this is pensioner data. Do not expose port 8000 to the internet.
- For HTTPS on the intranet, enable the optional Caddy service in `docker-compose.yml` (edit `Caddyfile`) and set
  `SEPARATION_HTTPS=1`.
- Passwords are stored hashed (PBKDF2-SHA256); sessions expire after 12 h; 8 failed logins from one address lock
  it for 10 minutes.
- Delete `data/admin_password.txt` after the first login.
- DeepSeek / Google keys are only visible to admins, masked.
- OpenStreetMap Nominatim: an optional contact address for its usage policy goes in the environment variable
  `SEPARATION_NOMINATIM_CONTACT`, never in the code.

On the laptop (`run.bat` / `run.sh`) nothing changes: local mode, no login, listening on 127.0.0.1 only.

### Système tab: how the app is running

For the administrator. It shows how the app runs inside, not the work done (that is *Statistiques*):

- **Alerts**: server errors, slow calls, a workstation on a slow network, low disk space, the initial
  password file still present, HTTPS off.
- **Speed from this workstation** (*Tester le réseau*): round trip, server time and network throughput,
  measured from the browser. Run it on the workstation that feels slow. It tells a network problem
  (cable, Wi-Fi, switch) from a server problem.
- **Active workstations**: every browser measures its own requests and the server's share of each one.
  The remainder is network time, shown per person and per IP.
- **Requests**: per call, the count, median, 95th percentile, maximum and errors for the last hour, plus
  requests in progress and requests that took over a second.
- **Detection logic** (per file): each signal (typed code, commune read in the address, keyword, post office,
  AI, geolocation) compared with what people decided. It also lists keywords that verifiers keep contradicting,
  shows the self-test (every commune name must still be recognised, which catches a keyword that takes over a
  name), the addresses blocking the most records, and how confident the automatic decisions are.
- **Long tasks** (analysis, export, AI, geolocation) with duration and rows per second; **outside services**
  (DeepSeek, Google, OpenStreetMap) with response times and their last failure.
- **Errors** with their technical trace (click a row), kept across restarts.
- **Server and database**: code version (git commit or code fingerprint), memory, database and journal size,
  free disk. *Tester la vitesse du disque* measures database writes. Slow writes usually mean Docker on Windows
  with `./data` shared from Windows; use a Docker volume or run without Docker. *Optimiser la base*
  checkpoints the journal, refreshes the statistics SQLite uses to plan queries and, optionally, compacts the file.

Browsers send only two numbers per request (total time, server time). Nothing about the records leaves
the server.

## Workflow

1. **Fichier** — drop the DBF/Excel. Columns are guessed (code commune, address, ID); check them, then *Lancer l'analyse*.
2. **Résultats** — counts per new wilaya, per status, per commune.
3. **Mots-clés & apprentissage** — the app learns neighbourhoods / douars / cités that your confirmed records
   always place in the same commune (e.g. *Hai Rahmania → Aflou*). Tick, add, re-run. You can also type your own
   keywords (Arabic or French) and test any address live.
4. **DeepSeek** and the **map** (OpenStreetMap by default, or Google Maps — optional, *Résultats* tab) — suggestions for the remaining hard cases.
5. **Vérification** — accept a suggestion in one click, pick the commune, or bulk-assign.
6. **Export** — `*_AFLOU.dbf/.xlsx`, `*_LAGHOUAT…`, `*_A_VERIFIER…`, `*_AUTRE…`, a report workbook and a zip.

New columns added to every output: `NV_WILAYA, NV_CODE, NV_COMMUN, NV_CODOFF` (new code, e.g. 5901), `NV_DAIRA, STATUT, DECIDE_PAR, CONFIANCE`.
Re-running the analysis keeps every manual / AI / Maps decision.

## Hint columns (big time-saver)

In *Fichier*, tick any extra column that follows where people live: paying post office, bank agency, CCP
centre… The app learns, from the records where code and address already agree, which value always goes with
one wilaya (and often one commune), then uses it to:

- settle records that are unknown or in conflict (status `INDICE`);
- catch default-code errors: code 0301 typed, but the post office says Aflou → sent to review instead of
  silently filed in Laghouat.

Values shared by both wilayas are ignored automatically. The learned values are listed in
*Mots-clés & apprentissage → Indices appris*. On the sample file (simulated post office column), the review list
went from 157 to 9 rows and wrong-wilaya errors from 6 to 2; real gains depend on your column.

## Faster review

- Review rows are sorted by how many share the same address; one decision can apply to all of them
  (*+ adresses identiques*, on by default).
- DeepSeek is called once per distinct address, not once per row.
- Export adds `*_CORRECTIONS.xlsx`: every record whose code must change in the source database
  (ID, typed code, corrected code, new 59xx code, commune, reason).

## Sending the corrections back to the WinDev application

The database was exported from a WinDev application, so the export also produces, in *Export → Renvoyer les
corrections vers l'application WinDev*:

| File | Use |
|---|---|
| `*_WINDEV_corrections.csv` | `CLE;ANCIEN_CODE;NOUVEAU_CODE;CODE_COMMUNE_59;WILAYA;CODE_WILAYA` — one line per record to fix |
| `*_WINDEV_corrections.sql` | one `UPDATE` per record, for the HFSQL Control Center or WDSQL |
| `*_WINDEV_procedure.txt` | WLanguage procedure applying the CSV (`HLitRecherchePremier` … `hIdentique`, `HModifie`) in a transaction, with a log |

**Field sizes.** The application's address item holds 50 characters and its city (VILLE) item 15 (both
adjustable). Every export adds `NV_ADRESSE` and `NV_VILLE` at those sizes, and the WinDev files write them when the
address / city items are named. The address is fitted step by step, stopping as soon as it fits: remove the
wilaya mention when it is wrong (an Aflou record saying "wilaya de Laghouat"); if too long, remove any wilaya /
daïra mention, then the commune name (it is in VILLE), then abbreviate common words (LOGEMENTS → LOGTS…); as a last
resort cut at the last whole word and list the record in the report (sheet *Adresses coupées*) for a human to
check. An address is never left empty. The city is the spelling the application already uses most for that
commune when the file has a city column, otherwise the short name from *Référentiel* (15 characters max,
e.g. `BENACER BCHOHRA`, `GUELTAT S SAAD`).

Settings: data file (table) name, key item (unique identifier, default the ID column), commune code item (default
the code column), optional wilaya item, and the value to write: the corrected code (03xx) or the new code (59xx for
Aflou). Every update is guarded by the code as exported: running it twice changes nothing, and a record changed
in the application since the export is left alone and logged. Records whose key is empty or duplicated are left
out and counted. **Back up the database and test on a copy first**; the procedure is a template for the WinDev
developer to check against the application's analysis.

## How a record is decided

| Status | Meaning | Goes to |
|---|---|---|
| CONFIRME | code and address name the same commune | its wilaya |
| CODE_SEUL | valid code, address names no commune | its wilaya |
| MEME_WILAYA | code ≠ address but both in the same new wilaya | that wilaya (NV_CODE follows the typed code) |
| ADRESSE_SEULE | no/invalid code, commune read from the address | its wilaya (review if unsure) |
| CONFLIT | code and address point to different wilayas | À vérifier |
| INCONNU | nothing usable | À vérifier |
| HORS_WILAYA | code of another wilaya (e.g. 17xx) and no local commune in the address | Hors wilaya |
| INDICE | settled by a learned hint column | its wilaya |

A code of another wilaya whose address names a Laghouat/Aflou commune becomes CONFLIT. A keyword that
contradicts the typed code across wilayas also gives CONFLIT (flagged, not silently overridden) — a wave of
CONFLITs after adding keywords usually means one keyword is wrong.

The address reader handles French/Arabic, missing accents, `أ/ا`, `ة/ه`, glued words (`Ainsidiali`), typos
(`Afflou`, `Sebguague`), abbreviations (`O. Mzi`, `Si`, `Hdj`), and knows that *Laghouat* / *Aflou* written after
"wilaya", "daïra" or next to another commune is the wilaya, not the commune.

## Settings

- **Référentiel**: the 24 communes (law 26-06 of 4 April 2026: 12 go to Aflou, wilaya 59), with daïras and
  the new codes 5901–5912 as provided by the agency — check them against the Journal officiel. Typed 59xx codes
  are recognised. Add spellings, other codes your
  system uses (e.g. a CNR internal code), and the new official codes once published.
- **Paramètres**: DeepSeek key (model `deepseek-flash` by default), and the map service: **OpenStreetMap
  (Nominatim, free, no key — default)** or **Google Maps** (Geocoding API, billing-enabled key).
  Only the row number, the typed code and the address text are sent — never names, pension numbers, NIN or amounts.
  Keys are stored in `data/settings.json`.

## Files

```
app/            backend (FastAPI): matcher.py = detection rules, main.py = API
static/         interface
data/           created at first run: database, uploads, exports, reference.json, settings.json
exemples/       sample data generator
```

Back up `data/` to keep keywords, decisions and settings.
