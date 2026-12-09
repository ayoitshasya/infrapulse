variable "region" {
  description = "AWS region to deploy into. The free plan for this project uses ap-south-1 (Mumbai)."
  type        = string
  default     = "ap-south-1"
}

variable "project_name" {
  description = "Short lowercase name used as a prefix in resource names (also part of the S3 bucket name)."
  type        = string
  default     = "infrapulse"

  # S3 bucket names allow only lowercase letters, digits and hyphens.
  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,30}[a-z0-9]$", var.project_name))
    error_message = "project_name must be 3-32 chars: lowercase letters, digits and hyphens, not starting or ending with a hyphen."
  }
}

variable "instance_type" {
  description = "EC2 instance type. Keep t3.micro to stay inside the free plan."
  type        = string
  default     = "t3.micro"
}

variable "allowed_cidr" {
  description = "The ONLY network allowed to reach SSH (22), the app (8000), Grafana (3000) and Prometheus (9090). Use your own public IP, e.g. 203.0.113.7/32. No default on purpose: you must choose."
  type        = string

  validation {
    condition     = can(cidrhost(var.allowed_cidr, 0))
    error_message = "allowed_cidr must be a valid IPv4 CIDR block, e.g. 203.0.113.7/32."
  }

  # Guard rail: opening these ports to the whole internet is never accepted.
  validation {
    condition     = var.allowed_cidr != "0.0.0.0/0"
    error_message = "allowed_cidr must not be 0.0.0.0/0. Restrict it to your own IP, e.g. 203.0.113.7/32."
  }

  # Guard rail: a prefix shorter than /16 means 65,000+ addresses (e.g. 10.0.0.0/8
  # is 16 million). try() turns a malformed value into "false"; the CIDR check
  # above already reports that case.
  validation {
    condition     = try(tonumber(split("/", var.allowed_cidr)[1]) >= 16, false)
    error_message = "allowed_cidr prefix must be /16 or longer (smaller network). Use your own IP, e.g. 203.0.113.7/32."
  }
}

variable "public_key" {
  description = "The SSH PUBLIC key text (contents of a .pub file, starting with ssh-ed25519 or ssh-rsa). Never put a private key here."
  type        = string

  validation {
    condition     = can(regex("^(ssh-(ed25519|rsa)|ecdsa-sha2-nistp[0-9]+) ", var.public_key))
    error_message = "public_key must be an SSH public key (ssh-ed25519 / ssh-rsa / ecdsa). Do not paste a private key."
  }
}

variable "backup_retention_days" {
  description = "Days after which backup objects and old object versions are deleted automatically."
  type        = number
  default     = 30

  validation {
    condition     = var.backup_retention_days >= 1
    error_message = "backup_retention_days must be at least 1."
  }
}
