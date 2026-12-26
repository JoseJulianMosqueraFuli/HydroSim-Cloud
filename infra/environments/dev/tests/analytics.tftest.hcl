mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "111122223333" }
  }
}

variables {
  aws_region = "us-east-1"
}

run "default_has_no_glue" {
  command = plan
  assert {
    condition     = length(aws_glue_job.telemetry) == 0 && length(aws_s3_object.glue) == 0 && length(aws_iam_role.glue) == 0
    error_message = "Glue should be opt-in"
  }
}

run "on_demand" {
  command = plan
  variables { enable_analytics_glue = true }
  assert {
    condition     = length(aws_glue_job.telemetry) == 1 && length(aws_s3_object.glue) == 2 && length(aws_iam_role.glue) == 1
    error_message = "Missing job or packaging"
  }
  assert {
    condition     = aws_glue_job.telemetry[0].timeout == 15 && aws_glue_job.telemetry[0].execution_property[0].max_concurrent_runs == 1 && aws_glue_job.telemetry[0].max_retries == 0 && aws_glue_job.telemetry[0].number_of_workers == 2
    error_message = "Unexpected job capacity"
  }
}
