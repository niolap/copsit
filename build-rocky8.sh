#!/bin/bash
set -e

echo "Building copsit executable in Rocky Linux 8 container for better compatibility..."

# Read version from VERSION file
VERSION=$(cat VERSION 2>/dev/null || echo "unknown")

echo "Version: $VERSION"

# Create output directory
mkdir -p ./dist-rocky8

# Build Docker image
docker build -f Dockerfile.rocky8-build -t copsit-rocky8-builder .

# Run container and build executable with version
docker run --rm \
    -v "$(pwd)/dist-rocky8:/output" \
    copsit-rocky8-builder \
    python3 build_client.py --output-dir /output --version "$VERSION"

echo "Build complete! Executable available at: ./dist-rocky8/copsit"
echo "Version: $VERSION"
echo "This executable is compatible with GLIBC 2.28+ (RHEL 8/Rocky 8 and newer)"