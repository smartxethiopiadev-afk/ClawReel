"""ClawReel Google Drive Queue (clawreel_jobs/).

Supports three automatic paths so personal @gmail.com accounts never hit
Service Account `403 storageQuotaExceeded`:
1. User OAuth credentials (`GOOGLE_DRIVE_OAUTH_JSON` secret) -> uses user's 15GB Drive.
2. Google Apps Script Web App (`GOOGLE_DRIVE_WEBHOOK_URL` secret) -> runs as user's Gmail.
3. Service Account (`GOOGLE_SERVICE_ACCOUNT_JSON`):
   - Checks for a user-owned `clawreel_queue.json` inside `clawreel_jobs/` and updates it
     via `files.update()` (bills quota to the file's human owner, not the Service Account!).
   - Otherwise tries `files.create(supportsAllDrives=True)` (works on Workspace Shared Drives),
     and if personal Drive returns 403 `storageQuotaExceeded`, raises a clear, actionable fix.
"""

from __future__ import annotations

import io
import json
import os
import uuid
from datetime import datetime, timezone

import requests
from google.oauth2 import service_account
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload

SCOPES = ["https://www.googleapis.com/auth/drive"]
QUEUE_FILENAME = "clawreel_queue.json"


class DriveQueue:
    def __init__(self, folder_id: str | None = None) -> None:
        self.folder_id = (folder_id or os.environ.get("GOOGLE_DRIVE_FOLDER_ID", "")).strip()
        self.webhook_url = os.environ.get("GOOGLE_DRIVE_WEBHOOK_URL", "").strip()
        self.oauth_raw = os.environ.get("GOOGLE_DRIVE_OAUTH_JSON", "").strip()
        self.sa_raw = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()

        self.drive = None
        self.auth_mode = "none"

        if self.oauth_raw:
            info = json.loads(self.oauth_raw)
            creds = Credentials(
                token=info.get("token"),
                refresh_token=info["refresh_token"],
                token_uri=info.get("token_uri", "https://oauth2.googleapis.com/token"),
                client_id=info["client_id"],
                client_secret=info["client_secret"],
                scopes=SCOPES,
            )
            self.drive = build("drive", "v3", credentials=creds, cache_discovery=False)
            self.auth_mode = "oauth"
        elif self.webhook_url:
            self.auth_mode = "webhook"
        elif self.sa_raw:
            if not self.folder_id:
                raise RuntimeError("GOOGLE_DRIVE_FOLDER_ID secret is missing.")
            creds = service_account.Credentials.from_service_account_info(
                json.loads(self.sa_raw), scopes=SCOPES
            )
            self.drive = build("drive", "v3", credentials=creds, cache_discovery=False)
            self.auth_mode = "service_account"
        else:
            raise RuntimeError(
                "Drive credentials missing: set GOOGLE_DRIVE_WEBHOOK_URL, GOOGLE_DRIVE_OAUTH_JSON, or GOOGLE_SERVICE_ACCOUNT_JSON."
            )

        if self.auth_mode in ("oauth", "service_account") and not self.folder_id:
            raise RuntimeError("GOOGLE_DRIVE_FOLDER_ID secret is missing.")

    def _download_json(self, file_id: str) -> dict:
        buf = io.BytesIO()
        req = self.drive.files().get_media(fileId=file_id, supportsAllDrives=True)
        dl = MediaIoBaseDownload(buf, req)
        done = False
        while not done:
            _, done = dl.next_chunk()
        raw = buf.getvalue().decode("utf-8").strip()
        if not raw:
            return {"jobs": []}
        data = json.loads(raw)
        if isinstance(data, list):
            return {"jobs": data}
        if isinstance(data, dict):
            return data
        return {"jobs": []}

    def _find_file(self, filename: str) -> dict | None:
        query = (
            f"'{self.folder_id}' in parents and name = '{filename}' and trashed = false"
        )
        files = (
            self.drive.files()
            .list(
                q=query,
                fields="files(id,name)",
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
            .get("files", [])
        )
        return files[0] if files else None

    def enqueue(self, package: dict) -> str:
        job_id = f"job_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        repo_slug = os.environ.get("GITHUB_REPOSITORY", "").strip()
        branch = os.environ.get("CLAWREEL_GIT_BRANCH", "main").strip() or "main"
        payload = {
            "job_id": job_id,
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "package": package,
            "max_retries": int(os.environ.get("CLAWREEL_MAX_RETRIES", "3")),
            **({"repo_url": f"https://github.com/{repo_slug}.git", "branch": branch} if repo_slug else {}),
        }

        if self.auth_mode == "webhook":
            resp = requests.post(
                self.webhook_url,
                json={"action": "enqueue", "folder_id": self.folder_id, "job": payload},
                timeout=30,
            )
            resp.raise_for_status()
            return job_id

        # If user pre-created `clawreel_queue.json` in `clawreel_jobs/`, update it in-place
        # so storage quota stays on the user's Gmail account instead of the Service Account.
        if self.auth_mode == "service_account":
            queue_file = self._find_file(QUEUE_FILENAME)
            if queue_file:
                queue_data = self._download_json(queue_file["id"])
                jobs = queue_data.get("jobs", [])
                if not isinstance(jobs, list):
                    jobs = []
                # Keep the last 10 jobs so the shared queue file stays lightweight
                jobs = [j for j in jobs if isinstance(j, dict)][-9:]
                jobs.append(payload)
                queue_data["jobs"] = jobs
                buf = io.BytesIO(json.dumps(queue_data, ensure_ascii=False, indent=2).encode("utf-8"))
                media = MediaIoBaseUpload(buf, mimetype="application/json", resumable=False)
                try:
                    self.drive.files().update(
                        fileId=queue_file["id"],
                        media_body=media,
                        supportsAllDrives=True,
                    ).execute()
                    return job_id
                except HttpError as exc:
                    if exc.resp.status == 403 and "storageQuotaExceeded" in str(exc):
                        raise RuntimeError(
                            "Google Service Account (0 GB quota) cannot upload files to personal Gmail Drive.\n"
                            "Fix (pick 1): Set GOOGLE_DRIVE_WEBHOOK_URL (Apps Script Web App) or GOOGLE_DRIVE_OAUTH_JSON in GitHub Secrets."
                        ) from exc
                    raise

        # Standard file creation (works with User OAuth or Google Workspace Shared Drives)
        buf = io.BytesIO(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
        media = MediaIoBaseUpload(buf, mimetype="application/json", resumable=False)
        try:
            self.drive.files().create(
                body={"name": f"{job_id}.json", "parents": [self.folder_id]},
                media_body=media,
                fields="id,name",
                supportsAllDrives=True,
            ).execute()
            return job_id
        except HttpError as exc:
            if exc.resp.status == 403 and "storageQuotaExceeded" in str(exc):
                raise RuntimeError(
                    "Personal Gmail Drive blocked Service Account file upload (0 GB quota).\n"
                    "ቀላል መፍትሄ (1 ምረጥ):\n"
                    "1) clawreel_jobs/ ውስጥ `{}` የያዘ `clawreel_queue.json` ፋይል 1 ጊዜ ፍጠር/ጫን፣ ወይም\n"
                    "2) Google Apps Script Web App URL በ `GOOGLE_DRIVE_WEBHOOK_URL` secret አስገባ።"
                ) from exc
            raise

    def get_status(self, job_id: str) -> dict:
        if self.auth_mode == "webhook":
            resp = requests.post(
                self.webhook_url,
                json={"action": "status", "folder_id": self.folder_id, "job_id": job_id},
                timeout=30,
            )
            resp.raise_for_status()
            return resp.json()

        status_file = self._find_file(f"{job_id}_status.json")
        if status_file:
            return self._download_json(status_file["id"])

        queue_file = self._find_file(QUEUE_FILENAME)
        if queue_file:
            q_data = self._download_json(queue_file["id"])
            for j in q_data.get("jobs", []):
                if isinstance(j, dict) and j.get("job_id") == job_id:
                    return {"job_id": job_id, "status": j.get("status", "waiting_for_colab_pickup")}

        return {"job_id": job_id, "status": "waiting_for_colab_pickup"}

    def find_notebook_url(self, notebook_name: str | None = None) -> str:
        """Auto-discovers the Colab notebook URL inside Google Drive (returns '' if unavailable)."""
        if self.drive is None:
            return ""
        name = (notebook_name or os.environ.get("CLAWREEL_NOTEBOOK_NAME", "clawreel_master_render.ipynb")).strip()
        try:
            in_folder = self._find_file(name)
            if in_folder and in_folder.get("id"):
                return f"https://colab.research.google.com/drive/{in_folder['id']}"
            files = (
                self.drive.files()
                .list(
                    q=f"name = '{name}' and trashed = false",
                    fields="files(id,name)",
                    pageSize=5,
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                )
                .execute()
                .get("files", [])
            )
            if files and files[0].get("id"):
                return f"https://colab.research.google.com/drive/{files[0]['id']}"
        except Exception:
            return ""
        return ""
