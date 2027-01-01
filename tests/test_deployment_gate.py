import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import Mock, patch

from scripts import deployment_gate as gate


SHA = "a" * 40
CI = "actions/workflows/ci.yml/runs?event=push&branch=main&per_page=1"
REF = "git/ref/heads/main"
REVIEWS = "actions/runs/123/approvals"


def responses():
    result = {
        REF: {"ref": "refs/heads/main", "object": {"type": "commit", "sha": SHA}},
        CI: {"workflow_runs": [{
            "head_branch": "main", "event": "push", "head_sha": SHA,
            "status": "completed", "conclusion": "success",
        }]},
        REVIEWS: [{
            "state": "approved", "user": {"id": 56327269},
            "environments": [{"id": 42, "name": "aws-dev"}],
        }],
    }
    for name, identifier in [("aws-dev", 42), ("aws-mwaa-lab", 43)]:
        path = f"environments/{name}"
        result[path] = {
            "id": identifier, "name": name, "can_admins_bypass": False,
            "protection_rules": [
                {"type": "branch_policy"},
                {"type": "required_reviewers", "reviewers": [
                    {"type": "User", "reviewer": {"id": 56327269}},
                ]},
            ],
            "deployment_branch_policy": {"protected_branches": False, "custom_branch_policies": True},
        }
        result[f"{path}/deployment-branch-policies"] = {
            "total_count": 1, "branch_policies": [{"type": "branch", "name": "main"}],
        }
    return result


class GateTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "GITHUB_REPOSITORY": "JoseJulianMosqueraFuli/HydroSim-Cloud",
            "GITHUB_REF": "refs/heads/main", "GITHUB_SHA": SHA,
            "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_RUN_ID": "123", "GH_TOKEN": "fake-secret", "TARGET": "dev",
        }, clear=True))
        self.api = responses()
        self.connection = self.enterContext(patch.object(gate, "HTTPSConnection"))
        self.http = self.connection.return_value
        self.http.getresponse.side_effect = self.response
        self.paths = []

    def response(self):
        (method, route), kwargs = self.http.request.call_args
        self.assertEqual(method, "GET")
        self.assertEqual(self.connection.call_args.args, ("api.github.com",))
        self.assertGreater(self.connection.call_args.kwargs["timeout"], 0)
        expected = "Bearer fake-secret" if os.getenv("GH_TOKEN") else None
        self.assertEqual(kwargs["headers"].get("Authorization"), expected)
        self.assertTrue(route.startswith(f"/repos/{gate.REPO}/"))
        path = route.removeprefix(f"/repos/{gate.REPO}/")
        self.paths.append(path)
        self.assertIn(path, self.api)
        return Mock(status=200, read=Mock(return_value=json.dumps(self.api[path]).encode()))

    def check(self, stage, expected=1):
        log = io.StringIO()
        with redirect_stdout(log), redirect_stderr(log):
            code = gate.main([stage])
        self.assertNotIn("fake-secret", log.getvalue())
        self.assertEqual(code, expected, log.getvalue())

    def test_public_push_checks_both_environments_without_credentials(self):
        os.environ["GITHUB_EVENT_NAME"] = "push"
        del os.environ["GH_TOKEN"], os.environ["TARGET"]
        self.check("protections", 0)
        self.assertCountEqual(self.paths, [path for path in self.api if path.startswith("environments/")])
        self.api["environments/aws-mwaa-lab"]["can_admins_bypass"] = True
        self.check("protections")

    def test_plan_does_not_require_approval_and_deploy_rechecks_everything(self):
        self.check("plan", 0)
        self.assertNotIn(REVIEWS, self.paths)
        self.check("deploy", 0)
        self.assertEqual(self.paths.count(REVIEWS), 1)
        for path in ("environments/aws-dev", CI, REF):
            self.assertEqual(self.paths.count(path), 2)
        os.environ["TARGET"] = "mwaa-lab"
        self.check("deploy")
        self.api[REVIEWS][0]["environments"] = [{"name": "aws-mwaa-lab", "id": 43}]
        self.check("deploy", 0)

    def test_local_restrictions_before_network(self):
        for key, value in [
            ("GITHUB_REPOSITORY", "fork/HydroSim-Cloud"), ("GITHUB_REF", "refs/tags/main"),
            ("GITHUB_EVENT_NAME", "pull_request"), ("GITHUB_SHA", "short"),
            ("GH_TOKEN", ""), ("TARGET", "../dev"), ("GITHUB_RUN_ID", "123/.."),
            ("GITHUB_RUN_ATTEMPT", "2"), ("GITHUB_RUN_ATTEMPT", ""),
        ]:
            with self.subTest(key=key), patch.dict(os.environ, {key: value}):
                self.check("deploy")
        self.check("protections")
        self.connection.assert_not_called()

    def test_ref_moved_or_latest_ci_not_successful(self):
        for key, value in [
            ("event", "pull_request"), ("head_branch", "other"), ("head_sha", "b" * 40),
            ("status", "in_progress"), ("conclusion", "failure"), ("conclusion", "cancelled"),
        ]:
            with self.subTest(key=key), patch.dict(self.api[CI]["workflow_runs"][0], {key: value}):
                self.check("plan")
        with patch.dict(self.api[CI], workflow_runs=[]):
            self.check("deploy")
        self.api[REF]["object"]["sha"] = "c" * 40
        self.check("deploy")

    def test_reviewer_and_branch_protections_fail_closed(self):
        env = self.api["environments/aws-dev"]
        rule = env["protection_rules"][1]
        policy = self.api["environments/aws-dev/deployment-branch-policies"]
        for subject, change in [
            (env, {"can_admins_bypass": True}), (env, {"protection_rules": []}),
            (env, {"deployment_branch_policy": None}), (env, {"id": None}),
            (env["deployment_branch_policy"], {"custom_branch_policies": False}),
            (rule, {"reviewers": rule["reviewers"] * 2}),
            (rule["reviewers"][0], {"type": "Team"}),
            (rule["reviewers"][0], {"reviewer": {"id": 5}}),
            (policy, {"total_count": 2}), (policy["branch_policies"][0], {"type": "tag"}),
            (policy["branch_policies"][0], {"name": "*"}),
        ]:
            with self.subTest(change=change), patch.dict(subject, change):
                self.check("deploy")

    def test_approval_bound_to_owner_and_current_environment_identity(self):
        review = self.api[REVIEWS][0]
        for change in [
            {"state": "rejected"}, {"user": {"id": 1}}, {"environments": []},
            {"environments": [{"id": 42, "name": "aws-mwaa-lab"}]},
            {"environments": [{"id": 13, "name": "aws-dev"}]},
        ]:
            with self.subTest(change=change), patch.dict(review, change):
                self.check("deploy")
        self.api[REVIEWS] = []
        self.check("deploy")

    def test_http_errors_and_malformed_responses_block_without_leaking_secrets(self):
        for result in [
            TimeoutError("fake-secret"), Mock(status=302), Mock(status=403),
            Mock(status=200, read=Mock(return_value=b"fake-secret")),
            Mock(status=200, read=Mock(return_value=b"{}")),
        ]:
            with self.subTest(response=result):
                self.http.getresponse.side_effect = [result]
                self.check("plan")
                self.http.close.assert_called_once()
                self.http.reset_mock()
