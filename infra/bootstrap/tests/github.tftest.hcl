mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "111122223333" }
  }
  mock_data "aws_iam_openid_connect_provider" {
    defaults = { client_id_list = ["sts.amazonaws.com"] }
  }
}

variables {
  aws_region = "us-east-1"
  github_oidc = {
    policy_arns = {
      dev-plan        = ["arn:aws:iam::111122223333:policy/hydrosim/dev-read"]
      dev-deploy      = ["arn:aws:iam::111122223333:policy/hydrosim/dev-write"]
      mwaa-lab-plan   = ["arn:aws:iam::111122223333:policy/mwaa-read"]
      mwaa-lab-deploy = ["arn:aws:iam::111122223333:policy/mwaa-write", "arn:aws:iam::111122223333:policy/mwaa-pass-role"]
    }
  }
}

run "disabled" {
  command = plan
  variables {
    github_oidc = null
  }

  assert {
    condition = (
      length(aws_iam_openid_connect_provider.github) == 0 &&
      length(data.aws_iam_openid_connect_provider.github) == 0 &&
      length(aws_iam_role.github) == 0 &&
      length(aws_iam_role_policy.github_backend) == 0 &&
      length(aws_iam_role_policy_attachment.github) == 0 &&
      output.github_oidc_provider_arn == null && length(output.github_roles) == 0
    )
    error_message = "Disabled federation should neither look up an IdP nor create IAM resources."
  }
}

run "reuse_provider_and_pin_trust" {
  command = plan

  assert {
    condition = (
      length(aws_iam_openid_connect_provider.github) == 0 &&
      output.github_oidc_provider_arn == "arn:aws:iam::111122223333:oidc-provider/token.actions.githubusercontent.com" &&
      toset(keys(output.github_roles)) == toset(["dev-plan", "dev-deploy", "mwaa-lab-plan", "mwaa-lab-deploy"])
    )
    error_message = "Opt-in should reuse the account's GitHub provider and expose exactly four roles."
  }

  assert {
    condition = alltrue([for key, role in aws_iam_role.github :
      role.name == "hydrosim-cloud-gh-${key}" && role.max_session_duration == 7200 &&
      jsondecode(role.assume_role_policy).Statement == [{
        Action    = "sts:AssumeRoleWithWebIdentity"
        Effect    = "Allow"
        Principal = { Federated = output.github_oidc_provider_arn }
        Condition = {
          StringEquals = merge({
            "token.actions.githubusercontent.com:aud"                 = "sts.amazonaws.com"
            "token.actions.githubusercontent.com:repository_id"       = "1408005534"
            "token.actions.githubusercontent.com:repository_owner_id" = "56327269"
            "token.actions.githubusercontent.com:ref"                 = "refs/heads/main"
            "token.actions.githubusercontent.com:job_workflow_ref"    = "JoseJulianMosqueraFuli/HydroSim-Cloud/.github/workflows/terraform-aws.yml@refs/heads/main"
            "token.actions.githubusercontent.com:sub"                 = endswith(key, "-plan") ? "repo:JoseJulianMosqueraFuli@56327269/HydroSim-Cloud@1408005534:ref:refs/heads/main" : "repo:JoseJulianMosqueraFuli@56327269/HydroSim-Cloud@1408005534:environment:aws-${trimsuffix(key, "-deploy")}"
            }, endswith(key, "-plan") ? {} : {
            "token.actions.githubusercontent.com:environment" = "aws-${trimsuffix(key, "-deploy")}"
          })
        }
      }]
    ])
    error_message = "Use exact immutable subjects, main, the reusable workflow and the matching protected deployment environment."
  }

  assert {
    condition = length(aws_iam_role_policy_attachment.github) == 5 && alltrue([
      for attachment in aws_iam_role_policy_attachment.github :
      contains(var.github_oidc.policy_arns[trimprefix(attachment.role, "hydrosim-cloud-gh-")], attachment.policy_arn)
    ])
    error_message = "Only attach the explicitly approved policy set for each role."
  }
}

