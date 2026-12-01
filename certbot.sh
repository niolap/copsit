#!/bin/bash

# Renew the TLS certificate using the certbot webroot authenticator.
# Usage: COPSIT_DOMAIN=app.example.com COPSIT_WEBROOT=/path/to/nginx/html ./certbot.sh
: "${COPSIT_DOMAIN:?Set COPSIT_DOMAIN (e.g. app.example.com)}"
: "${COPSIT_WEBROOT:?Set COPSIT_WEBROOT (the webroot served by nginx)}"

sudo certbot certonly --webroot -w "$COPSIT_WEBROOT" -d "$COPSIT_DOMAIN" --quiet

# Check if the renewal was successful
if [ $? -eq 0 ]; then
    echo "Certbot renewal successful. Reloading Nginx service..."
    # Force a service update to gracefully reload the Nginx containers with new certificates
    # --update-parallelism 1 and --update-delay are for zero-downtime rolling updates
    docker service update --force --update-parallelism 1 --update-delay 10s copsit_nginx
    echo "Nginx service update triggered."
else
    echo "Certbot renewal failed or no renewal was necessary."
fi
