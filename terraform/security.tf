# A security group is a stateful firewall attached to the instance's network
# interface. Everything not explicitly allowed inbound is denied.
resource "aws_security_group" "app" {
  name        = "${var.project_name}-sg"
  description = "InfraPulse server: admin and service ports from allowed_cidr only"
  vpc_id      = aws_vpc.main.id

  tags = { Name = "${var.project_name}-sg" }
}

# One inbound rule per port, all restricted to var.allowed_cidr.
# 9100 (node-exporter) is deliberately absent: Prometheus scrapes it over the
# internal Docker network, so it never needs to be reachable from outside.
locals {
  inbound_ports = {
    ssh        = 22
    app        = 8000
    grafana    = 3000
    prometheus = 9090
  }
}

resource "aws_vpc_security_group_ingress_rule" "allowed" {
  for_each = local.inbound_ports

  security_group_id = aws_security_group.app.id
  description       = "${each.key} from allowed_cidr"
  cidr_ipv4         = var.allowed_cidr
  ip_protocol       = "tcp"
  from_port         = each.value
  to_port           = each.value
}

# Outbound is open so the server can pull packages, Docker images and reach S3.
resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.app.id
  description       = "Allow all outbound"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}
