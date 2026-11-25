# HomeCloud — Photo Service

> I stopped trusting Google Photos with my memories. So I built my own.

A self-hosted photo backup service running on a home Linux desktop, accessible from anywhere on my [Tailscale](https://tailscale.com) network — no open ports, no cloud dependency, no subscription. This is the first service in a series I'm building to replace cloud products I rely on with tools I understand and control.

---

## What it does

| Feature | Detail |
|---|---|
| **Upload** | From any browser on the tailnet, or via iOS Shortcuts with Tailscale (Wi-Fi not required) |
| **Deduplication** | SHA-256 hash on ingest — the same photo uploaded twice is stored once |
| **Fast uploads** | File saved immediately; thumbnail generation and EXIF extraction run in the background |
| **Gallery** | Browse all stored photos; items show a placeholder while processing, then display a proper thumbnail |
| **Metadata** | Date taken and GPS extracted from EXIF; sort and filter by file type, date, and location (roadmap) |
| **Configurable storage** | One variable in `config.py` points the whole service at a different path — swap in an external drive without touching any other code |

---

## Why I built this

Google Photos compresses originals, runs machine learning on your library, and holds your data inside a service you don't control. I wanted my photos stored at full resolution on hardware I own, accessible only to me over an authenticated network — and I wanted to understand how to build such a system from scratch.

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

- Python 3.13+
- [Tailscale](https://tailscale.com) installed and running on the desktop
- Your Tailscale IP: `tailscale ip -4`

### 1. Configure

```bash
cp photo_service/config.example.py photo_service/config.py
```

Edit `photo_service/config.py`:

```python
BIND_HOST   = "100.x.x.x"                        # tailscale ip -4
STORAGE_PATH = "/home/you/photos"                 # absolute path; create it first
DB_PATH      = "/home/you/photos/photo_service.db"
```

> `config.py` is listed in `.gitignore` and is never committed.

### 2. Install and run

```bash
pip install -r requirements.txt
python -m photo_service.main
```

The service starts on port 8000 at your Tailscale IP. Open `http://<BIND_HOST>:8000/gallery` from any device on the tailnet.

### 3. Start on boot (systemd)

Edit `systemd/photo-service.service` and set `WorkingDirectory` to the absolute path of this repo, then:

```bash
sudo cp systemd/photo-service.service /etc/systemd/system/
sudo systemctl enable --now photo-service
```

See [`docs/tailscale-setup-and-firewalld-troubleshooting.md`](docs/tailscale-setup-and-firewalld-troubleshooting.md) for firewall configuration on Pop!\_OS with firewalld.

---

## iOS Shortcuts

Coming in the next story — an iOS Shortcut that uploads photos directly from the camera roll using the `/upload` endpoint, working over Tailscale with Wi-Fi off.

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

## Roadmap — HomeCloud series

This service is the first in a series. The goal is to replace the cloud products I actually use with self-hosted alternatives I understand end to end.

| Service | Status |
|---|---|
| **Photo backup** (this repo) | 🔧 In progress |
| Facial recognition — local ML, no cloud API | Planned |
| Sort / filter by date, location, file type | Planned |
| Additional HomeCloud services | Planned |

---

## License

MIT
