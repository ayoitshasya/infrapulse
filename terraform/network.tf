# Why a dedicated VPC and not the default one?
# The default VPC exists in every region with wide-open defaults (public subnets
# everywhere, shared with anything else in the account) and it is not described
# in code. A dedicated VPC is reproducible, reviewable, and isolated: we choose
# the address range and exactly what is routable.
resource "aws_vpc" "main" {
  cidr_block           = "10.0.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = { Name = "${var.project_name}-vpc" }
}

# One public subnet: the single server needs to be reachable from the internet.
# No private subnets, so no NAT Gateway is needed (it is billed hourly).
resource "aws_subnet" "public" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.0.1.0/24"
  map_public_ip_on_launch = true

  tags = { Name = "${var.project_name}-public" }
}

# The door between the VPC and the internet.
resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id

  tags = { Name = "${var.project_name}-igw" }
}

# Route table: "anything not inside the VPC goes out via the internet gateway".
# This default route is what makes the subnet "public".
resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }

  tags = { Name = "${var.project_name}-public-rt" }
}

resource "aws_route_table_association" "public" {
  subnet_id      = aws_subnet.public.id
  route_table_id = aws_route_table.public.id
}
