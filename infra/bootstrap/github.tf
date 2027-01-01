# Opt in only after reviewing the four sets of customer-managed policies.
# ARN validation does not check policy contents or prevent later version changes.
variable "github_oidc" {
  description = "GitHub federation for this repository. Null disables it. Reuse an existing GitHub IdP unless create_provider is true."
  type = object({
    create_provider = optional(bool, false)
    subject_format  = optional(string, "immutable")
    policy_arns     = map(set(string))
  })
  default = null

  validation {
    condition     = var.github_oidc == null ? true : contains(["immutable", "legacy"], var.github_oidc.subject_format)
    error_message = "Use immutable or explicitly select legacy for a repository issuing name-only subjects."
  }

  validation {
    condition = var.github_oidc == null ? true : try(
      toset(keys(var.github_oidc.policy_arns)) == toset(keys(local.github_targets)) &&
      alltrue([for arns in var.github_oidc.policy_arns : length(arns) >= 1 && length(arns) <= 20]),
      false
    )
    error_message = "Provide 1–20 approved policy ARNs for each of dev-plan, dev-deploy, mwaa-lab-plan and mwaa-lab-deploy."
  }

  validation {
    condition = var.github_oidc == null ? true : try(alltrue(flatten([
      for arns in var.github_oidc.policy_arns : [
        for arn in arns :
        can(regex("^arn:aws:iam::${data.aws_caller_identity.current.account_id}:policy/([A-Za-z0-9+=,.@_-]+/)*[A-Za-z0-9+=,.@_-]{1,128}$", arn)) &&
        !endswith(lower(arn), "/administratoraccess")
      ]
    ])), false)
    error_message = "Use only explicit customer-managed policy ARNs in the bootstrap account. AdministratorAccess is forbidden."
  }

  validation {
    condition = var.github_oidc == null ? true : try(length(setintersection(
      setunion(var.github_oidc.policy_arns["dev-plan"], var.github_oidc.policy_arns["mwaa-lab-plan"]),
      setunion(var.github_oidc.policy_arns["dev-deploy"], var.github_oidc.policy_arns["mwaa-lab-deploy"])
    )) == 0, false)
    error_message = "Plan and deployment must use separate policy ARNs, including across targets."
  }
}

locals {
  github_targets = {
    dev-plan        = "dev"
    dev-deploy      = "dev"
    mwaa-lab-plan   = "mwaa-lab"
    mwaa-lab-deploy = "mwaa-lab"
  }

  github_issuer    = "token.actions.githubusercontent.com"
  github_audience  = "sts.amazonaws.com"
  github_ref       = "refs/heads/main"
  github_repo      = "JoseJulianMosqueraFuli/HydroSim-Cloud"
  github_repo_id   = "1408005534"
  github_owner_id  = "56327269"
  github_immutable = "JoseJulianMosqueraFuli@${local.github_owner_id}/HydroSim-Cloud@${local.github_repo_id}"
  github_subject   = try(var.github_oidc.subject_format, "immutable") == "legacy" ? local.github_repo : local.github_immutable

  github_roles = var.github_oidc == null ? {} : {
    for key, target in local.github_targets : key => {
      target        = target
      environment   = "aws-${target}"
      deploy        = endswith(key, "-deploy")
      subject       = "repo:${local.github_subject}:${endswith(key, "-deploy") ? "environment:aws-${target}" : "ref:${local.github_ref}"}"
      state_key     = "hydrosim-cloud/${target}/terraform.tfstate"
      state_actions = endswith(key, "-deploy") ? ["s3:GetObject", "s3:PutObject"] : ["s3:GetObject"]
    }
  }
  github_attachments = flatten([
    for key in keys(local.github_roles) : [
      for arn in var.github_oidc.policy_arns[key] : { key = key, arn = arn }
    ]
  ])
  github_bucket_arn = "arn:aws:s3:::${aws_s3_bucket.terraform_state.bucket}"
  github_idp_arn    = one(concat(aws_iam_openid_connect_provider.github[*].arn, data.aws_iam_openid_connect_provider.github[*].arn))
}

