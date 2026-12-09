resource "aws_key_pair" "main" {
  key_name   = "${var.project_name}-key"
  public_key = var.public_key
}

# Latest Ubuntu 24.04 LTS (noble) image published by Canonical.
data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"] # Canonical's AWS account

  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

resource "aws_instance" "app" {
  ami                    = data.aws_ami.ubuntu.id
  instance_type          = var.instance_type
  subnet_id              = aws_subnet.public.id
  vpc_security_group_ids = [aws_security_group.app.id]
  key_name               = aws_key_pair.main.key_name
  iam_instance_profile   = aws_iam_instance_profile.ec2.name

  # IMDSv2 only: metadata requests need a session token, which blocks the
  # common SSRF trick of stealing the role's credentials via a plain GET.
  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = 20
    encrypted   = true
  }

  # Minimal on purpose: Ansible does the real configuration in Stage 4.
  user_data = <<-EOT
    #!/bin/bash
    hostnamectl set-hostname ${var.project_name}
  EOT

  # "Latest AMI" moves over time. Without this, a new Ubuntu release would make
  # the next plan want to destroy and recreate the server.
  lifecycle {
    ignore_changes = [ami]
  }

  tags = { Name = "${var.project_name}-server" }
}
