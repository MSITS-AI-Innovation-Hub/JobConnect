#!/bin/sh
# Create a small network used only by JobConnect: a VPC with two public subnets (two
# availability zones, which the load balancer needs) and an internet gateway.
# For accounts without a default VPC. VPCs, subnets, and gateways have no charge.
#
# Usage: sh deploy/create_network.sh     (prints the subnet IDs for step 3 of the guide)
# Optional: AWS_REGION (default us-east-1)
set -eu
REGION="${AWS_REGION:-us-east-1}"
TAGS='{Key=Name,Value=jobconnect},{Key=Project,Value=jobconnect}'
ec2() { aws ec2 --region "$REGION" "$@"; }

VPC=$(ec2 create-vpc --cidr-block 10.20.0.0/16 \
    --tag-specifications "ResourceType=vpc,Tags=[$TAGS]" --query Vpc.VpcId --output text)
ec2 wait vpc-available --vpc-ids "$VPC"
ec2 modify-vpc-attribute --vpc-id "$VPC" --enable-dns-hostnames '{"Value":true}'

IGW=$(ec2 create-internet-gateway \
    --tag-specifications "ResourceType=internet-gateway,Tags=[$TAGS]" \
    --query InternetGateway.InternetGatewayId --output text)
ec2 attach-internet-gateway --vpc-id "$VPC" --internet-gateway-id "$IGW"

ROUTES=$(ec2 create-route-table --vpc-id "$VPC" \
    --tag-specifications "ResourceType=route-table,Tags=[$TAGS]" \
    --query RouteTable.RouteTableId --output text)
ec2 create-route --route-table-id "$ROUTES" --destination-cidr-block 0.0.0.0/0 \
    --gateway-id "$IGW" >/dev/null

SUBNETS=""
N=1
for ZONE in "${REGION}a" "${REGION}b"; do
    SUBNET=$(ec2 create-subnet --vpc-id "$VPC" --cidr-block "10.20.$N.0/24" \
        --availability-zone "$ZONE" \
        --tag-specifications "ResourceType=subnet,Tags=[$TAGS]" \
        --query Subnet.SubnetId --output text)
    ec2 modify-subnet-attribute --subnet-id "$SUBNET" --map-public-ip-on-launch
    ec2 associate-route-table --route-table-id "$ROUTES" --subnet-id "$SUBNET" >/dev/null
    SUBNETS="$SUBNETS${SUBNETS:+,}$SUBNET"
    N=$((N + 1))
done

echo "VPC:     $VPC"
echo "Subnets: $SUBNETS"
