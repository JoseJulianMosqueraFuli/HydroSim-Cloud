mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{}" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::111122223333:role/example" }
  }
  mock_resource "aws_lambda_function" {
    defaults = { arn = "arn:aws:lambda:us-east-1:111122223333:function:example" }
  }
  mock_resource "aws_apigatewayv2_api" {
    defaults = { execution_arn = "arn:aws:execute-api:us-east-1:111122223333:abcdefghi" }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "111122223333" }
  }
}
mock_provider "archive" {}

variables {
  aws_region            = "us-east-1"
  enable_analytics_glue = true
  budget_email          = "lab@example.invalid"
}

# Seed only the in-memory state from the mock providers above.
run "runtime_on" {
  command = apply
  assert {
    condition     = output.api_base_url != null && output.scenario_workflow_arn != null && output.analytics_glue_job_name != null
    error_message = "Expected an active runtime with Glue before planning teardown."
  }
}

run "runtime_off_overrides_glue_and_preserves_storage_and_budget" {
  command = plan
  variables { runtime_enabled = false }

  assert {
    condition = alltrue([for instances in [
      aws_apigatewayv2_api.http, aws_apigatewayv2_integration.api_lambda,
      aws_apigatewayv2_route.api, aws_apigatewayv2_stage.default,
      aws_lambda_permission.api_gateway, aws_lambda_function.api, aws_lambda_function.worker,
      aws_sfn_state_machine.scenarios, aws_glue_job.telemetry, aws_s3_object.glue,
      aws_cloudwatch_log_group.api, aws_cloudwatch_log_group.worker, aws_cloudwatch_log_group.glue,
      aws_iam_role.api_lambda, aws_iam_role.worker_lambda, aws_iam_role.step_functions, aws_iam_role.glue,
      aws_iam_role_policy.api_lambda, aws_iam_role_policy.worker_lambda, aws_iam_role_policy.step_functions,
      aws_iam_role_policy.glue, data.archive_file.hydrosim_app, data.archive_file.telemetry
    ] : length(instances) == 0])
    error_message = "Runtime resources, including optional Glue and its packaging, must be absent."
  }
  assert {
    condition     = output.api_base_url == null && output.scenario_workflow_arn == null && output.analytics_glue_job_name == null
    error_message = "Disabled services must not advertise an endpoint, workflow or job."
  }
  assert {
    condition = (
      output.scenarios_table_name == run.runtime_on.scenarios_table_name &&
      output.artifacts_bucket_name == run.runtime_on.artifacts_bucket_name &&
      output.artifacts_bucket_arn == run.runtime_on.artifacts_bucket_arn &&
      !aws_s3_bucket.artifacts.force_destroy &&
      aws_s3_bucket_versioning.artifacts.versioning_configuration[0].status == "Enabled" &&
      aws_s3_bucket_public_access_block.artifacts.restrict_public_buckets &&
      aws_budgets_budget.account[0].name == "hydrosim-cloud-account-monthly"
    )
    error_message = "Teardown must retain the protected data stores and the configured budget."
  }
}