run "scope_backend_permissions" {
  command = plan

  assert {
    condition = length(aws_iam_role_policy.github_backend) == 4 && alltrue([
      for key, item in aws_iam_role_policy.github_backend : (
        item.role == "hydrosim-cloud-gh-${key}" &&
        length([for s in jsondecode(item.policy).Statement : s if s.Effect == "Allow"]) == 3 &&
        jsondecode(item.policy).Statement[0].Resource == "arn:aws:s3:::hydrosim-cloud-tfstate-111122223333-us-east-1" &&
        jsondecode(item.policy).Statement[0].Effect == "Allow" &&
        jsondecode(item.policy).Statement[0].Action == "s3:ListBucket" &&
        !can(jsondecode(item.policy).Statement[0].Condition) &&
        jsondecode(item.policy).Statement[1].Resource == "arn:aws:s3:::hydrosim-cloud-tfstate-111122223333-us-east-1/hydrosim-cloud/${startswith(key, "dev-") ? "dev" : "mwaa-lab"}/terraform.tfstate" &&
        toset(jsondecode(item.policy).Statement[1].Action) == toset(endswith(key, "-plan") ? ["s3:GetObject"] : ["s3:GetObject", "s3:PutObject"]) &&
        jsondecode(item.policy).Statement[2].Resource == "${jsondecode(item.policy).Statement[1].Resource}.tflock" &&
        toset(jsondecode(item.policy).Statement[2].Action) == toset(["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]) &&
        jsondecode(item.policy).Statement[3].Effect == "Deny" &&
        jsondecode(item.policy).Statement[3].Resource == jsondecode(item.policy).Statement[1].Resource &&
        jsondecode(item.policy).Statement[3].NotAction == jsondecode(item.policy).Statement[1].Action &&
        jsondecode(item.policy).Statement[4].Effect == "Deny" &&
        jsondecode(item.policy).Statement[4].Action == "s3:*" &&
        endswith(jsondecode(item.policy).Statement[4].Resource, "/hydrosim-cloud/${startswith(key, "dev-") ? "mwaa-lab" : "dev"}/*") &&
        jsondecode(item.policy).Statement[5].Resource == jsondecode(item.policy).Statement[0].Resource &&
        jsondecode(item.policy).Statement[5].Effect == "Deny" &&
        jsondecode(item.policy).Statement[5].Action == "s3:ListBucketVersions" &&
        jsondecode(item.policy).Statement[5].Condition.StringNotEquals["s3:prefix"] == [
          "hydrosim-cloud/${startswith(key, "dev-") ? "dev" : "mwaa-lab"}/terraform.tfstate",
          "hydrosim-cloud/${startswith(key, "dev-") ? "dev" : "mwaa-lab"}/terraform.tfstate.tflock"
        ]
      )
    ])
    error_message = "List the dedicated bucket for initialization. Isolate object access by target. Only deployment writes state. Only lock files permit deletion."
  }
}

run "create_provider" {
  command = plan
  variables {
    github_oidc = merge(var.github_oidc, { create_provider = true })
  }
  assert {
    condition = (
      length(data.aws_iam_openid_connect_provider.github) == 0 &&
      length(aws_iam_openid_connect_provider.github) == 1 &&
      aws_iam_openid_connect_provider.github[0].url == "https://token.actions.githubusercontent.com" &&
      toset(aws_iam_openid_connect_provider.github[0].client_id_list) == toset(["sts.amazonaws.com"])
    )
    error_message = "Only create the GitHub IdP when explicitly requested."
  }
}

run "explicit_legacy_format" {
  command = plan
  variables {
    github_oidc = merge(var.github_oidc, { subject_format = "legacy" })
  }
  assert {
    condition = (
      output.github_roles["dev-plan"].subject == "repo:JoseJulianMosqueraFuli/HydroSim-Cloud:ref:refs/heads/main" &&
      output.github_roles["mwaa-lab-deploy"].subject == "repo:JoseJulianMosqueraFuli/HydroSim-Cloud:environment:aws-mwaa-lab" &&
      jsondecode(aws_iam_role.github["dev-plan"].assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:repository_id"] == "1408005534"
    )
    error_message = "Legacy format changes only the subject syntax."
  }
}

run "reject_unknown_audience" {
  command = plan
  override_data {
    target = data.aws_iam_openid_connect_provider.github
    values = { client_id_list = ["wrong.example"] }
  }
  expect_failures = [data.aws_iam_openid_connect_provider.github]
}

run "reject_unrecognized_format" {
  command = plan
  variables {
    github_oidc = merge(var.github_oidc, { subject_format = "*" })
  }
  expect_failures = [var.github_oidc]
}

run "reject_overlapping_policies" {
  command = plan
  variables {
    github_oidc = {
      policy_arns = merge(var.github_oidc.policy_arns, { dev-plan = var.github_oidc.policy_arns["mwaa-lab-deploy"] })
    }
  }
  expect_failures = [var.github_oidc]
}

run "reject_empty_policies" {
  command = plan
  variables {
    github_oidc = { policy_arns = merge(var.github_oidc.policy_arns, { dev-plan = [] }) }
  }
  expect_failures = [var.github_oidc]
}

run "reject_aws_managed_policy" {
  command = plan
  variables {
    github_oidc = { policy_arns = merge(var.github_oidc.policy_arns, { dev-plan = ["arn:aws:iam::aws:policy/ReadOnlyAccess"] }) }
  }
  expect_failures = [var.github_oidc]
}

run "reject_admin" {
  command = plan
  variables {
    github_oidc = { policy_arns = merge(var.github_oidc.policy_arns, { dev-deploy = ["arn:aws:iam::111122223333:policy/hydrosim/AdministratorAccess"] }) }
  }
  expect_failures = [var.github_oidc]
}

run "reject_other_account" {
  command = plan
  variables {
    github_oidc = { policy_arns = merge(var.github_oidc.policy_arns, { dev-plan = ["arn:aws:iam::444444444444:policy/Read"] }) }
  }
  expect_failures = [var.github_oidc]
}

run "reject_missing_role" {
  command = plan
  variables {
    github_oidc = { policy_arns = { for k, v in var.github_oidc.policy_arns : k => v if k != "dev-plan" } }
  }
  expect_failures = [var.github_oidc]
}

run "reject_wildcard_policy" {
  command = plan
  variables {
    github_oidc = { policy_arns = merge(var.github_oidc.policy_arns, { dev-plan = ["arn:aws:iam::111122223333:policy/hydrosim-*"] }) }
  }
  expect_failures = [var.github_oidc]
}
