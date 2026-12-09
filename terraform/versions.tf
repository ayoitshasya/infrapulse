terraform {
  # Floor for the Terraform CLI; older versions lack features used here.
  required_version = ">= 1.5.0"

  required_providers {
    # "~> 6.0" means any 6.x release but never 7.0 (a major bump may break code).
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    # Used only to generate the random suffix for the globally unique S3 name.
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}
