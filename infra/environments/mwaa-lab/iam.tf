locals {
  environment_arn = local.enabled ? "arn:aws:airflow:${local.region}:${var.lab.account_id}:environment/${local.name}" : null
}

resource "aws_iam_role" "execution" {
  count = local.enabled ? 1 : 0
  name  = "${local.name}-execution"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = ["airflow.amazonaws.com", "airflow-env.amazonaws.com"] }
      Action    = "sts:AssumeRole"
      Condition = {
        ArnEquals    = { "aws:SourceArn" = local.environment_arn }
        StringEquals = { "aws:SourceAccount" = var.lab.account_id }
      }
    }]
  })
}

resource "aws_iam_role_policy" "execution" {
  count = local.enabled ? 1 : 0
  name  = "mwaa-glue-replay"
  role  = aws_iam_role.execution[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["glue:GetJob", "glue:StartJobRun", "glue:GetJobRun"]
        Resource = "arn:aws:glue:${local.region}:${var.lab.account_id}:job/${local.job_name}"
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetBucketLocation", "s3:GetBucketVersioning", "s3:GetBucketPublicAccessBlock"]
        Resource = "arn:aws:s3:::${local.bucket}"
      },
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucket", "s3:ListBucketVersions"]
        Resource = "arn:aws:s3:::${local.bucket}"
        Condition = { StringLike = {
          "s3:prefix" = [local.dag_path, "${local.dag_path}/*"]
        } }
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:GetObjectVersion"]
        Resource = "arn:aws:s3:::${local.bucket}/${local.dag_path}/hydrosim_glue.py"
      },
      {
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = "arn:aws:s3:::${local.bucket}/analytics/reports/*.json"
      },
      {
        Effect   = "Allow"
        Action   = "airflow:PublishMetrics"
        Resource = local.environment_arn
      },
      {
        Effect = "Allow"
        Action = [
          "logs:CreateLogStream", "logs:CreateLogGroup", "logs:PutLogEvents", "logs:GetLogEvents",
          "logs:GetLogRecord", "logs:GetLogGroupFields", "logs:GetQueryResults", "logs:DescribeLogStreams",
        ]
        Resource = "arn:aws:logs:${local.region}:${var.lab.account_id}:log-group:airflow-${local.name}-*"
      },
      {
        Effect   = "Allow"
        Action   = ["logs:DescribeLogGroups", "s3:GetAccountPublicAccessBlock", "cloudwatch:PutMetricData"]
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = [
          "sqs:ChangeMessageVisibility", "sqs:DeleteMessage", "sqs:GetQueueAttributes",
          "sqs:GetQueueUrl", "sqs:ReceiveMessage", "sqs:SendMessage",
        ]
        Resource = "arn:aws:sqs:${local.region}:*:airflow-celery-*"
      },
      # MWAA's AWS-owned key is outside the lab account and used through SQS only.
      {
        Effect      = "Allow"
        Action      = ["kms:Decrypt", "kms:DescribeKey", "kms:GenerateDataKey*", "kms:Encrypt"]
        NotResource = "arn:aws:kms:*:${var.lab.account_id}:key/*"
        Condition   = { StringEquals = { "kms:ViaService" = "sqs.${local.region}.amazonaws.com" } }
      }
    ]
  })
}
