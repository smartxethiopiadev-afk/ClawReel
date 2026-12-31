"""ClawReel Google Drive Queue (clawreel_jobs/)."""

from __future__ import annotations

import io
import json
import os
import uuid
from datetime import datetime, timezone

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload

SCOPES = ["https://www.googleapis.com/auth/drive"]


class DriveQueue:
    def __init__(self, folder_id: str | None = None) -> None:
        self.folder_id = (folder_id or os.environ.get("GOOGLE_DRIVE_FOLDER_ID", "")).strip()
        if not self.folder_id:
            raise RuntimeError("GOOGLE_DRIVE_FOLDER_ID secret is missing.")
        creds_raw = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
        if not creds_raw:
            raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON secret is missing.")
        creds = service_account.Credentials.from_service_account_info(
            json.loads(creds_raw), scopes=SCOPES
        )
        self.drive = build("drive", "v3", credentials=creds, cache_discovery=False)

    def enqueue(self, package: dict) -> str:
        job_id = f"job_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        payload = {
            "job_id": job_id,
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "package": package,
            "max_retries": int(os.environ.get("CLAWREEL_MAX_RETRIES", "3")),
        }
        buf = io.BytesIO(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
        media = MediaIoBaseUpload(buf, mimetype="application/json", resumable=False)
        self.drive.files().create(
            body={"name": f"{job_id}.json", "parents": [self.folder_id]},
            media_body=media,
            fields="id,name",
        ).execute()
        return job_id

    def get_status(self, job_id: str) -> dict:
        query = (
            f"'{self.folder_id}' in parents and name = '{job_id}_status.json' and trashed = false"
        )
        files = self.drive.files().list(q=query, fields="files(id,name)").execute().get("files", [])
        if not files:
            return {"job_id": job_id, "status": "waiting_for_colab_pickup"}

        buf = io.BytesIO()
        req = self.drive.files().get_media(fileId=files[0]["id"])
        dl = MediaIoBaseDownload(buf, req)
        done = False
        while not done:
            _, done = dl.next_chunk()
        return json.loads(buf.getvalue().decode("utf-8"))
