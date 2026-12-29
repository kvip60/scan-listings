# Scan Listings

A single-user web app for preparing weekly computer advertisements. Scan codes are stable product identifiers. SQLite stores products, templates, drafts, advertisement snapshots, settings and guided publishing progress.

## Run locally

    python3 app.py

Open http://127.0.0.1:8080. Python 3.10 or newer is required.

## Container

Images are published to ghcr.io/kvip60/scan-listings. The latest tag tracks main. VERSION and commit SHA tags identify builds. For private packages, authenticate Docker to ghcr.io with a GitHub classic token with read:packages access.

    docker compose up -d

Mount persistent storage at /data and /photos. The container runs as UID 10001; both host directories must be writable by that UID. Keep backups outside the container.

## Data migration

The publishing workspace uses additive, version-safe SQLite changes. Existing products, templates, drafts and listing history are retained. Before the first publishing schema migration, the app creates `/data/listings.pre-publish-migration.sqlite`. Do not delete this file until the updated app has been checked and a fresh backup has been verified.

## Photo library and backups

Upload JPEG, PNG or WebP images in the Photo Library and assign each upload to one or more advertisement categories. The image files are stored in the persistent `/photos` mount. Approved ads save their own photo selection and order, so later library changes do not alter historical snapshots.

The Backup page downloads a ZIP archive containing the SQLite database and the photo library. Store this archive outside the server. The restore page accepts both the existing SQLite-only backup format and the new ZIP archive format.

## Guided publishing

Publish Mode provides an approved-ad queue, copy controls for condition, title, description, tags and price, photo access, a resumable checklist and a field for the resulting Kijiji URL. Kijiji publishing is manual and user-guided; the app does not automate submissions or remove existing Kijiji ads.

## Release process

Push to main to run tests and publish latest, version and SHA image tags. Increment VERSION for releases. Unraid can pull updates using its Docker page. Changes to the image require Unraid to replace the container while retaining both appdata mounts.

The app is intended for a trusted network. Use HTTPS for PWA installation and camera scanning. There is no built-in login.

The bundled Flexi IBM VGA True font is by VileR and is distributed under CC BY-SA 4.0. See static/Flexi-LICENSE.TXT. ZXing license is included in static/ZXING-LICENSE.
