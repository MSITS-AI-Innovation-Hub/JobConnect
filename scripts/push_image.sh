#!/bin/sh
# Build the API image and push it to Amazon ECR (creates the repository the first time).
#
# Needs Docker and AWS CLI v2 signed in (aws login). Prints the image URI to deploy.
#
# Usage:
#   sh scripts/push_image.sh            # tag = current git commit
#   sh scripts/push_image.sh demo-1     # custom tag
# Optional: AWS_REGION (default us-east-1), ECR_REPOSITORY (default jobconnect-api)
set -eu

REGION="${AWS_REGION:-us-east-1}"
REPO="${ECR_REPOSITORY:-jobconnect-api}"
TAG="${1:-$(git rev-parse --short HEAD)}"
if [ $# -eq 0 ] && [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    TAG="$TAG-dirty"  # uncommitted changes are in this build
fi

ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
REGISTRY="$ACCOUNT.dkr.ecr.$REGION.amazonaws.com"
IMAGE="$REGISTRY/$REPO:$TAG"

if ! aws ecr describe-repositories --repository-names "$REPO" --region "$REGION" \
        >/dev/null 2>&1; then
    echo "Creating ECR repository $REPO in $REGION"
    aws ecr create-repository --repository-name "$REPO" --region "$REGION" \
        --image-scanning-configuration scanOnPush=true >/dev/null
fi

aws ecr get-login-password --region "$REGION" \
    | docker login --username AWS --password-stdin "$REGISTRY"
# Fargate runs x86_64 by default
docker build --platform linux/amd64 -t "$IMAGE" .
docker push "$IMAGE"

echo
echo "Pushed: $IMAGE"
