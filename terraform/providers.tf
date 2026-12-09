provider "aws" {
  region = var.region

  # Applied to every taggable resource automatically, so nothing is forgotten.
  # Tags make cost reports and clean-up by project possible.
  default_tags {
    tags = {
      Project   = "infrapulse"
      ManagedBy = "terraform"
    }
  }
}
