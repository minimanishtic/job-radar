"""Minimal Apify REST client: start an actor, wait, return dataset items."""
from __future__ import annotations

import os
import threading
import time

import requests

API = "https://api.apify.com/v2"


class ApifyError(RuntimeError):
    pass


def run_actor(actor: str, run_input: dict, *, timeout_s: int = 600, max_items: int = 2000) -> list[dict]:
    """Run `actor` ("user/name") with `run_input`; return its default dataset items.

    Also returns the run's cost via the module-level LAST_RUN dict for cost tracking.
    """
    token = os.environ.get("APIFY_TOKEN")
    if not token:
        raise ApifyError("APIFY_TOKEN not set")
    actor_id = actor.replace("/", "~")
    r = requests.post(f"{API}/acts/{actor_id}/runs", params={"token": token, "timeout": timeout_s},
                      json=run_input, timeout=60)
    if r.status_code >= 300:
        raise ApifyError(f"{actor}: start failed {r.status_code} {r.text[:300]}")
    run = r.json()["data"]
    deadline = time.time() + timeout_s + 60
    while run["status"] in ("READY", "RUNNING"):
        if time.time() > deadline:
            raise ApifyError(f"{actor}: timed out")
        time.sleep(10)
        run = requests.get(f"{API}/actor-runs/{run['id']}", params={"token": token}, timeout=60).json()["data"]
    with _LOCK:  # accumulate: some adapters run one actor per query, possibly in threads
        prev = LAST_RUN.get(actor, {}).get("usd", 0.0)
        LAST_RUN[actor] = {"status": run["status"], "usd": prev + (run.get("usageTotalUsd") or 0.0), "run_id": run["id"]}
    if run["status"] != "SUCCEEDED":
        raise ApifyError(f"{actor}: run {run['id']} ended {run['status']}")
    items = requests.get(f"{API}/datasets/{run['defaultDatasetId']}/items",
                         params={"token": token, "clean": "true", "limit": max_items}, timeout=120)
    items.raise_for_status()
    return items.json()


LAST_RUN: dict[str, dict] = {}
_LOCK = threading.Lock()
