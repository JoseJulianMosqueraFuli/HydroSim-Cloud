variable "budget_email" {
  description = "Email for account-wide budget alerts. Leave null to disable. The address is stored in Terraform state."
  type        = string
  sensitive   = true
  default     = null

  validation {
    condition     = var.budget_email == null || can(regex("^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$", var.budget_email))
    error_message = "Set budget_email to a single email address or leave it null."
  }
}

variable "monthly_budget_usd" {
  description = "Monthly account-wide cost alert target in USD. Alerts do not stop resources."
  type        = number
  default     = 200
  nullable    = false

  validation {
    condition     = var.monthly_budget_usd > 0 && floor(var.monthly_budget_usd * 100) == var.monthly_budget_usd * 100
    error_message = "monthly_budget_usd must be positive with up to two decimal places."
  }
}

# Unfiltered billing scope. Use the lab account, not the organization payer.
resource "aws_budgets_budget" "account" {
  count = var.budget_email == null ? 0 : 1

  name         = "${var.project_name}-account-monthly"
  budget_type  = "COST"
  time_unit    = "MONTHLY"
  limit_unit   = "USD"
  limit_amount = tostring(var.monthly_budget_usd)

  dynamic "notification" {
    for_each = [
      { type = "ACTUAL", threshold = 50 },
      { type = "ACTUAL", threshold = 80 },
      { type = "ACTUAL", threshold = 100 },
      { type = "FORECASTED", threshold = 100 },
    ]
    content {
      notification_type          = notification.value.type
      threshold                  = notification.value.threshold
      comparison_operator        = "GREATER_THAN"
      threshold_type             = "PERCENTAGE"
      subscriber_email_addresses = [var.budget_email]
    }
  }
}
