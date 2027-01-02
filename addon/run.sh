#!/usr/bin/with-contenv bashio
# Reads the key an admin set in the add-on's configuration. Never written to disk or logs.
export AUTOSHOP_CLAUDE_KEY="$(bashio::config 'claude_key')"
export AUTOSHOP_DB=/data/autoshop.db
export AUTOSHOP_RECEIPTS=/data/receipts
bashio::log.info "Starting Autoshop on port 8100"
if bashio::config.has_value 'integration_key'; then
    export AUTOSHOP_INTEGRATION_KEY="$(bashio::config 'integration_key')"
fi
exec python3 -m autoshop
