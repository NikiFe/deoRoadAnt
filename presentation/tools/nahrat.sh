#!/bin/sh
# Složí presentation/nahrat: jeden soubor index.html a vedle něj složku media/ s oběma videi.
# Pusťte znovu po každé změně prezentace: sh presentation/tools/nahrat.sh
set -e
python3 "$(dirname "$0")/sestav.py"
