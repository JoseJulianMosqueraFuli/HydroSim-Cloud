mock_provider "aws" {
  mock_data "aws_s3_bucket" {
    defaults = {
      arn           = "arn:aws:s3:::hydrosim-cloud-artifacts-111122223333-us-east-1"
      bucket_region = "us-east-1"
    }
  }
  mock_data "aws_security_group" {
    defaults = { vpc_id = "vpc-0123456789abcdef0" }
  }
  mock_data "aws_subnet" {
    defaults = {
      owner_id                = "111122223333"
      vpc_id                  = "vpc-0123456789abcdef0"
      availability_zone       = "us-east-1a"
      map_public_ip_on_launch = false
    }
  }
  mock_data "aws_route_table" {
    defaults = { routes = [] }
  }
}

run "disabled" {
  command = plan
  assert {
    condition = (
      length(aws_mwaa_environment.small) == 0 && length(aws_s3_object.dag) == 0 &&
      length(aws_cloudwatch_log_group.mwaa) == 0 && length(aws_iam_role.execution) == 0
    )
    error_message = "MWAA must be opt-in."
  }
}

run "private_small" {
  command = plan
  variables {
    lab = {
      account_id         = "111122223333"
      window_id          = "demo01"
      private_subnet_ids = ["subnet-0123456789abcdef0", "subnet-0123456789abcdef1"]
      security_group_id  = "sg-0123456789abcdef0"
    }
  }
  override_data {
    target = data.aws_subnet.private["subnet-0123456789abcdef1"]
    values = {
      owner_id                = "111122223333"
      vpc_id                  = "vpc-0123456789abcdef0"
      availability_zone       = "us-east-1b"
      map_public_ip_on_launch = false
    }
  }
  assert {
    condition = (
      aws_mwaa_environment.small[0].environment_class == "mw1.small" &&
      aws_mwaa_environment.small[0].airflow_version == "3.2.1" &&
      aws_mwaa_environment.small[0].max_workers == 1 &&
      aws_mwaa_environment.small[0].webserver_access_mode == "PRIVATE_ONLY" &&
      aws_s3_object.dag[0].key == "labs/hydrosim-cloud-small-demo01/dags/hydrosim_glue.py" &&
      length(aws_cloudwatch_log_group.mwaa) == 2
    )
    error_message = "Keep MWAA Small private and bounded."
  }
  assert {
    condition = (
      jsondecode(aws_iam_role_policy.execution[0].policy).Statement[0].Resource ==
      "arn:aws:glue:us-east-1:111122223333:job/hydrosim-cloud-telemetry-dev"
    )
    error_message = "The DAG may only start its dev Glue job."
  }
}

run "reject_same_zone" {
  command = plan
  variables {
    lab = {
      account_id         = "111122223333"
      window_id          = "demo01"
      private_subnet_ids = ["subnet-0123456789abcdef0", "subnet-0123456789abcdef1"]
      security_group_id  = "sg-0123456789abcdef0"
    }
  }
  expect_failures = [aws_mwaa_environment.small]
}

run "reject_internet_gateway" {
  command = plan
  variables {
    lab = {
      account_id         = "111122223333"
      window_id          = "demo01"
      private_subnet_ids = ["subnet-0123456789abcdef0", "subnet-0123456789abcdef1"]
      security_group_id  = "sg-0123456789abcdef0"
    }
  }
  override_data {
    target = data.aws_subnet.private["subnet-0123456789abcdef1"]
    values = {
      owner_id                = "111122223333"
      vpc_id                  = "vpc-0123456789abcdef0"
      availability_zone       = "us-east-1b"
      map_public_ip_on_launch = false
    }
  }
  override_data {
    target = data.aws_route_table.private["subnet-0123456789abcdef1"]
    values = { routes = [{ gateway_id = "igw-0123456789abcdef0" }] }
  }
  expect_failures = [aws_mwaa_environment.small]
}
