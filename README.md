# HomeCloud — Photo Service

A self-hosted photo backup service running on a home Linux desktop, accessible from anywhere on my [Tailscale](https://tailscale.com) network — no open ports, no cloud dependency, no subscription. This is the first service in a series I'm building to replace cloud products I rely on with tools I understand and control.

---

## What it does

| Feature | Detail |
|---|---|
| **Upload** | From any browser on the tailnet, or via [iOS Shortcut](#ios-shortcut-setup) with Tailscale (Wi-Fi not required) |
| **Deduplication** | SHA-256 hash on ingest — the same photo uploaded twice is stored once |
| **Fast uploads** | File saved immediately; thumbnail generation and EXIF extraction run in the background |
| **Gallery** | Browse all stored photos; items show a placeholder while processing, then display a proper thumbnail |
| **Metadata** | Date taken and GPS extracted from EXIF; sort and filter by file type, date, and location (roadmap) |
| **Configurable storage** | One variable in `config.py` points the whole service at a different path — swap in an external drive without touching any other code |

---

## Why I built this

Google Photos compresses originals, runs machine learning on your library, and holds your data inside a service you don't control. I wanted my photos stored at full resolution on hardware I own, accessible only to me over an authenticated network — and I wanted to understand how to build such a system from scratch.

---

## Product Requirements

### Jobs to be done

- Take a photo on my iPhone and have it backed up somewhere I control, without opening Google Photos.
- Browse backed-up photos from any device on my private network without depending on a third-party service.
- Build something real enough to show: a working service with tests, CI, and a clean public repo.
- Learn FastAPI, systemd service management, and iOS Shortcuts integration through a project I actually use.

### Key user journey

> Out and about, Wi-Fi off, mobile data only. Open the gallery over Tailscale and fire the iOS Shortcut. Photo uploads, is deduplicated if already present, and appears in the gallery.

### Glossary

| Term | Definition |
|---|---|
| **Tailscale** | A mesh VPN that creates a private network across devices without opening inbound ports on the home network |
| **Tailnet** | The set of devices signed into the same Tailscale account |
| **Tailscale address** | The stable private IP (`100.x.x.x`) Tailscale assigns each device; the service binds exclusively to this address |
| **SHA-256 hash** | A fixed-length fingerprint of a file's contents, used to detect duplicates at ingest |
| **Storage path** | The filesystem directory where uploaded files and thumbnails are written; set once in `config.py` |
| **iOS Shortcut** | An automation built in the iOS Shortcuts app that sends an HTTP request; used to trigger an upload without opening a browser |

### Functional requirements

| ID | Requirement | Testable consequence |
|---|---|---|
| FR-1 | Browser upload form | A file submitted via the form appears in storage under its SHA-256-derived filename; response includes hash and stored/skipped status |
| FR-2 | iOS Shortcut upload | A Shortcut configured with the upload URL successfully delivers a file over mobile data with Wi-Fi off |
| FR-3 | SHA-256 deduplication | Uploading the same file twice results in exactly one file on disk; second response indicates duplicate |
| FR-4 | Thumbnail generation and serving | After upload, thumbnail accessible at expected URL; gallery renders thumbnails for every stored photo |
| FR-5 | Gallery view | Navigating to the gallery URL over Tailscale displays all uploaded photos; page loads on iPhone Safari |
| FR-6 | Config-file storage path | Changing `STORAGE_PATH` in `config.py` and restarting causes new uploads to land in the new location |
| FR-7 | Test suite, CI, and README | CI passes on push; README is sufficient for a reader unfamiliar with the project to run it in under five minutes; no secrets in repo or git history |

### Non-goals (v1)

- Native iOS app — no Xcode or Apple Developer account required
- Automatic background sync — no upload without an explicit user action
- Multi-user authentication — access control is Tailscale tailnet membership only
- Face recognition or AI-powered search
- Video streaming — files are stored and listed, not transcoded

### MVP scope

**In scope:** browser upload form, iOS Shortcut, SHA-256 deduplication, thumbnail generation, gallery web page, configurable storage path, systemd boot unit, test suite, GitHub Actions CI, complete README, clean public repo with no secrets.

**Out of scope for v1:** external drive `nofail` mount config, Windows upload client, video streaming, automatic sync.

### Success metrics

| Metric | Target |
|---|---|
| SM-1 | Use this service to back up photos from iPhone at least once a week; stop using Google Photos for new photos taken at home |
| SM-2 | CI passes on every push to `main` |
| SM-3 | A recruiter reading the README can understand what it does, why it exists, and how to run it in under five minutes |

---

## Architecture

### System overview

```mermaid
graph TD
    subgraph Devices["Your devices (Tailscale tailnet)"]
        iPhone["📱 iPhone / iPad\nSafari or iOS Shortcut"]
        Browser["💻 Browser\n(any tailnet device)"]
    end

    subgraph Service["Home Linux desktop — FastAPI service"]
        Upload["POST /upload"]
        Gallery["GET /gallery"]
        Media["GET /media · /thumbnails"]
        Processor["Background processor\n(EXIF + thumbnail)"]
        DB[("SQLite index\nhash · metadata · status")]
    end

    subgraph Storage["Storage (configurable path)"]
        Originals["originals/\n{sha256}.ext"]
        Thumbnails["thumbnails/\n{sha256}.jpg"]
    end

    iPhone -->|"Tailscale (no open ports)"| Upload
    Browser -->|"Tailscale (no open ports)"| Gallery
    Browser -->|"Tailscale (no open ports)"| Media
    Upload --> DB
    Upload --> Originals
    Upload -->|"enqueue"| Processor
    Processor --> DB
    Processor --> Thumbnails
    Gallery --> DB
    Media --> Originals
    Media --> Thumbnails
```

### Upload flow

```mermaid
sequenceDiagram
    participant Client as iPhone / Browser
    participant API as FastAPI
    participant DB as SQLite
    participant Proc as Processor (background)

    Client->>API: POST /upload (photo)
    API->>API: SHA-256 hash
    API->>DB: duplicate check
    alt already stored
        API-->>Client: 200 · stored: false
    else new photo
        API->>API: save to originals/
        API->>DB: INSERT status=pending
        API-->>Client: 200 · stored: true
        Proc->>Proc: extract EXIF (date, GPS)
        Proc->>Proc: generate thumbnail (Pillow)
        Proc->>DB: UPDATE status=ready
    end
```

### Key design decisions

- **Database as queue** — the `status` column (`pending` → `ready`) is the processing queue. No external queue needed.
- **Config is a gitignored Python file** — `config.py` holds the real Tailscale IP and storage path; `config.example.py` is committed with safe placeholder values. No secrets ever reach the repo.
- **Tailscale-only binding** — the service binds exclusively to `config.BIND_HOST` (your Tailscale IP). It is not reachable on the local network or the internet.
- **Plain functions for processing** — `services/processor.py` exports plain Python functions. The router hands them to FastAPI `BackgroundTasks`; tests call them directly without spinning up a server.

---

## Stack

| | Version |
|---|---|
| Python | 3.13 |
| FastAPI | 0.163.0 |
| SQLAlchemy Core | 2.1.6 |
| Pillow | 13.0.0 |
| SQLite | (stdlib) |
| Tailscale | mesh VPN — no open ports |

---

## Setup

### Prerequisites

- Git
- Python 3.13+
- [Tailscale](https://tailscale.com) installed and running on the desktop
- Your Tailscale IP: `tailscale ip -4`

### 1. Clone the repo

```bash
git clone https://github.com/YOUR_USERNAME/YOUR_REPO_NAME.git
cd YOUR_REPO_NAME
```

### 2. Create a storage directory

Pick a location where photos and audio files will be stored — an external drive works well. Create the directory before starting the service:

```bash
mkdir -p /home/you/homecloud
```

### 3. Configure

```bash
cp photo_service/config.example.py photo_service/config.py
```

Edit `photo_service/config.py`:

```python
BIND_HOST    = "100.x.x.x"                         # tailscale ip -4
STORAGE_PATH = "/home/you/homecloud"                # absolute path you created above
DB_PATH      = "/home/you/homecloud/homecloud.db"
```

> `config.py` is listed in `.gitignore` and is never committed.

### 4. Install dependencies and run

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m photo_service
```

The service starts on port 8000 at your Tailscale IP. Open `http://<BIND_HOST>:8000` from any device on the tailnet — you will see the HomeCloud home page with links to Photos and Audio Library.

### 5. Start on boot (systemd — Linux only)

Edit `systemd/photo-service.service` and set `WorkingDirectory` to the absolute path of this repo, then:

```bash
sudo cp systemd/photo-service.service /etc/systemd/system/
sudo systemctl enable --now photo-service
```

See [`docs/tailscale-setup-and-firewalld-troubleshooting.md`](docs/tailscale-setup-and-firewalld-troubleshooting.md) for firewall configuration on Pop!\_OS with firewalld.

---

## iOS Shortcut Setup

An automated backup shortcut that finds photos and videos on your iPhone and uploads any that aren't already stored. Runs on demand — tap it, choose a time window, and it handles the rest. Works over Tailscale with Wi-Fi off.

**How new-only backup works:** every uploaded file is checked against a SHA-256 hash on the server. Files already stored are skipped automatically, so running "Full backup" is always safe — no duplicates are created.

**HEIC format:** iPhones default to HEIC for photos, which doesn't open on most PCs. The shortcut converts photos to JPEG before uploading so originals are always a PC-readable format. Videos are sent as-is (MOV/MP4 open fine on PC).

### Prerequisites

- **Tailscale installed on your iPhone** — download from the App Store, sign in, and make sure it is connected before running the shortcut. The service is only reachable over Tailscale.

### Create the Shortcut

1. Open the **Shortcuts** app on your iPhone and tap **+**.
2. Tap the title field at the top and type **HomeCloud Backup**.

---

**Step 1 — Time window menu**

3. Search for and add **"Choose from Menu"**. Set the prompt to `Back up photos from:`. Add three options (tap **Add new item** for each):
   - `Last 24 hours`
   - `Last week`
   - `Full backup`

**Step 2 — Find photos in each branch**

Inside each menu branch (the app labels them automatically), add a **"Find Photos"** action and then a **"Set Variable"** action:

- **Last 24 hours branch:**
  - **Find Photos** → tap **Add Filter** → choose **Date Taken** → **is in the last** → `1` → **Days**
  - **Set Variable** → name: `SelectedPhotos` → value: Photos

- **Last week branch:**
  - **Find Photos** → tap **Add Filter** → choose **Date Taken** → **is in the last** → `7` → **Days**
  - **Set Variable** → name: `SelectedPhotos` → value: Photos

- **Full backup branch:**
  - **Find Photos** (no filter — tap **X** next to any default filters to remove them; remove the 100-item limit by tapping it and setting it to **All**)
  - **Set Variable** → name: `SelectedPhotos` → value: Photos

4. The menu block ends automatically. All remaining steps go **after** the menu.

---

**Step 3 — Upload loop**

5. Add **"Repeat with Each"** — tap the **Item** field and choose the variable `SelectedPhotos`.

**Inside the loop — image branch:**

6. Add **"If"**. For the condition:
   - Tap `Repeat Item` → tap **Full Details** → scroll to **Photo Media** → tap **Media Type**
   - Set the operator to **is** and the value to **Image**

7. Inside the **If** block, add **"Convert Image"** — set format to **JPEG**, input to **Repeat Item**.

8. Add **"Get Contents of URL"** (still inside the **If** block, after Convert Image):

   | Setting | Value |
   |---|---|
   | URL | `http://YOUR_TAILSCALE_IP:8000/upload` |
   | Method | `POST` |
   | Headers | *(none — leave empty)* |
   | Request Body | `Form` |

   Tap **Add new field** → choose **File**:
   - Key: `files`
   - Value: tap the blue **Choose** button → **Select Variable** → choose **Converted Image**

**Inside the loop — video branch:**

9. The **Otherwise** block appears automatically below End If — move the following two actions inside it (above End If):

10. Add **"Encode Media"** — set input to **Repeat Item**. Leave format and quality at their defaults.

11. Add **"Get Contents of URL"** — same settings as step 8, but:
    - Value: tap the blue **Choose** button → **Select Variable** → choose **Encoded Media**

12. Confirm the structure ends: **End If** → **End Repeat**.

---

**Step 4 — Completion notification**

13. After the loop, add **"Show Notification"** — set the message to the static text: `HomeCloud backup complete`

---

### Run it

Tap the shortcut from the Shortcuts app or add it to your Home Screen. A menu appears each time asking which window to back up — tap your choice and it runs.

For your **first run**, choose **Full backup** to upload your entire camera roll. Duplicates are skipped automatically (photos by hash, videos by filename), so full backup is always safe to run again.

For **daily use**, choose **Last 24 hours**.

### Test with Wi-Fi off

Turn off Wi-Fi (keep Tailscale connected over mobile data). Run the shortcut, then open `http://YOUR_TAILSCALE_IP:8000/gallery` and confirm the new photos appear.

---

## Development

```bash
# Copy example config (uses 127.0.0.1 — safe for tests)
cp photo_service/config.example.py photo_service/config.py

pip install -r requirements.txt
pytest
```

Tests use an in-memory SQLite database and a temporary directory — no real storage or Tailscale connection needed. CI runs the same steps on every push via GitHub Actions.

---

## Audio Library

A file-transfer page for music and audiobooks, available at `http://<BIND_HOST>:8000/music` on the same HomeCloud service. No streaming, no playback — purpose-built to move audio files between your PC and phone over Tailscale.

### What it does

| Feature | Detail |
|---|---|
| **Upload** | Drag a file picker on any browser on the tailnet — from PC or phone |
| **Formats** | MP3, M4A, M4B, MP4 (audio-only) |
| **Metadata** | Title, artist/author, album/book, year, and cover art extracted automatically from embedded tags |
| **Music tab** | Browse by artist → album with cover art thumbnails |
| **Audiobooks tab** | Browse by author → book title; M4B files with embedded chapter markers show a chapter list |
| **Deduplication** | SHA-256 content deduplication — the same file uploaded twice is stored once |
| **Download** | Tap any track or book to save it directly to your phone's Files, Apple Books, or music app |
| **Edit metadata** | Fix titles, artist names, or categories after upload |
| **File size limit** | 2 GB per file |

### How to use it

#### Transferring an audiobook (PC → iPhone)

1. Make sure Tailscale is running on both your PC and your iPhone.
2. On your PC, open `http://<BIND_HOST>:8000/music` in a browser.
3. Click **Upload**, pick your M4B (or M4A/MP4) file, and set category to **Audiobook**. The service extracts the title, author, and chapter list automatically.
4. On your iPhone, open the same URL in Safari over Tailscale.
5. Find the book under the **Audiobooks** tab and tap **Download**. Safari will prompt you to save the file — tap **Download** in the confirmation dialog.
6. The file lands in the **Files** app under **Downloads**. From there you can share it directly to **Apple Books** (tap the file → Share → Books) or any other audiobook app that accepts M4B imports.

> Chapter markers embedded in the M4B file are preserved — they will be visible once the book is opened in Apple Books or a compatible app.

#### Transferring music (PC → iPhone)

1. Upload your MP3, M4A, or MP4 file on your PC and set category to **Music**.
2. On your iPhone, open the Music tab and tap **Download** next to the track.
3. The file saves to Files → Downloads. You can then AirDrop it to yourself, open it in a third-party music app, or add it to Apple Music via the Files app.

#### Phone → PC

1. Open `http://<BIND_HOST>:8000/music` on your phone and tap **Upload**.
2. Select the file from the Files app. Set the category and tap **Upload**.
3. On your PC, find the file in the appropriate tab and click **Download**.

#### Fixing metadata after upload

If a file (especially a YouTube download) has messy tags, tap **Edit** next to any track or book to update the title, artist/author, album/book name, year, or category. Changes take effect immediately in the browser view.

### Notes

- **Chapter breaks** are read from M4B metadata — if the file has them, they appear in the chapter list. They are never fabricated.
- **YouTube downloads** (MP3/M4A) are supported. The tags extracted from the file are displayed as-is; use the **Edit** button to clean them up.
- **Cover art** is extracted from the embedded image in the file and shown as a thumbnail. If no image is embedded, no thumbnail is shown.
- **Same file, different filename** — deduplication is based on file contents (SHA-256), not the filename. Uploading the same file twice under different names stores it once.
- For quick one-off transfers where you don't want the file stored permanently, Tailscale's built-in [Taildrop](https://tailscale.com/kb/1106/taildrop) is a simpler option.