resource "aws_iam_openid_connect_provider" "github" {
  count = try(var.github_oidc.create_provider, false) ? 1 : 0

  url            = "https://${local.github_issuer}"
  client_id_list = [local.github_audience]
}

data "aws_iam_openid_connect_provider" "github" {
  count = try(!var.github_oidc.create_provider, false) ? 1 : 0

  arn = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:oidc-provider/${local.github_issuer}"

  lifecycle {
    postcondition {
      condition     = contains(self.client_id_list, local.github_audience)
      error_message = "The existing GitHub OIDC provider must already trust the sts.amazonaws.com audience."
    }
  }
}

resource "aws_iam_role" "github" {
  for_each = local.github_roles

  name                 = "${var.project_name}-gh-${each.key}"
  max_session_duration = 7200
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = local.github_idp_arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = merge({
          "${local.github_issuer}:aud"                 = local.github_audience
          "${local.github_issuer}:sub"                 = each.value.subject
          "${local.github_issuer}:repository_id"       = local.github_repo_id
          "${local.github_issuer}:repository_owner_id" = local.github_owner_id
          "${local.github_issuer}:ref"                 = local.github_ref
          "${local.github_issuer}:job_workflow_ref"    = "${local.github_repo}/.github/workflows/terraform-aws.yml@${local.github_ref}"
          }, each.value.deploy ? {
          "${local.github_issuer}:environment" = each.value.environment
        } : {})
      }
    }]
  })
}

resource "aws_iam_role_policy" "github_backend" {
  for_each = local.github_roles

  name = "terraform-backend"
  role = aws_iam_role.github[each.key].name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      # Terraform lists env:/ workspaces. HeadObject also needs ListBucket to
      # distinguish missing state (404) from denied access (403) on first init.
      {
        Sid      = "ListStateBucket"
        Effect   = "Allow"
        Action   = "s3:ListBucket"
        Resource = local.github_bucket_arn
      },
      {
        Sid      = "State"
        Effect   = "Allow"
        Action   = each.value.state_actions
        Resource = "${local.github_bucket_arn}/${each.value.state_key}"
      },
      {
        Sid      = "Lock"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = "${local.github_bucket_arn}/${each.value.state_key}.tflock"
      },
      # Keep broader grants in infrastructure policies from extending state access.
      {
        Sid       = "ProtectState"
        Effect    = "Deny"
        NotAction = each.value.state_actions
        Resource  = "${local.github_bucket_arn}/${each.value.state_key}"
      },
      {
        Sid      = "IsolateOtherTarget"
        Effect   = "Deny"
        Action   = "s3:*"
        Resource = "${local.github_bucket_arn}/hydrosim-cloud/${each.value.target == "dev" ? "mwaa-lab" : "dev"}/*"
      },
      {
        Sid       = "RestrictVersionListing"
        Effect    = "Deny"
        Action    = "s3:ListBucketVersions"
        Resource  = local.github_bucket_arn
        Condition = { StringNotEquals = { "s3:prefix" = [each.value.state_key, "${each.value.state_key}.tflock"] } }
      }
    ]
  })
}

resource "aws_iam_role_policy_attachment" "github" {
  for_each = { for item in local.github_attachments : "${item.key}:${item.arn}" => item }

  role       = aws_iam_role.github[each.value.key].name
  policy_arn = each.value.arn

  depends_on = [aws_iam_role_policy.github_backend]
}

output "github_oidc_provider_arn" {
  description = "GitHub OIDC identity provider ARN, or null when disabled."
  value       = local.github_idp_arn
}

output "github_roles" {
  description = "GitHub IAM role names, ARNs and exact subjects by target and operation."
  value = {
    for key, role in aws_iam_role.github : key => {
      name    = role.name
      arn     = role.arn
      subject = local.github_roles[key].subject
    }
  }
}
