#!/usr/bin/with-contenv bashio
# Reads the key an admin set in the add-on's configuration. Never written to disk or logs.
export AUTOSHOP_CLAUDE_KEY="$(bashio::config 'claude_key')"
export AUTOSHOP_DB=/data/autoshop.db
bashio::log.info "Starting Autoshop on port 8100"
exec python3 -m autoshop
