# Project workflow

After making requested changes, run the Python tests and relevant checks. Commit and push tested changes to the private kvip60/scan-listings repository automatically when authorized by the user. Use the GitHub connector if local Git authentication is unavailable. Preserve existing history and never force-push.

Increment VERSION for application releases. The publishing workflow builds the GHCR image on main. Verify the workflow result before reporting a release.

Never commit database files, credentials, private keys, local configuration secrets or backups. Preserve the persistent /data mount during Unraid updates. Scan codes are immutable product identifiers.
