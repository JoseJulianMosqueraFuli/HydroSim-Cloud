"""Exercise the dispatch and plan checks with no credentials or network."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import deployment as deploy


DEV = dict(TARGET="dev", OPERATION="apply", AWS_ACCOUNT_ID="111122223333", AWS_REGION="us-east-1")
LAB = dict(DEV, TARGET="mwaa-lab", WINDOW_ID="demo01", MWAA_SECURITY_GROUP_ID="sg-1234",
           MWAA_SUBNET_IDS='["subnet-1234","subnet-5678"]')


def close(env):
    return dict(env, OPERATION="destroy", CONFIRMATION=f"destroy {env['TARGET']}")


def item(address, action, **values):
    return dict(address=address, type=address.split(".")[0], mode="managed",
                change={"actions": [action], "before" if action == "delete" else "after": values})


def plan(*items):
    return {"resource_changes": list(items)}


class DeploymentTests(unittest.TestCase):
    def test_only_accept_matching_intent_and_valid_inputs(self):
        for env in [
            dict(DEV, TARGET="../bootstrap"), dict(DEV, OPERATION="import"),
            dict(DEV, AWS_REGION=""), dict(DEV, AWS_ACCOUNT_ID=""),
            dict(DEV, OPERATION="destroy"), dict(close(DEV), CONFIRMATION="destroy mwaa-lab"),
            dict(close(DEV), ENABLE_GLUE="true"), dict(LAB, ENABLE_GLUE="true"),
            dict(LAB, WINDOW_ID=""), dict(LAB, WINDOW_ID="oops\n"),
            dict(LAB, MWAA_SUBNET_IDS='["subnet-abc","subnet-abc"]'),
            dict(DEV, DEV_TAGS='{"Cycle":1}'), dict(DEV, BUDGET_LIMIT_USD="-50"),
        ]:
            with self.subTest(env=env), self.assertRaises(deploy.Blocked):
                deploy.request(env)

    def test_shutdown_preserves_optional_budget_and_disables_compute(self):
        req = deploy.request(dict(close(DEV), DEV_TAGS='{"Cycle":"test"}',
                                  BUDGET_EMAIL="owner@example.invalid", BUDGET_LIMIT_USD="140.50"))
        self.assertEqual(req.bucket, "hydrosim-cloud-tfstate-111122223333-us-east-1")
        self.assertFalse(req.variables["runtime_enabled"])
        self.assertFalse(req.variables["enable_analytics_glue"])
        self.assertEqual(req.variables["budget_email"], "owner@example.invalid")
        self.assertEqual(req.variables["monthly_budget_usd"], "140.50")
        self.assertEqual(req.variables["tags"], {"Cycle": "test"})

    def test_no_replacements_or_implicit_deletions(self):
        for op in ["plan", "apply"]:
            for actions in (["delete"], ["delete", "create"], ["create", "delete"], ["forget"]):
                change = item("aws_glue_job.telemetry[0]", "delete")
                change["change"]["actions"] = actions
                with self.subTest(op=op, actions=actions), self.assertRaises(deploy.Blocked):
                    deploy.review(deploy.request(dict(DEV, OPERATION=op)), plan(change), "abc")

    def test_dev_never_deletes_outside_runtime_or_creates_on_shutdown(self):
        req = deploy.request(close(DEV))
        changes = [item(a, "delete") for a in deploy.DEV_RUNTIME]
        self.assertEqual(len(deploy.review(req, plan(*changes), "abc")[1]), 23)
        for address in ("aws_s3_bucket.artifacts", "aws_dynamodb_table.scenarios",
                        "aws_budgets_budget.account[0]", "aws_iam_role.execution[0]"):
            with self.subTest(address=address), self.assertRaises(deploy.Blocked):
                deploy.review(req, plan(item(address, "delete")), "abc")
        with self.assertRaises(deploy.Blocked):
            deploy.review(req, plan(item("aws_lambda_function.worker[0]", "create")), "abc")

    def test_only_delete_the_requested_window_even_after_partial_cleanup(self):
        req = deploy.request(close(LAB))
        good = item("aws_mwaa_environment.small[0]", "delete", name=req.small_name)
        self.assertEqual(deploy.review(req, plan(good), "abc")[1], [good])
        for orphan in [
            item("aws_mwaa_environment.small[0]", "delete", name="another"),
            item("aws_iam_role.execution[0]", "delete", name="another-execution"),
            item("aws_s3_object.dag[0]", "delete", key="labs/another/dags/hydrosim_glue.py"),
            item("aws_s3_bucket.artifacts", "delete"),
        ]:
            with self.assertRaises(deploy.Blocked):
                deploy.review(req, plan(orphan), "abc")

    def test_fingerprint_covers_values_outputs_inputs_and_commit_but_not_session(self):
        req = deploy.request(DEV)
        base = item("aws_lambda_function.api[0]", "update", memory_size=256)
        data = dict(item("data.aws_caller_identity.current", "read", id="session"), mode="data")
        fingerprint = deploy.review(req, plan(base), "a")[0]
        self.assertEqual(fingerprint, deploy.review(req, dict(plan(data, base), timestamp="later"), "a")[0])
        for inputs, changes, sha in [
            (DEV, plan(item(base["address"], "update", memory_size=512)), "a"),
            (DEV, dict(plan(base), output_changes={"endpoint": {"actions": ["delete"]}}), "a"),
            (dict(DEV, ENABLE_GLUE="true"), plan(base), "a"), (DEV, plan(base), "b")
        ]:
            self.assertNotEqual(fingerprint, deploy.review(deploy.request(inputs), changes, sha)[0])

    @patch("scripts.deployment.aws")
    def test_active_dependencies_block_retirement_and_overlapping_windows(self, aws):
        aws.return_value = {"Environments": ["hydrosim-cloud-small-demo02"]}
        for env in [close(DEV), LAB]:
            with self.assertRaises(deploy.Blocked):
                deploy.dependencies(deploy.request(env), [])
        aws.return_value = {"Environments": ["hydrosim-cloud-small-demo01"]}
        with self.assertRaises(deploy.Blocked):
            deploy.dependencies(deploy.request(close(LAB)), [])
        with self.assertRaises(deploy.Blocked):
            deploy.dependencies(deploy.request(LAB), [item("aws_mwaa_environment.small[0]", "create")])
        for resource, response in [("aws_glue_job.telemetry[0]", ["RUNNING"]),
                                   ("aws_sfn_state_machine.scenarios[0]", {"executions": [{}]})]:
            aws.side_effect = [{"Environments": []}, response]
            with self.assertRaises(deploy.Blocked):
                deploy.dependencies(deploy.request(close(DEV)), [item(resource, "delete", arn="test")])

    def test_raw_command_errors_are_private(self):
        failure = subprocess.CompletedProcess([], 1, "private output", "AccessDenied user@example.invalid")
        with patch("scripts.deployment.subprocess.run", return_value=failure):
            with self.assertRaises(deploy.Blocked) as raised:
                deploy.run(["terraform", "plan"])
        self.assertIn("AccessDenied", str(raised.exception))
        self.assertNotIn("private", str(raised.exception))
        self.assertNotIn("user@", str(raised.exception))

    @patch("scripts.deployment.run")
    def test_plan_never_applies_and_has_no_public_secret_or_persistent_file(self, run):
        with TemporaryDirectory() as temp:
            env = dict(DEV, OPERATION="plan", GITHUB_SHA="abc", GITHUB_OUTPUT=f"{temp}/output",
                       GITHUB_STEP_SUMMARY=f"{temp}/summary", BUDGET_EMAIL="owner@example.invalid")
            change = item("aws_budgets_budget.account[0]", "create", email=env["BUDGET_EMAIL"])
            for changes, expected in [(plan(change), "true"), (plan(), "false")]:
                run.side_effect = ["", "", "", json.dumps(changes)]
                deploy.execute(deploy.request(env), "plan", env)
                self.assertEqual(Path(env["GITHUB_OUTPUT"]).read_text().splitlines()[-1], f"changed={expected}")
                self.assertNotIn(env["BUDGET_EMAIL"], Path(env["GITHUB_STEP_SUMMARY"]).read_text())
                self.assertFalse(Path(run.call_args.args[0][-1]).exists())
            self.assertTrue(all(c.args[0][1] != "apply" for c in run.call_args_list))
            with self.assertRaises(deploy.Blocked):
                deploy.execute(deploy.request(env), "deploy", dict(env, APPROVED_FINGERPRINT="x"))

    @patch("scripts.deployment.run")
    def test_deploy_applies_only_reverified_local_plan_and_uses_destroy_only_for_lab(self, run):
        for env, change in [
            (close(LAB), item("aws_mwaa_environment.small[0]", "delete", name="hydrosim-cloud-small-demo01")),
            (close(DEV), item("aws_lambda_function.api[0]", "delete")),
        ]:
            req, document = deploy.request(env), plan(change)
            sha = "abc"
            fingerprint = deploy.review(req, document, sha)[0]
            run.reset_mock()
            run.side_effect = ["", "", "", json.dumps(document), '{"Environments":[]}', ""]
            deploy.execute(req, "deploy", dict(GITHUB_SHA=sha, APPROVED_FINGERPRINT=fingerprint))
            init, _, make_plan, show, _, apply = [call.args[0] for call in run.call_args_list]
            self.assertIn("-lockfile=readonly", init)
            self.assertEqual("-destroy" in make_plan, req.target == "mwaa-lab")
            self.assertIn("-out=" + show[-1], make_plan)
            self.assertEqual(apply[:2], ["terraform", "apply"])
            self.assertEqual(apply[-1], show[-1])
            run.reset_mock()
            run.side_effect = ["", "", "", json.dumps(document)]
            with self.assertRaises(deploy.Blocked):
                deploy.execute(req, "deploy", dict(GITHUB_SHA=sha, APPROVED_FINGERPRINT="changed"))
            self.assertNotIn("apply", [call.args[0][1] for call in run.call_args_list])


if __name__ == "__main__":
    unittest.main()
