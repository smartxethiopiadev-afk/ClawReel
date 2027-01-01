"""ClawReel Zero-Drive Queue — Uses GitHub Contents API on branch `clawreel-queue`.

Why this exists:
- ZERO `google.colab.drive.mount()`
- ZERO OAuth popups / ZERO "Please close this tab / window." / ZERO `mount failed`
- ZERO extra secrets needed inside GitHub Actions (uses built-in `GITHUB_TOKEN`)
- Dedicated `clawreel-queue` branch keeps `main` clean and never triggers hot reloads
"""

from __future__ import annotations

import base64
import json
import os
import time
from typing import Any

import requests

QUEUE_BRANCH = os.environ.get("CLAWREEL_QUEUE_BRANCH", "clawreel-queue").strip() or "clawreel-queue"
QUEUE_PREFIX = "queue"


def _repo_slug() -> str:
    slug = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if slug:
        return slug
    return os.environ.get("CLAWREEL_GITHUB_REPO", "").strip()


def _github_token() -> str:
    return (
        os.environ.get("GITHUB_TOKEN", "").strip()
        or os.environ.get("GH_TOKEN", "").strip()
    )


def _headers(token: str = "") -> dict[str, str]:
    h = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def is_github_queue_configured() -> bool:
    return bool(_repo_slug() and _github_token())


