#!/bin/sh
set -eu
exec python -m fivech_scraper.cli "$@"
