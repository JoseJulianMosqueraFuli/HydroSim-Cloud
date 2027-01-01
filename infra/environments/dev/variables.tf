variable "aws_region" {
  description = "AWS region for the development environment."
  type        = string
}

variable "runtime_enabled" {
  description = "Set false for approved teardown of the dev API, compute, runtime IAM and logs. Keep the bucket, scenario table and configured budget."
  type        = bool
  default     = true
  nullable    = false
}

variable "project_name" {
  description = "Short project identifier used in resource names and tags."
  type        = string
  default     = "hydrosim-cloud"
}

variable "tags" {
  description = "Additional tags applied to development resources."
  type        = map(string)
  default     = {}
}
