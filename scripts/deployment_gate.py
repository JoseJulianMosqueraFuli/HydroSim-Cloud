"""Verify the GitHub environment, approval and CI before requesting AWS credentials."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from http.client import HTTPException, HTTPSConnection

REPO = "JoseJulianMosqueraFuli/HydroSim-Cloud"
OWNER_ID = 56327269
TARGETS = ("dev", "mwaa-lab")
MAIN = "refs/heads/main"


class Blocked(Exception):
    """A fixed diagnostic that is safe for the workflow log."""


def require(condition, message):
    if not condition:
        raise Blocked(message)


def get(path):
    # HTTPSConnection never follows redirects. Do not expose tokens or error bodies.
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "HydroSim-deployment-gate",
        "X-GitHub-Api-Version": "2026-03-10",
        "Cache-Control": "no-cache",
    }
    if token := os.getenv("GH_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    conn = HTTPSConnection("api.github.com", timeout=15)
    try:
        conn.request("GET", f"/repos/{REPO}/{path}", headers=headers)
        response = conn.getresponse()
        require(response.status == 200, f"GitHub returned HTTP {response.status} for {path}.")
        body = response.read(1_048_577)
        require(len(body) <= 1_048_576, "GitHub response exceeded the size limit.")
        return json.loads(body)
    finally:
        conn.close()


def protections(target):
    path = f"environments/{target}"
    env = get(path)
    require(env["name"] == target and type(env["id"]) is int and env["id"] > 0,
            f"Invalid environment identity for {target}.")
    require(env["can_admins_bypass"] is False, f"Admins may bypass {target} protections.")
    rules = [r for r in env["protection_rules"] if r["type"] == "required_reviewers"]
    require(len(rules) == 1 and len(rules[0]["reviewers"]) == 1,
            f"Expected one required reviewer for {target}.")
    reviewer = rules[0]["reviewers"][0]
    require(reviewer["type"] == "User" and reviewer["reviewer"]["id"] == OWNER_ID,
            f"The owner must review {target}.")
    policy = env["deployment_branch_policy"]
    require(policy["custom_branch_policies"] is True and policy["protected_branches"] is False,
            f"Custom deployment branches must be enabled for {target}.")
    branches = get(f"{path}/deployment-branch-policies")
    require(branches["total_count"] == 1 and
            [(p["type"], p["name"]) for p in branches["branch_policies"]] == [("branch", "main")],
            f"Only the main branch may deploy to {target}.")
    return env["id"]


def approval(run_id, target, environment_id):
    history = get(f"actions/runs/{run_id}/approvals")
    matching = [
        review for review in history for env in review["environments"]
        if env["name"] == target and env["id"] == environment_id
    ]
    require(len(matching) == 1 and matching[0]["state"] == "approved"
            and matching[0]["user"]["id"] == OWNER_ID,
            f"Missing unambiguous owner approval for this run and {target}.")


def verify(stage):
    require(os.getenv("GITHUB_REPOSITORY") == REPO and os.getenv("GITHUB_REF") == MAIN,
            "Only the HydroSim Cloud main branch is eligible.")
    if stage == "protections":
        require(os.getenv("GITHUB_EVENT_NAME") == "push", "Expected a push to main.")
        for target in TARGETS:
            protections(f"aws-{target}")
        return

    target = os.getenv("TARGET")
    sha = os.getenv("GITHUB_SHA", "")
    require(os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch" and target in TARGETS,
            "Expected a manual workflow with a valid target.")
    require(os.getenv("GH_TOKEN") and re.fullmatch("[0-9a-f]{40}", sha),
            "Missing workflow token or invalid commit SHA.")
    if stage == "deploy":
        run_id = os.getenv("GITHUB_RUN_ID", "")
        require(os.getenv("GITHUB_RUN_ATTEMPT") == "1" and re.fullmatch("[1-9][0-9]*", run_id),
                "Deploy requires a fresh workflow dispatch. Reruns cannot reuse approvals.")
    environment = f"aws-{target}"
    environment_id = protections(environment)
    if stage == "deploy":
        approval(run_id, environment, environment_id)

    # Filtering by success would silently accept a previous run after a failure.
    runs = get("actions/workflows/ci.yml/runs?event=push&branch=main&per_page=1")["workflow_runs"]
    require(len(runs) == 1 and runs[0]["event"] == "push" and runs[0]["head_branch"] == "main"
            and runs[0]["head_sha"] == sha and runs[0]["status"] == "completed"
            and runs[0]["conclusion"] == "success", "The latest main push must pass ci.yml for this SHA.")
    ref = get("git/ref/heads/main")
    require(ref["ref"] == MAIN and ref["object"]["type"] == "commit" and ref["object"]["sha"] == sha,
            "The selected commit is no longer the head of main.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("protections", "plan", "deploy"))
    stage = parser.parse_args(argv).stage
    try:
        verify(stage)
    except Blocked as error:
        print(error, file=sys.stderr)
        return 1
    except (OSError, HTTPException, KeyError, TypeError, ValueError, IndexError, RecursionError):
        print("GitHub verification failed. Check API availability, permissions and response format.",
              file=sys.stderr)
        return 1
    print(f"GitHub checks passed for {stage}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
