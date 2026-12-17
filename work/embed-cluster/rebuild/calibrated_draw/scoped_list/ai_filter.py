"""Old name, kept so existing commands work: the AI statement filter is scope_filter.py with the 'ai' scope.

python ai_filter.py <tasks_all.jsonl in> <tasks_all.jsonl out> [--report report.json]
"""

import sys

import scope_filter

if __name__ == "__main__":
    sys.argv.insert(1, "ai")
    scope_filter.main()
