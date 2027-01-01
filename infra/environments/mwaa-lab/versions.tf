terraform {
  required_version = ">= 1.10.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  # Supply the bootstrap bucket and region at init, keeping the dev key separate.
  backend "s3" {
    key          = "hydrosim-cloud/mwaa-lab/terraform.tfstate"
    encrypt      = true
    use_lockfile = true
  }
}
