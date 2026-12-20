#!/bin/sh
# Builds the Desk Buddy OS signals helper -> app/native/bin/buddy-signals
set -eu
cd "$(dirname "$0")"
mkdir -p bin
/usr/bin/swiftc -O -swift-version 5 -o bin/buddy-signals buddy-signals.swift
echo "built $(pwd)/bin/buddy-signals"
