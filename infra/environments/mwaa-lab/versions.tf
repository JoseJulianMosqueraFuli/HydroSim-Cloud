terraform {
  required_version = ">= 1.10.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  # Keep local state separate from the protected dev resources.
  backend "local" {
    path = "mwaa-lab.tfstate"
  }
}
