# Security group = network firewall (who can connect TO the server).
# IAM role = identity (what the server may DO in AWS). They are independent.

# Trust policy: only the EC2 service may assume this role.
data "aws_iam_policy_document" "ec2_assume" {
  statement {
    sid     = "AllowEc2ToAssumeRole"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "ec2" {
  name               = "${var.project_name}-ec2-role"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume.json
}

# Permissions policy: least privilege, backup bucket only, no wildcard resources.
data "aws_iam_policy_document" "backup_access" {
  # Listing is a bucket-level action, so it targets the bucket ARN itself.
  statement {
    sid       = "ListBackupBucket"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.backups.arn]
  }

  # Upload and download are object-level actions, so they target objects in
  # the bucket ("/*" is the object path inside this one bucket, not "all resources").
  # No s3:DeleteObject: a compromised server cannot erase its own backups.
  statement {
    sid       = "ReadWriteBackupObjects"
    effect    = "Allow"
    actions   = ["s3:PutObject", "s3:GetObject"]
    resources = ["${aws_s3_bucket.backups.arn}/*"]
  }
}

resource "aws_iam_role_policy" "backup_access" {
  name   = "${var.project_name}-backup-access"
  role   = aws_iam_role.ec2.id
  policy = data.aws_iam_policy_document.backup_access.json
}

# EC2 cannot use a role directly; the instance profile is the wrapper that
# hands the role's temporary credentials to the instance.
resource "aws_iam_instance_profile" "ec2" {
  name = "${var.project_name}-ec2-profile"
  role = aws_iam_role.ec2.name
}
