#!/bin/bash
set -e

echo "🔧 Loading environment variables from .env..."
export $(cat ./.env | egrep -v '^#|^$' | xargs)

VERSION=$(cat backend/VERSION)
echo "🚀 Deploying backend version: v$VERSION"

# Build with version tag
echo "📦 Building Docker image..."
docker build -t copsit-backend:v$VERSION ./backend --no-cache

# Tag as latest
echo "🏷️  Tagging as latest..."
docker tag copsit-backend:v$VERSION copsit-backend:latest

# Deploy the stack (zero downtime rolling update)
echo "🔄 Deploying stack with zero downtime..."
docker stack deploy -c docker-compose.yml copsit

echo ""
echo "✅ Backend v$VERSION deployed successfully!"
echo "📋 Monitor deployment with: docker service ps copsit_backend"
echo "📊 Check logs with: docker service logs -f copsit_backend"
