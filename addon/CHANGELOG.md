# Changelog

## 0.1.3
- /api/v1/openapi.json needs no key, like /health, so the connector needs only one key setting.

## 0.1.2
- Serve the API description at /api/v1/openapi.json (with the key), with a named tool per endpoint, for OpenAPI-to-MCP bridges.
- Add workflow instructions (under 2,000 characters) that bridges pass to Claude: the order steps, when to ask, and that only a person approves.

## 0.1.1
- Publish the image under the bare version tag, which Home Assistant needs to pull it.

## 0.1.0
- Stage 1: the order cycle. Database, rules, API and Claude's connector.
