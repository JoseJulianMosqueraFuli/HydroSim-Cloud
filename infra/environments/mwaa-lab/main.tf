variable "lab" {
  description = "Opt in with one approved lab window. Leave null to plan zero resources."
  type = object({
    account_id         = string
    aws_region         = optional(string, "us-east-1")
    project_name       = optional(string, "hydrosim-cloud")
    window_id          = string
    private_subnet_ids = set(string)
    security_group_id  = string
  })
  default = null

  validation {
    condition = var.lab == null ? true : (
      can(regex("^[0-9]{12}$", var.lab.account_id)) &&
      can(regex("^[a-z]{2}-[a-z]+-[0-9]+$", var.lab.aws_region)) &&
      can(regex("^[a-z][a-z0-9-]{1,29}$", var.lab.project_name)) &&
      can(regex("^[a-z0-9][a-z0-9-]{0,15}$", var.lab.window_id)) &&
      length(var.lab.private_subnet_ids) == 2 &&
      alltrue([for id in var.lab.private_subnet_ids : can(regex("^subnet-[0-9a-f]+$", id))]) &&
      can(regex("^sg-[0-9a-f]+$", var.lab.security_group_id))
    )
    error_message = "Check account, region, project, window ID, two distinct subnet IDs and security group ID."
  }
}

locals {
  enabled  = var.lab != null
  region   = local.enabled ? var.lab.aws_region : "us-east-1"
  name     = local.enabled ? "${var.lab.project_name}-small-${var.lab.window_id}" : null
  bucket   = local.enabled ? "${var.lab.project_name}-artifacts-${var.lab.account_id}-${local.region}" : null
  job_name = local.enabled ? "${var.lab.project_name}-telemetry-dev" : null
  dag_path = local.enabled ? "labs/${local.name}/dags" : null
  dag_file = "${path.module}/../../../dags/hydrosim_glue.py"
}

provider "aws" {
  region              = local.region
  allowed_account_ids = local.enabled ? [var.lab.account_id] : null
  default_tags {
    tags = {
      Project     = local.enabled ? var.lab.project_name : "hydrosim-cloud"
      Environment = "mwaa-lab"
      ManagedBy   = "Terraform"
    }
  }
}

data "aws_s3_bucket" "dev" {
  count  = local.enabled ? 1 : 0
  bucket = local.bucket
}

data "aws_security_group" "mwaa" {
  count = local.enabled ? 1 : 0
  id    = var.lab.security_group_id
}

data "aws_subnet" "private" {
  for_each = local.enabled ? var.lab.private_subnet_ids : toset([])
  id       = each.value
}

# Require an explicit route-table association so a private subnet can be checked.
data "aws_route_table" "private" {
  for_each  = data.aws_subnet.private
  subnet_id = each.key
}

resource "aws_s3_object" "dag" {
  count       = local.enabled ? 1 : 0
  bucket      = data.aws_s3_bucket.dev[0].bucket
  key         = "${local.dag_path}/hydrosim_glue.py"
  source      = local.dag_file
  source_hash = filesha256(local.dag_file)

  lifecycle {
    precondition {
      condition     = data.aws_s3_bucket.dev[0].bucket_region == local.region
      error_message = "The dev bucket and MWAA must be in the same region."
    }
  }
}

resource "aws_cloudwatch_log_group" "mwaa" {
  for_each          = local.enabled ? toset(["DAGProcessing", "Task"]) : toset([])
  name              = "airflow-${local.name}-${each.key}"
  retention_in_days = 3
}

resource "aws_mwaa_environment" "small" {
  count                 = local.enabled ? 1 : 0
  name                  = local.name
  environment_class     = "mw1.small"
  airflow_version       = "3.2.1"
  schedulers            = 2
  min_webservers        = 2
  max_webservers        = 2
  min_workers           = 1
  max_workers           = 1
  webserver_access_mode = "PRIVATE_ONLY"
  endpoint_management   = "SERVICE"
  execution_role_arn    = aws_iam_role.execution[0].arn
  source_bucket_arn     = data.aws_s3_bucket.dev[0].arn
  dag_s3_path           = local.dag_path

  network_configuration {
    security_group_ids = [var.lab.security_group_id]
    subnet_ids         = var.lab.private_subnet_ids
  }

  logging_configuration {
    dag_processing_logs {
      enabled   = true
      log_level = "WARNING"
    }
    task_logs {
      enabled   = true
      log_level = "INFO"
    }
  }

  lifecycle {
    precondition {
      condition = length(toset([for subnet in data.aws_subnet.private : subnet.availability_zone])) == 2 && alltrue([
        for subnet in data.aws_subnet.private :
        subnet.vpc_id == data.aws_security_group.mwaa[0].vpc_id &&
        subnet.owner_id == var.lab.account_id && !subnet.map_public_ip_on_launch
      ])
      error_message = "Use two private subnets in different AZs, owned by this account, in the MWAA security group's VPC."
    }
    precondition {
      condition = alltrue(flatten([
        for table in data.aws_route_table.private : [
          for route in table.routes : !startswith(coalesce(route.gateway_id, "none"), "igw-")
        ]
      ]))
      error_message = "A subnet with a direct route to an Internet Gateway is not private."
    }
  }

  depends_on = [aws_iam_role_policy.execution, aws_s3_object.dag, aws_cloudwatch_log_group.mwaa]
}

output "environment_name" {
  value = one(aws_mwaa_environment.small[*].name)
}

output "webserver_url" {
  value = one(aws_mwaa_environment.small[*].webserver_url)
}