class GitHubQueue:
    """Zero-Drive job queue backed by GitHub branch `clawreel-queue`."""

    def __init__(
        self,
        repo_slug: str | None = None,
        token: str | None = None,
        branch: str | None = None,
    ) -> None:
        self.repo = (repo_slug or _repo_slug()).strip()
        self.token = (token or _github_token()).strip()
        self.branch = (branch or QUEUE_BRANCH).strip() or "clawreel-queue"
        if not self.repo:
            raise RuntimeError("GITHUB_REPOSITORY is missing — cannot initialize Zero-Drive GitHub Queue.")
        self.api_base = f"https://api.github.com/repos/{self.repo}"

    def _ensure_branch(self) -> None:
        if not self.token:
            raise RuntimeError("GITHUB_TOKEN is required to write to the Zero-Drive GitHub Queue.")
        ref_resp = requests.get(
            f"{self.api_base}/git/ref/heads/{self.branch}",
            headers=_headers(self.token),
            timeout=20,
        )
        if ref_resp.status_code == 200:
            return
        if ref_resp.status_code != 404:
            raise RuntimeError(f"GitHub ref check failed (HTTP {ref_resp.status_code}): {ref_resp.text[:200]}")

        # Base the queue branch off the repo's default branch commit SHA
        repo_resp = requests.get(self.api_base, headers=_headers(self.token), timeout=20)
        repo_resp.raise_for_status()
        default_branch = repo_resp.json().get("default_branch", "main")
        base_resp = requests.get(
            f"{self.api_base}/git/ref/heads/{default_branch}",
            headers=_headers(self.token),
            timeout=20,
        )
        base_resp.raise_for_status()
        base_sha = base_resp.json()["object"]["sha"]

        create_resp = requests.post(
            f"{self.api_base}/git/refs",
            headers=_headers(self.token),
            json={"ref": f"refs/heads/{self.branch}", "sha": base_sha},
            timeout=20,
        )
        if create_resp.status_code not in (200, 201, 422):
            raise RuntimeError(
                f"Could not create queue branch '{self.branch}' (HTTP {create_resp.status_code}): {create_resp.text[:200]}"
            )

    def _read_json(self, path: str) -> tuple[Any | None, str | None]:
        """Reads JSON file from `self.branch`. Returns (data, sha)."""
        resp = requests.get(
            f"{self.api_base}/contents/{path}",
            headers=_headers(self.token),
            params={"ref": self.branch},
            timeout=20,
        )
        if resp.status_code == 404:
            return None, None
        if not resp.ok:
            raise RuntimeError(f"GitHub read failed for {path} (HTTP {resp.status_code}): {resp.text[:200]}")
        body = resp.json()
        content_b64 = (body.get("content") or "").replace("\n", "")
        raw = base64.b64decode(content_b64).decode("utf-8") if content_b64 else ""
        data = json.loads(raw) if raw.strip() else None
        return data, body.get("sha")

    def _write_json(self, path: str, payload: Any, message: str, sha: str | None = None) -> dict:
        if not self.token:
            raise RuntimeError("GITHUB_TOKEN is required to write to the Zero-Drive GitHub Queue.")
        text = json.dumps(payload, ensure_ascii=False, indent=2)
        body: dict[str, Any] = {
            "message": message,
            "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
            "branch": self.branch,
        }
        if sha:
            body["sha"] = sha
        resp = requests.put(
            f"{self.api_base}/contents/{path}",
            headers=_headers(self.token),
            json=body,
            timeout=25,
        )
        if not resp.ok:
            raise RuntimeError(f"GitHub write failed for {path} (HTTP {resp.status_code}): {resp.text[:200]}")
        return resp.json()

    def enqueue(self, package: dict) -> str:
        self._ensure_branch()
        job_id = f"job_{int(time.time())}"
        code_branch = os.environ.get("CLAWREEL_GIT_BRANCH", "main").strip() or "main"
        job_payload = {
            "job_id": job_id,
            "status": "pending",
            "created_at": int(time.time()),
            "repo_slug": self.repo,
            "repo_url": f"https://github.com/{self.repo}.git",
            "branch": code_branch,
            "package": package,
        }
        # Write individual job file (never contains secrets!)
        job_path = f"{QUEUE_PREFIX}/{job_id}.json"
        self._write_json(job_path, job_payload, f"clawreel: enqueue {job_id}")

        # Update lightweight index for fast 5s polling on Colab
        idx_path = f"{QUEUE_PREFIX}/jobs.json"
        idx_data, idx_sha = self._read_json(idx_path)
        jobs_list = list(idx_data.get("jobs", [])) if isinstance(idx_data, dict) else []
        jobs_list.append({
            "job_id": job_id,
            "title": str(package.get("title") or job_id),
            "created_at": job_payload["created_at"],
            "path": job_path,
            "repo_url": job_payload["repo_url"],
            "branch": code_branch,
        })
        # Keep index compact (latest 30 entries)
        jobs_list = jobs_list[-30:]
        self._write_json(
            idx_path,
            {"updated_at": int(time.time()), "jobs": jobs_list},
            f"clawreel: index {job_id}",
            sha=idx_sha,
        )
        return job_id

    def get_status(self, job_id: str) -> dict:
        status_data, _ = self._read_json(f"{QUEUE_PREFIX}/{job_id}_status.json")
        if isinstance(status_data, dict):
            return status_data
        idx_data, _ = self._read_json(f"{QUEUE_PREFIX}/jobs.json")
        if isinstance(idx_data, dict):
            for entry in idx_data.get("jobs", []):
                if isinstance(entry, dict) and entry.get("job_id") == job_id:
                    return {
                        "job_id": job_id,
                        "status": "waiting_for_colab_pickup",
                        "progress_pct": 0,
                        "queue": f"github:{self.repo}@{self.branch}",
                    }
        return {"job_id": job_id, "status": "pending", "progress_pct": 0}

    def write_status(self, job_id: str, payload: dict) -> bool:
        if not self.token:
            return False
        try:
            self._ensure_branch()
            path = f"{QUEUE_PREFIX}/{job_id}_status.json"
            _, existing_sha = self._read_json(path)
            self._write_json(path, payload, f"clawreel: status {job_id}", sha=existing_sha)
            return True
        except Exception:
            return False

    def find_notebook_url(self) -> str:
        code_branch = os.environ.get("CLAWREEL_GIT_BRANCH", "main").strip() or "main"
        nb_name = os.environ.get("CLAWREEL_NOTEBOOK_NAME", "clawreel_master_render.ipynb").strip()
        return f"https://colab.research.google.com/github/{self.repo}/blob/{code_branch}/colab/{nb_name}"
