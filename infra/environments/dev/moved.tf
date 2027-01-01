# Existing dev installations keep their AWS resources when runtime_enabled defaults to true.
moved {
  from = data.archive_file.hydrosim_app
  to   = data.archive_file.hydrosim_app[0]
}

moved {
  from = aws_cloudwatch_log_group.api
  to   = aws_cloudwatch_log_group.api[0]
}

moved {
  from = aws_cloudwatch_log_group.worker
  to   = aws_cloudwatch_log_group.worker[0]
}

moved {
  from = aws_iam_role.api_lambda
  to   = aws_iam_role.api_lambda[0]
}

moved {
  from = aws_iam_role_policy.api_lambda
  to   = aws_iam_role_policy.api_lambda[0]
}

moved {
  from = aws_iam_role.worker_lambda
  to   = aws_iam_role.worker_lambda[0]
}

moved {
  from = aws_iam_role_policy.worker_lambda
  to   = aws_iam_role_policy.worker_lambda[0]
}

moved {
  from = aws_lambda_function.worker
  to   = aws_lambda_function.worker[0]
}

moved {
  from = aws_iam_role.step_functions
  to   = aws_iam_role.step_functions[0]
}

moved {
  from = aws_iam_role_policy.step_functions
  to   = aws_iam_role_policy.step_functions[0]
}

moved {
  from = aws_sfn_state_machine.scenarios
  to   = aws_sfn_state_machine.scenarios[0]
}

moved {
  from = aws_lambda_function.api
  to   = aws_lambda_function.api[0]
}

moved {
  from = aws_apigatewayv2_api.http
  to   = aws_apigatewayv2_api.http[0]
}

moved {
  from = aws_apigatewayv2_integration.api_lambda
  to   = aws_apigatewayv2_integration.api_lambda[0]
}

moved {
  from = aws_apigatewayv2_route.api
  to   = aws_apigatewayv2_route.api[0]
}

moved {
  from = aws_apigatewayv2_stage.default
  to   = aws_apigatewayv2_stage.default[0]
}

moved {
  from = aws_lambda_permission.api_gateway
  to   = aws_lambda_permission.api_gateway[0]
}
