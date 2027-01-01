variable "enable_analytics_glue" {
  type        = bool
  default     = false
  description = "Install the optional telemetry batch job. No schedule, MWAA or EMR resources."
}

locals {
  glue_enabled    = var.runtime_enabled && var.enable_analytics_glue
  glue_log_prefix = "/aws-glue/${var.project_name}-telemetry-dev"
  glue_objects = local.glue_enabled ? {
    "telemetry.py" = {
      path = "${path.module}/../../../jobs/telemetry.py"
      hash = filesha256("${path.module}/../../../jobs/telemetry.py")
    }
    "contract.zip" = {
      path = data.archive_file.telemetry[0].output_path
      hash = data.archive_file.telemetry[0].output_sha256
    }
  } : {}
}

data "archive_file" "telemetry" {
  count       = local.glue_enabled ? 1 : 0
  type        = "zip"
  output_path = "${path.module}/.terraform/hydrosim-contract.zip"
  source {
    filename = "hydrosim/__init__.py"
    content  = file("${path.module}/../../../hydrosim/__init__.py")
  }
  source {
    filename = "hydrosim/telemetry.py"
    content  = file("${path.module}/../../../hydrosim/telemetry.py")
  }
}

resource "aws_s3_object" "glue" {
  for_each    = local.glue_objects
  bucket      = aws_s3_bucket.artifacts.id
  key         = "analytics/jobs/${each.key}"
  source      = each.value.path
  source_hash = each.value.hash
  depends_on  = [aws_s3_bucket_versioning.artifacts, aws_s3_bucket_server_side_encryption_configuration.artifacts]
}

resource "aws_cloudwatch_log_group" "glue" {
  for_each          = local.glue_enabled ? toset(["error", "output"]) : toset([])
  name              = "${local.glue_log_prefix}/${each.key}"
  retention_in_days = 7
}

resource "aws_iam_role" "glue" {
  count = local.glue_enabled ? 1 : 0
  name  = "${var.project_name}-telemetry-glue-dev"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "glue.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "glue" {
  count = local.glue_enabled ? 1 : 0
  name  = "${var.project_name}-telemetry-access-dev"
  role  = aws_iam_role.glue[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = [for log in aws_cloudwatch_log_group.glue : "${log.arn}:*"]
      },
      {
        Effect   = "Allow"
        Action   = "s3:GetBucketLocation"
        Resource = aws_s3_bucket.artifacts.arn
      },
      {
        Effect    = "Allow"
        Action    = "s3:ListBucket"
        Resource  = aws_s3_bucket.artifacts.arn
        Condition = { StringLike = { "s3:prefix" = ["analytics", "analytics/*"] } }
      },
      {
        Effect = "Allow"
        Action = "s3:GetObject"
        Resource = [
          "${aws_s3_bucket.artifacts.arn}/analytics/jobs/contract.zip",
          "${aws_s3_bucket.artifacts.arn}/analytics/jobs/telemetry.py",
          "${aws_s3_bucket.artifacts.arn}/analytics/raw/*/events.jsonl",
        ]
      },
      {
        Effect = "Allow"
        Action = [
          "s3:GetObject", "s3:PutObject", "s3:DeleteObject",
          "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts",
        ]
        Resource = [
          for layer in ["silver", "gold", "quarantine", "reports", "tmp"] :
          "${aws_s3_bucket.artifacts.arn}/analytics/${layer}/*"
        ]
      }
    ]
  })
}

resource "aws_glue_job" "telemetry" {
  count             = local.glue_enabled ? 1 : 0
  name              = "${var.project_name}-telemetry-dev"
  role_arn          = aws_iam_role.glue[0].arn
  glue_version      = "5.1"
  number_of_workers = 2
  worker_type       = "G.1X"
  timeout           = 15
  max_retries       = 0

  execution_property {
    max_concurrent_runs = 1
  }

  command {
    name            = "glueetl"
    python_version  = "3"
    script_location = "s3://${aws_s3_bucket.artifacts.id}/${aws_s3_object.glue["telemetry.py"].key}"
  }
  non_overridable_arguments = {
    "--bucket"                 = aws_s3_bucket.artifacts.id
    "--extra-py-files"         = "s3://${aws_s3_bucket.artifacts.id}/${aws_s3_object.glue["contract.zip"].key}"
    "--TempDir"                = "s3://${aws_s3_bucket.artifacts.id}/analytics/tmp/"
    "--custom-logGroup-prefix" = local.glue_log_prefix
    "--job-bookmark-option"    = "job-bookmark-disable"
  }
  depends_on = [aws_iam_role_policy.glue]
}

output "analytics_glue_job_name" {
  value       = one(aws_glue_job.telemetry[*].name)
  description = "Optional manual Spark job for a --batch_id uploaded by the lab."
}
