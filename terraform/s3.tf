# Random suffix: S3 bucket names are unique across ALL AWS accounts worldwide.
resource "random_id" "bucket_suffix" {
  byte_length = 4
}

resource "aws_s3_bucket" "backups" {
  bucket = "${var.project_name}-backups-${random_id.bucket_suffix.hex}"

  tags = { Name = "${var.project_name}-backups" }
}

# Versioning keeps old copies, so an overwrite or delete by mistake is recoverable.
resource "aws_s3_bucket_versioning" "backups" {
  bucket = aws_s3_bucket.backups.id

  versioning_configuration {
    status = "Enabled"
  }
}

# Encrypt at rest with S3-managed keys (AES-256). No key management cost.
resource "aws_s3_bucket_server_side_encryption_configuration" "backups" {
  bucket = aws_s3_bucket.backups.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# Backups are private. All four settings on, so no ACL or policy can expose them.
resource "aws_s3_bucket_public_access_block" "backups" {
  bucket = aws_s3_bucket.backups.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "backups" {
  bucket = aws_s3_bucket.backups.id

  # Lifecycle needs versioning set up first.
  depends_on = [aws_s3_bucket_versioning.backups]

  # Keeps storage (and cost) from growing forever.
  rule {
    id     = "expire-old-backups"
    status = "Enabled"

    filter {} # applies to every object

    # In a versioned bucket this adds a delete marker to the current version...
    expiration {
      days = var.backup_retention_days
    }

    # ...and this permanently removes the replaced/hidden versions.
    noncurrent_version_expiration {
      noncurrent_days = var.backup_retention_days
    }

    # Half-finished uploads are invisible but still billed; clean them up.
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }

  # Separate rule: AWS does not allow "days" and delete-marker clean-up in one
  # expiration block. This removes orphaned delete markers left by the rule above.
  rule {
    id     = "remove-orphan-delete-markers"
    status = "Enabled"

    filter {}

    expiration {
      expired_object_delete_marker = true
    }
  }
}

# HTTPS only: deny any request that arrives over plain HTTP.
# An explicit Deny always wins over any Allow, so this cannot be undone by the
# IAM role policy. It does not conflict with the public access block (that blocks
# PUBLIC policies; this one only denies) and the instance's AWS CLI/SDK calls
# already use HTTPS, so the EC2 role keeps working.
data "aws_iam_policy_document" "backups_tls_only" {
  statement {
    sid     = "DenyInsecureTransport"
    effect  = "Deny"
    actions = ["s3:*"]

    resources = [
      aws_s3_bucket.backups.arn,
      "${aws_s3_bucket.backups.arn}/*",
    ]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "backups_tls_only" {
  bucket = aws_s3_bucket.backups.id
  policy = data.aws_iam_policy_document.backups_tls_only.json

  # Apply the public access block first; AWS can reject simultaneous
  # policy and block changes on the same bucket.
  depends_on = [aws_s3_bucket_public_access_block.backups]
}
