mock_provider "aws" {}
mock_provider "archive" {}

variables {
  aws_region = "us-east-1"
}

run "dev_defaults" {
  command = plan
  assert {
    condition     = length(aws_budgets_budget.account) == 0 && aws_apigatewayv2_route.api[0].authorization_type == "AWS_IAM"
    error_message = "No budget subscriber by default. Require signed requests."
  }
  assert {
    condition     = aws_s3_bucket_public_access_block.artifacts.block_public_policy && aws_s3_bucket_public_access_block.artifacts.block_public_acls && aws_s3_bucket_versioning.artifacts.versioning_configuration[0].status == "Enabled"
    error_message = "Lab artifacts should be private and versioned."
  }
  assert {
    condition     = aws_lambda_function.worker[0].reserved_concurrent_executions == 1
    error_message = "The worker capacity limit changed."
  }
}

run "monthly_alerts" {
  command = plan
  variables {
    budget_email = "lab@example.invalid"
  }
  assert {
    condition     = aws_budgets_budget.account[0].time_unit == "MONTHLY" && tonumber(aws_budgets_budget.account[0].limit_amount) == 200
    error_message = "Expected a monthly budget of 200 USD."
  }
  assert {
    condition = toset([for notification in aws_budgets_budget.account[0].notification :
      "${notification.notification_type}-${notification.threshold}"
    ]) == toset(["ACTUAL-50", "ACTUAL-80", "ACTUAL-100", "FORECASTED-100"])
    error_message = "Check actual and forecasted thresholds."
  }
}

run "invalid_budget" {
  command = plan
  variables {
    budget_email       = "invalid"
    monthly_budget_usd = -1
  }
  expect_failures = [var.budget_email, var.monthly_budget_usd]
}
