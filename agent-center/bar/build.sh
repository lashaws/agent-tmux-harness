#!/bin/bash
# Builds bar/agent-center-bar (gitignored) from AgentCenterBar.swift.
set -euo pipefail
cd "$(dirname "$0")"
swiftc -O -o agent-center-bar AgentCenterBar.swift
