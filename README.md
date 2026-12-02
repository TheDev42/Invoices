# Invoices

A small self-hosted web app for writing invoices and downloading them as PDFs.
It has three separate sections, each with its own numbering, settings and list
of past invoices:

| Section | For | Extra charge |
|---|---|---|
| **Hire** | Equipment rental, with hire start/end dates | Delivery |
| **Sales** | Selling items | Shipping & handling |
| **Work** | Hourly / day-rate work | Travel |

You fill in a form (addresses, items, quantities, prices). All totals are worked
out automatically and the PDF is laid out for you.

## Features

- Separate Hire / Sales / Work sections with their own invoice lists
- Live totals while you type; hours can be typed as `6H 45M`, `6:45` or `6.75`
- Download or preview the PDF of any invoice, past or present
- Pick the next invoice number and reference number for each section
- Editable PDF file name pattern (`{ref}`, `{refnum}`, `{number}`, `{client}`, `{date}`, `{type}`)
  and per-invoice file name / title overrides
- Status (Draft / Sent / Paid / Cancelled - editable list), paid date, due date and overdue flag
- Tags such as *Needs Dispatch*, *Dispatched*, *Returned* - add your own
- Search and filter past invoices; dashboard with outstanding totals and things that need attention
- Duplicate an old invoice to start a new one
- Add invoices made outside the app: drop in the PDF and the number, reference, date,
  client, amounts and item lines are read from it (text PDFs only, not scans). Anything
  it can't read is highlighted for you to fill in. Import a whole folder at once - any
  with missing details are tagged *Needs details*. Adding old invoices never moves the
  next invoice number on.
- Give any invoice your own name and find it with the search box in the sidebar, which
  also searches the text of attached PDFs
- Every label, footer text, default value and logo is editable in Settings
- Each saved invoice keeps a copy of the business details it was made with, so
  changing settings later never alters old invoices (unless you tick the option to update one)
- Password login, one-click database backup

## No personal details in this repo

Business names, addresses, bank details and logos are **not** stored in the code.
They live in a *template file* that you upload through **Settings → Template file**
once the server is running. `example-template.json` shows the format with
placeholder values. Real template files (`*template*.json`), `.env` and the
database are git-ignored.

## Running on the server

Needs Docker with the compose plugin.

```bash
git clone <this repo> invoices && cd invoices
cp .env.example .env
nano .env            # set APP_PASSWORD and SECRET_KEY
docker compose up -d --build
```

Then open `http://<server>:8080`, log in, go to **Settings → Template file** and
upload your template. Tick *"Also use the next invoice numbers from the file"*
the first time so the numbering carries on from your old invoices. Check each
section's settings page (and the *Preview sample PDF* button) afterwards.

To update after pulling new code: `docker compose up -d --build`.

### Data and backups

Everything (invoices + settings) is stored in one SQLite database in the
`invoice-data` Docker volume, so it survives rebuilds. Download a copy any
time from **Settings → Backup**. To restore one:

```bash
docker compose down
docker run --rm -v invoices_invoice-data:/data -v "$PWD":/backup alpine \
  sh -c 'cp /backup/invoices-backup-YYYY-MM-DD.db /data/invoices.db && rm -f /data/invoices.db-wal /data/invoices.db-shm && chown 1000:1000 /data/invoices.db'
docker compose up -d
```

### Internet access

If the site is reachable from outside your network, put it behind a reverse
proxy with HTTPS (Caddy, Nginx Proxy Manager, Traefik, Cloudflare Tunnel...) and
set `SECURE_COOKIES=1` in `.env`. Always keep `APP_PASSWORD` set.

## Dashboard summary

`GET /api/v1/dashboard` is a read-only summary for the network Dashboard: paid / outstanding / overdue totals, this month
and year, each section (hire, sales, work), and lists of overdue, due-soon, unpaid and recently paid invoices. Because the
site has a login, the Dashboard needs a key: set `API_KEY` in `.env` (e.g. `python3 -c "import secrets; print(secrets.token_hex(16))"`),
restart, and type the same key into the Dashboard's *Settings → Apps*. Without `API_KEY`, that address answers only when
`APP_PASSWORD` is empty.

## Formatting in footer and comments

- `**bold**`, `*italic*`, `***bold italic***`, `__underline__`
- A blank line starts a new paragraph
- Start a footer paragraph with `>>` to centre it

## Local development

```bash
python -m venv venv && venv/bin/pip install -r requirements.txt   # Windows: venv\Scripts\pip
DATA_DIR=./data venv/bin/flask --app app.main run --debug
```
