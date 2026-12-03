"""Work the dashboard asks for, when runs happen on a separate worker.

Normally (WORKER_MODE=local, e.g. one Fly.io machine) runs happen in the
server's own threads and this module is not used. With WORKER_MODE=remote -
a host that cannot keep work running after a request, such as a serverless
platform - the dashboard only writes a job (jobs table); a separate worker
(`python -m paperagent worker`, run on a schedule) takes the jobs in order,
then does the scheduled run if one is due. If GITHUB_DISPATCH_TOKEN is set,
dispatch() also starts a GitHub Actions workflow of that name right away.

Jobs:
  run       pipeline.run(**params)            (지금 실행, 지금 읽기, 테크 만들기, 다시 읽기)
  rerender  cards of one post                 (카드 다시 만들기)
  trending  trend panels                      (트렌드 새로고침)
"""
import logging
import time

from . import config, db
from .collectors import http_post, short_error

log = logging.getLogger(__name__)


def remote() -> bool:
    return config.WORKER_MODE == "remote"


def request(job_kind: str, /, **params) -> int:
    """Queue a job and ask the worker to start now. Returns the job id."""
    job_id = db.add_job(job_kind, params)
    dispatch()
    return job_id


def dispatch() -> bool:
    """Start the worker workflow now (GitHub workflow_dispatch). False when not
    configured or GitHub refused; the hourly schedule picks the job up then."""
    if not (config.GITHUB_DISPATCH_TOKEN and config.GITHUB_REPO):
        return False
    url = f"https://api.github.com/repos/{config.GITHUB_REPO}/actions/workflows/{config.WORKER_WORKFLOW}/dispatches"
    try:
        http_post(url, json={"ref": config.WORKER_REF}, retries=2, timeout=20,
                  headers={"Authorization": f"Bearer {config.GITHUB_DISPATCH_TOKEN}",
                           "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
        return True
    except Exception as exc:
        log.warning("could not start the worker workflow: %s", short_error(exc))
        return False


def pending(job_kind: str, /, **params) -> bool:
    """Whether this exact job is waiting or running."""
    job = db.latest_job(job_kind, params)
    return bool(job and job["status"] in ("pending", "running"))


def failed(job_kind: str, /, **params):
    """The error of this job's last attempt, if it failed."""
    job = db.latest_job(job_kind, params)
    return job["error"] if job and job["status"] == "error" else None


def _do(job) -> bool:
    """Run one job. False when it has to wait (another run is going)."""
    from . import pipeline, technews

    p = job["params"]
    if job["kind"] == "run":
        return pipeline.run(**p) is not None
    if job["kind"] == "rerender":
        (pipeline.rerender_cards if p["kind"] == "paper" else technews.rerender)(p["id"])
        return True
    if job["kind"] == "trending":
        pipeline.refresh_trending_only()
        return True
    raise ValueError(f"unknown job kind: {job['kind']}")


def work(budget_minutes: float = 50, scheduled: bool = True) -> dict:
    """The worker: queued jobs first (and any that arrive meanwhile), then the
    scheduled run when it is due. Stops taking new work after budget_minutes."""
    from . import pipeline

    db.mark_stale_runs()
    db.mark_stale_jobs()
    done = failed_n = 0
    deadline = time.monotonic() + budget_minutes * 60
    while time.monotonic() < deadline:
        queue = db.pending_jobs()
        if not queue:
            break
        progressed = False
        for job in queue:
            if time.monotonic() >= deadline or not db.claim_job(job["id"]):
                continue
            log.info("job #%s: %s %s", job["id"], job["kind"], job["params"])
            try:
                if _do(job):
                    db.finish_job(job["id"])
                    done += 1
                    progressed = True
                else:
                    db.release_job(job["id"])
            except Exception as exc:
                log.exception("job #%s failed", job["id"])
                db.finish_job(job["id"], error=str(exc) or exc.__class__.__name__)
                failed_n += 1
                progressed = True
        if not progressed:  # everything left is waiting on a run elsewhere
            break
    ran = False
    if scheduled and time.monotonic() < deadline and pipeline.is_due() and not pipeline.is_running():
        ran = pipeline.run("schedule") is not None
    return {"jobs_done": done, "jobs_failed": failed_n, "scheduled_run": ran}
